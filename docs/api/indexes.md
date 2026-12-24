# Indexes

HNSW and IVFFlat index types for pgvector approximate nearest-neighbor search.

## HNSWIndex

Hierarchical Navigable Small World index. Best for read-heavy workloads.

### Import

```python
from tortoise_extended import HNSWIndex
```

### Constructor

```python
HNSWIndex(
    *args,
    fields: tuple[str, ...] | list[str] | None = None,
    name: str | None = None,
    m: int = 16,
    ef_construction: int = 200,
    dist_metric: str = "vector_l2_ops",
)
```

### Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fields` | `tuple[str, ...] \| list[str] \| None` | `None` | Field names to index (keyword-only; supply this or positional expressions) |
| `m` | `int` | `16` | Max connections per layer |
| `ef_construction` | `int` | `200` | Candidate list size during build |
| `dist_metric` | `str` | `"vector_l2_ops"` | Distance metric |
| `name` | `str \| None` | `None` | Custom index name |

### Distance Metrics

| Value | Operator | Description | Matching query filter |
|-------|----------|-------------|-----------------------|
| `vector_l2_ops` | `<->` | Euclidean distance | `__l2_distance` |
| `vector_ip_ops` | `<#>` | Inner product | `__inner_product` |
| `vector_cosine_ops` | `<=>` | Cosine distance | `__cosine_distance` |
| `vector_l1_ops` | `<+>` | L1 (Manhattan) distance | `__l1_distance` |
| `halfvec_l2_ops` | `<->` | Euclidean distance on a `halfvec` column | `__l2_distance` |
| `halfvec_ip_ops` | `<#>` | Inner product on a `halfvec` column | `__inner_product` |
| `halfvec_cosine_ops` | `<=>` | Cosine distance on a `halfvec` column | `__cosine_distance` |
| `halfvec_l1_ops` | `<+>` | L1 distance on a `halfvec` column | `__l1_distance` |
| `sparsevec_l2_ops` | `<->` | Euclidean distance on a `sparsevec` column | `__l2_distance` |
| `sparsevec_ip_ops` | `<#>` | Inner product on a `sparsevec` column | `__inner_product` |
| `sparsevec_cosine_ops` | `<=>` | Cosine distance on a `sparsevec` column | `__cosine_distance` |
| `sparsevec_l1_ops` | `<+>` | L1 distance on a `sparsevec` column | `__l1_distance` |
| `bit_hamming_ops` | `<~>` | Hamming distance on a `bit` (`BitVectorField`) column | `__hamming_distance` |
| `bit_jaccard_ops` | `<%>` | Jaccard distance on a `bit` (`BitVectorField`) column | `__jaccard_distance` |

The operator class and the query filter must agree. An index is only used by
the operator that belongs to its class: a `vector_cosine_ops` index serves
`<=>` (`__cosine_distance`) and nothing else, so pairing it with
`__l2_distance` does not error — it silently falls back to a sequential scan,
leaving the HNSW index built, healthy, and unused. Pair each metric with its
own filter.

`vector_ip_ops` (`<#>`) ranks by inner product, which ranks the same way as
cosine only when **both** the stored vectors and the query vector are
L2-normalized. The library does not normalize for you.

Use the `halfvec_*` metrics when indexing a `VectorField(vector_type="halfvec")`
column (requires pgvector 0.7+); the plain `vector_*` metrics index full
precision `vector` columns, the `sparsevec_*` metrics index a `SparseVectorField`
column (`sparsevec(N)`), and `bit_hamming_ops` / `bit_jaccard_ops` index a
`BitVectorField` column (`bit(N)`).

### Field-class cross-check

`HNSWIndex.get_sql()` (and `IVFFlatIndex.get_sql()`) cross-check each real
model field participating in the index against `dist_metric` after resolving
the index expressions, raising `IndexDefinitionError` naming the field, its
field class, the `dist_metric`, and the metrics that field class accepts:

| Field class | Accepted operator-class family |
|-------------|--------------------------------|
| `VectorField` (default, `vector_type="vector"`) | `vector_*` |
| `VectorField(vector_type="halfvec")` | `halfvec_*` |
| `SparseVectorField` | `sparsevec_*` |
| `BitVectorField` | `bit_*` |

