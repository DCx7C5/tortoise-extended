# LLM Reference — When to Use What

Quick decision guide for AI agents and developers building with tortoise-extended.
This is the **single** "when to use which feature" file — use it before reaching
for any of the API pages.

## Decision Tree

```
What do you need?
│
├─ Store dense embeddings ────────────────► VectorField + HNSWIndex/IVFFlatIndex
├─ Store sparse embeddings ───────────────► SparseVectorField + HNSW/IVFFlat sparsevec opclasses
├─ Store binary vectors ──────────────────► BitVectorField + __hamming_distance / __jaccard_distance
├─ Fuzzy text matching (typos/substrings) ► pg_trgm filters, similarity/word_similarity builders, TrigramIndex
├─ Hierarchical data (trees, org charts) ─┬─ ltree + parent_id ──► HierarchyModel
│                                         └─ Typed/weighted edges ──► Edge
├─ Graph traversal (edge table) ──────────► GraphTraversal (ancestors/descendants/neighbors)
├─ Graph + vector in one query ───────────► GraphVectorSearch / Graph
├─ Score a node's edges by vector ────────► edge_vector_scores (edge VectorField recipe)
├─ Diffuse scores over a graph ───────────► diffuse_scores (bounded fixed-iteration PPR-style)
├─ Late-interaction (multi-vector) score ─► max_sim (pure Python)
├─ Shortest path / pathfinding ───────────► shortest_path, all_paths, find_cycles
├─ Hybrid search (vector + FTS) ──────────► HybridSearch
├─ Hybrid + graph + fusion in one call ───► HybridRetriever
├─ Keyword search only (tsvector) ────────► TSVectorField + SearchQuery/SearchRank (upstream)
├─ Fuse ranked lists / diversify results ─► reciprocal_rank_fusion, weighted_score_fusion, diversity_rerank
├─ Custom recursive SQL ──────────────────► RecursiveCTE
├─ Distance search between vectors ───────► L1Distance, L2Distance, CosineDistance, InnerProduct
├─ Time-series data ──────────────────────► HypertableManager + CompressionManager
├─ Append-heavy event streams ────────────► SampleModel / TimeSeriesModel (+ typed rollups)
├─ Auto-refresh aggregations ─────────────► ContinuousAggregateManager
├─ Data retention (auto-delete old) ──────► RetentionPolicy
├─ Scheduled background jobs ─────────────► JobsManager / JobInfo (TimescaleDB user-defined actions)
├─ Cache frequently accessed rows ────────► RedisCache + CacheableModel / CachedQuerySet / @cached
├─ Cache individual scalar columns ───────► CachedField / RedisPrimaryField + CachedFieldsMixin
├─ Timestamps on every row ───────────────► TimestampMixin / TimestampEndMixin (stackable)
├─ Soft delete (keep rows, hide them) ────► SoftDeleteModel + SoftDeleteQuerySet
├─ Tenant-scoped reads (explicit) ────────► TenantMixin + for_tenant() (RLS/index recipe: docs/guides/tenant-security.md)
├─ Document + chunks (RAG layer) ─────────► DocumentMixin / ChunkMixin + BaseDocument / BaseChunk (+ reparent_chunks, soft_delete_document)
├─ Query cost / timeout guards ───────────► QueryBudget, validate_budget, apply_statement_timeout (guards.py)
├─ Retrieval observability / recall@k ────► RetrievalEvent, set_retrieval_hook, recall_at_k (observability.py)
├─ Optimistic locking ────────────────────► VersionMixin
├─ 64-bit JOIN-fast primary key ──────────► Model
├─ Cross-table / external refs ───────────► UnifiedIdModel (BigInt pk + UUID7 uid)
├─ Polymorphic ref to one saved model ────► PolymorphicRefMixin (ref_type/ref_uid) + ref_label / resolve_ref_model
├─ User accounts (email + password) ──────► UserModel (argon2id)
├─ Bulk loading rows (COPY) ──────────────► Model.bulk_insert
├─ Pagination / random order / DISTINCT ON ► paginate + PageInfo, QuerySet.random, distinct_on
├─ Window analytics over rows ────────────► row_number, rank, dense_rank, ntile, sum_over, …
├─ Hash in the database ─────────────────► pgcrypto Digest / DigestHex / HMACDigest (+ PGPEncryptedField ciphertext column)
├─ Startup DDL in dependency order ───────► ensure_extensions, setup
├─ Optional engine/ranker/reranker/LLM ───► BaseGraphEngineAdapter, BaseBM25RankerAdapter, BaseRerankerAdapter, BaseEmbeddingAdapter, BaseLLMAdapter
└─ Plain Tortoise model, no extras ───────► tortoise.models.Model
```

Every row below carries **Use when** and **Not when**; the Module Map is the exhaustive
export list (every `tortoise_extended.__all__` name and subpackage export appears once).

## Which Graph Layer?

| Need | Use | Not when |
|------|-----|----------|
| Trees with fast subtree queries | `HierarchyModel` (ltree) | arbitrary cyclic or cross-type graphs — use `Node` + `Edge` |
| Heterogeneous nodes, one edge table | `Node` + `Edge` | a strict tree queried by subtree (`HierarchyModel` is simpler and indexed) |
| Multi-hop traversal over an edge table | `GraphTraversal` | a plain FK `parent_id` tree — use the `NodeMixin` helpers (`children()`, `descendants()`) |
| Paths, cycles, reachability | `shortest_path` / `all_paths` / `find_cycles` | one-hop lookups (a plain filter/QuerySet is cheaper) |
| Fully custom recursive queries | `RecursiveCTE` | an existing helper already expresses the query |
| Same query: vector-similar AND graph-reachable | `GraphVectorSearch` | two separate calls (vector search, then graph) are acceptable |
| Model-class facade | `Graph` | you are already using the low-level helpers directly |
| Hybrid + graph branches fused in one call | `HybridRetriever` | one branch is enough (`HybridSearch` / `GraphVectorSearch` / `GraphTraversal`) |

Rule of thumb: adjacency (`Node`/`Edge`) for arbitrary graphs,
materialized paths (`HierarchyModel`) for trees you query by subtree,
`GraphTraversal`/pathfinding on top of either.

**Node join key (`node_key`):** `GraphTraversal`, pathfinding,
`GraphVectorSearch` and `Graph` join on the node's primary key by default and
take an explicit `node_key` (e.g. `node_key="uid"` for a `UnifiedNode`-style
model whose UUID is not its pk). Against UUID-derived edge endpoints the join
field must be a UUID field — a default non-UUID pk raises `GraphTraversalError`.
`NodeMixin` edge sugar (`connect` / `disconnect` / `neighbours` /
`delete_edges`) instead **auto-selects** `uid` when the node model declares it.
`Edge` endpoints are plain UUID columns with no FK/cascade — clean orphans with
`Edge.for_node` / `await Edge.delete_for_node` or `await node.delete_edges()`.
Bare `SoftDeleteNode` has a BigInt pk; stack `(SoftDeleteNode, Node)` for UUID7
endpoints.

**Tenant scoping (`namespace`):** `GraphTraversal`, pathfinding
(`shortest_path` / `all_paths` / `find_cycles`), `GraphVectorSearch`,
`HybridSearch` and `HybridRetriever` accept an optional `namespace=` keyword;
`Graph(namespace=...)` forwards its namespace to the traversal, pathfinding and
vector-search builders. When the relevant node or edge model declares a
`namespace` column, the SQL adds a parameterized `<alias>.<column> = $N`
predicate; models without the column keep their SQL byte-identical. A blank
namespace raises the builder's domain error (`GraphTraversalError` /
`GraphError` / `HybridSearchError`).

**General filters (`filters=`):** `HybridSearch.search` and `HybridRetriever.search`
take an optional mapping of model field name -> scalar (equality, `None` becomes
`IS NULL`) or tuple/list / `"<field>__in"` key (parameterized `__in`). Keys are
validated against the model's fields and compiled to numbered SQL parameters — no
raw SQL fragments; unknown fields or other operators raise `HybridSearchError`.
`HybridRetriever` forwards them to the hybrid branch and applies them to the hydrated
graph hits too; omitted filters change nothing.

## Which Model Base?

Pick the base per model — each is opt-in and independent:

