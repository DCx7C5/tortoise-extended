"""TimescaleDB background jobs (scheduler) manager.

Provides registration, inspection, modification and manual execution of the
TimescaleDB background-worker jobs (user-defined actions) stored in
``timescaledb_information.jobs``.
Requires: TimescaleDB extension

Statement forms follow the installed catalog (measured on TimescaleDB 2.32.2):
``add_job``, ``alter_job`` and ``delete_job`` are ``FUNCTION``s and are called
with ``SELECT``; ``run_job`` is a ``PROCEDURE`` and is called with ``CALL``.

Interval and timestamp columns are selected as text (``schedule_interval::text``,
``next_start::text``, ...) so the returned structs carry PostgreSQL's own text
renderings (e.g. ``"1 day"``) regardless of the driver's codec for those types.

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended.timescale import JobsManager

    # Register a job for a procedure taking (job_id integer, config jsonb)
    job_id = await JobsManager.add_job(
        "my_schema.my_procedure",
        schedule_interval="1 hour",
        config={"batch_size": 100},
    )

    # Inspect registered jobs
    jobs = await JobsManager.list_jobs(proc_name="my_procedure")
    for job in jobs:
        print(f"{job.job_id}: {job.proc_name} every {job.schedule_interval}")

    # Reschedule and run once
    await JobsManager.alter_job(job_id, schedule_interval="30 minutes")
    await JobsManager.run_job(job_id)

    # Remove the job
    await JobsManager.delete_job(job_id)
"""

import json
from collections.abc import Sequence
from typing import cast

import msgspec
from tortoise import connections
from tortoise.backends.base.client import BaseDBAsyncClient

from tortoise_extended._quote import quote_literal
from tortoise_extended._types import CacheValue, JsonScalar, RowMapping, RowValue
from tortoise_extended.exceptions import TimescaleError


class JobInfo(msgspec.Struct):
    """One TimescaleDB background job returned by :meth:`JobsManager.list_jobs`.

    Interval and timestamp columns are PostgreSQL text renderings (e.g.
    ``"1 day"``, ``"2026-12-21 00:00:00+00"``), ``None`` when the column is
    NULL.

    Attributes:
        job_id: Scheduler-assigned job id.
        application_name: Name of the client that registered the job.
        schedule_interval: How often the job runs (``None`` when the job uses
            fixed schedules and has no interval).
        max_runtime: Maximum runtime per execution.
        max_retries: Maximum number of consecutive failures before the job is
            paused.
        retry_period: Delay before a failed execution is retried.
        proc_schema: Schema of the procedure the job runs.
        proc_name: Name of the procedure the job runs.
        owner: Role that owns the job.
        scheduled: Whether the job is currently enabled/scheduled.
        fixed_schedule: Whether the job runs at fixed schedules rather than on
            an interval.
        config: The job's ``config`` jsonb decoded to a dict, or ``None``.
        next_start: When the job is next due to run.
        initial_start: Time the job was first eligible to run.
        hypertable_schema: Schema of the hypertable the job targets, if any.
        hypertable_name: Name of the hypertable the job targets, if any.
        check_schema: Schema of the job's ``check_config`` procedure, if any.
        check_name: Name of the job's ``check_config`` procedure, if any.
    """

    job_id: int
    application_name: str
    schedule_interval: str | None
    max_runtime: str | None
    max_retries: int
    retry_period: str | None
    proc_schema: str
    proc_name: str
    owner: str
    scheduled: bool
    fixed_schedule: bool
    config: dict[str, JsonScalar] | None
    next_start: str | None
    initial_start: str | None
    hypertable_schema: str | None
    hypertable_name: str | None
    check_schema: str | None
    check_name: str | None


