"""pg_trgm filters, annotate builders and ``TrigramIndex`` against live PostgreSQL.

The module follows the PostgreSQL-only test pattern: the DSN is resolved through
``tests/_pg_env.py`` and every test skips when the ``postgres-ext`` container is
unreachable.  The live sections seed a real table through Tortoise and query it
with the pg_trgm filters, annotate builders and a schema-created trigram index.

Covered contracts:

* filter-map merge — the nine pg_trgm filters appear on text-backed fields only
  (tortoise ``TextField`` / ``CharField``, extended ``CharField``,
  ``CitextField``, ``URLField``, plus ``CharEnumField`` by inheritance) and the
  standard filters stay present; ``PathField``, ``LTreeField`` and the vector
  fields are excluded;
* value shapes — boolean operators take a plain pattern string only (compound
  values raise ``ValueError``); distance operators take a plain pattern
  (default threshold 1.0) or ``[pattern, threshold]``;
* operator semantics — ``%`` / ``<%`` / ``%>`` / ``<<%`` and the five distance
  operators, including direction (commutators), thresholds and the session GUC;
* annotate builders — ``similarity``, ``word_similarity``,
  ``strict_word_similarity`` (numeric, filterable by annotation) and
  ``show_trgm`` (``text[]``);
* ``TrigramIndex`` — ``gin_trgm_ops`` / ``gist_trgm_ops`` DDL, schema creation,
  dialect guard, invalid-method rejection and ``deconstruct()`` round-trip.

Run with: uv run pytest tests/test_trigram_filters.py -v
"""

from collections.abc import AsyncGenerator, Callable
from enum import Enum
from importlib import import_module
from types import SimpleNamespace

import pytest
import tortoise_extended  # noqa: F401 — apply patches
import tortoise.filters as tortoise_filters
import tortoise.indexes as tortoise_indexes
from pypika_tortoise.context import DEFAULT_SQL_CONTEXT
from pypika_tortoise.terms import Field as PypikaField
from tortoise import Tortoise, fields
from tortoise.expressions import F
from tortoise.models import Model
from tortoise.transactions import in_transaction
from tortoise.utils import get_schema_sql

from tortoise_extended import (
    BitVectorField,
    CharEnumField,
    CharField,
    CitextField,
    LTreeField,
    PathField,
    SparseVectorField,
    TrigramIndex,
    URLField,
    VectorField,
    show_trgm,
    similarity,
    strict_word_similarity,
    word_similarity,
)
from tortoise_extended.exceptions import IndexDefinitionError
from tortoise_extended.expressions.trigram_filters import get_trigram_filters
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Config — skip the whole module when PostgreSQL is unreachable
# ---------------------------------------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)

BOOLEAN_FILTER_OPERATORS: tuple[tuple[str, str], ...] = (
    ("trigram_similarity", "%"),
    ("word_similarity", "<%"),
    ("word_similarity_commutator", "%>"),
    ("strict_word_similarity", "<<%"),
)

DISTANCE_FILTER_OPERATORS: tuple[tuple[str, str], ...] = (
    ("similarity_distance", "<->"),
    ("word_similarity_distance", "<<->"),
    ("word_similarity_distance_commutator", "<->>"),
    ("strict_word_similarity_distance", "<<<->"),
    ("strict_word_similarity_distance_commutator", "<->>>"),
)

BOOLEAN_FILTERS = tuple(suffix for suffix, _operator in BOOLEAN_FILTER_OPERATORS)
DISTANCE_FILTERS = tuple(suffix for suffix, _operator in DISTANCE_FILTER_OPERATORS)
TRIGRAM_FILTERS = BOOLEAN_FILTERS + DISTANCE_FILTERS


# ---------------------------------------------------------------------------
# Test model — text-backed columns plus both TrigramIndex methods
# ---------------------------------------------------------------------------


class Colour(Enum):
    """Enum column whose values are arbitrary text, never a trigram pattern."""

    WORD = "word"
    TWO_WORDS = "two words"
    APPLE = "apple"


TABLE = "test_trigram_docs"
GIN_INDEX = "test_trigram_docs_title_gin"
GIST_INDEX = "test_trigram_docs_body_gist"


