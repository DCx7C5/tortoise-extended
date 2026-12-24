# Performance Tuning

## Overview

This guide covers optimization strategies for tortoise-extended in production environments.

## Vector Search Optimization

### Index Selection

| Use Case | Recommended Index | Parameters |
|----------|-------------------|------------|
| Read-heavy | HNSW | m=32, ef_construction=400 |
| Write-heavy | IVFFlat | lists=sqrt(rows) |
| Balanced | HNSW | m=16, ef_construction=200 |
| Low memory | IVFFlat | lists=100 |

Full parameter, operator-class and DDL reference: [Indexes](../api/indexes.md).

#### Choosing HNSW or IVFFlat

- **HNSW** — read-heavy / recall-first. Maintained incrementally: new rows enter the graph on
  write, so **no rebuild is needed after a bulk load**. `m` and `ef_construction` are baked into
  the built graph — change them by DROP + CREATE. `ef_search` is per query
  (`SET hnsw.ef_search = 64`), not a constructor argument. Memory ≈ 2× the raw vectors.
- **IVFFlat** — write-heavy / memory-bound. `lists` centroids are trained from the rows present
  at build time (an index created on an empty table emits a `NOTICE` and is effectively empty).
  **Rebuild (DROP + CREATE) after a large bulk load or a big distribution shift**; `lists` stays
  fixed until rebuild. Memory ≈ 1× vectors; queries are slower than HNSW.
