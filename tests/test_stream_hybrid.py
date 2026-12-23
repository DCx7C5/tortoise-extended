"""Stream + vector hybrid: ``TimeSeriesModel`` + ``VectorField`` on a hypertable.

Proves the "Stream + vector hybrid" section of ``docs/api/time-series.md``
against the real docker stack (``docker-compose.dev.yml``): PostgreSQL 18 with
pgvector and TimescaleDB on ``127.0.0.1:5434``.  The DSN honours
``TORTOISE_TEST_DB``; an unreachable target skips the module through
``tests/_pg_env.py``.

A time-series subclass carries an ``embedding`` vector column; the table is
created by raw DDL with a composite primary key covering both partitioning
columns (``id, created_at, stream_id``), converted into a hypertable by
``setup()`` and indexed with HNSW.  Nearest neighbours are then queried inside
a time + stream window via a ``CosineDistance`` annotation.

Run with: uv run pytest tests/test_stream_hybrid.py -v
"""

import math
from collections.abc import AsyncGenerator, Sequence
from datetime import UTC, datetime, timedelta

import pytest
from pypika_tortoise.terms import ValueWrapper
from tortoise import Tortoise, connections, fields
from tortoise.transactions import in_transaction

from tests._pg_env import database_url, pg_skip_reason
from tortoise_extended import CosineDistance, VectorField
from tortoise_extended.models import TimeSeriesModel
from tortoise_extended.timescale.hypertable import HypertableManager

# ---------------------------------------------------------------------------
# Config — skip entire module if PostgreSQL is not available
# ---------------------------------------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)

TABLE = "test_stream_hybrid"
HNSW_INDEX = f"{TABLE}_embedding_hnsw"

#: Start of the queried time window (also the base for every seeded timestamp).
WINDOW_START = datetime(2026, 1, 1, tzinfo=UTC)

#: The query vector the nearest-neighbour test searches for.
QUERY_VECTOR = [1.0, 0.0, 0.0]

#: (id, offset from WINDOW_START, stream_id, embedding)
#:
#: Rows 1-4 are inside the window / stream 1.  Row 5 is a stream-1 exact match
#: two days BEFORE the window and row 6 is an exact match in stream 2 at the
#: same time as row 2 — both outrank every in-window row when the wrong filter
#: is applied, so their absence from the result is the filter proof.
SEED_ROWS: list[tuple[int, timedelta, int, list[float]]] = [
    (1, timedelta(hours=0), 1, [1.0, 0.0, 0.0]),
    (2, timedelta(hours=1), 1, [10.0, 0.1, 0.0]),
    (3, timedelta(hours=2), 1, [0.0, 1.0, 0.0]),
    (4, timedelta(hours=3), 1, [0.9, 0.9, 0.0]),
    (5, timedelta(hours=-48), 1, [1.0, 0.0, 0.0]),
    (6, timedelta(hours=1), 2, [1.0, 0.0, 0.0]),
]

#: Embeddings by row id, for computing expected distances in Python.
EMBEDDINGS: dict[int, list[float]] = {row[0]: row[3] for row in SEED_ROWS}

CREATE_TABLE_SQL = f"""
    CREATE TABLE {TABLE} (
        id BIGINT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        stream_id INT NOT NULL,
        value DOUBLE PRECISION NOT NULL,
        embedding vector(3) NOT NULL,
        PRIMARY KEY (id, created_at, stream_id)
    )
"""

CREATE_HNSW_SQL = f"""
    CREATE INDEX {HNSW_INDEX}
    ON {TABLE} USING hnsw (embedding vector_cosine_ops)
"""


# ---------------------------------------------------------------------------
# Model — TimeSeriesModel + VectorField, as documented
# ---------------------------------------------------------------------------


class StreamHybrid(TimeSeriesModel):
    """Time-series row carrying a pgvector embedding column."""

    created_at = fields.DatetimeField(use_tz=True)
    stream_id = fields.IntField()
    value = fields.FloatField(default=0.0)
    embedding = VectorField(dimensions=3)

    class Meta:
        table = TABLE


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def cosine_distance(left: Sequence[float], right: Sequence[float]) -> float:
    """Reference cosine distance computed in Python (float64), not via SQL."""
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    return 1.0 - dot / (left_norm * right_norm)


async def _drop_table() -> None:
    await connections.get("default").execute_query(
        f"DROP TABLE IF EXISTS {TABLE} CASCADE"
    )


async def _seed() -> None:
    """Insert every row of :data:`SEED_ROWS` through Tortoise's bulk insert."""
    await StreamHybrid.bulk_create(
        [
            StreamHybrid(
                id=row_id,
                created_at=WINDOW_START + offset,
                stream_id=stream_id,
                value=float(row_id),
                embedding=embedding,
            )
            for row_id, offset, stream_id, embedding in SEED_ROWS
        ]
    )


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise ORM for the test module and own the table."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_stream_hybrid"]},
    )
    await _drop_table()
    yield
    await _drop_table()
    await Tortoise.close_connections()


@pytest.fixture(autouse=True)
async def _fresh_hypertable(_db: None) -> AsyncGenerator[None]:
    """Rebuild the hypertable, the HNSW index and the seed rows per test."""
    conn = connections.get("default")
    await _drop_table()
    await conn.execute_query(CREATE_TABLE_SQL)
    await StreamHybrid.setup()
    await _seed()
    await conn.execute_query(CREATE_HNSW_SQL)
    yield
    await _drop_table()


# ---------------------------------------------------------------------------
# Table layout — composite PK, hypertable, HNSW index
# ---------------------------------------------------------------------------


