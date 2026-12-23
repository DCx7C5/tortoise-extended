# Architecture Overview

## System Components

```
┌─────────────────────────────────────────────────────────────┐
│                     Application Layer                        │
├─────────────────────────────────────────────────────────────┤
│                    tortoise-extended                         │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │  VectorField │  │ HNSW/IVFFlat │  │ RecursiveCTE │      │
│  │  LTreeField  │  │  GiSTIndex   │  │ GraphTraversal │    │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │ HybridSearch │  │ BaseGraphNode│  │ Timescale +  │      │
│  │ GraphVector  │  │ BaseGraphEdge│  │ Redis cache  │      │
│  │ Search       │  │ Hierarchy    │  │ (optional)   │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
├─────────────────────────────────────────────────────────────┤
│                      tortoise-orm                            │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │    Models    │  │   QuerySet   │  │  Backends    │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
├─────────────────────────────────────────────────────────────┤
│                     asyncpg + pgvector                       │
├─────────────────────────────────────────────────────────────┤
│                   PostgreSQL 18 + Extensions                 │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │   pgvector   │  │ TimescaleDB  │  │  ltree/trgm  │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
└─────────────────────────────────────────────────────────────┘
```

## Data Flow

### Write Path

```
Application
    ↓
tortoise-extended (VectorField serialization)
    ↓
tortoise-orm (QuerySet → SQL generation)
    ↓
asyncpg (pgvector codec → text encoding, "[0.1,0.2]")
    ↓
PostgreSQL (INSERT + index update)
```

### Read Path (Vector Search)

```
Application
    ↓
tortoise-extended (pgvector filter syntax)
    ↓
tortoise-orm (QuerySet → SQL generation)
    ↓
asyncpg (pgvector codec → text decoding)
    ↓
PostgreSQL (IVFFlat/HNSW index scan)
    ↓
Results (list[float] or list[dict])
```

### Read Path (Graph Traversal)

```
Application
    ↓
tortoise-extended (RecursiveCTE / GraphTraversal / pathfinding)
    ↓
asyncpg (conn.execute_query)
    ↓
PostgreSQL (recursive CTE execution)
    ↓
Results (list[dict])
```

## Module Responsibilities

