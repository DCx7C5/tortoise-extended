"""Live tests for TimescaleDB background jobs, chunk management and settings.

Exercises ``JobsManager`` (``add_job`` / ``alter_job`` / ``run_job`` /
``delete_job`` / ``list_jobs`` / ``delete_jobs_for_hypertable``), the
``HypertableManager`` chunk operations (``show_chunks`` → ``reorder_chunk`` /
``move_chunk`` / ``merge_chunks`` / ``split_chunk`` / ``attach_chunk`` /
``detach_chunk``) and the hypertable settings helpers
(``set_chunk_time_interval`` / ``set_number_partitions`` /
``set_integer_now_func``) against the real ``postgres-ext`` stack
(PostgreSQL 18 + TimescaleDB 2.32.2 on ``127.0.0.1:5434``).  The DSN honours
``TORTOISE_TEST_DB``; an unreachable target skips the module through
:mod:`tests._pg_env`, naming the host:port actually probed.

Every job, procedure, function and table this module creates is removed in
fixture teardown (and again by a module-level sweep), so a failed assertion
never leaks a scheduled job into the shared test database.

Run with: uv run pytest tests/test_timescale_jobs.py -v
"""

import asyncio
import uuid
from collections.abc import AsyncGenerator, Callable, Coroutine
from datetime import datetime
from typing import cast

import pytest
from tortoise import Tortoise, connections, fields
from tortoise.models import Model

import tortoise_extended  # noqa: F401 — apply monkey-patches before Tortoise.init
from tortoise_extended.exceptions import TimescaleError
from tortoise_extended.timescale import (
    HypertableManager,
    JobInfo,
    JobsManager,
    RetentionPolicy,
)
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Config — skip the whole module when the TimescaleDB stack is unreachable
# ---------------------------------------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)

#: Per-run suffix so an aborted or concurrent run never collides on names.
SUFFIX = uuid.uuid4().hex[:8]

PROC = f"test_ts_job_proc_{SUFFIX}"
SIDE_EFFECT_TABLE = f"test_ts_job_side_effect_{SUFFIX}"

CHUNK_TABLE = f"test_ts_chunks_{SUFFIX}"
ATTACH_TABLE = f"test_ts_attach_{SUFFIX}"
INTERVAL_TABLE = f"test_ts_interval_{SUFFIX}"
SPACE_TABLE = f"test_ts_partitions_{SUFFIX}"
INTEGER_TABLE = f"test_ts_integer_{SUFFIX}"
INTEGER_NOW_A = f"test_ts_now_a_{SUFFIX}"
INTEGER_NOW_B = f"test_ts_now_b_{SUFFIX}"
PLAIN_TABLE = f"test_ts_plain_{SUFFIX}"
POLICY_TABLE = f"test_ts_policy_{SUFFIX}"
POLICY_TABLE_2 = f"test_ts_policy2_{SUFFIX}"

BOGUS_JOB_ID = 2_000_000_000
BOGUS_RELATION = f"_timescaledb_internal._hyper_999999_999999_chunk_{SUFFIX}"

#: Fixed schedule time in the future so the scheduler never fires a job by
#: itself; ``run_job`` is the only thing that executes a job in these tests.
FAR_FUTURE = "2030-01-01 00:00:00+00"


class _Probe(Model):
    """Minimal model so ``Tortoise.init`` has a non-empty model module."""

    id = fields.IntField(primary_key=True)

    class Meta:
        table = f"test_ts_probe_{SUFFIX}"


# ---------------------------------------------------------------------------
# DDL helpers
# ---------------------------------------------------------------------------


def _time_table_ddl(table: str) -> str:
    return f"""
        CREATE TABLE {table} (
            id BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            value DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (id, created_at)
        )
    """


def _space_table_ddl(table: str) -> str:
    return f"""
        CREATE TABLE {table} (
            id BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            tenant_id INT NOT NULL,
            PRIMARY KEY (id, created_at, tenant_id)
        )
    """


def _integer_table_ddl(table: str) -> str:
    return f"""
        CREATE TABLE {table} (
            id BIGINT NOT NULL,
            ts BIGINT NOT NULL,
            value DOUBLE PRECISION NOT NULL,
            PRIMARY KEY (id, ts)
        )
    """


def _plain_table_ddl(table: str) -> str:
    return f"""
        CREATE TABLE {table} (
            id BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL,
            PRIMARY KEY (id, created_at)
        )
    """


# ---------------------------------------------------------------------------
# SQL helpers — work with either mapping rows or positional rows
# ---------------------------------------------------------------------------


async def _exec(sql: str, values: list[object] | None = None):
    conn = connections.get("default")
    if values is None:
        return await conn.execute_query(sql)
    return await conn.execute_query(sql, values)


def _cell(row, name: str, index: int):
    """Read one column from a mapping row or a positional row."""
    if isinstance(row, dict):
        return row[name]
    return row[index]


async def _scalar(sql: str, values: list[object] | None = None):
    result = await _exec(sql, values)
    rows = result[1] if isinstance(result, tuple) else result
    return _cell(rows[0], "value", 0)


