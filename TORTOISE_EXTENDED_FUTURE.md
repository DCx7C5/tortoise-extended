# tortoise-extended — Future-Proofing Guide

**Audience:** Maintainers and contributors of [tortoise-extended](https://github.com/dcx7c5/tortoise-extended)  
**Goal:** Keep the library the strongest PostgreSQL-native data & retrieval substrate for modern LLM harnesses, GraphRAG, agent memory, and hybrid search workloads.

**Status (2026-12-23):** reconciled with the current tree and `plan.md` §AA. Names and APIs follow
the post-§Y model taxonomy and the §Z cross-relations design; shipped items are marked **present**
(or **shipped**), partially covered surfaces **partial**, and genuinely new work **planned**.
Rulings recorded in `plan.md` (§H/§I/§V/§Y/§Z/§AA) and `docs/architecture/design-decisions.md` win
over this guide when they differ.

---

## 1. Core Philosophy

tortoise-extended should remain:

- **PostgreSQL-only** — target PostgreSQL 18 plus the supported extensions, not portable SQL.
  Features that need another backend fall back only where `plan.md` says so, or raise; never
  promise cross-database portability.
- **Postgres-native** — leverage the database instead of re-implementing graph/vector engines in Python.
- **Composable** — mixins, helpers, and strategy objects rather than monolithic frameworks.
- **Explicit** — generated SQL (especially recursive CTEs) must be inspectable and controllable.
- **Production-aware** — soft-delete, namespaces, multi-tenancy, observability, and performance
  cliffs are first-class concerns. Soft-delete filtering and namespace scoping are enforced across
  the graph and hybrid query builders (models without the column keep byte-identical SQL), the
  tenant-security / RLS recipe is documented in `docs/guides/tenant-security.md`, and observability
  is deferred (`plan.md` §I.4 item 7) — see §3 and §8.
- **Low-magic** — prefer clear, documented building blocks over “it just works” abstractions that
  hide cost.

**Do not** turn the library into a full agent framework. Leave orchestration, planning, and
tool-calling to the surrounding harness (LangGraph, custom agents, etc.). tortoise-extended’s job
is to be the best possible **storage + retrieval substrate**.

---

## 2. Recommended PostgreSQL Extensions

| Extension | Priority | Role | Status in this repo |
|-----------|----------|------|---------------------|
| **pgvector** | Critical | Vector similarity search (HNSW / IVFFlat) | **Core & present** — `VectorField`, `SparseVectorField`, `BitVectorField`, `HNSWIndex`, `IVFFlatIndex`, distance filters, `HybridSearch`, `GraphVectorSearch`, fusion utilities. Keep index helpers and distance operators up to date. |
| **ltree** | High | Fast hierarchical path queries | **Present** — `LTreeField`, `HierarchyModel`, `GiSTIndex`, ltree filters (`ltree_filters.py`) and function builders (`nlevel`, `subltree`, `subpath`, `lca`, `ltree2text`, `text2ltree`). |
| **pg_trgm** | High | Fuzzy / typo-tolerant matching | **Present** — `TrigramIndex` (GIN/GiST), trigram filters (`__trigram_similarity`, …) and annotate builders (`similarity`, `word_similarity`, `strict_word_similarity`, `show_trgm`); see `docs/api/trigram.md`. Keep recipes in sync; no duplicate GIN helper — upstream `GinIndex` is documented in `docs/api/full-text-search.md`. |
| **TimescaleDB** | High | Time-series agent memory, event streams, continuous aggregates | **Present** — `HypertableManager`, `CompressionManager`, `RetentionPolicy`, `JobsManager`, `ContinuousAggregateManager`, `SampleModel`/`TimeSeriesModel`, `CreateHypertable`/`CreateContinuousAggregate`. Keep hypertable/compression patterns documented. |
| **pgcrypto** | Medium | Ciphertext storage, secrets, token hashing | **Present, application-owned keys** — `PGPEncryptedField` is a non-indexable `bytea` column storing application-produced ciphertext (the library performs no encryption/decryption); `Digest`, `DigestHex`, `HMACDigest` are SQL hash/HMAC helpers. Symmetric encrypt/decrypt wrappers were deliberately removed (`plan.md` §V) — do not re-propose them. |
| **pg_stat_statements** | Medium | Query performance observability | **Not installed — docs-only** — absent from `lifecycle.EXTENSIONS` (`vector`, `ltree`, `timescaledb`, `pgcrypto`, `pg_trgm`, `citext`, `uuid-ossp`) and `docker/postgres-ext/scripts/00-extensions.sql`; requires `shared_preload_libraries`. Document opt-in diagnostics patterns only. Note: bound parameter values are not shown; statements are normalized to `$n` placeholders and tracked. |
| **pg_search / BM25** (ParadeDB or equivalent) | Medium–High | Higher-quality keyword ranking for hybrid search | **Optional only — not integrated** — must never join `lifecycle.EXTENSIONS` (ensured unconditionally) and needs a different PostgreSQL image than the digest-pinned PG18 stack; any integration is an optional extra/protocol, never a hard dependency. |
| **Apache AGE / pgGraph** (specialized graph engines) | Low (optional) | Escape hatch when deep multi-hop becomes a real bottleneck | **Not integrated — recorded ruling** — `docs/architecture/design-decisions.md` (“Why No Apache AGE?”) and the migration guide (“From Apache AGE”); plain tables + recursive CTEs are the deliberate design. Design adapter interfaces only; do not hard-depend. |

**Rule:** No exotic extension may become a hard dependency. Optional integrations stay outside
`lifecycle.EXTENSIONS` and Docker init, degrade gracefully when absent, and are documented as
opt-in. The support boundary is PostgreSQL-only.

---

## 3. Required Implementations for Future Safety

### 3.1 Hybrid Retrieval Layer (highest priority — shipped: `HybridRetriever`)

**Shipped building blocks (do not re-propose):** `HybridSearch` (vector + FTS `ts_rank_cd`
weighted scoring, `docs/api/hybrid-search.md`), `GraphVectorSearch` (single-query graph + vector
compositor, `docs/api/graph-vector-search.md`), `Graph` facade, `GraphTraversal`, pathfinding
(`shortest_path`, `all_paths`, `find_cycles`), the fusion utilities
(`reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank`, `ranking_from_hits`,
`scores_from_hybrid_rows` in `expressions/fusion.py`, documented in `docs/api/fusion.md`), and
**`HybridRetriever` / `RetrieverHit`** (`expressions/hybrid_retriever.py`,
`docs/api/hybrid-retriever.md`) — the thin composition/orchestration layer.

**Shipped shape:**

```python
retriever = HybridRetriever(
    model=Entity,
    vector_field="embedding",
    text_field="content",
    edge_model=Relationship,       # required for the graph branches
    namespace="acme",              # optional tenant scope
    fusion="rrf",                  # "rrf" | "weighted" | custom callable
    reranker=my_reranker,          # optional callable hook
)

hits: list[RetrieverHit[Entity]] = await retriever.search(
    query_vector=...,
    query_text=...,
    seed=anchor,                   # persisted node; graph branches need edge_model
    max_hops=2,
    max_results=20,
    filters={"status": "active"},  # typed, parameterized general filters
)
```

Requirements (all satisfied by the shipped implementation):

- Branch order is fixed: `hybrid` always runs; `graph_vector` and `graph_neighbors` run only when
  `seed=` is given and an `edge_model` was configured. Every branch derives from the existing
  builders (`HybridSearch` / `GraphVectorSearch` / `GraphTraversal` / fusion) rather than adding
  a fourth raw-SQL variant, and inherits their soft-delete filtering and namespace scoping.
- Fusion strategies reuse `expressions/fusion.py` (RRF, weighted, custom callable); the optional
  external re-ranker is a caller-supplied callable/protocol hook — no new dependency.
- General `filters=` (shipped): a mapping of model field names validated against
  `_meta.fields_map` to scalars (equality; `None` → `IS NULL`) or tuple/lists / `"<field>__in"`
  keys (parameterized `IN (...)`). Keys compile to numbered SQL parameters only. `HybridRetriever`
  forwards filters to the hybrid branch and applies them to the hydrated graph hits too; omitted
  or empty filters leave emitted SQL and results unchanged.
- No tokenizer dependency.

### 3.2 Graph Traversal Safety & Performance Guards (partial — depth warnings and hop-depth guide shipped)

**Current state**

- Hop/depth metadata is already returned: `TraversalNode.path_depth`, `NeighborNode.hops`,
  `GraphVectorHit.hops`; pathfinding (`shortest_path` / `all_paths` / `find_cycles`) returns
  node lists whose length encodes hops (`PathRow` is internal).
- Defaults today are deeper than the target below:

| Entry point | Default limit |
|---|---|
| `GraphTraversal.ancestors` / `descendants` | `max_depth=10` |
| `GraphTraversal.neighbors` | `max_depth=1` |
| `GraphTraversal.has_cycle` | `max_depth=20` |
| `pathfinding.shortest_path` / `all_paths` | `max_hops=6` |
| `pathfinding.find_cycles` | `max_depth=10` |
| `GraphVectorSearch` | `max_hops=2` |
| `Graph.search` | `max_hops=2` |
| `Graph.shortest_path` | delegates to pathfinding (`6`) |
| `NodeMixin.descendants` | safety limit `1000` |

- **Depth-guard warnings shipped:** `GraphTraversal.ancestors` / `descendants` / `neighbors`,
  `shortest_path` / `all_paths` / `find_cycles`, `GraphVectorSearch.search` and (through
  delegation) the `Graph` facade emit a `UserWarning` when a returned result actually reaches
  `DEPTH_WARN_THRESHOLD` (`5`) hops, naming the operation, the measured depth and the hop-depth
  guidance. Shallower results are silent; `has_cycle` returns a bool with no depth exposure and
  does not warn. Tests run with `filterwarnings = ["error"]`, so warning tests use `pytest.warns`.
- **Hop-depth guidance shipped:** `docs/guides/performance.md` carries the result-depth table,
  the access-pattern ↔ index matrix and the "When to Switch" table, linking
  `docs/architecture/graph-traversal.md` and `docs/architecture/overview.md`;
  `benchmarks/bench_graph_traversal.py` walks chain/random edges (fan-out is **unmeasured**).

**Remaining work**

- Conservative defaults (2–3): lowering existing defaults is a behaviour-breaking change — record
  an explicit acceptance decision before changing them. Existing defaults are unchanged today.
- Support early-termination conditions (API shape not yet designed; design before implementing).

**Remember the documented cliff:** latency and RPS degrade primarily with **hop depth**, not
fan-out. Keep this guidance prominent (hop depth is the documented concern; fan-out is
unmeasured).

**Rejected / deferred:** optional materialized neighborhood / closure-table helpers are out of
scope by design (`plan.md` §H.4): adjacency list + `RecursiveCTE` is deliberate. Do not file them.

### 3.3 Agent Memory Primitives (shipped)

Optional temporal, provenance, supersession and decay primitives are shipped alongside
`TimestampMixin` / `TimestampEndMixin` (`models/mixins.py`) and `VersionMixin`
(`models/versioned.py`, optimistic locking). They integrate with `NodeMixin`, `Edge` and
soft-delete patterns. Mixins follow the §Y base-order rule (method-overriding mixins before the
identity base, field-only mixins after it; never an identity base itself; model primitives are
imported from `tortoise_extended.models` only).

| Mixin / Helper | Purpose | Status |
|----------------|---------|--------|
| `TemporalMemoryMixin` | Bi-temporal fields (`valid_from`, `valid_to`, `recorded_at`, timezone-aware) — field-only mixin in `models/temporal.py`; supersession helper `supersede` in the same module | **shipped** (`docs/api/memory.md`) |
| Fact supersession helpers | Retire a previous version by timestamp/status, never hard DELETE; coordinates with soft delete | **shipped** — `supersede(instance, *, at=None, using_db=None)` via `update_fields` |
| Soft-delete + tombstone consistency | Across nodes, edges, and vector indexes — **partial**: `GraphTraversal`, `pathfinding`, `GraphVectorSearch` and `HybridSearch` are soft-delete-aware (`expressions/_soft_delete.py`, `expressions/_edge_filter.py`; `HybridSearch` excludes soft-deleted rows in both branches); `Edge` is not soft-delete-capable by default; HNSW still indexes soft-deleted rows (post-filtering affects recall) | **partial** — HNSW/tombstone recall semantics deferred (OD-7) |
| `ProvenanceMixin` | Source, confidence, extraction metadata (typed `ExtractionMetadata` dict / `JSONField`, no `Any`) — field-only mixin in `models/provenance.py` | **shipped** (`docs/api/memory.md`) |
| Decay / recency scoring | Pure deterministic helpers (`expressions/decay.py`: `decay_score`, `recency_score`) with documented half-life/recency semantics; no LLM/embedding dependency | **shipped** (`docs/api/decay.md`) |

§Z D5 orphan cleanup is shipped separately: `Edge.for_node` / `Edge.delete_for_node`
(`models/graph_edge.py`) and `NodeMixin.delete_edges()` (`models/node.py`). It is not
tombstone/vector-index semantics — those remain the deferred OD-7 remainder above.

### 3.4 Multi-Tenancy & Security (namespace scoping and RLS recipe shipped)

- **Namespace consistency — shipped:** `namespace` columns exist on `NodeMixin`,
  `HierarchyModel`, `UnifiedNode`, `SoftDeleteNode` and `Edge`. `GraphTraversal`,
  `shortest_path` / `all_paths` / `find_cycles`, `GraphVectorSearch`, `HybridSearch` and
  `HybridRetriever` accept an optional `namespace` keyword; `Graph` forwards its namespace
  (default `"default"`, unchanged) and reads/writes the projected column through
  `namespace_field(model)` (a renamed field mapped via `source_field="namespace"` is handled).
  When the model projects a `namespace` column the SQL adds a parameterized
  `<alias>.<column> = $N` predicate; models without the column keep byte-identical SQL. A blank
  namespace raises the module's validation error (`GraphTraversalError`, `HybridSearchError` or
  `GraphError`).