| Need | Base | Use when | Not when |
|------|------|----------|----------|
| Nothing special | `tortoise.models.Model` | a plain table with Tortoise defaults | you need a BigInt pk, timestamps, soft delete, … |
| 64-bit pk | `Model` | large tables, JOIN-heavy workloads, internal-only tables; root abstract base every extended base inherits | listing it alongside a base that already inherits it (`Node`, `Edge`, `HierarchyModel`, `SampleModel`) — MRO `TypeError` |
| `created_at`/`updated_at` | `TimestampMixin` | append/update history on any base (field-only: may follow the identity base) | the model already declares `created_at`/`updated_at` fields, or you only need a start+end window (`TimestampEndMixin`) |
| `created_at`/`ended_at` | `TimestampEndMixin` | process/workflow rows whose end is set explicitly once (`ended_at` is caller-managed, never `auto_now`) | you want an automatic `updated_at` — use `TimestampMixin` |
| Optimistic locking | `VersionMixin` | concurrent editors must detect stale writes (`save()` raises `VersionMismatchError`); method-overriding — place it **first** in the bases | write-once/append-only tables or updates that are unconditional `UPDATE …` anyway |
| Soft delete | `SoftDeleteModel` | rows stay for audit but default reads hide them (`deleted_at`) | rows must actually vanish (hard delete) or every default query should still see them |
| Soft-delete queryset | `SoftDeleteQuerySet` | paired with `SoftDeleteModel` (`with_deleted()`, `only_deleted()`, `restore()`, `hard_delete()`) | standalone — it only works on a soft-delete base |
| Soft-deleting tree | `SoftDeleteNode` | `SoftDeleteModel` + `NodeMixin` with subtree-aware delete/restore; pair as `(SoftDeleteNode, Node)` for UUID7 identity | stacking `SoftDeleteModel` + `NodeMixin` yourself — MRO bypasses `NodeMixin.delete()` |
| Subtree soft-delete queryset | `SoftDeleteNodeQuerySet` | paired with `SoftDeleteNode` (`restore()`, `hard_delete()`) | models that are not soft-delete trees |
| Graph nodes | `Node` | adjacency-list nodes (`NodeMixin` + UUID7 identity, no FK on edges) | ltree trees (`HierarchyModel`) or listing root `Model` beside it (MRO conflict) |
| Graph-node mixin | `NodeMixin` | pk-free adjacency list you stack on your own identity base | alone (no identity/pk) or as a replacement for `Node` |
| Graph edges | `Edge` | typed/weighted edges between heterogeneous nodes; pairs with `GraphTraversal`/`shortest_path` | a strict tree (`HierarchyModel`) or when you need `Meta.indexes` inherited (it is not — redeclare it) |
| ltree trees | `HierarchyModel` | materialized-path trees (`path`, `name`, `parent_id`, `depth`, `namespace`) queried by subtree; use with `GiSTIndex` | arbitrary graphs, or changing `parent_id` via `save()` (use `move_to()`) |
| Integer-keyed tree | `UnifiedNode` | `UnifiedIdModel` + `NodeMixin`: integer `parent_id` FKs plus UUID7 `uid` for cross-table refs | UUID pk trees (`Node`) or when no external `uid` is needed |
| Cross-table / external refs | `UnifiedIdModel` | BigInt pk + UUID7 `uid` for graph edges, polymorphic refs, cache keys | tables that only need a BigInt pk (`Model`) |
| Time-series tables | `SampleModel` | TimescaleDB hypertable base: BigInt identity, `(stream, time)` unique index, COPY insert, rollups (`setup()`) | ordinary non-hypertable tables, or tables whose time column is not covered by a PK/unique index |
| pk-free stream mixin | `SampleMixin` | custom identity base with the sample columns/helpers | alone, or stacked on a base that also declares a pk without care |
| Time-series alias base | `TimeSeriesModel` | time-series subclass of `SampleModel` (identical behaviour; the deterministic name) | old `BaseEventStreamModel`/`BaseLiveStreamModel` names (removed) |
| Redis row caching | `CacheableModel` | row-level cache around `RedisCache.init()` | no Redis (the extra is optional), or writes that must never serve stale rows |
| Cached-field lifecycle | `CachedFieldsMixin` | model declares `CachedField`/`RedisPrimaryField`; method-overriding — must be **outermost** (first) in the bases | models without cached fields |
| User accounts | `UserModel` | Django-style email/password auth (argon2id, `is_staff`/`is_superuser`) | external/OAuth identity or username-based login — bring your own model |

**Rules:**
- `Model`/`TimestampMixin`/`SoftDeleteModel` are pure Tortoise — they need no
  PostgreSQL-specific column type, but this package and its test suite are PostgreSQL-only:
  there is no SQLite harness.
- `Model` is the abstract root every extended base inherits (`BigInt` `id`).
  `Node` overrides it with UUID7, `Edge` with UUID4, `UnifiedNode` keeps
  `BigInt` + `uid`. Never list root `Model` alongside a base that inherits it
  (`(Model, SoftDeleteModel)` raises an MRO `TypeError`).
- Plain method-overriding mixins (`NodeMixin`, `SampleMixin`,
  `CachedFieldsMixin`, `VersionMixin`) go **first**, then the identity base:
  `(NodeMixin, Model)`, `(VersionMixin, Model)`, `(CachedFieldsMixin, CacheableModel)`.
  Field-only mixins (`TimestampMixin`, `TimestampEndMixin`, `PolymorphicRefMixin`,
  `TemporalMemoryMixin`, `ProvenanceMixin`) may follow the base:
  `class Order(SoftDeleteModel, TimestampMixin)`.
- Model primitives import from `tortoise_extended.models` only (the package
  root no longer re-exports them).
- Tortoise copies base fields **only for abstract bases** — keep every base
  here abstract; concrete inheritance silently yields an empty child table.
- Tortoise does **not** inherit `Meta.indexes` from abstract bases — redeclare
  them on every concrete subclass (`Edge`/`HierarchyModel`/`NodeMixin`
  raise `NotImplementedError` when a concrete subclass omits them).

## Module Map — every export, use when / not when

### Fields and cached columns

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `VectorField` | `from tortoise_extended import VectorField` | dense fixed-dimension embeddings (`vector`/`halfvec`) | sparse (`SparseVectorField`) or binary (`BitVectorField`) vectors, empty vectors, non-PostgreSQL backends |
| `SparseVectorField` | `from tortoise_extended import SparseVectorField` | high-dimensional sparse embeddings (`sparsevec(N)`, 1-based `dict[int, float]`) | dense embeddings (`VectorField`); binary vectors; Hamming/Jaccard (bit-only) |
| `BitVectorField` | `from tortoise_extended import BitVectorField` | fixed-length binary bitstrings (`bit(N)`, `'0'`/`'1'`) and `__hamming_distance`/`__jaccard_distance` | float embeddings; variable-length bitstrings |
| `LTreeField` | `from tortoise_extended import LTreeField` | dot-separated hierarchical labels (`a.b.c`) with subtree/match operators and ltree builders | cyclic graphs (edge table), free text, or paths longer than label/column limits |
| `CharField` | `from tortoise_extended import CharField` | `VARCHAR` replacement stored as `TEXT` (hypertable columns, migration-free length changes) | when the database must enforce the maximum length — `max_length` is Python-side only |
| `CharEnumField` | `from tortoise_extended import CharEnumField` | enum column stored as `TEXT` (keeps Tortoise enum conversion; avoids TimescaleDB varchar warning) | when you need a native PostgreSQL `ENUM` type |
| `CharEnumFieldInstance` | `from tortoise_extended import CharEnumFieldInstance` | the field instance class `CharEnumField` creates | constructing directly yourself |
| `IPv4Field` | `from tortoise_extended import IPv4Field` | IPv4 host addresses (`inet`, validated IPv4) | IPv6 addresses (`InetField`) or MAC addresses |
| `InetField` | `from tortoise_extended import InetField` | IPv4 + IPv6 host addresses (`inet`) | MAC addresses (`MacAddrField`/`MacAddr8Field`) |
| `MacAddrField` | `from tortoise_extended import MacAddrField` | 48-bit MAC addresses (`macaddr`) | EUI-64 (`MacAddr8Field`) or general text |
| `MacAddr8Field` | `from tortoise_extended import MacAddr8Field` | 64-bit EUI-64 addresses (`macaddr8`) | 48-bit MACs (`MacAddrField`) |
| `CitextField` | `from tortoise_extended import CitextField` | case-insensitive text equality/indexing (`citext`, extension created by `ensure_extensions()`) | case-sensitive text or locale-specific collation needs |
| `PathField` | `from tortoise_extended import PathField` | filesystem paths (text column, accepts `pathlib.Path`) | URLs (`URLField`); note trigram filters exclude it |
| `URLField` | `from tortoise_extended import URLField` | validated URL strings (text column) | arbitrary text that may contain `:`; general short strings |
| `UUID4Field` | `from tortoise_extended import UUID4Field` | auto-generated random UUID identifiers | time-ordered locality (`UUID7Field`) or BigInt pks (`Model`) |
| `UUID7Field` | `from tortoise_extended import UUID7Field` | auto-generated time-ordered UUID identifiers | BigInt pks (`Model`) or externally generated ids |
| `PGPEncryptedField` | `from tortoise_extended import PGPEncryptedField` | `bytea` column holding application-produced ciphertext bytes | when you need SQL-side filtering/indexing on the plaintext; it refuses `str` and is not indexable |
| `CachedField` | `from tortoise_extended import CachedField` | Postgres-authoritative cache-aside scalar column mirrored in Redis | non-scalar values, missing `RedisCache.init()`, or when Redis must be the source of truth (`RedisPrimaryField`) |
| `RedisPrimaryField` | `from tortoise_extended import RedisPrimaryField` | Redis-first write-through scalar column | without Redis, or when Postgres must stay authoritative (`CachedField`) |
| `cached_get` | `from tortoise_extended import cached_get` | read a cached field's value explicitly (async surface) | plain ORM attribute reads (the field already loads cached values) |
| `cached_set` | `from tortoise_extended import cached_set` | write a cached field's value explicitly | when `save()`/`update` should handle the refresh (use `CachedFieldsMixin`) |
| `cached_invalidate` | `from tortoise_extended import cached_invalidate` | drop one cached-field key after an out-of-band update | normal save/delete (the mixin hooks already refresh keys) |
| `prefetch_cached` | `from tortoise_extended import prefetch_cached` | warm many cached-field keys in one round-trip before a list render | single-row reads or when Redis is not initialized |

