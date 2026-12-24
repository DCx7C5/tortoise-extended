"""Tests for the document/chunk layer: ``DocumentMixin``, ``ChunkMixin``,
``BaseDocument`` and ``BaseChunk``.

Both mixins are plain, field-only classes (no ``Model`` base, no ``_meta``, no
``save()``/``delete()`` override) that follow the identity base:
``class Document(Model, DocumentMixin)``.  The abstract bases combine the root
:class:`Model` (``BigInt`` pk) with a mixin and ``TimestampMixin``; the parent
pointer is a plain indexed ``document_id`` (no foreign key) and no vector
column is declared on the bases — an application adds its own
``VectorField`` to a concrete chunk subclass.

Pure metadata checks run without a database; the persistence cases run against
the live PostgreSQL test database resolved through :mod:`tests._pg_env` (see
``docker-compose.dev.yml``, override with ``TORTOISE_TEST_DB``).

Run with: uv run pytest tests/test_document_models.py -q
"""

import importlib
from collections.abc import AsyncGenerator
from datetime import datetime

import pytest
from tortoise import Tortoise, fields
from tortoise.exceptions import ValidationError

import tortoise_extended  # apply patches
import tortoise_extended.models as models_pkg
from tortoise_extended.fields.vector import VectorField
from tortoise_extended.models import (
    BaseChunk,
    BaseDocument,
    ChunkMixin,
    DocumentMixin,
    Model,
)
from tests._pg_env import database_url, pg_skip_reason

# --- Test models -----------------------------------------------------------

DOCUMENT_TABLE = "document_layer_documents"
CHUNK_TABLE = "document_layer_chunks"
COMPOSED_DOCUMENT_TABLE = "document_layer_composed_documents"
COMPOSED_CHUNK_TABLE = "document_layer_composed_chunks"

_TABLES = (
    DOCUMENT_TABLE,
    CHUNK_TABLE,
    COMPOSED_DOCUMENT_TABLE,
    COMPOSED_CHUNK_TABLE,
)


class ComposedDocument(Model, DocumentMixin):
    """Field-only mixin after the identity base — the documented order."""

    slug = fields.CharField(max_length=32)

    class Meta:
        table = COMPOSED_DOCUMENT_TABLE


class ComposedChunk(Model, ChunkMixin):
    """Chunk mixin after the identity base, with its own extra column."""

    tag = fields.CharField(max_length=16)

    class Meta:
        table = COMPOSED_CHUNK_TABLE


class Document(BaseDocument):
    """Concrete document model redeclaring its own combined index."""

    class Meta:
        table = DOCUMENT_TABLE
        indexes = (("title", "content_hash"),)


class Chunk(BaseChunk):
    """Concrete chunk model extending the base with a vector column."""

    embedding = VectorField(dimensions=3)

    class Meta:
        table = CHUNK_TABLE
        indexes = (("document_id", "ordinal"),)


_DOCUMENT_PRIMITIVES = ("BaseChunk", "BaseDocument", "ChunkMixin", "DocumentMixin")

# --- Live PostgreSQL harness -----------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()