- **Row Level Security (RLS) — documented recipe shipped** (`docs/guides/tenant-security.md`):
  `SET LOCAL app.current_tenant` / per-transaction scoping, policies with `USING` / `WITH CHECK`
  on pooled tables, pooled-connection caveats, and interaction with tortoise-extended helpers.
  No code in this package enforces RLS or sets the tenant GUC
  (`docs/architecture/design-decisions.md`); tenant-scoped QuerySet/traversal helpers remain a
  separate decision.
- **Field encryption** — use `PGPEncryptedField` (stores application-produced ciphertext; the
  library does not encrypt/decrypt and the column is not indexable) plus `Digest` / `DigestHex` /
  `HMACDigest`. Symmetric wrappers were removed in `plan.md` §V and must not be re-proposed.

### 3.5 Observability & Cost Control (deferred)

- Overlaps `plan.md` §I.4 item 7 (structured logging/metrics of retrieval queries, slow
  graph-expansion warnings), which is **deferred** until the §H ergonomics build-out ships. Route
  any hook work through that ruling; do not re-file it as new P0/P1 work.
- No structured retrieval logging/metrics hooks exist today (logging lives only in cache modules
  and the package probe messages).
- **Token-cost estimation is out of scope** — the package carries no tokenizer dependency; token
  budgeting belongs to the harness/application.