| Module | Responsibility | Key Functions |
|--------|---------------|---------------|
| `fields/vector.py` | pgvector column type | Binary decoding, string parsing |
| `fields/char_enum.py` | `TEXT`-backed enum column | `CharEnumField` |
| `fields/ltree.py` | ltree column type | Materialized path storage |
| `fields/ipv4.py` | inet column type | IPv4 validation, dotted-quad conversion |
| `fields/inet.py` | inet column type | IPv4 + IPv6 host addresses |
| `fields/macaddr.py` | macaddr columns | `MacAddrField` / `MacAddr8Field` |
| `fields/citext.py` | case-insensitive text column | `CitextField` |
| `fields/pgcrypto.py` | encrypted `bytea` column | `PGPEncryptedField` (not indexable) |
| `fields/cached.py` | Redis-cached fields | `CachedField` / `RedisPrimaryField`, `cached_get`/`cached_set`/`cached_invalidate`, `prefetch_cached` |
| `fields/_cached_base.py` | cached-field base | wraps an inner field, mirrors its column contract |
| `fields/_cache_codec.py` | cache value codec | tagged JSON envelope |
| `fields/path.py` | text path column | `pathlib.Path` normalization |
| `fields/url.py` | validated URL column | Scheme/netloc validation |
| `fields/uuid.py` | UUID4/UUID7 columns | Auto-generation defaults |
| `fields/char.py` | `TEXT`-backed character column | Python-side `MaxLengthValidator` |
| `indexes/hnsw_index.py` | ANN index creation | HNSW, IVFFlat DDL |
| `indexes/ltree_index.py` | GiST index creation | ltree GiST DDL |
| `indexes/_dialect.py` | Index dialect guard | Shared PostgreSQL-dialect check for index DDL |
| `expressions/graph_filters.py` | Distance operators | L1, L2, cosine, inner product; bit-only Hamming, Jaccard |
| `expressions/recursive_cte.py` | CTE construction | Anchor + union pattern |
| `expressions/graph_traversal.py` | Graph traversal | Ancestors, descendants, neighbors |
| `expressions/graph_vector_search.py` | Graph + vector compositor | `GraphVectorSearch` hybrid traversal |
| `expressions/pathfinding.py` | Pathfinding | Shortest path, all paths, cycles |
| `expressions/hybrid_search.py` | Hybrid search | Vector + FTS weighted scoring |
| `expressions/ltree_filters.py` | ltree operators | Ancestor/descendant/lquery/ltxtquery filters (indexed and `^` non-indexed) |
| `expressions/ltree_functions.py` | ltree functions | `nlevel`, `subltree`, `subpath`, `lca`, `ltree2text`, `text2ltree` builders |
| `expressions/pgcrypto.py` | pgcrypto helpers | `Digest`, `DigestHex`, `HMACDigest` |
| `expressions/graph.py` | Graph facade | `Graph` over traversal, pathfinding, vector search |
| `expressions/_node_key.py` | Node join-key resolution | `node_key_column` (resolved node key column for traversal/pathfinding/`Graph*`) |
| `expressions/fusion.py` | Rank/score fusion | `reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank` |
| `expressions/distinct_on.py` | `DISTINCT ON` | PostgreSQL `DISTINCT ON` as hydrated models |
| `expressions/windows.py` | Window functions | `row_number` / `rank` / `dense_rank` / `ntile` + aggregates |
| `expressions/_soft_delete.py` | Soft-delete detection | `soft_delete_column` |
| `expressions/_edge_filter.py` | Edge filter helper | shared edge-type clause + live-row predicate |
| `models/base.py` | Model base | `Model` (BigInt pk) |
| `models/unified.py` | Unified-id base | `UnifiedIdModel` (BigInt pk + UUID7 `uid`) |
| `models/user.py` | User base model | `UserModel` (email/password auth) |
| `models/mixins.py` | Timestamp mixins | `TimestampMixin` / `TimestampEndMixin` |
| `models/soft_delete.py` | Soft delete | `SoftDeleteModel` + `SoftDeleteQuerySet` |
| `models/soft_delete_node.py` | Soft-deleting tree | `SoftDeleteNode` + `SoftDeleteNodeQuerySet` (subtree soft delete) |
| `models/unified_node.py` | Integer-keyed tree | `UnifiedNode` (`UnifiedIdModel` + `NodeMixin`) |
| `models/versioned.py` | Optimistic locking | `VersionMixin` (`version` + guarded save) |
| `models/cached_mixin.py` | Cached-field sync | `CachedFieldsMixin` (write-through/delete) |
| `models/node.py` | Graph nodes | plain `NodeMixin` + `Node` (UUID7 identity) + slotted `NodeTree` |
| `models/graph_edge.py` | Graph edges | `Edge` (typed/weighted edge base class) |
| `models/polymorphic.py` | Polymorphic refs | `PolymorphicRefMixin` + `ref_label`, `resolve_ref_model` |
| `models/hierarchy_model.py` | ltree trees | `HierarchyModel` for ltree models |
| `models/cacheable_model.py` | Redis row caching | `CacheableModel` |
| `models/sample.py` | Time-series base | `SampleMixin` + `SampleModel` (COPY ingestion, rollups) |
| `models/time_series.py` | Time-series base | `TimeSeriesModel`, subclass of `SampleModel` |
| `timescale/hypertable.py` | Hypertable manager | Create/drop/list hypertables |
| `timescale/compression.py` | Compression manager | Chunk compression policies |
| `timescale/retention.py` | Retention policies | Auto-delete old chunks |
| `timescale/continuous_aggregate.py` | Continuous aggregates | Auto-refresh materialized views |
| `timescale/stream.py` | Stream helpers | `TimeBucketRow`, COPY/rollup SQL helpers |
| `bulk.py` | COPY ingestion | `Model.bulk_insert` (asyncpg COPY for any model) |
| `lifecycle.py` | Startup helpers | `ensure_extensions`, `setup` |
| `pagination.py` | Offset pagination | `QuerySet.paginate`, `PageInfo` |
| `queryset.py` | QuerySet helpers | `QuerySet.random`, `random_ordering` |
| `exceptions.py` | Error hierarchy | `TortoiseExtendedError` and domain errors |
| `_endpoint.py` | Endpoint field guards | `is_uuid_field`, `has_uuid_endpoints` (both endpoints UUID-derived) |
| `_quote.py` | SQL quoting | shared identifier/literal quoting |
| `_types.py` | Type aliases | concrete type aliases + duck-typed protocols |
| `stubs/tortoise-stubs/` | Typing overlay | local tortoise-orm stubs for the strict type gate |
| `cache/` | Redis caching | RedisCache, CachedQuerySet, decorators |
| `migrations/operations.py` | Migration ops | TimescaleDB operations |

