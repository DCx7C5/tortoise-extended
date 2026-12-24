"""Document and chunk primitives: field-only mixins and abstract base models.

A two-layer document/chunk layout for retrieval applications.  Both layers are
opt-in and deliberately minimal: no vector column, no cross-table foreign key,
no external blob storage, no auto-embedding and no save/delete hooks.

* :class:`DocumentMixin` — plain, field-only mixin declaring the columns of a
  document row: ``title``, optional ``content`` / ``content_hash`` and
  ``metadata_json``.
* :class:`ChunkMixin` — plain, field-only mixin declaring the columns of a
  chunk row: indexed ``document_id`` (a plain ``BigInt`` pointer, no FK),
  ``ordinal``, ``content``, optional ``content_hash`` and ``metadata_json``.
* :class:`BaseDocument` — abstract base combining the root
  :class:`~tortoise_extended.models.base.Model` (``BigInt`` pk) with
  :class:`DocumentMixin` and
  :class:`~tortoise_extended.models.mixins.TimestampMixin`.
* :class:`BaseChunk` — abstract base combining root ``Model`` with
  :class:`ChunkMixin` and ``TimestampMixin``.

The mixins are field-only, so they follow the identity base per the base-order
rule — ``class Document(Model, DocumentMixin)`` — and the root ``Model`` pins
the column order: primary key, own declared fields, then inherited bases in
declaration order.

``metadata_json`` is a plain ``JSONField`` (Python-side ``default=dict``); its
keys are an application contract — no ``Any`` annotation is used here.
Embeddings stay out of these bases: an application adds
:class:`~tortoise_extended.fields.vector.VectorField` to its chunk subclass and
owns embedding generation.  Tortoise does **not** propagate ``Meta.indexes``
from abstract bases, so every concrete subclass redeclares its own indexes.

Requires: PostgreSQL + Tortoise ORM

Usage::

    from tortoise import fields
    from tortoise_extended.fields.vector import VectorField
    from tortoise_extended.models import BaseChunk, BaseDocument

    class Document(BaseDocument):
        class Meta:
            table = "documents"

    class Chunk(BaseChunk):
        embedding = VectorField(dimensions=1536)

        class Meta:
            table = "chunks"
            # Tortoise does not inherit Meta.indexes from abstract bases.
            indexes = (("document_id", "ordinal"),)

    doc = await Document.create(title="Design doc", content="...")
    await Chunk.create(
        document_id=doc.id,
        ordinal=0,
        content="chunk text",
        embedding=[0.1, 0.2, 0.3],
    )

Parent/chunk consistency helpers
--------------------------------

Two explicit async helpers sit beside the bases — nothing runs automatically
(no ``save()`` / ``delete()`` hook and no implicit cascade):

* :func:`reparent_chunks` moves existing chunk rows to another parent document
  in one parameterized queryset ``UPDATE``; it raises
  :class:`~tortoise_extended.exceptions.FieldDefinitionError` when the model is
  not a :class:`ChunkMixin`.  An empty id list returns ``0`` without SQL; the
  caller batches lists above the per-call bound (they are never truncated).
* :func:`soft_delete_document` stamps the projected ``deleted_at`` column on
  the document row and its chunk rows in one transaction via queryset
  ``update()`` (never a hard ``DELETE``); it returns
  ``(document_rows, chunk_rows)`` and raises ``FieldDefinitionError`` when
  either model projects no ``deleted_at`` column, the document is unsaved, or
  the chunk model declares no ``document_id`` column.

Usage::

    from tortoise_extended.models.document import (
        reparent_chunks,
        soft_delete_document,
    )

    moved = await reparent_chunks(Chunk, document_id=target.id, chunk_ids=[1, 2])
    doc_rows, chunk_rows = await soft_delete_document(doc, chunk_model=Chunk)
"""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from tortoise import fields
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.transactions import in_transaction

from tortoise_extended._types import JsonScalar
from tortoise_extended.exceptions import FieldDefinitionError
from tortoise_extended.expressions._soft_delete import soft_delete_column
from tortoise_extended.models.base import Model
from tortoise_extended.models.mixins import TimestampMixin

__all__ = [
    "BaseChunk",
    "BaseDocument",
    "ChunkMixin",
    "DocumentMixin",
    "reparent_chunks",
    "soft_delete_document",
]