- Trace persistence: no trace model exists; if ever added, decide user-owned schema/table
  conventions first (no schema must be assumed).

### 3.6 Index & Schema Helpers (present — recipes shipped)

Already present — do not re-propose:

- HNSW vs IVFFlat guidance and rebuild timing: `docs/api/indexes.md`; HNSW knob picker parked in
  `plan.md` §I.4 item 12.
- `TrigramIndex` (GIN/GiST) + trigram filters/annotate builders + `docs/api/trigram.md`.
- Upstream `GinIndex` for `tsvector` (`docs/api/full-text-search.md:19,43`) and upstream
  `PartialIndex` / expression-index (`Index(*expressions)`) docs (`docs/api/indexes.md:360-383`).
- `rebuild_derived()` / `validate_node()` (`NodeMixin`) and `rebuild_paths()` /
  `validate_hierarchy()` (`HierarchyModel`).
- Composite `(namespace, depth)` enforcement on `NodeMixin` subclasses; `Edge` docstrings recommend
  `(source_id, edge_type)`, `(target_id, edge_type)`, `(source_id, target_id, edge_type)`.

All three recipe items are shipped (no new index classes are planned):

- Soft-delete partial-index recipe — `docs/api/indexes.md#soft-delete-partial-index-where-deleted_at-is-null`
  (upstream `PartialIndex` cannot express `IS NULL`; raw DDL recipe documented).
