# TimescaleDB

Managers for TimescaleDB hypertables, chunks, compression, retention, continuous aggregates and
background jobs.

## Import

```python
from tortoise_extended.timescale import (
    HypertableManager,
    CompressionManager,
    RetentionPolicy,
    ContinuousAggregateManager,
    JobsManager,
)
```

---

## HypertableManager

Convert regular tables to TimescaleDB hypertables.

| Method | Description |
|--------|-------------|
| `create_hypertable(table, time_column?, chunk_time_interval?, if_not_exists?, migrate_data?, validate_time_column?)` | Convert table to hypertable |
| `drop_hypertable(table, if_exists?)` | Drop hypertable — removes its retention/compression policy jobs first |
| `is_hypertable(table)` | Check if table is a hypertable |
| `list_hypertables(extension_schema?)` | List all hypertables |
| `add_dimension(table, column, chunk_time_interval?, number_partitions?)` | Add partitioning dimension |
| `show_chunks(table, start_time?, end_time?)` | List chunks for a hypertable |
| `move_chunk(chunk, destination_tablespace, index_destination_tablespace?, reorder_index?, verbose?)` | Move a chunk to another tablespace |
| `reorder_chunk(chunk, index?, verbose?)` | Clamp (reorder) a chunk by an index |
| `merge_chunks(chunk1, chunk2)` | Merge two adjacent chunks |
| `split_chunk(chunk, split_at)` | Split a chunk at a timestamp |
| `attach_chunk(table, chunk, slices)` | Attach an existing/detached chunk (requires `{column: [start, end]}` slices) |
| `detach_chunk(chunk)` | Detach a chunk from its hypertable |
| `set_chunk_time_interval(table, chunk_time_interval, dimension_name?)` | Change chunk time interval (`"1 day"` interval string or integer for integer time columns) |
| `set_number_partitions(table, number_partitions, dimension_name?)` | Change a space dimension's partition count |
| `set_integer_now_func(table, integer_now_func, replace_if_exists?)` | Set `now()` for an integer time column |

```python
await HypertableManager.create_hypertable(
    "events",
    time_column="created_at",
    chunk_time_interval="7 days",
)
```

``list_hypertables`` returns a list of ``HypertableInfo`` structs with
``table_name``, ``num_chunks``, ``compression_enabled`` and ``table_size``
attributes (accessed with attribute syntax, not dict subscripting):

```python
hypertables = await HypertableManager.list_hypertables()
for ht in hypertables:
    print(f"{ht.table_name}: {ht.num_chunks} chunks")
```

**Dropping a hypertable also removes its policy jobs.**
Retention and columnstore (compression) policies are TimescaleDB scheduler
*jobs*, not table constraints, so `DROP TABLE ... CASCADE` alone would leave
them registered and they would keep failing against a hypertable that no
longer exists. `drop_hypertable()` deletes every job whose
`timescaledb_information.jobs.hypertable_name` (and schema, when the name is
schema-qualified) matches the table before dropping it; a plain table or a
policy-less hypertable matches no rows, so the cleanup is a no-op for them.

**Time-column pre-check.** TimescaleDB requires the partitioning (time) column
to be part of the table's ``PRIMARY KEY`` or a ``UNIQUE`` index, otherwise
``create_hypertable()`` fails with a cryptic server error. By default
``create_hypertable`` runs a cheap introspection query and raises a clear
``TimescaleError`` before attempting the conversion when the time column is
not covered. Pass ``validate_time_column=False`` to skip the pre-check (e.g.
for unusual schemas the introspection can't model, or to avoid the extra
introspection query). If the introspection itself fails, it is ignored and
the hypertable is still attempted.

