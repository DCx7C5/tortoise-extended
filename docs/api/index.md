# API Reference

API documentation for the public modules.

## Modules

- **[VectorField](vector-field.md)** — pgvector column type for vector similarity search, plus the pure [`max_sim`](vector-field.md#multi-vector-late-interaction-max-sim-recipe) late-interaction scorer (`expressions/multivector.py`, stdlib only)
- **[LTreeField](ltree-field.md)** — PostgreSQL ltree type for hierarchical paths, filter operators (`@>`, `<@`, `~`, `@` and non-indexed `^@>`, `^<@`, `^~`) and `nlevel`/`subltree`/`subpath`/`lca`/`ltree2text`/`text2ltree` annotate builders
- **[Fields](fields.md)** — CharField, CharEnumField, IPv4Field, InetField, MacAddrField, MacAddr8Field, CitextField, PathField, URLField, UUID4Field, UUID7Field, PGPEncryptedField, CachedField, RedisPrimaryField, SparseVectorField, BitVectorField
- **[pg_trgm](trigram.md)** — trigram similarity filters (`%`, `<%`, `%>`, `<<%`, distance operators), `similarity`/`word_similarity`/`strict_word_similarity`/`show_trgm` annotate builders and `TrigramIndex`
- **[Indexes](indexes.md)** — HNSW, IVFFlat, GiST and Trigram index types
- **[Graph Filters](graph-filters.md)** — pgvector distance operators (L1, L2, cosine, inner product; bit-only Hamming, Jaccard)
- **[Recursive CTE](recursive-cte.md)** — Recursive Common Table Expressions
- **[Graph Traversal](graph-traversal.md)** — CTE-based ancestors, descendants, neighbors, and the bounded score diffusion helper [`diffuse_scores`](graph-traversal.md#diffusion-diffuse_scores)
- **[Graph Vector Search](graph-vector-search.md)** — single-query vector + graph compositor with typed results, plus the edge-vector helper [`edge_vector_scores`](graph-vector-search.md#edge-vectors)
- **[Cost guards & observability](../guides/performance.md)** — opt-in `QueryBudget` / `validate_budget` / `apply_statement_timeout` (`tortoise_extended.guards`) and retrieval hooks (`RetrievalEvent`, `set_retrieval_hook`, `recall_at_k` in `tortoise_extended.observability`); nothing in core calls them and nothing changes when unused
- **[Pathfinding](pathfinding.md)** — Shortest path, all paths, cycle detection
- **[Hybrid Search](hybrid-search.md)** — Vector + FTS weighted scoring
- **[Hybrid Retriever](hybrid-retriever.md)** — one-call retrieval over hybrid search + graph branches, fused and hydrated into typed `RetrieverHit` structs
- **[Full-Text Search](full-text-search.md)** — upstream `TSVectorField`, `SearchQuery`, `SearchRank`, `SearchHeadline`, `Lexeme` — and the four traps
- **[Fusion](fusion.md)** — RRF, weighted score fusion, MMR diversity re-ranking (pure Python)
- **[Decay & Recency Scoring](decay.md)** — pure deterministic `decay_score` / `recency_score` exponential half-life helpers (no DB, no embeddings)
- **[Optional Adapter Protocols](../guides/adapters.md)** — optional structural protocols for specialized graph engines, BM25/keyword rankers, external re-rankers (composes with the `HybridRetriever` reranker hook) and in-database embedding/LLM adapters; no hard dependencies
- **[Window Functions](windows.md)** — `row_number`, `rank`, `dense_rank`, `ntile` and `sum_over`/`avg_over`/`count_over`/`min_over`/`max_over` analytics builders for `annotate()`
- **[Pagination](pagination.md)** — `QuerySet.paginate(page, page_size)` and the `PageInfo` metadata
- **[QuerySet helpers](queryset.md)** — `QuerySet.random()` (random ordering) and `distinct_on()` (`DISTINCT ON`, hydrated instances)
- **[pgcrypto](pgcrypto.md)** — pgcrypto query helpers (Digest, DigestHex, HMACDigest)
- **[Graph (Node/Edge/Hierarchy)](graph.md)** — `Node`, `Edge`, `HierarchyModel` base classes
- **[Model Bases](models.md)** — root `Model`, `UnifiedIdModel`, `UserModel`, `SoftDeleteModel` + `SoftDeleteQuerySet`, plain mixins (`NodeMixin`, `SampleMixin`, `CachedFieldsMixin`, `VersionMixin`, `PolymorphicRefMixin`, `TenantMixin` with explicit `for_tenant()`), `DocumentMixin` / `ChunkMixin` + abstract `BaseDocument` / `BaseChunk` (with explicit `reparent_chunks` / `soft_delete_document` consistency helpers from `tortoise_extended.models.document`), field-only `TimestampMixin`, `TimestampEndMixin`
- **[Memory Primitives](memory.md)** — field-only `TemporalMemoryMixin` (`valid_from` / `valid_to` / `recorded_at`) and `supersede` helper (timestamp retirement, never hard DELETE); field-only `ProvenanceMixin` (`source` / `confidence` / `extraction_metadata`) with `ExtractionMetadata` contract
- **[TimescaleDB](timescale.md)** — HypertableManager (hypertables, chunks, settings), CompressionManager, RetentionPolicy, JobsManager, ContinuousAggregateManager
- **[Time-Series Models](time-series.md)** — SampleModel + TimeSeriesModel (time-series subclass): hypertables, COPY ingestion, typed rollups
- **[Cache (Redis)](cache.md)** — RedisCache, CacheableModel, CachedQuerySet, decorators
- **[Exceptions](exceptions.md)** — domain error hierarchy (all derive from `TortoiseExtendedError`, incl. `PolymorphicRefError`)
- **[Migrations](migrations.md)** — CreateHypertable, CreateContinuousAggregate migration operations

## Quick Reference

### Fields
```python
from tortoise_extended import VectorField, SparseVectorField, BitVectorField, LTreeField, CharField
from tortoise_extended import CharEnumField, CharEnumFieldInstance
from tortoise_extended import InetField, IPv4Field, MacAddrField, MacAddr8Field, CitextField
from tortoise_extended import PathField, URLField, UUID4Field, UUID7Field
```

### Indexes
```python
from tortoise_extended import HNSWIndex, IVFFlatIndex, GiSTIndex, TrigramIndex
```

### Expressions
```python
from tortoise_extended import RecursiveCTE
from tortoise_extended import L1Distance, L2Distance, CosineDistance, InnerProduct, HammingDistance, JaccardDistance
from tortoise_extended import similarity, word_similarity, strict_word_similarity, show_trgm
from tortoise_extended import nlevel, subltree, subpath, lca, ltree2text, text2ltree
from tortoise_extended import GraphTraversal, GraphVectorSearch, HybridSearch, Graph
from tortoise_extended import HybridRetriever, RetrieverHit
from tortoise_extended import shortest_path, all_paths, find_cycles
from tortoise_extended.expressions.graph_vector_search import edge_vector_scores
from tortoise_extended.expressions.diffusion import diffuse_scores
from tortoise_extended.expressions.multivector import max_sim
from tortoise_extended.guards import QueryBudget, apply_statement_timeout, validate_budget
from tortoise_extended.observability import RetrievalEvent, get_retrieval_hook, recall_at_k, set_retrieval_hook
from tortoise_extended import (
    decay_score,
    recency_score,
)
from tortoise_extended import (
    reciprocal_rank_fusion,
    weighted_score_fusion,
    diversity_rerank,
    ranking_from_hits,
    scores_from_hybrid_rows,
)
```

### Graph

```python
from tortoise_extended.models import (
    Edge,
    HierarchyModel,
    Node,
    NodeMixin,
    SoftDeleteNode,  # SoftDeleteModel + NodeMixin (subtree soft delete)
    SoftDeleteNodeQuerySet,
    UnifiedNode,     # UnifiedIdModel + NodeMixin (integer parent_id)
)
```

### Model Bases

```python
from tortoise_extended.models import (
    BaseChunk,
    BaseDocument,
    CacheableModel,
    CachedFieldsMixin,
    ChunkMixin,
    DocumentMixin,
    Edge,
    ExtractionMetadata,
    HierarchyModel,
    Model,
    Node,
    NodeMixin,
    NodeTree,
    PolymorphicRefMixin,
    ProvenanceMixin,
    SampleMixin,
    SampleModel,
    SoftDeleteModel,
    SoftDeleteNode,
    SoftDeleteNodeQuerySet,
    SoftDeleteQuerySet,
    TemporalMemoryMixin,
    TenantMixin,
    TimeSeriesModel,
    TimestampEndMixin,
    TimestampMixin,
    UnifiedIdModel,
    UnifiedNode,
    UserModel,
    VersionMixin,
    ref_label,
    resolve_ref_model,
    supersede,
)
from tortoise_extended.models.document import reparent_chunks, soft_delete_document
```

### TimescaleDB
```python
from tortoise_extended.timescale import (
    HypertableManager,
    CompressionManager,
    RetentionPolicy,
    ContinuousAggregateManager,
    JobsManager,
)
from tortoise_extended import TimeBucketRow, JobInfo, JobsManager
from tortoise_extended.models import SampleModel, TimeSeriesModel  # TimeSeriesModel subclasses SampleModel
```

### Adapter protocols

```python
from tortoise_extended import (
    BaseGraphEngineAdapter,
    BaseBM25RankerAdapter,
    BaseRerankerAdapter,
    BaseEmbeddingAdapter,
    BaseLLMAdapter,
)
```

Optional structural `typing.Protocol` contracts; implementations stay outside core — see
[Optional Engine & Model Adapters](../guides/adapters.md).

### Lifecycle

```python
from tortoise_extended import ensure_extensions, setup, SetupReport
```

`setup(models=None, *, generate_schemas=False)` is the startup fan-out:
extensions → schemas (when requested) → each stream model's `setup()`. See
[Getting started → Initialize](../getting-started/quickstart.md).

### Cache
```python
from tortoise_extended import (
    RedisCache,
    CachedQuerySet,
    cached,
    cached_method,
    invalidate,
)
from tortoise_extended.models import CacheableModel
```

### pgcrypto
```python
from tortoise_extended.expressions.pgcrypto import Digest, DigestHex, HMACDigest
# or from the package root: from tortoise_extended import Digest, DigestHex, HMACDigest
```

### Pagination
```python
from tortoise_extended import PageInfo, paginate
```

`await Chunk.filter(active=True).order_by("name").paginate(2, 25)` → `PageInfo` with the rows plus
`total`, `total_pages`, `has_next`, `has_prev`. See [Pagination](pagination.md).

### Migrations
```python
from tortoise_extended import CreateHypertable, CreateContinuousAggregate
```

### Exceptions
All errors derive from `TortoiseExtendedError`:

```python
from tortoise_extended import (
    CacheError,
    CacheKeyError,
    CacheSerializationError,
    CacheDataError,
    CacheBackendNotInitializedError,
    RedisCacheError,
    FieldDefinitionError,
    VectorFieldError,
    LTreeFieldError,
    IndexDefinitionError,
    GraphError,
    GraphTraversalError,
    HierarchyError,
    PolymorphicRefError,
    RecursiveCTEError,
    HybridSearchError,
    PgCryptoError,
    TimescaleError,
    MigrationOperationError,
    PatchConflictError,
    SetupError,
    TortoiseExtendedError,
    TortoiseVersionError,
)
```