def _jsonb_literal(value: dict[str, JsonScalar]) -> str:
    """Encode a dict of JSON scalars as a quoted ``jsonb`` SQL literal.

    Args:
        value: The job config mapping; every value must be a JSON scalar.

    Returns:
        The quoted ``jsonb`` literal.

    Raises:
        TimescaleError: If a value is not a JSON scalar (e.g. a nested dict or
            list), so the flat :data:`JsonScalar` contract is enforced at the
            write boundary as well as on read.
    """
    raw = cast(dict[str, CacheValue], value)
    for key, item in raw.items():
        if item is None or isinstance(item, str | int | float | bool):
            continue
        msg = (
            f"Job config value for {key!r} must be a JSON scalar, got "
            f"{type(item).__name__}"
        )
        raise TimescaleError(msg)
    return f"{quote_literal(json.dumps(value, sort_keys=True))}::jsonb"


def _decode_jsonb(value: RowValue, *, job_id: int) -> dict[str, JsonScalar] | None:
    """Decode and validate a ``config`` jsonb column.

    Accepts the decoded mapping or JSON text, requires a flat JSON object whose
    values are JSON scalars (the declared :data:`JsonScalar` contract), and
    raises :class:`TimescaleError` naming *job_id* otherwise.

    Args:
        value: The raw ``config`` column value.
        job_id: Scheduler job id, used in error messages.

    Returns:
        The validated scalar map, or ``None`` when the column is SQL NULL.

    Raises:
        TimescaleError: If the value is not valid JSON, not a JSON object, or
            contains a non-scalar value.
    """
    if value is None:
        return None
    decoded: CacheValue
    if isinstance(value, str):
        try:
            decoded = cast(CacheValue, json.loads(value))
        except json.JSONDecodeError as exc:
            msg = f"Job {job_id}: config is not valid JSON: {exc}"
            raise TimescaleError(msg) from exc
    elif isinstance(value, dict):
        decoded = cast(CacheValue, value)
    else:
        msg = (
            f"Job {job_id}: unexpected config column value of type "
            f"{type(value).__name__}"
        )
        raise TimescaleError(msg)
    if not isinstance(decoded, dict):
        msg = (
            f"Job {job_id}: config JSON must be an object, got {type(decoded).__name__}"
        )
        raise TimescaleError(msg)
    validated: dict[str, JsonScalar] = {}
    for key, item in decoded.items():
        if item is None or isinstance(item, str | int | float | bool):
            validated[key] = item
            continue
        msg = (
            f"Job {job_id}: config value for {key!r} must be a JSON scalar, "
            f"got {type(item).__name__}"
        )
        raise TimescaleError(msg)
    return validated


