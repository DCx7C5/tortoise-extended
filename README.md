# tortoise-extended

Tortoise ORM extensions for PostgreSQL graph, vector and time-series workloads — pgvector fields
and indexes, recursive CTEs and graph traversal, TimescaleDB hypertables, ltree hierarchies, and
optional Redis caching. Requires **Python 3.14+** and **PostgreSQL 18+**; the package
monkey-patches tortoise-orm at import time.

## Features

**Vector & pgvector**
- **`VectorField`** — pgvector `vector` / `halfvec` column (self-contained, no `tortoise-embeddings`)
- **`SparseVectorField` / `BitVectorField`** — pgvector `sparsevec(N)` (1-based `dict[int, float]`) and PostgreSQL `bit(N)` (`'0'`/`'1'` string) columns
- **`HNSWIndex` / `IVFFlatIndex`** — pgvector ANN index types
- **Distance filters** — `__l1_distance`, `__l2_distance`, `__cosine_distance`, `__inner_product`; bit-only `__hamming_distance` / `__jaccard_distance` on `BitVectorField`
- **`HybridSearch`** — weighted vector + full-text (`ts_rank_cd`) scoring
- **Fusion utilities** — reciprocal rank fusion, weighted score fusion, MMR diversity re-ranking

**Graph & hierarchy**
- **`RecursiveCTE`** — builder for recursive Common Table Expressions
- **`GraphTraversal` + pathfinding** — ancestors, descendants, neighbours, shortest path, all paths, cycle detection
- **`GraphVectorSearch` / `Graph` facade** — single-query graph + vector compositor; model-class API over traversal, pathfinding and graph-scoped vector search
- **`BaseNode` (+ `NodeMixin`), `BaseGraphEdgeModel`, `BaseHierarchyModel`** — reusable graph bases
- **`LTreeField` + ltree filters and function builders** — PostgreSQL `ltree` hierarchy column, `@>`/`<@`/`~`/`@` filters (plus non-indexed `^@>`/`^<@`/`^~`), and `nlevel`/`subltree`/`subpath`/`lca`/`ltree2text`/`text2ltree` annotate builders
- **`pg_trgm`** — trigram similarity filters (`%`, `<%`, `%>`, `<<%`, distance operators), annotate builders (`similarity`, `word_similarity`, `strict_word_similarity`, `show_trgm`) and `TrigramIndex` (GIN/GiST) — see [pg_trgm](docs/api/trigram.md)