- Raw expression indexes (no field object) are skipped, and each field of a
  mixed-type index is validated against its own field class.
- Valid combinations are unchanged; write-time field checks are not affected.
- The check runs at DDL generation (`get_sql`), so the error names the
  offending field before PostgreSQL rejects the operator class.

### Usage

```python
from tortoise import fields, models
from tortoise_extended import VectorField, HNSWIndex


class Chunk(models.Model):
    id = fields.IntField(pk=True)
    content = fields.TextField()
    embedding = VectorField(dimensions=1536)

    class Meta:
        table = "chunks"
        indexes = [
            HNSWIndex(
                fields=("embedding",),
                m=32,
                ef_construction=400,
                dist_metric="vector_cosine_ops",
            )
        ]
```

### Generated DDL

```sql
CREATE INDEX "hnsw_chunks_embedding_abc123" ON chunks
USING hnsw (embedding vector_cosine_ops)
WITH (m = 32, ef_construction = 400);
```

### Parameters Guide

**m (connections per layer):**

| Value | Memory | Recall | Build Time |
|-------|--------|--------|------------|
| 8 | Low | Lower | Fast |
| 16 | Medium | Good | Medium |
| 32 | High | Better | Slow |
| 64 | Very High | Best | Very Slow |

**ef_construction (build candidate list):**

| Value | Index Quality | Build Time |
|-------|---------------|------------|
| 100 | Good | Fast |
| 200 | Better | Medium |
| 400 | Best | Slow |
| 800 | Excellent | Very Slow |

**Recommended settings:**

| Use Case | m | ef_construction | ef (query) |
|----------|---|-----------------|------------|
| General | 16 | 200 | 64 |
| High recall | 32 | 400 | 128 |
| Low memory | 8 | 100 | 32 |
| Production | 24 | 300 | 100 |

`ef` is not a constructor argument — it is the per-query `hnsw.ef_search` setting
(`SET hnsw.ef_search = 64`): higher for recall, lower for speed.

### Performance

- **Build time:** O(n × log(n))
- **Query time:** O(log(n))
- **Memory:** O(n × m × sizeof(float))
- **Recall:** >95% with proper parameters

---

## IVFFlatIndex

Inverted File with Flat quantization. Best for write-heavy workloads.

### Import

```python
from tortoise_extended import IVFFlatIndex
```

### Constructor

```python
IVFFlatIndex(
    *args,
    fields: tuple[str, ...] | list[str] | None = None,
    name: str | None = None,
    lists: int = 100,
    dist_metric: str = "vector_l2_ops",
)
```

### Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fields` | `tuple[str, ...] \| list[str] \| None` | `None` | Field names to index (keyword-only; supply this or positional expressions) |
| `lists` | `int` | `100` | Number of lists (clusters) |
| `dist_metric` | `str` | `"vector_l2_ops"` | Distance metric |
| `name` | `str \| None` | `None` | Custom index name |

`IVFFlatIndex` accepts only the operator classes pgvector publishes for IVFFlat:
`vector_l2_ops`, `vector_ip_ops`, `halfvec_l2_ops`, `halfvec_ip_ops` and `bit_hamming_ops`
(bit columns only — no `bit_jaccard_ops`, no `sparsevec_*_ops`). Any other value raises
`IndexDefinitionError` at construction. The same field-class cross-check as `HNSWIndex`
applies at `get_sql`: e.g. `halfvec_l2_ops` requires a `VectorField(vector_type="halfvec")`,
`bit_hamming_ops` requires a `BitVectorField`. pgvector itself also supports cosine IVFFlat, but this
library deliberately does not — if you need one, create it with raw SQL and pair it with
`CosineDistance`.

### Usage

```python
from tortoise import fields, models
from tortoise_extended import VectorField, IVFFlatIndex


class Chunk(models.Model):
    id = fields.IntField(pk=True)
    content = fields.TextField()
    embedding = VectorField(dimensions=1536)

    class Meta:
        table = "chunks"
        indexes = [
            IVFFlatIndex(
                fields=("embedding",),
                lists=100,
                dist_metric="vector_l2_ops",
            )
        ]
```