### Indexes

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `HNSWIndex` | `from tortoise_extended import HNSWIndex` | read-heavy ANN search, no training data needed (created with the table); pgvector plus sparsevec/bit opclasses | write-heavy or memory-constrained tables (`IVFFlatIndex`); exact recall; a metric not in the allowlist |
| `IVFFlatIndex` | `from tortoise_extended import IVFFlatIndex` | write-heavy ANN with lower memory; `lists≈sqrt(rows)` | empty tables — data must exist before creation; metrics without an IVFFlat opclass (cosine excluded; sparsevec/bit l1 absent) |
| `GiSTIndex` | `from tortoise_extended import GiSTIndex` | ltree column index accelerating `@>`, `<@`, `~`, `@` | ltree `^` variants (non-indexed by design) or vector/trigram columns (`HNSWIndex`/`TrigramIndex`) |
| `TrigramIndex` | `from tortoise_extended import TrigramIndex` | `pg_trgm` `%`/`<%`/`%>`/`<<%` similarity or distance queries on text columns (`method="gin"` for filters, `"gist"` for KNN/cheaper builds) | exact-match/equality lookups (B-tree) or non-text columns; requires `pg_trgm` |

Partial and expression indexes are upstream Tortoise (`Index`), not re-exported here.
`HNSWIndex` / `IVFFlatIndex` validate `dist_metric` against each indexed model field's family
(`vector_*`/`halfvec_*` ↔ `VectorField` with matching `vector_type`, `sparsevec_*` ↔
`SparseVectorField`, `bit_*` ↔ `BitVectorField`) at `get_sql()` time — a mismatch raises
`IndexDefinitionError` naming the field, class, metric and allowed metrics; raw expression
indexes are skipped.

### Vector, bit, ltree and trigram filters, comparators and builders

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `L1Distance` / `__l1_distance` | `from tortoise_extended import L1Distance` | Manhattan distance on `VectorField`/`SparseVectorField` (`<+>`) | cosine-normalized embedding workloads (`CosineDistance`); IVFFlat (no L1 opclass) |
| `L2Distance` / `__l2_distance` | `from tortoise_extended import L2Distance` | Euclidean distance; default for image/embedding ANN with `l2_ops` | inner-product ranking or unnormalized dot-product models |
| `CosineDistance` / `__cosine_distance` | `from tortoise_extended import CosineDistance` | normalized semantic embeddings (the most common choice) | vectors containing zero (pgvector does not index them for cosine) |
| `InnerProduct` / `__inner_product` | `from tortoise_extended import InnerProduct` | maximum-inner-product retrieval (negated operator, higher = more similar) | threshold filter conventions that assume "smaller is better" (`CosineDistance`/`L2Distance`) |
| `HammingDistance` / `__hamming_distance` | `from tortoise_extended import HammingDistance` | Hamming distance between binary vectors on `BitVectorField` (`<~>`) | `VectorField`/`SparseVectorField` — bit-only operator |
| `JaccardDistance` / `__jaccard_distance` | `from tortoise_extended import JaccardDistance` | Jaccard distance between binary vectors on `BitVectorField` (`<%>`) | float/sparse vectors — bit-only operator |
| `get_vector_filters` | `from tortoise_extended import get_vector_filters` | low-level: inspect/extend the vector filter map programmatically | normal model fields — filters are registered automatically |
| `get_sparse_vector_filters` | `from tortoise_extended import get_sparse_vector_filters` | low-level: sparse-vector filter map | normal use |
| `get_bit_vector_filters` | `from tortoise_extended import get_bit_vector_filters` | low-level: bit-vector filter map (`__hamming_distance`, `__jaccard_distance`) | normal use |
| `vector_encoder` | `from tortoise_extended import vector_encoder` | low-level: custom value-encoder wiring for filter maps | normal model fields |
| `get_ltree_filters` | `from tortoise_extended import get_ltree_filters` | low-level: ltree filter map | normal use |
| `LTreeAncestorOf` / `__ancestor_of` | `from tortoise_extended.expressions import LTreeAncestorOf` | descendant-subtree lookup (`path @> value`) | equality (`=`), or array `?@>` (the invalid `__ancestor_match` pair is removed) |
| `LTreeDescendantOf` / `__descendant_of` | `from tortoise_extended.expressions import LTreeDescendantOf` | ancestor-subtree lookup (`path <@ value`) | equality; array `?<@` |
| `LTreeMatch` / `__match` | `from tortoise_extended.expressions import LTreeMatch` | lquery pattern match (`~`, `*` wildcards) | ltxtquery expressions (`__ltxtquery_match`); exact labels |
| `LTreeStrictAncestorOf` / `__strict_ancestor_of` | `from tortoise_extended.expressions import LTreeStrictAncestorOf` | non-indexed analogue of `__ancestor_of` (`^@>`) when you specifically need the `^` operator | GiST-indexed subtree queries (use `__ancestor_of`) |
| `LTreeStrictDescendantOf` / `__strict_descendant_of` | `from tortoise_extended.expressions import LTreeStrictDescendantOf` | non-indexed `^<@` analogue | GiST-indexed subtree queries (`__descendant_of`) |
| `LTreeStrictMatch` / `__strict_match` | `from tortoise_extended.expressions import LTreeStrictMatch` | non-indexed `^~` match | GiST-indexed pattern queries (`__match`) |
| `LTreeLtxtqueryMatch` / `__ltxtquery_match` | `from tortoise_extended.expressions import LTreeLtxtqueryMatch` | ltxtquery label expressions (`@`, `&`/`|`/`!`, no dots) | lquery patterns with dots/wildcards (`__match`) |
| `nlevel` | `from tortoise_extended import nlevel` | annotate the number of labels in a path | already stored `depth` column / Python-side counting |
| `subltree` | `from tortoise_extended import subltree` | annotate labels `[start, end)` (0-based) | slicing by offset/length without an end (`subpath`) |
| `subpath` | `from tortoise_extended import subpath` | annotate a path from an offset with optional length | when PostgreSQL's `invalid positions` error for out-of-range offsets is not acceptable |
| `lca` | `from tortoise_extended import lca` | annotate the longest common ancestor of 2–8 scalar paths | the `ltree[]` array overload (not wrapped); outside 2–8 paths (`ValueError`) |
| `ltree2text` | `from tortoise_extended import ltree2text` | annotate/convert a path to `text` | when you can keep it as an ltree |
| `text2ltree` | `from tortoise_extended import text2ltree` | parse a `text` value into an ltree | invalid ltree syntax (PostgreSQL raises) |
| `get_trigram_filters` | `from tortoise_extended import get_trigram_filters` | low-level: inspect the trigram filter map | normal model fields |
| `TrigramSimilarity` / `__trigram_similarity` | `from tortoise_extended import TrigramSimilarity` | whole-string trigram similarity above the session GUC threshold (`%`) | exact matching or non-text columns; columns excluded by design (`PathField`, `LTreeField`, vector) |
| `WordSimilarity` / `__word_similarity` | `from tortoise_extended import WordSimilarity` | whole value vs best extent of the pattern (`<%`) | symmetric comparison (`__trigram_similarity`) |
| `WordSimilarityCommutator` / `__word_similarity_commutator` | `from tortoise_extended import WordSimilarityCommutator` | pattern contained in the column (`%>`) | whole-value matching (`__word_similarity`) |
| `StrictWordSimilarity` / `__strict_word_similarity` | `from tortoise_extended import StrictWordSimilarity` | matched extent must span whole words (`<<%`) | fuzzy substring matching (`__word_similarity`) |
| `SimilarityDistance` / `__similarity_distance` | `from tortoise_extended import SimilarityDistance` | explicit threshold form `[pattern, threshold]` over `1 - similarity` (`<->`) | boolean-filter form with GUC thresholds |
| `WordSimilarityDistance` / `__word_similarity_distance` | `from tortoise_extended import WordSimilarityDistance` | explicit threshold word-similarity distance (`<<->`) | boolean filters |
| `WordSimilarityDistanceCommutator` / `__word_similarity_distance_commutator` | `from tortoise_extended import WordSimilarityDistanceCommutator` | explicit threshold commutator distance (`<->>`) | boolean filters |
| `StrictWordSimilarityDistance` / `__strict_word_similarity_distance` | `from tortoise_extended import StrictWordSimilarityDistance` | explicit threshold strict-word distance (`<<<->`) | boolean filters |
| `StrictWordSimilarityDistanceCommutator` / `__strict_word_similarity_distance_commutator` | `from tortoise_extended import StrictWordSimilarityDistanceCommutator` | explicit threshold strict-word commutator distance (`<->>>`) | boolean filters |
| `similarity` | `from tortoise_extended import similarity` | annotate the numeric trigram similarity score for explicit thresholds/ranking | boolean filter only (`__trigram_similarity`) |
| `word_similarity` | `from tortoise_extended import word_similarity` | annotate asymmetric word-similarity score (value vs pattern) | replacing symmetric `similarity()` |
| `strict_word_similarity` | `from tortoise_extended import strict_word_similarity` | annotate whole-word similarity score | fuzzy substring scoring |
| `show_trgm` | `from tortoise_extended import show_trgm` | inspect the trigram set of a value (debugging/index checks) | production ranking |