class TrigramDoc(Model):
    """Document row with every text-backed field type and both index methods."""

    id = fields.IntField(primary_key=True)
    title = fields.CharField(max_length=255, null=True)
    body = fields.TextField(null=True)
    slug = CharField(max_length=255)
    note = CitextField(max_length=255)
    url = URLField()
    kind = CharEnumField(Colour)
    path = PathField()

    class Meta:
        table = TABLE
        indexes = [
            TrigramIndex(fields=("title",), method="gin", name=GIN_INDEX),
            TrigramIndex(fields=("body",), method="gist", name=GIST_INDEX),
        ]


SEED_ROWS: tuple[dict[str, object], ...] = (
    {
        "id": 1,
        "title": "word",
        "body": "word",
        "slug": "word",
        "note": "word",
        "url": "https://word.example/",
        "kind": Colour.WORD,
        "path": "word",
    },
    {
        "id": 2,
        "title": "two words",
        "body": "two words",
        "slug": "two words",
        "note": "two words",
        "url": "https://two-words.example/",
        "kind": Colour.TWO_WORDS,
        "path": "two/words",
    },
    {
        "id": 3,
        "title": "unrelated apple banana",
        "body": "unrelated apple banana",
        "slug": "unrelated",
        "note": "unrelated",
        "url": "https://apple.example/",
        "kind": Colour.APPLE,
        "path": "apple/banana",
    },
    {
        "id": 4,
        "title": None,
        "body": None,
        "slug": "null-title",
        "note": "null",
        "url": "https://null.example/",
        "kind": Colour.APPLE,
        "path": "null",
    },
)


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise, create the extensions and own the test table."""
    await Tortoise.init(db_url=DB_URL, modules={"models": [__name__]})
    conn = Tortoise.get_connection("default")
    await conn.execute_query("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    await conn.execute_query("CREATE EXTENSION IF NOT EXISTS citext")
    await conn.execute_query(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    await Tortoise.generate_schemas()
    yield
    await conn.execute_query(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean(_db: None) -> AsyncGenerator[None]:
    """Start every test from an empty table."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {TABLE} RESTART IDENTITY")
    yield


@pytest.fixture
async def _seeded(_clean: None) -> None:
    """Insert the fixed fixture rows."""
    for row in SEED_ROWS:
        await TrigramDoc.create(**row)


async def _matching_ids(field_name: str, suffix: str, value: object) -> list[int]:
    """Return the matching row ids in id order for one trigram filter."""
    rows = await TrigramDoc.filter(**{f"{field_name}__{suffix}": value}).order_by("id")
    return [row.id for row in rows]


# ---------------------------------------------------------------------------
# Filter map — merge over the base map, text-backed fields only
# ---------------------------------------------------------------------------

TEXT_FIELD_FACTORIES = [
    pytest.param(lambda: fields.CharField(max_length=32), id="tortoise-charfield"),
    pytest.param(lambda: fields.TextField(), id="tortoise-textfield"),
    pytest.param(lambda: CharField(max_length=32), id="extended-charfield"),
    pytest.param(lambda: CitextField(max_length=32), id="citext"),
    pytest.param(lambda: URLField(), id="url"),
    pytest.param(lambda: CharEnumField(Colour), id="char-enum"),
]

NON_TEXT_FIELD_FACTORIES = [
    pytest.param(lambda: PathField(), id="path"),
    pytest.param(lambda: LTreeField(), id="ltree"),
    pytest.param(lambda: VectorField(dimensions=3), id="vector"),
    pytest.param(lambda: SparseVectorField(dimensions=3), id="sparse-vector"),
    pytest.param(lambda: BitVectorField(dimensions=3), id="bit-vector"),
    pytest.param(lambda: fields.IntField(), id="int"),
]