async def _to_regclass(name: str):
    return await _scalar("SELECT to_regclass($1)::text AS value", [name])


async def _chunk_ranges(table: str) -> list[tuple[str, datetime, datetime]]:
    """Chunks of *table* as ``(qualified_name, range_start, range_end)``."""
    result = await _exec(
        """
        SELECT format('%I.%I', chunk_schema, chunk_name) AS chunk_name,
               range_start AS range_start,
               range_end AS range_end
        FROM timescaledb_information.chunks
        WHERE hypertable_name = $1
        ORDER BY range_start
        """,
        [table],
    )
    rows = result[1] if isinstance(result, tuple) else result
    return [
        (
            _cell(row, "chunk_name", 0),
            _cell(row, "range_start", 1),
            _cell(row, "range_end", 2),
        )
        for row in rows
    ]


async def _chunk_row_count(chunk_name: str) -> int:
    return int(await _scalar(f"SELECT count(*)::bigint AS value FROM {chunk_name}"))


async def _table_row_count(table: str) -> int:
    return int(await _scalar(f"SELECT count(*)::bigint AS value FROM {table}"))


async def _primary_index_of(chunk_name: str) -> str:
    """Return the primary-key index of *chunk_name* as a qualified name."""
    return await _scalar(
        "SELECT indexrelid::regclass::text AS value FROM pg_index "
        "WHERE indrelid = $1::regclass AND indisprimary",
        [chunk_name],
    )


async def _recreate_chunk_hypertable() -> None:
    """Four one-day chunks (two rows each) in :data:`CHUNK_TABLE`."""
    await _exec(f"DROP TABLE IF EXISTS {CHUNK_TABLE} CASCADE")
    await _exec(_time_table_ddl(CHUNK_TABLE))
    await HypertableManager.create_hypertable(
        CHUNK_TABLE,
        time_column="created_at",
        chunk_time_interval="1 day",
    )
    await _exec(
        f"""
        INSERT INTO {CHUNK_TABLE} (id, created_at, value)
        SELECT i,
               TIMESTAMPTZ '2026-01-01 00:00:00+00'
                   + make_interval(days => (i - 1) / 2)
                   + make_interval(hours => 12 * ((i - 1) % 2)),
               i::float8
        FROM generate_series(1, 8) AS i
        """
    )


async def _job_by_id(job_id: int) -> JobInfo | None:
    for job in await JobsManager.list_jobs():
        if job.job_id == job_id:
            return job
    return None


async def _wait_for_side_effect(timeout: float = 20.0) -> dict[str, object] | None:
    """Poll the procedure's side-effect table until the job has run."""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        result = await _exec(
            f"SELECT id, note, job_id FROM {SIDE_EFFECT_TABLE} ORDER BY id"
        )
        rows = result[1] if isinstance(result, tuple) else result
        if rows:
            row = rows[0]
            return {
                "id": _cell(row, "id", 0),
                "note": _cell(row, "note", 1),
                "job_id": _cell(row, "job_id", 2),
            }
        await asyncio.sleep(0.25)
    return None


async def _cleanup_everything() -> None:
    """Module-level sweep: delete jobs, then drop functions and tables."""
    await _exec(
        "SELECT delete_job(job_id) FROM timescaledb_information.jobs "
        f"WHERE proc_name LIKE '%{SUFFIX}%' "
        f"OR hypertable_name LIKE '%{SUFFIX}%'"
    )
    await _exec(f"DROP FUNCTION IF EXISTS public.{PROC}(integer, jsonb) CASCADE")
    for func in (INTEGER_NOW_A, INTEGER_NOW_B):
        await _exec(f"DROP FUNCTION IF EXISTS public.{func}() CASCADE")
    for table in (
        SIDE_EFFECT_TABLE,
        CHUNK_TABLE,
        ATTACH_TABLE,
        INTERVAL_TABLE,
        SPACE_TABLE,
        INTEGER_TABLE,
        PLAIN_TABLE,
        POLICY_TABLE,
        POLICY_TABLE_2,
    ):
        await HypertableManager.drop_hypertable(table)


# ---------------------------------------------------------------------------
# Module fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
async def _init_db() -> AsyncGenerator[None]:
    """Initialize Tortoise ORM once per module and own the job procedure.

    The procedure is created once for the whole module (not per test): a
    ``::regproc`` literal is resolved to an OID at parse time, and asyncpg
    caches prepared statements per SQL text — dropping and recreating the
    function between tests would leave cached plans carrying a stale OID.
    """
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_timescale_jobs"]},
    )
    await _exec(
        f"""
        CREATE OR REPLACE FUNCTION public.{PROC}(job_id integer, config jsonb)
        RETURNS void
        LANGUAGE plpgsql
        AS $$
        BEGIN
            INSERT INTO public.{SIDE_EFFECT_TABLE} (id, note, job_id)
            VALUES (
                COALESCE((config->>'id')::bigint, job_id),
                COALESCE(config->>'note', 'ran'),
                job_id
            );
        END;
        $$
        """
    )
    yield
    await _cleanup_everything()
    await Tortoise.close_connections()