#: Skip the database-backed class (not the pure metadata checks) without Docker.
_requires_pg = [
    pytest.mark.skipif(
        _PG_SKIP_REASON is not None,
        reason=_PG_SKIP_REASON or "",
    ),
    pytest.mark.usefixtures("_clean_rows"),
]


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise ORM for the module and own its schema."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_document_models"]},
    )
    conn = Tortoise.get_connection("default")
    # DROP before CREATE: generate_schemas() is IF NOT EXISTS, so a stale table
    # left behind by an aborted run would be silently reused.
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.generate_schemas()
    yield
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean_rows(_db: None) -> AsyncGenerator[None]:
    """Start every database test from empty tables with fresh identities."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY")
    yield


# --- Pure metadata checks (no database) ------------------------------------


class TestDocumentChunkMixins:
    """The mixins are plain field-only classes declaring the documented columns."""

    @pytest.mark.parametrize(
        "mixin",
        [DocumentMixin, ChunkMixin],
        ids=["DocumentMixin", "ChunkMixin"],
    )
    def test_mixin_is_plain_field_only_class(self, mixin: type) -> None:
        """No Model base, no ``_meta``, no ``save()``/``delete()`` override."""
        assert mixin.__mro__ == (mixin, object)
        assert not hasattr(mixin, "_meta")
        assert "save" not in mixin.__dict__
        assert "delete" not in mixin.__dict__
        assert not issubclass(mixin, Model)

    @pytest.mark.parametrize(
        ("mixin", "expected_fields"),
        [
            (
                DocumentMixin,
                {"title", "content", "content_hash", "metadata_json"},
            ),
            (
                ChunkMixin,
                {
                    "document_id",
                    "ordinal",
                    "content",
                    "content_hash",
                    "metadata_json",
                },
            ),
        ],
        ids=["DocumentMixin", "ChunkMixin"],
    )
    def test_mixin_declares_expected_fields(
        self, mixin: type, expected_fields: set[str]
    ) -> None:
        """The mixin itself owns the Field declarations (field-only class body)."""
        declared = {
            name
            for name, value in mixin.__dict__.items()
            if isinstance(value, fields.Field)
        }
        assert declared == expected_fields

    def test_document_mixin_field_properties(self) -> None:
        """``title``/``content``/``content_hash``/``metadata_json`` contract."""
        field_map = ComposedDocument._meta.fields_map

        title = field_map["title"]
        assert isinstance(title, fields.CharField)
        assert title.max_length == 255
        assert title.null is False

        content = field_map["content"]
        assert isinstance(content, fields.TextField)
        assert content.null is True

        content_hash = field_map["content_hash"]
        assert isinstance(content_hash, fields.CharField)
        assert content_hash.max_length == 64
        assert content_hash.null is True
        assert content_hash.index is True

        metadata_json = field_map["metadata_json"]
        assert isinstance(metadata_json, fields.JSONField)
        assert metadata_json.default is dict
        assert metadata_json.null is False

    def test_chunk_mixin_field_properties(self) -> None:
        """``document_id``/``ordinal``/``content``/hash/metadata contract."""
        field_map = ComposedChunk._meta.fields_map

        document_id = field_map["document_id"]
        assert isinstance(document_id, fields.BigIntField)
        assert type(document_id) is fields.BigIntField
        assert document_id.index is True
        assert document_id.null is False

        ordinal = field_map["ordinal"]
        assert isinstance(ordinal, fields.IntField)
        assert ordinal.default == 0
        assert ordinal.null is False

        content = field_map["content"]
        assert isinstance(content, fields.TextField)
        assert content.null is False

        content_hash = field_map["content_hash"]
        assert isinstance(content_hash, fields.CharField)
        assert content_hash.max_length == 64
        assert content_hash.null is True
        assert content_hash.index is True

        metadata_json = field_map["metadata_json"]
        assert isinstance(metadata_json, fields.JSONField)
        assert metadata_json.default is dict
        assert metadata_json.null is False

    @pytest.mark.parametrize(
        "model",
        [ComposedDocument, ComposedChunk],
        ids=["ComposedDocument", "ComposedChunk"],
    )
    def test_metadata_json_default_is_fresh_dict_per_call(self, model: type) -> None:
        """``default=dict`` is a callable factory, never a shared literal."""
        field = model._meta.fields_map["metadata_json"]
        assert isinstance(field, fields.JSONField)
        assert callable(field.default)
        first = field.default()
        second = field.default()
        assert first == {}
        assert second == {}
        assert first is not second

    def test_metadata_json_default_not_shared_between_instances(self) -> None:
        """Two constructed instances never alias the default dict."""
        first = ComposedDocument(slug="one", title="One")
        second = ComposedDocument(slug="two", title="Two")

        assert first.metadata_json == {}
        assert second.metadata_json == {}
        assert first.metadata_json is not second.metadata_json
        first.metadata_json["mutated"] = True
        assert second.metadata_json == {}

    def test_chunk_metadata_json_default_not_shared_between_instances(self) -> None:
        """The chunk mixin's default dict is independent per instance too."""
        first = ComposedChunk(tag="a", document_id=1, content="one")
        second = ComposedChunk(tag="b", document_id=2, content="two")

        assert first.metadata_json == {}
        assert second.metadata_json == {}
        assert first.metadata_json is not second.metadata_json
        first.metadata_json["mutated"] = True
        assert second.metadata_json == {}