class TestTrigramFilterMap:
    """pg_trgm filters merge onto text-backed fields and keep the base map."""

    @pytest.mark.parametrize("factory", TEXT_FIELD_FACTORIES)
    def test_trigram_filters_merged_onto_text_fields(
        self, factory: Callable[[], object]
    ) -> None:
        filters = tortoise_filters.get_filters_for_field("doc", factory(), "doc")
        for suffix in TRIGRAM_FILTERS:
            assert f"doc__{suffix}" in filters
        for standard in (
            "doc",
            "doc__icontains",
            "doc__in",
            "doc__isnull",
        ):
            assert standard in filters

    @pytest.mark.parametrize("factory", NON_TEXT_FIELD_FACTORIES)
    def test_trigram_filters_absent_from_non_text_fields(
        self, factory: Callable[[], object]
    ) -> None:
        filters = tortoise_filters.get_filters_for_field("doc", factory(), "doc")
        for suffix in TRIGRAM_FILTERS:
            assert f"doc__{suffix}" not in filters

    def test_get_trigram_filters_exposes_the_nine_operators(self) -> None:
        filters = get_trigram_filters("title", "title_col")
        assert set(filters) == {f"title__{suffix}" for suffix in TRIGRAM_FILTERS}
        for info in filters.values():
            assert info["field"] == "title"
            assert info["source_field"] == "title_col"
            assert callable(info["operator"])
            assert callable(info["value_encoder"])

    def test_enum_value_encoder_passes_patterns_through_unchanged(self) -> None:
        """The identity encoder keeps patterns away from enum coercion."""
        filters = tortoise_filters.get_filters_for_field(
            "kind", CharEnumField(Colour), "kind"
        )
        compound = ["two words!", 0.5]
        for suffix in TRIGRAM_FILTERS:
            encoder = filters[f"kind__{suffix}"]["value_encoder"]
            assert encoder("two words!", None, None) == "two words!"
            assert encoder(compound, None, None) == compound


# ---------------------------------------------------------------------------
# Filter value validation — boolean plain-only, distance shapes
# ---------------------------------------------------------------------------


class TestTrigramFilterValueValidation:
    """Malformed filter values are rejected with the filter named."""

    @pytest.mark.parametrize("suffix", BOOLEAN_FILTERS)
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(["word", 0.5], id="compound-list"),
            pytest.param(("word", 0.5), id="compound-tuple"),
            pytest.param(None, id="none"),
            pytest.param(42, id="int"),
            pytest.param({"pattern": "word"}, id="dict"),
        ],
    )
    def test_boolean_filters_require_a_plain_pattern_string(
        self, suffix: str, value: object
    ) -> None:
        operator = get_trigram_filters("doc", "doc")[f"doc__{suffix}"]["operator"]
        with pytest.raises(ValueError, match="plain pattern string") as excinfo:
            operator(PypikaField("doc"), value)
        assert f"__{suffix}" in str(excinfo.value)

    @pytest.mark.parametrize("suffix", DISTANCE_FILTERS)
    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(None, id="none"),
            pytest.param(5, id="int"),
            pytest.param(["word"], id="short-list"),
            pytest.param(["word", 0.5, 0.1], id="long-list"),
            pytest.param(["word", "0.5"], id="string-threshold"),
            pytest.param(["word", True], id="bool-threshold"),
            pytest.param(("word", False), id="bool-threshold-tuple"),
            pytest.param([[1.0], 0.5], id="non-string-pattern"),
        ],
    )
    def test_distance_filters_reject_malformed_values(
        self, suffix: str, value: object
    ) -> None:
        operator = get_trigram_filters("doc", "doc")[f"doc__{suffix}"]["operator"]
        with pytest.raises(ValueError) as excinfo:
            operator(PypikaField("doc"), value)
        assert f"__{suffix}" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Rendered filter SQL — operator, pattern literal and threshold
# ---------------------------------------------------------------------------


class TestTrigramFilterSql:
    """Each filter renders its exact pg_trgm operator and value shape."""

    @pytest.mark.parametrize(("suffix", "sql_operator"), BOOLEAN_FILTER_OPERATORS)
    def test_boolean_filter_sql(self, suffix: str, sql_operator: str) -> None:
        operator = get_trigram_filters("title", "title")[f"title__{suffix}"]["operator"]
        sql = operator(PypikaField("title"), "word").get_sql(DEFAULT_SQL_CONTEXT)
        expected = '"title" ' + sql_operator + " 'word'"
        assert sql == expected

    @pytest.mark.parametrize(("suffix", "sql_operator"), DISTANCE_FILTER_OPERATORS)
    @pytest.mark.parametrize(
        ("value", "threshold_sql"),
        [
            pytest.param("word", "1.0", id="plain-default"),
            pytest.param(["word", 0.5], "0.5", id="compound-list"),
            pytest.param(("word", 0), "0.0", id="compound-tuple-int"),
        ],
    )
    def test_distance_filter_sql(
        self, suffix: str, sql_operator: str, value: object, threshold_sql: str
    ) -> None:
        operator = get_trigram_filters("title", "title")[f"title__{suffix}"]["operator"]
        sql = operator(PypikaField("title"), value).get_sql(DEFAULT_SQL_CONTEXT)
        expected = '"title" ' + sql_operator + " 'word'<=" + threshold_sql
        assert sql == expected