# ---------------------------------------------------------------------------
# Jobs — fixture and helpers
# ---------------------------------------------------------------------------


@pytest.fixture
async def _job_env() -> AsyncGenerator[None]:
    """A fresh side-effect table per test; jobs are deleted after each test."""
    await _exec(f"DROP TABLE IF EXISTS {SIDE_EFFECT_TABLE} CASCADE")
    await _exec(
        f"""
        CREATE TABLE {SIDE_EFFECT_TABLE} (
            id BIGINT PRIMARY KEY,
            note TEXT NOT NULL,
            job_id BIGINT NOT NULL
        )
        """
    )
    yield
    await _exec(
        "SELECT delete_job(job_id) FROM timescaledb_information.jobs "
        f"WHERE proc_name = '{PROC}'"
    )
    await _exec(f"DROP TABLE IF EXISTS {SIDE_EFFECT_TABLE} CASCADE")


async def _add_job(
    *,
    schedule_interval: str = "1 day",
    config: dict[str, str | int | float | bool | None] | None = None,
    scheduled: bool = True,
    fixed_schedule: bool = True,
    initial_start: str | None = FAR_FUTURE,
) -> int:
    return await JobsManager.add_job(
        PROC,
        schedule_interval=schedule_interval,
        config=config,
        scheduled=scheduled,
        fixed_schedule=fixed_schedule,
        initial_start=initial_start,
    )


