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

| Need | Use | Docs |
|------|-----|------|
| Vector column | `VectorField` | [VectorField](docs/api/vector-field.md) |
| ANN index | `HNSWIndex` / `IVFFlatIndex` | [Indexes](docs/api/indexes.md) |
| ltree column / GiST index | `LTreeField`, `GiSTIndex` | [LTreeField](docs/api/ltree-field.md), [Indexes](docs/api/indexes.md) |
| Trigram similarity search | pg_trgm filters, `similarity`/`word_similarity` builders, `TrigramIndex` | [pg_trgm](docs/api/trigram.md), [Indexes](docs/api/indexes.md) |
| Other fields | `CharField`, `CitextField`, `InetField`, `PathField`, `URLField`, `UUID7Field`, `PGPEncryptedField`, `CachedField`, … | [Fields](docs/api/fields.md), [Caching](docs/guides/caching.md) |
| Vector distance operators / filters | `L2Distance`, `CosineDistance`, `InnerProduct`, … | [Graph Filters](docs/api/graph-filters.md) |
| Recursive CTE | `RecursiveCTE` | [Recursive CTE](docs/api/recursive-cte.md) |
| Graph traversal | `GraphTraversal` | [Graph Traversal](docs/api/graph-traversal.md) |
| Shortest path / all paths / cycles | `shortest_path`, `all_paths`, `find_cycles` | [Pathfinding](docs/api/pathfinding.md) |
| Graph + vector in one query | `GraphVectorSearch` / `Graph` | [Graph Vector Search](docs/api/graph-vector-search.md), [Graph](docs/api/graph.md) |
| Graph node / edge / hierarchy models | `BaseNode`, `BaseGraphEdgeModel`, `BaseHierarchyModel` | [Graph](docs/api/graph.md) |
| Vector + full-text ranking | `HybridSearch` | [Hybrid Search](docs/api/hybrid-search.md) |
| Full-text search | FTS helpers | [Full-Text Search](docs/api/full-text-search.md) |
| Result fusion / diversity | `reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank` | [Fusion](docs/api/fusion.md) |
| Plain model bases | `BaseModel`, `UnifiedIdModel`, `BaseUserModel`, `TimestampMixin`, `BaseSoftDeleteModel`, `BaseSoftDeleteNode`, `BaseUnifiedNode`, `VersionMixin` | [Model Bases](docs/api/models.md) |
| Time-series tables | `BaseSample`, `BaseTimeSeriesModel` | [Time-Series Models](docs/api/time-series.md) |
| Hypertables, chunks, settings, compression, retention, aggregates, jobs | `HypertableManager`, `CompressionManager`, `RetentionPolicy`, `ContinuousAggregateManager`, `JobsManager` | [TimescaleDB](docs/api/timescale.md) |
| TimescaleDB migrations | `CreateHypertable`, `CreateContinuousAggregate` | [Migrations](docs/api/migrations.md) |
| Row caching (Redis) | `RedisCache`, `BaseCacheableModel`, `CachedQuerySet`, `@cached` | [Cache](docs/api/cache.md) |
| pgcrypto hash / encrypt | `Digest`, `HMACDigest`, `PGPSymEncrypt` | [pgcrypto](docs/api/pgcrypto.md) |
| Pagination / random ordering / distinct on | `QuerySet.paginate`, `QuerySet.random`, `distinct_on()` | [Pagination](docs/api/pagination.md), [QuerySet](docs/api/queryset.md) |
| Window functions | `row_number`, `rank`, `ntile`, … | [Windows](docs/api/windows.md) |
| Bulk COPY ingestion | `Model.bulk_insert` | [Model Bases](docs/api/models.md#modelbulk_insert--copy-ingestion-any-model) |
| Startup (extensions, schemas, hypertables) | `ensure_extensions()`, `setup()` | [API index](docs/api/index.md) |
| Errors | `TortoiseExtendedError` hierarchy | [Exceptions](docs/api/exceptions.md) |

The full compatibility matrix (when to use each base/feature, pitfalls, import paths) lives in the
[LLM Reference](docs/guides/llm-reference.md).

## Quick start

No PyPI release yet — install from git and pin a release tag (add `[redis]` for caching):

```bash
uv add "tortoise-extended @ git+https://github.com/DCx7C5/tortoise-extended@v0.3.0"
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