class TestAbstractDocumentBases:
    """``BaseDocument``/``BaseChunk`` combine root Model + mixin + timestamps."""

    @pytest.mark.parametrize(
        "base",
        [BaseDocument, BaseChunk],
        ids=["BaseDocument", "BaseChunk"],
    )
    def test_base_is_abstract_model_with_bigint_pk(self, base: type) -> None:
        """Each base is abstract and inherits the root Model BigInt pk."""
        assert base.Meta.abstract is True
        assert issubclass(base, Model)
        pk_field = base._meta.fields_map["id"]
        assert isinstance(pk_field, fields.BigIntField)
        assert pk_field.pk is True
        assert base._meta.pk_attr == "id"

    def test_base_document_field_set_and_column_order(self) -> None:
        """pk first, then DocumentMixin fields, then timestamps."""
        expected = [
            "id",
            "title",
            "content",
            "content_hash",
            "metadata_json",
            "created_at",
            "updated_at",
        ]
        assert list(BaseDocument._meta.fields_map) == expected
        assert list(BaseDocument._meta.fields_db_projection) == expected

    def test_base_chunk_field_set_and_column_order(self) -> None:
        """pk first, then ChunkMixin fields, then timestamps."""
        expected = [
            "id",
            "document_id",
            "ordinal",
            "content",
            "content_hash",
            "metadata_json",
            "created_at",
            "updated_at",
        ]
        assert list(BaseChunk._meta.fields_map) == expected
        assert list(BaseChunk._meta.fields_db_projection) == expected

    @pytest.mark.parametrize(
        "base",
        [BaseDocument, BaseChunk],
        ids=["BaseDocument", "BaseChunk"],
    )
    def test_base_declares_no_vector_field(self, base: type) -> None:
        """No vector column is declared on the bases."""
        assert "embedding" not in base._meta.fields_map
        assert not any(
            isinstance(field, VectorField) for field in base._meta.fields_map.values()
        )

    def test_composed_document_orders_fields_and_keeps_base_identity(self) -> None:
        """``class Document(Model, DocumentMixin)`` — pk, own, inherited."""
        assert issubclass(ComposedDocument, Model)
        assert issubclass(ComposedDocument, DocumentMixin)
        assert ComposedDocument.__mro__.index(Model) < ComposedDocument.__mro__.index(
            DocumentMixin
        )
        assert ComposedDocument.save is Model.save
        assert ComposedDocument.delete is Model.delete
        expected = [
            "id",
            "slug",
            "title",
            "content",
            "content_hash",
            "metadata_json",
        ]
        assert list(ComposedDocument._meta.fields_map) == expected
        assert list(ComposedDocument._meta.fields_db_projection) == expected

    def test_composed_chunk_orders_fields_and_keeps_base_identity(self) -> None:
        """``class Chunk(Model, ChunkMixin)`` — pk, own, inherited."""
        assert issubclass(ComposedChunk, Model)
        assert issubclass(ComposedChunk, ChunkMixin)
        assert ComposedChunk.__mro__.index(Model) < ComposedChunk.__mro__.index(
            ChunkMixin
        )
        assert ComposedChunk.save is Model.save
        assert ComposedChunk.delete is Model.delete
        expected = [
            "id",
            "tag",
            "document_id",
            "ordinal",
            "content",
            "content_hash",
            "metadata_json",
        ]
        assert list(ComposedChunk._meta.fields_map) == expected
        assert list(ComposedChunk._meta.fields_db_projection) == expected

    def test_abstract_bases_declare_no_indexes(self) -> None:
        """Meta.indexes is not set on the abstract bases."""
        assert tuple(BaseDocument._meta.indexes) == ()
        assert tuple(BaseChunk._meta.indexes) == ()

    def test_concrete_subclass_redeclared_indexes_survive(self) -> None:
        """A concrete subclass's own Meta.indexes is recorded on its metadata."""
        assert tuple(tuple(idx) for idx in Document._meta.indexes) == (
            ("title", "content_hash"),
        )
        assert tuple(tuple(idx) for idx in Chunk._meta.indexes) == (
            ("document_id", "ordinal"),
        )

    def test_concrete_chunk_subclass_can_add_vector_field(self) -> None:
        """An application extends ``BaseChunk`` with its own ``VectorField``."""
        embedding = Chunk._meta.fields_map["embedding"]
        assert isinstance(embedding, VectorField)
        assert embedding.dimensions == 3
        assert "embedding" not in BaseChunk._meta.fields_map

    @pytest.mark.parametrize("name", _DOCUMENT_PRIMITIVES)
    def test_exported_from_models_only(self, name: str) -> None:
        """Every new primitive lives in ``tortoise_extended.models``, not root."""
        document_mod = importlib.import_module("tortoise_extended.models.document")
        assert name in models_pkg.__all__
        assert getattr(models_pkg, name) is getattr(document_mod, name)
        assert not hasattr(tortoise_extended, name)
        assert name not in getattr(tortoise_extended, "__all__", [])