@pytest.mark.usefixtures("_job_env")
class TestJobsManager:
    """``JobsManager`` against the live ``timescaledb_information.jobs`` view."""

    async def test_add_job_registers_a_scheduled_fixed_job(self) -> None:
        """``add_job`` returns an id that ``list_jobs`` reports with every field."""
        job_id = await _add_job(
            schedule_interval="1 day",
            config={"batch_size": 100, "note": "hello"},
            initial_start="2026-01-01 00:00:00+00",
        )

        jobs = await JobsManager.list_jobs(proc_name=PROC)
        assert len(jobs) == 1
        job = jobs[0]
        assert isinstance(job, JobInfo)
        assert job.job_id == job_id
        assert job.proc_schema == "public"
        assert job.proc_name == PROC
        owner = await _scalar("SELECT current_user::text AS value")
        assert job.owner == owner
        assert job.scheduled is True
        assert job.fixed_schedule is True
        assert job.schedule_interval == "1 day"
        assert job.config == {"batch_size": 100, "note": "hello"}
        assert job.initial_start is not None
        assert job.initial_start.startswith("2026-01-01")
        assert isinstance(job.next_start, str)
        assert isinstance(job.application_name, str)
        assert isinstance(job.max_runtime, str)
        assert isinstance(job.max_retries, int)
        assert isinstance(job.retry_period, str)
        assert job.hypertable_schema is None
        assert job.hypertable_name is None
        assert job.check_schema is None
        assert job.check_name is None

    async def test_add_job_without_config_reports_null_config(self) -> None:
        """Omitting ``config`` stores SQL NULL, surfaced as ``None``."""
        job_id = await _add_job(config=None)
        job = await _job_by_id(job_id)
        assert job is not None
        assert job.config is None

    async def test_list_jobs_rejects_non_object_config(self) -> None:
        """A job whose ``config`` JSON is not an object raises ``TimescaleError``."""
        job_id = await _add_job()
        await _exec("SELECT alter_job($1, config => $2::jsonb)", [job_id, "[1, 2]"])
        with pytest.raises(
            TimescaleError, match=f"Job {job_id}: config JSON must be an object"
        ):
            await JobsManager.list_jobs(proc_name=PROC)

    async def test_list_jobs_rejects_nested_config(self) -> None:
        """A ``config`` containing nested objects raises ``TimescaleError``."""
        job_id = await _add_job()
        await _exec(
            "SELECT alter_job($1, config => $2::jsonb)",
            [job_id, '{"nested": {"k": 1}}'],
        )
        with pytest.raises(
            TimescaleError,
            match=f"Job {job_id}: config value for 'nested' must be a JSON scalar",
        ):
            await JobsManager.list_jobs(proc_name=PROC)

    async def test_add_job_rejects_nested_config(self) -> None:
        """A nested ``config`` mapping is rejected at the write boundary."""
        with pytest.raises(TimescaleError, match="must be a JSON scalar"):
            await JobsManager.add_job(
                PROC,
                schedule_interval="1 day",
                config={"nested": cast(str | int | float | bool | None, {"k": 1})},
                initial_start=FAR_FUTURE,
            )

    async def test_list_jobs_filters_by_proc_name(self) -> None:
        """The ``proc_name`` filter narrows the catalog to the named procedure."""
        await _add_job()
        jobs = await JobsManager.list_jobs(proc_name=PROC)
        assert [job.proc_name for job in jobs] == [PROC]
        assert await JobsManager.list_jobs(proc_name=f"{PROC}_absent") == []

    async def test_list_jobs_filters_by_scheduled_state(self) -> None:
        """The ``scheduled`` filter separates enabled from disabled jobs."""
        disabled_id = await _add_job(scheduled=False)
        enabled_id = await _add_job(scheduled=True)

        disabled = await JobsManager.list_jobs(proc_name=PROC, scheduled=False)
        enabled = await JobsManager.list_jobs(proc_name=PROC, scheduled=True)
        assert [j.job_id for j in disabled] == [disabled_id]
        assert [j.job_id for j in enabled] == [enabled_id]

    async def test_list_jobs_filters_by_hypertable(self) -> None:
        """The hypertable filters match a policy job's ``hypertable_*`` columns."""
        await _exec(f"DROP TABLE IF EXISTS {POLICY_TABLE} CASCADE")
        await _exec(_time_table_ddl(POLICY_TABLE))
        await HypertableManager.create_hypertable(
            POLICY_TABLE, chunk_time_interval="1 day"
        )
        try:
            await RetentionPolicy.set_retention(POLICY_TABLE, drop_after="90 days")
            jobs = await JobsManager.list_jobs(hypertable_name=POLICY_TABLE)
            assert len(jobs) == 1
            job = jobs[0]
            assert job.proc_name == "policy_retention"
            assert job.hypertable_name == POLICY_TABLE
            assert job.hypertable_schema == "public"
            foreign = await JobsManager.list_jobs(
                hypertable_name=POLICY_TABLE, hypertable_schema="not_public"
            )
            assert foreign == []
        finally:
            await JobsManager.delete_jobs_for_hypertable(POLICY_TABLE)
            await HypertableManager.drop_hypertable(POLICY_TABLE)

    async def test_list_jobs_orders_by_job_id(self) -> None:
        """``list_jobs`` returns the jobs ordered by ``job_id``."""
        first = await _add_job()
        second = await _add_job()
        ids = [job.job_id for job in await JobsManager.list_jobs(proc_name=PROC)]
        assert ids == sorted(ids)
        assert set(ids) == {first, second}

    async def test_list_jobs_quotes_hostile_filter_values(self) -> None:
        """A quote-shaped filter value matches nothing instead of every job."""
        await _add_job()
        payload = "x' OR '1'='1"
        assert await JobsManager.list_jobs(proc_name=payload) == []
        assert await JobsManager.list_jobs(hypertable_name=payload) == []

    async def test_alter_job_updates_schedule_and_limits(self) -> None:
        """``alter_job`` rewrites the interval, runtime limits and schedule state."""
        job_id = await _add_job(config={"batch_size": 100})
        await JobsManager.alter_job(
            job_id,
            schedule_interval="2 hours",
            max_runtime="00:05:00",
            max_retries=3,
            retry_period="00:10:00",
            scheduled=False,
        )
        job = await _job_by_id(job_id)
        assert job is not None
        assert job.schedule_interval == "02:00:00"
        assert job.max_runtime == "00:05:00"
        assert job.max_retries == 3
        assert job.retry_period == "00:10:00"
        assert job.scheduled is False

    async def test_alter_job_leaves_unspecified_fields_untouched(self) -> None:
        """Arguments left ``None`` do not overwrite the stored values."""
        job_id = await _add_job(schedule_interval="1 day", config={"batch_size": 100})
        before = await _job_by_id(job_id)
        assert before is not None

        await JobsManager.alter_job(job_id, max_retries=5)

        after = await _job_by_id(job_id)
        assert after is not None
        assert after.max_retries == 5
        assert after.schedule_interval == before.schedule_interval
        assert after.config == before.config
        assert after.max_runtime == before.max_runtime
        assert after.retry_period == before.retry_period
        assert after.scheduled == before.scheduled

    async def test_alter_job_missing_job_raises(self) -> None:
        """Altering a non-existent job surfaces as ``TimescaleError``."""
        with pytest.raises(TimescaleError, match="Failed to alter job"):
            await JobsManager.alter_job(BOGUS_JOB_ID, max_retries=1)

    async def test_alter_job_if_exists_ignores_missing_job(self) -> None:
        """``if_exists=True`` makes a missing job a no-op."""
        await JobsManager.alter_job(BOGUS_JOB_ID, max_retries=1, if_exists=True)

    async def test_delete_job_removes_the_job(self) -> None:
        """``delete_job`` removes the catalog row."""
        job_id = await _add_job()
        await JobsManager.delete_job(job_id)
        assert await _job_by_id(job_id) is None

    async def test_delete_job_missing_job_raises(self) -> None:
        """Deleting a non-existent job surfaces as ``TimescaleError``."""
        with pytest.raises(TimescaleError, match="Failed to delete job"):
            await JobsManager.delete_job(BOGUS_JOB_ID)

    async def test_run_job_executes_the_procedure(self) -> None:
        """``run_job`` runs the registered procedure with the job's config."""
        job_id = await _add_job(config={"id": 42, "note": "ran"})
        await JobsManager.run_job(job_id)
        row = await _wait_for_side_effect()
        assert row is not None, (
            "run_job did not execute the procedure within 20s — the TimescaleDB "
            "background workers may be disabled"
        )
        assert row["id"] == 42
        assert row["note"] == "ran"
        assert row["job_id"] == job_id

    async def test_run_job_missing_job_raises(self) -> None:
        """Running a non-existent job surfaces as ``TimescaleError``."""
        with pytest.raises(TimescaleError, match="Failed to run job"):
            await JobsManager.run_job(BOGUS_JOB_ID)

    async def test_add_job_missing_procedure_raises(self) -> None:
        """Registering a job for an absent procedure surfaces as ``TimescaleError``."""
        with pytest.raises(TimescaleError, match="Failed to add job"):
            await JobsManager.add_job(
                f"public.{PROC}_missing", schedule_interval="1 day"
            )

    async def test_job_config_round_trips_an_injection_shaped_value(self) -> None:
        """A quote/SQL-shaped config value is stored and executed as data."""
        payload = f"x'); DROP TABLE {SIDE_EFFECT_TABLE}; --"
        job_id = await _add_job(config={"id": 7, "note": payload})

        job = await _job_by_id(job_id)
        assert job is not None
        assert job.config == {"id": 7, "note": payload}
        assert await _to_regclass(SIDE_EFFECT_TABLE) is not None

        await JobsManager.run_job(job_id)
        row = await _wait_for_side_effect()
        assert row is not None
        assert row["note"] == payload

    @pytest.mark.parametrize(
        "method",
        [JobsManager.delete_job, JobsManager.run_job, JobsManager.alter_job],
        ids=["delete_job", "run_job", "alter_job"],
    )
    async def test_tampered_job_id_never_reaches_sql(
        self, method: Callable[..., Coroutine[object, object, None]]
    ) -> None:
        """A non-integer job id raises before any SQL is sent, deleting nothing."""
        job_id = await _add_job()
        with pytest.raises(ValueError):
            await method("1 OR 1=1")
        assert await _job_by_id(job_id) is not None