- Common graph access patterns ↔ ideal index matrix — `docs/guides/performance.md`.
- Hop-depth cliff table in `docs/guides/performance.md` referencing the existing architecture
  tables and the benchmark harness.

### 3.7 Optional Advanced Adapters (shipped — `tortoise_extended.adapters`)

The public `typing.Protocol` layer is shipped in `src/tortoise_extended/adapters.py` (root-exported
sorted `__all__`, documented in `docs/guides/adapters.md`):

- Specialized graph engines — `BaseGraphEngineAdapter`
- Stronger BM25 / keyword engines — `BaseBM25RankerAdapter`
- External re-rankers — `BaseRerankerAdapter` (composes with the `HybridRetriever` reranker hook)
- Future in-database embedding or LLM calls (P3/niche; keep opt-in) — `BaseEmbeddingAdapter`,
  `BaseLLMAdapter`

They remain optional: no runtime implementation imports, no hard dependencies, never added to
`lifecycle.EXTENSIONS` or Docker init; reference implementations stay outside core.
`pg_search` / ParadeDB and Apache AGE stay optional/non-integrated; `pg_stat_statements` remains
docs-only. Prefer composition over inheritance.

---

## 4. Architectural Guidelines

1. Prefer composition (mixins + helpers + strategies) over deep inheritance hierarchies; follow
   the §Y model-mixin ordering rule.