### Generated DDL

```sql
CREATE INDEX "ivfflat_chunks_embedding_abc123" ON chunks
USING ivfflat (embedding vector_l2_ops)
WITH (lists = 100);
```

### Lists and Probes

| Rows | Lists |
|------|-------|
| up to 1M | `rows / 1000` — 10K → 10, 100K → 100, 1M → 1000 |
| over 1M | `sqrt(rows)` — 4M → 2000, 100M → 10000 |

(These are pgvector's published starting points, not measured here.)

Set `ivfflat.probes` per query as well — pgvector's starting point is `sqrt(lists)`. Raising it
trades speed for recall; at `probes = lists` the scan is exhaustive and the planner stops using
the index entirely.

### Requirements

- Load data **before** creating the index — IVFFlat trains its lists with k-means, so an index
  built on an empty table has nothing to cluster.
- Creating the index on an empty table does **not** fail. PostgreSQL accepts the statement and
  emits `NOTICE: ivfflat index created with little data`, `DETAIL: This will cause low recall`,
  `HINT: Drop the index until the table has more data` (measured 2026-12-03, PostgreSQL 18.7 +
  pgvector 0.8.6). The index exists but is useless — drop it and rebuild after the first backfill.
- Route: create the table, load data, then create the IVFFlat index (via a later migration or a
  startup `CREATE INDEX IF NOT EXISTS` statement).

### Performance

- **Build:** k-means over the rows into `lists` clusters, so it grows with both the row count and
  `lists`.
- **Query:** scans the `probes` lists closest to the query vector; cost grows with rows per list
  (`rows / lists`) and with `probes`.
- **Memory:** one entry per indexed row plus the list centroids — less than HNSW.
- **Recall:** set by `lists` and `probes` together; under-provisioning either degrades results
  silently rather than erroring.

---

## GiSTIndex

GiST (Generalized Search Tree) index for PostgreSQL `ltree` columns. This is
the index required for the ltree operators (`@>`, `<@`, `~`, `@`) —
without it, ancestor/descendant path queries fall back to sequential scans.
The `^`-prefixed variants are not index-assisted.

### Import

```python
from tortoise_extended import GiSTIndex
```

### Constructor

```python
GiSTIndex(
    fields: tuple[str, ...],
    name: str | None = None,
)
```

### Usage

```python
from tortoise import fields, models
from tortoise_extended import LTreeField, GiSTIndex


class Category(models.Model):
    name = fields.CharField(max_length=100)
    path = LTreeField(max_length=1024)

    class Meta:
        table = "categories"
        indexes = [GiSTIndex(fields=("path",))]
```

### Generated DDL

```sql
CREATE INDEX "gist_categories_path" ON categories USING gist (path);
```

`HierarchyModel` already declares `GiSTIndex(fields=("path",))` on its
abstract `Meta` — subclass it instead of re-declaring the index.

### Requirements

- PostgreSQL + `CREATE EXTENSION IF NOT EXISTS ltree;`

---

## TrigramIndex

GIN or GiST trigram index for PostgreSQL text columns (pg_trgm) — the index behind the
`pg_trgm` similarity filters (`%`, `<%`, `%>`, `<<%`) and KNN distance ordering.

### Import

```python
from tortoise_extended import TrigramIndex
```

### Constructor

```python
TrigramIndex(
    fields: tuple[str, ...] | list[str] | None = None,
    name: str | None = None,
    method: str = "gin",  # "gin" -> gin_trgm_ops, "gist" -> gist_trgm_ops
)
```

### Usage

```python
from tortoise import fields, models
from tortoise_extended import TrigramIndex


class Document(models.Model):
    title = fields.CharField(max_length=255)

    class Meta:
        table = "documents"
        indexes = [
            TrigramIndex(fields=("title",), method="gin"),
            TrigramIndex(fields=("body",), method="gist", name="docs_body_trgm"),
        ]
```

### Generated DDL

```sql
CREATE INDEX "gin_documents_title_…" ON "documents" USING gin ("title" gin_trgm_ops);
```

`method="gin"` serves the boolean similarity filters and builds slower/larger; `method="gist"`
is smaller and cheaper to build and supports KNN distance ordering (`<->`).

### Requirements

- PostgreSQL + `CREATE EXTENSION IF NOT EXISTS pg_trgm;`
- See [pg_trgm](trigram.md) for the matching filter operators and annotate builders.

---

## Partial and expression indexes (upstream)

Neither needs anything from this package — tortoise-orm 1.1.x ships both, and `Meta.indexes`
accepts them next to `HNSWIndex` / `IVFFlatIndex` / `GiSTIndex` / `TrigramIndex`.

Expression indexes are **`Index(*expressions)`** — the indexed key is the expression itself;
there is no `WHERE` predicate (`extra` stays empty). `PartialIndex` is the one that carries the
predicate, through its equality-only `condition` dict.

```python
from pypika_tortoise import functions
from pypika_tortoise.terms import Field
from tortoise.indexes import Index, PartialIndex


class Chunk(models.Model):
    name = fields.CharField(max_length=100)
    code = fields.CharField(max_length=10)
    active = fields.BooleanField(default=True)

    class Meta:
        table = "chunks"
        indexes = (
            PartialIndex(fields=["name"], condition={"active": True}, name="chunks_active_name"),
            Index(functions.Lower(Field("name")), name="chunks_lower_name"),
            Index(functions.Upper(Field("code")), name="chunks_upper_code"),
        )
```

Measured DDL (`Tortoise.generate_schemas()`, read back from `pg_indexes`):

```sql
CREATE INDEX chunks_active_name ON chunks USING btree (name) WHERE (active = true);
CREATE INDEX chunks_lower_name  ON chunks USING btree (lower((name)::text));
CREATE INDEX chunks_upper_code  ON chunks USING btree (upper((code)::text));
```

Three caveats, each measured rather than inferred:

- **`condition` is a dict of equalities, AND-joined.** `{"active": True, "kind": "x"}` becomes
  `WHERE active = true AND kind = 'x'`. There is no `Q` support, values are rendered as literals
  (`ValueWrapper`), and the keys are emitted as-is — a column needing quoting will not survive.
- **Expressions must be pypika terms, not strings.** `functions.Lower("name")` renders
  `lower('name'::text)` — a constant index, silently useless. Wrap the column:
  `functions.Lower(Field("name"))`.
- **Two expression indexes that resolve to the same column collapse into one.** The schema
  generator de-duplicates the generated index SQL, so `Lower(name)` + `Upper(name)` produces a
  single index (the last one wins) while `Lower(name)` + `Upper(code)` produces both. Check
  `pg_indexes` after generating a schema with several expression indexes on one column.

These compose with the index types above by position in `Meta.indexes`, not by inheritance:
`PartialIndex` and `HNSWIndex` both write the trailing `extra` clause, so one object cannot be
both.

### Soft-delete partial index (`WHERE deleted_at IS NULL`)

Upstream `PartialIndex` **cannot** express `IS NULL`: its `condition` dict is rendered as
equality comparisons, and `None` becomes the literal `null`. Measured:

```python
PartialIndex(fields=["title"], condition={"deleted_at": None}).extra
# ' WHERE deleted_at = null'   ← never true; the index would be empty
```

`Index(*expressions)` covers expression keys only — no predicate. Create a soft-delete partial
index with raw SQL DDL instead, via a migration `RunSQL` operation or
`connections.get("default").execute_query(...)`:

```sql
CREATE INDEX CONCURRENTLY ix_documents_live_title
ON documents (title) WHERE deleted_at IS NULL;
```

`CONCURRENTLY` cannot run inside a transaction block. Queries only use the partial index when
their predicate carries the same `deleted_at IS NULL` clause — `SoftDeleteModel` /
`SoftDeleteQuerySet` default queries do; `with_deleted()` / `only_deleted()` deliberately do not
match it.

For `tsvector` full-text search, upstream `GinIndex` is documented in
[Full-Text Search](full-text-search.md) (import at line 19, usage at line 43).

### Soft-deleted rows and recall

Soft-delete filtering is applied by the **query** (`deleted_at IS NULL`), not by the ANN
index. HNSW still indexes soft-deleted rows until vacuum cleans the dead tuples, and a
filtered ANN scan returns fewer rows the more selective the filter is: pgvector documents
that with HNSW's default `hnsw.ef_search` of 40 and a filter matching 10% of rows only about
4 rows match on average. Decision (2026-12-24, `plan.md` §AF OD-7 / row 4922): post-filtering
stays and the recall trade-off is documented; no tombstone protocol is planned, and `Edge`
remains not soft-delete-capable by default.

- **Partial HNSW index on the live rows** — `SoftDeleteModel` / `SoftDeleteQuerySet` default
  queries always carry `deleted_at IS NULL`, so a partial index with that predicate is used by
  them (raw DDL; upstream `PartialIndex` cannot express `IS NULL`):

  ```sql
  CREATE INDEX CONCURRENTLY ix_documents_embedding_live
  ON documents USING hnsw (embedding vector_cosine_ops) WHERE deleted_at IS NULL;
  ```

  A row soft-deleted later leaves the partial index on its `UPDATE` (dead tuples can still
  limit results until vacuum); `with_deleted()` / `only_deleted()` do not match the predicate
  and do not use that index.
- **Iterative scans** — let the index keep scanning when the filter discards candidates (next
  section).
- **Models without a `deleted_at` column** are unaffected: their SQL is unchanged and no
  partial-index predicate applies.

## Filtered vector search (iterative scans)

Approximate indexes apply `WHERE` filters **after** the index scan (pgvector README). pgvector
0.8.0+ adds **iterative index scans** that keep scanning the index until enough rows pass the
filter or a cap is reached. The repository pins pgvector 0.8.6
(`docker/postgres-ext/scripts/00-extensions.sql`); these are optional session GUCs — nothing
in tortoise-extended sets them.

```sql
-- Per query: SET LOCAL is scoped to the transaction (reset at COMMIT/ROLLBACK).
BEGIN;
SET LOCAL hnsw.iterative_scan = relaxed_order;   -- off (default) | relaxed_order | strict_order
-- or for IVFFlat (no strict_order mode):
-- SET LOCAL ivfflat.iterative_scan = relaxed_order;
SELECT id, embedding <=> $1::vector AS distance
FROM documents
WHERE deleted_at IS NULL AND namespace = $2
ORDER BY distance
LIMIT 10;
COMMIT;
```

| GUC | Values / default (pgvector 0.8.6) | Notes |
|---|---|---|
| `hnsw.iterative_scan` | `off` (default), `relaxed_order`, `strict_order` | `strict_order` returns exact distance order; `relaxed_order` may return rows slightly out of order but gives better recall |
| `ivfflat.iterative_scan` | `off` (default), `relaxed_order` | IVFFlat has no `strict_order` mode |
| `hnsw.max_scan_tuples` | default `20000` | max tuples visited by iterative scans; approximate — the initial scan is unaffected. Raise `hnsw.scan_mem_multiplier` instead when raising this stops helping |
| `hnsw.scan_mem_multiplier` | default `1` (× `work_mem`) | memory cap for iterative scans |
| `ivfflat.max_probes` | default `32768` (the `lists` cap) | max probes for iterative scans; when lower than `ivfflat.probes`, `ivfflat.probes` is used |

- **Strict ordering under `relaxed_order`:** wrap the query in a materialized CTE and sort its
  output: `WITH relaxed AS MATERIALIZED (SELECT ... ORDER BY distance LIMIT 5) SELECT * FROM
  relaxed ORDER BY distance + 0` (`+ 0` is required on PostgreSQL 17+). For distance filters,
  put the filter outside the materialized CTE so the scan sees `ORDER BY ... LIMIT` alone.
- **Re-rank / over-fetch:** request more candidates than you display (e.g. `LIMIT 100`) and
  re-rank or filter app-side; when `strict_order` is off, re-sort by the returned distance.
- **Widen the basic knobs first:** `SET LOCAL hnsw.ef_search = 64` (default 40) or
  `SET LOCAL ivfflat.probes = 10` (default 1) raise recall on the first scan before iterative
  scans are needed.
- **Selective filters may prefer an exact plan:** a btree index on the filter column (or a
  composite `(tenant_id, ...)` index — see
  [Tenant Security & RLS → Tenant-scoped indexes and partitioning](../guides/tenant-security.md#tenant-scoped-indexes-and-partitioning))
  serves exact nearest-neighbour over a small candidate set, and the planner may pick a
  sequential scan + sort (exact) instead of the ANN index. Check `EXPLAIN (ANALYZE, BUFFERS)`
  before assuming the ANN index is the access path.
- **Soft delete:** `deleted_at IS NULL` is a post-filter like any other — combine a partial
  index on the live rows with iterative scans (see above and
  [Soft-deleted rows and recall](#soft-deleted-rows-and-recall)).
- **Scope of these claims:** the GUC names, defaults and semantics mirror the pgvector 0.8.6
  README and source (`src/hnsw.c`, `src/ivfflat.c`); the test suite does not measure recall
  and sets none of these settings.

### Other vector index extensions (optional, not integrated)

pgvector is the only vector index engine this package targets — `HNSWIndex` / `IVFFlatIndex`
emit pgvector DDL only. Other options stay optional and non-integrated: `pgvectorscale`
(StreamingDiskANN), `VectorChord` / `pgvecto.rs` successors and `pg_vectorsearch` (PRISM) are
listed in the [Future-Proofing Guide §2](../../TORTOISE_EXTENDED_FUTURE.md). None is added to
`lifecycle.EXTENSIONS` or the Docker init scripts, and none is exercised by this repository's
gate. If you adopt one, create its indexes with raw SQL DDL (migration `RunSQL` or
`connections.get(...).execute_query(...)`, the same escape hatch as the partial-index recipe)
— no `Meta.indexes` class is provided.

---

## Comparison

| Feature | HNSW | IVFFlat |
|---------|------|---------|
| Build time | Slower | Faster |
| Query time | Faster | Slower |
| Memory | Higher | Lower |
| Recall | Higher | Lower |
| Write performance | Lower | Higher |
| Best for | Read-heavy | Write-heavy |
| Index size | ~2x data | ~1x data |

Choice notes and rebuild triggers live in
[Performance Tuning → Choosing HNSW or IVFFlat](../guides/performance.md#choosing-hnsw-or-ivfflat).

## Rebuild guidance

| Index | Maintained on writes? | When to rebuild | How |
|-------|----------------------|-----------------|-----|
| `HNSWIndex` | Yes — new rows enter the graph on insert/update/delete | Not for new data; only when changing `m` / `ef_construction` (baked into the built graph) | `DROP INDEX` + `CREATE INDEX` (`CONCURRENTLY` on live tables) |
| `IVFFlatIndex` | No — `lists` centroids are trained at build time | After a large bulk load or a major distribution shift; any change to `lists` | `DROP INDEX` + `CREATE INDEX` after data exists |

`CREATE INDEX CONCURRENTLY` / `DROP INDEX CONCURRENTLY` avoid blocking writes but cannot run
inside a transaction block.

## Creating Indexes

### At Model Definition

```python
class Chunk(models.Model):
    embedding = VectorField(dimensions=1536)

    class Meta:
        indexes = [HNSWIndex(fields=("embedding",), m=32, ef_construction=400)]
```

### After Data Insertion

```python
# Create the IVFFlat index after loading data
await connections.get("default").execute_query("""
    CREATE INDEX ivfflat_chunks_embedding
    ON chunks USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);
""")
```

### In Migrations

```python
from tortoise.migrations.operations import RunSQL

operations = [
    RunSQL(
        sql="CREATE INDEX hnsw_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops) WITH (m = 32, ef_construction = 400);",
        reverse_sql="DROP INDEX hnsw_chunks_embedding;",
    )
]
```

## Notes

- HNSW indexes are created with the table
- IVFFlat indexes require data to exist
- Both indexes are approximate (not exact)
- Recall improves with more resources (memory, build time) and, for filtered queries, with
  iterative scans / wider `ef_search` / `probes` (see
  [Filtered vector search (iterative scans)](#filtered-vector-search-iterative-scans))
- Distance metric must match query filter (cosine query → cosine index)