# ---------------------------------------------------------------------------
# delete_jobs_for_hypertable
# ---------------------------------------------------------------------------


@pytest.fixture
async def _policy_tables() -> AsyncGenerator[None]:
    """Two policy-bearing hypertables so non-matching jobs can be observed."""
    for table in (POLICY_TABLE, POLICY_TABLE_2):
        await _exec(f"DROP TABLE IF EXISTS {table} CASCADE")
        await _exec(_time_table_ddl(table))
        await HypertableManager.create_hypertable(table, chunk_time_interval="1 day")
    await RetentionPolicy.set_retention(POLICY_TABLE, drop_after="90 days")
    await RetentionPolicy.set_retention(POLICY_TABLE_2, drop_after="30 days")
    yield
    for table in (POLICY_TABLE, POLICY_TABLE_2):
        await JobsManager.delete_jobs_for_hypertable(table)
        await HypertableManager.drop_hypertable(table)


@pytest.mark.usefixtures("_policy_tables")
class TestDeleteJobsForHypertable:
    """``JobsManager.delete_jobs_for_hypertable`` scoping."""

    async def test_removes_only_the_named_hypertables_jobs(self) -> None:
        """The other hypertable's policy job survives the cleanup."""
        assert len(await JobsManager.list_jobs(hypertable_name=POLICY_TABLE)) == 1
        await JobsManager.delete_jobs_for_hypertable(POLICY_TABLE)
        assert await JobsManager.list_jobs(hypertable_name=POLICY_TABLE) == []
        assert len(await JobsManager.list_jobs(hypertable_name=POLICY_TABLE_2)) == 1

    async def test_honours_the_schema_filter(self) -> None:
        """A non-matching schema removes nothing; the real schema removes the job."""
        await JobsManager.delete_jobs_for_hypertable(
            POLICY_TABLE, hypertable_schema="not_public"
        )
        assert len(await JobsManager.list_jobs(hypertable_name=POLICY_TABLE)) == 1

        await JobsManager.delete_jobs_for_hypertable(
            POLICY_TABLE, hypertable_schema="public"
        )
        assert await JobsManager.list_jobs(hypertable_name=POLICY_TABLE) == []


# ---------------------------------------------------------------------------
# Chunk operations
# ---------------------------------------------------------------------------


@pytest.fixture
async def _chunk_hypertable() -> AsyncGenerator[None]:
    await _recreate_chunk_hypertable()
    yield
    await HypertableManager.drop_hypertable(CHUNK_TABLE)