**Time-series (TimescaleDB)**
- **`SampleMixin` / `BaseSample` / `BaseTimeSeriesModel`** — BigInt-identity time-series bases (hypertable + optional stream dimension, COPY ingestion, rollups)
- **Managers** — `HypertableManager` (hypertables, chunk ops, settings), `CompressionManager`, `RetentionPolicy`, `ContinuousAggregateManager`, `JobsManager`
- **Migration operations** — `CreateHypertable`, `CreateContinuousAggregate`
- **Stream + vector hybrid** — `VectorField` + `HNSWIndex` compose on a `BaseTimeSeriesModel` hypertable (see [time-series](docs/api/time-series.md#stream--vector-hybrid))

**Columns, models & caching**
- **Field types** — `CharField`, `CharEnumField`, `IPv4Field`, `InetField`, `MacAddrField` / `MacAddr8Field`, `CitextField`, `PathField`, `URLField`, `UUID4Field` / `UUID7Field`, `PGPEncryptedField`
- **Model bases** — `BaseModel` (BigInt pk), `UnifiedIdModel`, `BaseUserModel` (argon2id auth), `TimestampMixin`, `BaseSoftDeleteModel` + `SoftDeleteQuerySet`, `BaseSoftDeleteNode`, `BaseUnifiedNode`, `VersionMixin`
- **Redis caching** (optional `redis` extra) — `RedisCache`, `BaseCacheableModel`, `CachedQuerySet`, `@cached`, `CachedField` / `RedisPrimaryField`, `CachedFieldsMixin`
- **pgcrypto helpers** — `Digest`, `DigestHex`, `HMACDigest`, `PGPSymEncrypt` / `PGPSymDecrypt`
- **QuerySet & query helpers** — `QuerySet.paginate` + `PageInfo`, `QuerySet.random`, `distinct_on()`, window functions, `Model.bulk_insert` (asyncpg COPY), `ensure_extensions` / `setup`

## When to use what

Every public export has a **Use when / Not when** row in the [LLM Reference matrix](docs/guides/llm-reference.md):

**Columns & vectors**

| Need | Use | Not when | Docs |
|------|-----|----------|------|
| Dense embeddings + ANN index | `VectorField`; `HNSWIndex` (read-heavy, no training) · `IVFFlatIndex` (write-heavy, needs existing data) | sparse/binary vectors; empty vectors; exact recall; empty table for IVFFlat; unsupported metric opclass | [VectorField](docs/api/vector-field.md), [Indexes](docs/api/indexes.md) |
| Sparse embeddings | `SparseVectorField` | dense `VectorField`; Hamming/Jaccard are bit-only | [Fields](docs/api/fields.md) |
| Binary bitstrings | `BitVectorField` | float embeddings; variable-length bitstrings | [Fields](docs/api/fields.md) |
| Distance operators & filters | `CosineDistance`, `L2Distance`, `L1Distance`, `InnerProduct` (+ `__l1_distance` … `__inner_product`), `HammingDistance`/`JaccardDistance` (+ `__hamming_distance`/`__jaccard_distance`, bit-only) | Hamming/Jaccard on float/sparse vectors; L1 with IVFFlat (no opclass) | [Graph Filters](docs/api/graph-filters.md) |
| Other column types | `CharField`, `CharEnumField` (+ `CharEnumFieldInstance`), `IPv4Field`, `InetField`, `MacAddrField`/`MacAddr8Field`, `CitextField`, `PathField`, `URLField`, `UUID4Field`/`UUID7Field`, `PGPEncryptedField` | DB-enforced `VARCHAR` length (`CharField` enforces in Python only), native PostgreSQL `ENUM`, case-sensitive text, filterable/indexable ciphertext | [Fields](docs/api/fields.md) |
| Cached columns | `CachedField` (Postgres-first), `RedisPrimaryField` (Redis-first), `CachedFieldsMixin` (outermost base), `cached_get`/`cached_set`/`cached_invalidate`/`prefetch_cached` | no Redis extra; non-scalar values; models without cached fields | [Caching](docs/guides/caching.md) |
| Low-level filter plumbing | `get_vector_filters`, `get_sparse_vector_filters`, `get_bit_vector_filters`, `get_ltree_filters`, `get_trigram_filters`, `vector_encoder` | normal model fields — filters register automatically | [Graph Filters](docs/api/graph-filters.md) |

**Full text, trigram, fusion**

| Need | Use | Not when | Docs |
|------|-----|----------|------|
| Fuzzy text similarity | `TrigramSimilarity`, `WordSimilarity`, `WordSimilarityCommutator`, `StrictWordSimilarity`, `SimilarityDistance`, `WordSimilarityDistance`, `WordSimilarityDistanceCommutator`, `StrictWordSimilarityDistance`, `StrictWordSimilarityDistanceCommutator`; builders `similarity`, `word_similarity`, `strict_word_similarity`, `show_trgm`; `TrigramIndex` | exact equality (B-tree); `PathField`/`LTreeField`/vector columns (excluded by design); without `pg_trgm` | [pg_trgm](docs/api/trigram.md) |
| Keyword search | upstream `TSVectorField`, `SearchQuery`, `SearchRank`, `SearchHeadline`, `Lexeme` (`tortoise.contrib.postgres`) | combining with vector ranking → `HybridSearch` | [Full-Text Search](docs/api/full-text-search.md) |
| Vector + keyword ranking | `HybridSearch` | keyword-only (`TSVectorField`) or vector-only (distance filters) | [Hybrid Search](docs/api/hybrid-search.md) |
| Fuse ranked lists / diversify | `reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank`, `ranking_from_hits`, `scores_from_hybrid_rows` | one ranked list; already-comparable scores (`weighted_score_fusion`); no diversity need (`diversity_rerank`) | [Fusion](docs/api/fusion.md) |

**Graph & hierarchy**

| Need | Use | Not when | Docs |
|------|-----|----------|------|
| Materialized tree paths | `LTreeField`; filters `LTreeAncestorOf`, `LTreeDescendantOf`, `LTreeMatch`, `LTreeLtxtqueryMatch` (+ non-indexed `LTreeStrictAncestorOf`/`LTreeStrictDescendantOf`/`LTreeStrictMatch`); builders `nlevel`, `subltree`, `subpath`, `lca`, `ltree2text`, `text2ltree`; `GiSTIndex` | cyclic/heterogeneous graphs; strict `^` variants are not GiST-indexed | [LTreeField](docs/api/ltree-field.md) |
| Tree / graph models | `BaseHierarchyModel` (ltree), `BaseNode` + `NodeMixin` (+ `NodeTree`), `BaseGraphEdgeModel`, `BaseUnifiedNode`, `BaseSoftDeleteNode` + `SoftDeleteNodeQuerySet` | stacking pk-bearing bases; `BaseGraphNodeModel` is a deprecated alias (old code only); `Meta.indexes` is not inherited | [Graph](docs/api/graph.md) |
| Graph traversal & compositors | `GraphTraversal` (+ `TraversalNode`, `NeighborNode`), `GraphVectorSearch` (+ `GraphVectorHit`), `Graph` | FK-parent trees where `NodeMixin` helpers suffice; vector-only search; models without `source_id`/`target_id` | [Graph Traversal](docs/api/graph-traversal.md), [Graph + Vector](docs/api/graph-vector-search.md) |
| Paths / cycles / custom SQL | `shortest_path`, `all_paths`, `find_cycles`, `RecursiveCTE` | one-hop lookups (plain filter); dense graphs without `max_hops`; an existing traversal/pathfinding helper fits | [Pathfinding](docs/api/pathfinding.md), [Recursive CTE](docs/api/recursive-cte.md) |

**Models, mixins, query helpers**

| Need | Use | Not when | Docs |
|------|-----|----------|------|
| Base / identity | `BaseModel` (BigInt pk), `UnifiedIdModel` (BigInt pk + UUID7 `uid`), `BaseUserModel` (argon2id email/password) | stacking `BaseModel` with `BaseNode`/`BaseGraphEdgeModel`/`BaseHierarchyModel`/`BaseSample`; OAuth/external identity for `BaseUserModel` | [Model Bases](docs/api/models.md) |
| Timestamps / locking | `TimestampMixin` (`created_at`/`updated_at`), `TimestampEndMixin` (`created_at` + caller-managed `ended_at`), `VersionMixin` (optimistic locking, `VersionMismatchError`) | caller-managed end time with `TimestampMixin`; write-once/append-only tables with `VersionMixin` | [Model Bases](docs/api/models.md) |
| Soft delete | `BaseSoftDeleteModel` + `SoftDeleteQuerySet`, `BaseSoftDeleteNode` + `SoftDeleteNodeQuerySet` | hard-deleted rows; `SoftDeleteQuerySet` without a soft-delete base; stacking `BaseSoftDeleteModel` + `NodeMixin` manually | [Model Bases](docs/api/models.md) |
| Redis row / query caching | `RedisCache`, `RedisCacheBackend`, `BaseCacheableModel`, `CachedQuerySet`, `cached`, `cached_method`, `invalidate`; helpers `CacheBackend`, `CacheKey`, `CacheNamespace`, `Serializer`, `JSONSerializer`, `NullSerializer`, `PickleSerializer` | no `redis` extra or no `RedisCache.init()`; rows that must never be stale; `PickleSerializer` on untrusted cache content | [Cache](docs/api/cache.md) |
| Pagination / ordering / distinct | `paginate` + `PageInfo`, `QuerySet.paginate`, `random_ordering` / `QuerySet.random`, `distinct_on` | deep offset pagination (use keyset); `ORDER BY RANDOM()` on large tables | [Pagination](docs/api/pagination.md), [QuerySet](docs/api/queryset.md) |
| Window functions | `row_number`, `rank`, `dense_rank`, `ntile`, `sum_over`, `avg_over`, `count_over`, `min_over`, `max_over` | whole-result aggregates (`GROUP BY`); unsupported frame clauses | [Windows](docs/api/windows.md) |
| Fast bulk load | `bulk_insert` / `Model.bulk_insert` (asyncpg `COPY`) | models with relations (refused); DB-generated pks | [Model Bases](docs/api/models.md#modelbulk_insert--copy-ingestion-any-model) |

**Time-series (TimescaleDB)**

| Need | Use | Not when | Docs |
|------|-----|----------|------|
| Append-heavy sample tables | `BaseSample`, `SampleMixin`, `BaseTimeSeriesModel` (+ `setup()`, `bulk_insert`, rollups → `TimeBucketRow`, `Aggregate`) | plain tables; time column not covered by a PK/unique index | [Time-Series Models](docs/api/time-series.md) |
| Hypertables, compression, retention, aggregates, jobs | `HypertableManager` (+ `HypertableInfo`), `CompressionManager` (+ `CompressionStats`), `RetentionPolicy` (+ `RetentionPolicyInfo`), `ContinuousAggregateManager` (+ `ContinuousAggregateInfo`), `JobsManager` (+ `JobInfo`) | non-hypertable tables; full history with retention; continuous aggregates without `time_bucket()`; application-side scheduling for `JobsManager` | [TimescaleDB](docs/api/timescale.md) |
| TimescaleDB migrations | `CreateHypertable`, `CreateContinuousAggregate` | runtime-only setups (`HypertableManager.create_hypertable` / `setup()`) | [Migrations](docs/api/migrations.md) |

**pgcrypto, lifecycle, errors**

| Need | Use | Not when | Docs |
|------|-----|----------|------|
| In-database hash / encrypt | `Digest`, `DigestHex`, `HMACDigest`, `PGPSymEncrypt`, `PGPSymDecrypt`, `PgCryptoError` | filtering/indexing ciphertext (`PGPEncryptedField` is not indexable and refuses `str`); unkeyed `Digest` where keyed `HMACDigest` is meant | [pgcrypto](docs/api/pgcrypto.md) |
| Startup / patching | `ensure_extensions`, `setup`, `SetupReport`, `patch` | schemas managed externally; late import after `Tortoise.init()` (raises `TortoiseExtendedError`) | [API index](docs/api/index.md) |
| Errors | `TortoiseExtendedError` hierarchy: `CacheError` → `CacheKeyError`, `CacheSerializationError`, `CacheDataError`, `CacheBackendNotInitializedError`, `RedisCacheError`; `FieldDefinitionError`, `VectorFieldError`, `LTreeFieldError`, `IndexDefinitionError`, `GraphError`, `GraphTraversalError`, `HierarchyError`, `RecursiveCTEError`, `HybridSearchError`, `PgCryptoError`, `TimescaleError`, `MigrationOperationError`, `PatchConflictError`, `SetupError`, `TortoiseVersionError`, `VersionMismatchError` | catching a specific failure with the base class | [Exceptions](docs/api/exceptions.md) |

The [LLM Reference matrix](docs/guides/llm-reference.md) adds import paths, decision trees, filter syntax and worked scenarios for every export.

## Quick start

No PyPI release yet — install from git and pin a release tag (add `[redis]` for caching):

```bash
uv add "tortoise-extended @ git+https://github.com/DCx7C5/tortoise-extended@v0.4.0"
```

```python
import tortoise_extended  # noqa: F401 — apply patches (must be imported BEFORE Tortoise.init())

from pypika_tortoise import ValueWrapper
from tortoise import Tortoise, fields
from tortoise.models import Model
from tortoise_extended import CosineDistance, HNSWIndex, VectorField


class Entity(Model):
    title = fields.CharField(max_length=255)
    embedding = VectorField(dimensions=1536)

    class Meta:
        table = "entities"
        indexes = [HNSWIndex(fields=("embedding",), m=32, ef_construction=400)]


await Tortoise.init(
    db_url="postgres://user:pass@localhost:5432/graphrag",
    modules={"models": ["__main__"]},
)

# Distance is an annotation, not a field: annotate it, then order/filter by it.
entities = (
    await Entity.annotate(distance=CosineDistance("embedding", ValueWrapper(query_vec)))
    .filter(distance__lte=0.3)
    .order_by("distance")
    .limit(10)
)
```

## Import order and patching

`import tortoise_extended` must run **before** `Tortoise.init()` — it applies every monkey-patch
(fields, indexes, query filters, asyncpg pgvector codec). Importing after `Tortoise.init()` raises
`TortoiseExtendedError`. Patching is idempotent (`tortoise_extended.patch()`), and the supported
tortoise-orm range (`>=1.1.7,<1.2`) is checked at import (`TortoiseVersionError`).

## Development & documentation

- **Development / tests** — [Development & Testing](docs/guides/development.md)
- **Documentation index** — [docs/README.md](docs/README.md)
- **Quickstart & installation** — [Getting Started](docs/getting-started/installation.md)
- **Docker** — [Docker setup](docs/docker/setup.md), [configuration](docs/docker/configuration.md)
- **Design decisions** — [Design Decisions](docs/architecture/design-decisions.md)

## License

MIT
