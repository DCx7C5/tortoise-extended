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
`IndexDefinitionError` at construction. pgvector itself also supports cosine IVFFlat, but this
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
- Recall improves with more resources (memory, build time)
- Distance metric must match query filter (cosine query → cosine index)
