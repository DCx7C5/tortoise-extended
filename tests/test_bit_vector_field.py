"""Tests for BitVectorField against live PostgreSQL (native ``bit(N)``).

The Python value is a ``'0'``/``'1'`` string of exactly ``dimensions``
characters; asyncpg's native ``BitString`` is translated at the field boundary.
Unit cases pin validation and the ``BitString`` unwrapping; integration cases
exercise the real column and pgvector's ``<~>`` / ``<%>`` operators.
"""

from collections.abc import AsyncGenerator

import pytest
from asyncpg.types import BitString

import tortoise.filters as filters_mod
import tortoise_extended  # noqa: F401 — apply patches
from tortoise import Tortoise, fields
from tortoise.models import Model

from tortoise_extended.exceptions import VectorFieldError
from tortoise_extended.fields import BitVectorField
from tortoise_extended.fields.bit_vector import to_bitstring
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Configuration — a database-backed module, skipped without the Docker PG
# ---------------------------------------------------------------------------

DB_URL = database_url()
TABLE = "pgvec_bit_docs"
DIMENSIONS = 4

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# ---------------------------------------------------------------------------
# Test model
# ---------------------------------------------------------------------------


class BitDoc(Model):
    """A document with a nullable 4-bit vector column."""

    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=50)
    bits = BitVectorField(dimensions=DIMENSIONS, null=True)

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
# Field and BitString boundary — unit
# ---------------------------------------------------------------------------


class TestBitVectorFieldUnit:
    """Column type, validation and the asyncpg ``BitString`` boundary."""

    def test_postgres_sql_type(self) -> None:
        field = BitVectorField(dimensions=DIMENSIONS)
        assert field.get_for_dialect("postgres", "SQL_TYPE") == "bit(4)"

    @pytest.mark.parametrize("dimensions", [0, -1, True, False, 4.0])
    def test_dimensions_must_be_positive(self, dimensions: int) -> None:
        with pytest.raises(ValueError, match="must be >= 1"):
            BitVectorField(dimensions=dimensions)

    def test_to_db_value_wraps_in_bitstring(self) -> None:
        result = BitVectorField(dimensions=DIMENSIONS).to_db_value("0011", None)
        assert isinstance(result, BitString)
        assert result == BitString.from_int(0b0011, DIMENSIONS)

    def test_to_db_value_none_passes_through(self) -> None:
        assert BitVectorField(dimensions=DIMENSIONS).to_db_value(None, None) is None

    @pytest.mark.parametrize(
        ("value", "match"),
        [
            ("", "must not be empty"),
            ("101", r"expected a bit string with 4 bits, got 3"),
            ("10101", r"expected a bit string with 4 bits, got 5"),
            ("10x1", "may contain only '0' and '1'"),
            ("10 1", "may contain only '0' and '1'"),
        ],
        ids=["empty", "short", "long", "non-binary", "space"],
    )
    def test_invalid_bit_string_rejected(self, value: str, match: str) -> None:
        field = BitVectorField(dimensions=DIMENSIONS)
        with pytest.raises(VectorFieldError, match=match):
            field.to_db_value(value, None)

    def test_error_names_bound_field(self) -> None:
        field = BitVectorField(dimensions=DIMENSIONS)
        field.model_field_name = "bits"
        with pytest.raises(
            VectorFieldError,
            match=r"^bits: expected a bit string with 4 bits, got 3$",
        ):
            field.to_db_value("101", None)

    def test_to_python_value_unwraps_bitstring_keeping_leading_zeros(self) -> None:
        field = BitVectorField(dimensions=5)
        raw = BitString.from_int(0b00110, 5)
        # BitString.as_string() groups bits ("0011 0"); the field strips spaces.
        assert raw.as_string() == "0011 0"
        assert field.to_python_value(raw) == "00110"

    def test_to_python_value_string_passthrough(self) -> None:
        field = BitVectorField(dimensions=DIMENSIONS)
        assert field.to_python_value("0011") == "0011"

    def test_to_python_value_none(self) -> None:
        assert BitVectorField(dimensions=DIMENSIONS).to_python_value(None) is None

    def test_to_bitstring_wraps_bits(self) -> None:
        assert to_bitstring("0011", DIMENSIONS) == BitString.from_int(
            0b0011, DIMENSIONS
        )

    def test_to_bitstring_accepts_bitstring_and_strips_grouping_spaces(self) -> None:
        raw = BitString.from_int(0b00110, 5)
        assert to_bitstring(raw, 5) == raw


# ---------------------------------------------------------------------------
# Filter map — unit
# ---------------------------------------------------------------------------


class TestBitVectorFilterMap:
    """``get_filters_for_field`` dispatches to the bit-vector filter map."""

    def test_map_contains_exactly_bit_operators(self) -> None:
        filters = filters_mod.get_filters_for_field(
            "bits", BitVectorField(dimensions=DIMENSIONS), "bits"
        )
        assert set(filters) == {
            "bits",
            "bits__not",
            "bits__isnull",
            "bits__not_isnull",
            "bits__hamming_distance",
            "bits__jaccard_distance",
        }

    @pytest.mark.parametrize(
        "metric",
        ["l1_distance", "l2_distance", "cosine_distance", "inner_product"],
    )
    def test_vector_metrics_absent(self, metric: str) -> None:
        filters = filters_mod.get_filters_for_field(
            "bits", BitVectorField(dimensions=DIMENSIONS), "bits"
        )
        assert f"bits__{metric}" not in filters


