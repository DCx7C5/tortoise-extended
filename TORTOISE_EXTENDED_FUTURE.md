# tortoise-extended — Future-Proofing Guide

**Audience:** Maintainers and contributors of [tortoise-extended](https://github.com/dcx7c5/tortoise-extended)  
**Goal:** Keep the library the strongest PostgreSQL-native data & retrieval substrate for modern LLM harnesses, GraphRAG, agent memory, and hybrid search workloads.

**Status (2026-12-23; decisions 2026-12-24):** reconciled with the current tree and `plan.md` §AA.
Names and APIs follow
the post-§Y model taxonomy and the §Z cross-relations design; shipped items are marked **present**
(or **shipped**), partially covered surfaces **partial**, and genuinely new work **planned**.
Rulings recorded in `plan.md` (§H/§I/§V/§Y/§Z/§AA/§AF) and `docs/architecture/design-decisions.md` win
over this guide when they differ. The 2026-12-24 decision round (`plan.md` §AF, rows 4920–4938)
keeps the traversal defaults unchanged, ships the docs recipes (tenant indexes/partitioning,
filtered-ANN iterative scans, `unaccent`/`fuzzystrmatch`, `auto_explain`, extension watch list)
and the opt-in build helpers: tenant `TenantMixin`, the document/chunk layer with its
consistency helpers, cost guards, observability hooks, multi-vector `max_sim`, edge-vector
scoring, bounded diffusion and the opclass cross-check (rows 4923, 4925–4926, 4930–4936,
4959–4968). Content-hash invalidation helpers (row 4927 / 4962) remain designed and gated on
an explicit go-ahead (rule 8).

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
  tenant-security / RLS recipe is documented in `docs/guides/tenant-security.md`, and
  observability hooks ship as opt-in helpers (`tortoise_extended.observability`; `plan.md` §AF
  OD-15 — the §I.4 item 7 deferral was superseded) — see §3 and §8.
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
| **unaccent** | Low (optional) | Diacritic-insensitive full-text search | **Optional only — not installed** — `CREATE EXTENSION unaccent` yourself; config + immutable-wrapper recipe in `docs/api/full-text-search.md` and `docs/guides/performance.md` (row 4937); never in `lifecycle.EXTENSIONS` or Docker init. |
| **fuzzystrmatch** | Low (optional) | Phonetic / edit-distance string matching | **Optional only — not installed** — `CREATE EXTENSION fuzzystrmatch` yourself; `levenshtein` / `daitch_mokotoff` recipe beside `pg_trgm` in the same pages; never in `lifecycle.EXTENSIONS` or Docker init. |
| **auto_explain** | Low (optional) | Automatic slow-statement plan logging | **Optional only — not installed** — needs `shared_preload_libraries` (or per-session `LOAD`); recipe in `docs/guides/performance.md` beside `pg_stat_statements`, incl. the parameter-logging sensitivity caveat (row 4938); never in `lifecycle.EXTENSIONS` or Docker init. |
| **pgvectorscale** (StreamingDiskANN) | Medium–High (optional) | Disk-resident ANN index once pgvector HNSW no longer fits memory | **Optional only — not integrated** — needs a different extension build/image; adopt via raw SQL DDL (`RunSQL` / `execute_query`), no `Meta.indexes` class; never in `lifecycle.EXTENSIONS` or Docker init. |
| **VectorChord / pgvecto.rs** (successor vector index engines) | Low (optional) | Alternative vector index engines (quantized / IVF families) | **Optional only — not integrated** — same raw-SQL DDL escape hatch; pgvector remains the only engine whose DDL this package emits. |
| **pg_vectorsearch** (PRISM) | Low (optional) | Experimental filtered vector search | **Optional only — not integrated** — early-stage, not exercised by this repo; raw-SQL escape hatch only. |
| **pg_knowledge_graph** | Low (inspiration only) | Early knowledge-graph extension experiment | **Not integrated — inspiration only** — no dependency, no planned integration; tracked for awareness. |

**Rule:** No exotic extension may become a hard dependency. Optional integrations stay outside
`lifecycle.EXTENSIONS` and Docker init, degrade gracefully when absent, and are documented as
opt-in. The support boundary is PostgreSQL-only.

- **Custom index DDL is the escape hatch:** third-party index extensions (pgvectorscale,
  VectorChord, pgvecto.rs, pg_vectorsearch) are adopted with raw SQL through a migration
  `RunSQL` or `connections.get(...).execute_query(...)` — no index class is provided. When
  adopting one, pin its PostgreSQL support matrix; this repository's pinned image is
  PostgreSQL 18 with pgvector 0.8.6, and none of these extensions is installed or tested by the
  gate. The same applies to the `unaccent` / `fuzzystrmatch` / `auto_explain` recipes (rows
  4937 / 4938), which are `CREATE EXTENSION` / server-config recipes only.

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

- Conservative defaults (2–3): **decided 2026-12-24 (`plan.md` §AF OD-1 / row 4920)** — the
  existing defaults above stay unchanged (lowering them would be a behaviour break); cap
  `max_depth` / `max_hops` at the call site and keep the depth-warning threshold (`5`).
- Early-termination conditions: **decided 2026-12-24 (OD-10 / row 4921)** — no dedicated API;
  the documented pattern is an app-side predicate over a bounded fetch or a raw `RecursiveCTE`
  whose recursive term carries the prune predicate (`docs/guides/performance.md`).
- Edge-vector scoring: **shipped 2026-12-24 (OD-17 / row 4933; build row 4966)** — recipe
  (`VectorField` on an `Edge` subclass) plus `edge_vector_scores()` in
  `expressions/graph_vector_search.py` (`docs/api/graph-vector-search.md#edge-vectors`).
- PPR-style diffusion / embedding propagation: **shipped 2026-12-24 (OD-18 / row 4934; build
  row 4967)** — bounded fixed-iteration `diffuse_scores()` in `expressions/diffusion.py`
  (`docs/api/graph-traversal.md#diffusion-diffuse_scores`); community detection stays parked
  (`plan.md` §I.4 item 10).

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
| Soft-delete + tombstone consistency | Across nodes, edges, and vector indexes — **partial**: `GraphTraversal`, `pathfinding`, `GraphVectorSearch` and `HybridSearch` are soft-delete-aware (`expressions/_soft_delete.py`, `expressions/_edge_filter.py`; `HybridSearch` excludes soft-deleted rows in both branches); `Edge` is not soft-delete-capable by default; HNSW still indexes soft-deleted rows (post-filtering affects recall) | **decided 2026-12-24 (OD-7 / row 4922)** — post-filtering kept and documented in `docs/api/indexes.md` (soft-deleted recall + partial HNSW index + iterative scans); no tombstone code planned |
| `ProvenanceMixin` | Source, confidence, extraction metadata (typed `ExtractionMetadata` dict / `JSONField`, no `Any`) — field-only mixin in `models/provenance.py` | **shipped** (`docs/api/memory.md`) |
| Decay / recency scoring | Pure deterministic helpers (`expressions/decay.py`: `decay_score`, `recency_score`) with documented half-life/recency semantics; no LLM/embedding dependency | **shipped** (`docs/api/decay.md`) |

§Z D5 orphan cleanup is shipped separately: `Edge.for_node` / `Edge.delete_for_node`
(`models/graph_edge.py`) and `NodeMixin.delete_edges()` (`models/node.py`). It is not
tombstone/vector-index semantics; the OD-7 recall limit is documented (see the table row
above), not implemented as tombstone protocol.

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
  (`docs/architecture/design-decisions.md`).
- **Tenant-scoped helper — shipped 2026-12-24 (OD-8 / row 4923):** `TenantMixin` +
  `for_tenant()` in `src/tortoise_extended/models/tenant.py` (exported from
  `tortoise_extended.models`; explicit `tenant_key` column, explicit helper call — never
  implicit filtering, no policy or partition generation). See
  `docs/api/models.md#tenantmixin--explicit-tenant-scoped-reads`.
- **Tenant-scoped index / partitioning recipe shipped (row 4928):** composite indexes with the
  tenant key first, partial-index raw DDL, shared-pooled table vs `PARTITION BY LIST` /
  `HASH (tenant_id)` guidance, ANN sharing caveat and planner notes —
  `docs/guides/tenant-security.md#tenant-scoped-indexes-and-partitioning`.
- **Field encryption** — use `PGPEncryptedField` (stores application-produced ciphertext; the
  library does not encrypt/decrypt and the column is not indexable) plus `Digest` / `DigestHex` /
  `HMACDigest`. Symmetric wrappers were removed in `plan.md` §V and must not be re-proposed.

### 3.5 Observability & Cost Control (shipped — opt-in helpers)

- **Shipped 2026-12-24 (`plan.md` §AF OD-14 / OD-15; build rows 4963 / 4964):**
  - **Cost / latency guards** — `tortoise_extended.guards`: frozen slotted `QueryBudget`
    (`max_hops`, `max_depth`, `max_results`, `statement_timeout_ms`), `validate_budget()` and
    the transaction-scoped parameterized `apply_statement_timeout()`; nothing in core reads
    a budget and defaults are unchanged (`docs/guides/performance.md`).
  - **Observability hooks** — `tortoise_extended.observability`: frozen slotted
    `RetrievalEvent`, `ContextVar`-backed `set_retrieval_hook` / `get_retrieval_hook`,
    `emit_retrieval_event()` (no-op when unset; hook exceptions are caught and logged) and
    the pure `recall_at_k` helper. This supersedes the §I.4 item 7 deferral (§AD).
- No automatic instrumentation ships: nothing in core emits events (logging lives only in
  cache modules and the package probe messages); applications emit from their own wrappers.
- **Token-cost estimation is out of scope** — the package carries no tokenizer dependency; token
  budgeting belongs to the harness/application.
- Trace persistence: no trace model exists; if ever added, decide user-owned schema/table
  conventions first (no schema must be assumed).
- The `pg_stat_statements` / `auto_explain` docs recipes (§2) stay ops-side: never in
  `lifecycle.EXTENSIONS` or Docker init.

### 3.6 Index & Schema Helpers (present — recipes shipped)

Already present — do not re-propose:

- HNSW vs IVFFlat guidance and rebuild timing: `docs/api/indexes.md`; HNSW knob picker parked in
  `plan.md` §I.4 item 12.
- `TrigramIndex` (GIN/GiST) + trigram filters/annotate builders + `docs/api/trigram.md`.
- Upstream `GinIndex` for `tsvector` (`docs/api/full-text-search.md:19,43`) and upstream
  `PartialIndex` / expression-index (`Index(*expressions)`) docs (`docs/api/indexes.md:382-489`).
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

Added 2026-12-24 (`plan.md` §AF; still no new index classes):

- **Filtered-ANN scale recipe** (row 4929) — `docs/api/indexes.md#filtered-vector-search-iterative-scans`:
  pgvector 0.8 iterative scans (`hnsw.iterative_scan` `off`/`relaxed_order`/`strict_order`,
  `ivfflat.iterative_scan` `off`/`relaxed_order`, `hnsw.max_scan_tuples`, `hnsw.scan_mem_multiplier`,
  `ivfflat.max_probes`), `ef_search`/`probes`, over-fetch + re-rank, selective-filter exact-plan
  crossover, and the soft-deleted-row recall note (OD-7 / row 4922).
- **Tenant-scoped indexes & partitioning recipe** (row 4928) —
  `docs/guides/tenant-security.md#tenant-scoped-indexes-and-partitioning`.
- **Extension watch list** (§2, row 4936) — pgvectorscale, VectorChord / pgvecto.rs,
  pg_vectorsearch, pg_knowledge_graph: optional/not integrated, raw-SQL DDL escape hatch only.
- **Opclass cross-check** (row 4935, **shipped 2026-12-24**) — helper
  `src/tortoise_extended/indexes/_opclass.py` validates `dist_metric` against the indexed
  field's family (`VectorField` / halfvec `VectorField` via `vector_type`, `SparseVectorField`,
  `BitVectorField`) in `HNSWIndex`/`IVFFlatIndex.get_sql` after expression resolution
  (`IndexDefinitionError` naming field, field class, metric and allowed metrics).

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