@pytest.mark.usefixtures("_chunk_hypertable")
class TestChunkOperations:
    """``HypertableManager`` chunk management against real chunks."""

    async def test_show_chunks_lists_one_chunk_per_day(self) -> None:
        """Four seeded days produce four chunks; a range keeps only its own."""
        chunks = await HypertableManager.show_chunks(CHUNK_TABLE)
        assert len(chunks) == 4
        assert all("_chunk" in name for name in chunks)

        ranged = await HypertableManager.show_chunks(
            CHUNK_TABLE,
            start_time="2026-01-02 00:00:00+00",
            end_time="2026-01-04 00:00:00+00",
        )
        assert len(ranged) == 2

        newer = await HypertableManager.show_chunks(
            CHUNK_TABLE, start_time="2026-01-03 00:00:00+00"
        )
        assert len(newer) == 2

    async def test_reorder_chunk_preserves_rows(self) -> None:
        """Reordering a chunk by its primary-key index keeps every row."""
        chunk, _start, _end = (await _chunk_ranges(CHUNK_TABLE))[0]
        before = await _chunk_row_count(chunk)
        index_name = await _primary_index_of(chunk)
        await HypertableManager.reorder_chunk(chunk, index_name=index_name)
        assert await _chunk_row_count(chunk) == before == 2

    @pytest.mark.parametrize(
        "index_tablespace",
        [None, "pg_default"],
        ids=["default-index-tablespace", "explicit-index-tablespace"],
    )
    async def test_move_chunk_keeps_the_chunk_in_the_hypertable(
        self, index_tablespace: str | None
    ) -> None:
        """``move_chunk`` accepts the defaulted and explicit index tablespace."""
        chunk, _start, _end = (await _chunk_ranges(CHUNK_TABLE))[0]
        index_name = await _primary_index_of(chunk)
        await HypertableManager.move_chunk(
            chunk,
            destination_tablespace="pg_default",
            index_destination_tablespace=index_tablespace,
            reorder_index=index_name,
        )
        assert chunk in await HypertableManager.show_chunks(CHUNK_TABLE)
        assert await _chunk_row_count(chunk) == 2

    async def test_move_chunk_falls_back_to_the_clustered_index(self) -> None:
        """Without ``reorder_index`` the chunk's clustered index is used."""
        chunk, _start, _end = (await _chunk_ranges(CHUNK_TABLE))[0]
        index_name = await _primary_index_of(chunk)
        bare_index = index_name.split(".", 1)[-1]
        await _exec(f"CLUSTER {chunk} USING {bare_index}")

        await HypertableManager.move_chunk(
            chunk,
            destination_tablespace="pg_default",
            index_destination_tablespace="pg_default",
        )
        assert chunk in await HypertableManager.show_chunks(CHUNK_TABLE)
        assert await _chunk_row_count(chunk) == 2

    async def test_merge_chunks_combines_two_adjacent_chunks(self) -> None:
        """Two adjacent one-day chunks become one two-day chunk with both rows."""
        ranges = await _chunk_ranges(CHUNK_TABLE)
        assert len(ranges) == 4
        first, second = ranges[0], ranges[1]

        await HypertableManager.merge_chunks(first[0], second[0])

        after = await _chunk_ranges(CHUNK_TABLE)
        assert len(after) == 3
        merged = next(c for c in after if c[1] == first[1])
        assert merged[2] == second[2]
        assert await _chunk_row_count(merged[0]) == 4

    async def test_split_chunk_splits_at_the_given_time(self) -> None:
        """Splitting at the midpoint yields two chunks holding one row each."""
        chunk, start, end = (await _chunk_ranges(CHUNK_TABLE))[0]
        split_at = start + (end - start) / 2

        await HypertableManager.split_chunk(chunk, split_at=split_at.isoformat())

        after = await _chunk_ranges(CHUNK_TABLE)
        assert len(after) == 5
        left = next(c for c in after if c[2] == split_at)
        right = next(c for c in after if c[1] == split_at)
        assert await _chunk_row_count(left[0]) == 1
        assert await _chunk_row_count(right[0]) == 1
        assert await _table_row_count(CHUNK_TABLE) == 8

    async def test_detach_then_attach_round_trips_the_chunk(self) -> None:
        """A detached chunk leaves the hypertable and re-attaches with its slices."""
        chunk, start, end = (await _chunk_ranges(CHUNK_TABLE))[1]
        try:
            await HypertableManager.detach_chunk(chunk)
            assert chunk not in await HypertableManager.show_chunks(CHUNK_TABLE)
            assert await _to_regclass(chunk) is not None

            await HypertableManager.attach_chunk(
                CHUNK_TABLE,
                chunk,
                {"created_at": [start.isoformat(), end.isoformat()]},
            )

            assert chunk in await HypertableManager.show_chunks(CHUNK_TABLE)
            assert len(await _chunk_ranges(CHUNK_TABLE)) == 4
            assert await _chunk_row_count(chunk) == 2
        finally:
            # If attach failed, the chunk is still detached: drop it so the
            # standalone table does not leak past the test.
            exists = await _to_regclass(chunk) is not None
            attached = chunk in await HypertableManager.show_chunks(CHUNK_TABLE)
            if exists and not attached:
                await _exec(f"DROP TABLE IF EXISTS {chunk} CASCADE")

    async def test_attach_chunk_rejects_empty_slices(self) -> None:
        """``attach_chunk`` requires the dimension slices map."""
        await _exec(f"DROP TABLE IF EXISTS {ATTACH_TABLE} CASCADE")
        await _exec(
            f"""
            CREATE TABLE {ATTACH_TABLE} (
                id BIGINT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL,
                value DOUBLE PRECISION NOT NULL,
                PRIMARY KEY (id, created_at)
            )
            """
        )
        try:
            with pytest.raises(TimescaleError) as excinfo:
                await HypertableManager.attach_chunk(CHUNK_TABLE, ATTACH_TABLE, {})
            assert "hypercube" in str(excinfo.value).lower()
        finally:
            await _exec(f"DROP TABLE IF EXISTS {ATTACH_TABLE} CASCADE")

    async def test_attach_chunk_wraps_unserializable_slices(self) -> None:
        """Non-JSON-serializable slice bounds raise ``TimescaleError``."""
        with pytest.raises(TimescaleError, match="Failed to attach chunk"):
            await HypertableManager.attach_chunk(
                CHUNK_TABLE,
                ATTACH_TABLE,
                {"created_at": [datetime.now(), datetime.now()]},
            )

    @pytest.mark.parametrize(
        "call",
        [
            lambda: HypertableManager.detach_chunk(BOGUS_RELATION),
            lambda: HypertableManager.reorder_chunk(BOGUS_RELATION),
            lambda: HypertableManager.split_chunk(
                BOGUS_RELATION, "2026-01-01 00:00:00+00"
            ),
            lambda: HypertableManager.merge_chunks(BOGUS_RELATION, BOGUS_RELATION),
            lambda: HypertableManager.move_chunk(BOGUS_RELATION, "pg_default"),
            lambda: HypertableManager.attach_chunk(
                CHUNK_TABLE,
                BOGUS_RELATION,
                {"created_at": ["2026-01-01", "2026-01-02"]},
            ),
        ],
        ids=["detach", "reorder", "split", "merge", "move", "attach"],
    )
    async def test_chunk_operations_wrap_missing_relation_errors(
        self, call: Callable[[], Coroutine[object, object, None]]
    ) -> None:
        """Every chunk helper surfaces a server error as ``TimescaleError``."""
        with pytest.raises(TimescaleError):
            await call()