class DocumentMixin:
    """Plain mixin adding document columns to a model row.

    Field-only: it overrides no ``save()``/``delete()`` and inherits no
    identity base, so it may follow the identity base —
    ``class Document(Model, DocumentMixin)`` (or use :class:`BaseDocument`).

    Attributes:
        title: Document title (``varchar(255)``, required).
        content: Full document text; ``NULL`` when the body is stored
            elsewhere or not loaded.
        content_hash: Optional SHA-256 hex digest (64 chars) of the content,
            indexed for stale-row lookups.
        metadata_json: Application metadata mapping; Python-side default ``{}``
            (a fresh dict per instance), stored as JSON.

    Note:
        On a partial/deferred instance (``.only()`` / ``.defer()``) these
        plain-mixin fields are not loaded: include them in the load or call
        ``refresh_from_db()`` before reading them.
    """

    if TYPE_CHECKING:
        title: str
        content: str | None
        content_hash: str | None
        metadata_json: dict[str, JsonScalar]
    else:
        title = fields.CharField(
            max_length=255,
            description="Document title",
        )
        content = fields.TextField(
            null=True,
            description="Full document text; NULL when stored elsewhere or unloaded",
        )
        content_hash = fields.CharField(
            max_length=64,
            null=True,
            db_index=True,
            description="Optional SHA-256 hex digest (64 chars) of the content",
        )
        metadata_json = fields.JSONField(
            default=dict,
            description="Application metadata mapping (app-typed keys)",
        )


class ChunkMixin:
    """Plain mixin adding chunk columns to a model row.

    Field-only: it overrides no ``save()``/``delete()`` and inherits no
    identity base, so it may follow the identity base —
    ``class Chunk(Model, ChunkMixin)`` (or use :class:`BaseChunk`).

    Attributes:
        document_id: Parent document primary key — a plain indexed ``BigInt``
            column with no foreign key (apps add an FK in a subclass).
        ordinal: Position of the chunk within its document (starts at ``0``).
        content: Chunk text (required).
        content_hash: Optional SHA-256 hex digest (64 chars) of the chunk
            content, indexed for stale-row lookups.
        metadata_json: Application metadata mapping; Python-side default ``{}``
            (a fresh dict per instance), stored as JSON.

    Note:
        On a partial/deferred instance (``.only()`` / ``.defer()``) these
        plain-mixin fields are not loaded: include them in the load or call
        ``refresh_from_db()`` before reading them.
    """

    if TYPE_CHECKING:
        document_id: int
        ordinal: int
        content: str
        content_hash: str | None
        metadata_json: dict[str, JsonScalar]
    else:
        document_id = fields.BigIntField(
            db_index=True,
            description="Parent document primary key (plain BigInt, no FK)",
        )
        ordinal = fields.IntField(
            default=0,
            description="Position of the chunk within its document (starts at 0)",
        )
        content = fields.TextField(
            description="Chunk text",
        )
        content_hash = fields.CharField(
            max_length=64,
            null=True,
            db_index=True,
            description="Optional SHA-256 hex digest (64 chars) of the chunk content",
        )
        metadata_json = fields.JSONField(
            default=dict,
            description="Application metadata mapping (app-typed keys)",
        )


class BaseDocument(Model, DocumentMixin, TimestampMixin):
    """Abstract document base: root ``Model`` + :class:`DocumentMixin` + timestamps.

    Inherits the root :class:`~tortoise_extended.models.base.Model` ``BigInt``
    primary key, the :class:`DocumentMixin` columns and the
    :class:`~tortoise_extended.models.mixins.TimestampMixin` timestamps.
    No vector column or cross-table foreign key is declared.

    Concrete subclasses declare ``Meta.table`` and redeclare ``Meta.indexes``
    (Tortoise does not propagate them from abstract bases); they may add
    foreign-key targets or extra columns.

    Attributes:
        id: 64-bit auto-increment primary key (inherited from ``Model``).
        title: Document title (``varchar(255)``, required).
        content: Full document text; ``NULL`` when stored elsewhere.
        content_hash: Optional SHA-256 hex digest (64 chars), indexed.
        metadata_json: Application metadata mapping (default ``{}`` per row).
        created_at: Set automatically on first insert (timezone-aware).
        updated_at: Set automatically on every save/update (timezone-aware).
    """

    class Meta:
        abstract = True


