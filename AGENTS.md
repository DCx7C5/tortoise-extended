# AGENTS.md

Guidance for AI agents and developers working in the **tortoise-extended** repository.

## Project Overview

`tortoise-extended` extends [tortoise-orm](https://github.com/tortoise/tortoise-orm) with PostgreSQL
graph/vector capabilities. It requires **Python 3.14+** and is managed with **uv** (hatchling build
backend, `src/` layout).

What the package provides:

- **`VectorField`** — self-contained pgvector `vector` column (no `tortoise-embeddings` dependency); **`SparseVectorField`** (`sparsevec(N)`, 1-based `dict[int, float]`) and **`BitVectorField`** (`bit(N)`, `'0'`/`'1'` string)
- **`HNSWIndex` / `IVFFlatIndex` / `GiSTIndex` / `TrigramIndex`** — pgvector, ltree and pg_trgm index types; `HNSWIndex` / `IVFFlatIndex` cross-check `dist_metric` against each indexed field's family at DDL time (`indexes/_opclass.py`)
- **pgvector filters** — `__l1_distance`, `__l2_distance`, `__cosine_distance`, `__inner_product`; bit-only `__hamming_distance` / `__jaccard_distance` on `BitVectorField`
- **`RecursiveCTE` / `GraphTraversal` / pathfinding** — recursive CTE builders and graph helpers
  (explicit `node_key` join field; `PathNode` results with UUID `id`)
- **`Graph` / `GraphVectorSearch`** — model-class facade and single-query graph + vector compositor
- **Orphan cleanup & polymorphic refs** — `Edge.for_node` / `Edge.delete_for_node` /
  `NodeMixin.delete_edges()`, `PolymorphicRefMixin` + `ref_label` / `resolve_ref_model`
- **`HybridSearch`** — weighted vector + full-text search; soft-delete-aware, optional
  `namespace=` tenant scoping and typed parameterized general `filters` (model field name
  -> scalar equality / `None` IS NULL, or tuple/list / `"<field>__in"` for `__in`)
- **`HybridRetriever` / `RetrieverHit`** — one-call retrieval over `HybridSearch` +
  `GraphVectorSearch` + `GraphTraversal`, fused (RRF / weighted / custom), hydrated
  into typed `RetrieverHit` structs, with namespace scoping and general `filters`
  (forwarded to the hybrid branch and applied to the hydrated graph hits) and an
  optional reranker hook
- **Decay & recency scoring** (`expressions/decay.py`) — pure deterministic
  `decay_score` / `recency_score` exponential half-life helpers (root-exported)
- **Multi-vector, edge vectors, diffusion** — pure `max_sim` late-interaction scorer
  (`expressions/multivector.py`); `edge_vector_scores()` (`expressions/graph_vector_search.py`);
  bounded fixed-iteration `diffuse_scores()` (`expressions/diffusion.py`) — all imported from
  their modules, not root-exported
- **Cost guards & observability** — opt-in `QueryBudget` / `validate_budget` /
  `apply_statement_timeout` (`guards.py`) and `RetrievalEvent` / `set_retrieval_hook` /
  `get_retrieval_hook` / `emit_retrieval_event` / `recall_at_k` (`observability.py`); nothing in
  core calls them
- **Optional adapter protocols** (`adapters.py`) — public structural `typing.Protocol`
  contracts for specialized graph engines (`BaseGraphEngineAdapter`), BM25 / keyword
  rankers (`BaseBM25RankerAdapter`), external re-rankers (`BaseRerankerAdapter`, composes
  with the `HybridRetriever` reranker hook) and in-database embedding / LLM calls
  (`BaseEmbeddingAdapter`, `BaseLLMAdapter` — P3/niche, opt-in). Purely optional typing
  surface: no hard dependencies, never in `lifecycle.EXTENSIONS` or Docker init;
  `pg_search` / ParadeDB and Apache AGE stay optional/non-integrated
- **Model base classes** — root abstract `Model` (BigInt pk; every base inherits it),
  `UserModel`, `SoftDeleteModel` + `SoftDeleteQuerySet`, plain `NodeMixin` / `Node`
  (pk-free adjacency-list mixin + UUID7 identity), `Edge` / `HierarchyModel`,
  `CacheableModel`, plain `SampleMixin` / `SampleModel` (pk-free TimescaleDB stream
  mixin + BigInt identity), `UnifiedIdModel` (BigInt pk + UUID7 `uid` for cross-table
  refs), `UnifiedNode`, `SoftDeleteNode`, `TimeSeriesModel`; plain mixins
  `CachedFieldsMixin` / `VersionMixin` / `PolymorphicRefMixin` (with `ref_label` /
  `resolve_ref_model`) / `TenantMixin` (+ explicit `for_tenant()` helper; declares no
  fields), and field-only `TimestampMixin` / `TimestampEndMixin` /
  `TemporalMemoryMixin` (+ `supersede` helper) / `ProvenanceMixin` (+
  `ExtractionMetadata` TypedDict contract); `DocumentMixin` / `ChunkMixin` and abstract `BaseDocument` /
  `BaseChunk` (+ explicit `reparent_chunks` / `soft_delete_document` helpers in
  `models/document.py`, not re-exported from `tortoise_extended.models`) — all
  model primitives are imported from `tortoise_extended.models` only (not re-exported
  at the package root; `PolymorphicRefError` is a root exception)
- **`LTreeField` + ltree filters** — PostgreSQL `ltree` hierarchical column type
- **`pg_trgm`** — trigram similarity filters + annotate builders (`expressions/trigram_filters.py`,
  `expressions/trigram.py`) and `TrigramIndex` (`indexes/trigram_index.py`)
- **`CharField`** — validated `varchar` column (`tortoise_extended.fields.char`)
- **`CharEnumField`** — `TEXT`-backed enum column (`tortoise_extended.fields.char_enum`)
- **pgcrypto** — `Digest` / `DigestHex` / `HMACDigest` (`expressions/pgcrypto.py`), plus
  `PGPEncryptedField` — a `bytea` column for application-produced ciphertext
  (`fields/pgcrypto.py`)
- **COPY ingestion** — `Model.bulk_insert` (patch site 7): one asyncpg `COPY` per batch for any
  model, refusing relation-bearing models (a flat record would drop the value) and requiring
  explicit primary keys
- **TimescaleDB integration** — `HypertableManager` (hypertables, chunk ops, settings),
  `CompressionManager`, `RetentionPolicy`, `JobsManager` (background jobs),
  `ContinuousAggregateManager`, and migration operations (`CreateHypertable`,
  `CreateContinuousAggregate`)
- **Redis caching** (optional `redis` extra) — `RedisCache`, `CacheableModel`, `CachedQuerySet`,
  `@cached`, `@cached_method`, `@invalidate`
- **Cached fields** (optional `redis` extra) — `CachedField` (Postgres-authoritative, cache-aside) and
  `RedisPrimaryField` (Redis-first, write-through) wrap an inner scalar field and mirror its column;
  `CachedFieldsMixin` refreshes keys on `save`/`delete`; `cached_get`, `cached_set`,
  `cached_invalidate`, `prefetch_cached` are the explicit async surface (`fields/cached.py`,
  `fields/_cached_base.py`, `fields/_cache_codec.py`, `models/cached_mixin.py`).

The package **monkey-patches tortoise-orm at import time**. This is intentional and central to the
design — see `src/tortoise_extended/__init__.py` (`_apply_patches()`).

## Non-Negotiable Rules

1. **`import tortoise_extended` must happen BEFORE `Tortoise.init()`.** Importing the package
   registers `VectorField`, the index types, patches `get_filters_for_field`, and injects the
   pgvector asyncpg codec. Code that imports models before importing `tortoise_extended` will
   silently miss the patches. In library code: `import tortoise_extended  # noqa: F401 — apply patches`.
2. **Never depend on `tortoise-embeddings`.** It monkey-patches the same functions
   (`get_filters_for_field`, `MetaInfo.add_field`, `Tortoise.init`, `OperationGenerator.generate`,
   `MigrationWriter._format_operation`). Only one monkey-patch can win per function. `VectorField`
   is intentionally self-contained (232 lines, `fields/vector.py`) to avoid the conflict.
3. **Never use raw SQL for CRUD.** Extensions build on the Tortoise QuerySet API. Raw SQL is
   reserved for what Tortoise cannot express: recursive CTEs, `DISTINCT ON`, `UNION` subqueries,
   `ts_rank_cd` ranking, and `ARRAY[]` literals (see `expressions/`).
4. **Keep monkey-patches idempotent.** Every patch checks `hasattr(...)` or a
   `_tortoise_extended_patched` flag before applying. New patches must follow the same pattern and
   must also patch `tortoise.models` local references when patching `tortoise.filters`.
5. **All DB operations must be async.** Tortoise ORM is async-only. Never add sync wrappers.


## Session & Todo discipline (todowrite)

Every multi-step session starts with `todowrite`. The list IS the plan — keep it current in real time.

**Session reference (canonical todo list).** The shared work list is reached through the
`css_todo_*` MCP tools — `todo_owner`, `todo_list`, `todo_get`, `todo_claim`, `todo_complete`,
`todo_add`, `todo_add_many`, `todo_set_status`, `todo_cancel`, `todo_reset`. They resolve the
owning session themselves; never hardcode a `session_id`.

```text
todo_owner()                      # which session's list is canonical
todo_list(status="pending")       # everything still open, position order
todo_get([2964, 2977])            # full text of specific rows
```

- **Never query the database directly for reads.** Measured 2026-11-23: the `session` table has
  **no row for any chat after 2026-09-24** (this project has 102 session rows, all dated
  ≤ 2026-09-04), and **1266** `todo` rows reference a `session_id` that is absent from
  `session`. So the old
  `JOIN session s ON t.session_id = s.id WHERE s.project_id = 'fe11928e…'` query returns
  **zero rows while the list is full**. The tools are the source of truth; the join is not.
- `sqlite3` is only for the gaps the tools do not cover: deleting a row, VACUUM/backup/repair,
  or a pre-boot bootstrap when the MCP server is unreachable. Never rewrite the whole list.
- The owning session claims/completes items; statuses live in `todo` keyed by
  `(session_id, position)`.
- A new chat mirrors every **non-completed** row into its own session via `todowrite` (same
  `content` + `priority`, status `pending`, in `position` order) and keeps them in sync —
  completed/claimed status is recorded against the owning session.
- **One `in_progress` at a time.** Exactly one item `in_progress`; the rest `pending` /
  `completed` / `cancelled`.
- **Claim → work → complete.** Mark a TODO `in_progress` before starting it; mark `completed` ONLY after the work is actually done AND verified (lint/type/test pass). Never complete on intent.
- **One TODO per finding.** Every error and warning deserves its own TODO — never fold multiple diagnostics into a single "cleanup" TODO, never one TODO per file. If findings share a root cause, say so in the descriptions; they still get separate TODOs.
- **Analyze existing TODOs before creating/updating.** Before adding a TODO, check the current list: if one already covers the work, update it; if not, create one. Never duplicate.
- **Todo-first dispatch.** Every `task()` / `bgagent_task()` dispatch MUST have a TODO. No TODO → create one first.

### 1.1 New chat thread — bootstrap (mandatory first step)

Every new chat thread continues the shared work list — never starts a fresh one. First action of the session:

1. **Read the canonical list through the tools.** Call `todo_owner()`, then `todo_list()` —
   do **not** run a `sqlite3` join (see §1: it returns nothing because no `session` row exists
   for a current chat). Mirror every **non-completed** row into this chat via `todowrite` (same
   `content` + `priority`, status `pending`, `position` order). Completed rows stay in the
   owning session as history.
2. **If `todo_owner()` reports no owner** (list drained, or the owning session is gone), start a
   fresh list and say so explicitly. Never invent a `session` row to make the old join work.
3. **Keep this chat's list in sync.** Claim and complete through the `css_todo_*` tools so the
   durable record stays accurate; this chat's copy is a mirror — never let it drift.

## 2. Error & Warning → TODO protocol (always)

1. **Always check diagnostics** — the merge gate is the CLI in [Verification Gate](#verification-gate-cli--pycharm-ide): `uv run ruff format --check src tests` + `uv run ruff check src tests` + `uv run basedpyright` (0 errors) + `uv run pytest`. When the PyCharm MCP server is connected, `pycharm_get_file_problems` (IDE/type diagnostics) and `pycharm_lint_files` (ruff) are the preferred *per-file* check and an additional signal — never a replacement for the CLI gate. If the PyCharm tools are unavailable in a session, run the CLI gate; never skip verification because the IDE tool is missing.
2. **Analyze findings by root cause** — group errors/warnings by concern, not by file; then create ONE TODO PER FINDING (§1).
3. **Typing is first-class — read into it.** Read basedpyright/pyright output thoroughly. Typing warnings AND errors are especially important: they reveal real contract breaks, not noise. Every `report*` diagnostic deserves a TODO.
4. **Update if necessary** — after fixes, re-run diagnostics; anything still failing gets a TODO created or updated.

### 2.1 PyCharm MCP tools — when to use each

All `pycharm_*` tools are read-only inspection or IDE actions — when the PyCharm MCP server is connected, prefer them over shelling out to `git`/`grep`/file reads. Lint and type checking are the exception: the gate is the CLI (see [Verification Gate](#verification-gate-cli--pycharm-ide)).

**Diagnostics gate (mandatory before completing any implementation TODO):**
- `pycharm_get_file_problems(file)` — full IDE/type diagnostics for ONE file (basedpyright `report*`, syntax, inspections). Returns per-problem severity + description + location. Use after editing a file to get its complete problem list.
- `pycharm_lint_files(files=[...], min_severity="warning")` — batch lint of multiple project-relative files via IntelliJ inspections (ruff is wired in). `min_severity` accepts `warning` or `error` (default `warning`); only analyzes files inside the project; entries may carry `timedOut: true` or `notAnalyzedReason`.

**Search & symbol tracking (instead of `grep`/`glob` in bash):**
- `pycharm_search_text(query)` — fast text search with match coordinates. Use for plain-occurrence search.
- `pycharm_search_regex(pattern)` — regex search with match coordinates. Use for pattern-based search.
- `pycharm_search_symbol(fragment)` — **the symbol tracker**: semantic lookup of identifiers by name fragment across the project. Use to locate a class/function/variable before touching its callers.
- `pycharm_search_file(glob)` — match file paths using glob syntax.
- `pycharm_get_symbol_info(fqn)` — symbol declaration, semantics, signature. Use to understand a symbol before modifying it.
- `pycharm_analyze_calls(fqn, kind=INCOMING_CALLS|OUTGOING_CALLS)` — callers of / calls from a symbol. Use for refactor-impact and dependency analysis.

**File & directory reading (instead of Read/Glob):**
- `pycharm_read_file(file, max_lines_count=2000, max 5000)` — numbered lines (1-indexed).
- `pycharm_list_directory_tree(dir)` — directory/project tree.
- `pycharm_get_all_open_file_paths()` — current open editors.
- `pycharm_open_file_in_editor(file)` — open a file in the IDE.

**Mutation (IDE-native, minimal diffs):**
- `pycharm_apply_patch(operations=[add|update|remove])` — precise patch edits.
- `pycharm_reformat_file(files=[...])` — apply project formatting rules to files.
- `pycharm_create_new_file(path, content)` — generate new files.
- `pycharm_rename_refactoring(...)` — rename refactoring with usage updates.

**Project, VCS & terminal:**
- `pycharm_build_project()` — compile project/files; returns compilation errors and warnings.
- `pycharm_get_run_configurations()` / `pycharm_execute_run_configuration(name)` — list/run run configurations.
- `pycharm_get_project_modules()` / `pycharm_get_project_dependencies()` — project module/dependency info.
- `pycharm_git_status(...)` — per-repository status with staged/unstaged counts and untracked. Use instead of `git status`.
- `pycharm_get_repositories()` — list git roots in the project.
- `pycharm_execute_terminal_command(...)` — run terminal commands inside the IDE environment.

##  Commands

```bash
uv sync                            # install/lock from pyproject.toml
uv add <pkg>                       # add dependency (pyproject + lock)
uv run pytest                      # full suite — real Postgres test DBs (see §7)
uv run --env-file .env --extra redis pytest   # + live Redis cache tests (AUTH, see §7)
uv run pytest tests/test_x.py -k name

```

Always run the CLI gate below; when the PyCharm MCP server is connected, also run
`pycharm_get_file_problems` and `pycharm_lint_files` on every changed file.


## Repository Layout

```
src/tortoise_extended/
├── __init__.py              # Public API + monkey-patch application (_apply_patches)
├── _endpoint.py             # UUID endpoint-field guard (is_uuid_field, has_uuid_endpoints)
├── _quote.py                # shared SQL identifier/literal quoting (timescale + migrations)
├── _types.py                # concrete type aliases + duck-typed protocols
├── adapters.py              # optional structural Protocols (graph engine, BM25 ranker, reranker, embedding/LLM)
├── bulk.py                  # bulk_insert — asyncpg COPY ingestion for any model (patch site 7)
├── exceptions.py            # exception hierarchy (VectorFieldError, GraphTraversalError, ...)
├── guards.py                # opt-in QueryBudget / validate_budget + apply_statement_timeout
├── observability.py         # opt-in retrieval hooks (RetrievalEvent, ContextVar hook, recall_at_k)
├── lifecycle.py             # ensure_extensions / setup — extension, schema and hypertable fan-out
├── pagination.py            # QuerySet.paginate + PageInfo (offset pagination with page metadata)
├── queryset.py              # QuerySet.random + random_ordering (ORDER BY RANDOM())
├── py.typed                 # PEP 561 typed-package marker
├── models/
│   ├── base.py                # Model (BigInt pk)
│   ├── user.py                # UserModel (Django-style email/password auth)
│   ├── mixins.py              # TimestampMixin / TimestampEndMixin (created_at/updated_at)
│   ├── soft_delete.py         # SoftDeleteModel + SoftDeleteQuerySet
│   ├── soft_delete_node.py    # SoftDeleteNode + SoftDeleteNodeQuerySet (subtree soft delete)
│   ├── node.py                # plain NodeMixin + Node (adjacency-list, UUID7 identity) + slotted NodeTree
│   ├── graph_edge.py          # Edge (typed/weighted edges, UUID4 pks)
│   ├── polymorphic.py         # PolymorphicRefMixin + ref_label / resolve_ref_model (cross-table refs)
│   ├── hierarchy_model.py     # HierarchyModel (ltree-path hierarchy)
│   ├── cacheable_model.py     # CacheableModel (model-level Redis caching)
│   ├── cached_mixin.py        # CachedFieldsMixin (write-through/delete for cached fields)
│   ├── sample.py              # SampleMixin + SampleModel (TimescaleDB multi-stream, pk-free mixin, BigInt identity)
│   ├── unified.py             # UnifiedIdModel (BigInt pk + UUID7 uid)
│   ├── versioned.py           # VersionMixin (optimistic locking: version + guarded save)
│   ├── temporal.py            # TemporalMemoryMixin + supersede (bi-temporal validity, no hard DELETE)
│   ├── provenance.py          # ProvenanceMixin + ExtractionMetadata (source/confidence/extraction_metadata)
│   ├── tenant.py              # TenantMixin (plain mixin, no fields; explicit for_tenant() helper; no implicit filtering)
│   ├── document.py            # DocumentMixin / ChunkMixin + abstract BaseDocument / BaseChunk; reparent_chunks / soft_delete_document
│   ├── unified_node.py        # UnifiedNode (UnifiedIdModel + NodeMixin, integer parent_id)
│   └── time_series.py         # TimeSeriesModel (time-series base, subclass of SampleModel)
├── fields/
│   ├── char.py            # CharField (validated varchar column)
│   ├── char_enum.py       # CharEnumField (TEXT-backed enum column)
│   ├── cached.py          # CachedField / RedisPrimaryField + cached_get/set/invalidate, prefetch
│   ├── _cached_base.py    # _CachedFieldBase (wraps an inner field, mirrors its column contract)
│   ├── _cache_codec.py    # CacheCodec (tagged JSON envelope for cached values)
│   ├── vector.py          # VectorField (pgvector vector type, 3 input formats)
│   ├── sparse_vector.py   # SparseVectorField (pgvector sparsevec(N), 1-based dict)
│   ├── bit_vector.py      # BitVectorField (PostgreSQL bit(N), '0'/'1' string)
│   ├── ltree.py           # LTreeField (PostgreSQL ltree type)
│   ├── ipv4.py            # IPv4Field (PostgreSQL inet type, IPv4 validation)
│   ├── inet.py            # InetField (PostgreSQL inet type, v4 + v6 host addresses)
│   ├── macaddr.py         # MacAddrField / MacAddr8Field (PostgreSQL macaddr / macaddr8)
│   ├── citext.py          # CitextField (PostgreSQL citext, case-insensitive text)
│   ├── path.py            # PathField (text path column, pathlib.Path support)
│   ├── pgcrypto.py        # PGPEncryptedField (bytea ciphertext, not indexable)
│   ├── url.py             # URLField (validated URL column)
│   └── uuid.py            # UUID4Field / UUID7Field (auto-generating UUID columns)
├── indexes/
│   ├── hnsw_index.py        # HNSWIndex, IVFFlatIndex (pgvector index DDL)
│   ├── ltree_index.py       # GiSTIndex
│   ├── trigram_index.py     # TrigramIndex (pg_trgm gin/gist index DDL)
│   ├── _opclass.py          # dist_metric vs indexed field family (vector/halfvec/sparsevec/bit)
│   └── _dialect.py          # shared PostgreSQL-dialect guard for index DDL
├── expressions/
│   ├── recursive_cte.py     # RecursiveCTE builder
│   ├── graph_filters.py     # L2/Cosine/InnerProduct/Hamming/Jaccard distance operators
│   ├── graph_traversal.py   # GraphTraversal (ancestors / descendants / neighbors)
│   ├── graph.py             # Graph — model-class facade over traversal, pathfinding, vector search
│   ├── graph_vector_search.py  # GraphVectorSearch (graph + vector compositor) + edge_vector_scores
│   ├── diffusion.py         # diffuse_scores — bounded fixed-iteration score diffusion (recursive CTE)
│   ├── pathfinding.py       # shortest_path, all_paths, find_cycles
│   ├── hybrid_search.py     # HybridSearch (vector + FTS weighted scoring + general filters)
│   ├── hybrid_retriever.py  # HybridRetriever (hybrid + graph retrieval, fusion, hydration)
│   ├── decay.py             # decay_score / recency_score exponential half-life helpers
│   ├── multivector.py       # max_sim — pure late-interaction (multi-vector) scorer, stdlib only
│   ├── _node_key.py         # node join-key resolution (node_key_column)
│   ├── fusion.py            # rank/score fusion + MMR diversity re-ranking
│   ├── distinct_on.py       # PostgreSQL DISTINCT ON as hydrated models
│   ├── ltree_filters.py     # ltree query operators
│   ├── ltree_functions.py   # nlevel/subltree/subpath/lca/ltree2text/text2ltree builders
│   ├── pgcrypto.py          # digest/hmac SQL wrappers
│   ├── trigram.py           # similarity/word_similarity/strict_word_similarity/show_trgm builders
│   ├── trigram_filters.py   # pg_trgm similarity operators + filter map for text columns
│   ├── windows.py           # row_number / rank / dense_rank / ntile + windowed aggregates
│   ├── _soft_delete.py      # soft-delete column detection (soft_delete_column)
│   └── _edge_filter.py      # shared edge-type filter (et_clause) + live-row predicate/namespace helpers
├── migrations/
│   └── operations.py        # CreateHypertable, CreateContinuousAggregate
├── cache/
│   ├── base.py              # CacheBackend, CacheKey, CacheNamespace, serializers
│   ├── redis.py             # RedisCache, RedisCacheBackend
│   ├── queryset.py          # CachedQuerySet
│   ├── decorators.py        # cached, cached_method, invalidate
│   └── _coerce.py           # cache-coercion helpers for CacheableModel
├── timescale/
│   ├── hypertable.py        # HypertableManager
│   ├── stream.py            # TimeBucketRow + stream helpers (COPY ingestion, rollups)
│   ├── continuous_aggregate.py  # ContinuousAggregateManager
│   ├── compression.py       # CompressionManager
│   ├── jobs.py              # JobsManager + JobInfo (scheduler jobs)
│   └── retention.py         # RetentionPolicy
└── stubs/tortoise-stubs/     # local typing overlay for tortoise-orm (see Type Checking)

tests/                       # pytest suite — one module per feature area
docker/                      # PostgreSQL 18 + pgvector + TimescaleDB, Redis
docs/                        # user documentation (getting-started, architecture, api, guides, docker)
```

> **Note:** The `src/` tree above is authoritative and README is kept in
> sync with it. When editing docs, align them with the actual modules.

## Code Conventions

- **Python 3.14+ only.** Use modern syntax: `str | None`, `list[dict[str, Any]]`, `tuple[int, ...]`,
  `type` unions.
- **Async-first.** All DB-facing APIs are `async def`. Tests use `pytest.mark.asyncio` or rely on
  `asyncio_mode = "auto"` for bare `async def test_*`.
- **Type-annotate public APIs.** Public functions and methods have full type hints.
- **Module docstrings** use reST style with `Usage::` examples (see `graph_traversal.py`).
- **Public re-exports live in `__init__.py`** (and subpackage `__init__.py` files); implementations
  stay in their own module. Keep `__all__` in sync.
- **Ruff clean and formatted.** `ruff check src tests` and `ruff format --check src tests`
  must pass (RUF002 is the only ignored rule). The formatter runs on its **defaults** — never add
  a `[tool.ruff.format]` block, `[tool.ruff*]` is user-owned (§6/§8). One consequence of the
  defaults under `target-version = "py314"`: redundant parentheses are removed from
  multi-type handlers, so `except (A, B):` becomes the PEP 758 form `except A, B:` — that is
  expected output, not a syntax error, and re-adding the parentheses fails the format check.
- **Test sections** use `# ---` separator comments grouping `Test*` classes.

## Type Checking (basedpyright)

- **Zero errors is the gate.** `uv run basedpyright` must pass with **0 errors**
  (`[tool.basedpyright]` in `pyproject.toml` — the single config file — sets strict mode,
  `pythonVersion 3.14`, `stubPath src/tortoise_extended/stubs`).
  Remaining warnings are tracked as todos and cleaned in batches — never introduce new warnings.
- **`Any` policy:** `Any` is **banned** in runtime code, along with `object` and
  aliases of them. The former `LibraryAny` alias is removed (`e58662e`). Runtime annotations use
  concrete unions, recursive unions, or `TypedDict`s only; `cast()` to concrete types is allowed
  and encouraged at boundary sites where upstream signatures are `Any`-typed. Banned: bare `Any`,
  `# type: ignore` comments, `_typeshed.Incomplete`, bare `return wrapper` in decorators, and
  assigning attributes on function wrappers (use `setattr`).
- **Local `stubs` overlay** (`src/tortoise_extended/stubs/tortoise-stubs/`) **replaces** the
  runtime analysis — `# pyright: partial` does NOT merge runtime typing back in. It also replaced
  the `tortoise-orm-stubs` dependency, which was removed after the overlay was proven to shadow it
  completely (the gate is byte-identical with that package uninstalled). Stubs must be
  self-sufficient and mirror the runtime API surface exactly
  (e.g. `Model._meta`, `Model.pk`, classmethods returning `QuerySet[Self]` / `QuerySetSingle[Self]`).
  `# pyright: reportExplicitAny=false` is permitted at the top of stub files.
- **Migrations are CLI-checked.** An earlier `**/migrations` exclude silently hid
  `src/tortoise_extended/migrations/` errors from the CLI (PyCharm IDE lint saw them). The exclude
  entry was removed from `[tool.basedpyright]`; keep it out — never re-add a migrations exclusion.

## Verification Gate (CLI + PyCharm IDE)

PyCharm MCP tools are **available and expected** for verification — read-only inspection
(`pycharm_read_file`, `pycharm_search_*`, `pycharm_git_status`, `pycharm_list_*`, ...) plus the
two linter tools: `pycharm_get_file_problems` and `pycharm_lint_files`.

**After EVERY code change** (implementation or review fixes), before reporting work done, run in
order:

1. `uv run ruff format --check src tests` — clean (formatter defaults; no `[tool.ruff.format]` block)
2. `uv run ruff check src tests` — clean
3. `uv run basedpyright` — 0 errors (pass `src/tortoise_extended/migrations/` explicitly if touched)
4. `uv run pytest tests/ -q` — full suite green, exactly 1 skip (`test_all.py` aggregator). Record the observed pass count when you run it; never copy a stale number into docs.
5. **`pycharm_lint_files`** on all changed files (min severity: error)
6. **`pycharm_get_file_problems`** on all changed files — resolve any remaining IDE-reported issues

**Config — one file.** `[tool.basedpyright]` in `pyproject.toml` is the only type-check
config (a root `pyrightconfig.json` was merged in and deleted on 2026-11-22). A root
`pyrightconfig.json` would take precedence over this block and is **not** merged with it, so
never re-add one. `include` is `["src"]`, so `tests/` is intentionally NOT strict-type-gated.
The strict type gate proves the shipped library is type-clean;
**pytest is the behavioral truth** (it runs
every test, including live-Postgres integration). The IDE lint surface on tests decomposes into:

- **SQL-dialect artifacts** — `Unable to resolve table 'x'` / `'(' or USING expected` inside
  SQL string literals. PyCharm parses SQL strings with its own dialect and cannot see tables that
  test fixtures create at runtime. These are false positives; the CLI is clean and pytest runs the
  exact same queries successfully. Ignore them.
- **Typing warnings from test doubles** — fake schema generators / models intentionally diverge
  from strict base signatures (`BaseSchemaGenerator`, `type[Model]`), and protected members
  (`_meta`, `_apply_patches`, `_pgvector_codec_init`) are deliberately touched to verify
  monkey-patching. Expected harness looseness, not bugs.
- **Stub-gap warnings** — e.g. `Unresolved attribute reference 'name' for class 'Model'`,
  `Field[...] doesn't define '__repr__'`. Real limitations of the tortoise stubs; not actionable
  per-test. Fixed once, if ever, in the stubs overlay.

Rule of thumb: **new code must not add warnings to `src/`** (the gated surface); a new warning in
`tests/` is only worth a TODO if it points at a real contract break (e.g. a feature test asserting
something the code can't type-express), not for SQL-dialect or test-double noise.

IDE lint uses PyCharm's basedpyright with the IDE SQL dialect, so it catches what the CLI misses.
Known false positive: SQL syntax errors reported inside `timescale/` and test files are IDE dialect
artifacts — ignore when CLI is clean.

## Task Tracking (opencode.db)

Todos live in the **default opencode SQLite database**, but they are **read and written through
the `css_todo_*` MCP tools**, not by querying the table (see §1 for why the join is broken):

- **DB path:** `/home/daen/.local/share/opencode/opencode.db`
- **Project row:** `fe11928eaae08e83eec30af1464e8adb752eb2da` (worktree
  `/home/daen/Projects/python-development/tortoise-extended`)
- **Do NOT use** the plan-dev DB at `Projects/skill-development/.css/plan/plan.db` for this repo.

`todo` schema: `session_id, content, status, priority, position, time_created, time_updated`
(composite PK `(session_id, position)`; `time_*` are epoch milliseconds).

Read todos for this project — **through the tools**:

```text
todo_owner()                    # resolves the owning session for you
todo_list(status="pending")     # open rows in position order
todo_get([2964, 2977])          # full text of specific rows
```

**Do not use this query.** It is retained only to document the trap:

```bash
# BROKEN as of 2026-11-23 — returns zero rows even though the list is full, because
# no `session` row exists for any chat after 2026-09-24.
sqlite3 -readonly ~/.local/share/opencode/opencode.db -separator " || " \
  "SELECT t.status, t.priority, t.content FROM todo t
   JOIN session s ON t.session_id = s.id
   WHERE s.project_id = 'fe11928eaae08e83eec30af1464e8adb752eb2da'
     AND t.status != 'completed'
   ORDER BY t.time_created;"
```

`sqlite3` is reserved for the gaps: deleting a row, VACUUM/backup/repair, and a pre-boot
bootstrap when the MCP server is unreachable. Never rewrite the whole list with it.

- The in-session `todowrite()` list mirrors this DB; status transitions (pending/in_progress/completed)
  must be written back to `opencode.db` so the durable record stays accurate.
- New todos are inserted into the current session's `session_id` (one row per concern; keep
  `position` unique within that session).

## Testing

- `tests/` mirrors feature areas: `test_vector_field.py`, `test_hnsw_index.py`, `test_ltree_field.py`,
  `test_graph.py`, `test_graph_traversal_struct.py`, `test_graph_integration.py`, `test_hybrid_search.py`,
  `test_recursive_cte.py`, `test_hypertable.py`, `test_cache.py`, `test_migration_operations.py`, ...
- Tests are organized into `Test*` classes per concern.
- Target: **zero warnings** — `filterwarnings = ["error"]` is set, so any warning fails the run.
  Do not add tests that emit deprecation/async warnings.
- **PostgreSQL-only — there is no SQLite harness.** The package targets PostgreSQL, and the
  suite exercises that backend rather than a portable subset. A database-backed module resolves
  its DSN through `tests/_pg_env.py` — `database_url()` returns `TORTOISE_TEST_DB` or the
  dev-container default `postgres://postgres:postgres@localhost:5434/tortoise_test` — drops its
  tables at the module boundary and `TRUNCATE`s between tests, and guards itself with a
  module-level `_PG_SKIP_REASON = pg_skip_reason()` used as
  `pytest.mark.skipif(_PG_SKIP_REASON is not None, reason=_PG_SKIP_REASON or "")`, so the pure
  unit tests still run on a machine without Docker. The probe dials the host/port *parsed from
  the DSN* rather than a hardcoded `localhost:5434`, and the skip reason names the address
  actually tried — point `TORTOISE_TEST_DB` at another stack and both the connection and the
  diagnostic follow it. Do **not** reintroduce a per-module `_pg_available()` copy. Anything that
  only works on SQLite is **deleted, never skipped**. `test_pg_integration.py` and the
  `*_integration.py` modules require the Docker database.
- **Live Redis tests are AUTH-gated.** `redis-ext` requires `REDIS_PASSWORD` (`protected-mode`
  is not disabled and unauthenticated commands are refused), so `test_cache_live.py`,
  `test_cacheable_live.py`, `test_cached_field_live.py` and the G24 smoke test skip when the
  variable is absent — run `uv run --env-file .env --extra redis pytest` to include them. The
  probe in `tests/_redis_env.py` authenticates and pings instead of only opening a socket, and
  percent-encodes the password before it goes in a URL; it also honours `REDIS_HOST` /
  `REDIS_PORT` for a throwaway container.

## Docker

```bash
docker compose -f docker-compose.dev.yml up -d       # start postgres-ext + redis-ext
docker compose -f docker-compose.dev.yml logs -f postgres-ext
docker compose -f docker-compose.dev.yml down        # stop
```

| Service       | Image / Build                                   | Host port | Purpose            |
|---------------|-------------------------------------------------|-----------|--------------------|
| `postgres-ext`| `docker/postgres-ext/Dockerfile` (PG 18, pgvector 0.8.6, TimescaleDB) | `127.0.0.1:5434` | Graph/vector DB |
| `redis-ext`   | `docker/redis-ext/Dockerfile` (Redis 7-alpine, digest-pinned, **mandatory AUTH**) | `127.0.0.1:6381` | Cache backend      |

- Init scripts run from `docker/postgres-ext/scripts/` on first start:
  `00-extensions.sql` (creates `pgcrypto`, `vector`, `ltree`, `timescaledb`, `pg_trgm`, `citext`,
  `uuid-ossp`). `01-create-roles.sql` / `02-create-databases.sql` are generated by the entrypoint
  when `DB_USER_N` / `DB_NAME_N` groups are set.
- The Postgres base image is **digest-pinned** (`postgres:18@sha256:...`); pgvector and TimescaleDB
  are **commit-pinned** via ARG. Bump version + pin together, deliberately, when upgrading.
- `docker-compose.dev.yml` uses `env_file: .env` — the `.env` file must exist locally with
  `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB`; `POSTGRES_PASSWORD` and `REDIS_PASSWORD`
  are both **mandatory** (compose interpolates them with `${…:?}`, so an unset or empty value
  fails the stack rather than inheriting a committed `postgres/postgres` login; the Redis
  entrypoint also refuses to start without its secret — an unauthenticated Redis accepts
  `CONFIG SET dir` + `SAVE`, i.e. arbitrary file writes).
- Postgres listens on the host only at `127.0.0.1:5434` (never exposed publicly).

## Dependencies

- `tortoise-orm>=1.1.7,<1.2` — with the `[asyncpg]` extra (the ORM being extended)
- `msgspec>=0.21.0` — fast serialization
- `pypika-tortoise>=0.6.5,<0.7` — query builder used by expressions
- `argon2-cffi>=25.1.0` — argon2id password hashing for `UserModel` (the only auth runtime dep)
- `pglast>=8.9,<9` — PostgreSQL's own grammar (C extension) used to validate continuous-aggregate
  queries in `timescale/continuous_aggregate.py`; replaces the previous regex shape check
- optional: `redis[hiredis]>=7.0.0` (the `redis` extra)
- dev: `pytest>=9.0.3`, `pytest-asyncio>=1.4.0`, `coverage>=7.15.2`, `ruff>=0.15.0,<0.16`, `basedpyright>=1.39.9`

**Never add a dependency by hand.** Use `uv add <pkg>` so both `pyproject.toml` and `uv.lock`
stay in sync. `uv.lock` is not git-ignored; keep it in sync and commit it with any
`pyproject.toml` change (`[tool.uv] package = true` is set).

## Documentation

User-facing docs live in `docs/` and must stay in sync with code:

- `docs/getting-started/` — installation, quickstart, configuration
- `docs/architecture/` — overview, schema, vector search, graph traversal, design decisions
- `docs/api/` — API reference
- `docs/guides/` — migration, performance, troubleshooting
- `docs/docker/` — docker setup and configuration

When changing public API, update the relevant `docs/api/*.md` and the module docstring in the same
change.

### Sub-agent audit report contract (read-only auditors)

- An auditor MUST terminate by emitting its complete written findings as a single **non-tool**
  final message. A final message consisting only of tool calls is a FAILURE.
- If an auditor returns only tool calls (no report), do NOT loop re-dispatch it. Extract its
  reads/conclusions from the session or re-dispatch once with an explicit
  "write the full severity-rated report now" close, then move on.
- Never trust an audit report's severity blindly: re-verify CRITICAL/HIGH claims against the
  source before acting (see §Thinking Efficiency).
