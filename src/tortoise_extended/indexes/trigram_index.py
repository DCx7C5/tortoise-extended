"""GIN / GiST trigram index type for PostgreSQL text columns (pg_trgm).

:class:`TrigramIndex` emits the operator-class-qualified ``CREATE INDEX`` DDL
the upstream Tortoise ``Index`` cannot: pgvector and ltree need
``USING gin (col gin_trgm_ops)`` / ``USING gist (col gist_trgm_ops)``, and
``tortoise.indexes`` has no index type that appends an operator class.

Usage::

    from tortoise_extended.indexes.trigram_index import TrigramIndex

    class Document(Model):
        title = fields.CharField(max_length=255)
        body = fields.TextField()

        class Meta:
            indexes = [
                TrigramIndex(fields=("title",), method="gin"),
                TrigramIndex(fields=("body",), method="gist", name="docs_body_trgm"),
            ]

Requires ``CREATE EXTENSION IF NOT EXISTS pg_trgm;`` (``ensure_extensions()``
creates it).
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, cast, override

from pypika_tortoise.terms import Term
from tortoise.expressions import Expression
from tortoise.indexes import Index
from tortoise.models import Model
from tortoise_extended._quote import quote_ident
from tortoise_extended._types import RowValue, SchemaGeneratorLike
from tortoise_extended.exceptions import IndexDefinitionError
from tortoise_extended.indexes._dialect import assert_postgres_dialect

if TYPE_CHECKING:
    from tortoise.backends.base.schema_generator import BaseSchemaGenerator

_TRIGRAM_OPCLASSES: dict[str, str] = {
    "gin": "gin_trgm_ops",
    "gist": "gist_trgm_ops",
}
"""Index access method → pg_trgm operator class (measured on pg_trgm 1.6)."""


def _qualify_table_name(
    schema_generator: SchemaGeneratorLike, table_name: str, schema: str | None
) -> str:
    """Call the schema generator's ``_qualify_table_name`` helper.

    ``getattr`` is required because pyright flags protected-member access
    against the declaring class (see ``_types.py`` note on Protocols).
    """
    method = cast(
        Callable[[str, str | None], str],
        getattr(schema_generator, "_qualify_table_name"),
    )
    return method(table_name, schema)


def _get_index_name(
    schema_generator: SchemaGeneratorLike,
    prefix: str,
    model: type[Model],
    field_names: list[str],
) -> str:
    """Call the schema generator's ``_get_index_name`` helper."""
    method = cast(
        Callable[[str, type[Model], list[str]], str],
        getattr(schema_generator, "_get_index_name"),
    )
    return method(prefix, model, field_names)


def _format_index_fields(
    schema_generator: SchemaGeneratorLike, field_names: list[str]
) -> str:
    """Call the schema generator's ``_format_index_fields`` helper."""
    method = cast(
        Callable[[list[str]], str],
        getattr(schema_generator, "_format_index_fields"),
    )
    return method(field_names)


class TrigramIndex(Index):
    """GIN or GiST trigram index for PostgreSQL text columns (pg_trgm).

    ``method="gin"`` emits ``USING gin (<col> gin_trgm_ops)`` — the usual
    choice for ``%`` / ``<%`` / ``%>`` / ``<<%`` similarity filters (GIN
    supports the ``pg_trgm`` boolean operators; builds slower and larger than
    GiST, queries faster). ``method="gist"`` emits
    ``USING gist (<col> gist_trgm_ops)`` — smaller and cheaper to build, and
    it also serves KNN distance ordering, at the cost of slower similarity
    scans.

    :param fields: Field names (or expressions) to index; the trigram operator
        class is appended to each one.
    :param name: Optional custom index name.
    :param method: ``"gin"`` (default) or ``"gist"``.

    Usage::

        class Document(Model):
            title = fields.CharField(max_length=255)

            class Meta:
                indexes = [TrigramIndex(fields=("title",))]

    Requires: ``CREATE EXTENSION IF NOT EXISTS pg_trgm;``
    """

    INDEX_TYPE = "trigram"

    def __init__(
        self,
        *args: Term | Expression,
        fields: tuple[str, ...] | list[str] | None = None,
        name: str | None = None,
        method: str = "gin",
    ) -> None:
        if method not in _TRIGRAM_OPCLASSES:
            raise IndexDefinitionError(
                f"Invalid TrigramIndex method: {method!r}. Must be one of "
                f"{sorted(_TRIGRAM_OPCLASSES)} (gin -> gin_trgm_ops, "
                f"gist -> gist_trgm_ops)"
            )
        super().__init__(*args, fields=fields, name=name)
        self.method = method

    @property
    def opclass(self) -> str:
        """The pg_trgm operator class for :attr:`method`.

        :returns: ``"gin_trgm_ops"`` for ``"gin"``, ``"gist_trgm_ops"`` for
            ``"gist"``.
        """
        return _TRIGRAM_OPCLASSES[self.method]

    @override
    def describe(self) -> dict[str, RowValue]:
        """Return the index definition as a serializable dict.

        Extends the base description with ``method`` and ``opclass``.

        :returns: Dict of index metadata including ``method`` and ``opclass``.
        """
        desc = super().describe()
        desc["method"] = self.method
        desc["opclass"] = self.opclass
        return desc

    @override
    def deconstruct(self) -> tuple[str, list[RowValue], dict[str, RowValue]]:
        """Deconstruct the index into a path, args and kwargs.

        Used by the migration writer to serialize the index definition.
        Includes ``method`` so the definition round-trips exactly.

        :returns: ``(import_path, args, kwargs)`` tuple.
        """
        path, args, kwargs = super().deconstruct()
        kwargs["method"] = self.method
        return path, args, kwargs

    @override
    def get_sql(
        self, schema_generator: BaseSchemaGenerator, model: type[Model], safe: bool
    ) -> str:
        """Generate the ``CREATE INDEX ... USING gin|gist (...)`` DDL.

        :param schema_generator: Active schema generator (PostgreSQL only).
        :param model: The model the index belongs to.
        :param safe: Whether to emit ``IF NOT EXISTS``.
        :returns: The index DDL statement.
        :raises IndexDefinitionError: If the active dialect is not PostgreSQL.
        """
        assert_postgres_dialect(schema_generator, "TrigramIndex")
        self.resolve_expressions(model)
        table_name = _qualify_table_name(
            schema_generator, model._meta.db_table, model._meta.schema
        )
        index_name = self.name or _get_index_name(
            schema_generator, self.method, model, self.field_names
        )
        # The operator class goes after each indexed column: one field yields
        # ``"col" gin_trgm_ops``, several yield ``"a" gin_trgm_ops, "b" ...``.
        opclass = self.opclass
        fields = ", ".join(
            f"{_format_index_fields(schema_generator, [name])} {opclass}"
            for name in self.field_names
        )
        exists = "IF NOT EXISTS " if safe else ""
        return (
            f"CREATE INDEX {exists}{quote_ident(index_name)} ON {table_name} "
            f"USING {self.method} ({fields});"
        )