# --- Live PostgreSQL persistence -------------------------------------------


class TestDocumentLayerLive:
    """Concrete document/chunk subclasses persist and round-trip in PostgreSQL."""

    pytestmark = _requires_pg

    @pytest.mark.asyncio
    async def test_document_defaults_roundtrip(self) -> None:
        """Omitted optional columns become NULL / ``{}``; timestamps populated."""
        doc = await Document.create(title="Design doc")

        assert isinstance(doc.pk, int)
        assert doc.content is None
        assert doc.content_hash is None
        assert doc.metadata_json == {}
        assert isinstance(doc.created_at, datetime)
        assert isinstance(doc.updated_at, datetime)
        assert doc.created_at.tzinfo is not None
        assert doc.updated_at.tzinfo is not None

        loaded = await Document.get(pk=doc.pk)
        assert loaded.title == "Design doc"
        assert loaded.content is None
        assert loaded.content_hash is None
        assert loaded.metadata_json == {}

    @pytest.mark.asyncio
    async def test_document_populated_roundtrip(self) -> None:
        """content, content_hash and nested metadata_json survive PostgreSQL."""
        digest = "a" * 64
        metadata = {
            "source": "web",
            "page": 2,
            "nested": {"tags": ["a", "b"]},
            "unicode": "héllo ✓",
        }
        doc = await Document.create(
            title="Design doc",
            content="full document text",
            content_hash=digest,
            metadata_json=metadata,
        )

        loaded = await Document.get(pk=doc.pk)
        assert loaded.title == "Design doc"
        assert loaded.content == "full document text"
        assert loaded.content_hash == digest
        assert loaded.metadata_json == metadata

    @pytest.mark.asyncio
    async def test_document_title_length_boundary(self) -> None:
        """255 characters are accepted; 256 are rejected without a row."""
        title = "t" * 255
        doc = await Document.create(title=title)
        loaded = await Document.get(pk=doc.pk)
        assert loaded.title == title

        with pytest.raises(ValidationError):
            await Document.create(title="t" * 256)
        assert await Document.all().count() == 1

    @pytest.mark.asyncio
    async def test_document_content_hash_length_boundary(self) -> None:
        """64 hex characters are accepted; 65 are rejected without a row."""
        digest = "h" * 64
        doc = await Document.create(title="hashed", content_hash=digest)
        loaded = await Document.get(pk=doc.pk)
        assert loaded.content_hash == digest

        with pytest.raises(ValidationError):
            await Document.create(title="too long", content_hash="h" * 65)
        assert await Document.all().count() == 1

    @pytest.mark.asyncio
    async def test_document_metadata_json_rows_are_independent(self) -> None:
        """JSON dicts decoded from two rows never alias one another."""
        first = await Document.create(title="first", metadata_json={"n": 1})
        second = await Document.create(title="second")

        loaded_first = await Document.get(pk=first.pk)
        loaded_second = await Document.get(pk=second.pk)
        assert loaded_first.metadata_json == {"n": 1}
        assert loaded_second.metadata_json == {}
        assert loaded_first.metadata_json is not loaded_second.metadata_json
        loaded_first.metadata_json["mutated"] = True
        assert loaded_second.metadata_json == {}

    @pytest.mark.asyncio
    async def test_chunk_arbitrary_document_id_and_defaults(self) -> None:
        """No FK: an arbitrary document_id inserts; defaults and vector roundtrip."""
        chunk = await Chunk.create(
            document_id=987654321,
            content="chunk text",
            embedding=[0.1, 0.2, 0.3],
        )

        assert isinstance(chunk.pk, int)
        assert chunk.document_id == 987654321
        assert chunk.ordinal == 0
        assert chunk.content == "chunk text"
        assert chunk.content_hash is None
        assert chunk.metadata_json == {}
        assert isinstance(chunk.created_at, datetime)
        assert isinstance(chunk.updated_at, datetime)
        assert chunk.created_at.tzinfo is not None
        assert chunk.updated_at.tzinfo is not None

        loaded = await Chunk.get(pk=chunk.pk)
        assert loaded.document_id == 987654321
        assert loaded.ordinal == 0
        assert loaded.content == "chunk text"
        assert loaded.content_hash is None
        assert loaded.metadata_json == {}
        assert loaded.embedding is not None
        assert len(loaded.embedding) == 3
        assert loaded.embedding[0] == pytest.approx(0.1, abs=1e-5)
        assert loaded.embedding[1] == pytest.approx(0.2, abs=1e-5)
        assert loaded.embedding[2] == pytest.approx(0.3, abs=1e-5)

    @pytest.mark.asyncio
    async def test_chunk_populated_roundtrip(self) -> None:
        """ordinal, content_hash and metadata_json persist on a chunk row."""
        digest = "b" * 64
        metadata = {"section": "intro", "tokens": 42}
        chunk = await Chunk.create(
            document_id=7,
            ordinal=3,
            content="second chunk",
            content_hash=digest,
            metadata_json=metadata,
            embedding=[1.0, 0.0, 0.0],
        )

        loaded = await Chunk.get(pk=chunk.pk)
        assert loaded.document_id == 7
        assert loaded.ordinal == 3
        assert loaded.content == "second chunk"
        assert loaded.content_hash == digest
        assert loaded.metadata_json == metadata

    @pytest.mark.asyncio
    async def test_chunk_content_hash_length_boundary(self) -> None:
        """64 hex characters are accepted; 65 are rejected without a row."""
        digest = "c" * 64
        chunk = await Chunk.create(
            document_id=1,
            content="text",
            content_hash=digest,
            embedding=[0.1, 0.2, 0.3],
        )
        loaded = await Chunk.get(pk=chunk.pk)
        assert loaded.content_hash == digest

        with pytest.raises(ValidationError):
            await Chunk.create(
                document_id=1,
                content="text",
                content_hash="c" * 65,
                embedding=[0.1, 0.2, 0.3],
            )
        assert await Chunk.all().count() == 1

    @pytest.mark.parametrize(
        "table",
        [DOCUMENT_TABLE, CHUNK_TABLE],
        ids=["document", "chunk"],
    )
    @pytest.mark.asyncio
    async def test_no_foreign_key_constraints(self, table: str) -> None:
        """Neither table carries a foreign-key constraint (plain pointer)."""
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = $1::regclass AND contype = 'f'",
            [table],
        )
        assert rows == []

    @pytest.mark.parametrize(
        ("table", "expected_indexes"),
        [
            (
                DOCUMENT_TABLE,
                [("content_hash",), ("title", "content_hash")],
            ),
            (
                CHUNK_TABLE,
                [
                    ("content_hash",),
                    ("document_id",),
                    ("document_id", "ordinal"),
                ],
            ),
        ],
        ids=["document", "chunk"],
    )
    @pytest.mark.asyncio
    async def test_indexes_created(
        self, table: str, expected_indexes: list[tuple[str, ...]]
    ) -> None:
        """db_index columns and redeclared Meta.indexes exist in PostgreSQL."""
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            """
            SELECT i.relname AS index_name,
                   array_agg(a.attname ORDER BY k.ord) AS columns
            FROM pg_index x
            JOIN pg_class t ON t.oid = x.indrelid
            JOIN pg_class i ON i.oid = x.indexrelid
            JOIN LATERAL unnest(x.indkey) WITH ORDINALITY AS k(attnum, ord)
                ON TRUE
            JOIN pg_attribute a
                ON a.attrelid = t.oid AND a.attnum = k.attnum
            WHERE t.relname = $1
            GROUP BY i.relname
            """,
            [table],
        )
        columns = [tuple(row["columns"]) for row in rows]
        for expected in expected_indexes:
            assert expected in columns

    @pytest.mark.parametrize(
        ("table", "expected"),
        [
            (
                DOCUMENT_TABLE,
                {
                    "id": ("bigint", "NO"),
                    "title": ("character varying", "NO"),
                    "content": ("text", "YES"),
                    "content_hash": ("character varying", "YES"),
                    "metadata_json": ("jsonb", "NO"),
                    "created_at": ("timestamp with time zone", "NO"),
                    "updated_at": ("timestamp with time zone", "NO"),
                },
            ),
            (
                CHUNK_TABLE,
                {
                    "id": ("bigint", "NO"),
                    "document_id": ("bigint", "NO"),
                    "ordinal": ("integer", "NO"),
                    "content": ("text", "NO"),
                    "content_hash": ("character varying", "YES"),
                    "metadata_json": ("jsonb", "NO"),
                    "created_at": ("timestamp with time zone", "NO"),
                    "updated_at": ("timestamp with time zone", "NO"),
                },
            ),
        ],
        ids=["document", "chunk"],
    )
    @pytest.mark.asyncio
    async def test_ddl_column_types_and_nullability(
        self, table: str, expected: dict[str, tuple[str, str]]
    ) -> None:
        """Column types and nullability match the declared field contract."""
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns WHERE table_name = $1",
            [table],
        )
        by_name = {
            row["column_name"]: (row["data_type"], row["is_nullable"]) for row in rows
        }
        for column, signature in expected.items():
            assert by_name[column] == signature

    @pytest.mark.asyncio
    async def test_ddl_character_limits_and_vector_column(self) -> None:
        """varchar limits match the fields; the subclass vector column exists."""
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT table_name, column_name, character_maximum_length, udt_name "
            "FROM information_schema.columns WHERE table_name IN ($1, $2)",
            [DOCUMENT_TABLE, CHUNK_TABLE],
        )
        info = {(row["table_name"], row["column_name"]): row for row in rows}
        assert info[(DOCUMENT_TABLE, "title")]["character_maximum_length"] == 255
        assert info[(DOCUMENT_TABLE, "content_hash")]["character_maximum_length"] == 64
        assert info[(CHUNK_TABLE, "content_hash")]["character_maximum_length"] == 64
        assert info[(CHUNK_TABLE, "embedding")]["udt_name"] == "vector"