**Decided 2026-12-24 (row 4924):** the boundary stays protocols-only — no in-core in-database
embedding/LLM helper implementations are planned; a recipe for implementing and calling
`BaseEmbeddingAdapter` / `BaseLLMAdapter` in application code lives in
`docs/guides/adapters.md#in-database-embedding-and-llm-adapters-recipe`.

---

## 4. Architectural Guidelines

1. Prefer composition (mixins + helpers + strategies) over deep inheritance hierarchies; follow
   the §Y model-mixin ordering rule.
2. Keep SQL generation explicit and inspectable — especially recursive CTEs.
3. Default to safe, shallow traversals (existing defaults are in §3.2; decided 2026-12-24 they
   stay unchanged — cap `max_depth` / `max_hops` at the call site).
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
| **P1** | Tenant-scoped helper (`TenantMixin` + `for_tenant()`) | **Shipped** — `tortoise_extended.models.TenantMixin` (row 4923) | Medium | High |
| **P1** | Document/chunk layer (`DocumentMixin`, `ChunkMixin`, `BaseDocument`, `BaseChunk`), parent-consistency and content-hash invalidation helpers | **Partially shipped** — models in `tortoise_extended.models` (rows 4925/4960) + consistency helpers `reparent_chunks` / `soft_delete_document` in `models/document.py` (rows 4926/4961); content-hash invalidation helpers still gated (row 4962) | High | High |
| **P2** | Cost/latency guards and opt-in observability hooks (`recall@k`, no-op callbacks) | **Shipped** — `tortoise_extended.guards` (row 4930) and `tortoise_extended.observability` (row 4931); supersede the §I.4 item 7 deferral | Medium | Medium |
| **P2** | Adapter protocols for advanced engines | **Shipped** — `adapters.py` | Medium | Future-proofing |
| **P2** | Multi-vector max-sim recipe/helper, edge-vector scoring, bounded diffusion helper | **Shipped** — `expressions/multivector.max_sim` + recipe (row 4932), `edge_vector_scores` (row 4966), `diffuse_scores` (row 4967); community detection stays parked | Medium–High | Medium |
| **P3** | Optional in-DB AI helpers (opt-in, niche) | **Not built — decided 2026-12-24:** protocols only (`BaseEmbeddingAdapter` / `BaseLLMAdapter`), recipe in `docs/guides/adapters.md` (row 4924) | High | Niche |
| **P3** | Opclass cross-check (`dist_metric` vs indexed field type) | **Shipped** — `tortoise_extended.indexes._opclass` hooked into `HNSWIndex` / `IVFFlatIndex.get_sql` (row 4935) | Low | Low |