2. Keep SQL generation explicit and inspectable — especially recursive CTEs.
3. Default to safe, shallow traversals (target — current defaults are in §3.2; lowering them needs
   an explicit breaking-change decision).
4. Make expensive features opt-in.
5. Namespace + soft-delete consistency is non-negotiable — the graph and hybrid builders enforce
   it (§3.4); every new query helper must keep the same contract (parameterized namespace
   predicate when the model projects the column, byte-identical SQL when it does not).
6. Document performance cliffs honestly (expand the existing hop-depth tables; fan-out is
   unmeasured).
7. Never hide cost behind magic APIs.
8. Keep the PostgreSQL-only support boundary explicit; optional extensions never become hard
   dependencies.

---

## 5. Development Priority Order

Reconciled with `plan.md` §I.4 deferrals and §Z cross-relations work. Every implemented slice maps
to a TODO row in `plan.md` §AA.4 (deferred items have no row).

| Priority | Item | Status | Effort | Impact |
|----------|------|--------|--------|--------|
| **P0** | Hybrid composition layer over existing `HybridSearch` / `GraphVectorSearch` / `Graph` / `fusion` | **Shipped** — `HybridRetriever` / `RetrieverHit` | Medium | Very High |
| **P0** | `HybridSearch` soft-delete filtering + graph depth-guard warnings and clearer performance docs | **Shipped** | Medium | High |
| **P1** | Temporal / provenance / decay memory primitives | **Shipped** | Medium | High |
| **P1** | Tenant namespace scoping across traversal, pathfinding, vector and hybrid helpers | **Shipped** | Medium | High |
| **P1** | RLS + multi-tenant security docs recipe | **Shipped** — `docs/guides/tenant-security.md` | Low | High |
| **P1** | Stronger full-text / BM25 integration (optional protocol only; never a hard dependency) | **Protocol shipped** — `BaseBM25RankerAdapter`; integration stays optional/non-integrated | Medium | High |
| **P2** | Observability & metrics hooks — **deferred** per `plan.md` §I.4 item 7 (do not re-file) | **Deferred** | Low–Medium | Medium |
| **P2** | Adapter protocols for advanced engines | **Shipped** — `adapters.py` | Medium | Future-proofing |
| **P3** | Optional in-DB AI helpers (opt-in, niche) | **Not built** — `BaseEmbeddingAdapter` / `BaseLLMAdapter` protocols exist | High | Niche |