# ---------------------------------------------------------------------------
# Settings — chunk time interval
# ---------------------------------------------------------------------------


@pytest.fixture
async def _interval_hypertable() -> AsyncGenerator[None]:
    await _exec(f"DROP TABLE IF EXISTS {INTERVAL_TABLE} CASCADE")
    await _exec(_time_table_ddl(INTERVAL_TABLE))
    await HypertableManager.create_hypertable(
        INTERVAL_TABLE, chunk_time_interval="1 day"
    )
    yield
    await HypertableManager.drop_hypertable(INTERVAL_TABLE)


@pytest.mark.usefixtures("_interval_hypertable")
class TestSetChunkTimeInterval:
    """``set_chunk_time_interval`` for time and integer time columns."""

    async def test_updates_the_time_dimension(self) -> None:
        """A string interval is applied to the hypertable's time dimension."""
        await HypertableManager.set_chunk_time_interval(INTERVAL_TABLE, "2 days")
        interval = await _scalar(
            "SELECT time_interval::text AS value "
            "FROM timescaledb_information.dimensions "
            "WHERE hypertable_name = $1 AND column_name = 'created_at'",
            [INTERVAL_TABLE],
        )
        assert interval == "2 days"


# ---------------------------------------------------------------------------
# Settings — number of partitions
# ---------------------------------------------------------------------------


@pytest.fixture
async def _space_hypertable() -> AsyncGenerator[None]:
    await _exec(f"DROP TABLE IF EXISTS {SPACE_TABLE} CASCADE")
    await _exec(_space_table_ddl(SPACE_TABLE))
    await HypertableManager.create_hypertable(SPACE_TABLE, chunk_time_interval="1 day")
    await HypertableManager.add_dimension(SPACE_TABLE, "tenant_id", number_partitions=4)
    yield
    await HypertableManager.drop_hypertable(SPACE_TABLE)


@pytest.mark.usefixtures("_space_hypertable")
class TestSetNumberPartitions:
    """``set_number_partitions`` for the space dimension."""

    @pytest.mark.parametrize(
        "dimension_name",
        [None, "tenant_id"],
        ids=["default-dimension", "explicit-dimension"],
    )
    async def test_updates_the_space_dimension(
        self, dimension_name: str | None
    ) -> None:
        """The partition count is applied whether addressed by name or default."""
        await HypertableManager.set_number_partitions(
            SPACE_TABLE, 8, dimension_name=dimension_name
        )
        partitions = await _scalar(
            "SELECT num_partitions AS value "
            "FROM timescaledb_information.dimensions "
            "WHERE hypertable_name = $1 AND column_name = 'tenant_id'",
            [SPACE_TABLE],
        )
        assert partitions == 8

    async def test_rejects_a_non_integer_partition_count_before_sql(self) -> None:
        """A string partition count raises ``ValueError`` — SQL sees only an int."""
        with pytest.raises(ValueError):
            await HypertableManager.set_number_partitions(SPACE_TABLE, "4 OR 1=1")
        partitions = await _scalar(
            "SELECT num_partitions AS value "
            "FROM timescaledb_information.dimensions "
            "WHERE hypertable_name = $1 AND column_name = 'tenant_id'",
            [SPACE_TABLE],
        )
        assert partitions == 4


# ---------------------------------------------------------------------------
# Settings — integer now function and integer intervals
# ---------------------------------------------------------------------------