Already deferred/parked elsewhere (do not re-file): benchmarks (§I.4 item 6), entity resolution /
community detection (item 10), contribution guide / public roadmap (item 11), HNSW knob picker
(item 12). Already shipped and documented: fusion utilities (`FUSION-UTILITIES`), index types,
`rebuild_derived()` / validation helpers.

---

## 6. What Not to Do

- Do **not** turn tortoise-extended into a full agent / orchestration framework.
- Do **not** make deep graph algorithms or exotic extensions required.
- Do **not** add `pg_search` / ParadeDB, Apache AGE, `pg_stat_statements`, `unaccent`,
  `fuzzystrmatch`, `auto_explain`, `pgvectorscale`, `VectorChord` / `pgvecto.rs` or
  `pg_vectorsearch` to `lifecycle.EXTENSIONS` or the Docker init scripts.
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
  `TenantMixin` (+ explicit `for_tenant()`), `DocumentMixin` / `ChunkMixin`,
  `BaseDocument` / `BaseChunk`,
  `PolymorphicRefMixin` + `ref_label` / `resolve_ref_model`, `Model`, `UserModel`.
  Explicit consistency helpers `reparent_chunks` / `soft_delete_document` live in
  `tortoise_extended.models.document` (not re-exported).
- **Query helpers (`from tortoise_extended import ...`)** — `RecursiveCTE`, `GraphTraversal`
  (ancestors, descendants, neighbors, has_cycle), pathfinding (`shortest_path`, `all_paths`,
  `find_cycles`), `GraphVectorSearch`, `Graph`, `HybridSearch`, `HybridRetriever` / `RetrieverHit`,
  fusion utilities (`reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank`,
  `ranking_from_hits`, `scores_from_hybrid_rows`), decay helpers (`decay_score`,
  `recency_score`), optional adapter protocols (`BaseGraphEngineAdapter`, `BaseBM25RankerAdapter`,
  `BaseRerankerAdapter`, `BaseEmbeddingAdapter`, `BaseLLMAdapter`), `distinct_on`, trigram
  filters/annotate builders, ltree filters/functions, `Digest` / `DigestHex` / `HMACDigest`,
  `bulk_insert`, `paginate`, `random_ordering`, `ensure_extensions` / `setup`.
