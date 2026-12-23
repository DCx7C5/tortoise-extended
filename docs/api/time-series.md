# Time-Series Models (TimescaleDB)

`TimeSeriesModel` (a time-series subclass of `SampleModel`) turns any Tortoise model into a
time-series table: hypertable + optional stream dimension, a composite
`(stream, time DESC)` index, compression/retention policies, COPY-based
bulk ingestion, and typed ORM-style query helpers that wrap the raw SQL
Tortoise cannot express (`DISTINCT ON`, `time_bucket`, `first`/`last`).

Requires PostgreSQL + TimescaleDB.

## Quick Reference

```python
from tortoise_extended import TimeBucketRow
from tortoise_extended.models import SampleModel, TimeSeriesModel
# TimeSeriesModel is a time-series subclass of SampleModel (same behaviour)
```

## Model

```python
import tortoise_extended  # noqa: F401 — apply patches
from tortoise import fields
from tortoise_extended.models import TimeSeriesModel


class Event(TimeSeriesModel):
    created_at = fields.DatetimeField(use_tz=True)
    stream_id = fields.IntField()
    value = fields.FloatField()
    token_count = fields.IntField(default=0)

    class Meta:
        table = "events"
```

`TimeSeriesModel` subclasses `SampleModel`, which extends `Model` (the
BigInt `id` is inherited); subclass it and add your own columns. `SampleModel`
remains the identity base and `SampleMixin` the pk-free alternative.
Configuration is class-level:

| Attribute | Default | Meaning |
|-----------|---------|---------|
| `time_field` | `"created_at"` | time partition column |
| `stream_field` | `"stream_id"` | stream/tenant/device partition column |
| `chunk_time_interval` | `"1 day"` | hypertable chunk width |
| `number_partitions` | `4` | space dimension count (power of two; `None` disables) |
| `compress_after` | `None` | optional compression policy delay (e.g. `"7 days"`) |
| `drop_after` | `None` | optional retention policy (e.g. `"90 days"`) |

## DDL — the composite PK requirement

TimescaleDB requires **every unique index / primary key to include all
partitioning columns** (time *and* space). Tortoise only supports
single-column pks, so create the table with a composite pk via raw DDL or a
migration, then call `setup()`:

```sql
CREATE TABLE events (
    id BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    stream_id INT NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (id, created_at, stream_id)
);
```

```python
# Idempotent — safe on every startup
await Event.setup()
```

## Ingestion — COPY

```python
await Event.bulk_insert(
    [
        Event(id=i, stream_id=stream, value=0.5)
        for i, stream in enumerate(range(4), start=1)
    ]
)
```

`bulk_insert` loads rows through asyncpg `COPY` (3–10× faster than
`bulk_create`). It requires **explicit primary keys** on every instance —
COPY cannot use identity defaults; use `bulk_create` when IDs are
database-generated. The stream method delegates to the general
[`Model.bulk_insert`](models.md#modelbulk_insert--copy-ingestion-any-model),
which also refuses models that declare relation fields (a `COPY` record cannot
carry them).

## Queries

### Latest event per stream (`DISTINCT ON`)

```python
latest = await Event.latest_per_stream(stream_ids=[1, 2, 3])
# → list[Event], newest per stream, streams ordered ascending
```

Optional `after` (datetime) and `limit` (int) arguments apply the filter
and cap the result after the `DISTINCT ON`.

### Per-stream rollups (`time_bucket`)

```python
rows = await Event.time_series(
    "1 hour",
    aggregate="avg",
    field="value",
    start=now - timedelta(days=1),
    end=now,
    stream_ids=[1],
)
# → list[TimeBucketRow(stream_id, bucket, value, count)]
```

Aggregates: `count`, `avg`, `sum`, `min`, `max`, `first`, `last`
(`first`/`last` use the TimescaleDB ordered aggregates and require the time
column). Bucket widths support `<count> <unit>` — microseconds, milliseconds,
seconds, minutes, hours, days, weeks (plural forms are accepted).
`month`/`year` are rejected (variable-length intervals cannot be bound as a
fixed parameter).

### Pure-ORM range

```python
rows = await Event.in_range(start, end, stream_ids=[1]).all()
```

A plain Tortoise QuerySet (`time >= start AND time < end`, newest first)
for cases that do not need raw SQL.

## Stream + vector hybrid

`TimeSeriesModel`, `VectorField` and `HNSWIndex` compose directly: a time-series table can
carry a pgvector embedding column and be queried for the nearest neighbours inside a time (and
stream) window. No separate base class exists — add the `VectorField` to the subclass and the
index to the table.

```python
import tortoise_extended  # noqa: F401 — apply patches (before Tortoise.init())
from tortoise import fields
from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance, VectorField
from tortoise_extended.models import TimeSeriesModel


class EventEmbedding(TimeSeriesModel):
    created_at = fields.DatetimeField(use_tz=True)
    stream_id = fields.IntField()
    value = fields.FloatField(default=0.0)
    embedding = VectorField(dimensions=3)

    class Meta:
        table = "event_embeddings"
```

`ensure_extensions()` (or `setup()`) installs `vector` and `timescaledb`; the same composite-PK
rule applies — **every primary key / unique index must include both partitioning columns**
(`created_at` and `stream_id`). Tortoise emits single-column primary keys, so create the table and
the HNSW index with raw DDL (or a migration), then convert it into a hypertable with `setup()`:

```sql
CREATE TABLE event_embeddings (
    id BIGINT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    stream_id INT NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    embedding vector(3) NOT NULL,
    PRIMARY KEY (id, created_at, stream_id)
);

CREATE INDEX event_embeddings_embedding_hnsw
    ON event_embeddings USING hnsw (embedding vector_cosine_ops);
```

```python
await EventEmbedding.setup()  # idempotent; makes the table a hypertable
```

The same index can also be declared as `HNSWIndex(fields=("embedding",), dist_metric=
"vector_cosine_ops")` in `Meta.indexes` when the table is created by `generate_schemas()` (for
example with `number_partitions = None` and a time-only key). On a large existing table, creating
the HNSW index after the initial `bulk_insert` is faster.

### Time-filtered nearest neighbour

Annotate the distance with `CosineDistance` (from
[graph filters](graph-filters.md)), constrain the time/stream window and order by the
annotation:

```python
from datetime import UTC, datetime, timedelta

cutoff = datetime.now(UTC) - timedelta(hours=1)
nearest = (
    await EventEmbedding.filter(created_at__gte=cutoff, stream_id=1)
    .annotate(distance=CosineDistance("embedding", ValueWrapper(query_vec)))
    .order_by("distance")
    .limit(10)
)
```

The time predicate narrows the scan to a few chunks and the `ORDER BY <-> LIMIT k` shape lets
pgvector use the HNSW index for the remaining rows. The distance must be an annotation — the
`embedding__cosine_distance` filter name is not a model field and cannot be ordered.

**`hnsw.ef_search` is per-query, not a constructor argument.** pgvector's default is 40; raise it
for recall and lower it for latency:

```python
from tortoise import connections

await connections.get("default").execute_query("SET LOCAL hnsw.ef_search = 64")
```

(`SET LOCAL` applies inside the current transaction; a plain `SET` applies to the connection for
the rest of its lifetime.) See [Indexes](indexes.md) for the `HNSWIndex` constructor options.