Already deferred/parked elsewhere (do not re-file): benchmarks (§I.4 item 6), entity resolution /
community detection (item 10), contribution guide / public roadmap (item 11), HNSW knob picker
(item 12). Already shipped and documented: fusion utilities (`FUSION-UTILITIES`), index types,
`rebuild_derived()` / validation helpers.

---

## 6. What Not to Do

- Do **not** turn tortoise-extended into a full agent / orchestration framework.
- Do **not** make deep graph algorithms or exotic extensions required.
- Do **not** add `pg_search` / ParadeDB, Apache AGE, or `pg_stat_statements` to
  `lifecycle.EXTENSIONS` or the Docker init scripts.
- Do **not** add closure-table / materialized-neighborhood helpers (out of scope, `plan.md` §H.4).
- Do **not** re-add symmetric `pgcrypto` wrappers removed by `plan.md` §V.
- Do **not** add a tokenizer dependency for token-cost estimation.
- Do **not** hide the cost of recursive CTEs.
- Do **not** break the clean separation between:
  - Node / Hierarchy models (`Node` / `NodeMixin`, `HierarchyModel`)
  - Edge models (`Edge`)
  - Vector fields
  - Traversal / search helpers
- Do **not** introduce hard dependencies on non-core extensions.

---

## 7. Success Criteria

The library is future-safe when a developer can implement the following using mostly
tortoise-extended primitives, with clear escape hatches (target state; see §3 and §8 for current
gaps):

- Classic vector RAG
- GraphRAG (1–3 hop expansion)
- Hybrid search (vector + keyword + graph)
- Multi-tenant agent memory
- Time-aware / bi-temporal knowledge
- Soft-delete-aware traversals and retrieval
- Optional tenant isolation via RLS following the documented recipe (`docs/guides/tenant-security.md`)

…while still being able to drop down to raw SQL or specialized engines when necessary, on
PostgreSQL only.

---

## 8. Related Existing Capabilities (Baseline)

Already present and to be preserved / strengthened (names as of the §Y taxonomy):

- **Models (`from tortoise_extended.models import ...`)** — `Node` (UUID7 pk, adjacency list) +
  plain `NodeMixin`, `Edge` (typed/weighted edges, UUID4 pk), `HierarchyModel` (ltree),
  `SoftDeleteModel` + `SoftDeleteQuerySet`, `SoftDeleteNode` + `SoftDeleteNodeQuerySet`,
  `UnifiedIdModel`, `UnifiedNode`, `SampleModel` / `SampleMixin`, `TimeSeriesModel`,
  `CacheableModel` / `CachedFieldsMixin`, `VersionMixin`, `TimestampMixin` / `TimestampEndMixin`,
  `TemporalMemoryMixin` + `supersede`, `ProvenanceMixin` + `ExtractionMetadata`,
  `PolymorphicRefMixin` + `ref_label` / `resolve_ref_model`, `Model`, `UserModel`.