- **Opt-in helpers (module imports)** — `edge_vector_scores`
  (`expressions.graph_vector_search`), `diffuse_scores` (`expressions.diffusion`), `max_sim`
  (`expressions.multivector`), `QueryBudget` / `validate_budget` / `apply_statement_timeout`
  (`guards`), `RetrievalEvent` / `set_retrieval_hook` / `get_retrieval_hook` /
  `emit_retrieval_event` / `recall_at_k` (`observability`).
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
  is decided and documented (OD-7 / row 4922, `docs/api/indexes.md#soft-deleted-rows-and-recall`).
- Hybrid retrieval layer: **shipped** — `HybridRetriever` composes hybrid, graph-vector and
  neighbor branches with fusion and an optional reranker hook.
- Memory primitives (temporal, provenance, decay), adapter protocols and the RLS / tenant
  security recipe: **shipped**; plus the 2026-12-24 docs recipes (tenant-scoped indexes &
  partitioning, filtered-ANN iterative scans, `unaccent` / `fuzzystrmatch`, `auto_explain`) and
  the extension watch list (§2).
- Shipped 2026-12-24: tenant helper (`TenantMixin` + `for_tenant()`, row 4923), cost/latency
  guards (`tortoise_extended.guards`, row 4930), opt-in observability hooks
  (`tortoise_extended.observability`, row 4931), document/chunk models (`DocumentMixin`,
  `ChunkMixin`, `BaseDocument`, `BaseChunk`, row 4925) and their consistency helpers
  (`reparent_chunks` / `soft_delete_document` in `models/document.py`, row 4926), the
  multi-vector `max_sim` helper + companion-table recipe (row 4932), edge-vector scoring
  (`edge_vector_scores`, row 4933) and the bounded diffusion helper (`diffuse_scores`, row
  4934), and the pgvector operator-class cross-check in `HNSWIndex` / `IVFFlatIndex.get_sql`
  (row 4935). Still gated (rule 8, `plan.md` §AF): content-hash invalidation helpers (row
  4927).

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