# ---------------------------------------------------------------------------
# Integration — live PostgreSQL
# ---------------------------------------------------------------------------


class TestBitVectorRoundTrip:
    """Write/read round-trips through the real ``bit(N)`` column."""

    pytestmark = pytest.mark.usefixtures("_clean")

    @pytest.mark.parametrize(
        "bits",
        ["0011", "1010", "0000", "1111"],
        ids=["leading-zeros", "alternating", "all-zeros", "all-ones"],
    )
    async def test_round_trip_preserves_bits(self, bits: str) -> None:
        created = await BitDoc.create(name="bits", bits=bits)
        fetched = await BitDoc.get(id=created.id)
        assert fetched.bits == bits
        assert len(fetched.bits) == DIMENSIONS

    async def test_round_trip_null(self) -> None:
        created = await BitDoc.create(name="null", bits=None)
        fetched = await BitDoc.get(id=created.id)
        assert fetched.bits is None


class TestBitVectorModelValidation:
    """The model boundary rejects invalid bit strings before any SQL is sent."""

    pytestmark = pytest.mark.usefixtures("_clean")

    @pytest.mark.parametrize(
        ("bits", "match"),
        [
            ("", "must not be empty"),
            ("101", "expected a bit string with 4 bits, got 3"),
            ("10101", "expected a bit string with 4 bits, got 5"),
            ("10x1", "may contain only '0' and '1'"),
        ],
        ids=["empty", "short", "long", "non-binary"],
    )
    async def test_create_rejects_before_sql(self, bits: str, match: str) -> None:
        with pytest.raises(VectorFieldError, match=match):
            await BitDoc.create(name="bad", bits=bits)
        assert await BitDoc.all().count() == 0

    async def test_filter_query_wrong_length_raises(self) -> None:
        with pytest.raises(
            VectorFieldError, match="expected a bit string with 4 bits, got 3"
        ):
            await BitDoc.filter(bits__hamming_distance="101")


_BIT_ROWS: tuple[tuple[str, str], ...] = (
    ("a", "1010"),
    ("b", "1000"),
    ("c", "0101"),
    ("d", "0000"),
)


async def _seed_bit_docs() -> None:
    for name, bits in _BIT_ROWS:
        await BitDoc.create(name=name, bits=bits)


class TestBitVectorDistanceFilters:
    """``<~>`` (Hamming) and ``<%>`` (Jaccard) through the live ``bit`` column."""

    pytestmark = pytest.mark.usefixtures("_clean")

    @pytest.mark.parametrize(
        ("operator", "query", "expected"),
        [
            ("__hamming_distance", "1010", {"a", "b"}),
            ("__hamming_distance", ["1010", 2.5], {"a", "b", "d"}),
            ("__jaccard_distance", "1010", {"a", "b", "c", "d"}),
            ("__jaccard_distance", ["1010", 0.4], {"a"}),
        ],
        ids=[
            "hamming-plain",
            "hamming-compound",
            "jaccard-plain",
            "jaccard-compound",
        ],
    )
    async def test_distance_filter_returns_matching_rows(
        self, operator: str, query: str | list[str | float], expected: set[str]
    ) -> None:
        await _seed_bit_docs()
        rows = await BitDoc.filter(**{f"bits{operator}": query})
        assert {row.name for row in rows} == expected


class TestBitVectorEqualityFilters:
    """Exact equality (``=``) and inequality (``__not``) on the bit column."""

    pytestmark = pytest.mark.usefixtures("_clean")

    async def test_bare_equality_returns_exact_match(self) -> None:
        await _seed_bit_docs()
        rows = await BitDoc.filter(bits="1010")
        assert [row.name for row in rows] == ["a"]

    async def test_not_filter_excludes_exact_match(self) -> None:
        await _seed_bit_docs()
        rows = await BitDoc.filter(bits__not="1010")
        assert {row.name for row in rows} == {"b", "c", "d"}


class TestBitVectorNullFilters:
    """``isnull`` / ``not_isnull`` distinguish NULL from all-zero bits."""

    pytestmark = pytest.mark.usefixtures("_clean")

    async def test_isnull_selects_null_row(self) -> None:
        await BitDoc.create(name="null-row", bits=None)
        await BitDoc.create(name="zero-row", bits="0000")
        rows = await BitDoc.filter(bits__isnull=True)
        assert [row.name for row in rows] == ["null-row"]

    async def test_not_isnull_selects_non_null_rows(self) -> None:
        await BitDoc.create(name="null-row", bits=None)
        await BitDoc.create(name="zero-row", bits="0000")
        rows = await BitDoc.filter(bits__not_isnull=True)
        assert [row.name for row in rows] == ["zero-row"]
