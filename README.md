# tortoise-extended

Tortoise ORM extensions for PostgreSQL graph, vector and time-series workloads — pgvector fields
and indexes, recursive CTEs and graph traversal, TimescaleDB hypertables, ltree hierarchies, and
optional Redis caching. Requires **Python 3.14+** and **PostgreSQL 18+**; the package
monkey-patches tortoise-orm at import time.

## Features

**Vector & pgvector**
- **`VectorField`** — pgvector `vector` / `halfvec` column (self-contained, no `tortoise-embeddings`)
- **`SparseVectorField` / `BitVectorField`** — pgvector `sparsevec(N)` (1-based `dict[int, float]`) and PostgreSQL `bit(N)` (`'0'`/`'1'` string) columns
- **`HNSWIndex` / `IVFFlatIndex`** — pgvector ANN index types (at DDL time each indexed field is cross-checked against the operator class implied by `dist_metric`: `vector_*`/`halfvec_*`, `sparsevec_*`, `bit_*`)
- **Distance filters** — `__l1_distance`, `__l2_distance`, `__cosine_distance`, `__inner_product`; bit-only `__hamming_distance` / `__jaccard_distance` on `BitVectorField`
- **`HybridSearch`** — weighted vector + full-text (`ts_rank_cd`) scoring, soft-delete-aware, optional tenant `namespace` scoping and typed parameterized `filters=`
- **`HybridRetriever` / `RetrieverHit`** — one-call retrieval over `HybridSearch` + `GraphVectorSearch` + graph neighbors, fused (RRF / weighted / custom), hydrated into typed hits, with `namespace`, general `filters` and an optional reranker hook
- **Fusion utilities** — reciprocal rank fusion, weighted score fusion, MMR diversity re-ranking
- **Decay & recency scoring** — pure deterministic `decay_score` / `recency_score` exponential half-life helpers
- **Multi-vector scoring** — pure `max_sim` late-interaction scorer (`expressions/multivector.py`, stdlib only; companion-table recipe)
- **Edge-vector scoring** — `edge_vector_scores()` (`expressions/graph_vector_search.py`) ranks edges incident to a node by pgvector cosine distance in one parameterized query (soft-delete- and namespace-aware)
- **Bounded score diffusion** — `diffuse_scores()` (`expressions/diffusion.py`) fixed-iteration personalized-PageRank-style recurrence over a node/edge model in one recursive CTE
- **Cost & observability helpers (opt-in)** — `QueryBudget` / `validate_budget` / `apply_statement_timeout` (`guards.py`) and `RetrievalEvent` / `set_retrieval_hook` / `recall_at_k` (`observability.py`); zero-cost when unused, no tokenizer, no token estimation
- **Optional adapter protocols** — structural `typing.Protocol` contracts for graph engines, BM25 rankers, rerankers and in-DB embedding/LLM adapters (no hard dependencies)

**Graph & hierarchy**
- **`RecursiveCTE`** — builder for recursive Common Table Expressions
- **`GraphTraversal` + pathfinding** — ancestors, descendants, neighbours, shortest path, all paths, cycle detection (optional tenant `namespace` scoping, depth-guard warnings at 5+ hops)
- **`GraphVectorSearch` / `Graph` facade** — single-query graph + vector compositor (soft-delete-aware, namespace-scoped); model-class API over traversal, pathfinding and graph-scoped vector search
- **`Node` (+ `NodeMixin`), `Edge`, `HierarchyModel`** — reusable graph bases (no FK/cascade on
  edges — explicit orphan cleanup via `Edge.for_node` / `Edge.delete_for_node` /
  `node.delete_edges()`; explicit `node_key` join key for traversal/pathfinding/`Graph*`)
- **`LTreeField` + ltree filters and function builders** — PostgreSQL `ltree` hierarchy column, `@>`/`<@`/`~`/`@` filters (plus non-indexed `^@>`/`^<@`/`^~`), and `nlevel`/`subltree`/`subpath`/`lca`/`ltree2text`/`text2ltree` annotate builders
- **`pg_trgm`** — trigram similarity filters (`%`, `<%`, `%>`, `<<%`, distance operators), annotate builders (`similarity`, `word_similarity`, `strict_word_similarity`, `show_trgm`) and `TrigramIndex` (GIN/GiST) — see [pg_trgm](docs/api/trigram.md)

**Time-series (TimescaleDB)**
- **`SampleMixin` / `SampleModel` / `TimeSeriesModel`** — BigInt-identity time-series bases (hypertable + optional stream dimension, COPY ingestion, rollups)
- **Managers** — `HypertableManager` (hypertables, chunk ops, settings), `CompressionManager`, `RetentionPolicy`, `ContinuousAggregateManager`, `JobsManager`
- **Migration operations** — `CreateHypertable`, `CreateContinuousAggregate`
- **Stream + vector hybrid** — `VectorField` + `HNSWIndex` compose on a `TimeSeriesModel` hypertable (see [time-series](docs/api/time-series.md#stream--vector-hybrid))

**Columns, models & caching**
- **Field types** — `CharField`, `CharEnumField`, `IPv4Field`, `InetField`, `MacAddrField` / `MacAddr8Field`, `CitextField`, `PathField`, `URLField`, `UUID4Field` / `UUID7Field`, `PGPEncryptedField`
- **Model bases** — `Model` (BigInt pk), `UnifiedIdModel`, `UserModel` (argon2id auth), `TimestampMixin`, `SoftDeleteModel` + `SoftDeleteQuerySet`, `SoftDeleteNode`, `UnifiedNode`, `VersionMixin`, `PolymorphicRefMixin` (cross-table refs), `TemporalMemoryMixin` + `supersede` (bi-temporal validity), `ProvenanceMixin` + `ExtractionMetadata`, `TenantMixin` (explicit `for_tenant()`), `DocumentMixin` / `ChunkMixin` + `BaseDocument` / `BaseChunk` (explicit `reparent_chunks` / `soft_delete_document` helpers in `models/document.py`)
- **Redis caching** (optional `redis` extra) — `RedisCache`, `CacheableModel`, `CachedQuerySet`, `@cached`, `CachedField` / `RedisPrimaryField`, `CachedFieldsMixin`
- **pgcrypto helpers** — `Digest`, `DigestHex`, `HMACDigest`
- **QuerySet & query helpers** — `QuerySet.paginate` + `PageInfo`, `QuerySet.random`, `distinct_on()`, window functions, `Model.bulk_insert` (asyncpg COPY), `ensure_extensions` / `setup`

**Which field, base or feature?** The [LLM Reference — When to Use What](docs/guides/llm-reference.md)
gives every export a **use-when / not-when** entry (fields, model bases, mixins, indexes, managers,
filters, helpers, errors — with import paths, decision trees and worked scenarios); the per-module
API pages are indexed in [docs/README.md](docs/README.md).

## Quick start

No PyPI release yet — install from git and pin a release tag (add `[redis]` for caching):

```bash
uv add "tortoise-extended @ git+https://github.com/DCx7C5/tortoise-extended@v0.7.0"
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
- **Future-proofing guide** — [TORTOISE_EXTENDED_FUTURE.md](TORTOISE_EXTENDED_FUTURE.md)

## License

MIT