### Graph, vector search and pathfinding

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `RecursiveCTE` | `from tortoise_extended import RecursiveCTE` | custom `WITH RECURSIVE` SQL the helpers do not cover | an existing `GraphTraversal`/pathfinding helper fits; deep unbounded traversals without `LIMIT` |
| `GraphTraversal` | `from tortoise_extended import GraphTraversal` | CTE-based ancestors/descendants/neighbors with typed edge filters over an edge table (pass `node_key="uid"` for a `UnifiedNode`-style model) | FK-parent trees where `NodeMixin` helpers suffice; models without `source_id`/`target_id` columns; default non-UUID pk against UUID endpoints (raises `GraphTraversalError`) |
| `TraversalNode` | `from tortoise_extended import TraversalNode` | typed result of `ancestors()`/`descendants()` | raw rows wanted instead (query the CTE yourself) |
| `NeighborNode` | `from tortoise_extended import NeighborNode` | typed result of `neighbors()` | raw rows wanted |
| `GraphVectorSearch` | `from tortoise_extended import GraphVectorSearch` | vector-similar AND graph-reachable in one recursive CTE | two-step queries are fine; vector fields without pgvector |
| `GraphVectorHit` | `from tortoise_extended import GraphVectorHit` | typed hit from `GraphVectorSearch` (`node`, `distance`, `hops`) | passing to fusion without a metric tag — use `scores_from_hybrid_rows` instead of inventing a conversion |
| `Graph` | `from tortoise_extended import Graph` | model-class facade over traversal, pathfinding and graph-scoped vector search | you prefer the explicit low-level helper calls |
| `shortest_path` | `from tortoise_extended import shortest_path` | BFS shortest path between two nodes | all-paths enumeration (`all_paths`) or reachability only |
| `all_paths` | `from tortoise_extended import all_paths` | enumerate every simple path (bounded by `max_hops`) | dense graphs where the path count explodes; only the shortest path is needed |
| `find_cycles` | `from tortoise_extended import find_cycles` | integrity checks / cycle detection on an edge table | queries on a guaranteed tree (`HierarchyModel` enforces a path, cycles are impossible) |
| `NodeTree` | `from tortoise_extended.models import NodeTree` | materialized forest element returned by `NodeMixin.to_tree` | flat `QuerySet` results (use the models directly) |
| `edge_vector_scores` | `from tortoise_extended.expressions.graph_vector_search import edge_vector_scores` | score the edges incident to a node by pgvector cosine distance in one parameterized query (edge model declares a `VectorField`; soft-delete- and namespace-aware) | no edge embedding (edges are not soft-delete-capable by default); graph-wide ranking (`diffuse_scores`) |
| `diffuse_scores` | `from tortoise_extended.expressions.diffusion import diffuse_scores` | bounded fixed-iteration personalized-PageRank-style score diffusion over a node/edge model in one recursive CTE (weighted out-degree when `weight` declared; optional `node_key=`; resolved endpoint columns) | convergence-based PPR; entity resolution / community detection (parked); soft-delete or namespace columns absent by mistake (helpers only add predicates when the column exists) |
| `max_sim` | `from tortoise_extended.expressions.multivector import max_sim` | pure-Python late-interaction (multi-vector) scoring for the companion-table recipe | server-side ANN over many vectors as a single column type (does not exist); `numpy`-scale throughput expectations |

### Models, mixins and querysets

