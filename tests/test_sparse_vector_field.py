"""Tests for SparseVectorField against live PostgreSQL (pgvector sparsevec(N)).

The Python value is a 1-based ``dict[int, float]``; the database stores a
pgvector ``sparsevec(N)`` literal ``"{index:value,...}/N"``.  Unit cases pin the
text codec and validation contract; the integration cases run the real field,
the asyncpg codec and the pgvector distance operators against ``postgres-ext``.
"""

from collections.abc import AsyncGenerator
from typing import cast

import pytest

import tortoise.filters as filters_mod
import tortoise_extended  # noqa: F401 — apply patches
from tortoise import Tortoise, fields
from tortoise.models import Model

from tortoise_extended.exceptions import VectorFieldError
from tortoise_extended.fields import SparseVectorField
from tortoise_extended.fields.sparse_vector import (
    SparseVectorInput,
    SparseVectorValue,
    format_sparsevec,
    parse_sparsevec,
    validate_sparse_vector,
)
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Configuration — a database-backed module, skipped without the Docker PG
# ---------------------------------------------------------------------------

DB_URL = database_url()
TABLE = "pgvec_sparse_docs"
DIMENSIONS = 4

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# ---------------------------------------------------------------------------
# Test model
# ---------------------------------------------------------------------------


class SparseDoc(Model):
    """A document with a nullable 4-dimensional sparse vector column."""

    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=50)
    sparse = SparseVectorField(dimensions=DIMENSIONS, null=True)

    class Meta:
        table = TABLE


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise against the live test database and own our table."""
    await Tortoise.init(db_url=DB_URL, modules={"models": [__name__]})
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    await Tortoise.generate_schemas()
    yield
    await conn.execute_query(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean(_db: None) -> AsyncGenerator[None]:
    """Start every integration test from an empty table."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {TABLE} RESTART IDENTITY")
    yield


# ---------------------------------------------------------------------------
# Validation — unit
# ---------------------------------------------------------------------------


class TestSparseVectorValidation:
    """``validate_sparse_vector`` / ``to_db_value`` reject bad mappings."""

    @pytest.mark.parametrize("dimensions", [0, -1, True, False, 4.0])
    def test_dimensions_must_be_positive(self, dimensions: int) -> None:
        with pytest.raises(ValueError, match="must be >= 1"):
            SparseVectorField(dimensions=dimensions)

    def test_to_python_value_rejects_invalid_mapping(self) -> None:
        """A native dict crossing the boundary is revalidated."""
        field = SparseVectorField(dimensions=DIMENSIONS)
        with pytest.raises(VectorFieldError, match="outside"):
            field.to_python_value({0: 0.5})
        with pytest.raises(VectorFieldError, match="positive ints"):
            field.to_python_value({"1": 0.5})
        bad = cast(SparseVectorValue, {1: float("nan")})
        with pytest.raises(VectorFieldError, match="finite"):
            field.to_python_value(bad)

    @pytest.mark.parametrize(
        "value",
        [[0.1, 0.2], (0.1, 0.2), "1:0.5"],
        ids=["list", "tuple", "str"],
    )
    def test_non_dict_rejected(self, value: SparseVectorInput) -> None:
        with pytest.raises(VectorFieldError, match="expected a dict"):
            validate_sparse_vector(value, DIMENSIONS)

    @pytest.mark.parametrize(
        ("mapping", "match"),
        [
            ({0: 1.0}, "outside 1..4"),
            ({5: 1.0}, "outside 1..4"),
            ({-1: 1.0}, "outside 1..4"),
            ({True: 1.0}, "positive ints"),
            ({"1": 1.0}, "positive ints"),
            ({1: float("inf")}, "finite"),
            ({1: float("nan")}, "finite"),
            ({1: "0.5"}, "must be a number"),
            ({1: True}, "must be a number"),
        ],
        ids=[
            "key-zero",
            "key-over-dimensions",
            "key-negative",
            "key-bool",
            "key-str",
            "value-inf",
            "value-nan",
            "value-str",
            "value-bool",
        ],
    )
    def test_invalid_mapping_rejected(
        self, mapping: SparseVectorInput, match: str
    ) -> None:
        with pytest.raises(VectorFieldError, match=match):
            validate_sparse_vector(mapping, DIMENSIONS)

    def test_error_names_bound_field(self) -> None:
        field = SparseVectorField(dimensions=DIMENSIONS)
        field.model_field_name = "sparse"
        with pytest.raises(
            VectorFieldError, match=r"^sparse: sparse vector index 5 is outside 1\.\.4$"
        ):
            field.to_db_value({5: 1.0}, None)

    def test_validate_coerces_values_to_float(self) -> None:
        validated = validate_sparse_vector({1: 2}, DIMENSIONS)
        assert validated == {1: 2.0}
        assert isinstance(validated[1], float)

    def test_to_db_value_uses_pgvector_literal(self) -> None:
        field = SparseVectorField(dimensions=DIMENSIONS)
        assert field.to_db_value({1: 0.5, 4: -1.25}, None) == "{1:0.5,4:-1.25}/4"

    def test_to_db_value_none_passes_through(self) -> None:
        assert SparseVectorField(dimensions=DIMENSIONS).to_db_value(None, None) is None