class BaseChunk(Model, ChunkMixin, TimestampMixin):
    """Abstract chunk base: root ``Model`` + :class:`ChunkMixin` + timestamps.

    Inherits the root :class:`~tortoise_extended.models.base.Model` ``BigInt``
    primary key, the :class:`ChunkMixin` columns and the
    :class:`~tortoise_extended.models.mixins.TimestampMixin` timestamps.
    ``document_id`` is a plain indexed ``BigInt`` pointer with no foreign key,
    and no vector column is declared.

    Concrete subclasses declare ``Meta.table``, add their embedding column
    (for example :class:`~tortoise_extended.fields.vector.VectorField`) and
    redeclare ``Meta.indexes = (("document_id", "ordinal"),)`` — Tortoise does
    not propagate ``Meta.indexes`` from abstract bases.

    Attributes:
        id: 64-bit auto-increment primary key (inherited from ``Model``).
        document_id: Parent document primary key (plain indexed ``BigInt``).
        ordinal: Position of the chunk within its document (starts at ``0``).
        content: Chunk text (required).
        content_hash: Optional SHA-256 hex digest (64 chars), indexed.
        metadata_json: Application metadata mapping (default ``{}`` per row).
        created_at: Set automatically on first insert (timezone-aware).
        updated_at: Set automatically on every save/update (timezone-aware).
    """

    class Meta:
        abstract = True


# Highest per-call ``chunk_ids`` length accepted by :func:`reparent_chunks`.
# PostgreSQL's bind protocol caps a statement at 32767 parameters (which
# asyncpg enforces); 10 000 leaves headroom while remaining a sane batch.
_MAX_REPARENT_CHUNK_IDS = 10_000


def _model_label(candidate: object) -> str:
    """Return *candidate*'s class name when it is a class, else its repr.

    Used only in error messages so a non-class value passed where a model
    class is expected yields an actionable message instead of a ``TypeError``.
    """
    if isinstance(candidate, type):
        return candidate.__name__
    return repr(candidate)


def _is_chunk_model(candidate: object) -> bool:
    """Return whether *candidate* is a class inheriting :class:`ChunkMixin`."""
    return isinstance(candidate, type) and issubclass(candidate, ChunkMixin)


def _is_model_class(candidate: object) -> bool:
    """Return whether *candidate* looks like a Tortoise ORM model class."""
    return isinstance(candidate, type) and hasattr(candidate, "_meta")


def _soft_delete_field_name(model: type[Model]) -> str | None:
    """Return the model field projecting the soft-delete column, when any.

    :func:`~tortoise_extended.expressions._soft_delete.soft_delete_column`
    resolves the **column** (the visibility rule the raw SQL builders use);
    the queryset ``update()`` API takes the model **field** name, which differs
    when a renamed field is projected onto ``deleted_at``
    (``removed_at = fields.DatetimeField(source_field="deleted_at")``) or a
    ``deleted_at`` field is projected onto another column.  The projection
    reverse map bridges the two.

    :param model: The model to inspect.
    :returns: The field name to pass to ``update()``, or ``None`` when the
        model projects no ``deleted_at`` column.
    """
    column = soft_delete_column(model)
    if column is None:
        return None
    field_name = model._meta.fields_db_projection_reverse.get(column)
    if field_name is not None:
        return field_name
    for name, projected in model._meta.fields_db_projection.items():
        if projected == column:
            return name
    return None


def _document_id_field_name(model: type[Model]) -> str | None:
    """Return the model field projecting the ``document_id`` column, when any.

    Mirrors :func:`_soft_delete_field_name`: the ordinary :class:`ChunkMixin`
    shape names the field ``document_id``, and a renamed field projected onto
    the column (``doc = fields.BigIntField(source_field="document_id")``) is
    resolved back to its field name so queryset filters use the field.
    """
    projection = model._meta.fields_db_projection
    if "document_id" in projection:
        return "document_id"
    for field_name, column in projection.items():
        if column == "document_id":
            return field_name
    return None