- **Query helpers (`from tortoise_extended import ...`)** — `RecursiveCTE`, `GraphTraversal`
  (ancestors, descendants, neighbors, has_cycle), pathfinding (`shortest_path`, `all_paths`,
  `find_cycles`), `GraphVectorSearch`, `Graph`, `HybridSearch`, `HybridRetriever` / `RetrieverHit`,
  fusion utilities (`reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank`,
  `ranking_from_hits`, `scores_from_hybrid_rows`), decay helpers (`decay_score`,
  `recency_score`), optional adapter protocols (`BaseGraphEngineAdapter`, `BaseBM25RankerAdapter`,
  `BaseRerankerAdapter`, `BaseEmbeddingAdapter`, `BaseLLMAdapter`), `distinct_on`, trigram
  filters/annotate builders, ltree filters/functions, `Digest` / `DigestHex` / `HMACDigest`,
  `bulk_insert`, `paginate`, `random_ordering`, `ensure_extensions` / `setup`.
- **Index & schema helpers** — `HNSWIndex`, `IVFFlatIndex`, `GiSTIndex`, `TrigramIndex`,
  `rebuild_derived` / `validate_node`, `rebuild_paths` / `validate_hierarchy`.

Status caveats (measured 2026-12-23):

- Fusion utilities: **complete** (`expressions/fusion.py`, `docs/api/fusion.md`).
- Rebuild/validation helpers and index types: **complete**; upstream `GinIndex`
  (`docs/api/full-text-search.md:19,43`) / `PartialIndex` / expression indexes
  (`Index(*expressions)`) cover the rest, and the soft-delete partial-index recipe is in
  `docs/api/indexes.md#soft-delete-partial-index-where-deleted_at-is-null`.
- Namespace support: **shipped** — model columns plus optional `namespace` on `GraphTraversal`,
  pathfinding, `GraphVectorSearch`, `HybridSearch` and `HybridRetriever`, forwarded by `Graph`
  (models without the column keep identical SQL).
- Soft-delete awareness: `GraphTraversal`, `pathfinding`, `GraphVectorSearch` and `HybridSearch`
  filter soft-deleted rows; `Edge` is not soft-delete-capable by default; HNSW post-filter recall
  semantics remain deferred (OD-7).
- Hybrid retrieval layer: **shipped** — `HybridRetriever` composes hybrid, graph-vector and
  neighbor branches with fusion and an optional reranker hook.
- Memory primitives (temporal, provenance, decay), adapter protocols and the RLS / tenant
  security recipe: **shipped**.

Any new work should build on these foundations rather than replace them, and must not re-propose
items already shipped or ruled out (see §5, §6).

---

## 9. Documentation Expectations

For every significant new feature:

- Provide clear performance characteristics (especially hop depth).
- Show both the high-level API and the underlying SQL when useful.
- Include realistic GraphRAG / agent-memory examples.
- Document extension requirements and graceful degradation paths.
- Keep the “when to leave the library” guidance honest.
- Update the matching `docs/api/*.md` page, the `docs/README.md` / `docs/api/index.md` indexes, and
  `CHANGELOG.md` `[Unreleased]` in the same change.

---

## 10. Related Planning Documents

- `plan.md` §AA — future-proofing reconciliation (audit verdicts, naming map, capability matrix,
  rulings, slice→TODO map).
- `plan.md` §Z — cross-relations layer (`node_key`, `PolymorphicRefMixin`, orphan cleanup).
- `plan.md` §I.4 — deferred/parked items (observability, benchmarks, HNSW knob picker, entity
  resolution, contribution guide).
- `docs/architecture/design-decisions.md` — recorded rulings (no Apache AGE, RLS not enforced in
  code — recipe in `docs/guides/tenant-security.md`, no automatic embeddings, no quantization
  storage formats).
- `docs/guides/performance.md`, `docs/architecture/graph-traversal.md` — performance guidance and
  hop-depth tables.
- `docs/guides/migration.md` — “From Apache AGE” migration path.

*This document consolidates architectural guidance for keeping tortoise-extended competitive and
maintainable as LLM harnesses, GraphRAG patterns, and agent memory systems evolve.*