See [Which Model Base?](#which-model-base) for the decision table; the remaining model-layer
types are:

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `Model` | `from tortoise_extended.models import Model` | 64-bit `BigInt` primary key | stacking with another pk-bearing base |
| `UnifiedIdModel` | `from tortoise_extended.models import UnifiedIdModel` | BigInt pk + UUID7 `uid` for cross-table refs | plain BigInt pk (`Model`) |
| `TimestampMixin` | `from tortoise_extended.models import TimestampMixin` | `created_at` / `updated_at` columns | you need `created_at` + caller-managed `ended_at` (`TimestampEndMixin`) |
| `TemporalMemoryMixin` | `from tortoise_extended.models import TemporalMemoryMixin` | field-only bi-temporal memory columns (`valid_from`, `valid_to`, `recorded_at`); place after the identity base | no versioning / no `supersede` helper use |
| `ProvenanceMixin` | `from tortoise_extended.models import ProvenanceMixin` | field-only provenance columns (`source`, `confidence` 0–1 caller contract, `extraction_metadata` JSON map typed by `ExtractionMetadata`); all nullable / partial-tolerant; place after the identity base | a DB check constraint or runtime validation of metadata (`JSONField` is opaque), or automatic lineage tracking |
| `ExtractionMetadata` | `from tortoise_extended.models import ExtractionMetadata` | `TypedDict` contract for the conventional `extraction_metadata` keys (extractor/model/offsets/...) | runtime validation (the JSON column stores opaque mappings) |
| `supersede` | `from tortoise_extended.models import supersede` | retire a temporal-memory row by stamping `valid_to` / `recorded_at` (`update_fields`, never hard DELETE; explicit `at`) | deleting rows (use soft/hard delete explicitly) |
| `TimestampEndMixin` | `from tortoise_extended.models import TimestampEndMixin` | `created_at` + caller-managed `ended_at` (never auto-rewritten) | you want automatic `updated_at` |
| `VersionMixin` | `from tortoise_extended.models import VersionMixin` | optimistic locking (`version` + guarded `save()` raising `VersionMismatchError`) | append-only tables or unconditional updates |
| `SoftDeleteModel` | `from tortoise_extended.models import SoftDeleteModel` | soft delete (`deleted_at`, auto-filtered) | physical deletion is required; or the model already has its own delete semantics |
| `SoftDeleteQuerySet` | `from tortoise_extended.models import SoftDeleteQuerySet` | paired queryset (`with_deleted()`, `only_deleted()`, `restore()`, `hard_delete()`) | non-soft-delete models |
| `SoftDeleteNode` | `from tortoise_extended.models import SoftDeleteNode` | soft-deleting tree (instance and queryset deletes hide the live subtree); **bare is BigInt-keyed** — stack `class X(SoftDeleteNode, Node)` for UUID7 identity / default `Edge` endpoints | stacking `SoftDeleteModel` + `NodeMixin` yourself |
| `SoftDeleteNodeQuerySet` | `from tortoise_extended.models import SoftDeleteNodeQuerySet` | subtree-aware `delete()`/`restore()`, `hard_delete()` | non-tree models |
| `PolymorphicRefMixin` | `from tortoise_extended.models import PolymorphicRefMixin` | field-only mixin (`ref_type` + `ref_uid`, `set_ref` / `get_ref`) pointing one row at one saved model across tables; target must be persisted and UUID-keyed | per-target FK tables or joins (`Edge` / ordinary FK); non-UUID target pks |
| `ref_label` | `from tortoise_extended.models import ref_label` | build the `"{app}.{ModelName}"` label stored in `ref_type` (raises `PolymorphicRefError` when `_meta.app` is unset) | hand-written labels out of sync with `_meta.app` |
| `resolve_ref_model` | `from tortoise_extended.models import resolve_ref_model` | resolve a `"{app}.{ModelName}"` label back to the model class via `Tortoise.apps` (malformed/uninitialized/unknown → `PolymorphicRefError`) | uninitialized `Tortoise.apps` (`get_ref()` before `Tortoise.init()`) |
| `UnifiedNode` | `from tortoise_extended.models import UnifiedNode` | `UnifiedIdModel` + `NodeMixin`: integer `parent_id`, UUID7 `uid` (pass `node_key="uid"` to traversal/pathfinding/`Graph*`; edge sugar auto-selects it) | UUID pk trees (`Node`) |
| `NodeMixin` | `from tortoise_extended.models import NodeMixin` | pk-free adjacency-list mixin stackable with any identity base (edges via duck-typed `edge_model`: `connect`/`disconnect`/`neighbours`/`delete_edges`, endpoint `uid`-else-UUID-pk rule for UUID endpoints, persisted-node requirement) | standalone without an identity base |
| `Node` | `from tortoise_extended.models import Node` | primary graph-node base (UUID7 identity, no FK on edges) | ltree trees; stacking an identity base |
| `Edge` | `from tortoise_extended.models import Edge` | typed/weighted edges between heterogeneous nodes (`source_id`/`target_id`/`edge_type`, UUID endpoints, no FK/cascade); cleanup via `for_node` / `await delete_for_node` | strict trees (`HierarchyModel`) |
| `HierarchyModel` | `from tortoise_extended.models import HierarchyModel` | ltree hierarchy (`path`, `name`, `parent_id`, `depth`, `namespace`) with `move_to()` | arbitrary graphs; direct `parent_id` changes via `save()` |
| `SampleMixin` | `from tortoise_extended.models import SampleMixin` | pk-free TimescaleDB stream mixin for a custom identity base | alone or on tables that are not hypertables |
| `SampleModel` | `from tortoise_extended.models import SampleModel` | append-heavy stream tables + typed rollups (`setup()`, `bulk_insert`) | tables whose time column is not covered by a PK/unique index |
| `TimeSeriesModel` | `from tortoise_extended.models import TimeSeriesModel` | time-series subclass of `SampleModel` (identical behaviour, non-deprecated name) | old `BaseEventStreamModel`/`BaseLiveStreamModel` imports (removed) |
| `CacheableModel` | `from tortoise_extended.models import CacheableModel` | model-level Redis caching after `RedisCache.init()` | no Redis extra configured; rows that must never be stale |
| `CachedFieldsMixin` | `from tortoise_extended.models import CachedFieldsMixin` | refresh `CachedField`/`RedisPrimaryField` keys on `save()`/`delete()` — outermost base | models without cached fields |
| `UserModel` | `from tortoise_extended.models import UserModel` | Django-style email/password auth (argon2id hashing in a thread) | OAuth/external identity or username-only login |
| `TenantMixin` | `from tortoise_extended.models import TenantMixin` | plain mixin (declares no fields) adding the explicit `for_tenant(tenant)` queryset helper over your own `tenant_key` column | implicit/global tenant filtering, RLS/GUC policies or partition DDL (apps own those; see the tenant-security guide) |
| `DocumentMixin` | `from tortoise_extended.models import DocumentMixin` | field-only document columns (`title`, nullable `content` / `content_hash`, `metadata_json`) | a full document store or blob/vector storage (no embedding, no FK, no hooks) |
| `ChunkMixin` | `from tortoise_extended.models import ChunkMixin` | field-only chunk columns (indexed `document_id`, `ordinal`, `content`, nullable `content_hash`, `metadata_json`) | cascade/FK semantics (add your own FK) or automatic embedding generation |
| `BaseDocument` / `BaseChunk` | `from tortoise_extended.models import BaseDocument, BaseChunk` | abstract bases: root `Model` BigInt pk + mixin + `TimestampMixin` | inheriting `Meta.indexes` from the base (Tortoise does not — redeclare per model) |
| `reparent_chunks` | `from tortoise_extended.models.document import reparent_chunks` | move chunks to another document in one parameterized `UPDATE` (empty list no-op; max 10 000 ids per call) | per-row saves or save hooks; models that are not `ChunkMixin` subclasses |
| `soft_delete_document` | `from tortoise_extended.models.document import soft_delete_document` | stamp the projected `deleted_at` column on a document and its chunks in one transaction (never `DELETE`) | models without a `deleted_at` column, or physical deletes |

### Time-series, TimescaleDB and migrations

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `HypertableManager` | `from tortoise_extended.timescale import HypertableManager` | create/list/drop hypertables, chunk operations (`move_chunk`, `reorder_chunk`, `merge_chunks`, `split_chunk`, `attach_chunk`, `detach_chunk`) and settings (`set_chunk_time_interval`, `set_number_partitions`, `set_integer_now_func`) | plain PostgreSQL tables (not TimescaleDB); non-empty tables without `migrate_data=True` |
| `HypertableInfo` | `from tortoise_extended.timescale import HypertableInfo` | row returned by `HypertableManager.list_hypertables` | plain dict expected |
| `CompressionManager` | `from tortoise_extended.timescale import CompressionManager` | enable/disable chunk compression, add compression policy, inspect stats | tables that are not hypertables |
| `CompressionStats` | `from tortoise_extended.timescale import CompressionStats` | result of `CompressionManager.get_stats` | — |
| `RetentionPolicy` | `from tortoise_extended.timescale import RetentionPolicy` | auto-drop old chunks (`drop_after`) / `set_retention` | keeping full history (use compression instead) |
| `RetentionPolicyInfo` | `from tortoise_extended.timescale import RetentionPolicyInfo` | result row from `RetentionPolicy.list`/inspection | — |
| `ContinuousAggregateManager` | `from tortoise_extended.timescale import ContinuousAggregateManager` | auto-refresh materialized aggregations; queries must use `time_bucket()` | one-off reports; queries without `time_bucket()` (rejected at validation) |
| `ContinuousAggregateInfo` | `from tortoise_extended.timescale import ContinuousAggregateInfo` | result of `ContinuousAggregateManager.list` | — |
| `JobsManager` | `from tortoise_extended import JobsManager` | TimescaleDB user-defined jobs: `add_job`, `alter_job`, `delete_job`, `run_job`, `list_jobs`, `delete_jobs_for_hypertable` | application-side scheduling (use an external worker); databases without TimescaleDB |
| `JobInfo` | `from tortoise_extended import JobInfo` | one row from `JobsManager.list_jobs` | — |
| `TimeBucketRow` | `from tortoise_extended import TimeBucketRow` | row from `time_series()`/`downsample()` (stream_id, bucket, value, count) | plain bucket rows (use `.values()`) |
| `Aggregate` | `from tortoise_extended.timescale import Aggregate` | typed rollup aggregate (count/avg/sum/min/max/first/last) passed to `time_series()` | raw SQL for one-off aggregates |
| `CreateHypertable` | `from tortoise_extended.migrations.operations import CreateHypertable` | hypertable conversion through the migration tool (Aerich) | runtime-only setups (`HypertableManager.create_hypertable`/`setup()`) |
| `CreateContinuousAggregate` | `from tortoise_extended.migrations.operations import CreateContinuousAggregate` | continuous aggregate via migration writer | runtime-only setups |

### Caching (Redis)

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `RedisCache` | `from tortoise_extended import RedisCache` | initialize the Redis backend (`RedisCache.init(url=…)`), get/close backend | no `redis` extra installed or no Redis server |
| `RedisCacheBackend` | `from tortoise_extended import RedisCacheBackend` | concrete backend used by `RedisCache` | implementing a custom backend (`CacheBackend` protocol) |
| `CachedQuerySet` | `from tortoise_extended import CachedQuerySet` | cache a QuerySet result (`CachedQuerySet(Model).filter(...).cache(ttl=…)`) | plain `Model.filter()` (it returns a standard QuerySet without `.cache()`) |
| `cached` | `from tortoise_extended import cached` | cache an async function result by arguments | functions with side effects or non-serializable results |
| `cached_method` | `from tortoise_extended import cached_method` | cache an instance method result | unhashable instance state |
| `invalidate` | `from tortoise_extended import invalidate` | invalidate `@cached` keys by namespace-relative pattern | manually deleting keys in Redis |
| `CacheBackend` | `from tortoise_extended.cache import CacheBackend` | implement a custom cache backend against the protocol | normal `RedisCache` use |
| `CacheKey` | `from tortoise_extended.cache import CacheKey` | build/normalize cache keys (length-prefixed parts) | string concatenation of keys |
| `CacheNamespace` | `from tortoise_extended.cache import CacheNamespace` | scope keys to a namespace | — |
| `Serializer` | `from tortoise_extended.cache import Serializer` | implement a custom serializer | default JSON serializer suffices |
| `JSONSerializer` | `from tortoise_extended.cache import JSONSerializer` | default JSON serialization | binary objects requiring pickle (opt in deliberately) |
| `MsgPackSerializer` | `from tortoise_extended.cache import MsgPackSerializer` | compact binary serialization preserving `bytes` (opt-in; strict `CacheValue` validation, 16 MiB cap, 64-bit ints) | human-readable or cross-language cache payloads — keep JSON |
| `NullSerializer` | `from tortoise_extended.cache import NullSerializer` | store bytes/str unchanged without serialization | arbitrary Python objects |
| `PickleSerializer` | `from tortoise_extended.cache import PickleSerializer` | legacy/complex objects — only with trusted writers (pickle is code execution) | untrusted cache content |

### Query helpers, windows, fusion and full-text

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `paginate` | `from tortoise_extended import paginate` | offset pagination over a QuerySet → `PageInfo` | cursor/keyset pagination over huge tables (deep offsets get expensive) |
| `PageInfo` | `from tortoise_extended import PageInfo` | page result metadata (`items`, `total`, `total_pages`, `has_next`, `has_prev`) | you only need `.limit()/.offset()` without counts |
| `QuerySet.paginate` | method on any `QuerySet` | inline pagination without a free function | same as `paginate` |
| `random_ordering` | `from tortoise_extended import random_ordering` | `QuerySet.random()` — `ORDER BY RANDOM()` | large tables where sorting everything is too expensive |
| `distinct_on` | `from tortoise_extended import distinct_on` | `DISTINCT ON` with bound `where`/`params` → hydrated instances, one per group | portable SQL across backends (PostgreSQL-only) |
| `bulk_insert` | `from tortoise_extended import bulk_insert` / `Model.bulk_insert` | asyncpg `COPY` ingestion for any model; explicit primary keys required | models with relations (refused) or DB-generated pks |
| `row_number` | `from tortoise_extended import row_number` | window `ROW_NUMBER()` through `annotate()` | simple aggregates (use `count()`) |
| `rank` / `dense_rank` / `ntile` | `from tortoise_extended import rank, dense_rank, ntile` | ranking window functions via the builder API | window clauses unsupported by the package (frame clauses are out of scope — see Windows page) |
| `sum_over` / `avg_over` / `count_over` / `min_over` / `max_over` | `from tortoise_extended import sum_over` | windowed aggregates annotated next to each row | `GROUP BY` aggregates over the whole result |
| `HybridSearch` | `from tortoise_extended import HybridSearch` | weighted vector + full-text (`ts_rank_cd`) ranking in one statement | keyword-only search (use upstream FTS) or vector-only search (distance filters) |
| `HybridRetriever` | `from tortoise_extended import HybridRetriever` | one-call hybrid + graph branches (`seed=...` + `edge_model`), fused (RRF/weighted/custom) and hydrated | a single branch (use `HybridSearch` / `GraphVectorSearch` / `GraphTraversal`) |
| `RetrieverHit` | `from tortoise_extended import RetrieverHit` | typed hit from `HybridRetriever` (`node`, `score`, `distance`, `hops`, `sources`) | — |
| `reciprocal_rank_fusion` | `from tortoise_extended import reciprocal_rank_fusion` | merge ranked lists without comparable scores (RRF) | lists already on one comparable score scale (`weighted_score_fusion`) |
| `weighted_score_fusion` | `from tortoise_extended import weighted_score_fusion` | merge lists with explicit weights over comparable scores | mixed metrics whose distances are not comparable (see `scores_from_hybrid_rows`) |
| `diversity_rerank` | `from tortoise_extended import diversity_rerank` | MMR diversity re-ranking over embeddings | no diversity requirement (pure relevance ranking) |
| `decay_score` | `from tortoise_extended import decay_score` | exponential half-life weight from an age in seconds (pure, sync) | database-side decay/filtering (no SQL) or non-exponential curves |
| `recency_score` | `from tortoise_extended import recency_score` | half-life weight from a timezone-aware timestamp (`now=` injectable) | naive datetimes, or rows whose `valid_to` expiry you have not filtered yourself |
| `ranking_from_hits` | `from tortoise_extended import ranking_from_hits` | turn ordered hits into a fusion ranking list | — |
| `scores_from_hybrid_rows` | `from tortoise_extended import scores_from_hybrid_rows` | build score maps from `HybridSearch` rows (known scoring formula) | raw `GraphVectorHit` (distance has no metric tag — that is why `scores_from_hits` is deliberately absent) |
| `TSVectorField` | `from tortoise.contrib.postgres.fields import TSVectorField` | generated `tsvector` column (**upstream**; `config=` is mandatory) | — |
| `SearchQuery` / `SearchRank` / `SearchHeadline` / `Lexeme` | `from tortoise.contrib.postgres.search import ...` | `tsquery` matching, `ts_rank`/`ts_rank_cd`, headlines (**upstream**) | building `ts_rank_cd` next to a vector distance — `HybridSearch` does that |

### Guards and observability

Opt-in helpers; nothing in core calls or emits them and unused budgets/hooks cost nothing.

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `QueryBudget` | `from tortoise_extended.guards import QueryBudget` | frozen slotted value object (`max_hops`, `max_depth`, `max_results`, `statement_timeout_ms`, each `int \| None = None`) carried through your retrieval code | you expect it to enforce anything by itself (no query builder reads it) |
| `validate_budget` | `from tortoise_extended.guards import validate_budget` | reject non-positive / non-int budget values with `FieldDefinitionError` (constructing `QueryBudget` alone does not validate) | budgets validated elsewhere in your app |
| `apply_statement_timeout` | `from tortoise_extended.guards import apply_statement_timeout` | parameterized, transaction-scoped `set_config('statement_timeout', $1, true)` on a connection (resets at COMMIT/ROLLBACK; accepts a budget or an ms int) | session-wide timeouts (this is `is_local=true`); non-PostgreSQL backends |
| `RetrievalEvent` | `from tortoise_extended.observability import RetrievalEvent` | frozen slotted event record (`op`, `namespace`, `result_count`, optional `duration_ms` / `recall_at_k`) for your own hook | expecting the library to emit events for you (nothing in core emits) |
| `set_retrieval_hook` / `get_retrieval_hook` | `from tortoise_extended.observability import set_retrieval_hook, get_retrieval_hook` | install/read a `ContextVar`-backed callback (`None` clears) to receive events from your own wrapper code | assuming hook exceptions propagate (`emit_retrieval_event` catches and logs a warning) |
| `emit_retrieval_event` | `from tortoise_extended.observability import emit_retrieval_event` | emit an event from your own retrieval wrapper (no-op when no hook is set) | replacing your logging/metrics stack |
| `recall_at_k` | `from tortoise_extended.observability import recall_at_k` | pure recall@k measurement of retrieved against expected ids (`expected`, `retrieved`, `k=10`) | ranking metrics other than recall@k |

### Optional adapter protocols

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `BaseGraphEngineAdapter` | `from tortoise_extended import BaseGraphEngineAdapter` | you supply a specialized graph engine (`async traverse(...)`) because CTEs are a measured bottleneck | core `GraphTraversal` / `GraphVectorSearch` already fits (Apache AGE stays non-integrated) |
| `BaseBM25RankerAdapter` | `from tortoise_extended import BaseBM25RankerAdapter` | you supply a stronger BM25/keyword ranker (`async search(query, limit=...)`) | PostgreSQL FTS / `HybridSearch` ranking is enough (`pg_search` / ParadeDB stays non-integrated) |
| `BaseRerankerAdapter` | `from tortoise_extended import BaseRerankerAdapter` | an external re-ranker matching `HybridRetriever(reranker=...)` (`__call__(list[RetrieverHit[ModelT]]) -> Sequence[RetrieverHit[ModelT]]`) | reordering with the existing fusion helpers (`diversity_rerank`) |
| `BaseEmbeddingAdapter` | `from tortoise_extended import BaseEmbeddingAdapter` | database-side or external embeddings (`async embed(texts)`) — P3/niche, opt-in | vectors are computed in application code |
| `BaseLLMAdapter` | `from tortoise_extended import BaseLLMAdapter` | database-side or external LLM calls (`async complete(prompt)`) — P3/niche, opt-in | no LLM in the request path |

All five are pure structural `typing.Protocol` contracts — no runtime implementation ships in
core, none is in `lifecycle.EXTENSIONS` or Docker init. See
[Optional Engine & Model Adapters](adapters.md).

### pgcrypto, lifecycle, plumbing and errors

| Name | Import | Use when | Not when |
|------|--------|----------|----------|
| `Digest` / `DigestHex` | `from tortoise_extended import Digest, DigestHex` | raw / hex hash digest in the database (`pgcrypto`) | you need keyed hashing (`HMACDigest`) or application-side hashing whose input must stay out of SQL |
| `HMACDigest` | `from tortoise_extended import HMACDigest` | keyed HMAC digest in the database | plain unkeyed hashes (`Digest`) |
| `PgCryptoError` | `from tortoise_extended import PgCryptoError` | catch an unsupported pgcrypto algorithm (raised at construction) | — |
| `ensure_extensions` | `from tortoise_extended import ensure_extensions` | `CREATE EXTENSION IF NOT EXISTS` for the seven required extensions | databases where the role lacks privilege (surface `SetupError`/failure) |
| `setup` | `from tortoise_extended import setup` | startup fan-out: extensions → schemas → each stream model's `setup()` | when you manage schemas/migrations externally |
| `SetupReport` | `from tortoise_extended import SetupReport` | inspect what `setup()` ensured (extensions, stream tables, schemas) | — |
| `SetupError` | `from tortoise_extended import SetupError` | catch startup failures (privilege, uninitialised Tortoise) | — |
| `patch` | `from tortoise_extended import patch` | re-apply the idempotent monkey-patches manually (normally import does it) | relying on late import after `Tortoise.init()` (it raises instead) |
| `TortoiseExtendedError` | `from tortoise_extended import TortoiseExtendedError` | base class for every domain error (catch-all) | catching a specific failure — use the subclass listed on the Exceptions page |

**Exceptions** (all derive from `TortoiseExtendedError`; raised-when details on the
[Exceptions](../api/exceptions.md) page): `CacheError` → `CacheKeyError`,
`CacheSerializationError`, `CacheDataError`, `CacheBackendNotInitializedError`,
`RedisCacheError`; `FieldDefinitionError`, `VectorFieldError`, `LTreeFieldError`,
`IndexDefinitionError`; `GraphError` → `GraphTraversalError`, `HierarchyError`,
`PolymorphicRefError`; `RecursiveCTEError`, `HybridSearchError`; `PgCryptoError`;
`TimescaleError`, `MigrationOperationError`; `PatchConflictError`; `SetupError`;
`TortoiseVersionError`; `VersionMismatchError`.

## Filter Syntax Cheat Sheet

### Vector Search

```python
# Cosine distance (most common for embeddings)
Entity.filter(embedding__cosine_distance=[query_vec, 0.5])

# L2 distance
Entity.filter(embedding__l2_distance=[query_vec, 0.3])

# Inner product (negated — higher = more similar)
Entity.filter(embedding__inner_product=[query_vec, 0.8])
```

> The value **is** `[vector, threshold]` — one list holding the query vector and the cutoff
> number. Brackets inside it belong to the vector literal itself: `[[0.1, 0.2], 0.5]` is a
> literal, while `[[query_vec], 0.5]` makes the vector `[[…]]` and PostgreSQL rejects it.

### ltree Queries

```python
# Ancestors (path @> value)
Category.filter(path__ancestor_of="root.parent")

# Descendants (path <@ value)
Category.filter(path__descendant_of="root")

# Pattern match
Category.filter(path__match="root.*.child")
```

## Common Patterns

### "Find similar items"

```python
from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance

items = (
    await Item.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_embedding))
    )
    .filter(distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)
```

### "Get all children of a node"

```python
# Option A: ltree tree (HierarchyModel) — best for subtree queries
children = await node.get_descendants(include_self=False)

# Option B: adjacency via Edge
children = await Edge.outgoing(
    source_id=node.id, edge_type="contains"
).all()

# Option C: custom FK + related_name (your own models)
children = await node.children.all()
```

### "Cache a database query"

```python
from tortoise_extended import cached


@cached(ttl=300)
async def get_popular_items():
    return await Item.order_by("-view_count").limit(10)
```

### "Cache a specific QuerySet"

```python
from tortoise_extended import CachedQuerySet

rows = await CachedQuerySet(Item).filter(active=True).cache(ttl=600)
# invalidate:
await CachedQuerySet(Item).filter(active=True).cache().invalidate_cache()
```

### "Auto-expire old data"

```python
from tortoise_extended.timescale import HypertableManager, RetentionPolicy

await HypertableManager.create_hypertable("logs", time_column="created_at")
await RetentionPolicy.set_retention("logs", drop_after="30 days")
```

### "Traverse graph edges (CTE)"

```python
from tortoise_extended import GraphTraversal

traversal = GraphTraversal(Entity, Relationship)
ancestors = await traversal.ancestors(node_id=42, max_depth=5, edge_type="parent_of")
neighbors = await traversal.neighbors(node_id=42, direction="outgoing")
```

### "Find shortest path between nodes"

```python
from tortoise_extended import shortest_path

path = await shortest_path(Entity, Relationship, from_id=a.id, to_id=b.id, max_hops=5)
```

### "Hybrid search (vector + keywords)"

```python
from tortoise_extended import HybridSearch

search = HybridSearch(model=Entity, vector_field="embedding", text_field="description")
results = await search.search(
    query_vector=[0.1, 0.2, ...],
    query_text="machine learning",
    max_results=20,
)
```

## Harness / Project Scenarios

Real end-to-end shapes you can copy. Each scenario names the modules it needs
and the "why".

### Scenario 1 — GraphRAG document pipeline

Documents → text units → entities → relationships → communities. Vector
search for retrieval, `GraphTraversal` for 1-hop context, `HybridSearch` for
keyword-augmented recall.

```python
from tortoise import fields, models
from tortoise_extended import (
    VectorField,
    HNSWIndex,
    HybridSearch,
    GraphTraversal,
)
from tortoise_extended.models import Edge, Node


class TextUnit(models.Model):
    id = fields.UUIDField(pk=True)
    content = fields.TextField()
    embedding = VectorField(dimensions=1536)


class Entity(Node):
    description = fields.TextField(default="")
    embedding = VectorField(dimensions=1536, null=True)

    class Meta:
        indexes = [HNSWIndex(fields=("embedding",), m=32, ef_construction=400)]


class Relationship(Edge):
    pass


# retrieval: hybrid over text units
search = HybridSearch(model=TextUnit, vector_field="embedding", text_field="content")
hits = await search.search(query_vector=vec, query_text="agent memory", max_results=10)

# context: 1-hop neighborhood around a matched entity
neighbors = await GraphTraversal(Entity, Relationship).neighbors(
    node_id=entity.id, direction="both", max_depth=2
)
```

**Why:** one edge table links entities of any type; HNSW keeps ANN recall
high; `GraphTraversal` bounds the neighborhood query in SQL.

### Scenario 2 — Project file tree (ltree) with cross-links (Edge)

Files/folders live in a `HierarchyModel` tree (path = `project.src.pkg`); ad
hoc cross-references between files use a `Edge` table.

```python
from tortoise_extended import GiSTIndex
from tortoise_extended.models import Edge, HierarchyModel


class FileNode(HierarchyModel):
    size_bytes = fields.BigIntField(default=0)

    class Meta:
        table = "file_nodes"
        # Tortoise does NOT inherit Meta.indexes from the abstract base —
        # redeclare them on every concrete subclass.
        indexes = (
            GiSTIndex(fields=("path",)),
            ("namespace", "depth"),
            ("parent_id", "depth"),
        )


class CodeLink(Edge):
    class Meta:
        table = "code_links"
        # Redeclared for the same reason.
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )


# subtree query
docs = await FileNode.get_descendants()  # from a root node

# arbitrary cross-reference (not expressible as a tree)
imports = await CodeLink.outgoing(source_id=file.id, edge_type="imports").all()
```

**Why:** trees you query by subtree → ltree (`@>`/`<@` are index-assisted);
cyclic or cross-type links → adjacency edge table. See
`../guides/project-file-tree.md`.

### Scenario 3 — Event stream analytics (COPY ingestion + rollups)

High-cardinality events (clicks, sensor reads) with per-stream bucketing,
continuous aggregates, and retention.

```python
from datetime import datetime, timedelta
from tortoise import fields
from tortoise_extended.models import SampleModel


class ClickEvent(SampleModel):
    time_field: ClassVar[str] = "ts"  # override default "created_at"
    stream_field: ClassVar[str] = "stream_id"
    compress_after: ClassVar[str | None] = "7 days"
    drop_after: ClassVar[str | None] = "90 days"

    stream_id = fields.CharField(max_length=64)
    ts = fields.DatetimeField()
    user_id = fields.UUIDField()
    url = fields.TextField()
    latency_ms = fields.IntField()

    class Meta:
        table = "click_events"


# one-time setup (hypertable + partitions + policies) — reads the ClassVars above
await ClickEvent.setup()

# bulk COPY ingestion
await ClickEvent.bulk_insert(rows)

# latest row per stream / bucketed time series (time_series needs start/end)
latest = await ClickEvent.latest_per_stream()
series = await ClickEvent.time_series(
    bucket="1 hour",
    start=datetime.utcnow() - timedelta(days=1),
    end=datetime.utcnow(),
)
```

**Why:** `bulk_insert` uses COPY (much faster than per-row inserts);
partitioning + compression + retention are managed for you.

### Scenario 4 — E-commerce recommendations (hybrid + cache)

Hot product vectors cached in Redis; cold ANN in pgvector.

```python
from tortoise_extended import (
    VectorField,
    HNSWIndex,
    RedisCache,
    CachedQuerySet,
    cached,
)
from tortoise_extended.models import CacheableModel


class Product(CacheableModel):
    _cache_ttl = 300
    _cache_fields = ["title", "price"]

    title = fields.CharField(max_length=255)
    price = fields.DecimalField(max_digits=10, decimal_places=2)
    embedding = VectorField(dimensions=768, null=True)

    class Meta:
        indexes = [HNSWIndex(fields=("embedding",), m=16, ef_construction=200)]


await RedisCache.init(url="redis://localhost:6379/0")


@cached(ttl=120)
async def similar_products(vec):
    return (
        await Product.annotate(
            distance=CosineDistance("embedding", ValueWrapper(vec))
        )
        .filter(distance__lte=0.7)
        .order_by("distance")
        .limit(12)
    )
```

**Why:** CacheableModel for row-level reads, `@cached` for the query result,
HNSW for low-latency ANN.

### Scenario 5 — Social/org graph with pathfinding

```python
from tortoise_extended import find_cycles, shortest_path
from tortoise_extended.models import Edge, Node


class Person(Node):
    pass


class Follows(Edge):
    pass


# degrees of separation
path = await shortest_path(Person, Follows, from_id=a.id, to_id=b.id, max_hops=6)

# integrity check
cycles = await find_cycles(Person, Follows, max_hops=10)
```

**Why:** `source_id`/`target_id` plain columns keep the edge table tiny and
queryable by both directions.

### Scenario 6 — Metrics ingestion with retention

```python
from tortoise_extended.timescale import (
    HypertableManager,
    CompressionManager,
    RetentionPolicy,
    ContinuousAggregateManager,
)

await HypertableManager.create_hypertable(
    "metrics", time_column="ts", chunk_time_interval="1 day"
)
await CompressionManager.enable_compression("metrics")
await CompressionManager.add_compression_policy("metrics", compress_after="7 days")
await RetentionPolicy.set_retention("metrics", drop_after="90 days")
await ContinuousAggregateManager.create(
    "metrics_daily", "metrics", "SELECT time_bucket('1 day', ts) AS bucket, COUNT(*) FROM metrics GROUP BY 1"
)
await ContinuousAggregateManager.set_refresh_policy(
    "metrics_daily", start_offset="1 week", end_offset="1 day", schedule_interval="1 hour"
)
```

**Why:** hypertable + compression for old chunks, retention drops raw data
while the continuous aggregate keeps history.

### Scenario 7 — Auditable records with soft delete + timestamps

Records keep full history, hide logically deleted rows, and stamp every write.

```python
from tortoise import fields
from tortoise_extended.models import SoftDeleteModel, TimestampMixin


class Order(SoftDeleteModel, TimestampMixin):
    total = fields.DecimalField(max_digits=12, decimal_places=2)
    status = fields.CharField(max_length=32, default="open")

    class Meta:
        table = "orders"
        indexes = (("created_at",),)  # redeclare — not inherited from bases


order = await Order.create(total=99.50)
await order.delete()  # soft delete — row stays, hidden
await Order.with_deleted().get(pk=order.pk)  # still retrievable
await order.restore()  # back to live
```

**Why:** `TimestampMixin` gives `created_at`/`updated_at`; `SoftDeleteModel`
auto-filters `deleted_at IS NULL` on every default-manager query while
`.with_deleted()`/`.only_deleted()` keep full audit access.

## Index Selection

| Scenario | Index | Why |
|----------|-------|-----|
| Read-heavy vector search | HNSW (m=32, ef_construction=400) | Best recall |
| Write-heavy + large dataset | IVFFlat (lists=sqrt(rows)) | Lower memory |
| Balanced workload | HNSW (m=16, ef_construction=200) | Good default |
| Low memory | IVFFlat (lists=100) | ~1x data size |
| ltree path queries | GiSTIndex | Required for @>, <@, ~ operators |

## Gotchas

1. **Import order**: `import tortoise_extended` MUST come before `from tortoise import Tortoise`
2. **Vector dimensions**: Must match `VectorField(dimensions=N)` exactly
3. **IVFFlat**: Table must have data before creating the index
4. **Similarity filters**: pass `=[vector, threshold]` — one list holding the query vector and the
   cutoff number. Never `=[[vector], threshold]`: the extra nesting makes the query vector
   `[[…]]`, which PostgreSQL rejects
5. **HierarchyModel**: declares `path`, `name`, `parent_id`, `depth`, `namespace` itself — subclass and add your own fields
6. **Edge helpers are sync QuerySet-returning**: call `.all()` (async) to execute
7. **Cache is optional**: Redis must be initialized separately via `RedisCache.init()`
8. **CachedQuerySet**: construct it directly (`CachedQuerySet(Model)`) or wire it as a custom manager — plain `Model.filter()` returns a standard QuerySet without `.cache()`
9. **SampleModel**: PostgreSQL + the time partition column must be covered by a PK / unique index (and any space-dimension column too when `number_partitions` is set — see `../api/time-series.md`); `bulk_insert` uses COPY and cannot generate identity IDs
10. **TimescaleDB**: Table must be a hypertable before compression/retention
11. **Meta.indexes are not inherited** from abstract bases — redeclare them on every concrete subclass (`NodeMixin`, `Edge`, `HierarchyModel` raise `NotImplementedError` when a concrete subclass omits them)
12. **Root `Model` is inherited by every extended base**: never list it beside another base (`(Model, SoftDeleteModel)` is an MRO `TypeError`). Method-overriding mixins (`NodeMixin`, `SampleMixin`, `CachedFieldsMixin`, `VersionMixin`) go first, then the identity base; field-only mixins (`TimestampMixin`, `TimestampEndMixin`) may follow the base
13. **Keep bases abstract**: Tortoise copies base fields only for `abstract = True` classes
14. **`Edge` endpoints & `node_key` asymmetry**: `Edge.source_id` / `target_id` are plain UUID
    columns (no FK, no cascade) — clean orphans with `Edge.for_node` / `await Edge.delete_for_node`
    or `await node.delete_edges()`. `NodeMixin` edge sugar auto-selects `uid` when declared;
    `GraphTraversal` / pathfinding / `GraphVectorSearch` / `Graph` join on the pk by default and
    need `node_key="uid"` (a default non-UUID pk against UUID endpoints raises
    `GraphTraversalError`). Bare `SoftDeleteNode` is BigInt-keyed — stack `(SoftDeleteNode, Node)`
    for UUID7 endpoints
15. **Polymorphic refs require persisted UUID-keyed targets**: `PolymorphicRefMixin.set_ref()`
    rejects an unsaved target (`_saved_in_db` is not `True`, including auto-UUID7 `Node` /
    `UnifiedNode` instances never saved) and non-UUID pks with `PolymorphicRefError`; call the
    mixin as `class X(Model, PolymorphicRefMixin)` (field-only, may follow the base)