- Both indexes serve only the operator class of their `dist_metric` — pair it with the matching
  distance filter or PostgreSQL silently falls back to a sequential scan (see the
  [operator-class table](../api/indexes.md#distance-metrics)).
- Rebuild live tables with `CREATE INDEX CONCURRENTLY` / `DROP INDEX CONCURRENTLY` (cannot run
  inside a transaction block) — see [Indexes → Creating Indexes](../api/indexes.md#creating-indexes).
- **Filtered queries lose results (post-filtering):** pgvector applies `WHERE` filters *after*
  the index scan, so a selective filter (or `deleted_at IS NULL` over many soft-deleted rows)
  returns fewer hits than `LIMIT`. Widen `ef_search`/`probes`, enable pgvector 0.8 iterative
  scans (`SET LOCAL hnsw.iterative_scan = relaxed_order` / `ivfflat.iterative_scan =
  relaxed_order`) or add a partial index for the common predicate — full recipe and caps in
  [Indexes → Filtered vector search (iterative scans)](../api/indexes.md#filtered-vector-search-iterative-scans)
  and [Soft-deleted rows and recall](../api/indexes.md#soft-deleted-rows-and-recall).

### Query Optimization

```python
# Bad: No LIMIT, no filtering
entities = await Entity.all()

from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance

# Good: LIMIT + annotated distance
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)

# Better: Type filter + annotated distance
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(type="TECHNOLOGY", distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)
```

(The distance has to be annotated because a filter name is not an orderable field; the later
snippets on this page assume those two imports.)

For filtered vector queries the `WHERE` clause is applied after the ANN scan. A highly
selective filter can be faster **and exact** as a btree lookup on the filter column plus a
sort, or a sequential scan — check `EXPLAIN (ANALYZE, BUFFERS)` before assuming the ANN index
is the access path, and see
[Indexes → Filtered vector search (iterative scans)](../api/indexes.md#filtered-vector-search-iterative-scans)
for the iterative-scan settings.

### Batch Operations

```python
# Bad: Individual inserts
for entity in entities:
    await Entity.create(**entity)

# Good: Bulk insert
await Entity.bulk_create([Entity(**entity) for entity in entities])
```

### Memory Management

```python
# Estimate memory usage
dimensions = 1536
rows = 1_000_000

# Vector storage
vector_storage = rows * (4 + dimensions * 4) / (1024**3)  # ~5.7 GB

# HNSW index (2x vector storage)
hnsw_storage = vector_storage * 2  # ~11.4 GB

# IVFFlat index (1x vector storage)
ivfflat_storage = vector_storage  # ~5.7 GB

# Total
total_storage = vector_storage + hnsw_storage  # ~17.1 GB
```

## Graph Traversal Optimization

### Index Strategy

`NodeMixin` subclasses and `Edge` **enforce** their composite index sets at class creation
(Tortoise does not inherit `Meta.indexes` from abstract bases):

- `NodeMixin` declares `(namespace, depth)` by default — add the indexes your queries need, or
  opt out with `indexes = ()`.
- `Edge` declares `(source_id, edge_type)`, `(target_id, edge_type)` and
  `(source_id, target_id, edge_type)`; a custom edge table with the same columns should declare
  the same three composites.

Common graph access patterns and the index that serves each:

| Access pattern | Ideal index | Notes |
|---|---|---|
| Outgoing walk (`e.source_id = n.<node_key>`) with optional `edge_type` filter | `(source_id, edge_type)` | `Edge` default; its `source_id` prefix also serves unfiltered outgoing walks |
| Incoming walk (`e.target_id = n.<node_key>`) with optional `edge_type` filter | `(target_id, edge_type)` | `Edge` default |
| Both directions / `between_any` / `Edge.for_node(node_id)` cleanup | `(source_id, edge_type)` + `(target_id, edge_type)` | `for_node` matches either endpoint (bitmap OR) |
| Pair probe (`from_id` → `to_id`) / `shortest_path` edge lookup | `(source_id, target_id, edge_type)` | `Edge` default |
| Node join on the resolved `node_key` (default pk, or explicit `node_key` such as `uid`) | primary-key / unique index on that column | `Model` pk is indexed; `UnifiedIdModel.uid` is unique |
| Tree reads over `NodeMixin` parent links (`children`, `path_to_root`, `descendants`) | `(namespace, depth)` plus the `parent_id` index on the concrete model | `NodeMixin` declares `(namespace, depth)` by default |
| `ltree` containment (`HierarchyModel`) | `GiSTIndex(fields=("path",))` | declared on `HierarchyModel` — see [GiSTIndex](../api/indexes.md#gistindex) |
| `HybridSearch` vector branch / `GraphVectorSearch` | `HNSWIndex` / `IVFFlatIndex` with the matching `dist_metric` | see [Vector Search Optimization](#vector-search-optimization) |
| `HybridSearch` full-text branch (`t.<text_field>_tsv`) | upstream `GinIndex` on the `tsvector` column | see [Full-Text Search](../api/full-text-search.md) |
| `pg_trgm` similarity filters / KNN distance ordering | `TrigramIndex` — GIN for boolean filters, GiST for `<->` ordering | see [Trigram and fuzzy text matching](#text-and-trigram-optimization) |
| Tenant-scoped reads under RLS (`tenant_id = ...` / `namespace = ...`) | composite btree with the tenant key first, then the filter/order columns; partial indexes for fixed literals | see [Tenant Security & RLS → Tenant-scoped indexes and partitioning](tenant-security.md#tenant-scoped-indexes-and-partitioning) |

Soft-deleted rows are filtered in the query (`deleted_at IS NULL`); a partial index for that
predicate needs raw DDL (upstream `PartialIndex` cannot express `IS NULL`) — recipe in
[Indexes → Partial and expression indexes](../api/indexes.md#partial-and-expression-indexes-upstream).
Because the ANN index still holds soft-deleted rows until vacuum, filtered vector searches on
tables with many soft deletions are a recall trade-off — see
[Indexes → Soft-deleted rows and recall](../api/indexes.md#soft-deleted-rows-and-recall) and
[Filtered vector search (iterative scans)](../api/indexes.md#filtered-vector-search-iterative-scans).

### Depth Limiting

**Hop depth — not fan-out — is the documented cost cliff:** each extra hop compounds the
recursive-CTE work. The illustrative latency / RPS tables live in
[Graph Traversal performance](../architecture/graph-traversal.md#performance) and
[Architecture overview](../architecture/overview.md#performance-characteristics); fan-out is
**unmeasured** (the harness walks chain/random edges — reproduce on your hardware with
`uv run python benchmarks/bench_graph_traversal.py`, docker PG required).

| Result depth / hops | Guidance |
|---|---|
| 1–2 | Preferred for GraphRAG; keep `max_depth` explicit (`neighbors` defaults to `1`, `GraphVectorSearch` / `Graph.search` default `max_hops=2`) |
| 3–4 | Bounded `max_depth` only; confirm the walk uses the edge composites above (`EXPLAIN ANALYZE`); widening the vector seed (`max_results` / `ef_search`) is usually cheaper than going deeper |
| 5+ | Treat as a red flag — redesign the query (materialized neighborhood, or an external graph engine — see [When to switch](#when-to-switch)). Existing defaults (`ancestors`/`descendants` 10, `has_cycle` 20, `shortest_path`/`all_paths` 6, `find_cycles` 10, `NodeMixin.descendants` safety 1000) are deliberately permissive and unchanged; cap them per call |

```python
# Bad: unbounded traversal
traversal = GraphTraversal(Entity, Relationship)
neighbors = await traversal.neighbors(node_id=entity.id, max_depth=10)

# Good: Limited depth
neighbors = await traversal.neighbors(node_id=entity.id, max_depth=2)
```

**Defaults reviewed 2026-12-24 (`plan.md` §AF OD-1 / row 4920): unchanged.** The permissive
defaults listed above stay as they are (changing them would be a behaviour break); cap
`max_depth` / `max_hops` at the call site and treat results at 5+ hops as a red flag.

**Early termination (decided 2026-12-24, OD-10 / row 4921): no dedicated API.** There is no
early-termination parameter on `GraphTraversal`, `pathfinding` or the `Graph` facade — bound
the walk and stop app-side, or drop to a raw `RecursiveCTE` whose **recursive term** carries
the prune predicate (a terminal-node condition, a visited-set filter or a node budget):

```sql
-- recursive term of a hand-built RecursiveCTE: prune inside the term, keep the depth bound
WHERE e.source_id = walk.id
  AND walk.depth < $1
  AND NOT coalesce(n.stop, false)
```

Keep the recursive CTE parameterized and soft-delete / namespace predicates inside the term
just like the shipped builders do (see [Recursive CTE](../api/recursive-cte.md) and
[Graph Traversal](../api/graph-traversal.md)).

### When to Switch

| Option | Use it when | Trade-offs |
|---|---|---|
| Adjacency list + recursive CTE (`NodeMixin`/`Edge`, `GraphTraversal`, `pathfinding`) | Default for 1–2 hop GraphRAG queries, heterogeneous nodes, frequently changing edges, one ACID database with vector + FTS | Cost grows with hop depth; deep arbitrary graph algorithms get expensive |
| `ltree` materialized path (`HierarchyModel` + `LTreeField` + `GiSTIndex`) | One hierarchy per table with frequent ancestor / descendant / subtree containment queries and rare restructuring | Path maintenance on moves; available as an explicit base, not a general-purpose default |
| External graph engine | Measured 3+ hop latency violates your SLO and deep traversal / graph algorithms are the product | Second datastore to run and keep consistent; Apache AGE is rejected — see [Design Decisions](../architecture/design-decisions.md); 85% of GraphRAG use cases stay in PostgreSQL (see the [comparison table](../architecture/graph-traversal.md#comparison-with-graph-databases)) |

### Materialized Views

```sql
-- Pre-compute 1-hop neighborhoods
CREATE MATERIALIZED VIEW entity_neighbors AS
SELECT
    e.id AS entity_id,
    e.title,
    r.target_id,
    t.title AS target_title,
    r.edge_type
FROM entities e
JOIN relationships r ON e.id = r.source_id
JOIN entities t ON r.target_id = t.id;

-- Refresh periodically
REFRESH MATERIALIZED VIEW entity_neighbors;
```

### Query Patterns

```python
# Bad: Multiple queries per node
entity = await Entity.get(title="Python")
outgoing = await Relationship.outgoing(source_id=entity.id).all()
incoming = await Relationship.incoming(target_id=entity.id).all()

# Good: eager-load the related node in a single batch
from tortoise.query_utils import Prefetch

nodes = await Entity.all().prefetch_related(
    Prefetch("relationships", queryset=Relationship.all().select_related("target"))
)
```

## Text and Trigram Optimization

Fuzzy / typo-tolerant matching runs on PostgreSQL `pg_trgm` — filter operators and `annotate()`
builders are documented in [pg_trgm](../api/trigram.md); the index type in
[TrigramIndex](../api/indexes.md#trigramindex).

```python
from tortoise import fields, models
from tortoise_extended import TrigramIndex, similarity


class Document(models.Model):
    title = fields.CharField(max_length=255)

    class Meta:
        table = "documents"
        indexes = [TrigramIndex(fields=("title",), method="gin")]


# Boolean similarity filters (GIN-served). They compare against the session GUC
# pg_trgm.similarity_threshold (default 0.3) — SET pg_trgm.similarity_threshold = 0.2 to widen.
docs = await Document.filter(title__trigram_similarity="postgres")

# Score and order with annotate builders (word_similarity / strict_word_similarity / show_trgm too)
scored = (
    await Document.annotate(score=similarity("title", "postgres"))
    .filter(score__gte=0.4)
    .order_by("-score")
    .limit(10)
)
```

- `method="gin"` serves the boolean similarity filters (`%`, `<%`, `%>`, `<<%`); use
  `method="gist"` for KNN distance ordering (`<->` / `__similarity_distance`) — GIN is faster to
  query, GiST supports ordered distance.
- The boolean filters have no threshold argument (pattern string only); pass an explicit cutoff
  with the distance filters (`[pattern, threshold]`) or by filtering the annotated score.
- `TrigramIndex` is declared in `Meta.indexes` like the other index types; see
  [Indexes](../api/indexes.md#trigramindex) for DDL and requirements.

### Optional FTS quality: `unaccent` and `fuzzystrmatch`

Neither extension is installed by tortoise-extended (never in `lifecycle.EXTENSIONS` or the
Docker init). Both are PostgreSQL-contributed and marked *trusted*, so a non-superuser with
`CREATE` on the database can install them from a migration:

```sql
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS fuzzystrmatch;
```

**`unaccent` — diacritic-insensitive search.** It strips accents from lexemes; put it in a
text search configuration so the explicit config name keeps `to_tsvector` immutable:

```sql
CREATE TEXT SEARCH CONFIGURATION en_unaccented (COPY = english);
ALTER TEXT SEARCH CONFIGURATION en_unaccented
    ALTER MAPPING FOR hword, hword_part, word WITH unaccent, english_stem;

-- PostgreSQL's documented example: accented text matches the unaccented query
SELECT to_tsvector('en_unaccented', 'Hôtel de la Mer') @@ to_tsquery('en_unaccented', 'Hotels');
```

The `unaccent(text)` function itself is **not immutable** (its dictionary is looked up at run
time), so PostgreSQL rejects it directly in an index expression or generated column. Wrap it
in an `IMMUTABLE` SQL function pinning the dictionary, then index the same expression:

```sql
CREATE OR REPLACE FUNCTION immutable_unaccent(txt text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS
$$ SELECT unaccent('public.unaccent', txt) $$;  -- schema-qualify to your install schema

CREATE INDEX ix_documents_title_unaccent
ON documents USING gin (to_tsvector('english', immutable_unaccent(title)));
```

**`fuzzystrmatch` — phonetic and edit-distance matching.** Complements `pg_trgm` (which stays
the indexable fuzzy path): `levenshtein` / `levenshtein_less_equal` score typo distance
(arguments up to 255 characters; the `_less_equal` form stops early once `max_d` is
exceeded), and `daitch_mokotoff` returns `text[]` phonetic codes matched with `&&` (GIN
indexable; suited to non-English names). `soundex`, `difference`, `metaphone`, `dmetaphone`
and `dmetaphone_alt` do **not** work well with multibyte (UTF-8) encodings — avoid them for
non-ASCII data.

```sql
-- the candidate set is bounded by a primary filter; distance only orders/prunes it
SELECT id, title
FROM documents
WHERE tenant_id = $1 AND levenshtein(code, $2) <= 2
ORDER BY levenshtein(code, $2)
LIMIT 10;
```

A function call like `levenshtein(code, $2) <= 2` cannot use a btree index unless the value is
stored in a generated column or compared against a constant expression index; narrow with
`pg_trgm` or FTS first and let fuzzystrmatch rank or prune the small candidate set. FTS-side
notes: [Full-Text Search → Optional FTS-quality extensions](../api/full-text-search.md#optional-fts-quality-extensions-unaccent-fuzzystrmatch).

## Cost and latency guardrails (opt-in)

`tortoise_extended.guards` is an opt-in pair of helpers — nothing in the core query builders
applies a budget or timeout on its own, and defaults are unchanged:

```python
from tortoise_extended.exceptions import FieldDefinitionError
from tortoise_extended.guards import QueryBudget, apply_statement_timeout, validate_budget

budget = validate_budget(max_hops=3, max_results=20, statement_timeout_ms=500)

async with in_transaction() as conn:
    await apply_statement_timeout(conn, budget)  # or apply_statement_timeout(conn, 500)
    rows = await run_bounded_query(conn, budget)
```

- `QueryBudget` is a frozen, slotted dataclass with optional `max_hops`, `max_depth`,
  `max_results` and `statement_timeout_ms` (`int | None = None`); `validate_budget(...)`
  rejects bools, non-ints and non-positive values with `FieldDefinitionError` naming the field
  and value. Constructing `QueryBudget` directly does not validate.
- `apply_statement_timeout(connection, budget_or_ms)` executes the parameterized SQL
  `SELECT set_config('statement_timeout', $1, true)` with the duration bound as a parameter
  (for example `"500ms"`) — transaction-scoped, so it resets automatically at
  `COMMIT` / `ROLLBACK`. It never interpolates the number into SQL.
- The helpers only validate and set the timeout; enforcing `max_hops` / `max_depth` /
  `max_results` stays in your own query code (and in the traversal keyword arguments). There
  is no token estimation and no caching layer.

## Connection Pool Tuning

### Pool Sizes

| Environment | `minsize` | `maxsize` | Connect timeout |
|-------------|-----------|-----------|-----------------|
| Development | 1 | 5 | 30s |
| Production | 5 | 20 | 60s |
| High Traffic | 10 | 50 | 30s |
| Batch Processing | 20 | 100 | 120s |

The query parameters are `minsize` / `maxsize` — **no underscore**. `min_size` / `max_size` are
silently ignored and the pool stays at Tortoise's default `1` / `5` (measured, Tortoise 1.1.9).
`timeout` is asyncpg's connect timeout, not an acquire timeout: once every pooled connection is
checked out, `acquire()` waits indefinitely.

### Configuration

```python
await Tortoise.init(
    db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test"
    "?minsize=5"
    "&maxsize=20"
    "&timeout=60"
    "&max_inactive_connection_lifetime=300",
    modules={"models": ["myapp.models"]},
)
```

### Monitoring

```python
# Tortoise's asyncpg client keeps the pool private — there is no `.pool` attribute
pool = connections.get("default")._pool
print(f"Size: {pool.get_size()}")
print(f"Idle: {pool.get_idle_size()}")
```

## Query Optimization

### Index Usage

```python
# Verify the planner uses the index instead of a sequential scan
sql = "EXPLAIN ANALYZE SELECT * FROM entities WHERE type = 'TECHNOLOGY'"
result = await connections.get("default").execute_query(sql, [])
print(result[1])
```

Indexes are declared on the model (`Meta.indexes`) or via raw DDL; PostgreSQL
picks them automatically when the query shape matches.

### Query Analysis

```sql
-- Analyze query performance
EXPLAIN ANALYZE
SELECT e.id, e.title, e.type
FROM entities e
WHERE e.embedding <=> $1::vector < 0.5
ORDER BY e.embedding <=> $1::vector
LIMIT 10;
```

### Caching

```python
# Initialize Redis once at startup
from tortoise import Tortoise, fields, models
from tortoise_extended import RedisCache, cached
from tortoise_extended.models import CacheableModel
from tortoise_extended.cache import CachedQuerySet

await RedisCache.init(url="redis://localhost:6379/0")
await Tortoise.init(
    db_url="postgres://user:pass@localhost:5432/db",
    modules={"models": ["myapp.models"]},
)


# Model-level cache (CacheableModel) — auto-invalidated on save/delete
class Entity(CacheableModel):
    _cache_ttl = 600
    title = fields.CharField(max_length=512)

    class Meta:
        table = "entities"


entity = await Entity.get_cached(id="uuid-here")

# Query-level cache (CachedQuerySet — a drop-in QuerySet subclass)
from tortoise_extended.cache import CachedQuerySet

rows = await CachedQuerySet(Event).filter(kind="click").cache(ttl=300)


# Function-level cache
@cached(ttl=300)
async def search(query: str):
    return await execute_search(query)
```

See [Cache (Redis)](../api/cache.md) for the full API.

## Batch Processing

### Bulk Insert

```python
# Process in chunks
async def bulk_insert(entities: list[dict], chunk_size: int = 1000):
    for i in range(0, len(entities), chunk_size):
        chunk = entities[i : i + chunk_size]
        await Entity.bulk_create([Entity(**entity) for entity in chunk])
```

### Parallel Processing

```python
import asyncio


async def parallel_search(query_embeddings: list[list[float]]):
    async def search_single(embedding):
        return (
            await Entity.annotate(
                distance=CosineDistance("embedding", ValueWrapper(embedding))
            )
            .filter(distance__lte=0.5)
            .order_by("distance")
            .limit(10)
        )

    # Execute in parallel
    tasks = [search_single(emb) for emb in query_embeddings]
    results = await asyncio.gather(*tasks)

    return results
```

## Monitoring

### Metrics to Track

1. **Query latency** — p50, p95, p99
2. **Connection pool usage** — active, idle, waiting
3. **Index size** — HNSW vs IVFFlat memory usage
4. **Cache hit rate** — query_cache hit_count / total queries
5. **Traversal depth** — average and max depth

### Logging

```python
import logging

logging.basicConfig(level=logging.INFO)
logging.getLogger("tortoise").setLevel(logging.DEBUG)
logging.getLogger("asyncpg").setLevel(logging.DEBUG)
```

### Profiling

```python
import cProfile
import pstats


async def profile_search():
    profiler = cProfile.Profile()
    profiler.enable()

    # Execute search
    results = (
        await Entity.annotate(
            distance=CosineDistance("embedding", ValueWrapper(query_vec))
        )
        .filter(distance__lte=0.5)
        .order_by("distance")
        .limit(10)
    )

    profiler.disable()
    stats = pstats.Stats(profiler)
    stats.sort_stats("cumulative")
    stats.print_stats(20)
```

### Statement statistics with `pg_stat_statements` (opt-in, not installed)

`pg_stat_statements` is **not** installed by tortoise-extended — it is absent from
`lifecycle.EXTENSIONS` and `docker/postgres-ext/scripts/00-extensions.sql` because it needs a
server-level preload and a PostgreSQL restart. If you want cluster-wide statement statistics,
enable it yourself:

```ini
# postgresql.conf (server-level; requires a restart) — or postgres -c shared_preload_libraries=...
shared_preload_libraries = 'pg_stat_statements'
```

```sql
-- once per database
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

-- top statements by total time (normalized text: literals become $1, $2, ...)
SELECT calls,
       round(total_exec_time::numeric, 2) AS total_ms,
       round(mean_exec_time::numeric, 2) AS mean_ms,
       rows,
       query
FROM pg_stat_statements
ORDER BY total_exec_time DESC
LIMIT 20;

-- reset the counters
SELECT pg_stat_statements_reset();
```

- **Bound parameter values are not shown**: statements are normalized to `$n` placeholders and
  tracked with call counts and timings — you get the statement shape, not the bound literals.
- Never add it to `lifecycle.EXTENSIONS` (that `CREATE EXTENSION` runs unconditionally at setup
  and fails without the preload) or to the Docker init.

### Plan logging with `auto_explain` (opt-in, not installed)

`auto_explain` is **not** installed or preloaded by tortoise-extended either (same reason as
`pg_stat_statements`: it is a server-level module). It logs the execution plan of slow
statements automatically — useful for catching a graph or hybrid query that only misbehaves in
production. Load it per session (superuser, no restart) or through the preload list:

```ini
# postgresql.conf (server-level; requires a restart)
shared_preload_libraries = 'pg_stat_statements,auto_explain'
```

```sql
-- session-level alternative (superuser; requires no restart)
LOAD 'auto_explain';

-- nothing is logged until a threshold is set (default -1 = disabled); 0 logs every statement
SET auto_explain.log_min_duration = '250ms';

-- EXPLAIN ANALYZE output; per-node timing runs for ALL statements, not just logged ones
SET auto_explain.log_analyze = on;
SET auto_explain.log_timing = off;              -- row counts without per-node clock overhead
SET auto_explain.log_nested_statements = on;    -- statements inside functions (off = top-level only)
SET auto_explain.log_parameter_max_length = 0;  -- default -1 logs bound parameter values in full
```

- All `auto_explain.*` settings are superuser-only; the module exposes no SQL functions.
- **Sensitivity:** `auto_explain.log_parameter_max_length` defaults to `-1`, which logs bound
  parameter values **in full** — set `0` (or a byte cap) when tenant ids or query text are
  sensitive (compare the `pg_stat_statements` note above: it never shows bound values).
- `log_analyze = on` adds per-node timing to every statement executed on the server, logged or
  not; set `log_timing = off` or turn it on only in a diagnostic session.
- Never add it to `lifecycle.EXTENSIONS` or the Docker init scripts — like
  `pg_stat_statements` it needs a preload and is absent from the pinned image.

### Retrieval observability hooks (opt-in, in-core)

`tortoise_extended.observability` is a zero-cost-when-disabled hook surface for measuring
retrieval calls from application code — no tokenizer, no server module, no third-party
dependency (stdlib plus the package's own `exceptions` module):

```python
from tortoise_extended.observability import (
    RetrievalEvent,
    emit_retrieval_event,
    recall_at_k,
    set_retrieval_hook,
)

def on_event(event: RetrievalEvent) -> None:
    metrics.observe(
        "retrieval", 1, tags={"op": event.op, "namespace": event.namespace or ""}
    )

set_retrieval_hook(on_event)
emit_retrieval_event(
    RetrievalEvent(op="hybrid_search", namespace="docs", result_count=8, duration_ms=4.2)
)

# Offline relevance check: share of relevant pks present in the first k results
score = recall_at_k(expected=[1, 2, 3], retrieved=[3, 2, 9], k=2)  # 2/3
```

- The hook lives in a `ContextVar` (per task/context, default `None`); with no hook
  installed `emit_retrieval_event` returns after one lookup, and callers can skip building
  the event entirely. A hook that raises is caught and logged as a warning through
  `tortoise_extended.observability` — the query result is unaffected.
- `RetrievalEvent` is a frozen slotted dataclass (`op`, `namespace`, `result_count`,
  optional `duration_ms`, `recall_at_k`); `recall_at_k(expected, retrieved, *, k=10)` treats
  `expected` as a set and counts hits in `retrieved[:k]` (`0.0` for empty `expected`,
  `FieldDefinitionError` unless `k` is an `int >= 1` — `bool` is rejected).
- Hook call sites inside the retrieval helpers (`HybridSearch`, `GraphVectorSearch`,
  `HybridRetriever`) are a separate opt-in wiring slice — today you emit events yourself
  around your calls.

## Production Checklist

- [ ] HNSW indexes created with proper parameters
- [ ] Connection pool sized appropriately
- [ ] Query limits enforced
- [ ] Materialized views created for frequent traversals
- [ ] Cache enabled for repeated queries
- [ ] Monitoring configured
- [ ] Logging level set to INFO
- [ ] Backup strategy in place
- [ ] Load testing completed
- [ ] Failover configured

## Common Issues

### Slow Queries

```python
# Check query core
sql = "EXPLAIN ANALYZE SELECT ..."
result = await connections.get("default").execute_query(sql, [])

# Add missing index
await connections.get("default").execute_query("""
    CREATE INDEX ix_entities_type ON entities(type);
""")
```

### High Memory Usage

```python
# Reduce HNSW parameters
class Chunk(models.Model):
    embedding = VectorField(dimensions=1536)

    class Meta:
        indexes = [HNSWIndex(fields=("embedding",), m=8, ef_construction=100)]
```

### Connection Pool Exhaustion

```python
# Increase pool size (minsize / maxsize, not min_size / max_size)
await Tortoise.init(
    db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test?minsize=10&maxsize=50",
    modules={"models": ["myapp.models"]},
)
```

### Index Build Timeout

```python
# Build the index without blocking writes
await connections.get("default").execute_query("""
    CREATE INDEX CONCURRENTLY ivfflat_entities_embedding
    ON entities USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);
""")
```