# ---------------------------------------------------------------------------
# TrigramIndex — pure definition tests
# ---------------------------------------------------------------------------


class FakeSchemaGenerator:
    """Minimal schema-generator stand-in exposing the helper methods."""

    DIALECT = "postgres"

    def _qualify_table_name(self, table_name: str, schema: str | None) -> str:
        if schema is None:
            return f'"{table_name}"'
        return f'"{schema}"."{table_name}"'

    def _get_index_name(
        self, prefix: str, model: object, field_names: list[str]
    ) -> str:
        return f"{prefix}_{type(model).__name__}_{'_'.join(field_names)}"

    def _format_index_fields(self, field_names: list[str]) -> str:
        return ", ".join(f'"{name}"' for name in field_names)


class FakeModel:
    """Minimal model stand-in with the ``_meta`` surface ``get_sql`` reads."""

    def __init__(self, db_table: str, schema: str | None = None) -> None:
        self._meta = SimpleNamespace(db_table=db_table, schema=schema)


class TestTrigramIndexDefinition:
    """``TrigramIndex`` initialization, serialization and DDL."""

    def test_registered_on_tortoise_indexes(self) -> None:
        assert tortoise_indexes.TrigramIndex is TrigramIndex

    @pytest.mark.parametrize(
        ("method", "opclass"),
        [("gin", "gin_trgm_ops"), ("gist", "gist_trgm_ops")],
    )
    def test_method_selects_opclass(self, method: str, opclass: str) -> None:
        idx = TrigramIndex(fields=("title",), method=method)
        assert idx.method == method
        assert idx.opclass == opclass

    def test_default_method_is_gin(self) -> None:
        idx = TrigramIndex(fields=("title",))
        assert idx.method == "gin"
        assert idx.opclass == "gin_trgm_ops"

    @pytest.mark.parametrize(
        "method",
        [
            pytest.param("btree", id="btree"),
            pytest.param("hash", id="hash"),
            pytest.param("GIN", id="uppercase"),
            pytest.param("", id="empty"),
            pytest.param(None, id="none"),
        ],
    )
    def test_invalid_method_raises_index_definition_error(self, method: str) -> None:
        with pytest.raises(IndexDefinitionError, match="Invalid TrigramIndex method"):
            TrigramIndex(fields=("title",), method=method)

    def test_describe_includes_method_and_opclass(self) -> None:
        idx = TrigramIndex(fields=("body",), method="gist", name="body_trgm")
        desc = idx.describe()
        assert desc["fields"] == ["body"]
        assert desc["name"] == "body_trgm"
        assert desc["method"] == "gist"
        assert desc["opclass"] == "gist_trgm_ops"

    @pytest.mark.parametrize("method", ["gin", "gist"])
    def test_deconstruct_round_trips_method(self, method: str) -> None:
        idx = TrigramIndex(fields=("body",), method=method, name="body_trgm")
        path, args, kwargs = idx.deconstruct()
        assert path.endswith(".TrigramIndex")
        assert args == []
        assert kwargs == {
            "fields": ["body"],
            "name": "body_trgm",
            "method": method,
        }
        module_path, _, class_name = path.rpartition(".")
        rebuilt_cls = getattr(import_module(module_path), class_name)
        rebuilt = rebuilt_cls(*args, **kwargs)
        assert rebuilt.method == idx.method
        assert rebuilt.opclass == idx.opclass
        assert rebuilt.field_names == idx.field_names
        assert rebuilt.name == idx.name

    def test_get_sql_gin_safe(self) -> None:
        idx = TrigramIndex(fields=("title",), name="docs_title_gin")
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("docs"), safe=True)
        assert sql == (
            'CREATE INDEX IF NOT EXISTS "docs_title_gin" ON "docs" '
            'USING gin ("title" gin_trgm_ops);'
        )

    def test_get_sql_gist_unsafe_default_name(self) -> None:
        idx = TrigramIndex(fields=("body",), method="gist")
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("docs"), safe=False)
        assert sql == (
            'CREATE INDEX "gist_FakeModel_body" ON "docs" '
            'USING gist ("body" gist_trgm_ops);'
        )

    def test_get_sql_multiple_fields_each_get_the_opclass(self) -> None:
        idx = TrigramIndex(fields=("title", "body"), name="docs_trgm")
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("docs"), safe=False)
        assert sql == (
            'CREATE INDEX "docs_trgm" ON "docs" USING gin '
            '("title" gin_trgm_ops, "body" gin_trgm_ops);'
        )

    def test_get_sql_escapes_custom_name(self) -> None:
        idx = TrigramIndex(fields=("title",), name='x"; DROP TABLE t;--')
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("docs"), safe=False)
        assert sql == (
            'CREATE INDEX "x""; DROP TABLE t;--" ON "docs" USING gin '
            '("title" gin_trgm_ops);'
        )

    @pytest.mark.parametrize("method", ["gin", "gist"])
    def test_non_postgres_dialect_raises(self, method: str) -> None:
        generator = FakeSchemaGenerator()
        generator.DIALECT = "sqlite"
        idx = TrigramIndex(fields=("title",), method=method)
        with pytest.raises(IndexDefinitionError, match="PostgreSQL-only"):
            idx.get_sql(generator, FakeModel("docs"), safe=True)