class TestHypertableLayout:
    """``setup()`` converts the raw-DDL table into a partitioned hypertable."""

    async def test_setup_converts_the_table_to_a_hypertable(self) -> None:
        """Both partitioning columns (time + space) are registered."""
        assert await HypertableManager.is_hypertable(TABLE)

        _affected, rows = await connections.get("default").execute_query(
            f"""
            SELECT column_name FROM timescaledb_information.dimensions
            WHERE hypertable_name = '{TABLE}'
            ORDER BY dimension_number
            """
        )
        assert [row["column_name"] for row in rows] == ["created_at", "stream_id"]

    async def test_composite_primary_key_covers_both_partition_columns(self) -> None:
        """The PK is ``(id, created_at, stream_id)`` — the TimescaleDB rule."""
        _affected, rows = await connections.get("default").execute_query(
            """
            SELECT a.attname AS column_name
            FROM pg_index i
            CROSS JOIN LATERAL unnest(i.indkey::int2[])
                WITH ORDINALITY AS k(attnum, position)
            JOIN pg_attribute a
                ON a.attrelid = i.indrelid AND a.attnum = k.attnum
            WHERE i.indrelid = 'test_stream_hybrid'::regclass
              AND i.indisprimary
            ORDER BY k.position
            """
        )
        assert [row["column_name"] for row in rows] == [
            "id",
            "created_at",
            "stream_id",
        ]

    async def test_hnsw_index_exists_with_cosine_operator_class(self) -> None:
        """The embedding column is indexed with HNSW over ``vector_cosine_ops``."""
        _affected, rows = await connections.get("default").execute_query(
            f"""
            SELECT indexdef FROM pg_indexes
            WHERE tablename = '{TABLE}' AND indexdef LIKE '%USING hnsw%'
            """
        )
        assert len(rows) == 1
        assert "vector_cosine_ops" in rows[0]["indexdef"]


# ---------------------------------------------------------------------------
# Time / stream window filtering
# ---------------------------------------------------------------------------


class TestWindowFiltering:
    """The ORM filters select exactly the rows inside the requested window."""

    @pytest.mark.parametrize(
        ("filters", "expected_ids"),
        [
            ({"created_at__gte": WINDOW_START, "stream_id": 1}, [1, 2, 3, 4]),
            ({"created_at__gte": WINDOW_START, "stream_id": 2}, [6]),
            ({"created_at__gte": WINDOW_START}, [1, 2, 3, 4, 6]),
            ({"created_at__lt": WINDOW_START, "stream_id": 1}, [5]),
        ],
        ids=["stream-1-window", "stream-2-window", "all-streams-window", "before"],
    )
    async def test_filter_selects_only_rows_inside_the_window(
        self, filters: dict[str, object], expected_ids: list[int]
    ) -> None:
        rows = await StreamHybrid.filter(**filters).order_by("id")
        assert [row.id for row in rows] == expected_ids


# ---------------------------------------------------------------------------
# Time-filtered nearest neighbour
# ---------------------------------------------------------------------------


class TestNearestNeighbour:
    """Cosine-annotated ordering restricted to a time + stream window."""

    async def test_returns_the_closest_rows_in_cosine_order(self) -> None:
        """Top-3 of the window are rows 1, 2, 4 — excluded outsiders would win.

        Row 5 (stream 1, before the window) and row 6 (stream 2, in the window)
        are exact matches for the query vector: if either filter were missing
        they would rank ahead of row 2 and appear in the top three, so the
        pinned id list is the exclusion proof.
        """
        rows = (
            await StreamHybrid.filter(created_at__gte=WINDOW_START, stream_id=1)
            .annotate(distance=CosineDistance("embedding", ValueWrapper(QUERY_VECTOR)))
            .order_by("distance")
            .limit(3)
        )

        assert [row.id for row in rows] == [1, 2, 4]

        distances = [row.distance for row in rows]
        assert all(isinstance(distance, float) for distance in distances)
        assert distances == sorted(distances)

        expected = [
            cosine_distance(QUERY_VECTOR, EMBEDDINGS[row_id]) for row_id in (1, 2, 4)
        ]
        assert distances == pytest.approx(expected, abs=1e-5)

    async def test_cosine_annotation_compiles_to_the_pgvector_operator(self) -> None:
        """The generated SQL uses ``<=>`` and orders by the annotation alias."""
        sql = (
            StreamHybrid.filter(stream_id=1)
            .annotate(distance=CosineDistance("embedding", ValueWrapper(QUERY_VECTOR)))
            .order_by("distance")
            .sql()
        )
        assert "<=>" in sql
        assert 'ORDER BY "distance"' in sql


# ---------------------------------------------------------------------------
# hnsw.ef_search is per-query (SET LOCAL inside a transaction, or plain SET)
# ---------------------------------------------------------------------------


class TestEfSearchSetting:
    """The documented ``SET`` / ``SET LOCAL`` statements execute and take effect."""

    @pytest.mark.parametrize(
        "statement",
        ["SET LOCAL hnsw.ef_search = 64", "SET hnsw.ef_search = 64"],
        ids=["set-local", "set"],
    )
    async def test_ef_search_statement_sets_the_session_value(
        self, statement: str
    ) -> None:
        """After the statement, ``SHOW`` reports 64 on the same transaction."""
        async with in_transaction() as conn:
            await conn.execute_query(statement)
            _affected, rows = await conn.execute_query("SHOW hnsw.ef_search")
            assert rows[0]["hnsw.ef_search"] == "64"
            # Restore the connection default so a pooled connection does not
            # leak the raised ef_search into other tests.
            await conn.execute_query("RESET hnsw.ef_search")