class JobsManager:
    """Manager for TimescaleDB background jobs (user-defined actions).

    TimescaleDB runs registered jobs in its background worker. A job points at
    a procedure with the signature ``(job_id integer, config jsonb)`` and a
    schedule; the helpers here wrap the ``add_job`` / ``alter_job`` /
    ``delete_job`` / ``run_job`` SQL API and the
    ``timescaledb_information.jobs`` view.
    """

    @staticmethod
    async def add_job(
        procedure: str,
        schedule_interval: str,
        config: dict[str, JsonScalar] | None = None,
        initial_start: str | None = None,
        scheduled: bool = True,
        fixed_schedule: bool = True,
        timezone: str | None = None,
        job_name: str | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> int:
        """Register a background job for a procedure.

        Calls ``add_job()`` (a function — ``SELECT``).

        Args:
            procedure: Procedure name (optionally schema-qualified, without an
                argument list) taking ``(job_id integer, config jsonb)``.
            schedule_interval: How often the job runs (e.g. ``"1 hour"``).
            config: JSON-serializable dict passed to the procedure as its
                ``config`` argument, or ``None`` for SQL NULL.
            initial_start: When the job may first run (timestamptz literal,
                e.g. ``"2026-01-01 00:00:00+00"``), or ``None``.
            scheduled: Whether the job is enabled immediately.
            fixed_schedule: Whether the job runs at fixed schedules.
            timezone: Timezone name used for fixed schedules, or ``None``.
            job_name: Optional human-readable job name.
            using_db: Database connection to use (default: 'default')

        Returns:
            The scheduler-assigned ``job_id``.

        Raises:
            TimescaleError: If registration fails.

        Example (illustrative; needs async context + configured DB)::

            job_id = await JobsManager.add_job(
                "my_schema.my_procedure",
                schedule_interval="1 hour",
                config={"batch_size": 100},
            )
        """
        conn = using_db or connections.get("default")

        args = [
            f"proc => {quote_literal(procedure)}::regproc",
            f"schedule_interval => INTERVAL {quote_literal(schedule_interval)}",
            f"scheduled => {str(scheduled).lower()}",
            f"fixed_schedule => {str(fixed_schedule).lower()}",
        ]
        if config is not None:
            args.append(f"config => {_jsonb_literal(config)}")
        if initial_start is not None:
            args.append(f"initial_start => TIMESTAMPTZ {quote_literal(initial_start)}")
        if timezone is not None:
            args.append(f"timezone => {quote_literal(timezone)}")
        if job_name is not None:
            args.append(f"job_name => {quote_literal(job_name)}")

        sql = f"SELECT add_job({', '.join(args)}) AS job_id"

        try:
            result = await conn.execute_query(sql)
        except Exception as exc:
            msg = f"Failed to add job for procedure {procedure!r}: {exc}"
            raise TimescaleError(msg) from exc

        rows = cast(
            Sequence[RowMapping | tuple[RowValue, ...]],
            result[1] if isinstance(result, tuple) else result,
        )
        if not rows:
            msg = f"add_job for procedure {procedure!r} returned no job_id"
            raise TimescaleError(msg)
        row = rows[0]
        if isinstance(row, dict):
            return cast(int, row["job_id"])
        return cast(int, row[0])

    @staticmethod
    async def alter_job(
        job_id: int,
        schedule_interval: str | None = None,
        max_runtime: str | None = None,
        max_retries: int | None = None,
        retry_period: str | None = None,
        scheduled: bool | None = None,
        config: dict[str, JsonScalar] | None = None,
        next_start: str | None = None,
        if_exists: bool = False,
        fixed_schedule: bool | None = None,
        initial_start: str | None = None,
        timezone: str | None = None,
        job_name: str | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> None:
        """Modify a registered job's schedule, runtime limits or config.

        Calls ``alter_job()`` (a function — ``SELECT``). Only the arguments
        passed explicitly are changed; ``None`` leaves the column untouched.

        Args:
            job_id: Id of the job to alter.
            schedule_interval: New run interval (e.g. ``"30 minutes"``).
            max_runtime: New maximum runtime per execution.
            max_retries: New consecutive-failure limit before pausing.
            retry_period: New delay before a failed execution is retried.
            scheduled: Enable (``True``) or disable (``False``) the job.
            config: Replacement config dict.
            next_start: New next-run time (timestamptz literal).
            if_exists: Don't error when the job does not exist.
            fixed_schedule: Whether the job runs at fixed schedules.
            initial_start: New initial start time (timestamptz literal).
            timezone: New timezone name used for fixed schedules.
            job_name: New human-readable job name.
            using_db: Database connection to use (default: 'default')

        Raises:
            TimescaleError: If the job cannot be altered.

        Example (illustrative; needs async context + configured DB)::

            await JobsManager.alter_job(job_id, schedule_interval="30 minutes")
        """
        conn = using_db or connections.get("default")

        args = [f"job_id => {int(job_id)}"]
        if schedule_interval is not None:
            args.append(
                f"schedule_interval => INTERVAL {quote_literal(schedule_interval)}"
            )
        if max_runtime is not None:
            args.append(f"max_runtime => INTERVAL {quote_literal(max_runtime)}")
        if max_retries is not None:
            args.append(f"max_retries => {int(max_retries)}")
        if retry_period is not None:
            args.append(f"retry_period => INTERVAL {quote_literal(retry_period)}")
        if scheduled is not None:
            args.append(f"scheduled => {str(scheduled).lower()}")
        if config is not None:
            args.append(f"config => {_jsonb_literal(config)}")
        if next_start is not None:
            args.append(f"next_start => TIMESTAMPTZ {quote_literal(next_start)}")
        if if_exists:
            args.append("if_exists => true")
        if fixed_schedule is not None:
            args.append(f"fixed_schedule => {str(fixed_schedule).lower()}")
        if initial_start is not None:
            args.append(f"initial_start => TIMESTAMPTZ {quote_literal(initial_start)}")
        if timezone is not None:
            args.append(f"timezone => {quote_literal(timezone)}")
        if job_name is not None:
            args.append(f"job_name => {quote_literal(job_name)}")

        sql = f"SELECT alter_job({', '.join(args)})"

        try:
            _ = await conn.execute_query(sql)
        except Exception as exc:
            msg = f"Failed to alter job {job_id!r}: {exc}"
            raise TimescaleError(msg) from exc

    @staticmethod
    async def delete_job(
        job_id: int,
        using_db: BaseDBAsyncClient | None = None,
    ) -> None:
        """Delete a registered job.

        Calls ``delete_job()`` (a function — ``SELECT``). The procedure the
        job pointed at is not dropped.

        Args:
            job_id: Id of the job to delete.
            using_db: Database connection to use (default: 'default')

        Raises:
            TimescaleError: If the job cannot be deleted.

        Example (illustrative; needs async context + configured DB)::

            await JobsManager.delete_job(job_id)
        """
        conn = using_db or connections.get("default")

        sql = f"SELECT delete_job({int(job_id)})"

        try:
            _ = await conn.execute_query(sql)
        except Exception as exc:
            msg = f"Failed to delete job {job_id!r}: {exc}"
            raise TimescaleError(msg) from exc

    @staticmethod
    async def run_job(
        job_id: int,
        using_db: BaseDBAsyncClient | None = None,
    ) -> None:
        """Run a registered job once, immediately.

        Calls ``run_job()`` (a procedure — ``CALL``).

        Args:
            job_id: Id of the job to run.
            using_db: Database connection to use (default: 'default')

        Raises:
            TimescaleError: If the job cannot be started.

        Example (illustrative; needs async context + configured DB)::

            await JobsManager.run_job(job_id)
        """
        conn = using_db or connections.get("default")

        sql = f"CALL run_job({int(job_id)})"

        try:
            _ = await conn.execute_query(sql)
        except Exception as exc:
            msg = f"Failed to run job {job_id!r}: {exc}"
            raise TimescaleError(msg) from exc

    @staticmethod
    async def list_jobs(
        proc_name: str | None = None,
        hypertable_schema: str | None = None,
        hypertable_name: str | None = None,
        scheduled: bool | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> list[JobInfo]:
        """List registered jobs from ``timescaledb_information.jobs``.

        Args:
            proc_name: Only jobs for this procedure name.
            hypertable_schema: Only jobs targeting this hypertable schema.
            hypertable_name: Only jobs targeting this hypertable name.
            scheduled: Only enabled (``True``) or disabled (``False``) jobs.
            using_db: Database connection to use (default: 'default')

        Returns:
            List of :class:`JobInfo` structs ordered by ``job_id``.

        Raises:
            TimescaleError: If the job list cannot be queried or a job's
                ``config`` is not a flat JSON object of scalars.

        Example (illustrative; needs async context + configured DB)::

            jobs = await JobsManager.list_jobs(proc_name="my_procedure")
            for job in jobs:
                print(f"{job.job_id}: {job.proc_name} every {job.schedule_interval}")
        """
        conn = using_db or connections.get("default")

        filters: list[str] = []
        if proc_name is not None:
            filters.append(f"proc_name = {quote_literal(proc_name)}")
        if hypertable_schema is not None:
            filters.append(f"hypertable_schema = {quote_literal(hypertable_schema)}")
        if hypertable_name is not None:
            filters.append(f"hypertable_name = {quote_literal(hypertable_name)}")
        if scheduled is not None:
            filters.append(f"scheduled = {str(scheduled).lower()}")
        where = f"WHERE {' AND '.join(filters)}" if filters else ""

        sql = f"""
            SELECT
                job_id,
                application_name::text AS application_name,
                schedule_interval::text AS schedule_interval,
                max_runtime::text AS max_runtime,
                max_retries,
                retry_period::text AS retry_period,
                proc_schema::text AS proc_schema,
                proc_name::text AS proc_name,
                owner::text AS owner,
                scheduled,
                fixed_schedule,
                config,
                next_start::text AS next_start,
                initial_start::text AS initial_start,
                hypertable_schema::text AS hypertable_schema,
                hypertable_name::text AS hypertable_name,
                check_schema::text AS check_schema,
                check_name::text AS check_name
            FROM timescaledb_information.jobs
            {where}
            ORDER BY job_id
        """

        try:
            result = await conn.execute_query(sql)
        except Exception as exc:
            msg = f"Failed to list jobs: {exc}"
            raise TimescaleError(msg) from exc

        jobs: list[JobInfo] = []
        rows = cast(
            Sequence[RowMapping | tuple[RowValue, ...]],
            result[1] if isinstance(result, tuple) else result,
        )
        for row in rows:
            if isinstance(row, dict):
                jobs.append(
                    JobInfo(
                        job_id=cast(int, row["job_id"]),
                        application_name=cast(str, row["application_name"]),
                        schedule_interval=cast(str | None, row["schedule_interval"]),
                        max_runtime=cast(str | None, row["max_runtime"]),
                        max_retries=cast(int, row["max_retries"]),
                        retry_period=cast(str | None, row["retry_period"]),
                        proc_schema=cast(str, row["proc_schema"]),
                        proc_name=cast(str, row["proc_name"]),
                        owner=cast(str, row["owner"]),
                        scheduled=cast(bool, row["scheduled"]),
                        fixed_schedule=cast(bool, row["fixed_schedule"]),
                        config=_decode_jsonb(
                            row.get("config"), job_id=cast(int, row["job_id"])
                        ),
                        next_start=cast(str | None, row["next_start"]),
                        initial_start=cast(str | None, row["initial_start"]),
                        hypertable_schema=cast(str | None, row["hypertable_schema"]),
                        hypertable_name=cast(str | None, row["hypertable_name"]),
                        check_schema=cast(str | None, row["check_schema"]),
                        check_name=cast(str | None, row["check_name"]),
                    )
                )
            else:
                jobs.append(
                    JobInfo(
                        cast(int, row[0]),
                        cast(str, row[1]),
                        cast(str | None, row[2]),
                        cast(str | None, row[3]),
                        cast(int, row[4]),
                        cast(str | None, row[5]),
                        cast(str, row[6]),
                        cast(str, row[7]),
                        cast(str, row[8]),
                        cast(bool, row[9]),
                        cast(bool, row[10]),
                        _decode_jsonb(row[11], job_id=cast(int, row[0])),
                        cast(str | None, row[12]),
                        cast(str | None, row[13]),
                        cast(str | None, row[14]),
                        cast(str | None, row[15]),
                        cast(str | None, row[16]),
                        cast(str | None, row[17]),
                    )
                )
        return jobs

    @staticmethod
    async def delete_jobs_for_hypertable(
        hypertable_name: str,
        hypertable_schema: str | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> None:
        """Delete every registered job that targets a hypertable.

        Used by :meth:`HypertableManager.drop_hypertable` to clear the table's
        retention / columnstore policy jobs before the table itself is dropped
        — a plain table or a policy-less hypertable matches no rows, so the
        cleanup is a no-op for them.

        Args:
            hypertable_name: Bare (unquoted) hypertable name.
            hypertable_schema: Bare (unquoted) schema, or ``None`` to match
                the name in every schema.
            using_db: Database connection to use (default: 'default')

        Raises:
            TimescaleError: If the job cleanup fails.

        Example (illustrative; needs async context + configured DB)::

            await JobsManager.delete_jobs_for_hypertable("events")
        """
        conn = using_db or connections.get("default")

        job_filter = f"hypertable_name = {quote_literal(hypertable_name)}"
        if hypertable_schema is not None:
            job_filter += f" AND hypertable_schema = {quote_literal(hypertable_schema)}"

        try:
            _ = await conn.execute_query(
                "SELECT delete_job(job_id) "
                f"FROM timescaledb_information.jobs WHERE {job_filter}"
            )
        except Exception as exc:
            msg = f"Failed to remove policy jobs for hypertable {hypertable_name!r}: {exc}"
            raise TimescaleError(msg) from exc