## Monkey-Patch Strategy

The package applies monkey-patches at import time:

1. **`VectorField` registration** — installs `VectorField` into `tortoise.fields` (identity-guarded). `LTreeField` is **not** registered there; it is exported from `tortoise_extended` and its filters are patched
2. **`HNSWIndex` / `IVFFlatIndex` / `GiSTIndex` registration** — Adds the index types to `tortoise.indexes`
3. **`get_filters_for_field`** — Adds the pgvector (`__l2_distance`, `__cosine_distance`, `__inner_product`) and ltree (`__ancestor_of`, `__descendant_of`, `__match`, ...) filters (patches both `tortoise.filters` and `tortoise.models`)
4. **pgvector codec** — Injects the **text** codec (`set_type_codec` without `format=`) for both
   `vector` and `halfvec` into every asyncpg connection via the pool init callback
5. **`QuerySet.paginate`** — installs this package's offset pagination
6. **`QuerySet.random`** — installs `ORDER BY RANDOM()` ordering
7. **`Model.bulk_insert`** — installs the asyncpg `COPY` bulk loader
8. **Migration serialization** — Patches `MigrationWriter._format_operation` so `CreateHypertable` / `CreateContinuousAggregate` round-trip through the built-in `tortoise.migrations` writer (generic deconstruct-based fallback for custom operations)

These patches are applied once when `import tortoise_extended` executes, and can also be applied explicitly via the public `tortoise_extended.patch()` function (idempotent, safe to call repeatedly). They are safe because they extend existing functions without modifying core behavior.

## Why Monkey-Patching?

Tortoise ORM doesn't provide plugin hooks for:
- Custom field types (no registration API)
- Custom query filters (no filter factory)
- Custom index types (no index factory)
- Custom migration operations (requires generator patch)
- Custom codec registration (requires connection pool patch)

The alternative was forking tortoise-orm or maintaining a separate package with duplicated code. Monkey-patching allows us to extend the ORM without maintaining a fork.

## Performance Characteristics

| Operation | Latency | Throughput |
|-----------|---------|------------|
| Vector insert (1536-dim) | <1ms | 10K rows/sec |
| HNSW query (top-10) | <5ms | 2K queries/sec |
| IVFFlat query (top-10) | <10ms | 1K queries/sec |
| 1-hop graph traversal | <1ms | 20K queries/sec |
| 2-hop graph traversal | <10ms | 5K queries/sec |
| 3-hop graph traversal | <100ms | 500 queries/sec |
| Full-text search | <5ms | 3K queries/sec |

Hop depth — not fan-out — is the documented cost cliff for traversal (fan-out is unmeasured; the
harness walks chain/random edges). See
[Graph Traversal → Performance](graph-traversal.md#performance) for the hop table and
[Performance Tuning](../guides/performance.md#graph-traversal-optimization) for the index matrix,
hop-depth guidance and when-to-switch advice.