async def reparent_chunks(
    chunk_model: type[Model],
    *,
    document_id: int,
    chunk_ids: Sequence[int],
    using_db: BaseDBAsyncClient | None = None,
) -> int:
    """Move chunks to another parent document in one parameterized UPDATE.

    Runs a single queryset ``update(document_id=document_id)`` over
    ``chunk_model.filter(pk__in=chunk_ids)`` — one parameterized
    ``UPDATE … SET document_id = $1 WHERE <pk> IN (…)``, never raw SQL and
    never a per-row save.  The ``pk`` alias resolves to the model's primary-key
    column, so a chunk model whose primary key is not named ``id`` works too.
    When the chunk model uses
    :class:`~tortoise_extended.models.soft_delete.SoftDeleteModel` its default
    live-only filter applies, so already soft-deleted chunks are left untouched
    and excluded from the returned count.  No save/delete hook runs.

    An empty *chunk_ids* is a no-op returning ``0`` without issuing a query.
    The list is **bounded** at ``_MAX_REPARENT_CHUNK_IDS`` (10 000) entries per
    call — a larger list raises instead of being split or truncated, so the
    caller owns batching larger moves.

    :param chunk_model: Tortoise ORM chunk model; must be a subclass of
        :class:`ChunkMixin` (which declares the ``document_id`` field the
        queryset ``update()`` targets by field name).
    :param document_id: Primary key of the destination document; must be an
        ``int`` (``bool`` is rejected).
    :param chunk_ids: Primary keys of the chunks to move; a sequence of
        ``int`` values (``bool`` elements are rejected).  An empty sequence
        returns ``0`` without SQL.
    :param using_db: Optional DB connection to run the update on; ``None``
        uses the model's default connection.  Pass the connection of an open
        transaction to participate in it.
    :returns: Number of chunk rows updated.
    :raises FieldDefinitionError: When *chunk_model* is not a
        :class:`ChunkMixin` subclass, *document_id* is not an ``int``,
        *chunk_ids* is not a sequence of ints, or *chunk_ids* exceeds the
        per-call bound (the message names the argument).
    """
    if not _is_chunk_model(chunk_model):
        raise FieldDefinitionError(
            "reparent_chunks() chunk_model must be a ChunkMixin subclass; got "
            f"{_model_label(chunk_model)}. Declare the chunk model with "
            "ChunkMixin (for example class Chunk(BaseChunk)) before calling "
            "reparent_chunks()."
        )
    if type(document_id) is not int:
        raise FieldDefinitionError(
            "reparent_chunks() document_id must be an int (bool is rejected), "
            f"got {document_id!r}."
        )
    try:
        ids = list(chunk_ids)
    except TypeError:
        raise FieldDefinitionError(
            "reparent_chunks() chunk_ids must be a sequence of ints, got "
            f"{chunk_ids!r}."
        ) from None
    for chunk_id in ids:
        if type(chunk_id) is not int:
            raise FieldDefinitionError(
                "reparent_chunks() chunk_ids must contain only ints (bool is "
                f"rejected), got {chunk_id!r}."
            )
    if not ids:
        return 0
    if len(ids) > _MAX_REPARENT_CHUNK_IDS:
        raise FieldDefinitionError(
            f"reparent_chunks() received {len(ids)} chunk_ids; at most "
            f"{_MAX_REPARENT_CHUNK_IDS} are accepted per call. Batch the ids "
            "into smaller calls (the list is never truncated)."
        )
    return await (
        chunk_model.filter(pk__in=ids)
        .using_db(using_db)
        .update(document_id=document_id)
    )


async def _stamp_soft_delete(
    doc_model: type[Model],
    document: Model,
    *,
    document_pk: int,
    document_field: str,
    chunk_model: type[Model],
    chunk_field: str,
    document_id_field: str,
    db: BaseDBAsyncClient,
    now: datetime,
) -> tuple[int, int]:
    """Stamp the soft-delete column on a document row and its chunk rows on *db*.

    Two queryset ``update()`` calls on one connection — never a ``DELETE``.
    The document instance's in-memory attribute is updated when its row changed.
    """
    document_rows = await (
        doc_model.filter(pk=document_pk).using_db(db).update(**{document_field: now})
    )
    chunk_rows = await (
        chunk_model.filter(**{document_id_field: document_pk})
        .using_db(db)
        .update(**{chunk_field: now})
    )
    if document_rows:
        setattr(document, document_field, now)
    return document_rows, chunk_rows