# ---------------------------------------------------------------------------
# Text literal codec — format / parse unit cases
# ---------------------------------------------------------------------------


class TestSparseVectorTextFormat:
    """The ``"{index:value,...}/N"`` literal codec."""

    def test_format_1_based_mapping(self) -> None:
        assert format_sparsevec({1: 0.5, 7: 1.25}, 10) == "{1:0.5,7:1.25}/10"

    def test_format_sorts_indices_ascending(self) -> None:
        assert format_sparsevec({7: 1.25, 1: 0.5}, 10) == "{1:0.5,7:1.25}/10"

    def test_format_empty_mapping(self) -> None:
        assert format_sparsevec({}, DIMENSIONS) == "{}/4"

    @pytest.mark.parametrize(
        "mapping",
        [{0: 1.0}, {5: 1.0}, {1: float("inf")}, {1: float("nan")}, {1: True}],
        ids=["key-zero", "key-over", "inf", "nan", "bool-value"],
    )
    def test_format_rejects_invalid_mapping(self, mapping: dict[int, float]) -> None:
        with pytest.raises(VectorFieldError):
            format_sparsevec(mapping, DIMENSIONS)

    def test_parse_1_based_mapping(self) -> None:
        assert parse_sparsevec("{1:0.5,7:1.25}/10") == {1: 0.5, 7: 1.25}

    def test_parse_empty_mapping(self) -> None:
        assert parse_sparsevec("{}/4") == {}

    def test_parse_ignores_whitespace_around_tokens(self) -> None:
        assert parse_sparsevec(" { 1 : 0.5 , 7 : 1.25 }/10 ") == {1: 0.5, 7: 1.25}

    def test_format_parse_round_trip(self) -> None:
        values = {2: -0.25, 4: 3.5}
        assert parse_sparsevec(format_sparsevec(values, DIMENSIONS)) == values

    @pytest.mark.parametrize(
        "text",
        [
            "1:0.5",
            "{1:0.5}",
            "{1:0.5}/",
            "{1:0.5}/abc",
            "{1:0.5}/0",
            "[1,0.5]/4",
            "{1}/4",
            "{a:0.5}/4",
            "{1:x}/4",
            "{0:0.5}/4",
            "{5:0.5}/4",
            "{1:inf}/4",
            "{1:nan}/4",
        ],
        ids=[
            "no-suffix",
            "no-dimension-suffix",
            "empty-dimensions",
            "non-numeric-dimensions",
            "zero-dimensions",
            "not-brace-wrapped",
            "missing-colon",
            "bad-index",
            "bad-value",
            "index-zero",
            "index-over-dimensions",
            "value-inf",
            "value-nan",
        ],
    )
    def test_parse_malformed_raises_vector_field_error(self, text: str) -> None:
        with pytest.raises(VectorFieldError):
            parse_sparsevec(text)

    def test_parse_error_names_the_payload(self) -> None:
        with pytest.raises(VectorFieldError) as excinfo:
            parse_sparsevec("{1}/4")
        assert "'{1}/4'" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Filter map — unit
# ---------------------------------------------------------------------------


class TestSparseVectorFilterMap:
    """``get_filters_for_field`` dispatches to the sparse-vector filter map."""

    def test_map_contains_exactly_sparse_operators(self) -> None:
        filters = filters_mod.get_filters_for_field(
            "sparse", SparseVectorField(dimensions=DIMENSIONS), "sparse"
        )
        assert set(filters) == {
            "sparse",
            "sparse__isnull",
            "sparse__not_isnull",
            "sparse__l1_distance",
            "sparse__l2_distance",
            "sparse__cosine_distance",
            "sparse__inner_product",
        }

    @pytest.mark.parametrize("metric", ["hamming_distance", "jaccard_distance"])
    def test_bit_only_metrics_absent(self, metric: str) -> None:
        filters = filters_mod.get_filters_for_field(
            "sparse", SparseVectorField(dimensions=DIMENSIONS), "sparse"
        )
        assert f"sparse__{metric}" not in filters


# ---------------------------------------------------------------------------
# Integration — live PostgreSQL + pgvector
# ---------------------------------------------------------------------------