**Chunk operations and settings.** `move_chunk`, `reorder_chunk`, `merge_chunks`,
`split_chunk`, `attach_chunk` and `detach_chunk` manage individual chunks; `split_chunk` and
the settings helpers only apply where TimescaleDB supports them (`split_chunk` needs a
single-dimension hypertable, `attach_chunk` needs explicit `slices` such as
`{"created_at": ["2024-01-01", "2024-01-02"]}`). `set_chunk_time_interval` takes an interval
string for time columns or an `int` for integer time columns;
`set_integer_now_func` takes a schema-qualified, no-argument `STABLE` function returning the
integer time type. Statement forms follow the installed TimescaleDB catalog (measured on
2.32.2): `move_chunk`, `reorder_chunk` and the three settings are functions (`SELECT`);
`merge_chunks`, `split_chunk`, `attach_chunk` and `detach_chunk` are procedures (`CALL`).

```python
chunks = await HypertableManager.show_chunks("events")
await HypertableManager.detach_chunk(chunks[-1])
await HypertableManager.attach_chunk(
    "events", chunks[-1], {"created_at": ["2024-01-01", "2024-01-02"]}
)
await HypertableManager.set_chunk_time_interval("events", "1 day")
```

---

## CompressionManager

Enable and manage compression on hypertables.

| Method | Description |
|--------|-------------|
| `enable_compression(table)` | Enable compression (columnstore reloption) |
| `disable_compression(table)` | Disable compression |
| `add_compression_policy(table, compress_after="7 days")` | Auto-compress old chunks |
| `remove_compression_policy(table)` | Remove auto-compress policy |
| `compress_chunk(chunk_name)` | Manually compress a chunk |
| `decompress_chunk(chunk_name)` | Decompress a chunk |
| `get_stats(table)` | Get compression statistics |

```python
await CompressionManager.enable_compression("events")
await CompressionManager.add_compression_policy("events", compress_after="7 days")
stats = await CompressionManager.get_stats("events")
print(f"Compression ratio: {stats.compression_ratio}")
print(f"Uncompressed chunks: {stats.uncompressed_chunks}")
```

---

## RetentionPolicy

Automatic data retention (drop old chunks).

| Method | Description |
|--------|-------------|
| `set_retention(table, drop_after?)` | Set retention policy |
| `remove_retention(table)` | Remove retention policy |
| `list_policies()` | List all retention policies |
| `get_chunks_to_drop(table, older_than?)` | Preview chunks to drop |

```python
await RetentionPolicy.set_retention("events", drop_after="90 days")
chunks = await RetentionPolicy.get_chunks_to_drop("events", older_than="90 days")
```

``list_policies`` returns a list of ``RetentionPolicyInfo`` structs with
``table_name``, ``drop_after`` (a dict such as ``{"drop_after": "90 days"}``),
``schedule_interval``, ``initial_start`` and ``scheduled`` attributes
(accessed with attribute syntax, not dict subscripting):

```python
policies = await RetentionPolicy.list_policies()
for policy in policies:
    print(f"{policy.table_name}: keep {policy.drop_after}")
```

---

## JobsManager

Register, inspect, alter and run TimescaleDB background jobs (user-defined actions) stored in
`timescaledb_information.jobs`. A job points at a procedure with the signature
`(job_id integer, config jsonb)`.

| Method | Description |
|--------|-------------|
| `add_job(procedure, schedule_interval, config?, initial_start?, scheduled?, fixed_schedule?, timezone?, job_name?)` | Register a job, returns `job_id` (`SELECT add_job(...)`) |
| `alter_job(job_id, schedule_interval?, max_runtime?, max_retries?, retry_period?, scheduled?, config?, next_start?, if_exists?, fixed_schedule?, initial_start?, timezone?, job_name?)` | Change schedule/limits/config (`SELECT alter_job(...)`) |
| `delete_job(job_id)` | Delete a job (`SELECT delete_job(...)`) |
| `run_job(job_id)` | Run a job once immediately (`CALL run_job(...)`) |
| `list_jobs(proc_name?, hypertable_schema?, hypertable_name?, scheduled?)` | List jobs as `JobInfo` structs ordered by `job_id` |
| `delete_jobs_for_hypertable(hypertable_name, hypertable_schema?)` | Delete every job targeting a hypertable (used by `drop_hypertable`) |