async def soft_delete_document(
    document: Model,
    *,
    chunk_model: type[Model],
    using_db: BaseDBAsyncClient | None = None,
) -> tuple[int, int]:
    """Soft-delete a document row and its chunk rows in one transaction.

    Both models must project a ``deleted_at`` column, detected with the shipped
    :func:`~tortoise_extended.expressions._soft_delete.soft_delete_column` rule
    — either a field named ``deleted_at`` or a renamed field mapped onto that
    column (``removed_at = fields.DatetimeField(source_field="deleted_at")``).
    The queryset ``update()`` targets the resolved model field.  The document
    row (matched by ``pk``) and every chunk row whose ``document_id`` equals
    ``document.pk`` are stamped with ``deleted_at = now`` (timezone-aware UTC)
    through two queryset ``update()`` calls inside one transaction — no hard
    ``DELETE`` and no save/delete hook.  When either model inherits
    :class:`~tortoise_extended.models.soft_delete.SoftDeleteModel` its default
    live-only filter applies, so already soft-deleted rows are not re-stamped
    (and are not counted).  When the document row was updated, its in-memory
    soft-delete attribute is set on *document* as well.

    When *using_db* is given, both updates run on that connection as-is (the
    caller owns the surrounding transaction); when ``None``, a transaction is
    opened on the default connection.

    :param document: Saved document instance; its ``pk`` must be an ``int``
        (an unsaved instance with ``pk is None`` is rejected).  Its model must
        project a ``deleted_at`` column.
    :param chunk_model: Tortoise ORM chunk model projecting a ``deleted_at``
        column and a ``document_id`` column (usually a :class:`ChunkMixin`
        subclass).  Chunks are matched by ``document_id == document.pk``.
    :param using_db: Optional connection to run both updates on; ``None``
        opens one transaction on the default connection.  A supplied handle is
        used as-is.
    :returns: ``(document_rows_updated, chunk_rows_updated)`` — the two
        queryset ``update()`` row counts.
    :raises FieldDefinitionError: When *document* is unsaved (no ``pk``) or its
        ``pk`` is not an ``int``, either model projects no ``deleted_at``
        column, or *chunk_model* projects no ``document_id`` column.  The
        message names the offending model, argument and declared fields.
    """
    doc_model = type(document)
    pk = cast(int | None, document.pk)
    if pk is None:
        raise FieldDefinitionError(
            f"soft_delete_document() requires a saved {doc_model.__name__}: "
            "document.pk is None — save the document before soft-deleting it."
        )
    if type(pk) is not int:
        raise FieldDefinitionError(
            "soft_delete_document() requires document.pk to be an int (bool "
            f"and non-integer keys are rejected), got {pk!r} on "
            f"{doc_model.__name__}."
        )
    document_field = _soft_delete_field_name(doc_model)
    if document_field is None:
        raise FieldDefinitionError(
            f"soft_delete_document() requires document model "
            f"{doc_model.__name__} to project a deleted_at column (declare a "
            "deleted_at field, inherit SoftDeleteModel, or map a field via "
            "source_field='deleted_at'); declared fields: "
            f"{', '.join(sorted(doc_model._meta.fields_map))}."
        )
    if not _is_model_class(chunk_model):
        raise FieldDefinitionError(
            "soft_delete_document() chunk_model must be a Tortoise model class "
            f"projecting a deleted_at column; got {_model_label(chunk_model)}."
        )
    chunk_field = _soft_delete_field_name(chunk_model)
    if chunk_field is None:
        raise FieldDefinitionError(
            f"soft_delete_document() requires chunk_model "
            f"{chunk_model.__name__} to project a deleted_at column (declare a "
            "deleted_at field, inherit SoftDeleteModel, or map a field via "
            "source_field='deleted_at'); declared fields: "
            f"{', '.join(sorted(chunk_model._meta.fields_map))}."
        )
    document_id_field = _document_id_field_name(chunk_model)
    if document_id_field is None:
        raise FieldDefinitionError(
            f"soft_delete_document() requires chunk_model "
            f"{chunk_model.__name__} to project a document_id column (class "
            "ChunkMixin declares document_id); declared fields: "
            f"{', '.join(sorted(chunk_model._meta.fields_map))}."
        )

    now = datetime.now(UTC)
    if using_db is None:
        async with in_transaction() as raw_conn:
            db: BaseDBAsyncClient = raw_conn
            return await _stamp_soft_delete(
                doc_model,
                document,
                document_pk=pk,
                document_field=document_field,
                chunk_model=chunk_model,
                chunk_field=chunk_field,
                document_id_field=document_id_field,
                db=db,
                now=now,
            )
    return await _stamp_soft_delete(
        doc_model,
        document,
        document_pk=pk,
        document_field=document_field,
        chunk_model=chunk_model,
        chunk_field=chunk_field,
        document_id_field=document_id_field,
        db=using_db,
        now=now,
    )