# ---------------------------------------------------------------------------
# Live PostgreSQL — schema creation and index opclasses
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db")
class TestTrigramIndexLive:
    """Schema creation emits and creates both pg_trgm operator classes."""

    def test_schema_sql_contains_both_trigram_opclasses(self) -> None:
        ddl = get_schema_sql(Tortoise.get_connection("default"), safe=True)
        assert f'"{GIN_INDEX}"' in ddl
        assert f'"{GIST_INDEX}"' in ddl
        assert 'USING gin ("title" gin_trgm_ops)' in ddl
        assert 'USING gist ("body" gist_trgm_ops)' in ddl

    async def test_created_indexes_use_trigram_opclasses(self) -> None:
        _affected, rows = await Tortoise.get_connection("default").execute_query(
            "SELECT indexname, indexdef FROM pg_indexes "
            f"WHERE tablename = '{TABLE}' "
            f"AND indexname IN ('{GIN_INDEX}', '{GIST_INDEX}')"
        )
        indexdefs = {row["indexname"]: row["indexdef"] for row in rows}
        assert set(indexdefs) == {GIN_INDEX, GIST_INDEX}
        assert "USING gin" in indexdefs[GIN_INDEX]
        assert "gin_trgm_ops" in indexdefs[GIN_INDEX]
        assert "USING gist" in indexdefs[GIST_INDEX]
        assert "gist_trgm_ops" in indexdefs[GIST_INDEX]


# ---------------------------------------------------------------------------
# Live PostgreSQL — boolean similarity filters and session GUC threshold
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db", "_seeded")
class TestTrigramBooleanFiltersLive:
    """The four boolean filters against real rows, thresholds and nulls."""

    async def test_trigram_similarity_matches_above_default_threshold(self) -> None:
        """``%`` at default threshold 0.3 keeps rows 1 (1.0) and 2 (0.364)."""
        assert await _matching_ids("title", "trigram_similarity", "word") == [1, 2]

    async def test_similarity_threshold_guc_changes_matches(self) -> None:
        """``SET LOCAL`` raises ``%`` above row 2's 0.364 similarity."""
        async with in_transaction() as conn:
            await conn.execute_query("SET LOCAL pg_trgm.similarity_threshold = 0.5")
            inside = await _matching_ids("title", "trigram_similarity", "word")
        assert inside == [1]
        assert await _matching_ids("title", "trigram_similarity", "word") == [1, 2]

    @pytest.mark.parametrize(
        ("suffix", "pattern", "expected_ids"),
        [
            pytest.param("word_similarity", "word", [1], id="word-forward"),
            pytest.param(
                "word_similarity_commutator", "word", [1, 2], id="word-commutator"
            ),
            pytest.param(
                "word_similarity", "two words", [1, 2], id="two-words-forward"
            ),
            pytest.param(
                "word_similarity_commutator",
                "two words",
                [2],
                id="two-words-commutator",
            ),
            pytest.param(
                "strict_word_similarity", "word", [1], id="strict-word-forward"
            ),
            pytest.param(
                "strict_word_similarity",
                "two words",
                [1, 2],
                id="strict-two-words-forward",
            ),
        ],
    )
    async def test_similarity_operators_and_directions(
        self, suffix: str, pattern: str, expected_ids: list[int]
    ) -> None:
        assert await _matching_ids("title", suffix, pattern) == expected_ids

    @pytest.mark.parametrize("suffix", BOOLEAN_FILTERS)
    async def test_compound_value_on_boolean_filter_raises(self, suffix: str) -> None:
        with pytest.raises(ValueError, match="plain pattern string"):
            await TrigramDoc.filter(**{f"title__{suffix}": ["word", 0.5]}).all()

    @pytest.mark.parametrize(
        "pattern",
        [
            pytest.param("'); DROP TABLE test_trigram_docs; --", id="sql-injection"),
            pytest.param("x" * 4096, id="oversized"),
        ],
    )
    async def test_hostile_patterns_are_parameterized(self, pattern: str) -> None:
        sql = TrigramDoc.filter(title__trigram_similarity=pattern).sql()
        assert "DROP TABLE" not in sql
        rows = await TrigramDoc.filter(title__trigram_similarity=pattern)
        assert [row.id for row in rows] == []
        assert await TrigramDoc.all().count() == len(SEED_ROWS)

    async def test_standard_filters_still_query_text_column(self) -> None:
        assert [
            row.id
            for row in await TrigramDoc.filter(title__icontains="two").order_by("id")
        ] == [2]
        assert [
            row.id for row in await TrigramDoc.filter(title__in=["word"]).order_by("id")
        ] == [1]
        assert [
            row.id for row in await TrigramDoc.filter(title__isnull=True).order_by("id")
        ] == [4]
        assert [
            row.id
            for row in await TrigramDoc.filter(title__not_isnull=True).order_by("id")
        ] == [1, 2, 3]