@pytest.fixture
async def _integer_hypertable() -> AsyncGenerator[None]:
    for func in (INTEGER_NOW_A, INTEGER_NOW_B):
        await _exec(f"DROP FUNCTION IF EXISTS public.{func}() CASCADE")
        await _exec(
            f"""
            CREATE FUNCTION public.{func}() RETURNS BIGINT
            LANGUAGE SQL STABLE
            AS $$ SELECT (extract(epoch from now()) * 1000000)::bigint $$
            """
        )
    await _exec(f"DROP TABLE IF EXISTS {INTEGER_TABLE} CASCADE")
    await _exec(_integer_table_ddl(INTEGER_TABLE))
    # Raw create_hypertable: the manager emits INTERVAL chunk widths, which an
    # integer time column rejects — the integer overload takes a bigint.
    await _exec(
        f"SELECT create_hypertable('{INTEGER_TABLE}', 'ts', "
        "chunk_time_interval => 86400000000)"
    )
    yield
    await HypertableManager.drop_hypertable(INTEGER_TABLE)
    for func in (INTEGER_NOW_A, INTEGER_NOW_B):
        await _exec(f"DROP FUNCTION IF EXISTS public.{func}() CASCADE")


@pytest.mark.usefixtures("_integer_hypertable")
class TestIntegerTimeSettings:
    """Settings that only apply to integer-time hypertables."""

    async def test_set_integer_now_func_sets_the_function(self) -> None:
        """The configured function is recorded on the integer dimension."""
        await HypertableManager.set_integer_now_func(
            INTEGER_TABLE, f"public.{INTEGER_NOW_A}"
        )
        func = await _scalar(
            "SELECT integer_now_func::text AS value "
            "FROM timescaledb_information.dimensions "
            "WHERE hypertable_name = $1 AND column_name = 'ts'",
            [INTEGER_TABLE],
        )
        assert INTEGER_NOW_A in func

    async def test_set_integer_now_func_replace_if_exists_controls_replacement(
        self,
    ) -> None:
        """Without ``replace_if_exists`` a second function is rejected; with it, replaced."""
        await HypertableManager.set_integer_now_func(
            INTEGER_TABLE, f"public.{INTEGER_NOW_A}"
        )
        with pytest.raises(TimescaleError, match="Failed to set integer now function"):
            await HypertableManager.set_integer_now_func(
                INTEGER_TABLE, f"public.{INTEGER_NOW_B}"
            )

        await HypertableManager.set_integer_now_func(
            INTEGER_TABLE, f"public.{INTEGER_NOW_B}", replace_if_exists=True
        )
        func = await _scalar(
            "SELECT integer_now_func::text AS value "
            "FROM timescaledb_information.dimensions "
            "WHERE hypertable_name = $1 AND column_name = 'ts'",
            [INTEGER_TABLE],
        )
        assert INTEGER_NOW_B in func

    async def test_set_chunk_time_interval_accepts_integer_units(self) -> None:
        """An integer interval is applied to the integer dimension."""
        await HypertableManager.set_chunk_time_interval(INTEGER_TABLE, 172_800_000_000)
        interval = await _scalar(
            "SELECT integer_interval AS value "
            "FROM timescaledb_information.dimensions "
            "WHERE hypertable_name = $1 AND column_name = 'ts'",
            [INTEGER_TABLE],
        )
        assert interval == 172_800_000_000


# ---------------------------------------------------------------------------
# Settings — hostile / non-hypertable targets
# ---------------------------------------------------------------------------


@pytest.fixture
async def _plain_table() -> AsyncGenerator[None]:
    await _exec(f"DROP TABLE IF EXISTS {PLAIN_TABLE} CASCADE")
    await _exec(_plain_table_ddl(PLAIN_TABLE))
    await _exec(f"DROP FUNCTION IF EXISTS public.{INTEGER_NOW_A}() CASCADE")
    await _exec(
        f"""
        CREATE FUNCTION public.{INTEGER_NOW_A}() RETURNS BIGINT
        LANGUAGE SQL STABLE
        AS $$ SELECT 0::bigint $$
        """
    )
    yield
    await _exec(f"DROP TABLE IF EXISTS {PLAIN_TABLE} CASCADE")
    await _exec(f"DROP FUNCTION IF EXISTS public.{INTEGER_NOW_A}() CASCADE")


@pytest.mark.usefixtures("_plain_table")
class TestSettingsRejectNonHypertable:
    """Settings helpers wrap the server's "not a hypertable" error."""

    @pytest.mark.parametrize(
        "call",
        [
            lambda: HypertableManager.set_chunk_time_interval(PLAIN_TABLE, "1 day"),
            lambda: HypertableManager.set_number_partitions(PLAIN_TABLE, 4),
            lambda: HypertableManager.set_integer_now_func(
                PLAIN_TABLE, f"public.{INTEGER_NOW_A}"
            ),
        ],
        ids=[
            "set-chunk-time-interval",
            "set-number-partitions",
            "set-integer-now-func",
        ],
    )
    async def test_settings_wrap_non_hypertable_errors(
        self, call: Callable[[], Coroutine[object, object, None]]
    ) -> None:
        with pytest.raises(TimescaleError):
            await call()