`JobInfo` carries `job_id`, `application_name`, `schedule_interval`, `max_runtime`,
`max_retries`, `retry_period`, `proc_schema`, `proc_name`, `owner`, `scheduled`,
`fixed_schedule`, `config` (dict), `next_start`, `initial_start`, `hypertable_schema`,
`hypertable_name`, `check_schema` and `check_name`. Interval and timestamp columns are
PostgreSQL text renderings (e.g. `"1 day"`, `"2026-01-01 00:00:00+00"`).

```python
from tortoise_extended.timescale import JobsManager

job_id = await JobsManager.add_job(
    "my_schema.my_procedure",
    schedule_interval="1 hour",
    config={"batch_size": 100},
)
jobs = await JobsManager.list_jobs(proc_name="my_procedure")
await JobsManager.alter_job(job_id, schedule_interval="30 minutes")
await JobsManager.run_job(job_id)
await JobsManager.delete_job(job_id)
```

`JobsManager`, `JobInfo` are also re-exported from the package root
(`from tortoise_extended import JobsManager, JobInfo`).

---

## ContinuousAggregateManager

Manage materialized views that auto-refresh.

| Method | Description |
|--------|-------------|
| `create(view_name, source_table, query, with_data?)` | Create continuous aggregate |
| `drop(view_name, if_exists?)` | Drop continuous aggregate |
| `refresh(view_name, start_time?, end_time?)` | Refresh aggregate |
| `set_refresh_policy(view, start_offset?, end_offset?, schedule_interval?)` | Auto-refresh policy |
| `remove_refresh_policy(view)` | Remove refresh policy |
| `add_realtime_aggregate(view)` | Enable realtime aggregation |
| `list()` | List all continuous aggregates |

```python
await ContinuousAggregateManager.create(
    "daily_events",
    "events",
    "SELECT time_bucket('1 day', created_at) AS bucket, "
    "COUNT(*) AS count FROM events GROUP BY bucket",
)

await ContinuousAggregateManager.set_refresh_policy(
    "daily_events",
    start_offset="1 hour",
    schedule_interval="1 hour",
)
```

``list`` returns a list of ``ContinuousAggregateInfo`` structs with
``view_name`` and ``view_definition`` attributes (accessed with attribute
syntax, not dict subscripting):

```python
aggregates = await ContinuousAggregateManager.list()
for agg in aggregates:
    print(f"{agg.view_name}: {agg.view_definition}")
```

## Stream helpers (`SampleMixin`)

`SampleMixin` (and its identity base `SampleModel`) carries four ergonomic
classmethods for the single-row / single-stream cases. They are documented in
full on [Models → SampleMixin](models.md#samplemixin); the signatures:

| Method | Returns | Purpose |
|---|---|---|
| `record(*, stream=None, at=None, **fields)` | `Self` | Create one row, mapping the `stream` / `at` shorthands onto the partition columns |
| `latest_for_stream(stream)` | `Self \| None` | Newest row for one stream |
| `downsample(interval, *, agg="avg", field=None, stream=None, start=None, end=None)` | `list[TimeBucketRow]` | `time_bucket` rollup over the whole series |
| `gapfill(interval, *, method="locf", field, stream=None, start=None, end=None)` | `list[TimeBucketRow]` | `time_bucket_gapfill` — every bucket in the range, gaps filled or left NULL |

`record()` raises `TimescaleError` when the time column carries no default and
`at` is omitted; `gapfill()` raises when `start` / `end` are missing, `end <=
start`, or `field` is not a numeric column. `Model.latest(*orderings)` is still
the ORM helper — the stream lookup is `latest_for_stream()`.

```python
from tortoise_extended.models import SampleModel

buckets = await Event.gapfill(
    "1 hour", method="locf", field="value",
    stream=7, start=t0, end=t0 + timedelta(hours=4),
)
```

## Requirements

```sql
CREATE EXTENSION IF NOT EXISTS timescaledb;
```

## Notes

- All managers use `connections.get("default")` — ensure Tortoise ORM is initialized
- Hypertable conversion requires an empty table or `migrate_data=True`
- Continuous aggregate queries must use `time_bucket()` function
- Use `migrations/operations.py` for Aerich migration integration. `JobsManager` and `JobInfo` are exported from the package root as well.