---

## 11. Adjacent Security Reference — `http-client` (`css_http_client`)

Analysis of the sibling repository <https://github.com/DCx7C5/http-client> (snapshot
2026-12-23). It is not a dependency of this package and no work item is derived from it; the
value is the security architecture — egress screening, construction-time redaction and pinned
TLS — as a reference for future HTTP-adjacent surfaces.

This is a **partial extract / snapshot** of a sophisticated Python HTTP client substrate (package name `css_http_client`, heavily intertwined with a larger `css_mcp` system). It is **not** a standalone, ready-to-use library. The public GitHub repo is minimal (2 commits, empty README, MIT license, no visible `pyproject.toml`/tests/CI in the root snapshot), but the code that is present is unusually high-quality, security-obsessed, and meticulously designed.

### 11.1 Project Overview & Completeness

- **Purpose**: Layered, async-first HTTP client with strong security boundaries (egress control / SSRF protection, credential redaction, pinned TLS), rate limiting, retry, multi-engine transport (aiohttp + httpx2/httpcore2 for H2), session management, payload codecs, observability hooks, and a verb-shaped `HttpClient` facade.
- **Structure**: Clean package layout under `src/css_http_client/` with focused subpackages (`auth`, `encoders`, `middlewares`, `observability`, `rate_limit`, `retry`, `security`, `session`, `transport`) + core modules (`client.py`, `config.py`, `exceptions.py`, `redact.py`, `request.py`, `response.py`, `stream.py`, etc.). Extensive internal `plan.md` files document decisions (D#), gates, and history.
- **Dependencies & portability**: Tightly coupled to non-present `css_mcp.core.*` modules (config, exceptions, logger, serialization, etc.). Imports assume a larger monorepo. Not independently installable or runnable from this repo alone.
- **Maturity signals**: Extremely detailed design rationale, enforcement gates, residual risk statements, and measured behavior (including CPython 3.14 notes). This is production-grade internal infrastructure code, not a hobby project.

**Verdict on completeness**: Incomplete as a public project. Strong internal engineering artifact that has been partially published.

### 11.2 Design & Architecture Quality

**Strengths (exceptionally high)**:

- **Clear layering and ownership**: Strict separation of concerns. Security primitives live in leaves (e.g., `security/screen.py` is stdlib-only and imports nothing from the rest of `http` to break cycles). Session owns the egress guard; transport adapters apply connect-time screening; redaction is applied at construction time in the exception layer.
- **DAG / acyclic imports**: Explicit effort to keep the intra-package graph acyclic (documented in module docstrings). `__init__.py` deliberately imports nothing to avoid cycles with logger/exceptions.
- **Immutable value types**: Heavy use of frozen `msgspec.Struct`s for policies, requests, screened sends, configs. Protocols (e.g., `BasePayload`) for extensibility without inheritance bloat.
- **Policy-driven security**: Security knobs are named, justified, and monotone (cannot widen security fields from session/call level). Examples:
  - Origin allowlist is required; empty = refuse-all.
  - Redirect policy defaults to forbidding scheme upgrade/downgrade and limits hops.
  - TLS relaxation requires a non-blank justification and is logged.
- **Concurrency model**: Explicit design around loops, daemon threads for sync bridge, locks, and free-threaded considerations (gates for shared registries).
- **Error taxonomy**: Rich, hierarchical, redacting exceptions (`BaseHttpError` and subtypes) that apply redaction at construction so `str`/`repr`/`to_dict` are safe by inheritance.
- **Documentation density**: Module and class docstrings are unusually precise about *why* decisions were made, residuals, measured behavior, and which gate owns which property. Plan files track open work vs shipped decisions.

**Weaknesses / risks**:

- Extremely high complexity and cognitive load. The volume of decision IDs, gate numbers, and residual notes makes onboarding or external contribution difficult.
- Tight coupling to the larger `css_mcp` ecosystem reduces reusability.
- Some design choices (e.g., IPv4-only source address binding by explicit ruling, specific refused IP classes) are opinionated and documented as user rulings rather than general best practice.
- Middleware seam is currently empty/reserved.

Overall architecture quality is **excellent** for a security-sensitive internal HTTP substrate—far above typical open-source HTTP clients in rigor.

### 11.3 Code Quality

**Strengths**:

- High consistency: naming, typing (modern Python: PEP 695 type aliases, `Self`, overrides, Protocols), immutability, and error handling.
- Defensive programming: extensive validation (`__post_init__`), refusal of ambiguous states, explicit handling of edge cases (IPv4-mapped IPv6 unmapping, mixed DNS answers, empty answers, credential-bearing redirects).
- Redaction and sanitization are first-class and applied early (construction-time rather than render-time only).
- Careful resource management (bounded queues for streaming, timeouts on close, daemon threads, session closure gates).
- Measured residual risks are stated rather than hidden (e.g., 6to4/NAT64 not decoded, free-prose secrets not redacted by key-name rules, certain `__cause__` paths after `raise ... from`).

**Weaknesses**:

- Very long files in places (`client.py` is large).
- Heavy reliance on internal conventions and plan documents; hard to understand in isolation.
- No visible tests, CI, or packaging metadata in the published repo (though plans reference extensive gate tests elsewhere in the monorepo).
- Some residual hazards remain intentionally (documented).

Code quality of the present modules is **very high**—professional, defensive, and well-reasoned.

### 11.4 Cybersecurity-Relevant Analysis

This is the strongest dimension of the project. The authors clearly treat SSRF, credential leakage, and TLS trust as primary concerns.

**Major positive controls**:

- **SSRF / egress control (D31)**:
  - Origin allowlist (normalized scheme/host/port) required at construction; empty = refuse everything.
  - Per-hop re-screening of redirects (engines forced to `allow_redirects=False` / equivalent).
  - Credential stripping on cross-origin hops.
  - Connect-time resolve-then-pin with whole-answer refusal on mixed or uniformly-refused results.
  - Explicit refused classes: loopback, link-local, unspecified, ULA (`fc00::/7`), CGNAT (`100.64.0.0/10`). `is_private` is deliberately avoided because it is incorrect for CGNAT and over-refuses other ranges.
  - IPv4-mapped IPv6 unmapped before classification.
  - Optional `allow_private_network` opt-in (disables the classes).
  - Wildcard allowlist support with warnings and continued private-network refusal.

- **Credential redaction (D30)**: Comprehensive key-token denylist + header allowlist (default-deny for headers). Applied at error construction so `str`/`repr`/`to_dict` and cause chains are redacted. URL userinfo stripping, special handling for URL-shaped keys and headers. Explicit residuals documented (free-prose secrets, certain traceback paths).

- **TLS trust (D32)**:
  - Pinned, process-wide reference context; per-transport copies to avoid mutation issues (ALPN etc.).
  - Environment variables (`SSL_CERT_FILE` / `SSL_CERT_DIR`) that conflict with configured anchors are refused.
  - `trust_env=False` constant (no ambient proxy/trust inheritance).
  - Insecure mode requires explicit non-blank justification + warning log; no public `verify=False` knobs.
  - Separate trust handling for proxy hops.

- **Other**:
  - No ad-hoc `ClientSession` / `AsyncClient` outside the controlled layer (AST gate planned).
  - Proxy config carefully sanitizes credentials in repr/errors.
  - Redirect hop limits and scheme-change controls.
  - Rate-limit and retry designed with concurrency safety in mind.

**Residual / open risks** (mostly acknowledged in plans):

- 6to4 and NAT64 embeddings of IPv4 are not decoded (can potentially bypass some class checks).
- Free-prose secrets in messages are not caught by key-name redaction.
- Certain `raise X from exc` paths can leave raw causes visible in formatted tracebacks (mitigated in `to_dict` and logs where controlled).
- DNS rebinding is addressed by resolve-then-pin + whole-answer refusal, but timing/race nuances exist in any pure-client approach.
- The published repo itself lacks the full test suite and surrounding monorepo guards, so the claimed gates are not verifiable from this snapshot alone.
- Complexity itself is a risk: subtle interactions between engines, guards, and redaction could hide bugs.

**Overall security posture**: Significantly stronger than typical HTTP client libraries (including many popular ones). The design actively prevents common failure modes (SSRF via redirects/DNS, credential leakage in logs/errors, environment-controlled trust/proxy, silent TLS relaxation). Residual risks are documented rather than ignored.

### 11.5 Summary Assessment

| Dimension              | Rating          | Notes |
|------------------------|-----------------|-------|
| Code quality           | Excellent      | Defensive, typed, consistent, well-commented |
| Design & architecture  | Excellent      | Layered, policy-driven, cycle-aware, immutable values |
| Cybersecurity          | Excellent (with residuals) | Strong SSRF, redaction, TLS controls; residuals stated |
| Completeness / usability as public project | Poor          | Partial extract, missing packaging, tests, docs, dependencies |
| Maintainability        | Good for insiders; hard for outsiders | Extreme documentation density helps but also overwhelms |

**Recommendation**: Treat this as high-quality internal reference architecture for a security-conscious HTTP substrate rather than a drop-in library. If the goal is public reuse, the extract needs packaging, a real README, dependency isolation or vendoring of the core pieces, and the accompanying test/gate suite. The security thinking (especially egress screening + construction-time redaction + pinned TLS) is worth studying and adapting.

The authors have invested heavily in making failure modes explicit and fail-closed. That is rare and valuable.

*This document consolidates architectural guidance for keeping tortoise-extended competitive and
maintainable as LLM harnesses, GraphRAG patterns, and agent memory systems evolve.*