class TestSparseVectorRoundTrip:
    """Write/read round-trips through the real sparsevec column and codec."""

    pytestmark = pytest.mark.usefixtures("_clean")

    async def test_round_trip_one_based_mapping(self) -> None:
        created = await SparseDoc.create(name="mapping", sparse={1: 0.5, 4: -1.25})
        fetched = await SparseDoc.get(id=created.id)
        assert fetched.sparse == {1: 0.5, 4: -1.25}

    async def test_round_trip_empty_mapping(self) -> None:
        created = await SparseDoc.create(name="empty", sparse={})
        fetched = await SparseDoc.get(id=created.id)
        assert fetched.sparse == {}

    async def test_round_trip_null(self) -> None:
        created = await SparseDoc.create(name="null", sparse=None)
        fetched = await SparseDoc.get(id=created.id)
        assert fetched.sparse is None


class TestSparseVectorModelValidation:
    """The model boundary rejects invalid mappings before any SQL is sent."""

    pytestmark = pytest.mark.usefixtures("_clean")

    @pytest.mark.parametrize(
        "bad",
        [{0: 1.0}, {5: 1.0}, {True: 1.0}, {"1": 1.0}, {1: float("nan")}, [0.1]],
        ids=[
            "key-zero",
            "key-over-dimensions",
            "key-bool",
            "key-str",
            "value-nan",
            "non-dict",
        ],
    )
    async def test_create_rejects_before_sql(self, bad: SparseVectorInput) -> None:
        with pytest.raises(VectorFieldError):
            await SparseDoc.create(name="bad", sparse=cast(SparseVectorValue, bad))
        assert await SparseDoc.all().count() == 0

    async def test_filter_mapping_outside_dimensions_raises(self) -> None:
        with pytest.raises(VectorFieldError, match="outside 1..4"):
            await SparseDoc.filter(sparse__l2_distance={5: 1.0})


_SEED_ROWS: tuple[tuple[str, dict[int, float]], ...] = (
    ("alpha", {1: 1.0}),
    ("gamma", {1: 1.5}),
    ("beta", {1: 2.0, 2: 2.0}),
    ("omega", {1: -1.0}),
)


async def _seed_sparse_docs() -> None:
    for name, mapping in _SEED_ROWS:
        await SparseDoc.create(name=name, sparse=mapping)


class TestSparseVectorDistanceFilters:
    """``<+>``, ``<->``, ``<=>`` and ``<#>`` through the live sparsevec column."""

    pytestmark = pytest.mark.usefixtures("_clean")

    @pytest.mark.parametrize(
        ("operator", "query", "expected"),
        [
            ("__l1_distance", {1: 1.0}, {"alpha", "gamma"}),
            ("__l1_distance", "{1:1.0}/4", {"alpha", "gamma"}),
            ("__l1_distance", [{1: 1.0}, 0.25], {"alpha"}),
            ("__l2_distance", {1: 1.0}, {"alpha", "gamma"}),
            ("__l2_distance", "{1:1.0}/4", {"alpha", "gamma"}),
            ("__l2_distance", [{1: 1.0}, 0.25], {"alpha"}),
            ("__cosine_distance", {1: 1.0}, {"alpha", "gamma", "beta"}),
            ("__cosine_distance", "{1:1.0}/4", {"alpha", "gamma", "beta"}),
            ("__cosine_distance", [{1: 1.0}, 0.1], {"alpha", "gamma"}),
            ("__inner_product", {1: 1.0}, {"alpha", "gamma", "beta"}),
            ("__inner_product", "{1:1.0}/4", {"alpha", "gamma", "beta"}),
            ("__inner_product", [{1: 1.0}, 1.2], {"gamma", "beta"}),
        ],
        ids=[
            "l1-dict",
            "l1-literal",
            "l1-compound",
            "l2-dict",
            "l2-literal",
            "l2-compound",
            "cosine-dict",
            "cosine-literal",
            "cosine-compound",
            "inner-dict",
            "inner-literal",
            "inner-compound",
        ],
    )
    async def test_distance_filter_returns_matching_rows(
        self,
        operator: str,
        query: dict[int, float] | str | list[dict[int, float] | float],
        expected: set[str],
    ) -> None:
        await _seed_sparse_docs()
        rows = await SparseDoc.filter(**{f"sparse{operator}": query})
        assert {row.name for row in rows} == expected

    async def test_bare_equality_raises(self) -> None:
        await _seed_sparse_docs()
        with pytest.raises(
            VectorFieldError, match="Bare equality filters are not supported"
        ):
            await SparseDoc.filter(sparse={1: 1.0})

    async def test_isnull_filter_matches_null_row(self) -> None:
        await SparseDoc.create(name="null-row", sparse=None)
        await SparseDoc.create(name="value-row", sparse={1: 1.0})
        rows = await SparseDoc.filter(sparse__isnull=True)
        assert [row.name for row in rows] == ["null-row"]