# ---------------------------------------------------------------------------
# Live PostgreSQL — every text-backed field reaches its pg_trgm column
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db", "_seeded")
class TestTrigramTextBackedFieldsLive:
    """Filters dispatch through extended, citext, URL and enum text columns."""

    @pytest.mark.parametrize(
        ("field_name", "suffix", "value", "expected_ids"),
        [
            pytest.param(
                "slug",
                "word_similarity",
                "word",
                [1],
                id="extended-charfield",
            ),
            pytest.param("note", "word_similarity", "word", [1], id="citext"),
            pytest.param(
                "url",
                "similarity_distance",
                ["https://two-words.example/", 0.05],
                [2],
                id="url",
            ),
            pytest.param(
                "kind",
                "similarity_distance",
                ["two words!", 0.5],
                [2],
                id="char-enum-pattern-not-a-member",
            ),
        ],
    )
    async def test_text_backed_field_filters_through_its_column(
        self,
        field_name: str,
        suffix: str,
        value: object,
        expected_ids: list[int],
    ) -> None:
        assert await _matching_ids(field_name, suffix, value) == expected_ids


# ---------------------------------------------------------------------------
# Live PostgreSQL — distance filters, plain vs compound threshold
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db", "_seeded")
class TestTrigramDistanceFiltersLive:
    """Every distance filter returns non-null rows by default and applies thresholds."""

    @pytest.mark.parametrize("suffix", DISTANCE_FILTERS)
    async def test_plain_pattern_keeps_every_non_null_row(self, suffix: str) -> None:
        """Default threshold 1.0 admits every non-null row, excluding the null."""
        assert await _matching_ids("title", suffix, "word") == [1, 2, 3]

    @pytest.mark.parametrize(
        ("suffix", "threshold", "expected_ids"),
        [
            pytest.param("similarity_distance", 0.7, [1, 2], id="<->-0.7"),
            pytest.param("similarity_distance", 0.5, [1], id="<->-0.5"),
            pytest.param("word_similarity_distance", 0.7, [1, 2], id="<<->-0.7"),
            pytest.param("word_similarity_distance", 0.5, [1], id="<<->-0.5"),
            pytest.param(
                "word_similarity_distance_commutator",
                0.5,
                [1, 2],
                id="<->>-0.5",
            ),
            pytest.param(
                "word_similarity_distance_commutator",
                0.1,
                [1],
                id="<->>-0.1",
            ),
            pytest.param(
                "strict_word_similarity_distance", 0.7, [1, 2], id="<<<->-0.7"
            ),
            pytest.param("strict_word_similarity_distance", 0.5, [1], id="<<<->-0.5"),
            pytest.param(
                "strict_word_similarity_distance_commutator",
                0.5,
                [1, 2],
                id="<->>>-0.5",
            ),
            pytest.param(
                "strict_word_similarity_distance_commutator",
                0.3,
                [1],
                id="<->>>-0.3",
            ),
        ],
    )
    async def test_compound_value_applies_the_threshold(
        self, suffix: str, threshold: float, expected_ids: list[int]
    ) -> None:
        assert await _matching_ids("title", suffix, ["word", threshold]) == expected_ids


# ---------------------------------------------------------------------------
# Annotate builders — SQL rendering and live values
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db")
class TestTrigramAnnotationSql:
    """Builders render as SQL functions with the column and a bound pattern."""

    @pytest.mark.parametrize(
        ("builder", "sql_name"),
        [
            pytest.param(similarity, "SIMILARITY", id="similarity"),
            pytest.param(word_similarity, "WORD_SIMILARITY", id="word-similarity"),
            pytest.param(
                strict_word_similarity,
                "STRICT_WORD_SIMILARITY",
                id="strict-word-similarity",
            ),
        ],
    )
    def test_builder_renders_column_and_parameterized_pattern(
        self, builder: Callable[[object, object], object], sql_name: str
    ) -> None:
        sql = TrigramDoc.annotate(score=builder("title", "word")).sql()
        assert f'{sql_name}("title",$1)' in sql
        assert '"word"' not in sql

    def test_similarity_accepts_a_field_reference_as_pattern(self) -> None:
        sql = TrigramDoc.annotate(score=similarity("title", F("body"))).sql()
        assert 'SIMILARITY("title","body")' in sql

    def test_show_trgm_renders_the_column(self) -> None:
        sql = TrigramDoc.filter(id=1).annotate(grams=show_trgm("title")).sql()
        assert 'SHOW_TRGM("title")' in sql


@pytest.mark.usefixtures("_db", "_seeded")
class TestTrigramAnnotationsLive:
    """Annotation values are numeric/filterable, asymmetric where documented."""

    @pytest.mark.parametrize(
        ("builder", "pattern", "threshold", "expected_ids", "expected_scores"),
        [
            pytest.param(
                similarity,
                "word",
                0.3,
                [1, 2],
                [1.0, 0.3636],
                id="similarity",
            ),
            pytest.param(
                word_similarity,
                "word",
                0.5,
                [1],
                [1.0],
                id="word-similarity",
            ),
            pytest.param(
                strict_word_similarity,
                "two words",
                0.5,
                [1, 2],
                [0.5714, 1.0],
                id="strict-word-similarity",
            ),
        ],
    )
    async def test_numeric_annotation_is_filterable_by_score_gte(
        self,
        builder: Callable[[object, object], object],
        pattern: str,
        threshold: float,
        expected_ids: list[int],
        expected_scores: list[float],
    ) -> None:
        rows = await (
            TrigramDoc.annotate(score=builder("title", pattern))
            .filter(score__gte=threshold)
            .order_by("id")
        )
        assert [row.id for row in rows] == expected_ids
        assert all(isinstance(row.score, float) for row in rows)
        assert [row.score for row in rows] == pytest.approx(expected_scores, abs=0.01)

    async def test_word_similarity_annotation_is_asymmetric(self) -> None:
        rows = await (
            TrigramDoc.filter(id__in=[1, 2])
            .annotate(score=word_similarity("title", "word"))
            .order_by("id")
        )
        assert [row.id for row in rows] == [1, 2]
        assert rows[0].score == pytest.approx(1.0, abs=0.01)
        assert rows[1].score == pytest.approx(0.4, abs=0.01)

        reverse = await TrigramDoc.filter(id=1).annotate(
            score=word_similarity("title", "two words")
        )
        assert len(reverse) == 1
        assert reverse[0].score == pytest.approx(0.8, abs=0.01)

    async def test_show_trgm_annotation_returns_a_non_empty_list(self) -> None:
        rows = await TrigramDoc.filter(id=1).annotate(grams=show_trgm("title"))
        assert len(rows) == 1
        grams = rows[0].grams
        assert isinstance(grams, list)
        assert grams
        assert "wor" in grams

    async def test_show_trgm_annotation_on_null_column_is_null(self) -> None:
        rows = await TrigramDoc.filter(id=4).annotate(grams=show_trgm("title"))
        assert len(rows) == 1
        assert rows[0].grams is None
