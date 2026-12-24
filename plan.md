# tortoise-extended — Roadmap & Design Notes

> Internal planning document. "Belongs here" = fills a gap in Tortoise ORM
> 1.1.7 that tortoise-extended can supply within its PostgreSQL
> graph/vector/timescale/redis scope. Statuses: `todo` / `design` / `wip` /
> `done`.

## A. Roadmap — Tortoise gaps we can fill

### Tier 1 — model primitives (low risk, no new deps) — `done`
> **Status (2026-08-13):** items 1–3 shipped in `6a308d9` (BaseModel,
> TimestampMixin, BaseSoftDeleteModel + SoftDeleteQuerySet).
>
> **Reconciled (2026-11-22):** `UnifiedIdModel` is **`done`** — shipped at
> `models/unified.py` (BigInt pk + `uid = UUID7Field(unique=True)`), exported
> from `models/__init__.py` and the top-level `__all__`
> (`src/tortoise_extended/__init__.py`), and guarded by
> `tests/test_unified_id_model.py::test_exports`.
1. **Base-model family** (user picks per model, nothing forced):
   - **`BaseModel`** — abstract, `id = BigIntField(primary_key=True)` only.
     Default for internal-only tables (JOIN-fast ints, no extra index).
     (Tortoise auto-creates `id = IntField(primary_key=True)` when no pk is
     declared — manual declaration is only needed for a non-default pk
     type, which is exactly what BigInt pk requires.)
   - **`UnifiedIdModel(BaseModel)`** — adds
     `uid = UUID7Field(unique=True)`. For models that
     participate in cross-table refs, external lookups, cache keys, or
     polymorphic refs. *`done` — shipped and public.*
   - Rationale: forcing `uid` on *every* model is an anti-pattern (extra
     unique-index write on every insert; two-ID confusion on tables that
     never need cross-table refs). Choice = full accessibility.
2. **`TimestampMixin`** — `created_at`/`updated_at` (`DatetimeField`,
   `use_tz=True`, `auto_now_add`/`auto_now`). Tortoise only shows this as a
   docs example, never ships it. Stackable with any base above.
3. **`BaseSoftDeleteModel` + `SoftDeleteQuerySet`** — `deleted_at` column,
   manager auto-filters `deleted_at IS NULL`, helpers `.with_deleted()`,
   `.only_deleted()`, async `.restore()`. Verified: no soft-delete in
   Tortoise core.

### Tier 2 — PostgreSQL index/field gaps — `todo`
4. **`PartialIndex(fields, where=Q(...))`** and **`ExpressionIndex(expr)`** —
   `Meta.indexes` has no partial/expression support; `indexes/` already
   extends index DDL (HNSW/GiST) so this slots in naturally. DDL e.g.
   `CREATE INDEX ... ON t (col) WHERE active` / `(LOWER(name))`.
   **Measured 2026-11-23: already upstream — nothing to build.** tortoise-orm 1.1.7 ships
   `tortoise.indexes.PartialIndex` (`condition={col: value}`, equality-only, AND-joined) and
   `Index(*expressions)` over pypika terms; both reach DDL through the ordinary schema
   generator. Verified against the Docker PostgreSQL by reading `pg_indexes` back:
   `CREATE INDEX ... USING btree (name) WHERE (active = true)` and
   `... USING btree (lower((name)::text))`. Two caveats worth knowing, both measured: a bare
   string expression becomes a *literal* (`lower('name'::text)`), so the column must be a
   `pypika_tortoise.terms.Field`; and two expression indexes resolving to the same column are
   de-duplicated into one (`dict.fromkeys` in `_get_field_indexes_sqls`), while distinct columns
   both survive. Documented in `docs/api/indexes.md` § "Partial and expression indexes (upstream)".
5. **PG type fields** — `InetField`, `MacAddrField`, `MacAddr8Field`, `CitextField` — `done`
   (2026-11-23, `e29e42e` implementation + `7bc184f` tests). Verified absent from
   `tortoise.fields` before building; see "PG FIELDS slice" below for what measuring changed.
   - **Reconciled (2026-09-02):** *shipped* `IPv4Field`, `PathField`, `URLField`,
     `UUID4Field`, `UUID7Field`, and `LTreeField` already exist (see
     "Implemented features not previously tracked"). Related-but-distinct:
     the remainder here was only `InetField` / `MacAddrField` /
     `CitextField` (`PathField` is shipped, not in the todo set).
6. **`SearchVectorField`** — **re-scoped to documentation, `done`** (2026-11-23, `docs/api/full-text-search.md`).
   Measured: tortoise-orm 1.1.x already ships the whole surface — `TSVectorField` (generated
   `tsvector` with `source_fields` / `config` / `weights`), `SearchVector`, `SearchQuery`,
   `SearchRank`, `SearchHeadline`, `Lexeme`, and `GinIndex`/`BrinIndex`/`HashIndex`/`SpGistIndex`/
   `BloomIndex`. Nothing to build; the page records the working shapes and the four traps (missing
   `config=` → `generation expression is not immutable`; a string vector term →
   `to_tsvector(tsvector)`; `SearchVector(weight=...)` → asyncpg binds `'A'` as `tsvector`;
   `ts_rank` is not a match indicator under `~`). `HybridSearch` keeps its raw `ts_rank_cd`.

### Tier 3 — QuerySet/API gaps — `done`
7. **Window functions** (`row_number()`, `rank()`, `dense_rank()`) —
   verified no window support in `QuerySet`; pypika supports it; home in
   `expressions/`. **Shipped 2026-11-23** (`4a96a1b` implementation, `8c514ec`
   tests): `expressions/windows.py` — `row_number`, `rank`, `dense_rank`,
   `ntile(n)` and the windowed aggregates `sum_over` / `avg_over` /
   `count_over` / `min_over` / `max_over`, taking field **names** (a leading `-`
   means `DESC`), with `docs/api/windows.md`.
8. **`.distinct_on(*fields)`** — `DISTINCT ON` today is raw-SQL-only
   (documented in design-decisions); graduate into QuerySet. **Shipped
   2026-11-23** (`085d7d2`): `expressions/distinct_on.py` ships the free async
   `distinct_on(model_or_queryset, *on, order_by=(), limit=None, where=None,
   params=(), include_deleted=False)` helper — Tortoise cannot express the SQL
   (pypika's `distinct()` takes no arguments), so it is one sanitised statement
   plus hydration into real instances. Not a `QuerySet` method; documented in
   `docs/api/queryset.md`.
9. **`.random()`** — **shipped 2026-11-23** (`de826ed`, `cabf3bc` tests):
   `queryset.py` + `QuerySet.random` as patch site 6, `docs/api/queryset.md`,
   `tests/test_queryset_random.py` (13 cases). Implementation is
   `annotate(_tortoise_extended_random=Random()).order_by(<alias>)` on a clone, so it
   composes with `filter`/`values_list`/`limit`/`paginate` and leaves `count()`
   untouched; an existing annotation of the alias raises `ValueError` instead of being
   silently overwritten, documented in `docs/api/queryset.md`.
10. **`.paginate(page, page_size)` → `PageInfo`** — Tortoise has only
    `offset`/`limit`; return items + total + total_pages. **Shipped 2026-11-23**
    (`1fd2e95` implementation, `5446be1` tests): `pagination.py`, `QuerySet.paginate`
    as patch site 5, `docs/api/pagination.md`.
11. **`bulk_insert(instances)`** — **shipped 2026-11-23, generalised.** The COPY
    implementation moved to `bulk.py` and is installed on every model as
    `Model.bulk_insert` (patch site 7, identity-guarded through
    `classmethod.__func__`); `SampleMixin` keeps its methods as thin delegates.
    Explicit primary keys stay mandatory (COPY cannot use identity defaults), and a
    model that declares any relation field is now **refused** — the stream-only
    version silently dropped FK values, which is data loss a generalised helper must
    not spread. `db_default` omission, `auto_now` stamping and `source_field`
    mapping match `bulk_create`. `docs/api/models.md`.

### Tier 4 — model behavior — `todo`
> **Status (2026-08-14):** item 12 (`BaseUserModel`, Django-style email/password
> auth with argon2id hashing) shipped; item 13 (optimistic locking) still `todo`.
12. **`BaseUserModel`** (shipped; supersedes `UserModel`/`AdminUserModel`
    naming — single-table Django pattern) — abstract auth kit: `email`,
    `password_hash`, `is_active`, `is_staff`, `is_superuser`; argon2id
    hashing via `argon2-cffi`; `set_password`,
    `check_password`, `create_user`, `create_superuser` classmethods.
    ⚠️ Tortoise copies base fields **only for abstract classes** — concrete
    inheritance silently yields an empty child table. Provide two documented
    patterns: (a) single table + role field (recommended), (b) separate
    per-role tables via abstract kit + one concrete subclass each.
13. **Optimistic locking** — `version` BigIntField; `save()` guarded by
    `WHERE version = <stored>`; raises `VersionMismatchError` on conflict.
    Tortoise has no optimistic locking. **Shipped 2026-11-23** (`3e48756`):
    `models/versioned.py` — abstract `VersionMixin` + guarded `save()` as one
    queryset `UPDATE` with `version = version + 1`, exported
    `VersionMismatchError`, `docs/api/models.md` section; bulk paths documented
    as bypassing the guard.

### Implemented features not previously tracked — `done`
> These shipped and are exported in `__init__.py` `__all__` but were absent
> from the roadmap. Reconciliation (2026-09-02) — *all `done`*, nothing to
> implement.
>
> *italics = status notes; features below are fully landed.*
- **`GraphVectorSearch` / `GraphVectorHit`** (`expressions/graph_vector_search.py`)
  — graph + vector compositor. *`done`.*
- **`ContinuousAggregateManager`** (`timescale/continuous_aggregate.py`) —
  TimescaleDB continuous aggregates (`create`/`refresh`/`set_refresh_policy`/
  `drop`). *`done`.*
- **`HNSWIndex`, `IVFFlatIndex`, `GiSTIndex`** (`indexes/`) — pgvector and
  GiST index DDL. *`done`.*
- **`TimestampEndMixin`** (`models/mixins.py`) — adds an end-timestamp to the
  existing `TimestampMixin` family. *`done`.*
- **`IPv4Field`**, **`PathField`**, **`URLField`**, **`UUID4Field`**,
  **`UUID7Field`** (`fields/`) — additional PostgreSQL-friendly column types.
  *`done`.*
- **`BaseCacheableModel`**, **`BaseEventStreamModel`** — already mentioned in
  the plan; confirmed shipped. *`done`.* (§P renamed the stream base to
  `BaseLiveStreamModel`, §R to `BaseTimeSeriesModel` — shipped 2026-12-21, §R Status below.)

### Tier 5 — pgcrypto (encrypted storage + query helpers) — `done`
> **Landing (2026-09-02):** the pgcrypto query-expression helpers shipped.
> Scope rule: **the library performs NO encryption itself** — it only provides
> fields and SQL wrappers so the *application* can invoke pgcrypto from inside
> Tortoise queries. Requires `CREATE EXTENSION IF NOT EXISTS pgcrypto;` (added
> to `docker/postgres-ext/scripts/00-extensions.sql`).
>
> **Reconciled (2026-11-22):** item 15 is `done`; item 14
> (`PGPEncryptedField`) is **`todo`** — `fields/pgcrypto.py` does not exist.
>
> **Closed 2026-11-23 (round 6):** both items shipped. Item 15 had been recorded as done while
> `PGPSymEncrypt`/`PGPSymDecrypt` did not exist — the claim was checked against the module's
> `__all__` and the two wrappers written, tested and documented; a plan note that names an API
> must be verified against the export list, not against the roadmap's own prose.

14. **`PGPEncryptedField`** (`fields/pgcrypto.py`) — **shipped 2026-11-23.** Thin `bytea`
    storage field. Stores ciphertext `bytes` the application produces; does **not**
    encrypt/decrypt. Mirrors `BinaryField` rather than subclassing it (the local typing
    overlay declares `BinaryField` as an overloaded factory function, so a subclass fails the
    strict type gate) and adds the boundary the plain type cannot: a `str` is refused by name,
    `bytearray`/`memoryview` are normalised, and the field is not indexable. Pair with the
    `pgp_sym_*` helpers below (or any app-side encryptor); `docs/api/fields.md`.
15. **pgcrypto query helpers** (`expressions/pgcrypto.py`) — *`done`* (PGP pair 2026-11-23). tortoise
    `Function` wrappers rendering pgcrypto SQL (algorithm/key/options as string
    literals), usable in `.annotate()`/`.filter()`/`.update()`:
    - `Digest(data, algo)` → `digest()` (`bytea`); `DigestHex(data, algo)` →
      `encode(digest(...),'hex')` (`str`).
    - `HMACDigest(data, key, algo)` → `hmac()` (keyed — preferred over raw
      `digest` when a secret is involved).
    - `PGPSymEncrypt(data, key[, opts])` / `PGPSymDecrypt(data, key[, opts])` →
      `pgp_sym_encrypt()` / `pgp_sym_decrypt()` (app-level symmetric crypto).

**Notes:**
- Encrypted columns are **non-indexable / non-searchable** (non-deterministic
  ciphertext). For searchable encrypted values, derive a blind index with
  `HMACDigest`/`DigestHex` in a companion column.
- Keys are application-supplied and never stored by the library. A plain `str`
  key is rendered as a SQL literal, so it **does** appear in `pg_stat_activity.query`
  and in server logs (`log_statement` / `auto_explain`). Pass an expression
  instead — `HMACDigest(Field("body"), RawSQL("current_setting('app.encryption_key')"), "sha256")`
  — so the key is resolved server-side from a session GUC and stays out of the
  statement text; never hardcode it in queries. (`KeyArg` = `DataArg`, so any
  pypika term is accepted.)

### Tier 1b/4 — Python 3.14 stdlib notes
- **`UUID7Field`** (Tier 1b) should use `uuid.uuid7()` as its default — Python
  3.14 stdlib, time-ordered + sortable (see §F unified-id design). *Shipped —
  `UUID7Field` and its consumer `UnifiedIdModel` are both `done`.*
- **Auth kit** (Tier 4.12): argon2 hashing is sync CPU-bound — run
  it in `asyncio.to_thread` inside `set_password`/`check_password`; never
  block the event loop with hashing.
- **Async helpers**: prefer `asyncio.timeout` over `asyncio.wait_for` and
  `asyncio.TaskGroup` over manual gather, in all new async code.

### Guardrails
- **Argon2id auth dependency only** (argon2-cffi is the single auth-related runtime dep; no other new deps).
- **Idempotent monkey-patches** — every new field/index/filter goes through
  `_apply_patches()` discipline + `get_filters_for_field` care.
- **Don't duplicate what exists** — `Meta.constraints` (check constraints)
  already supported; do not add.
- **PG-only scope** — non-PG backends fall back (like `VectorField` → BLOB)
  or raise `NotSupportedError`.
- Every item needs tests (mirror feature-area layout in `tests/`).

### Internal hygiene — single pyright config — `done` (2026-11-22)
> **Resolved (2026-11-22):** `pyrightconfig.json` at the repo root took
> precedence over `[tool.basedpyright]` in `pyproject.toml` and the two were
> never merged — the JSON's rule map was identical, but `include`
> (`["src"]` vs `["src", "tests"]`) and a pyproject-only `executionEnvironments`
> tests block disagreed, so the JSON silently won. The JSON was folded into
> `[tool.basedpyright]` and deleted at the user's instruction, preserving the
> effective gate (`include = ["src"]`, strict mode, `stubPath`, identical
> rule severities). `[tool.basedpyright]` is now the only config.
> `tests/test_stubs.py::TestStubWiring` reads it directly, and `AGENTS.md`
> records the precedence rule so a root JSON is never re-added.

### Internal hygiene — typing debt — `todo`
> **Gate status (2026-11-22):** green — `uv run basedpyright` reports
> **0 errors, 1 warning**; `uv run ruff check src tests` is clean. The 9
> errors introduced by `c95792b` (pk-free `NodeMixin` split) were cleared in
> commit `4abe6d4` (local `main`, unpushed) via TODO 2957: a typing-only
> `id: UUID | int` declaration on the pk-free `NodeMixin`, the parent-id read
> path widened to `UUID | int | None`, and `BaseNode` / the deprecated
> `BaseGraphNodeModel` declaring the narrowed value type under
> `TYPE_CHECKING` while keeping the real field objects in the `else` branch
> (runtime field registration unchanged).
>
> - Original break-down (resolved): 7× `reportAttributeAccessIssue` on
>   `self.id` in the pk-free mixin; `_fetch_parent_id` returning
>   `UUID | None` against a `UUID | int | None` row; and the `parent_id`
>   field assignment conflicting with the inherited value annotation.
> - The single remaining warning is `reportImplicitOverride` in
>   `cache/base.py:173` (`find_class` overrides `Unpickler`); it predates
>   this work and is below the earlier 11-warning baseline.
>   **Closed 2026-11-23 (`73aa766`):** the method carries `@override` now, so
>   the gate is **0 errors, 0 warnings, 0 notes** — the first fully clean run.
>
> **Re-measured (2026-11-22):** 11 `# pyright: ignore` comments in total —
> 6 in `src/` (`models/soft_delete.py` ×5, all
> `reportIncompatibleMethodOverride`; `cache/queryset.py` ×1,
> `reportUnnecessaryIsInstance`) and 5 in `tests/` (3×
> `reportUnusedFunction` on `_db` fixtures, 2×
> `reportIncompatibleMethodOverride`). `timescale/` has **zero**. The
> `LibraryAny` alias no longer exists (`_types.py`), so there is no
> `reportExplicitAny` cluster to clean.
>
> **Full gate + infrastructure (2026-11-22):** with the rebuilt
> `postgres-ext` container (PostgreSQL **18.7**, pgvector 0.8.6,
> TimescaleDB 2.29.2) and `redis-ext` up, `uv run --extra redis pytest
> tests/ -q` reports **1412 passed, 1 skipped** (the `test_all.py`
> aggregator) — zero failures, zero errors, 1413 collected. Host ports are
> **Postgres 5434** and **Redis 6381** (`5433`/`6380` belong to css-mcp);
> every test, benchmark and doc reference was remapped in `9b8a029`.
>
> The image had been unbuildable: TimescaleDB 2.29.2 was compiled against
> `postgresql-server-dev-18` **18.7** headers while the runtime base was
> `postgres:18` **18.4**, so `initdb` aborted with `undefined symbol:
> heap_datum_check`. Both stages are now pinned to
> `postgres:18.7@sha256:eb63372c…` with
> `postgresql-server-dev-18=18.7-1.pgdg13+5`. The 18.4 dev headers no
> longer exist in PGDG, so the apt pin must move with the base — never bump
> one without the other.
>
> Observed once at first boot of the rebuilt image: a non-fatal TimescaleDB
> background-job message (`job 3 threw an error` / `cannot drop portal ""
> while it is being set up`) during init. `initdb` completed, all six
> extensions loaded, and the container restarted cleanly into the same data
> directory; not reproducible on the running container.

0. ~~**Clear the 9 `models/node.py` gate errors**~~ — **done** in `4abe6d4`
   (TODO 2957); gate is green at 0 errors. See the status note above.

1. **Type asyncpg result-row shapes** — `execute_query` returns `(sql, rows)`
   where `rows` is untyped, so strict mode cannot infer `result[1]`. Define
   small typed `Row` protocols / aliases for the `execute_query` tuples and
   annotate the call sites in `timescale/` (`hypertable.py`,
   `retention.py`, `compression.py`) plus `expressions/ltree_filters.py`,
   `graph_filters.py`. Expected result: no new `# pyright: ignore` comments
   in `timescale/` (currently zero) and clearer row typing at those call
   sites. Gate stays `basedpyright` 0/0/0 + ruff clean.

---

## B. Files + ltree graphs — design

Two shapes, used together (see `docs/guides/project-file-tree.md` for the
wiring guide):

```python
class FileNode(BaseHierarchyModel):
    """File/dir tree. ltree path = materialized path from project root."""

    project = fields.ForeignKeyField(
        "models.Project", related_name="files", on_delete=fields.CASCADE
    )
    is_directory = fields.BooleanField(default=True)
    content_hash = fields.CharField(max_length=64, null=True)  # sha256
    size_bytes = fields.BigIntField(null=True)
    mtime = fields.DatetimeField(null=True)
    embedding = VectorField(dimensions=1536, null=True)  # content vec

    class Meta:
        table = "file_nodes"
        indexes = [  # inherited GiST(path) + partial for files
            PartialIndex(
                fields=("project_id", "is_directory"),
                where=Q(is_directory=False),
                name="idx_files_only",
            ),
        ]


class FileLink(BaseGraphEdgeModel):
    """Cross-file edges (imports/deps/copies) — arbitrary, not a tree."""

    class Meta:
        table = "file_links"
```

- **Why both:** tree structure (subtree moves, ancestors) = ltree;
  cross-references (import graphs, dependency cycles) = edge table. The two
  are joined by `(project, path)` ↔ `(source_id, target_id)`.
- **`namespace`** (from `BaseHierarchyModel`) mirrors `project.id` → partition
  safe without joins; every inherited helper filters it automatically.
- **Moves:** `move_to()` cascades path+depth to descendants and validates
  cycles — this is the invalidation trigger for caches (see D).

## C. File caching — design

Four layers (Redis):

| Layer | Key | Invalidation |
|-------|-----|--------------|
| Content blob | `fs:{ns}:blob:{content_hash}` | never (immutable, GC/refcount) |
| Stat/metadata | `fs:{ns}:path:{path}` (`BaseCacheableModel`) | on write/move/delete |
| Tree listing | `fs:{ns}:tree:{path_prefix}*` (`CachedQuerySet`) | subtree invalidation |
| Search results | `fs:{ns}:search:{vec_query_hash}` (`@cached`) | on embedding writes |

- **Content cache is rename-safe** — keyed by `content_hash`, not path.
- **Metadata/listing are path-keyed** — cheap, short TTL, invalidated on
  structural change.
- `RedisCache.init()` once; `BaseCacheableModel._cache_namespace` per model.

## D. Path ↔ cache ↔ index relations

```
        ltree path (DB)
        ├─ GiST index  → subtree queries (@>, <@, ~)
        ├─ cache prefix → fs:{ns}:path:{path}, fs:{ns}:tree:{path}*
        └─ signals     → post_save/post_delete/move_to
```

1. **Path is the natural structural cache key** — but renames/moves change
   it, so every structural write invalidates the old prefix:
   `move_to(new_parent)` → delete `fs:{ns}:tree:{old_prefix}*` + path keys of
   the moved subtree (walk descendants from DB).
2. **Content hash decouples content from structure** — edits bump `hash` only;
   no path-dependent invalidation for blobs/search.
3. **Index mirrors cache:** GiST on `path` serves the same prefix queries the
   cache serves — cache is the hot layer, GiST the truth layer. Partial
   index (`is_directory=false`) keeps file-only scans small; tsvector/
   embedding index serves search (and its results are the cached layer).
4. **Signals over manual calls:** `post_save`/`post_delete` listeners on
   `FileNode` do cache invalidation; `move_to` is the only special case
   (subtree scope). Keep invalidation in one module
   (`sql/cache_invalidation.py` or `cache/invalidation.py`), not scattered.

## E. Order of work

1. ✅ Tier 1 (`BaseModel`, `TimestampMixin`, `BaseSoftDeleteModel`) — landed
   (`6a308d9`). Unlocks the rest (BaseModel becomes the parent of `FileNode`).
2. Tier 2 (`PartialIndex`/`ExpressionIndex`, PG fields) — `FileNode` needs
   the partial index in section B. **Reconciled (2026-09-02):** the PG fields
   portion largely landed (`IPv4Field`/`PathField`/`URLField`/`UUID4Field`/
   `UUID7Field`, plus index types) and is tracked separately under
   "Implemented features"; **still `todo`** here: `PartialIndex`/
   `ExpressionIndex`, `InetField`/`MacAddrField`/`CitextField`, and
   `SearchVectorField`.
3. B + C + D — files/ltree/cache feature as a vertical slice (models, cache
   layers, invalidation signals, tests).
4. Tier 3 + 4 as independent PRs.

---

## F. Unified identifier across tables — design

**Problem:** per-table `BigInt` auto-increment collides (`FileNode` and
`User` can both have `id=42`) → a plain `source_id`/`ref_id` column cannot
safely point at "any table". `BaseGraphEdgeModel` already sidesteps this with UUID
(verified: `id`/`source_id`/`target_id` are `UUIDField`) — the gap is every
other model.

**Two orthogonal concerns:**
1. Global uniqueness (shared ID space) → UUID
2. Table discrimination (which table?) → a `type` column, UUID can't solve it

**Decision: `UUID7Field` as the unified identifier.**
- PG 18 native `uuidv7()` `db_default` (project pins `postgres:18`),
  Python 3.14 `uuid.uuid7()` fallback (verified present) — zero new deps.
- Time-ordered → B-tree locality, range scans, hypertable-friendly
  (UUID4's random order is the classic objection — avoided).
- Collision-free across all tables, no shared-sequence coordination.

**G15 reconciliation — unified id is a FIELD on an opt-in base (2026-08-04):**
- **Pre-1.0, zero users → no migration-compat burden.** Clean breaks are
  free; design for uniformity, not backward compatibility.
- **Base-model family, user picks per model** (nothing forced on everyone):
  ```python
  class BaseModel(models.Model):
      """Abstract base: BigInt pk. For internal-only tables."""

      id = fields.BigIntField(primary_key=True)  # JOIN-fast ints

      class Meta:
          abstract = True


  class UnifiedIdModel(BaseModel):
      """Abstract base: BigInt pk + UUID7 unified id for cross-table refs."""

      uid = UUID7Field(unique=True, index=True)  # shared ID space

      class Meta:
          abstract = True
  ```
  - `BaseModel` — internal-only tables: JOINs, no extra index.
  - `UnifiedIdModel` — models referenced cross-table / externally:
    `uid` is the unified id (graph edges, polymorphic refs, cache keys,
    cross-table lookups; path = alias, not identity).
- **`BaseGraphNodeModel(UnifiedIdModel)` / `BaseGraphEdgeModel(UnifiedIdModel)`** — BigInt pk
  **plus** `uid`; the old UUID pk column becomes `uid`. Edges are uniform:
  **`source_id`/`target_id` always reference `uid`** (UUID7) — no
  "depends on target family" polymorphism, and graph nodes gain faster
  BigInt JOINs consistent with `BaseHierarchyModel`. One-time repo-internal
  code change only (no shipped data to migrate).
- **`BaseHierarchyModel(BaseModel)`** stays BigInt pk (internal trees); derive
  `UnifiedIdModel` when cross-tree refs are needed.
- **Polymorphic refs** (audit/notifications "on any object"):
  `ref_uid: UUID7Field` + `ref_type: CharField` pair — natural on
  `UnifiedIdModel` rows.

```python
class UUID7Field(fields.UUIDField):
    def __init__(self, **kw) -> None:
        super().__init__(default=uuid.uuid7, **kw)  # py3.14 fallback
        # PG18: db_default=SqlDefault("uuidv7()") on postgres backend
```

**Upgrades:** no shipped data → no migration. Tier-1b adds `UUID7Field` +
`UnifiedIdModel`, re-points `BaseGraphNodeModel`/`BaseGraphEdgeModel` (UUID pk → uid, BigInt
pk) and `FileNode` (§B) at it in one repo-internal change.

> **Reconciled (2026-11-22):** the `BaseGraphNodeModel(UnifiedIdModel)`
> re-point above was **superseded and never executed**. What shipped is a
> pk-free `NodeMixin` plus `BaseNode` with a UUID7 primary key
> (`models/node.py`); `BaseGraphNodeModel` remains the UUID4 compatibility
> alias of `BaseNode` (`models/graph_node.py`), and `BaseGraphEdgeModel`
> still extends plain `Model` with UUID `source_id`/`target_id` columns
> (`models/graph_edge.py`). `BaseSample` / `SampleMixin`
> (`models/sample.py`) is the stream-side counterpart with a BigInt
> identity. The decision record is kept as written; this note records the
> outcome.

**Boundaries:**
- `uid` is opt-in — forcing it on every model is the anti-pattern (extra
  unique-index write per insert on hot tables; two-ID confusion on
  internal-only tables). Documented rule: `id` = internal FK target, `uid`
  = cross-table/external references.
- ~~`BaseEventStreamModel` keeps its composite pk (`stream_id`, `time_field`);
  no `uid` on the stream hot path.~~ **Corrected 2026-12-21 (§P):** false as
  written — `BaseSample` (and its `BaseTimeSeriesModel` subclass) carries a
  BigInt `id` pk, not a composite pk; the composite pk is a raw-DDL requirement
  of the TimescaleDB hypertable (`docs/api/time-series.md`). "No `uid` on the
  stream hot path" still holds.
- **PostgreSQL-only (ruling 2026-11-23):** the SQLite fallback that once kept
  non-PG tests green is gone — `UUID7Field` is a native `uuid` column and the
  suite runs against the Docker PostgreSQL. Anything that only worked on
  SQLite is deleted, not skipped.
- New roadmap item: **Tier 1b — `UUID7Field` + `UnifiedIdModel`** (sits
  between Tier 1 and Tier 2; §B `FileNode` derives `UnifiedIdModel`).

---

## G. Tortoise ORM review — 2026-08-04 (findings, pre-Tier-1 work)

Review of the current graph/cache model layer. Fixes below land *before*
Tier 1 (they touch the bases Tier 1 derives from).

### G1. HIGH — cache-hit instances are detached `construct()` objects — `done`
`BaseCacheableModel._from_cache` / `CachedQuerySet._deserialize_results` build
instances via `Model.construct()`, which sets `_saved_in_db = False`.
`.save()` on a cache hit issues an `INSERT` with an existing PK →
`IntegrityError`. Contract fix: document cache-hit instances as read-only
proxies + provide a `rehydrate()` helper (DB `get(pk=...)`).

### G2. HIGH — BaseGraphNodeModel/BaseGraphEdgeModel UUID PKs have no default — `done`
`id = fields.UUIDField(primary_key=True)` without `default=uuid.uuid4`
forces every `create()` to supply an id manually. Add the default to both
bases (superseded by `UUID7Field`/`UnifiedIdModel` in Tier 1b, but fix now
for current users).

### G3. HIGH — bare UUID adjacency columns, no ON DELETE — `done`
`BaseGraphNodeModel.parent_id`, `BaseGraphEdgeModel.source_id/target_id` are plain
`UUIDField`s — deleting a node silently orphans children/edges. Deliberate
(polymorphic graph), but add a documented cascade policy + optional
`pre_delete` guard. Tier 1b re-points these at `uid`.

### G4. MEDIUM — datetime round-trip returns `str` on cache hits — `done`
`_to_cache`/`_serialize_results` store `isoformat()` strings;
`_from_cache`/`_coerce_value` never convert back (only int/float/bool).
Tests at `tests/test_cache_extended.py:947/1148` codify the string
behavior — fix means updating those tests to assert typed datetimes.
Cache hits and DB hits then share one type.

### G5. MEDIUM — `CachedQuerySet._build_cache_key` is Q-order-sensitive — `done`
Uses `str(f)` for Q objects; reordered but identical filters miss cache.
Hash a normalized Q structure instead.

### G6. LOW — docstrings/typing nits — `done`
- `BaseCacheableModel` docstring shows `class Entity(BaseCacheableModel, models.Model)`
  — `models.Model` base is redundant; use `class Entity(BaseCacheableModel):`.
- `BaseGraphEdgeModel.between/outgoing/incoming` annotate `source_id: str` but
  values are `UUID` — use `UUID`.
- Single-column indexes (`source_id`, `target_id`, `edge_type`,
  `namespace`) partially overlap the composite trio — acceptable for
  base-class ergonomics, revisit at scale.

**Order:** G1+G2+G3 before Tier 1 (they touch base models); G4+G5 are
independent cache-layer fixes; G6 trivia bundled with other edits.

**Status (2026-08-04):** G1–G6 all `done`.
- G1: `rehydrate()` + read-only-proxy contract on `BaseCacheableModel`.
- G2: `default=uuid4` on `BaseGraphNodeModel.id` / `BaseGraphEdgeModel.id`.
- G3: orphan policy documented on `BaseGraphNodeModel`/`BaseGraphEdgeModel`;
  `BaseGraphNodeModel._block_orphan_delete` opt-in guard raises `GraphError`.
- G4: shared `cache/_coerce.py` `coerce_cache_value()` (datetime/date/time
  + int/float/bool) wired into `BaseCacheableModel._from_cache` and
  `CachedQuerySet._coerce_value`; tests assert typed datetimes.
- G5: `CachedQuerySet._q_signature()` normalizes Q kwargs/children;
  `_build_cache_key` sorts signatures — reordered identical filters share
  one cache key.
- G6: `Entity(BaseCacheableModel)` docstring; BaseGraphEdgeModel helpers annotate `UUID`.

---

## H. Node & stream ergonomics — build-out on `BaseNode` / `BaseSample` (2026-11-22)

> **Trigger:** user request — "what can we build on top of BaseNode/BaseSample, their
> mixins and hybrids, for easier usage". All seven proposed bundles were selected
> 2026-11-22; **breaking changes are permitted** (version `0.1.0`, no git tags); no
> off-limits surface was declared.

### H.1 Measured starting point

| Surface | Shipped today |
|---|---|
| `NodeMixin` | pk-free: `parent_id` annotation, `depth`, `is_root`, `child_count`, `namespace`, `metadata_json`; `children()`, `descendants()`, `ancestors()`, `siblings()`, `path_to_root()`, `subtree()`, `is_leaf`; `child_count` maintained in `save()`/`delete()` |
| `BaseNode` | `UUID7Field` pk + `TimestampMixin` + a **forced** `name` field; `ordering_field = "name"` |
| `BaseGraphEdgeModel` | `between()`, `between_any()`, `outgoing()`, `incoming()`, `is_self_loop` — reachable only from the edge model |
| `SampleMixin` | ClassVar config (`time_field`, `stream_field`, `chunk_time_interval`, `number_partitions`, `compress_after`, `drop_after`); `setup()`, `bulk_insert()`, `in_range()`, `latest_per_stream()`, `time_series()` |
| Query layer | `GraphTraversal`, `GraphVectorSearch`, `pathfinding`, `RecursiveCTE` — all take **model classes + raw column names** |

Gaps that motivate the work:

1. **Asymmetry:** `BaseHierarchyModel` has `move_to()`; `NodeMixin` does not. Reparenting
   an adjacency-list subtree by hand means recomputing `depth` for every descendant and
   fixing `child_count` on two parents — silent corruption if one step is missed.
2. **No constructor:** creating a child requires hand-setting `parent_id` *and*
   `depth=parent.depth+1`; nothing bumps `child_count`.
3. **Flat results:** `descendants()`/`subtree()` return flat lists; every consumer
   immediately rebuilds a tree.
4. **Edges unreachable from nodes:** linking two nodes means instantiating the edge model
   directly; there is no `node.connect(other)`.
5. **No hybrid proof:** `NodeMixin`'s docstring advertises a BigInt-keyed hybrid node
   table ("a hybrid node table can key on `BigInt` instead of the default `UUID`"), but no
   shipped class exercises it.
6. **Soft delete orphans trees:** `BaseSoftDeleteModel` + adjacency list soft-deletes a
   parent while its children stay visible — a broken tree.
7. **Deployment footguns:** `AGENTS.md` documents three manual steps (import order,
   `CREATE EXTENSION`, per-model `Sample.setup()`); nothing in `src/` executes
   `CREATE EXTENSION` at all.

### H.2 Decisions

- **D1 — placement.** Node helpers are **methods on `NodeMixin`**, not a helper module.
  Precedent: `children()`/`descendants()`/`path_to_root()`/`subtree()` are methods, and
  `BaseHierarchyModel.move_to()` is a method.
- **D2 — `move_to` follows the ltree *guards*, not its locking trick.** Same guards as
  `BaseHierarchyModel.move_to` (`models/hierarchy_model.py:431-528`): namespace, self-move,
  cycle; same `in_transaction()` + `refresh_from_db()` envelope; raises `GraphError`
  (node.py's error type, **not** `HierarchyError`). The ltree version is a
  **two-statement** shape — a self `UPDATE` (`parent_id`, `depth`, plus `is_root` here)
  followed by a descendant bulk `UPDATE` that `.exclude(pk=self.pk)` — and that shape is
  mandatory, not stylistic: a single subtree `UPDATE` would never write the moved node's own
  `parent_id`. Three adjacency-list differences are explicit:
  (i) the cycle guard cannot be an O(1) path-prefix test — there is no path, so the
  descendant set must be materialised (recursive CTE or `pk__in=`) from **unlocked** rows,
  which makes the guard TOCTOU-prone;
  (ii) `select_for_update()` must take the two rows in a deterministic order (sorted by pk),
  or concurrent A↔B moves deadlock instead of raising;
  (iii) the descendant bulk `UPDATE` needs an explicit predicate (`pk__in=<materialised
  ids>` or a recursive-CTE `UPDATE` — the AGENTS.md rule-3 raw-SQL carve-out).
  Extension: `new_parent=None` detaches to a root (`parent_id=None`, `depth=0`,
  `is_root=True`).
- **D3 — tree shape.** `to_tree()` returns `list[NodeTree[ModelT]]` where
  `NodeTree(msgspec.Struct, Generic[ModelT])` holds `node: ModelT` + `children`. Precedent
  for a model-carrying Struct: `GraphVectorHit{node, distance, hops}`. Build is O(n) via a
  `parent_id` map. A node whose `parent_id` is `None` **or points outside the input set**
  becomes a root of the returned forest (promotion — the normal case is a subtree slice such
  as `descendants()`); only a genuine cycle raises `GraphError`.
- **D4 — edge declaration is duck-typed.** `edge_model: ClassVar[type[Model] | None] = None`
  validated structurally (`source_id`/`target_id` present in `_meta.fields_map`) — mirrors
  `GraphTraversal.__init__`'s validation and keeps the pk-free mixin independent of any
  concrete edge class. (Not for cycle avoidance: `graph_edge.py` imports neither `node.py`
  nor `graph_node.py`, and `node.py` imports neither — there is no cycle to avoid.)
- **D5 — lifecycle module.** New `src/tortoise_extended/lifecycle.py` exporting
  `ensure_extensions()`, `setup()` and `SetupReport`. `CREATE EXTENSION IF NOT EXISTS` for
  `vector`, `ltree`, `timescaledb`, `pgcrypto`, `pg_trgm`, `uuid-ossp`. Missing connection
  raises a new `SetupError(TortoiseExtendedError)`.
  **No import-order assertion inside `setup()`** — importing `tortoise_extended.lifecycle`
  necessarily executes `tortoise_extended/__init__.py`, which calls `_apply_patches()` at
  module scope, so any in-setup check is true by construction; the real flag lives on
  `tortoise.filters` (`_tortoise_extended_patched`, set in `__init__.py:325`), not on
  `tortoise_extended`. The contract is already covered by
  `tests/test_import_order.py:54-60` — reference it, do not re-test it.
  **Ordering is fixed:** `generate_schemas()` (when requested) runs **before** any
  `model.setup()`, because `SampleMixin.setup()` calls `create_hypertable` immediately and
  its own docstring requires the table to exist (`models/sample.py:159-172`).
- **D6 — hybrids get their own modules** (`models/unified_node.py`,
  `models/soft_delete_node.py`) following the `models/graph_node.py` precedent.
  `BaseSoftDeleteNode` fixes **both** delete paths — the instance `delete()`/`restore()`
  and the inherited `SoftDeleteQuerySet.delete()`/`restore()`, which bulk-soft-delete
  whatever the filter matched and would otherwise leave children visible. The invariant is
  stated, not deferred: `child_count` counts **live** children, so a subtree soft delete
  decrements the deleted subtree's parent by exactly one and `restore()` re-increments.
- **D7 — stream sugar is classmethods on `SampleMixin`.** `record(*, stream=None, at=None,
  **fields)` maps `stream`→`stream_field`, `at`→`time_field`; `gapfill()` is
  TimescaleDB-only (`time_bucket_gapfill` + `locf`/`interpolate`) and must bound the range.
  **`at` is required in practice:** `BaseSample` declares no time column
  (`models/sample.py:575-576`) and tortoise-orm 1.1.x has no `auto_now`/`auto_now_add`
  (the examples at `sample.py:49` and `:338-339` are stale), so `at=None` has no guaranteed
  DB default to fall back on. `record()` therefore raises `TimescaleError` on `at=None`
  unless the subclass's time column carries an explicit default — the row picks one and
  asserts it. `gapfill()` takes `start`/`end` as `datetime | None = None` and raises
  `TimescaleError` when either is missing (a required keyword-only parameter would raise
  `TypeError` first and could never be tested).
- **D8 — declarative config layers over the ClassVars.** `class Meta: timescale = {...}`
  wins over the existing ClassVars, read via `cls.__dict__["Meta"]` because Tortoise's
  `MetaInfo` carries only known keys. **Spike before implementing** — whether `MetaInfo`
  tolerates an unknown `Meta` attribute is unverified.
  **Spike verdict (2026-11-23, measured — every claim cited):** the mechanism *works*, but as a
  design it is strictly worse than the ClassVars, so 2973 is closed and the ClassVars stay.
  - `MetaInfo` is slot-only: `__slots__` is a fixed 40-name tuple
    (`tortoise/models.py:180-220`) and `__init__` reads a fixed key list through
    `getattr(meta, ..., default)` (`:222-232`). An unknown `Meta.timescale` therefore raises
    nothing at class creation, is never validated, and is never stored — measured:
    `child._meta.timescale` → `AttributeError: 'MetaInfo' object has no attribute 'timescale'`,
    and assigning it raises too ("no `__dict__` for setting new attributes").
  - **No inheritance.** `ModelMeta.__new__` reads `attrs.get("Meta", type("Meta", (), {}))`
    (`:509`) — the class's *own* dict only. A concrete subclass must redeclare `timescale` on
    every model, which is the one thing the ClassVars exist to avoid. Worse, the obvious read is
    a trap: a subclass with no `Meta` of its own has `cls.__dict__["Meta"] is None` while
    `cls.Meta` resolves through the MRO to the *abstract base's* Meta (measured), so
    `getattr(cls, "Meta")` would silently return the base's config that Tortoise did not use.
    Any read must be `cls.__dict__.get("Meta")`.
  - **Typing.** The stub overlay declares `MetaInfo` as an explicit attribute list with no
    `__getattr__` (`src/tortoise_extended/stubs/tortoise-stubs/models/__init__.pyi:45-62`) and
    `Model` declares no nested `Meta` (`:67+`), so `cls._meta.timescale` is
    `reportAttributeAccessIssue` and `cls.__dict__["Meta"]` is untyped. A typed read needs a
    `TypedDict` plus a `cast` at each site — allowed, but it is per-read ceremony that a ClassVar
    does not need.
  - **Verdict:** not viable as a replacement for the ClassVars (no inheritance, no validation,
    two config surfaces, a cast per read). It would only be worth revisiting if a *runtime*
    consumer needed to read the config from outside the model class, which nothing does.
- **D9 — parked.** Splitting `BaseNode`'s forced `name` field into a `NamedNodeMixin` was
  discussed but **not selected**; it stays a parked low-priority row.
- **D10 — the sample "latest" name (2026-11-23, user decision).** `SampleMixin.latest(stream)`
  as originally specced shadows `Model.latest(*orderings)` — the inherited sync classmethod that
  returns `QuerySetSingle` — so every sample model lost the ORM helper and a generic call like
  `await Event.latest("created_at")` silently changed meaning. Renamed to
  `latest_for_stream(stream)`, matching the existing `latest_per_stream`; `Model.latest` stays
  intact and the method needs no `@override` / pyright suppression.

### H.3 Phases → TODOs

| Phase | TODO | Depends on |
|---|---|---|
| P1 node ergonomics | `NODE-ERGO` (`add_child`, `root`/`is_ancestor_of`/`is_descendant_of`, `NodeTree` + `to_tree`) | — |
| P1 subtree move | `NODE-MOVE-TO` (`move_to` only — the TOCTOU/locking piece, split out) | `NODE-ERGO` (same file) |
| P1 node↔edge | `NODE-EDGE-HYBRID` (`edge_model`, `connect`/`disconnect`/`neighbours`) | `NODE-MOVE-TO` (same file) |
| P2 lifecycle | `LIFECYCLE-EXTENSIONS` (`ensure_extensions`, `SetupError`, `SetupReport`) → `LIFECYCLE-SETUP` (`setup()` fan-out) | — |
| P3 hybrids | `UNIFIED-NODE` (`BaseUnifiedNode`) → `NODE-SOFTDELETE` (`BaseSoftDeleteNode`) | `NODE-ERGO` |
| P4 facade | `GRAPH-FACADE` (`Graph`) | `NODE-EDGE-HYBRID` |
| P5 streams | `SAMPLE-RECORD-LATEST` → `SAMPLE-GAPFILL` | — |
| P6 declarative | `TIMESCALE-META-SPIKE` → `TIMESCALE-META-IMPL` | `SAMPLE-*` |
| P7 docs | `DOCS-ERGO` | all of the above |

**Status 2026-11-23:** `NODE-ERGO` (2964) is shipped (`add_child(*, using_db=None)`,
`root`/`is_ancestor_of`/`is_descendant_of`, `NodeTree`/`to_tree`; the `using_db` widening
landed in `1910d44`). `NODE-MOVE-TO` (2977) is shipped in `c6f5711`:
`NodeMixin.move_to` implements D2's mandatory two-statement shape, sorted-pk
`select_for_update()` lock order, and the recursive-CTE descendant materialisation
(`_descendant_ids`, `UNION` so a pre-existing data cycle terminates) with the TOCTOU
window documented in the method docstring and `docs/api/models.md`. `NODE-EDGE-HYBRID`
(2965) is shipped too: `NodeMixin.edge_model` (duck-typed, never imported by
`models/node.py`) plus `connect` / `disconnect` / `neighbours`, with
`NodeMixin`'s remaining file contention now free for `NODE-SOFTDELETE` (2968).

**Bulk and save invariants (3011 + 3012, 2026-11-23).** `bulk_create` /
`bulk_update` now raise on both hierarchy bases. Measured before the fix:
`bulk_create`ing two children of a node left `depth=0` (want 1) and the
parent's `child_count=0` (want 2), with no exception. `NodeMixin` and
`BaseHierarchyModel` each gained a `bulk_add_children(parent, rows)` that
derives `parent_id`/`depth`/`is_root`/`child_count` (and `path` for ltree),
inserts the level in one transaction and bumps the parent counter once; the
rows go in one at a time because tortoise's `bulk_create` returns no
database-generated keys and the next level needs them. 3012 took option
**(b)**, extended to `NodeMixin`: `save()` refuses a *persisted* `parent_id`
change (`GraphError` / `HierarchyError`, naming `move_to()`), because a
single-row save cannot shift descendant depths or update `is_root` — the same
drift class on both bases. Option (a) was rejected: recomputing the path in
`save()` duplicates `move_to`'s cycle guard outside a transaction, which is
exactly the TOCTOU shape 2977 documents. A partial `save(update_fields=[...])`
that omits `parent_id` still writes through.

**Repair and parity (3013 + 3014, 2026-11-23).** `BaseHierarchyModel.rebuild_paths()` and
`NodeMixin.rebuild_derived()` (both `*, namespace: str | None = None`) recompute the affected
tree in dependency order and return the number of rows changed — the escape hatch for rows
written outside the library. `NodeMixin.validate_node()` mirrors `validate_hierarchy()`
(`list[str]`, empty when clean) and checks one node's invariants: `depth`, `is_root`,
`child_count`, parent namespace and the parent chain. Shipped `d834fd9` / `d3801a6`; both
shared-list rows still read `pending` afterwards and were closed on 2026-11-23 after the
symbols were re-read in the tree.

**Security rows from 2976, 2026-11-23.** 2981 + 2985 (Docker) and 2986 + 2987 (credentials) are
shipped in `2b33972` / `b854059`: the Postgres init SQL is generated from `\getenv` +
`format(%I/%L)` + `\gexec` (measured end to end with `DB_USER_1=we"ird'user`), both source
dependencies are pinned to full shas with a build-time format check *and* a post-checkout
`git rev-parse HEAD` assertion, Redis AUTH is mandatory (entrypoint exits non-zero; compose
`${…:?}`), and `POSTGRES_PASSWORD` / `REDIS_PASSWORD` ship as `CHANGEME` with compose refusing
an empty value. `REDIS_PASSWORD` also gates the live cache tests (`tests/_redis_env.py`
authenticates and percent-encodes), so the three cache modules skip — visibly — when the secret
is absent. 2963 (SQLite doc claims) was already resolved by `4bd5d8c`; measured, not assumed.

**P2 lifecycle, P3 first hybrid, P5 streams — shipped 2026-11-23.** `LIFECYCLE-EXTENSIONS` (2966,
`f8e8dd6`) adds `ensure_extensions()` / `EXTENSIONS` / `SetupReport` / `SetupError`;
`LIFECYCLE-SETUP` (2978, `62fb090`) adds `setup()`, whose ordering is pinned by measuring that the
reversed order raises (`create_hypertable` before `generate_schemas` →
`TimescaleError` naming the partitioning column). `UNIFIED-NODE` (2967, `c72c161`) ships
`BaseUnifiedNode`, with one measured correction to that row: `NodeMixin.__init_subclass__` returns
early for abstract bases (`models/node.py:233-234`), so the index guard bites *concrete*
subclasses, not the abstract base — the base redeclares the index as documentation.
`SAMPLE-RECORD-LATEST` (2970, `57fe354`) ships `record()` / `downsample()` and the renamed
`latest_for_stream()` (D10); `at=None` follows D7 — the value is omitted only when the time column
carries a non-`None` `default`, otherwise the call raises. `SAMPLE-GAPFILL` (2971, `6af5206`) ships
`gapfill()` over `time_bucket_gapfill` with `locf` / `interpolate` / no fill: `start`/`end` are
required because TimescaleDB derives the synthetic buckets from the range, unlike `downsample()`
which infers them. Two follow-ups were filed out of these
rows rather than folded in: `LIFECYCLE-SETUP-EXPORT` (3021 — `setup` was public in
`tortoise_extended.lifecycle` but not re-exported from the top-level `__init__.py`; shipped
`227f77b`, so `from tortoise_extended import setup` is the documented entry point), and `3010`,
which needs one `pyproject.toml` line the user has agreed to add (the tool-level edit denial stands;
do not work around it).

**P3 second hybrid and P4 facade — shipped 2026-11-23.** `NODE-SOFTDELETE` (2968, `b9e4f35`)
composes `BaseSoftDeleteModel` with `NodeMixin`: instance and queryset deletes both hide the whole
live subtree in one transaction, `restore()` mirrors it, and `child_count` counts **live** children
throughout (internal counters are zeroed on delete and recomputed from live children on restore —
leaving them intact double-counts a partial restore). The subtree walk is an ORM loop, not raw SQL,
and the CTE builders' `deleted_at IS NULL` auto-filter is pinned by a test rather than inherited
silently. `GRAPH-FACADE` (2969) shipped in `c57344e`; see the search-signature note above.

**`GRAPH-FACADE` search signature (2026-11-23, planner decision).** The row specced`search(vector, *, k, max_hops, metric, min_distance)` with no seed, but `GraphVectorSearch` is
graph-scoped by construction — its constructor takes `seed_id` and `max_hops`
(`expressions/graph_vector_search.py:115-175`) and `search()` takes no arguments — so a seedless
facade method cannot be composed without new SQL, which the row forbids. The facade therefore takes
`seed` as a **required** node instance and states in its docstring that it has no vector-only mode;
`k` maps to the underlying result limit. The worker spun on this gap for several minutes, which is
why the decision is recorded here rather than left to the next reader. Shipped `c57344e` —
`Graph` (481 lines), 15 tests, `docs/api/graph.md`; the constructor also validates
`edge_type_field` eagerly, so an edge model without an edge-type column is rejected at
construction instead of at the first `neighbours(edge_type=...)` call.

**P7 docs — shipped 2026-11-23.** `DOCS-ERGO` (2974, `703b008`) closed the reference against the
shipped surface: the four new modules added to the AGENTS.md and README layout trees (plus the
long-missing `expressions/fusion.py` in README), an ergonomics method table for `BaseNode`, the
four `SampleMixin` helpers in `timescale.md`, `Graph.search` in `graph-vector-search.md`, and the
two new bases / soft-delete queryset / lifecycle exports in `index.md` and `guides/llm-reference.md`.
The AGENTS.md §Testing drift the row expected (`test_pathfinding.py`, `test_graph_traversal.py`)
was already gone — measured before editing. Every documented symbol was checked importable, and
nothing describes `Meta.timescale`, which D8 cancelled.

**Gate after the ergonomics slice (2026-11-23):** ruff clean, basedpyright **0 errors, 0 warnings**
(the last one, `cache/base.py:173`, was closed in `73aa766`), full suite **1711 passed, 13
skipped** against
`tortoise_test_push` — the 13 are the 12 live-Redis cases (AUTH secret absent in this worktree) plus
the `test_all.py` aggregator. Baseline before this slice was 1563 passed.

**PAGINATION slice (3043, `1fd2e95` + `5446be1`).** Tier 3 item 10, user-selected on 2026-11-23.
`pagination.py` ships a frozen `slots` dataclass `PageInfo[T: Model]` (`items`, `page`, `page_size`,
`total`; `total_pages` / `has_next` / `has_prev`) and `async paginate(queryset, page, page_size)` —
one `COUNT(*)` plus one `offset((page - 1) * page_size).limit(page_size)` fetch, `ValueError` naming
the argument and the received value below 1, and a page past the end returning `[]` with the true
`total` instead of raising. `QuerySet.paginate` is **patch site 5**, same identity contract as
sites 1-2 (absent → install, ours → no-op, foreign → `PatchConflictError`). A dataclass, not a
msgspec `Struct`: the payload is hydrated model instances, not a wire DTO. Ordering stays the
caller's job and the docstring says why — `OFFSET` without `ORDER BY` is not a stable page
boundary, since PostgreSQL may order the count query and the page query differently.
Tests (`5446be1`, 35 cases in `tests/test_pagination.py`): page math including the empty set
(`total_pages == 0`) and the past-the-end page, validation that would fail with a connection error
if the checks ever moved below `count()`, patch identity / idempotency / foreign conflict with the
foreign object restored in the test, and a live walk over `tortoise_test_pag` asserting the pages
are disjoint and cover every row, `total` honouring a filter rather than the table, and paged slices
concatenating to exactly `order_by(...).limit(total)`. Measured: `pagination.py` at **100 % line
and branch**, and a floor-division mutation of `total_pages` turns 13 cases red. Full suite
**1750 passed, 13 skipped** (the ergonomics figure above measures **1715** without this module);
ruff clean; basedpyright **0 errors, 0 warnings, 0 notes**.

**PG FIELDS slice (3044 + 3045, `e29e42e` + `7bc184f`).** Tier 2 item 5 remainder, user-selected
2026-11-23. Four field classes, no patch site: `InetField` (`inet`), `MacAddrField` (`macaddr`),
`MacAddr8Field` (`macaddr8`), `CitextField` (`citext`). Three measurements changed the shape the
rows assumed:

- **`inet` decodes to an interface object.** asyncpg returns `ipaddress.IPv4Interface` /
  `IPv6Interface`, not `IPv4Address`, so the obvious `isinstance(value, IPv4Address | IPv6Address)`
  read branch never fires and `ip_address(<interface>)` raises. The shipped read path normalises: a
  full-length prefix is the host address and is returned as one, a shorter prefix is a real
  interface value and raises `ValueError`; interface strings are refused on write. The typeshed
  `IPv4Interface`/`IPv6Interface` classes do not declare `prefixlen`/`max_prefixlen`, so the guard
  reads them through `.network` (that was 2 errors + 1 warning until fixed).
- **Two classes, not one.** `macaddr` and `macaddr8` differ only by octet count, but `SQL_TYPE`
  must stay a plain class attribute here (row 2110: a `@property` there produced 14 basedpyright
  errors), so they share a private concrete base and each declares its own `SQL_TYPE`. Accepted
  input is colon, dash or dotted-Cisco spelling, normalised to lowercase colon form on both sides of
  the round-trip; a wrong octet count or bad hex raises `ValueError` naming the value.
- **`citext` has no length modifier.** `max_length` (default 256) is a Python-side guard in
  `to_db_value`, the same device `LTreeField` uses. The extension is now in
  `docker/postgres-ext/scripts/00-extensions.sql`, but that only applies to a fresh volume — the
  live volume predates it (recreating it is 3042, still blocked on the css-mcp socket-dir row), so
  the tests issue `CREATE EXTENSION IF NOT EXISTS citext` themselves.

Tests (`7bc184f`, 51 cases in `tests/test_inet_macaddr_fields.py` + `tests/test_citext_field.py`):
column types read back from `information_schema` (`inet` / `macaddr` / `macaddr8` /
`citext`, not `text`), address objects out of the driver, `ORDER BY` on the `inet` column ordering
numerically rather than as text, every accepted MAC spelling, the citation of rejection paths, and
citext equality / uniqueness / `icontains` measured against PostgreSQL rather than assumed.
**Known gap (row 3051):** no test drives a short-prefix interface object through the read path —
reaching that branch needs a raw-SQL insert, so it is defensive and currently unpinned.

Full suite **1809 passed, 13 skipped** (the 12 live-Redis cases plus the `test_all.py` aggregator);
ruff clean; basedpyright **0 errors, 0 warnings, 0 notes**. Re-measured baseline for this commit
line: `c08af17` collects **1771** (1758 passed), so the pagination note's "1750 / 1715" figures above
are **8 low** — the same unexplained drift the earlier note flagged, now measured rather than
guessed.

**FTS slice (3046).** Tier 2 item 6 was written when the roadmap assumed `HybridSearch` was the only
FTS surface. Measured 2026-11-23: tortoise-orm 1.1.x ships the entire stack upstream —
`TSVectorField(source_fields, config, weights, stored)` generating
`GENERATED ALWAYS AS (TO_TSVECTOR('english',COALESCE(...)) || ...) STORED`, the `SearchVector` /
`SearchQuery` / `SearchRank` / `SearchHeadline` / `Lexeme` expressions, the `@@` path through
`filter(<col>__search=...)`, and GIN/Brin/Hash/SpGist/Bloom index types. So the row became a
documentation row: `docs/api/full-text-search.md` records the working shapes plus four measured
traps that make the library look broken — a generated column without `config=` fails DDL with
`generation expression is not immutable` (one-argument `to_tsvector` is `STABLE`); `SearchRank`
with a *string* column name wraps it in `SearchVector` and emits `TO_TSVECTOR("search")`
(`function to_tsvector(tsvector) does not exist`), so the stored column needs `F("search")`;
`SearchVector(weight="A")` binds the weight as a `tsvector` parameter and asyncpg rejects the string;
and `ts_rank` is not a match indicator under `~SearchQuery(...)` (the matching rows score 0, the
non-matching rows score > 0 — negated queries belong in `filter(<col>__search=...)`).
`docs/api/hybrid-search.md` now says which half of it is upstream. Docs-only: no Python, so the gate
is untouched.

**ERGONOMICS slice round 2 (3047-3050).** Tier 3 items 7/8/9 plus Tier 4 item 13, user-selected
2026-11-23. Four features, three patch sites between them, all verified against the live
`postgres-ext` cluster before commit:
- **3047 `QuerySet.random()`** (`de826ed` feat, `cabf3bc` tests, 13 cases) — **patch site 6**;
  composes with `filter`/`values_list`/`limit`/`paginate`, leaves `count()` untouched, refuses an
  existing annotation of its alias with `ValueError`.
- **3048 window builders** (`4a96a1b` feat, `8c514ec` tests, 32 cases) — nine builders in
  `expressions/windows.py`, field **names** only; `count_over()` with no field emits `COUNT(*)`;
  `ntile(n < 1)` and non-identifier names raise `ValueError`. The live test run found a real defect
  the probe had missed: a tortoise `F("x")` fell through to iteration and raised `TypeError`
  instead of the documented `ValueError`; fixed in `8c514ec` (guarded `tuple()`), along with a bare
  `order_by="-"` now naming `"-"` rather than the stripped `""`.
- **3049 `distinct_on()`** (`085d7d2`) — no patch site: pypika-tortoise's `Query.distinct()` takes
  no arguments and `QuerySet.distinct()` is a bool, so this is one sanitised statement plus
  hydration through `execute_query_dict` + `Model._init_from_db` (the only supported path, and the
  reason the select list aliases every column to its own db name). `order_by` must lead with the
  `on` columns (PostgreSQL's rule) and defaults to them ascending; ten refused inputs raise
  `ValueError` instead of reaching the server.
- **3050 `VersionMixin`** (`3e48756`) — abstract base, `version` BigInt default 0, guarded
  `save()` as one `UPDATE … WHERE <pk> = $1 AND version = $2` with `version = version + 1` through
  the queryset API (AGENTS.md rule 3, so no raw SQL), rowcount decides the outcome, new exported
  `VersionMismatchError` carries `model`/`pk`/`expected`/`current` and leaves the instance
  untouched. Two findings shaped it: `auto_now` never fires through `QuerySet.update()` (the
  executor converts without an instance), so the mixin stamps it explicitly; and the guard uses a
  **plain** `QuerySet`, which is what makes it work on soft-delete models — `SoftDeleteQuerySet`
  would hide the row from the version check. Bulk paths bypass it by design, documented in the
  docstring, `docs/api/models.md` and the CHANGELOG rather than refused.

**Deviation recorded:** both workers for this round died on the account-wide free-tier quota
(several times, in sequence), so after the user's "Planner implements directly" approval the
planner wrote the four implementations and probed them himself; tests stayed with `css-tester`
except where a quota death left a half-finished module. All three test modules landed:
`cabf3bc` (13), `8c514ec` (32), `9eeea39` (25) and `bc906e8` (15). The distinct_on tester was
killed mid-module and left 16 red cases; finishing it found two real defects — validation ran
after `_model_and_connection`, so an unbound model raised `ConfigurationError` where the docs
promised `ValueError` (split into `_target_model` + `_connection_for`, connection resolved only
just before the statement), and the where-before-grouping case filtered on the *winner* column,
which cannot distinguish the two orders at all (now `value < $1`, where grouping first returns
nothing). Stub-overlay additions were required and are
part of the same commits: `MetaInfo.basetable` / `fields_db_projection[_reverse]`,
`execute_query_dict(Sequence[CoercedValue])`, `Field.generated` / `Field.auto_now`,
`Model._saved_in_db` / `_partial` / `_set_async_default_field` / `_pre_save` / `_post_save`, and a
new `tortoise.timezone` stub. Gate at the end of the round: ruff clean, basedpyright
**0 errors, 0 warnings, 0 notes**, full suite **1920 passed, 13 skipped** (the 13 are the 12
live-Redis cases plus the `test_all.py` aggregator); the first full run caught a missing
`models.__all__` mirror in `tests/test_exports.py` (`9bb3da4`), which is exactly what that guard
exists for.

**Wheel payload (3010, `50910f0`).** The user added the one line —
`exclude = ["src/tortoise_extended/stubs"]` under `[tool.hatch.build.targets.wheel]` — and the
rebuilt wheel was measured: **0 `.pyi` entries**, no `/stubs/` path, `py.typed` still present, 62
entries (the 70 originally counted, minus the 12 stubs, plus the four modules shipped since).
basedpyright still reads the overlay through `stubPath`, so the dev gate is unchanged at 0 errors.
**Cross-repo consequence (appended to css-mcp row 2758):** css-mcp's own `stubPath`
(`pyproject.toml:143`) points into the *installed* `tortoise_extended/stubs`, so its next pin bump
plus `uv lock` leaves that path dangling — decide stubPath there before re-running the db lane.

**Healthcheck (3024, `0c1aa2e`).** The row blamed `${POSTGRES_DB}` for an always-unhealthy
container. Half of that is wrong, and measuring changed the fix: `pg_isready` returns 0 on an
ERROR reply (`pg_isready -d definitely_missing_db` printed "accepting connections", exit 0), so the
app-database coupling never gated liveness — it only logged one FATAL per interval. The real defect
is the **cross-cluster probe**: both stacks publish `.s.PGSQL.5432` into `/var/run/postgresql`, and
inside `postgres-ext` a socket-less `psql` listed css-postgres's databases (`core`, `secrets`,
`testcore`, `testsecrets`) while `-h 127.0.0.1` listed the tortoise ones. The healthcheck now runs
`pg_isready -h 127.0.0.1 -p 5432 -U ${POSTGRES_USER:-postgres} -d postgres`. Verified on a rebuilt
image (full cache hit, 1.9s) in an isolated container: healthy in ~4s, baked command inspected, no
FATAL. `tortoise_test` already exists on the live volume, so the row's create-the-DB half was moot.
The running container is deliberately still on the old image — recreating it before css-mcp 3022
isolates its socket dir would make the restart fight css-postgres for the shared host socket. That
is row 3042.

**Standing TODO verdicts (2026-11-23).** `TORTOISE-STUB-SQL-TYPE` (2110) **cancelled**: declaring
`SQL_TYPE` as a `@property` in `fields/base.pyi` produces 14 basedpyright errors
(`reportIncompatibleMethodOverride`, `reportAssignmentType`) across `fields/__init__.pyi:162,445`
and the six `tortoise_extended` fields that assign `SQL_TYPE = "TEXT" | "ltree" | "inet" | "vector"`.
`SQL_TYPE` is a plain class attribute at runtime (measured: `Field.SQL_TYPE is None`,
`BooleanField` "BOOL", `IntField` "INT", only `CharField` a property), so the attribute declaration
is the truthful one and the PyCharm-native "Missing super method" warning is a PyCharm limitation
for property-over-attribute, not a stub defect. Nothing to change in this repo.

**TODO positions:** NODE-ERGO 2964 · NODE-EDGE-HYBRID 2965 · LIFECYCLE-EXTENSIONS 2966 ·
UNIFIED-NODE 2967 · NODE-SOFTDELETE 2968 · GRAPH-FACADE 2969 · SAMPLE-RECORD-LATEST 2970 ·
SAMPLE-GAPFILL 2971 · TIMESCALE-META-SPIKE 2972 · TIMESCALE-META-IMPL 2973 · DOCS-ERGO 2974 ·
NODE-NAME-SPLIT 2975 (parked → cancelled) · SEC-REVIEW-2026-11-22 2976 ·
NODE-MOVE-TO 2977 · LIFECYCLE-SETUP 2978 · TRACKING-DRIFT-SESSION-JOIN 2979.

Row names are the row titles in the shared list (`NODE-SOFTDELETE` is the P3 soft-delete
hybrid). `TRACKING-DRIFT-SESSION-JOIN` is not an ergonomics row — it records the measured
`todo`↔`session` join drift found while verifying the review (see H.5).

**Serialisation — the real rule.** One writer at a time per shared file:
`models/node.py` (**2995 → 2996 → NODE-MOVE-TO 2977 → NODE-EDGE-HYBRID 2965**, all shipped);
`models/sample.py` (SAMPLE-RECORD-LATEST ✔ 2970 → SAMPLE-GAPFILL 2971); `models/__init__.py` +
top-level `__init__.py` + `docs/api/models.md` (UNIFIED-NODE ✔ 2967 → NODE-SOFTDELETE 2968);
top-level `__init__.py` again for GRAPH-FACADE 2969 → LIFECYCLE-SETUP-EXPORT 3021. The earlier
claim that "P2–P5 are file-disjoint" was **false**: P3's two rows share four files, P5's two rows
share `models/sample.py`, and three rows edit the top-level `__init__.py`.

`models/node.py` is now the worst contention point — four rows in sequence, and the two
`add_child` follow-ups discovered during NODE-ERGO (2995 widens the kwargs to the JSON-capable
alias, 2996 adds `using_db`) must land before `move_to` and `edge_model` so their signatures are
stable first. `_types.py` is repo-wide, so 2995 is gated on the **full** suite, not a subset.

**Size exception (recorded deliberately).** `NODE-ERGO` and the lifecycle row were each
split because they exceeded the single-session size guide — `move_to` alone carries the
locking/TOCTOU design, and `ensure_extensions`/`SetupReport` are separable from the
`setup()` fan-out. Every remaining row is one concern over ≤3 declared files.

### H.4 Deliberately out of scope

Nested-set / closure-table materialisation (adjacency + `RecursiveCTE` is the design),
pandas/DataFrame export (new dependency), sync wrappers (AGENTS.md rule 5), and **hard-delete**
cascade (the orphan policy is deliberate and documented — subtree soft delete is in scope as
`NODE-SOFTDELETE`).

### H.5 Review verdict and the corrections it forced (2026-11-22)

A `css-review` Track 2 (plan) + Track 3 (TODO batch) pass returned **HOLD — do not dispatch**
with 8 HIGH findings. All eight were re-verified against source before acting (AGENTS.md
"never trust an audit report's severity blindly") and all eight were real. Corrections applied
to this section and to the rows:

| # | Finding | Correction |
|---|---|---|
| H1 | The batch is orphaned: `todo.session_id` names a session absent from `session`, so the documented `todo`↔`session` join returns zero rows | Escalated to `TRACKING-DRIFT-SESSION-JOIN` (2979) — measured **1266** orphaned rows, and **no** `session` row exists after 2026-09-24, so this is wider than one batch. `css_todo_*` still resolves the owner; the raw-SQL bootstrap in AGENTS.md is the broken path |
| H2 | "P2–P5 are file-disjoint" was false (P3 pair shares 4 files, P5 pair shares `models/sample.py`, three rows edit the top-level `__init__.py`) | Replaced with an explicit one-writer-per-file serialisation rule (H.3) |
| H3 | D3 said an absent parent raises `GraphError`; the TODO said it becomes a root | Decided **promotion** (a `descendants()` slice must be renderable) — D3 and the row now agree, and the case is asserted |
| H4 | `move_to`'s stated shape never wrote the moved node's own `parent_id` | Split to `NODE-MOVE-TO` (2977) with the mandatory **two-statement** shape: self `UPDATE` then descendant bulk `UPDATE` |
| H5 | `root()` as "last of `path_to_root()`" returned self (`path_to_root` sorts ascending) | Fixed to index `[0]`, with an assertion |
| H6 | `setup()` ordered per-model DDL before `generate_schemas()` | Ordering fixed: extensions → `generate_schemas()` → per-model `setup()`; the row's acceptance test is the ordering proof |
| H7 | The import-order assertion inside `setup()` cannot fail, and named the wrong sentinel | Removed from `setup()`; the flag lives on `tortoise.filters`, and `tests/test_import_order.py:54-60` already covers the contract |
| H8 | Two of three named pytest paths in `GRAPH-FACADE` do not exist | Replaced with `tests/test_graph_integration.py` + `tests/test_graph_traversal_struct.py` |

Also folded in from the MEDIUM/LOW set: `add_child` must not double-bump `child_count`
(`NodeMixin.save()` already does); `move_to` needs a deterministic lock order and an explicit
descendant predicate (TOCTOU is documented, not hidden); `Tortoise.apps` can be `None` and
`get_models_iterable()` is the right accessor; `TimescaleConfig` is now defined by the row that
uses it; `record(at=None)` had no guaranteed behaviour (tortoise-orm 1.1.x has no `auto_now`);
one "mandatory start/end" error path was unreachable (`TypeError` first); `NODE-SOFTDELETE` now
covers the queryset path and states the `child_count` invariant instead of deferring it;
`DOCS-ERGO` gained five missing surfaces; `NODE-NAME-SPLIT` was set to `cancelled`.

**Design-level consequence worth naming:** the ltree `move_to` cannot be "mirrored exactly" —
an adjacency list has no path column, so the cycle guard must materialise the descendant set
from unlocked rows. That is a genuine TOCTOU window, documented in D2 rather than papered over.

**Also measured during verification:** AGENTS.md §Testing lists `tests/test_pathfinding.py` and
`tests/test_graph_traversal.py`; neither exists. Recorded in `DOCS-ERGO` for correction.

## I. External adoption assessment — triage (2026-11-23)

An unsolicited third-party review of the library arrived (adoption-oriented: "what would make
this the go-to foundation for hybrid RAG / GraphRAG"). It is recorded here with a verdict per
item, because roughly half of it is **already planned** in §H, one item is **factually wrong**,
and one is a **doctrine reversal that only the user can decide**. Nothing below is scheduled
until the scope question is answered.

### I.1 Already covered by §H (no new work)

| Assessment ask | Already |
|---|---|
| "clean registration API instead of silent import-time side effects" | `LIFECYCLE-EXTENSIONS` (2966) + `LIFECYCLE-SETUP` (2978) — `ensure_extensions()` + `setup()`. Note: a `register()` **cannot** replace the import-time patches; the patches must be live before any model class is imported (AGENTS.md rule 1), so `setup()` is additive, not a replacement |
| "patch applied / not-applied runtime checks" | partially `LIFECYCLE-SETUP`; the *guard-identity* half is now `PATCH-GUARD-IDENTITY` (2988) |
| "soft-delete + graph traversal consistency" | `NODE-SOFTDELETE` (2968) — subtree semantics + the `child_count` invariant |
| "batch-friendly traversal / pathfinding" | `GRAPH-FACADE` (2969) |
| "improve type stubs / pyright experience" | `STUBS-RUNTIME-DEP` (2991) — the overlay vs the PyPI stub package question |
| "documentation is the weak point" | `DOCS-ERGO` (2974), which already carries the five surfaces the Track 2/3 review found missing |
| "keep the Redis extra optional" | already true — `[project.optional-dependencies].redis` |
| "make Meta.indexes inheritance work or document it loudly" | needs a measurement first — see I.4 |

### I.2 Factually wrong or already true

- **"Deprecate old aliases (`BaseGraphNodeModel` → `BaseNode`)"** — the aliases are *already*
  documented deprecated (`models/graph_node.py:32`, `models/event_stream.py:78`). The genuine
  gap is narrower: they carry a `.. deprecated::` docstring but emit **no `DeprecationWarning`**,
  so nothing fails or warns at runtime. That is a small, real follow-up — see I.4.
  (Stream side superseded by §P and §R, 2026-12-21: the stream alias is renamed
  `BaseTimeSeriesModel`, un-deprecated, old names removed; `BaseGraphNodeModel` keeps its warning.)
- **"contribute VectorField/filters upstream so the extension shrinks"** — not a code task in
  this repo; it is a relationship/roadmap matter and cannot be scheduled as a TODO here.
- **"more comprehensive test suite against real Postgres + pgvector + Timescale"** — the suite
  already runs **1412 passed / 1 skipped** against live PostgreSQL 18.7 + pgvector 0.8.6 +
  TimescaleDB 2.29.2 + Redis (measured 2026-11-22). The gap is not coverage breadth.

### I.3 The one doctrine reversal — user decision only

**"Lower the Python floor to 3.11 or 3.12."** Verified: `requires-python = ">=3.14"` is this
library's own choice, **not** inherited — `tortoise-orm` itself declares `Requires-Python:
>=3.10`. So the assessment's premise is correct and the floor is technically movable.

But lowering it would reverse the repo's stated doctrine and break its tooling: PEP 695 type
parameters, bracketless `except`, t-strings and the `css-py314-devel` skill all assume 3.14, and
`[tool.basedpyright] pythonVersion` is pinned to 3.14. This is a **product decision, not a bug
fix** — it is not scheduled here and must not be inferred from the assessment.

**Decided 2026-11-23 (user ruling): keep `requires-python >= 3.14`.** The adoption cost is
accepted; PEP 695, t-strings, bracketless `except` and the 3.14 basedpyright pin all stay. Do
not reopen this from an adoption critique alone — it needs an explicit instruction.

### I.4 Genuinely new, not covered anywhere (candidate TODOs — NOT yet filed)

Ordered by value/cost. None of these is in the shared list.

1. **Fusion utilities** — reciprocal rank fusion (RRF), weighted score combination, diversity
   re-ranking, layered over `GraphVectorSearch` / `HybridSearch`. Small, self-contained, and the
   highest ratio of usefulness to risk on this list. No such code exists today (grep: no
   `reciprocal_rank` / `rrf` / `fusion`). → **FILED as `FUSION-UTILITIES` (2992).**
2. **Tortoise-version compatibility guard** — a clear error at import when the installed
   `tortoise-orm` is outside the tested range, instead of a silent patch miss. Pairs with 2988.
   → **FILED as `TORTOISE-VERSION-GUARD` (2993).**
3. **Runtime `DeprecationWarning` on the alias bases** — completes the deprecation the
   docstrings already announce. **Caveat measured 2026-11-23:** `models/graph_node.py:34-37`
   explicitly states the alias "emits no runtime warning" — this is a *documented decision*, so
   changing it is a deliberate reversal, not a fix. → **FILED as `ALIAS-DEPRECATION-WARNING`
   (2994), low priority.**
4. ~~**`Meta.indexes` inheritance**~~ — **already solved, no TODO.** Measured 2026-11-23:
   `NodeMixin.__init_subclass__` (`models/node.py:146-170`) raises `NotImplementedError` at
   class-creation time when a concrete subclass omits `Meta.indexes`, with a message naming the
   re-declaration requirement. That *is* the "document it loudly" ask, enforced rather than
   described.
5. **Batch traversal API** — multi-source/multi-target traversal in one round trip. (Deferred.)
6. **Benchmarks** — `GraphVectorSearch` / `HybridSearch` / traversal vs pure SQL, with HNSW
   tuning notes (m, ef_construction, ef_search, rebuild thresholds). (Deferred.)
7. **Observability hooks** — query logging and slow-graph-expansion warnings. (Deferred.
   Superseded 2026-12-23 by the user's SOTA-harness directive — design-first row 4931, OD-15,
   §AD; cost/latency guardrails split to row 4930, OD-14.)
8. **Embedding-library thin helpers** — no hard dependency. (Deferred.)
9. **Worked examples** — vector-only, hybrid vector + 1-hop, and a full lightweight GraphRAG
   (entities + relations + optional communities). (Deferred.)
10. **Entity resolution / dedup** (exact + embedding + optional LLM confirm) and
    **community detection** (Leiden / k-core integration points) + a `CommunityReport` model.
    This is the largest item by an order of magnitude and is arguably a **separate library**;
    it should not be smuggled into an ergonomics release. (Deferred, deliberately.)
11. **Contribution guide + public roadmap**. (Deferred.)
12. **HNSW knob picker** (`hnsw_tuning`) — pure computation beside `HNSWIndex`, no UI: inputs are
    row count / dimensions / metric / recall bias; outputs `m` (pgvector's 2–100, shrinking as the
    table grows so the graph does not balloon), `ef_construction` (≥ 2×`m`, clamped 4–1000),
    `ef_search` (a **session** setting on the querying connection, not part of the index, ≥ k), a
    storage split (float32 vectors vs graph overhead ≈ `n × m × 8` bytes), the `CREATE INDEX`
    DDL and the equivalent `HNSWIndex(...)` snippet, and an explicit "a sequential scan is
    probably faster" verdict below a row threshold. Overlaps item 6 (documentation of the same
    three knobs) but is executable. **Parked 2026-11-23 by user choice — no TODO filed.**

**Scope ruling 2026-11-23 (user):** items 1–3 filed; item 4 closed as already-solved; items
5–11 deferred until the §H ergonomics build-out ships. Item 12 was described by the user later
the same day and parked under the same ruling (plan-only, not filed).

### I.5 Reconciliation with the v0.2.0 task prompt (2026-11-23)

The user then delivered a standalone "Release v0.2.0 — Fusion Utilities + Correctness Fixes"
prompt. It covers the same three items, so nothing new was filed; three points where it
contradicts the repo were settled by measurement and an explicit ruling:

| Prompt says | Repo says | Ruling |
|---|---|---|
| "Full type hints (`from __future__ import annotations`)" | `css-py314-devel` bans it; §I.3 keeps PEP 695; `src/` has **zero** occurrences (only 3 test files) | **Repo doctrine** — no future import; PEP 695 + native annotations. Deferred evaluation is already the 3.14 default, so the import is a no-op anyway |
| `diversity_rerank` = "MMR-style or greedy … optional similarity callable" | Row 2992 had filed a deterministic group-cap and excluded MMR | **Full MMR with a *required* `similarity` callable** — user ruling. Signature carries `lambda_`, deterministic tie-breaks, `O(n²k)` documented; no embedding dependency |
| `weighted_score_fusion(..., normalization=Literal["minmax","zscore","none"], weights=None)` | 2992 had `weighted_scores(rankings, weights, normalise=bool)` | **Prompt signature adopted** — strict superset; row 2992 rewritten |
| "Deprecate old aliases (`BaseGraphNodeModel` → `BaseNode`)" + names `BaseGraphEdgeModel` | `BaseGraphEdgeModel` is a **live** class, not an alias (`models/graph_edge.py:130`); the deprecated pair is `BaseGraphNodeModel` + `BaseEventStreamModel` | Corrected — never warn on `BaseGraphEdgeModel` |
| "Investigate `Meta.indexes` inheritance thoroughly … strengthen docs + test" | Already enforced at class-creation in **three** bases (`node.py:144`, `graph_edge.py:130`, `hierarchy_model.py:185`), tested (`test_node_mixin.py:135,145,152` incl. the `Meta.indexes = ()` opt-out), documented (README:138-139) | **Closed, zero work** — wider than §I.4 item 4 recorded (which cited only `node.py`) |
| `packaging` for the version guard | In `uv.lock` **transitively only**, not declared | **Manual parse** — an undeclared dep would violate "zero new runtime dependencies". `tortoise.__version__` measured real (`1.1.9`) |
| "Release v0.2.0" | `pyproject.toml` is `0.1.0` | **No bump this batch** — user ruling; versioning/tagging stays separate |

`BaseGraphNodeModel`/`BaseEventStreamModel` have ~15 subclasses across 8 test files; because
`filterwarnings = ["error"]`, a `DeprecationWarning` from `__init_subclass__` fires at
**collection** time, so 2994's real cost is a test migration, not a two-line `warnings.warn`.
User confirmed proceeding anyway (the documented "emits no runtime warning" decision is
deliberately reversed).

> **Superseded in part, 2026-12-21 (§P, §R):** the stream alias `BaseEventStreamModel` is
> renamed `BaseTimeSeriesModel` (§P named it `BaseLiveStreamModel`, §R corrected the name to
> time-series), un-deprecated, and the old names removed — the `__init_subclass__` warning no
> longer applies to the stream side. `BaseGraphNodeModel` keeps its `DeprecationWarning`.
> Historical rows above keep the old name as history.

**Shipped 2026-11-23** — items 1 and 3 of §I.4 are done, item 2 in flight:

| Row | Commit | What landed |
|---|---|---|
| `FUSION-UTILITIES` (2992) | `38c72f9` | `expressions/fusion.py` — RRF, weighted fusion (minmax/zscore/none), greedy MMR with a caller-supplied similarity callable, and two adapters (`ranking_from_hits`, `scores_from_hybrid_rows`); exported from both `__all__`s; 45 tests; `docs/api/fusion.md` |
| `ALIAS-DEPRECATION-WARNING` (2994) | `eeebe39` | `DeprecationWarning` from `__init_subclass__` at `stacklevel=3` on both aliases; 13 test classes migrated to `BaseNode`/`BaseSample`, 2 kept on the aliases under explicit `pytest.warns` |
| `TORTOISE-VERSION-GUARD` (2993) | `a710b82` | `_check_tortoise_version()` runs before the first patch; manual version parse (no `packaging`); `TortoiseVersionError` / `PatchConflictError`; identity guards on `VectorField` + the three index types — folded with `PATCH-GUARD-IDENTITY` (2988) in one pass over `__init__.py` |

**v0.2.0 is fully shipped.** Gate at `a710b82`: ruff clean, basedpyright **0 errors / 1 warning**,
full suite **1526 passed, 1 skipped**. Two defects found by planner review rather than by the
workers: `diversity_rerank` contradicted its own docstring at `lambda_=0.0` (first pick was input
order, not max relevance), and the fusion module initially introduced four new basedpyright
warnings, which AGENTS.md forbids.

**Remaining from §I.4 is item 2's sibling**: the `2980` cagg injection fix (HIGH) ships `pglast`
as a hard dependency — decided 2026-11-23, with the cp314 manylinux wheel measured as real. Its
validator replacement is the last security item of the review batch.

### I.6 Production-readiness slice — prompt reconciliation (2026-11-23)

A second external prompt ("production-readiness slice") arrived written against a stale snapshot.
Nine of its claims contradict the tree; each was measured, then either settled by best practice or
put to the user. The rule the user set for this pass: **do not follow the prompt blindly — ask, or
apply production-readiness judgement.**

| # | Prompt claim | Reality | Resolution |
|---|---|---|---|
| 1 | `from __future__ import annotations` on every new module | `src/` has zero; PEP 649 makes annotations lazy on 3.14 by default | **Rejected** — the import would re-stringify and is a no-op for the gate. User: "deprecated, we don't use that" |
| 2 | "gate of roughly 1010 passed, 1 skipped" | Actual 1538 / 1 | Use the measured count; AGENTS.md forbids stale numbers |
| 3 | Add `.github/workflows/ci.yml` (H1) | No `.github/` | **Won't fix** — user: "wont be executed on github". Local CLI gate is the accepted control |
| 4 | New runtime dependencies out of scope | `pglast` added as a hard dep for 2980 | Accepted by prior ruling; pin **bounded `<9`** because the code depends on its AST |
| 5 | "Fusion does not exist — do not add" | Shipped `38c72f9` | Read as "add no more" |
| 6 | "`UnifiedIdModel` is still todo" | Exists (`models/unified.py:51`), exported, documented | Stale |
| 7 | "`bulk_copy` is private to `BaseEventStreamModel`" | `bulk_insert` is public on `SampleMixin`; the event-stream base is a deprecated alias | plan.md entry corrected (`a949927`) |
| 8 | A subclass omitting `Meta.indexes` shows them "absent" | The base **raises `NotImplementedError`** at class creation; `indexes = ()` opts out | Test the raise, not absence |
| 9 | H4: codec "only at import" | `AsyncpgDBClient.create_pool` is already patched per connection | H4 structurally satisfied; a proof test remains |

**Decisions recorded:**

- **CI — won't fix.** The repo is not executed on GitHub; building a workflow is dead work. Row
  3002 cancelled. The Dockerfile compiles pgvector + TimescaleDB from source (15–25 min first
  build), which is why a full-stack CI was never cheap.
- **`pglast` pinned `>=8.9,<9`** — the validator depends on `SelectStmt`, `RangeVar`,
  `referenced_relations` and scanner token names; an unbounded pin lets a parser major break the
  security fix silently. AGENTS.md §Dependencies updated (it had been missed).
- **Docker pins repinned** to full SHAs: pgvector `159b79aa…`, TimescaleDB `4a77ff5c…`. Versions
  unchanged; base image digest untouched; image build is the verification step and was not run.
- **M2 (opclass/filter mismatch)** — document + consistency test (user ruling), not document-only.
  `docs/api/indexes.md` now carries the operator column and the silent-seq-scan warning; a test
  keeps the table honest (row 3009).
- **H3 (soft-delete vs CTE)** — auto-filter when `deleted_at` is in `_meta.fields_map`, in both
  the anchor and recursive terms, for nodes and edges; no new flag. Models without the column
  must emit byte-identical SQL.
- **No version bump** — 0.1.0 is untagged and unreleased, so a behaviour change inside it needs a
  CHANGELOG entry, not a bump.

**Shipped 2026-11-23 (this slice so far):**

| Commit | What |
|---|---|
| `aa6baf1` | 2980 — cagg validator rewritten on `pglast`; +12 tests; `pglast>=8.9` added |
| `d67324b` | pglast bound `<9`; AGENTS.md §Dependencies corrected |
| `0c89953` | pgvector / TimescaleDB commit pins refreshed (full SHAs) |
| `a949927` | plan.md `bulk_insert` entry corrected |
| `456c018` | README import-order/patching section; `Meta.indexes` names all three bases; `docs/api/indexes.md` operator table |
| `e7b8de3` | `CHANGELOG.md` + `CONTRIBUTING.md` |

Gate after `aa6baf1`: ruff clean, basedpyright **0 errors / 1 warning**, **1538 passed, 1
skipped**.

**Slice complete 2026-11-23** — the remaining rows landed:

| Commit | Row | What |
|---|---|---|
| `028e72b` | 3006, 3007, 3009 | codec freshness proof (H4 **confirmed**: a post-patch pool decodes `vector` as `list[float]`), edge-base index guard test, opclass/filter doc-consistency test |
| `fb696aa` | 3003 | soft-delete predicate in all three CTE builders; 56 captured statements diffed byte-identical for models without `deleted_at`; 10 regression tests |
| `2a0ea53` | 3008 | mixed-case `source_table` matches by PostgreSQL folding (the regression `aa6baf1` introduced) |

Two of the tester's tests were **wrong before they were right**: `Comparator` members are enums
(`.value`, not `.strip()`), and `AsyncpgDBClient` needs `connection_name` positionally. Both
failed before reaching their assertions, so the codec proof had been vacuous until fixed.

**H3 behaviour choice (one sentence):** traversal, pathfinding and `GraphVectorSearch` exclude
rows whose model declares `deleted_at`, in both the anchor and the recursive term, for nodes and
edges alike; models without the column generate byte-identical SQL.

**Final gate:** ruff clean, basedpyright **0 errors / 1 warning**, **1563 passed, 1 skipped**.

**H1 is closed as won't-fix** (row 3002 cancelled): the repository is not executed on GitHub, so a
workflow would never run. The local CLI gate is the accepted control.

### I.7 PostgreSQL-only — SQLite removal (ruling 2026-11-23)

**User ruling:** *"everything sqlite in tortoise-extended can be removed. everything that is not
postgres can be removed."* The package advertises PostgreSQL graph/vector capabilities and has no
shipped SQLite code path, so the SQLite harness was a testing artefact that let modules pass
without exercising the backend the library actually targets.

**Measured before any edit:** `grep -rn -i sqlite src/` finds **zero code branches** — only
docstrings (`fields/uuid.py`, `fields/ipv4.py`, `fields/char.py`, `indexes/_dialect.py`,
`models/node.py`) and the typing overlay. So this was never a `src/` refactor: it is the test
harness, the docstrings and the policy text.

**Inventory correction.** The first pass counted 14 affected test modules; three never open a
connection and are *kept*: `test_hnsw_index.py` and `test_indexes.py` use a fake schema generator
with `DIALECT = "sqlite"` to assert the PostgreSQL-only guard, and `test_pgcrypto.py` is a
PostgreSQL module whose only mention is a docstring note. Deleting them would delete the guard
they pin.

**Deletion, not rework.** Anything that only worked on SQLite is deleted, never skipped
(`test_sqlite_blob_roundtrip_decodes_floats`, `test_sqlite_sql_type_is_int`). The remaining
modules are re-pointed to the Docker database using the established integration-module pattern:
module-level `DB_URL` (env override `TORTOISE_TEST_DB`), a `_pg_available()` socket probe behind
`pytestmark = skipif`, `DROP TABLE ... CASCADE` at the module boundary and `TRUNCATE` between
tests — because `sqlite://:memory:` used to provide isolation and teardown for free.

**Scope split (rows):** 2962 umbrella + policy; 3015 cache cluster (4 modules); 3016 graph
cluster (3 modules + 1 deleted test); 3017 models cluster (4 modules + 1 deleted test).

**Consequences:** the suite now needs the Docker stack for every database-backed module, and the
`redis` extra must be installed for `basedpyright` to see a clean `src/` (an un-synced venv
produces three spurious `cache/redis.py` errors). AGENTS.md §Testing, `docs/docker/setup.md`,
`docs/guides/llm-reference.md`, `docs/api/fields.md` and the affected docstrings were corrected
in the same pass.

**Round-2 review (2026-11-23) — verdict and what survived verification.** A `css-reviewer` pass over
`versioned.py` and `distinct_on.py` produced 18 findings; three did not survive measurement and are
recorded here so nobody re-files them:
- *"`distinct_on` hydrates with column names `_init_from_db` rejects"* — the opposite is true.
  `MetaInfo.db_native_fields` is `(db_column, model_field, field)` and `_init_from_db` does
  `_setattr(self, model_field, kwargs[db_column])`, so the helper's `SELECT "col" AS "col"` is the
  exact shape it wants. Measured with a `source_field` model (`sensor = CharField(source_field=
  "sensor_col")`): both fields populated, no stray attributes, the instance saves. The citation of
  `timescale/stream.py:_row_to_model_kwargs` was inverted — that helper maps column → field name and
  its own comment about "mirroring `_init_from_db`" is the questionable one.
- *"a transposed `order_by` reaches PostgreSQL and errors"* — PostgreSQL 18.7 accepts it:
  `DISTINCT ON (a,b) … ORDER BY b, a` returns rows. Measured what the server actually enforces: it
  rejects only when the DISTINCT ON expressions are absent from the ORDER BY list
  (`DISTINCT ON (a) … ORDER BY b` → "must match initial ORDER BY expressions"), and it also accepts
  a strict subset (`DISTINCT ON (a,b) … ORDER BY a`) and no ORDER BY at all. The helper's set
  comparison is therefore correct and actually stricter than the server.
- *"a partial instance without the pk raises `AttributeError` before `IncompleteInstanceError`"* —
  it raises the documented `IncompleteInstanceError`, because `self.pk` is `None` for such an
  instance and the insert branch delegates to upstream's own check. Measured.

What did survive, one TODO each (3066-3079): an unsaved-but-pk'd instance taking the guarded UPDATE
with a defaulted version 0 (measured: the write goes through, other columns untouched — the review's
"every projected field" claim was wrong, but the lock is honest only by luck); `_pre_save` mutating
`auto_now` on the instance before a refused save, contradicting `VersionMismatchError`'s docstring;
`update_fields` accepting an unknown name (`KeyError`) and `[]` (a version-only bump, measured);
`distinct_on(Model.all())` refused on soft-delete models although the docs name that form; the
quote-blind placeholder scan (`where="title <> '$1'"` is refused, measured); `_QUERYSET_CARRIED`
missing `select_for_update`/`distinct`/`prefetch_related`/`only`; `limit=True` reaching the server as
`LIMIT true` (measured `OperationalError`); plus five LOW items (FK payload path, target-type check,
generator `update_fields`, transaction/rollback doc, `use_tz`, `deleted_at` by column, psycopg
backend).

**Round 3 (3066-3071, `7ea80d0`).** The six MEDIUMs the review left, fixed with the user's four
contract decisions taken in one batched question round (all six as one round; 3066 raises instead of
documenting; `update_fields=[]` means "all fields"; the soft-delete target is stripped rather than
dropped from the docs). Both `css-developer` dispatches died on the account-wide quota after writing
their code but before reporting, and the gate was clean on inspection: ruff clean, basedpyright
**0 errors, 0 warnings, 0 notes**, full suite **1922 passed, 13 skipped** — the round changed no
behaviour the 40 existing round-2 cases cover. Verified by probe on `tortoise_test`: unsaved-but-pk'd
save refused with `force_update=True` as the escape hatch; `auto_now` unchanged after a mismatch;
`[]` bumping 1 -> 2 with the rest of the row intact; unknown/M2M `update_fields` both
`OperationalError`; generator accepted; `SDoc.all()` accepted with 1 live row vs 2 with
`include_deleted`; `'$1'`, `$$ $1 $$` and `/* $1 */` accepted while `$0`/`$01` are refused by name;
`select_for_update()`/`distinct()`/`only()` refused. Two doc corrections that came out of measuring:
`order_by` "must lead with the `on` columns" is *this helper's* rule (PostgreSQL 18.7 in fact accepts
a superset — see the round-2 note), and a `--` comment in `where` swallows the `ORDER BY` the helper
appends after it, which the docs now say.

**Round-3 tests (3066-3071, `0865251`).** 16 cases in the two round-2 modules, 56 between them. Two
shapes deviated from the brief, both sound: the relation-refusal case uses a **nullable FK** on the
existing `Plain` table (a forward name `doc` and a back-reference `plains`, no second table or M2M
junction), and the `auto_now` case reuses `TimestampMixin.updated_at` with an explicit
`field.auto_now is True` precondition instead of adding a second auto_now column. The `$1`-binding
case seeds the `u` group newer-but-smaller so filter-after-grouping would pick a different row — the
ordering the earlier fixture could not distinguish. Gate: ruff clean, full suite **1938 passed,
13 skipped**.

**Round 4 (3072-3079, `f9a8ba0` + `7fa61bb`).** The eight LOWs the review left. Both `css-developer`
dispatches died on the account-wide quota again — the `distinct_on` child had written its four fixes,
the `versioned` child only one of two doc notes — so the remainder was finished here and every claim
re-verified by probe on `tortoise_test` rather than trusted.

Shipped: `limit=True` refused by name; a model instance as `distinct_on` target raises `TypeError`
(the helper takes `type[M] | QuerySet[M] | Model` because strict basedpyright folds an
`isinstance(target, type)` check once the union is narrowed, and `callable()` is the wrong
discriminator — a `QuerySet` is not callable); the soft-delete filter resolves the **column** through
`fields_db_projection`; a non-asyncpg client is refused before a statement is built. Versioned: the
rollback/`refresh_from_db()` paragraph.

**Disproved — 3079 (`auto_now` vs `use_tz`).** Tortoise 1.1.9 `DatetimeField.to_db_value` only *adds*
a timezone when `use_tz` is on and the value is naive; it never strips one, so the shipped aware
`localtime()` stamp stores the right instant under both modes (`use_tz=False` round-trips
`07:13:27.552513` instance -> column -> reload, exactly). The briefed fix (`to_python_value(localtime())`
in the payload) was applied, measured, and reverted: the naive value is encoded by asyncpg in the
**host's** timezone (Europe/Berlin, +01:00, against a UTC project), so the row stored `06:13:27Z`
while the instance held `07:13:27`. Direct asyncpg probe: naive `07:00` -> `06:00Z`, aware
`07:00+00:00` -> `07:00Z`. Also corrected a doc claim the dead worker left behind: `Model.get(...)`
returns a `QuerySet`, so it is refused as carried state (`ValueError`), not `TypeError`.

**New finding — 3080 (LOW).** The CTE builders (`graph_traversal.py:151-152`,
`graph_vector_search.py:173-174`, `pathfinding.py:196-197`/`:269`, `_edge_filter.py:22`) still probe
the field **name** and emit a literal `deleted_at`, so a field projected onto that column under
another name gets no filter — `distinct_on` now disagrees with them, and `docs/api/queryset.md` says
so instead of implying they match.

Gate: ruff clean, basedpyright **0 errors, 0 warnings, 0 notes**, full suite **1946 passed, 13
skipped** (56 -> 64 in the two modules; the 8 new items are live-Postgres paths).

**Round 5 (3080).** The disagreement round 4 documented is now gone: `distinct_on`'s column rule
became the shared `expressions/_soft_delete.py::soft_delete_column` and the three CTE builders call
it, so `live_predicate(alias, column="deleted_at")` and `et_clause(..., soft_delete_column=...)`
emit the column the model actually projects. The helper was moved verbatim (AST-compared against
`HEAD`'s private copy: body and signature identical), so `distinct_on` cannot drift.

Measured on `tortoise_test` with real models, four shapes: `deleted_at` field -> `deleted_at`
(SQL byte-identical to `HEAD`), `removed_at` mapped onto the column -> `deleted_at` (was: no filter,
tombstones leaked), `deleted_at` field mapped onto `gone` -> `gone` (was: emitted a column the table
does not have), no such column -> `None` (unchanged SQL).

Two test-double consequences, both fixed in the tests rather than the library: the struct suite's
`_FakeMeta` gained a `fields_db_projection` (a real `MetaInfo` always has one; a `getattr` fallback
in the library would silently disable tombstone filtering), and the two `et_clause` unit tests moved
from the boolean flag to the column argument. A `ruff format` pass was reverted — `HEAD`'s
`graph_traversal.py` was never format-clean, and formatting it produced 45 unrelated line changes in
the row-mapping blocks.

The regression tests live in `tests/test_soft_delete_traversal.py` and pin all four shapes at DB
level: a renamed-field node (`removed_at`) hidden from `descendants`/`ancestors`/`neighbors` and
blocking `shortest_path`; a renamed-field edge not traversed; the renamed field through
`GraphVectorSearch`; and a `deleted_at` field mapped onto `gone` now running (it used to raise
`UndefinedColumn`) and filtering on `gone` on both the node and the edge side. The three API pages
that described the field-name rule (`graph-traversal.md`, `pathfinding.md`,
`graph-vector-search.md`) were corrected with the fix.

Gate: ruff clean, basedpyright **0 errors, 0 warnings, 0 notes**, full suite **1956 passed, 13
skipped** (1948 -> 1956: the 8 new cases are live-Postgres paths).

### I.8 Docker stack — socket isolation, worker pools, pin downgrade (2026-11-24)

**Warnings, root-caused.** `postgres-ext` logged 2 226 `no available background worker slots` /
`failed to launch job` lines. Measured: `max_worker_processes=8` (image default) while
`timescaledb.max_background_workers=16`, and seven databases carry TimescaleDB (`tortoise_test`,
`_life`, `_pag`, `_pg`, `_push`, `_sample`, `_unified`), each with a scheduler plus two jobs — 7 of
8 global slots were consumed before any job could launch. Not a socket conflict. Fixed with
`max_worker_processes=48` + `timescaledb.max_background_workers=24` (headroom for parallel
queries); 0 warnings after recreate.

**Socket isolation (css-mcp coexistence).** `postgres-ext` now mounts and binds
`/var/run/postgresql-ext` (entrypoint re-owns it, `3777`, so a reboot-created root-owned
`/var/run` cannot break startup). css-mcp keeps `/var/run/postgresql-css`; the two stacks no
longer publish `.s.PGSQL.5432` into one host directory.

**Pin downgrade — HIGH, fixed.** Commit `0c89953` ("repin … Version numbers unchanged (0.8.6 /
2.29.2)") repointed TimescaleDB to `4a77ff5c…` (**tag 2.28.3**) and pgvector to `159b79aa…`
(**tag v0.8.5**) and the image was never built in that session. The rebuilt image could not load
the extension against the 2.29.2 data volume (`could not access file "timescaledb-2.29.2"`). Pins
restored to `165b77b9…` (2.29.2) and `8ee86c96…` (v0.8.6), and both checkouts now assert
`git describe --tags --exact-match` (`2.29.2` / `v0.8.6`) so a wrong pin fails the build instead
of shipping silently.

Gate on the rebuilt stack: ruff clean, basedpyright **0 errors, 0 warnings, 0 notes**, suite
**2006 passed, 13 skipped** (12 live-Redis AUTH-gated + `test_all.py`). css-mcp's `css-postgres`
(5433) and `css-redis` (6380) stayed healthy throughout.

## J. Redis-cached field types — design (2026-11-24)

**Scope rulings (user, 2026-11-24):** `BaseDocument`, RAG models and `FileNode` are **out** — §B–§D
are not reused here. A **Redis-cached field type is in scope**, and `def add` is recorded as an
in-session implementation instruction (rule 8 satisfied for this wave). (Superseded in part
2026-12-23: a **generic** document/chunk layer is reopened for tracking as OD-11/row 4925 and
§AD; `FileNode`/Project tree models stay out as "too high-level for this library".)

**Decisions taken in one batched round:**

1. **Both field types ship.** `CachedField` = Postgres authoritative, Redis is a read-through cache
   (fail-open). `RedisPrimaryField` = Redis read-first, the column holds the last **saved** value as
   a real fallback: eviction or Redis loss degrades to the database, but a `cached_set` not followed
   by `save()` is volatile (§J.4).
2. **Explicit async helpers first.** Tortoise field descriptors are synchronous while Redis is
   async, so the first surface is `await`-able module helpers; transparent prefetch on every model
   load is a later, separately-decided phase (J4).
3. **Generic wrapper over any supported scalar field.** One implementation wraps an inner `Field`
   instance; the column contract is **copied** from it (not delegated), and only the cache
   behaviour is new (§J.1).

**Revision 2026-11-24 (post-review).** A Track 3 review of the first TODO batch found six HIGH
contract errors, each re-verified against `tortoise/fields/base.py`, `tortoise/migrations/writer.py`
and `cache/{base,redis}.py`: `describe()` is not the migration path (`deconstruct()` is),
`constraints` is a read-only property, the wrapper did not mirror the inner column contract, the key
omitted the app label and double-prefixed, and fail-open vs raise was contradictory. §J.1–§J.4 above
are the corrected contract; rows 3221–3231 and 3244 were rewritten to match.

**Second round (2026-11-24).** A re-review of the revised batch returned NOT READY with three further
implementation-blocking defects, each re-verified here against the installed source: (1)
`get_for_dialect()` was not delegated, so DDL would take the inner's **default** SQL type —
`TIMESTAMP` / `JSON` / `CHAR(36)` / `BLOB` instead of `TIMESTAMPTZ` / `JSONB` / `UUID` / `BYTEA` —
while `describe()` reported the correct one, i.e. drift the autodetector cannot see (§J.1); (2)
`getattr(instance, name)` returns the **instance** value, not the column, because `Field.__get__`
exists only under `if TYPE_CHECKING:` — so "cache-aside re-reads the column" was unimplementable and
the live-test assertion was unsatisfiable (§J.4); (3) an omitted `update_fields` entry must
invalidate rather than encode, or the cache contradicts its own authority for a whole TTL (§J.4).
Also fixed: the by-class `supports()` allowlist, dict tagging against `__t` collisions, the dead
16/16 size caps (now 8 MiB leaf / 16 MiB envelope), prefetch TTL parity, the fake-backend namespace
gap in the key test, `has_db_field`'s wrong rationale, `description`/`docstring` in `describe()`,
the mixin's outermost-layer rule, and two line citations. Rows 3221–3223, 3226 and 3229–3231 were
rewritten.

### J.1 Modules and contracts

| File | Contract |
|---|---|
| `src/tortoise_extended/fields/_cache_codec.py` | `CacheCodec.encode(value) -> CacheValue` / `decode(value) -> Python` / `supports(inner: Field) -> bool`; tagged JSON-safe envelope; unknown value raises `CacheSerializationError`; depth cap **32**; bytes leaf **8 MiB decoded**; encoded envelope **16 MiB** |
| `src/tortoise_extended/fields/_cached_base.py` | `_CachedFieldBase(Field[V])`: wraps `inner: Field[V]`, **copies the column contract** into its own `Field.__init__`, overrides `describe()` / `deconstruct()` / `constraints`, owns key building, TTL, namespace, backend resolution |
| `src/tortoise_extended/fields/cached.py` | `CachedField` + `RedisPrimaryField` (postgres-authoritative vs redis-first semantics); module-level `cached_get`, `cached_set`, `cached_invalidate`, `prefetch_cached` |
| `src/tortoise_extended/models/cached_mixin.py` | `CachedFieldsMixin(Model)` with `Meta.abstract = True`: write-through/delete on `save`/`delete`, scans `_meta.fields_map` for cached fields, documents MRO |

**The column contract is copied, not delegated.** `Field.__init__` owns `source_field`, `null`,
`default`, `db_default`, `unique`, `db_index`, `description`, `validators`
(`fields/base.py:220-291`), and DDL, `describe()` and `deconstruct()` all read those instance
attributes. `_CachedFieldBase.__init__` therefore forwards every one of them from `inner`
(refusing any conflicting kwarg) and overrides only what introspection cannot fix. Order matters:
assign `self.inner = inner` **before** `super().__init__(…)`. `indexable` is a **class attribute**
(`base.py:196`, `indexable: bool = True`), and `Field.__init__` reads `self.indexable` at
`base.py:247` (`if not self.indexable and (unique or db_index): raise ConfigurationError`). A wrapper
that exposes it as a delegating property resolves that read through the property, so `self.inner`
must already exist or the constructor raises `AttributeError` before the field is usable.

- `constraints` — a read-only `@property` on `Field` (`base.py:370-375`); the wrapper returns
  `self.inner.constraints` rather than assigning it (`self.constraints = …` would raise).
- `describe()` — returns `self.inner.describe(serializable)` with `name` / `db_column` rewritten to
  the wrapper's bound `model_field_name` / `source_field`. Migration state stays byte-identical to
  the plain inner field, so adopting the wrapper is schema-neutral and the autodetector cannot
  oscillate (`describe()` reports `self.__class__.__name__` as `field_type`, which would otherwise
  flip `CachedField` ↔ `CharField` on every run). It also copies `description` / `docstring` from
  the wrapper: the model metaclass sets both on the field object it is handed
  (`models.py:557-560`), so a purely delegating `describe()` would report the inner's `None` while
  `generate_schemas()` emitted the wrapper's comment (`schema_generator.py:232-237`).
- `deconstruct()` — returns `self.inner.deconstruct()` with the wrapper's `description` spliced in
  when set: `path, args, kwargs = self.inner.deconstruct(); if self.description is not None:
  kwargs["description"] = self.description`. `MigrationWriter._render_field` calls `deconstruct()`
  (`migrations/writer.py:441-443`) and `Field.deconstruct()` introspects
  `self.__class__.__init__` (`fields/base.py:551-598`), so a wrapper signature would emit
  `inner=<Field object>` — an unimportable migration. Emitting the inner is correct: the column is
  the inner's, and cache behaviour is not schema. The `description` splice is **not** cosmetic: the
  model metaclass extracts a `#:` comment onto the field object it is handed — the wrapper
  (`models.py:148-176`, `555-560`) — leaving the inner's `None`; `deconstruct()` always emits
  `description` when non-`None` (`base.py:568-569`), and `_field_signature` **keeps** `description`
  (it pops only `name`, `docstring`, `default`, `python_type`; `state_diff.py:65-71`). Without the
  splice the old state says `description=None`, the new state says `"comment"`, and every
  `makemigrations` re-emits a difference that never converges. `docstring` needs no splice — it is
  popped before comparison — but `describe()` still copies it so `describe_model()` shows it.
- `get_for_dialect(dialect, key)` — **overridden to delegate**:
  `return self.inner.get_for_dialect(dialect, key)`. This is not optional. `Field.get_for_dialect`
  looks for a `_db_{dialect}` attribute on `self` and otherwise returns `getattr(self, key)`
  (`base.py:430-449`); the wrapper has no `_db_postgres`, so the fallback would hand the schema
  generator the wrapper's `SQL_TYPE` property — the inner's **default** type, not its PostgreSQL
  override (`schema_generator.py:250` calls exactly this for DDL). A wrapped `DatetimeField` would
  emit `TIMESTAMP` instead of `TIMESTAMPTZ`, `JSONField` `JSON` instead of `JSONB`, `UUIDField`
  `CHAR(36)` instead of `UUID`, `BinaryField` `BLOB` instead of `BYTEA` — while `describe()`
  reported the correct type, so the autodetector could not see the drift.
- `SQL_TYPE` / `field_type` / `indexable` / `to_db_value` / `to_python_value` — delegated through
  properties so `validate()` and the generic field paths keep working.
- `has_db_field` needs no override and must not be "derived": it is a **class attribute**
  `True` (`base.py:197`) that only `RelationalField` sets to `False` (`relational.py:265`), and
  relational inners are refused anyway.
- **`field_type` must be an instance attribute, never a property.** Tortoise's `_FieldMeta.__new__`
  does `if len(bases) > 1 and bases[0] is Field: setattr(cls, "field_type", bases[1])`, and a PEP 695
  generic subclass `class _CachedFieldBase[V](Field[V])` presents bases `(Field, Generic)` — so the
  metaclass overwrites `field_type` with `typing.Generic`. This is measured, not theoretical: a
  class-body property silently returns `Generic` for every instance, and only an instance attribute
  set before `super().__init__` survives. Any future PEP 695 generic `Field` subclass in this repo
  hits the same trap.

**Refusal rules at construction** (`ValueError` in `__init__`, before any schema is generated):
`inner` is a `Field` instance (never a class); `relational`; `generated`; `pk`; `auto_now` /
`auto_now_add`; and `not CacheCodec.supports(inner)` — decided **by inner class**, not `field_type`
alone, because `CharEnumFieldInstance` / `IntEnumFieldInstance` declare `field_type = str/int`
while emitting `Enum` values, `IPv4Field` / `InetField` emit `ipaddress` objects and
`TimeDeltaField` emits `timedelta`. Those need a lifecycle or an encoding the codec does not own,
so the refusal is construction-time, never a write-time `CacheSerializationError`.

### J.2 Key scheme

One prefix owner: the **backend namespace**. The field builds an unprefixed `CacheKey()` and the
backend prepends its namespace (`RedisCacheBackend._key` → `f"{self.namespace}:{key}"`,
`cache/redis.py:198-200`). `CacheKey.build()` also length-prefixes a non-empty prefix
(`cache/base.py:62-66`), so setting both would produce `cachefield:10:cachefield:…`.

```
CacheKey().add(app, model __name__, str(pk), field_name)   # 4:shop:4:Item:2:42:5:title
→ cachefield:4:shop:4:Item:2:42:5:title                    # backend namespace, once
```

The **app label is part of the key** (`instance._meta.app`, `models.py:227`; `""` when the model
declares none): Tortoise identifies models as `app.Model`, so two `Item` models in different apps
must not collide on the same pk/field. Namespace default `cachefield`; a field accepts
`namespace=` (it becomes the backend namespace) to share or isolate a keyspace. A class-level flush
is `RedisCacheBackend.delete_pattern("*")` inside that namespace — there is no `invalidate_pattern`
API (`cache/base.py:283`, `redis.py:285`); `save()` never flushes.

### J.3 Codec (why not pickle)

`CacheValue` is JSON-shaped; the codec supports `str`, `int`, `float`, `bool`, `None`, `bytes`,
`datetime`, `date`, `time`, `Decimal`, `UUID`, `PurePath`, plus `list` / `dict` recursively, and
nothing else. Every non-bare value is **tagged**, mappings included:
`{"__t": "datetime", "v": "2026-11-24T…"}`, `{"__t": "bytes", "v": "<base64>"}`,
`{"__t": "dict", "v": {"<str key>": <encoded>}}`. Tagging dicts is what makes the envelope
unambiguous without `pickle` (whose restricted unpickler rejects `datetime` anyway): an untagged
user dict `{"__t": "datetime", "v": "…"}` would decode as a `datetime`. Dict keys must be `str`
(raise otherwise); lists stay untagged because a sequence cannot collide with a mapping tag. Two
pinned `isinstance` orders: `bool` before `int` and `datetime` before `date` (`datetime` subclasses
`date`; reversing either check silently loses the tag). Recursion is list/dict-only with a depth cap
of **32**.

Size caps are **8 MiB** per decoded `bytes` leaf and **16 MiB** for the encoded envelope. The pair is
deliberately asymmetric: base64 inflates 4/3, so a 16 MiB leaf could never pass a 16 MiB envelope
check and the leaf limit would be dead code — at 8 MiB (~10.7 MiB encoded) each cap binds on its own
and is testable on its own.

`CacheCodec.supports(inner: Field) -> bool` is an explicit allowlist keyed on the inner field
**class**, and it drives the J.1 construction refusal. It is **deny-first**, and the ordering is
load-bearing for exactly two classes: `CharEnumFieldInstance(CharField)` and
`IntEnumFieldInstance(SmallIntField)` subclass allowlisted classes, so an allow-first `isinstance`
would admit them and the cache would hold raw `Enum` members. The other five — `IPv4Field`,
`InetField`, `TimeDeltaField`, `VectorField`, `PGPEncryptedField` — subclass `Field` directly and
could never match; they are explicit refusals, not subclass hazards. `field_type` alone is never a
safe signal: the enum instances declare `field_type = str/int` while emitting `Enum` values, and
`IPv4Field` / `InetField` emit `ipaddress` objects.

Two different rules, never to be read as one: `supports()` returning `False` is a **construction-time**
refusal (a `ValueError` in `_CachedFieldBase.__init__`), while `encode(value)` handed an unsupported
**value at runtime** raises `CacheSerializationError`. Never a silent null.

One boundary worth stating rather than hiding: `encode` is total over the `CacheScalar` union, and an
`IntEnum` / `StrEnum` member *is* an `int` / `str`, so handed one directly it encodes as the base type
and the enum identity is lost. That is precisely why the enum fields are denied at construction — the
field API can never produce one — and it is the reason the refusal cannot be replaced by a runtime
check inside `encode`.

### J.4 Read / write / failure semantics

| | `CachedField` (Postgres authoritative) | `RedisPrimaryField` |
|---|---|---|
| `cached_get(obj, name)` | Redis hit → decode; miss → `getattr(instance, name)` (the in-memory value), `set` with TTL, return | Redis hit → decode; miss → `getattr(instance, name)`, repopulate Redis, return |
| `cached_set(obj, name, value)` | set the instance attribute **and delete the key** (cache-aside) | set the instance attribute **and** the key; the column is written only by `save()` |
| `save()` via mixin | write column, then `set` key from the saved value (post-insert pk available) | write column, then `set` key |
| `delete()` via mixin | delete key after the row is gone | same |
| Redis flushed / evicted | harmless (cache-aside) | recovered from the column on next read |
| durability | the column is authoritative at all times | **requires `save()`** — a `cached_set` followed by exit or eviction loses the Redis copy and the column holds the last saved value |

**`getattr` is the instance, not the column — the single most-missed detail.** `Field.__get__` exists
only under `if TYPE_CHECKING:` (`base.py:204-218`), so at runtime a field is not a descriptor:
`getattr(instance, name)` returns the instance `__dict__` value — the loaded column value *or*
whatever `cached_set` last wrote. Two consequences:

- **`CachedField`** — `cached_set` deletes the key, so a later `cached_get` *on that same instance*
  returns the value just set (ordinary Python attribute semantics) and re-populates Redis with it.
  The invariant that matters is cross-instance: because the key was deleted, every *other* instance
  misses and reads its own loaded column value, and `save()` re-writes the key from the saved value.
  A test that wants the column must use a fresh instance or `refresh_from_db()`; it must not expect
  `cached_get` on the mutated instance to hit the database.
- **`RedisPrimaryField`** — `cached_set` writes the key immediately, so the key holds an unsaved
  value until `save()`. Volatility is observed two ways: probe `backend.get(key)` directly, and
  discard the instance — after eviction a fresh instance returns the last **saved** column value.

**Failure matrix** — path × error class, and nothing outside it:

| Error | `cached_get` / `prefetch_cached` | `cached_set` / `cached_invalidate` | mixin `save()` / `delete()` |
|---|---|---|---|
| `CacheBackendNotInitializedError` | raise (caller must `RedisCache.init()`) | raise | suppress, log debug, write the column |
| `RedisCacheError` | fail open: log debug, serve the column value | raise | suppress, log debug, write the column |
| field not loaded on a partial/deferred instance (`not hasattr`) | raise `ValueError` naming the model.field and pointing at `refresh_from_db()` — there is no value to serve and a silent `None` would be a wrong answer | raise `ValueError` | skip that field, log debug, the column write stands |
| `CacheSerializationError` on decode (corrupt entry) | treat as a miss: delete the key, log debug, serve the column | — | — |
| `CacheSerializationError` on encode | log debug, skip caching, still return the value — a cache write that cannot be encoded must not fail the read | raise | log warning; the column write still succeeds |

**TTL:** `ttl=None` (the default) is passed to the backend, which applies its own 300 s; `ttl=0`
means **no expiry** and must survive (`self.ttl if self.ttl is not None else 300` is the bug —
never `self.ttl or default_ttl`).

**Bypass paths (documented, not silently wrong)** — everything that skips `save()` / `delete()`:
`QuerySet.update()`, `QuerySet.delete()`, `Model.bulk_update`, `QuerySet.bulk_update`,
`bulk_create`, `Model.bulk_insert` (COPY, patch site 7), and `save(update_fields=…)` that omits the
wrapped field — the mixin writes keys **only** for fields actually written (`update_fields is None`
or the name is in it) and **invalidates** the key of an omitted field rather than encoding a possibly
unsaved in-memory value into it, because that would make the cache contradict its authority for a
whole TTL. **Partial instances** are a different case, not a bypass: Tortoise already skips unloaded
fields on save (`models.py:1156-1164`), so the helpers raise `ValueError` when the attribute is absent
(matrix row above) and the mixin skips it rather than pretending `None` is the value. Tortoise's own
`IncompleteInstanceError(OperationalError)` (`exceptions.py:105`) is deliberately **not** reused: its
documented contract is "a partial model was attempted to be *persisted*", raised from `save`'s update
path, whereas reading an unloaded attribute is a call-site error of a different kind.
`update_or_create()` is **not** a bypass — it calls `instance.save()` (`models.py:1362`).
`refresh_from_db()` re-reads the row but does not refresh the key. Stale keys are bounded by TTL or
cleared by `cached_invalidate`.

**Prefetch:** `prefetch_cached(instances, name)` is one `backend.get_many` (a real `MGET`), fills
misses from the loaded attributes, and sets them in one pipelined `set_many(mapping, ttl=field.ttl)` —
the **same** `ttl` argument as `cached_get`, because an injected backend's `default_ttl` may differ
and `ttl=0` must survive on every write path. An empty sequence is a no-op with no Redis call; an
instance whose `pk is None` is skipped.

### J.5 Phases → TODOs

- **J1 substrate** — codec; `_CachedFieldBase` (delegation + refusals + keys); explicit helpers
  (`cached_get/set/invalidate`, `prefetch_cached`) with TTL/namespace. No model surface yet.
- **J2 field types** — `CachedField`; `RedisPrimaryField`; `CachedFieldsMixin` (write-through,
  delete, insert-pk compensation, MRO doc against `BaseCacheableModel` and `VersionMixin`).
- **J3 integration** — exports (`fields/__init__.py`, `models/__init__.py`, package `__init__.py`,
  every `__all__`); docs (`docs/api/fields.md` + **new** `docs/guides/caching.md`, `docs/index.md`,
  README, AGENTS.md layout); unit tests (codec, keys, delegation, refusals, failure matrix — no
  Redis); live-Redis AUTH-gated tests (round-trip, TTL, invalidation, fail-open, MGET count, both
  field kinds) following `tests/_redis_env.py`; final gate.
- **J4 deferred** — automatic prefetch on every model/queryset load (patches the core load path).
  Not part of this wave; needs its own readiness decision.

**Non-goals:** no RAG `BaseDocument`, no `FileNode`, no new dependency (`redis` extra already
ships), no change to `BaseCacheableModel` semantics (the mixin composes beside it).
(Document/chunk scope reopened 2026-12-23 as OD-11/row 4925 — generic document/chunk layer,
`FileNode` still out, §AD.)

**Gate (2026-11-24, final).** `uv run ruff check src tests` clean; `uv run basedpyright` **0 errors,
0 warnings, 0 notes**; `REDIS_PASSWORD=redis uv run --extra redis pytest tests/ -q` → **2192 passed,
1 skipped** (`test_all.py` aggregator), with both live legs included. Coverage splits by layer:
`tests/test_cached_field.py` (109 tests — codec, keys, column contract, refusals, helpers against an
injected fake; no socket, no DB) and `tests/test_cached_field_live.py` (22 tests against the real
`redis-ext` AUTH backend on 6381 and real PostgreSQL on 5434, skipping with a named reason when
`REDIS_PASSWORD` is unset, so the default run stays green without the stack). The mixin's
behavioural cases — write-through on create/save, delete, `update_fields` invalidation, partial-save
skip — live only in the live module, because the hooks run after a real ORM write. IDE lint
(`pycharm_lint_files`) stayed unusable — bound to the css-mcp workspace — so the CLI gate is the
record.

**Coverage correction (Track 8 review of the live module, 2026-11-24).** The first gate record
claimed 13/13 live cases genuinely covered. A review session (`ses_df11546b…`) showed that was
present-and-passing, not mutant-proven, and the weakest case was a defect the planner itself had
introduced: the partial-save test pre-deleted both keys after `create`, so "the mixin skipped the
unloaded field" and "the mixin invalidated it via the `update_fields` branch" were observationally
identical. Four MEDIUM holes were filed (3262–3265) and four LOW cleanups (3266–3269), all now
closed; 3270 (a *repo-wide* `_pg_available()` that dials `localhost:5434` while ignoring
`TORTOISE_TEST_DB`) was scoped out of that round and then **closed separately at the user's
direction** — see the probe note below. Three of
the four MEDIUM fixes were then **probed by the planner with real mutants**, not accepted on
analysis — removing the `hasattr` guard drops both keys and fails 3262's test; narrowing
`except CacheError` to `except RedisCacheError` on the save path lets
`CacheBackendNotInitializedError` escape and fails 3263's test; dropping `_CODEC.encode` stores the
datetime stringified (the JSON serializer coerces rather than rejects — the review's stated
mechanism for that row was wrong, though its conclusion held) and fails 3264's test on
`isinstance(cached, datetime)`. Sources restored byte-identically after each probe (md5-verified).
The review did confirm the mixin is genuinely gated against gutting: a `super()`-only
`CachedFieldsMixin` fails 7 of the live tests, and insert-pk ordering is pinned by the pre-INSERT
`pk is None` state.

**Shared PG probe (row 3270, closed 2026-11-24).** The row understated the duplication: not 30+
but **35** test modules each carried a private `_pg_available()` (byte-identical apart from an
em-dash; **zero** imported it), all dialling `localhost:5434` while every `DB_URL` honoured
`TORTOISE_TEST_DB` — so a run pointed at another stack skipped silently instead of failing loudly.
`tests/_pg_env.py` now mirrors the existing `tests/_redis_env.py` precedent (`database_url()`,
`pg_host_port()`, `pg_available()`, `pg_skip_reason()`, env read at call time) and all 35 modules
resolve through it via a module-level `_PG_SKIP_REASON`, across **five** marker shapes (24
module-level `pytestmark`, 5 `_requires_pg` lists, 2 class decorators, 4 class-body indented
`pytestmark` — the fifth only surfaced during the sweep, which is why the brief specified a rule
rather than per-form templates). **Decision recorded:** an unreachable target still *skips*, not
fails, because `AGENTS.md` §Testing mandates `skipif` so the unit suite runs without Docker; the
fix is that the reason now names the address actually probed. Proven end-to-end, not by
inspection: `TORTOISE_TEST_DB=postgres://u:p@127.0.0.1:1/x` skips with
`PostgreSQL not available on 127.0.0.1:1`, and `db.example:6000` is reported verbatim. `tests/test_pg_env.py`
adds 7 tests (override honoured, default fallback, host/port parsing, closed-port detection,
reason contents). Rows 3271/3272 implemented it.

Three unit-level gaps this gate first surfaced were closed before the numbers above were taken:
`ttl=0` now has a unit guard on both the `cached_get` and `prefetch_cached` paths (proven against a
fake whose `default_ttl` is 300, so a `ttl or default_ttl` regression turns red); the migration
round-trip test now proves the wrapper is invisible to migrations, with an executed negative control
so the comparison is demonstrably able to fail; and the assertion that tested tortoise rather than
this package is gone.

## K. VectorField / asyncpg codec hardening — prompt verification (2026-11-24)

A user-authored task prompt ("VectorField + asyncpg codec — fix / harden / align") was measured
against the tree before any TODO was filed. **Findings 1–6 and 8–10 are substantively correct**;
two need nuance and one material defect was missing from the prompt.

| # | Prompt claim | Measured | Verdict |
|---|---|---|---|
| 1 | Codec is per-connection; a connection without init degrades silently | Patch site 4 injects `init` into `create_pool` (`__init__.py:540-572`); `test_pg_integration.py::TestPgvectorCodecFreshConnection` already proves a **second pool created after the patch** decodes to `list[float]` | **True, coverage exists** — only `halfvec` on a fresh pool is untested; a connection opened before the patch cannot occur while the import-order guard holds |
| 2 | `to_db_value` never checks `dimensions` | `vector.py:93-95` returns `list(value)`; `docs/api/vector-field.md:199-203, 205-218` claim the check and show its error | **True** — code and docs disagree |
| 3 | Extension missing is silent | `__init__.py:241-245` swallows `ValueError`/`AttributeError` with `pass`; no logger | **True** |
| 4 | Text codec, binary helpers unused by the live codec | `set_type_codec(..., encoder=_encode_vector, decoder=_decode_vector)` with no `format=` (asyncpg default text) | **True** — option A chosen (comment, no knob) |
| 5 | `halfvec` registration may fail independently | The `try` is inside the per-type loop (`__init__.py:233-245`), so isolation is coded; `test_codec_init_survives_codec_errors` raises for **both** types, so isolation is untested | **True, test gap** |
| 6 | Schema probe keys on `typname = 'vector'` only, falls back to `public` | `__init__.py:220-232`; fallback documented in the comment | **True** — keep one probe; document it |
| 8 | `"[]"` / spacing edge cases | `_decode_vector("[]")` is tested; `VectorField.to_python_value("[]")` is not; `"[ ]"` raises `ValueError` (a space token is truthy, then `float(" ")` fails) | **True, test gap** |
| 9 | Invalid strings raise bare `ValueError` | `vector.py:137` (`float(x)` unwrapped) | **True** |
| 10 | Docs drift | `docs/api/vector-field.md:172-184` documents **uint32 little-endian, dim-first**; `:164-170` claims asyncpg returns `memoryview` (the text codec returns `list[float]`); `:197-218` promises a dimension check that does not exist | **True, worse than stated** |

**New HIGH finding (missing from the prompt) — the binary helpers are not pgvector-compatible.**
Verified against the pinned pgvector v0.8.6 source (`src/vector.c::vector_send`,
`src/halfvec.c::halfvec_send`): the wire header is **`int16 dim` then `int16 unused`**, big-endian.
This tree packs `[4 + len(body)][ndim]` (`vector.py:110-115`) and reads `ndim` at offset 2
(`vector.py:161-162`), so:

- real pgvector binary input (`dim` first, `unused = 0` at offset 2) decodes to `ndim = 0` → `[]`
  — silent data loss in the `to_python_value` bytes/memoryview branch;
- `_encode_binary` output would be misread by PostgreSQL;
- `tests/test_pg_integration.py:341-357` builds the same wrong header (`struct.pack(">HH", 0, 3)`)
  and is gated behind `if isinstance(val, memoryview)`, so it is likely vacuous;
- `README.md:225` repeats the wrong layout.

This does not affect the default text codec, but it blocks the prompt's option B and falsifies the
field's own docstring. Fixed before any binary opt-in can be considered (row 3236).

**Scope taken:** Phase 1 (dimension guard, codec logging, resilience tests) + Phase 2A (alignment
comments only) + Phase 3 docs. **No binary codec opt-in, no new public knob, no new dependency.**

**Gate (2026-11-24, final).** `uv run ruff check src tests` clean; `uv run basedpyright` **0 errors,
0 warnings, 0 notes**; `REDIS_PASSWORD=redis uv run --extra redis pytest tests/ -q` → **2040 passed,
1 skipped** (`test_all.py` aggregator; the live Redis leg is included because `redis-ext` now
accepts the stack's default `redis` password). The eight stale-header fixtures the first pass left
red were replaced with real `vector_send`/`halfvec_send` payloads, and the per-type isolation gap is
closed by `_HalfvecMissingConn` in `tests/test_registration.py`. IDE lint
(`pycharm_lint_files`) stayed unusable — bound to the css-mcp workspace — so the CLI gate is the
record.

## L. Release 0.2.0 — versioning and tagging (2026-11-26)

**Decision (user, 2026-11-26).** First tagged release: `pyproject.toml` 0.1.0 → 0.2.0, the
accumulated `[Unreleased]` changelog content cut as `## [0.2.0] - 2026-11-26`, an annotated tag
`v0.2.0` on the commit that bumps the version, and `[Unreleased]` reopened empty at the same
commit. This supersedes the "no git tags" statements recorded earlier — §H's trigger note (line
555), §I.5's "Release v0.2.0" row (line 1135) and §I.6's "no version bump" ruling (line 1196).
Those are dated records of the rulings in force at the time and stay as written.

**Why now.** The library has one real consumer that pins it by commit: css-mcp declares
`tortoise-extended = { git = … }`, and each packaging change has cost a manual pin hunt — row 2758
(the `parent_id` stub fix, blocked until the upstream commit was pushed), row 3065 (`stubPath`
pointing into site-packages goes dangling after a reinstall) and row 3273 (the current bump, still
open). A tag plus a versioned changelog section makes the next bump a version change rather than a
SHA investigation.

**Contents.** Everything accumulated since 0.1.0: `Model.bulk_insert` (COPY, patch site 7),
`PGPEncryptedField` + `PGPSymEncrypt` / `PGPSymDecrypt`, `VersionMixin`, `distinct_on`, the Redis
cached-field layer (`CachedField` / `RedisPrimaryField` / `CachedFieldsMixin` plus the four async
helpers), the VectorField hardening (dimension guard, codec logging, wire-header pinning), the
docker socket isolation / worker pools / tag-verified pins, the single shared PostgreSQL probe with
its malformed-DSN error, and the `Field` stub corrections. Detail in `CHANGELOG.md` §`[0.2.0]`.

**Gate (2026-11-26, at the release commit).** `uv run ruff format --check src tests` clean ·
`uv run ruff check src tests` clean · `uv run basedpyright` **0 errors, 0 warnings, 0 notes** ·
`REDIS_PASSWORD=redis uv run --extra redis pytest tests/ -q` → **2193 passed, 1 skipped**
(`test_all.py` aggregator). Version consistency proven on four surfaces: `pyproject.toml`,
`uv.lock` (editable root package only; `uv lock --check` exit 0 and no other package resolved),
`importlib.metadata` → `0.2.0`, and `uv build` emitting `tortoise_extended-0.2.0-py3-none-any.whl`
whose `METADATA` carries `Version: 0.2.0`.


## M. Post-release documentation truth pass (2026-11-26)

The 0.2.0 release work surfaced docs that had never been true or had drifted. Corrected in
`879a1ed` (`docs: correct install and dependency claims`), all five files measured rather than
assumed:

- **No PyPI release exists.** `https://pypi.org/pypi/tortoise-extended/json` returns **404**, so
  every `uv add tortoise-extended` instruction was dead. Replaced with
  `uv add "tortoise-extended @ git+https://github.com/DCx7C5/tortoise-extended@v0.2.0"` in
  `docs/getting-started/installation.md`, `docs/guides/migration.md`, `docs/api/cache.md`,
  `docs/guides/caching.md`; `main` is named as the moving branch and the tag as the fixed point.
- **`tortoise-orm-stubs >=1.0.2` was listed as a runtime dependency** in
  `docs/getting-started/installation.md` and `README.md` but is absent from `[project]`
  dependencies — removed from both. The pages now state that consumers get `tortoise.*` typing
  from `tortoise-orm`'s own `py.typed` marker and that `src/tortoise_extended/stubs/` is a dev
  artifact excluded from the wheel.
- **`pglast >=8.9,<9` was a real dependency but undocumented**; added to both dependency lists.
- `README.md` test block now starts with `uv run ruff format --check src tests`, matching
  `AGENTS.md` §Verification Gate.

**Proof, not assertion.** The documented command was run verbatim in a clean Python 3.14 `uv`
project (`/tmp/opencode`, discarded): it resolved the tag to `bd11970`, built, and installed
`tortoise-extended==0.2.0` alongside `tortoise-orm==1.1.9` (asyncpg), `pypika-tortoise==0.6.5`,
`msgspec`, `argon2-cffi`, `pglast==8.9`, `redis==8.2.0` (+`hiredis`) and **no** `tortoise-orm-stubs`;
`import tortoise_extended` → `0.2.0` and `tortoise_extended.patch` callable. All relative links in
the five touched files resolve.

**Vector-filter examples were one bracket too deep** (`2db1518`). Every doc wrote
`field__cosine_distance=[[query_vec], 0.5]`, but the filter's compound form is
`[query_vector, threshold]`, so the shipped parser read the query vector as
`[[0.1, 0.2, 0.3]]` — measured: `_parse_vector_threshold([[v], 0.5], …)` returns
`([[0.1, 0.2, 0.3]], 0.5)` while `([v, 0.5], …)` returns `([0.1, 0.2, 0.3], 0.5)`. 26 occurrences
across `docs/api/{graph-filters,vector-field}.md`, `docs/architecture/vector-search.md`,
`docs/guides/{llm-reference,migration,performance,troubleshooting}.md` plus two in `quickstart.md`
corrected; the prose in `graph-filters.md` already stated `[vector, threshold]`.

**`CONTRIBUTING.md` gate** (`9637adc`) listed three checks, missing `ruff format --check`; it now
lists all four and the live-Redis invocation. **`CONTRIBUTING`/`README` Docker line** — README said
pgvector 0.8.5 and left TimescaleDB unversioned; the Dockerfile pins pgvector 0.8.6 and
TimescaleDB 2.29.2 (`cdeaf38`). **`docs/guides/project-file-tree.md`** implied callers must wrap
`move_to()` in `in_transaction()`; the method already opens its own transaction and row-locks both
nodes (`5f7e80e`). **All 105 relative links** across `docs/` + README/CONTRIBUTING/AGENTS/CHANGELOG
resolve.

**Documented imports were 3-for-365 wrong** (`ad6d101`). Every `from tortoise_extended… import …`
statement in every markdown file was executed against the installed package: **365 names across 48
files** now all resolve. Before the fix, `BaseCacheableModel` was imported from
`tortoise_extended.cache` in `docs/api/cache.md` (2 sites) and `docs/guides/performance.md` — the
class lives in `tortoise_extended.models.cacheable_model` and is re-exported at the package root;
`cache/__init__.py`'s own docstring says it is not there.

**`pyproject.toml` wheel comment** (`[tool.hatch.build.targets.wheel]`) still described the overlay
as "layered over the upstream `tortoise-orm-stubs` dependency". Implementer-owned, so it went to
`css-developer` rather than a planner edit: the comment now says the overlay *shadows* `tortoise.*`
and that consumers get typing from `tortoise-orm`'s own `py.typed`. Verified by the dispatch:
`ruff format --check` clean, `ruff check` clean, `basedpyright` 0/0/0, and a fresh wheel containing
`tortoise_extended/__init__.py` with **no** `stubs` entry.

**Verification caveat (environment, not repo).** During this pass the shell carried
`UV_PROJECT_ENVIRONMENT` / `VIRTUAL_ENV` pointing at another project's `.venv`, so `uv run` measured
that interpreter rather than this repo's `.venv`. Tool versions matched and the gate was re-run with
both variables unset (`sys.executable` → `tortoise-extended/.venv/bin/python`), identical output.
When the gate result looks surprising in a shared shell, check `uv run python -c "import sys;
print(sys.executable)"` first.

**Gate at the end of the docs pass (`ad6d101`+).** `uv run ruff format --check src tests` clean ·
`uv run ruff check src tests` clean · `uv run basedpyright` **0 errors, 0 warnings, 0 notes** ·
`REDIS_PASSWORD=redis uv run --extra redis pytest tests/ -q` → **2193 passed, 1 skipped**
(`test_all.py` aggregator), the same numbers as the release commit — the pass touched only `.md`
files and one `pyproject.toml` comment. `uv run` was run with `UV_PROJECT_ENVIRONMENT`/`VIRTUAL_ENV`
unset and `sys.executable` confirmed as this repo's `.venv`.

## N. pgcrypto surface audit (2026-11-26)

Prompted by "what about pgcrypt stuff" after the documentation pass. The feature itself measured
sound; its *published surface* did not.

**Behaviour is proven, not claimed.** `tests/test_pgcrypto.py` asserts the rendered SQL (`DIGEST`,
`ENCODE(DIGEST(…), 'hex')`, `HMAC(…, key, algo)`, `PGP_SYM_ENCRYPT`/`PGP_SYM_DECRYPT`, `options`
omitted when `None`, embedded quotes doubled) and, against live PostgreSQL, that `DigestHex` equals
`hashlib.sha256`, a raw digest is 32 bytes, `HMACDigest` equals Python's `hmac.new`, and a
`RawSQL("current_setting('app.encryption_key')")` key resolves server-side and matches. The six-name
allowlist rejects anything else at construction with `PgCryptoError`.
`tests/test_pgp_encrypted_field.py` asserts the column is `bytea` in `information_schema`, round-trips
`bytes`/NULL, and that `pgp_sym_encrypt` → column → `pgp_sym_decrypt` returns the plaintext.

**Gaps found and fixed.**

- `PgCryptoError` was the only domain error not re-exported from the root, and `PGPSymEncrypt` /
  `PGPSymDecrypt` were exported from **nowhere** (not the root, not `tortoise_extended.expressions`)
  while the `Digest` family is in both. Fixed in `3d29399`; root `__all__` = 123 names, still sorted.
- `docs/api/exceptions.md` omitted `PgCryptoError`, `TortoiseVersionError` **and**
  `PatchConflictError` from both the hierarchy and the trigger table; `docs/api/index.md` omitted
  `PGPEncryptedField` from the field list, the symmetric pair from the pgcrypto entry and three
  names from its exception import block; `docs/api/pgcrypto.md` had a duplicate `---` and documented
  neither the allowlist nor its error; `docs/architecture/overview.md` and
  `docs/guides/llm-reference.md` listed only the three hash helpers. Fixed in `1998fed`; all 377
  documented import names across 48 markdown files now resolve.
- `PGPEncryptedField.to_db_value` reached its `str` refusal through
  `cast(bytes | bytearray | memoryview | str, value)` because the parameter annotation excluded
  `str`. Removed in `b308171` by widening the annotation to `bytes | bytearray | memoryview | str |
  None` — the signature now states what the method refuses; the base stub takes `Any`, so the
  contravariant override is legal. No `cast`, `Any` or `type: ignore` remains in either pgcrypto
  module.

**Left alone deliberately.** `PGPEncryptedField.to_db_value`'s `:param value:` line still reads "the
ciphertext to store, or ``None``" — the `str` case is covered by `:raises TypeError:`. The 205
remaining `cast()` calls in `src/**/*.py` (46 of them under `cache/`; the largest single file is
`expressions/graph_traversal.py` with 27, not a cache module) are a separate, much larger cleanup:
the standing no-cast directive has not been applied repo-wide. Their status was measured on
2026-12-03 rather than assumed. In `fields/_cached_base.py`, the `cast(F, value)` in
`_require_field_instance` is gate-load-bearing: dropping it keeps **0 errors** but adds one
`reportUnknownVariableType` warning on the return, so it stays. The two casts in `to_db_value` /
`to_python_value` can be deleted with a clean **0 errors, 0 warnings, 0 notes**, but only because
the local stub types those methods `-> Any` — the deletion trades an explicit narrowing for an
ungated widening, and `reportAny = "none"` in `[tool.basedpyright]` would never flag it. They stay
until the stub signature carries a real type, which is an upstream-shaped change, not a deletion.

**Gate (2026-11-26, after all three commits).** `uv run ruff format --check src tests` clean ·
`uv run ruff check src tests` clean · `uv run basedpyright` **0 errors, 0 warnings, 0 notes** ·
`REDIS_PASSWORD=redis uv run --extra redis pytest tests/ -q` → **2199 passed, 1 skipped**. The +6
over the release commit is exactly `test_exports.py` parametrising over the three new `__all__`
names (2 tests each) — not new behaviour.

## O. Release 0.3.0 — cached-field description override (2026-12-03)

**Decision (user, 2026-12-03).** Cut the accumulated `[Unreleased]` content as `0.3.0`: minor, not
patch, because the release adds public API (`description=` on the cached fields, the root
`PgCryptoError` and `PGPSymEncrypt` / `PGPSymDecrypt` exports) and removes none. `pyproject.toml`
0.2.0 → 0.3.0, `[Unreleased]` cut as `## [0.3.0] - 2026-12-03` and reopened empty, annotated tag
`v0.3.0` on the release commit.

**The feature.** `_CachedFieldBase.__init__` gains a keyword-only `description: str | None = None`
forwarded to `Field.__init__` as `description if description is not None else inner.description`,
and `describe()` now assigns the wrapper's description whenever it is set instead of only when the
inner field has none. Before, `.description` reported the override while `describe(False)` still
reported the inner comment, so `COMMENT ON COLUMN` and the schema introspection disagreed for the
same field. `deconstruct()` already carried the wrapper value and needed no change — it is the
surface `makemigrations` compares, and it must stay wrapper-first or every run sees a phantom
change. A `#:` comment above the model attribute still fills an unset description, and an explicit
`description=None` keeps the inner field's value rather than clearing it.

**Tests (authored by `css-tester`, not the implementer).** `tests/test_cached_field.py` 67 → 77
test functions (120 pytest items after parametrisation):
constructor keyword on both field classes, override winning on all three surfaces
(`.description`, `describe(False)`, `deconstruct()[2]`), inner-only preserved, neither set,
explicit `None` falling back, `#:` metaclass fill, override surviving that comment, and a single
`description` kwarg in the deconstruction. Mutation proof against the pre-fix source: reverting
only `describe()` fails the three-surface test (`'inner' == 'wrap'`); reverting only the ctor line
fails four tests; no assertion passes against both. `describe(True)`, migration rendering of the
override and the `RedisPrimaryField` `describe`/`deconstruct` paths are not separately asserted —
the last two are inherited from the same base.

**Documentation.** `docs/api/fields.md` (signature + parameter row) and `docs/guides/caching.md`
(knob list + precedence paragraph) describe the keyword; `CHANGELOG.md` §`[0.3.0]` records it.
Install pins moved from `v0.2.0` to `v0.3.0` in seven places across six files (`README.md`,
`installation.md` ×3, `migration.md`, `api/cache.md`, `guides/caching.md`) so that no page installs
the previous release after tagging. Truth pass on the rest of `docs/`: 378 documented
`from tortoise_extended…` names resolve against this tree (0 unimportable modules), 113 relative
markdown links resolve, all 35 module paths in `docs/architecture/overview.md` exist, the `README.md`
`src/` tree has no phantom entry (8 modules are collapsed into the `cache/` and `timescale/`
one-line annotations by design, matching `AGENTS.md`), and no shipped page quotes a test count that
could rot.

**Gate (2026-12-03, working tree at the release commit).** `uv run ruff format --check src tests`
→ **154 files already formatted** · `uv run ruff check src tests` → **All checks passed** ·
`uv run basedpyright` → **0 errors, 0 warnings, 0 notes** ·
`REDIS_PASSWORD=redis uv run --extra redis pytest tests/ -q` → **2210 passed, 1 skipped**
(`test_all.py` aggregator; `tests/test_cached_field.py` alone is 120 items). Version
consistency on four surfaces: `pyproject.toml` 0.3.0, `uv.lock` (one line, `uv lock` resolved 28
packages with no other change), `importlib.metadata` → 0.3.0, and `uv build` emitting
`tortoise_extended-0.3.0-py3-none-any.whl` / `.tar.gz` whose `METADATA` carries `Version: 0.3.0`.

**Measured, not inherited: the `character varying` warning.** The `event_type` complaint from the
live consumer was re-probed on this machine: `tortoise_extended.CharField` creates `text`,
`tortoise.fields.CharField` creates `character varying(64)`, PostgreSQL 18.7 is silent on a varchar
column, and `create_hypertable` on a varchar column emits the exact `WARNING` + `HINT` the user
saw while `text` is silent. Attribution therefore belongs to TimescaleDB, not PostgreSQL 18, and
the field only fixes columns created after the switch — a pre-existing `varchar` needs
`ALTER TABLE … ALTER COLUMN … TYPE text` (documented in `docs/api/fields.md`).

## P. Rename `BaseEventStreamModel` → `BaseLiveStreamModel` (2026-12-21)

**Trigger (user, 2026-12-21):** "review project. we need to rename `BaseEventStreamModel` to
`BaseLiveStreamModel` for more determinism."

**Decisions (user answers, one batched question round, 2026-12-21):**

| # | Decision | Answer |
|---|---|---|
| PD1 | module + docs page paths | **rename files** with the class: `src/tortoise_extended/models/event_stream.py` → `src/tortoise_extended/models/live_stream.py`; `docs/api/event-streams.md` → `docs/api/live-streams.md`; every relative link updated |
| PD2 | misnamed test file (`tests/test_event_stream_model.py` tests `BaseSample`/`SampleMixin` helpers, never the alias) | **rename** to `tests/test_sample_helpers.py` |
| PD3 | role of `BaseLiveStreamModel` | **live, non-deprecated base** — subclasses `BaseSample`, no `DeprecationWarning`; the deprecation is lifted under the new name |
| PD4 | old name `BaseEventStreamModel` | **removed outright** — no shim; breaking, recorded in CHANGELOG; no in-repo consumer (css-mcp models were migrated to `BaseSample` in DBTAX Phase 2) |
| PD5 | scope | **full repo** (src, tests, docs/, README, AGENTS.md, CHANGELOG, plan.md) **+ `css-factory` dispatch** for the factory-owned `.opencode/skills/devel-lib-tortoise/**`; out-of-repo css-mcp skill refs are a follow-up for that repo |

**Measured state before the change (2026-12-21, clean tree at `14fed86`, v0.3.0):**

- `src/tortoise_extended/models/event_stream.py` — `class BaseEventStreamModel(BaseSample)` with an
  `__init_subclass__` that emits `DeprecationWarning` at `stacklevel=3` naming `BaseSample`.
- Exports: `models/__init__.py` (import + `__all__`, lines 32/49/65), top-level `__init__.py`
  (import line 169 + `__all__` line 674), `tests/test_exports.py` expected `models.__all__` set.
- Alias tests: `tests/test_sample_mixin.py` — module-level `UnitAliasEvent` under `pytest.warns`,
  `test_alias_extends_base_sample`, `test_subclassing_the_alias_emits_a_deprecation_warning`.
- Docstrings naming the alias or the module path: `models/sample.py:26-28`,
  `models/__init__.py:32,49,65`, `timescale/__init__.py:8,12`, `timescale/stream.py:3-8,82,165-167`.
- Docs/README/AGENTS: `docs/api/{event-streams,index,models,graph}.md`,
  `docs/architecture/{overview,design-decisions}.md`, `docs/guides/llm-reference.md`,
  `docs/index.md`, `README.md:90,129,518`, `AGENTS.md:23,203`, `CHANGELOG.md:211` (historical —
  keep).
- Factory-owned skill: `.opencode/skills/devel-lib-tortoise/SKILL.md:192,226`,
  `references/event-streams.md:46`, `references/model-bases-and-fields.md:30`,
  `references/timescaledb-hypertables.md:6`.
- Collision check: `BaseLiveStreamModel` / `live_stream` appear nowhere in the tree.
- Out-of-repo consumer refs: css-mcp `.opencode/skills/devel-lib/libraries/tortoise/references/
  {model-bases-and-fields,event-streams}.md` — follow-up for the css-mcp planner session.

**Phases → TODOs**

| Phase | TODO | Files | Depends on |
|---|---|---|---|
| P1 code | `LIVESTREAM-MODEL` | `src/tortoise_extended/models/live_stream.py` (git mv from `src/tortoise_extended/models/event_stream.py`), `src/tortoise_extended/models/__init__.py`, `src/tortoise_extended/__init__.py`, `src/tortoise_extended/models/sample.py` docstring, `src/tortoise_extended/timescale/__init__.py`, `src/tortoise_extended/timescale/stream.py` docstrings | — |
| P2 tests | `LIVESTREAM-TESTS` | `tests/test_sample_mixin.py` — docstring (:5), import (:12), remove the `with pytest.warns` wrapper (:35–51), convert `UnitAliasEvent` and its consumers (:122, :140) + the two alias tests to live-base tests; `tests/test_exports.py` (swap name :81); `tests/test_event_stream_model.py` → `tests/test_sample_helpers.py` | P1 |
| P3 docs | `LIVESTREAM-DOCS` | `docs/api/live-streams.md` (git mv), `docs/api/{index,models,graph}.md`, `docs/architecture/{overview,design-decisions}.md`, `docs/guides/llm-reference.md`, `docs/index.md`, `README.md`, `AGENTS.md`, `CHANGELOG.md` | P1 |
| P4 factory | `LIVESTREAM-SKILL` (dispatch `css-factory`, skill `css-skill-factory`) | `.opencode/skills/devel-lib-tortoise/**` — `references/event-streams.md` → `references/live-streams.md`, `SKILL.md` (:192, :226), `references/model-bases-and-fields.md` (:30), `references/timescaledb-hypertables.md` (:6) | — |
| P5 plan | `LIVESTREAM-PLAN` (planner) | `plan.md` — §P status + measured gate evidence | P1–P4 |

**Contract (P1):**

- `src/tortoise_extended/models/live_stream.py`: `class BaseLiveStreamModel(BaseSample)` with
  `class Meta: abstract = True`; **no** `__init_subclass__`, no `warnings` import. The module
  docstring only renames identifiers and keeps the `Usage::` example
  (`from tortoise_extended.models import BaseLiveStreamModel`); it carries no deprecation text
  today. The **class** docstring drops the "Deprecated compatibility alias …" lead sentence and
  the `.. deprecated::` block, and keeps "Abstract base for multi-stream time-series tables." plus
  the config bullets.
- `src/tortoise_extended/models/sample.py:24–28`: rewrite the paragraph calling
  `BaseEventStreamModel` a deprecated compatibility alias into a description of the live
  `BaseLiveStreamModel` subclass (or drop the alias sentence).
- `BaseEventStreamModel` disappears from both `__all__`s; no shim.
- Sorted slots: `BaseLiveStreamModel` goes after `BaseHierarchyModel` and before `BaseModel` in
  `src/tortoise_extended/__init__.py` (import ~172, `__all__` ~677) and
  `src/tortoise_extended/models/__init__.py` (`__all__` ~68);
  `from .live_stream import BaseLiveStreamModel` sits between `.hierarchy_model` and `.mixins`
  (~lines 52–53).

**Contract (P3 docs prose):**

- `docs/api/live-streams.md` presents `BaseLiveStreamModel` as the live subclass of `BaseSample`
  — no "deprecated alias"/"legacy" wording anywhere.
- `docs/api/graph.md:5–7` splits `BaseGraphNodeModel` (still a deprecated alias of `BaseNode`)
  from `BaseLiveStreamModel` (live; not in the graph import block).
- `README.md`, `AGENTS.md`, `docs/architecture/{overview,design-decisions}.md`,
  `docs/guides/llm-reference.md`, `docs/api/{index,models}.md`, `docs/index.md` drop the
  deprecated-alias/legacy claims for the stream base.

**Contract (P4 skill prose):**

- `.opencode/skills/devel-lib-tortoise/references/model-bases-and-fields.md:30` — the
  `Legacy stream alias` row becomes a live `BaseLiveStreamModel` row (or merges into the streams
  row).
- `references/live-streams.md:46` describes the live subclass, not an alias.
- `SKILL.md:192,226` JIT descriptions name `BaseLiveStreamModel` / `live-streams.md`.

**Acceptance / verify:**

- `grep -rn "BaseEventStreamModel\|event_stream"` over `src/`, `tests/`, `docs/`, `README.md`,
  `AGENTS.md`, `CHANGELOG.md`, `.opencode/skills/devel-lib-tortoise/` returns matches only in
  `CHANGELOG.md:211` (historical); `plan.md` is excluded by design. The pattern does not match
  the bare `EventStream` spelling (`tests/test_timescale_integration.py:530`,
  `tests/test_timescale_live_errors.py:313` — test classes built on `BaseSample`).
  `grep -rn "event-streams\.md"` over the same paths returns zero live links.
- `tests/test_sample_mixin.py` asserts: `issubclass(BaseLiveStreamModel, BaseSample)`,
  `_meta.pk_attr == "id"`, BigInt `id`, and subclassing emits **no** warning under
  `filterwarnings = ["error"]` (a plain subclass declaration is the proof).
- `tests/test_exports.py` expected `models.__all__` set swaps `BaseEventStreamModel` →
  `BaseLiveStreamModel`.
- Gate: `uv run ruff format --check src tests` · `uv run ruff check src tests` ·
  `uv run basedpyright` (0 errors) · `uv run pytest tests/ -q` — record the measured count
  (baseline at 0.3.0 was 2210 passed / 1 skipped; re-measure, never copy).

**CHANGELOG (`[Unreleased]`):** `Changed` — `BaseEventStreamModel` removed and replaced by the live
`BaseLiveStreamModel` (subclass of `BaseSample`, no deprecation warning); module renamed
`models/event_stream.py` → `models/live_stream.py`; docs page `event-streams.md` →
`live-streams.md`.

**Out of scope / follow-ups:**

- css-mcp skill refs (`devel-lib/libraries/tortoise/references/*`) → css-mcp planner session.
- Root `plan.md` carries no YAML frontmatter (no `plan_only` flag) — hygiene note only; not
  changed here.
- `.opencode/skills/devel-lib-tortoise/SKILL.md:12` says "tortoise-extended (v0.1.0, git-pinned)"
  while the repo is at 0.3.0 — separate factory fix.

**Status:** done 2026-12-21 — P1–P4 landed; gate measured: `uv run ruff format --check src tests`
(157 files already formatted) · `uv run ruff check src tests` (All checks passed!) ·
`uv run basedpyright` (0 errors, 0 warnings, 0 notes) · `uv run pytest tests/ -q` (2249 passed,
1 skipped — the `test_all.py` aggregator; PostgreSQL stack up on 127.0.0.1:5434). P4 lives in the
gitignored `.opencode/` tree (nothing to commit there); the css-mcp skill refs follow-up stays
open for the css-mcp planner session.

---

## Q. Extension coverage & stream-hybrid audit (2026-12-21)

**Trigger (user, 2026-12-21):** "do we need stream fields or hybrid stream fields or hybrid
stream models? do we cover all of the main postgres plugin functions (except pgcrypt)="

**Scope ruling (user, one batched question, 2026-12-21):** record this survey in `plan.md`; plan
slices for pgvector completion, pg_trgm, ltree completion, TimescaleDB ops, stream-hybrid doc +
test; fix `citext` in `EXTENSIONS`. pgcrypto is excluded from the audit (already audited in §N).
TODOs filed 2026-12-21 — positions and status in §Q.5.

### Q.1 Measured coverage snapshot

Measured 2026-12-21 against the Docker `postgres-ext` database (`tortoise_test`): PostgreSQL 18,
`vector` 0.8.6, `ltree` 1.3, `timescaledb` 2.32.2, `pg_trgm` 1.6, `citext` 1.8, `uuid-ossp` 1.1
(`pgcrypto` 1.4 excluded).

| Extension | Covered in `src/tortoise_extended/` | Missing / defective |
|---|---|---|
| `vector` | `VectorField` (`vector(N)` / `halfvec(N)`; text codec registered per connection in `__init__.py:_pgvector_codec_init`; binary fallback); filters `__l2_distance` `<->`, `__cosine_distance` `<=>`, `__inner_product` `<#>`; `HNSWIndex` (m, ef_construction; vector/halfvec l2/ip/cosine); `IVFFlatIndex` (lists; vector/halfvec l2/ip; cosine deliberately excluded, `docs/api/indexes.md`) | `sparsevec`/`bit` field types; L1 `<+>` filter and `*_l1_ops` HNSW metric (`vector_l1_ops`, `halfvec_l1_ops`, `sparsevec_l1_ops` exist on hnsw only — no ivfflat L1 opclass); SQL helpers (`vector_dims`, `vector_norm`, `subvector`, `binary_quantize`, distance functions, vector aggregates); session GUCs (`hnsw.ef_search`, `ivfflat.probes`, ...); **defect:** `__hamming_distance`/`__jaccard_distance` registered on `VectorField` emit `<~>`/`<%>`, which pgvector defines only for `bit` (measured — both operators: `operator does not exist: vector <~> vector`, `... vector <%> vector`; `expressions/graph_filters.py:218–229`) |
| `ltree` | `LTreeField`; `GiSTIndex`; filters `__ancestor_of` `@>`, `__descendant_of` `<@`, `__match` `~`, `__ancestor_match` `?@>`, `__descendant_match` `?<@` (lquery encoder); `BaseHierarchyModel` path helpers | ltxtquery `@`; strict `^`-operators (`^@>`, `^<@`, `^~`, `^@`, `^?`); array/`?` variants (`?`, `?~`); functions `nlevel`, `subltree`, `subpath`, `lca`, `ltree2text`, `text2ltree` |
| `timescaledb` | `SampleMixin`/`BaseSample`/`BaseTimeSeriesModel` (`record`, `in_range`, `latest_per_stream`, `latest_for_stream`, `time_series` + `time_bucket` + `first`/`last`, `downsample`, `gapfill` + `locf`/`interpolate`, COPY `bulk_insert`); `HypertableManager` (create/drop/is/list/size/add_dimension/show_chunks); `CompressionManager` (columnstore enable/disable, policy, compress/decompress, stats); `RetentionPolicy`; `ContinuousAggregateManager`; migration operations | generic job API (`add_job`, `alter_job`, `delete_job`, `run_job`); chunk ops (`move_chunk`, `reorder_chunk` + policy, `merge_chunks`, `merge_chunks_concurrently`, `split_chunk`, `attach_chunk`, `detach_chunk`, `recompress_chunk`); settings (`set_chunk_time_interval`, `set_number_partitions`, `set_integer_now_func`); `approximate_row_count`, detailed size functions, chunk skipping, compaction policies; `time_bucket` `origin`/`timezone`; `generate_uuidv7`/`uuid_timestamp` |
| `pg_trgm` | extension ensured + Docker init; mentioned in docs | **zero code**: no operators (`%`, `<->`, `%>`, `<%`, `%>>`, `<<%`, `<->>`, `<<->`, `<->>>`, `<<<->`), no `similarity`/`word_similarity`/`strict_word_similarity`/`show_trgm` wrappers, no `gin_trgm_ops`/`gist_trgm_ops` index path (upstream `GinIndex`/`GistIndex` are `PartialIndex` subclasses and emit no operator class) |
| `citext` | `CitextField`; tests (equality, uniqueness, `icontains`) | **defect:** absent from `lifecycle.EXTENSIONS` (`lifecycle.py:45–52`, six names) though Docker `00-extensions.sql` creates it; `ensure_extensions()` on a non-Docker server will not create it |
| `uuid-ossp` | none in code; UUIDs generated Python-side (`UUID4Field`/`UUID7Field`, `uuid.uuid4`/`uuid.uuid7`) on a native `uuid` column | no DB-side default (`db_default=uuid_generate_v4()` etc.); `ensure_extensions()` creates it anyway — low priority, Python-side default is deliberate |

### Q.2 Stream fields / hybrid stream fields / hybrid stream models — verdict

- **No stream field types are needed.** TimescaleDB adds no column types: a hypertable is a normal
  PostgreSQL table partitioned by a time column plus an optional space dimension. `SampleMixin`
  resolves `time_field`/`stream_field` by name and validates through `_table_field`; the partition
  columns are ordinary Tortoise fields. A `StreamField` would have no SQL type to bind to.
- **No hybrid stream fields exist or are needed** — `time_bucket`/`time_bucket_gapfill` are query
  expressions, already wrapped in `SampleMixin.time_series`/`downsample`/`gapfill` returning
  `TimeBucketRow`.
- **Hybrid stream models need no new base class.** A `BaseTimeSeriesModel` subclass can declare
  any field (`VectorField`, `LTreeField`, ...), and `HybridSearch`/`GraphVectorSearch` accept any
  model. Two real gaps: (a) zero shipped/documented/tested hybrid combinations; (b) the
  TimescaleDB rule that every PK/unique index includes every partitioning column while Tortoise
  emits only single-column PKs (composite PK via raw DDL/migration — documented in
  `docs/api/time-series.md` "DDL — the composite PK requirement"). Q.4.6 covers (a) with a doc
  section + one integration test.

### Q.3 Defects (independent of the missing feature surface)

1. **`citext` missing from `lifecycle.EXTENSIONS`** — `src/tortoise_extended/lifecycle.py:45–52`
   (six entries), `tests/test_lifecycle.py:36–43` (`EXPECTED_EXTENSIONS`; module docstring :4
   and comment :35 also enumerate the list), module docstring
   (`lifecycle.py:10–14,31–33,84`), `docs/getting-started/installation.md:11–12`,
   `docs/guides/llm-reference.md:166` ("six required extensions"). Docker
   `docker/postgres-ext/scripts/00-extensions.sql` already creates seven. Fixed by slice Q.4.1.
2. **`__hamming_distance` / `__jaccard_distance` on `VectorField` emit invalid SQL** —
   `expressions/graph_filters.py:218–229` registers both in `get_vector_filters`, applied by the
   `get_filters_for_field` patch only to `VectorField`. Measured against `postgres-ext`:
   `operator does not exist: vector <~> vector` and `... vector <%> vector`. Tests only assert the
   SQL fragment (`tests/test_graph_filters.py:144–158`); `docs/api/graph-filters.md` documents
   both as usable on `embedding`. Resolved by slice Q.4.2.
3. **`__ancestor_match` / `__descendant_match` on `LTreeField` emit invalid SQL** — found
   2026-12-21 while writing the Q.4.4 TODO spec. `expressions/ltree_filters.py` registers both
   (`__ancestor_match` → `?@>`, `__descendant_match` → `?<@`); the measured `pg_operator` catalog
   (ltree 1.3) defines `?@>`, `?<@`, `?~`, `?@` only with an `ltree[]` left operand and an
   `ltree` result (array-element extract functions `_ltree_extract_isparent` /
   `_ltree_extract_risparent`), never on scalar `ltree`. Live probes on `postgres-ext`:
   `SELECT 'a.b'::ltree ?@> 'a.b'::ltree` and `SELECT 'a.b.c'::ltree ?@> 'a.b'::lquery` both fail
   with `operator does not exist: ltree ?@> …` (same for `?<@`). Tests only assert the SQL
   substring (`tests/test_ltree_criterion.py:86–112,276–288`); `docs/api/ltree-field.md:74–75`
   documents both as valid filters. There is no scalar ancestor/descendant-match operator in
   ltree — the working scalar match filters are `~` (lquery) and `@` (ltxtquery), both present or
   planned in Q.4.4. Fix approach is open — decided in the Q.4.4 question round.

### Q.4 Planned slices (user-selected 2026-12-21; TODOs filed — see §Q.5)

Answers from one batched `question()` round (2026-12-21) are recorded per slice as **QD#**.
All six slices are filed in the shared list (§Q.5); the slice specs below carry the 2026-12-21
review amendments.

#### Q.4.1 `CITEXT-EXTENSIONS` — add `citext` to `lifecycle.EXTENSIONS`

Files: `src/tortoise_extended/lifecycle.py` (add `"citext"` to `EXTENSIONS` between `"pg_trgm"`
and `"uuid-ossp"`, mirroring `00-extensions.sql` order; module docstring bullet, usage comment,
"same six names" → "same seven names"), `tests/test_lifecycle.py` (add `"citext"` to
`EXPECTED_EXTENSIONS`; rename the `...six...` test names/docstrings; module docstring :4 and
comment :35 also enumerate the extensions), `docs/getting-started/installation.md:11–12`
(include `citext` in the ensured list, drop the separate sentence),
`docs/guides/llm-reference.md:166` ("seven"), `CHANGELOG.md` `[Unreleased]` `Changed` (extension
list). Acceptance: `tests/test_lifecycle.py` green against `postgres-ext`; on a fresh database
`ensure_extensions()` creates `citext`; CLI gate clean. No open decision — user selected the fix.

#### Q.4.2 `PGVECTOR-COMPLETION` — sparsevec/bit/L1 + Hamming/Jaccard fix

State: Q.1 row `vector`.

| Decision | Answer (2026-12-21) |
|---|---|
| **QD1** — field shape | **Two new fields.** `SparseVectorField` in `fields/sparse_vector.py` wrapping pgvector `sparsevec(N)` (Python `dict[int, float]`, 1-based indices) and `BitVectorField` in `fields/bit_vector.py` wrapping PostgreSQL `bit(N)` (Python `'0'`/`'1'` string; asyncpg's native `BitString` translated at the value boundary). Each owns its Python-side value contract like `VectorField`. **Codec split (review 2026-12-21):** `__init__.py:_pgvector_codec_init` registers vector/halfvec through `_encode_vector` / `_decode_vector` (bracketed comma lists `"[0.1,0.2]"`); pgvector `sparsevec` text format is `{index:value,...}/N`, so add separate `_encode_sparsevec` / `_decode_sparsevec` (1-based `dict[int, float]` ↔ `{i:v,...}/N`) and extend the loop at `__init__.py:279` (`("vector", "halfvec")`); `bit` relies on asyncpg's native bitstring codec (`BitString`) with the str boundary translation — verify against `postgres-ext` before writing tests. |
| **QD2** — Hamming/Jaccard home | **Move to the new fields.** Remove `__hamming_distance` / `__jaccard_distance` from `get_vector_filters` (applied only to `VectorField`) and register both only on `BitVectorField`. **Measured-catalog correction to the option text:** `pg_operator` shows `<~>` (`hamming_distance`) and `<%>` (`jaccard_distance`) are defined on `bit` → `bit` only, not on `sparsevec`; the existing `JaccardDistance` docstring ("sparse vectors") is wrong and is corrected to binary vectors. `HammingDistance` / `JaccardDistance` comparators stay exported; `docs/api/graph-filters.md` examples move from `embedding` to a `bit` column. |

Settled by precedent: L1 mirrors L2 (`L1Distance` comparator, `__l1_distance` filter `<+>`,
`lte` and `[vector, threshold]` compound shape); `<+>` exists on `vector`, `halfvec` and
`sparsevec` (measured), so `__l1_distance` registers on `VectorField` and `SparseVectorField`;
HNSW metric allowlist (`indexes/hnsw_index.py:_VALID_HNSW_METRICS`) gains `vector_l1_ops`,
`halfvec_l1_ops` and the `sparsevec_*` / `bit_*` opclasses; no ivfflat L1 — pgvector has no such
opclass; opclass names for new types come from the measured catalog (`hnsw`:
`sparsevec_{l2,ip,cosine,l1}_ops`, `bit_hamming_ops`, `bit_jaccard_ops`; `ivfflat`:
`bit_hamming_ops`, `sparsevec_*` none). IVFFlat cosine exclusion stays deliberate.
Files: `src/tortoise_extended/fields/sparse_vector.py`, `fields/bit_vector.py`,
`fields/__init__.py` (exports), `expressions/graph_filters.py`, `expressions/__init__.py` (export
`L1Distance`), `indexes/hnsw_index.py`, `indexes/_dialect.py` (shared guard if extended),
`__init__.py` (exports, `_pgvector_codec_init`, `_patched_get_filters_for_field`, `__all__`),
`tests/test_sparse_vector_field.py`, `tests/test_bit_vector_field.py`,
`tests/test_graph_filters.py`, `tests/test_hnsw_index.py`, `docs/api/vector-field.md` (or
`docs/api/fields.md`) for the two new fields, `docs/api/graph-filters.md` (Hamming/Jaccard moved
to `BitVectorField`, add `L1Distance`/`__l1_distance`), `docs/api/indexes.md` (metric tables),
`docs/api/index.md` (feature list mentions L1/sparsevec/bit), `README.md` feature list,
`AGENTS.md` module layout, `CHANGELOG.md` `[Unreleased]` — `Added` (two fields, L1, metrics) and
`Changed`/`Removed` (Hamming/Jaccard no longer on `VectorField`).
Acceptance: new/updated tests green against `postgres-ext` (127.0.0.1:5434); CLI gate clean
(`uv run ruff format --check src tests`, `uv run ruff check src tests`, `uv run basedpyright`,
`uv run pytest tests/ -q`); `__all__` sorted in both modules; `tests/test_exports.py` green.

#### Q.4.3 `PGTRGM-SLICE` — trigram similarity slice

State: Q.1 row `pg_trgm`. **QD3 — answered: filters + builders + index.**
Files: `expressions/trigram_filters.py` (`get_trigram_filters` merged into the
`get_filters_for_field` patch before the fallback `return _original_get_filters(...)` at
`__init__.py:580`), `expressions/trigram.py` (annotate builders `similarity`, `word_similarity`,
`strict_word_similarity`, `show_trgm` + distance builders if a threshold comparator needs them;
each returns a pypika `Function` term like the `windows.py` / `pgcrypto.py` builders, not a
plain str), `indexes/trigram_index.py` (`TrigramIndex(method="gin" | "gist")` emitting
`gin_trgm_ops` / `gist_trgm_ops`; mirrors `indexes/ltree_index.py:GiSTIndex` with
`assert_postgres_dialect`, `_qualify_table_name`, `_get_index_name`, `_format_index_fields`;
registered into `tortoise.indexes` via the `_install_patched_attribute` loop — add
`TrigramIndex` to the tuple at `__init__.py:558` and export it from `indexes/__init__.py`),
`expressions/__init__.py` + `__init__.py` exports (`__all__` sorted), `tests/test_trigram_filters.py`,
`docs/api/trigram.md` (new page) + `docs/api/index.md` link + `docs/api/indexes.md` entry +
`docs/api/graph-filters.md` cross-ref, `README.md` feature list, `AGENTS.md` layout,
`CHANGELOG.md` `[Unreleased]` `Added`.
**Text-field predicate (review 2026-12-21 — the four classes do not share a base):** the
`isinstance` tuple is exactly `(tortoise.fields.data.TextField, tortoise.fields.data.CharField,
tortoise_extended.fields.char.CharField, tortoise_extended.fields.citext.CitextField,
tortoise_extended.fields.url.URLField)`. `PathField` is excluded explicitly (typed path column);
`CharEnumFieldInstance` inherits upstream `CharField` so it matches the `CharField` check unless
excluded — decide in the TODO and state it in the docstring. `LTreeField` and vector fields are
never matched.
Settled: filters use the operator forms
`%`/`<%`/`%>`/`<<%` (depend on the session GUCs `pg_trgm.similarity_threshold` /
`word_similarity_threshold` / `strict_word_similarity_threshold`); annotation builders expose
numeric `similarity`/`word_similarity`/`strict_word_similarity` for explicit thresholds,
mirroring `graph_filters.py`'s filter + comparator split. Operator map measured: `%` →
`similarity_op`; `<%` → `word_similarity_op`; `%>` → `word_similarity_commutator_op`; `<<%` →
`strict_word_similarity_op`; `<->` → `similarity_dist`; word/strict-word distance forms:
`<->>` / `<<->` / `<->>>` / `<<<->` (catalog: `word_similarity_dist_commutator_op`,
`word_similarity_dist_op`, `strict_word_similarity_dist_commutator_op`,
`strict_word_similarity_dist_op`).
Acceptance: `tests/test_trigram_filters.py` green against `postgres-ext` (skip pattern
`tests/_pg_env.py`); CLI gate clean; sorted `__all__`; `tests/test_exports.py` green.

#### Q.4.4 `LTREE-COMPLETION` — remaining ltree operators + functions

State: Q.1 row `ltree`.

- **QD4 — answered: filters + builders.** Extend `get_ltree_filters` with the ltxtquery and
  strict `^`-family operators; add `expressions/ltree_functions.py` with pypika builders
  `nlevel`, `subltree`, `subpath`, `lca`, `ltree2text`, `text2ltree` usable inside
  `annotate()` / `filter()`. No `BaseHierarchyModel` helpers in this pass.
- **QD5 — answered: strict + ltxtquery names.** `__strict_ancestor_of` (`^@>`),
  `__strict_descendant_of` (`^<@`), `__strict_match` (`^~`), `__ltxtquery_match` (`@`).
  Compare operator (case-insensitive `~*` / `@*` if ltree exposes them) stays out unless measured.
- **Defect Q.3.3 folded in (assumption, 2026-12-21):** remove the two invalid `?@>` / `?<@`
  filters — `__ancestor_match`, `__descendant_match` — together with their criteria/comparators/
  filter functions (`LTreeAncestorMatch`, `LTreeDescendantMatch`, `LTreeAncestorMatchOp`,
  `LTreeDescendantMatchOp`), the docs rows (`docs/api/ltree-field.md:74–75`) and their
  SQL-substring tests; record the breaking removal in `CHANGELOG.md` `[Unreleased]` `Removed`.
  **Complete removal scope (review 2026-12-21):** `src/tortoise_extended/expressions/__init__.py`
  (drop imports :23, :25 and `__all__` entries :58, :60 — otherwise package import breaks),
  `src/tortoise_extended/indexes/ltree_index.py:4` docstring, `docs/api/indexes.md:244`,
  `tests/test_ltree_field.py:172–173`, `tests/test_ltree_criterion.py:12–19,86–112,188–189,276–288`.
  Working replacements: `__match` (`~`), `__ltxtquery_match` (`@`), the strict `^` family.
  No library consumer outside these files (grep verified 2026-12-21).
  *The batched question offering remove / rework-to-scalar-SQL / guard-with-error / defer could
  not be delivered (question tool aborted on repeated server restarts); remove-pair is the
  recorded default and the user may override it before implementation.*

Files: `expressions/ltree_filters.py` (comparators, criteria, filter map, encoders — ltxtquery
versus lquery encoding must stay separate), `expressions/ltree_functions.py`,
`expressions/__init__.py`, `indexes/ltree_index.py` (docstring :4),
`__init__.py` (exports + `__all__`), `tests/test_ltree_field.py`, `tests/test_ltree_criterion.py`,
NEW `tests/test_ltree_functions.py` (live PG tests), `docs/api/ltree-field.md`,
`docs/api/index.md`, `docs/api/indexes.md:244`, `README.md`, `AGENTS.md` layout,
`CHANGELOG.md` `[Unreleased]` (`Added` new filters/builders, `Removed` the invalid pair).
`ltree_functions.py` builders return pypika `Function` terms usable in `annotate()` / `filter()`
(same contract as `windows.py` / `pgcrypto.py` builders), not raw strings.
Settled: operator/function SQL is fixed by PostgreSQL; measured signatures: `nlevel(ltree) -> int`,
`subltree(ltree, int, int) -> ltree`, `subpath(ltree, int [, int]) -> ltree`, `lca(ltree, ltree
[, ...])` (2–8 args + `ltree[]` overload). Retained filter names: `__match`, `__ancestor_of`,
`__descendant_of` and the standard `not` / `in` / `not_in` / `isnull` / `not_isnull`; the four new
names above are added (`__ancestor_match` / `__descendant_match` are removed in this slice).
Acceptance: `tests/test_ltree_field.py`, `tests/test_ltree_criterion.py` and the new live module
green against `postgres-ext` (skip pattern `tests/_pg_env.py`); CLI gate clean; sorted `__all__`;
`tests/test_exports.py` green.

#### Q.4.5 `TIMESCALE-OPS` — generic jobs, chunk management, settings

State: Q.1 row `timescaledb`. **QD6 — answered: jobs + chunks + settings.**

- **Jobs** — new flat module `src/tortoise_extended/timescale/jobs.py` (mirrors
  `timescale/retention.py`): `add_job`, `alter_job`, `delete_job`, `run_job`, `list_jobs` over
  TimescaleDB's `add_job` / `alter_job` / `delete_job` / `run_job` / `timescaledb_information.jobs`.
  **Statement form measured via `pg_proc.prokind` on postgres-ext (TimescaleDB 2.32.2, review
  2026-12-21):** functions (`SELECT`): `add_job`, `alter_job`, `delete_job`, `move_chunk`,
  `reorder_chunk`, `set_chunk_time_interval`, `set_number_partitions`, `set_integer_now_func`;
  procedures (`CALL`): `run_job`, `attach_chunk`, `detach_chunk`, `merge_chunks`, `split_chunk`.
  `list_jobs` selects `timescaledb_information.jobs`; the row `msgspec.Struct` carries at least
  `job_id`, `application_name`, `schedule_interval`, `max_runtime`, `max_retries`, `retry_period`,
  `proc_schema`, `proc_name`, `owner`, `scheduled`, `fixed_schedule`, `config`, `next_start`,
  `initial_start`, `hypertable_schema`, `hypertable_name`, `check_schema`, `check_name`.
  **Dedupe:** `HypertableManager.drop_hypertable` (`timescale/hypertable.py:285–292`) currently
  emits `SELECT delete_job(job_id) ...` inline — delegate it to the new jobs helper (single-helper
  determinism).
- **Chunk ops + settings** — on `HypertableManager` beside `show_chunks` / `add_dimension`
  (`timescale/hypertable.py`): `move_chunk`, `reorder_chunk`, `merge_chunks`, `split_chunk`,
  `attach_chunk`, `detach_chunk`; `set_chunk_time_interval`, `set_number_partitions`,
  `set_integer_now_func`. Chunk movement/reorder/merge/split take the hypertable and chunk
  identifiers the manager already resolves.
- Deferred to a later slice: `recompress_chunk`, approximate row count, detailed size functions,
  chunk skipping, compaction policies, `time_bucket` origin/timezone, `generate_uuidv7` /
  `uuid_timestamp` (Q.1 row).

Files: `timescale/jobs.py`, `timescale/hypertable.py`, `timescale/__init__.py` (exports), root
`__init__.py` (`__all__` sorted), `tests/test_timescale_jobs.py`,
`docs/api/timescale.md` (owns the HypertableManager reference — add the jobs/chunk/settings
sections), `docs/api/index.md` (`HypertableManager` line gains the new capabilities),
`README.md` feature list, `AGENTS.md` layout, `CHANGELOG.md` `[Unreleased]` `Added`.
No new dependency; all SQL stays inside the existing manager-helper pattern.
Acceptance: new tests green against `postgres-ext` (skip pattern `tests/_pg_env.py`; TimescaleDB
2.32.2); CLI gate clean; sorted `__all__`; `tests/test_exports.py` green.

#### Q.4.6 `STREAM-HYBRID-DOC` — stream + vector hybrid: docs + integration test

Scope: document and test `BaseTimeSeriesModel` + `VectorField` + `HNSWIndex` on a hypertable
(time-filtered nearest-neighbour via a `CosineDistance` annotation), including the composite-PK
requirement and the `hnsw.ef_search` note; prose section in `docs/api/time-series.md` + README
pointer; one integration test module `tests/test_stream_hybrid.py` following the
`tests/_pg_env.py` skip pattern. No new base class. Out of scope: stream + FTS (`HybridSearch`
on a hypertable) until asked. **Dependency (review 2026-12-21):** blocked until §R lands —
`RENAMETS-CODE` (4204) + `RENAMETS-DOCS` (4206) — so `BaseTimeSeriesModel` and
`docs/api/time-series.md` exist before 4230/4231 dispatch.
Acceptance: `tests/test_stream_hybrid.py` green against `postgres-ext` (skip pattern
`tests/_pg_env.py`); CLI gate clean; links resolve.

### Q.5 Status & gate

Six slices **filed** in the shared todo list 2026-12-21 (owner `ses_e4e11e921ffeHHKpKSTeYCMOKW`):
umbrella position 4219 (`EXT-COVERAGE-Q`) + 12 slice rows 4220–4231 (code/tests/docs per slice:
4220 CITEXT-EXTENSIONS, 4221 CITEXT-TESTS, 4222 PGVEC-CODE, 4223 PGVEC-TESTS, 4224 TRIGRAM-CODE,
4225 TRIGRAM-TESTS, 4226 LTREE-CODE, 4227 LTREE-TESTS, 4228 TIMESCALE-CODE, 4229 TIMESCALE-TESTS,
4230 STREAM-HYBRID-DOCS, 4231 STREAM-HYBRID-TESTS). User readiness confirmed 2026-12-21 ("Ready —
execute all six").

**Review (css-reviewer-sub, Track 2 + Track 3, 2026-12-21):** verdict FIX-FIRST — findings
folded into Q.4.1–Q.4.6 (ltree removal scope, trigram `isinstance` tuple, sparsevec codec split,
TimescaleDB SELECT/CALL forms, docs + CHANGELOG + acceptance per slice, shared-file map, §R
dependency for 4230/4231). Re-checked against the tree; implementation may proceed in the order
below.

**Dependency gate:** STREAM-HYBRID-DOCS (4230) and STREAM-HYBRID-TESTS (4231) stay **blocked**
until §R lands — `RENAMETS-CODE` (4204) and `RENAMETS-DOCS` (4206) — since they name
`BaseTimeSeriesModel` and `docs/api/time-series.md`.

**Worker-disjointness (full shared-file set, review 2026-12-21):** PGVEC-CODE (4222),
TRIGRAM-CODE (4224), LTREE-CODE (4226) and TIMESCALE-CODE (4228) must be **serialized** — each
edits, or may edit, `src/tortoise_extended/__init__.py`, plus these shared files:
`src/tortoise_extended/expressions/__init__.py` (PGVEC/LTREE/TRIGRAM),
`src/tortoise_extended/fields/__init__.py` (PGVEC), `src/tortoise_extended/indexes/__init__.py`
(TRIGRAM), `README.md` (all), `docs/api/indexes.md` (PGVEC + TRIGRAM),
`docs/api/graph-filters.md` (PGVEC + TRIGRAM), `docs/api/index.md` (all four), `AGENTS.md` layout
(all), and `CHANGELOG.md` `[Unreleased]` (all). `CITEXT-EXTENSIONS` (4220) and `CITEXT-TESTS`
(4221) are independent of the four feature slices and may run alongside the first one. Test TODOs
(4221/4223/4225/4227/4229/4231) run after their code TODO lands and are authored by `css-tester`.

**Gate conventions for every code slice:** insert exports alphabetically in the top-level
`__all__` **and** the owning subpackage `__all__` (`tests/test_exports.py` asserts
`__all__ == sorted(...)`, subpackage importability, and that every `fields.__all__` /
`indexes.__all__` name is present top-level); verification is the CLI gate — `uv run ruff format
--check src tests`, `uv run ruff check src tests`, `uv run basedpyright` (0 errors), `uv run
pytest tests/ -q` with the Docker PostgreSQL stack `postgres-ext` up on 127.0.0.1:5434 (unset
`VIRTUAL_ENV PYTHONPATH UV_PROJECT_ENVIRONMENT` first); integration tests use the
`tests/_pg_env.py` skip pattern.

**Progress (2026-12-21):**
- Q.4.1 `CITEXT-EXTENSIONS` (4220) **done** — commit `b118b9e`: `lifecycle.EXTENSIONS` =
  `("vector", "ltree", "timescaledb", "pgcrypto", "pg_trgm", "citext", "uuid-ossp")` (seven),
  docstring/usage/return doc updated, `installation.md`, `llm-reference.md`,
  `CHANGELOG.md` `[Unreleased]` `Changed`. Verified: ruff format/check clean, basedpyright
  0/0/0 on `lifecycle.py`; live `ensure_extensions()` probe returned seven names with
  `pg_extension` `citext` present.
- Q.4.1 `CITEXT-TESTS` (4221) dispatched to `css-tester-sub` (`ses_d676c63cbffedOUhMMzHazieyC`);
  Q.4.2 `PGVEC-CODE` (4222) dispatched to `css-developer-sub`
  (`ses_d676c63c9ffeUNLwm4UNinfyaB`).
- Q.4.6 `STREAM-HYBRID-DOCS` (4230) **done** — commit `bbbc345`: `docs/api/time-series.md`
  `## Stream + vector hybrid` section + README pointer. `STREAM-HYBRID-TESTS` (4231) **done** —
  commit `66b2258`: `tests/test_stream_hybrid.py` (11 passed against `postgres-ext`, format/check
  clean). §R docs landed (`7cc3617`), so the Q.4.6 dependency gate cleared.
- Q.4.2 `PGVEC-CODE` (4222) **done** — commit `68efc8e`: `fields/sparse_vector.py`,
  `fields/bit_vector.py`, `L1Distance`/`__l1_distance`, bit + sparse filter maps (Hamming /
  Jaccard moved off `VectorField`), HNSW/IVFFlat metric allowlists, separate sparsevec text
  codec, docs (`fields.md`, `graph-filters.md`, `indexes.md`, `index.md`, `vector-field.md`,
  `overview.md`), README, AGENTS, CHANGELOG. Verified: ruff format/check clean, basedpyright
  0/0/0, `test_exports.py` + `test_hnsw_index.py` 301 passed, live probe of both fields + all
  filters. (The worker hit the account free-usage limit mid-slice; planner finished docs and
  verified.) `PGVEC-TESTS` (4223) **done** — commits `f405f6f` + `2355c37`:
  `tests/test_sparse_vector_field.py`, `tests/test_bit_vector_field.py`,
  `tests/test_graph_filters.py` (Hamming/Jaccard on bit map, L1 cases), `tests/test_hnsw_index.py`
  (new metrics, ivfflat `bit_hamming_ops`). The tests exposed a real bug — `SparseVectorField.to_python_value`
  raised `TypeError` for a non-bytes value from `Model.__init__`; fixed with a bytes-like guard
  and widened input annotation. Verified: ruff format/check clean, basedpyright 0/0/0, 489 passed
  (4 test modules + `test_exports.py`) against `postgres-ext`.
- Q.4.3 `TRIGRAM-CODE` (4224) **done** — commit `e86a7a5`: `expressions/trigram_filters.py`
  (9 filters: `%`/`<%`/`%>`/`<<%` + five distance ops with plain pattern or `[pattern, threshold]`,
  identity value encoder), `expressions/trigram.py` (`similarity`/`word_similarity`/
  `strict_word_similarity`/`show_trgm` builders), `indexes/trigram_index.py`
  (`TrigramIndex(method="gin"|"gist")`), stubs/indexes.pyi, root + expressions exports (sorted
  `__all__`), `docs/api/trigram.md` + indexes/graph-filters/index + README/AGENTS/CHANGELOG.
  Filter merge is gated on the exact five-class tuple (tortoise `TextField`/`CharField`, extended
  `CharField`, `CitextField`, `URLField`; `CharEnumFieldInstance` matches via `CharField`;
  `PathField`/`LTreeField`/vector excluded). Verified: ruff format/check clean (166 files),
  basedpyright 0/0/0, `test_exports.py` 307 passed, live probe: all 9 filters, `similarity`/
  `show_trgm` annotate, `gin_trgm_ops` DDL, exclusions.
- Q.4.5 `TIMESCALE-CODE` (4228) **done** — sibling planner session committed the code
  (`0f1f543`: `timescale/jobs.py` with `JobsManager`/`JobInfo`, `timescale/hypertable.py` chunk
  ops + settings, `timescale/__init__.py`, `docs/api/timescale.md`) and this session the shared
  remainder (`a3eb117`: root `__init__` `JobInfo`/`JobsManager` exports, README, AGENTS,
  `docs/api/index.md`, CHANGELOG). `TIMESCALE-TESTS` (4229) **done** — sibling commit `087d354`:
  `tests/test_timescale_jobs.py`.
- Q.4.3 `TRIGRAM-TESTS` (4225) **done** — commit `6591282`: `tests/test_trigram_filters.py`
  (158 passed live against `postgres-ext`: filter map on text-backed fields only, 4 boolean ops
  incl. GUC threshold, 5 distance ops plain + `[pattern, threshold]`, compound rejection,
  parameterized patterns, annotations, `TrigramIndex` gin/gist DDL + invalid method +
  deconstruct). ruff format/check clean, basedpyright 0/0/0.
- Q.4.4 `LTREE-CODE` (4226) **done** — commit `7979828`: `expressions/ltree_filters.py` adds
  `__strict_ancestor_of` (`^@>`), `__strict_descendant_of` (`^<@`), `__strict_match` (`^~`),
  `__ltxtquery_match` (`@`, separate `_ltxtquery_encoder` from the lquery encoder) and REMOVES
  the invalid `__ancestor_match` / `__descendant_match` (`?@>` / `?<@`) criteria, comparators
  and filter functions; NEW `expressions/ltree_functions.py` builders `nlevel`, `subltree`,
  `subpath`, `lca` (2–8 paths, `ValueError` outside), `ltree2text`, `text2ltree`; root +
  expressions exports (sorted `__all__`); `indexes/ltree_index.py` docstring; docs
  (`ltree-field.md`, `indexes.md`, `architecture/overview.md`, `index.md`, README, AGENTS,
  CHANGELOG Added + Changed breaking). Verified: ruff format/check clean (169 files),
  basedpyright 0/0/0, `test_exports.py` 307 passed; the only failing modules are
  `tests/test_ltree_criterion.py` (imports removed names) and
  `tests/test_ltree_field.py:172–173` — the `LTREE-TESTS` (4227) scope.
- **Assumption recorded (Q.3.3):** the `?@>` / `?<@` pair was removed in `LTREE-CODE` per the
  recorded remove-pair assumption (the batched question was never deliverable — question tool
  aborted on server restarts); the user was flagged before and after the slice landed and may
  still override it (rework to scalar-SQL / guard-with-error are the alternatives).
- Q.4.4 `LTREE-TESTS` (4227) **done** — commit `1b59a26`: `tests/test_ltree_criterion.py` /
  `tests/test_ltree_field.py` updated for the `?@>`/`?<@` removal and new strict/ltxtquery
  filters; NEW `tests/test_ltree_functions.py` (66 tests: builders, `lca` 2–8 arity, live
  `nlevel`/`subltree`/`subpath`/`lca`/`ltree2text`/`text2ltree`, strict + ltxtquery filters,
  parameterization). 477 passed across the four target modules.
- **Full-suite stale tests fixed (§Q.4.2 fallout)** — commit `c95481c`: `tests/test_graph_criterion.py`
  (Hamming/Jaccard moved off `get_vector_filters`, now asserted absent) and
  `tests/test_registration.py` (three codec registrations: vector, halfvec, sparsevec;
  isolation still asserted); rows 4240/4241. Umbrella 4219 completed after the full gate:
  ruff format/check clean (170 files), basedpyright 0/0/0, `uv run pytest tests/ -q` →
  **2701 passed, 35 skipped** (Redis AUTH skips; `REDIS_PASSWORD` unset).
- **Free-usage limit:** `css-*` subagents intermittently error with "Free usage limit reached"
  (account budget); several died mid-slice after writing their files — the planner verified
  and committed those. Stage explicit paths and re-check `git status` before every commit
  (another primary planner session works the same §Q list; it landed the TIMESCALE slice).

Earlier planning-mode note (retained for the record): `CITEXT-EXTENSIONS` (Q.4.1) is a one-file
mechanical source change plus docs — planner-direct; the other five are multi-file feature slices
— one code TODO + one css-tester TODO each. Defect Q.3.3's fix choice (remove the invalid ltree
`?@>`/`?<@` filters) is a recorded assumption: the batched question could not be delivered
(question tool aborted on server restarts).

---

## R. Rename `BaseLiveStreamModel` → `BaseTimeSeriesModel` (2026-12-21)

**Trigger (user, 2026-12-21):** "is LiveStream even the correct deterministic name on that lower
level since main focus is timeseries". `BaseLiveStreamModel` carries zero behaviour over
`BaseSample` (`class BaseTimeSeriesModel(BaseSample)` body is only `Meta: abstract = True`) and
has no live/realtime semantics — it is a TimescaleDB time-series hypertable base whose optional
space partition column is named `stream_field`. The deterministic name is time-series.

**Decisions (user answers, one batched question round, 2026-12-21):**

| # | Decision | Answer |
|---|---|---|
| RD1 | name + paths | **rename** `BaseLiveStreamModel` → `BaseTimeSeriesModel`: `src/tortoise_extended/models/live_stream.py` → `src/tortoise_extended/models/time_series.py`; `docs/api/live-streams.md` → `docs/api/time-series.md`; every relative link updated |
| RD2 | role | unchanged — live, non-deprecated abstract subclass of `BaseSample`, identical behaviour |
| RD3 | old name | removed outright, no alias; the `[Unreleased]` CHANGELOG entry is rewritten to the final name (the intermediate name never shipped) |
| RD4 | timing | land **before** the §Q slice TODOs are filed, so Q.4.6 names the final class and docs page |
| RD5 | `.opencode/**` | factory-owned (rule 11), not edited here. `.opencode/skills/devel-lib/libraries/tortoise/references/event-streams.md` currently still carries pre-§P text (`BaseEventStreamModel` deprecated alias) — factory follow-up after the in-flight skill restructure (row `4201`) settles |

**Scope:** full repo (src, tests, docs/, README, AGENTS.md, CHANGELOG.md, plan.md §A/§F/§I
forward-ref notes). Prose rewrite, not find-replace: the docs page presents `BaseTimeSeriesModel`
as the time-series base subclass of `BaseSample`, with no "live stream" wording.

**Part map** (`Depends on` is the row-level dependency; rows with the same dependency may run in
parallel only where their file cells are disjoint):

| Part | TODO | Depends on | Files |
|---|---|---|---|
| code | `RENAMETS-CODE` | — | `src/tortoise_extended/models/live_stream.py` (git mv → `src/tortoise_extended/models/time_series.py`), `src/tortoise_extended/models/__init__.py`, `src/tortoise_extended/models/sample.py`, `src/tortoise_extended/__init__.py`, `src/tortoise_extended/timescale/__init__.py`, `src/tortoise_extended/timescale/stream.py` |
| tests | `RENAMETS-TESTS` | RENAMETS-CODE | `tests/test_exports.py`, `tests/test_sample_mixin.py` |
| docs | `RENAMETS-DOCS` | RENAMETS-CODE | `docs/api/live-streams.md` (git mv → `docs/api/time-series.md`), `docs/api/{index,models,graph}.md`, `docs/architecture/{overview,design-decisions}.md`, `docs/guides/llm-reference.md`, `docs/index.md`, `README.md`, `AGENTS.md`, `CHANGELOG.md` (planner-direct mechanical pass; `models.md:107` anchor `#ingestion--copy` keeps its heading) |
| skill | `RENAMETS-SKILL` | out-of-batch row `4201` settles | dispatch-only to `css-factory-sub` (rule 11): `.opencode/skills/devel-lib/libraries/tortoise/references/event-streams.md` (confirm/rename target file), `references/model-bases-and-fields.md:30–31`, `references/timescaledb-hypertables.md`, `SKILL.md`, `.opencode/skills/devel-lib/references/tortoise.md:191,255`. Note: §P's row path `.opencode/skills/devel-lib-tortoise/**` no longer exists — the live path is `devel-lib/libraries/tortoise/...` |
| plan | `RENAMETS-PLAN` | RENAMETS-CODE, RENAMETS-TESTS, RENAMETS-DOCS | this §R status + the forward-ref notes `plan.md:149` (§A), `:481–483` (§F), `:1060` (§I), `:1151` (§I) — planner-direct |

**Acceptance:**
- `grep -rn "BaseLiveStreamModel\|live_stream\|live-streams"` over
  `src/ tests/ docs/ README.md AGENTS.md CHANGELOG.md` = 0.
- prose check: `grep -rni "live[ -]stream"` over the same paths = 0 (catches "live stream base" /
  "Live streams" wording the identifier grep misses).
- positive check: `BaseTimeSeriesModel` in both `src/tortoise_extended/models/__init__.py:__all__`
  and `src/tortoise_extended/__init__.py:__all__`; `BaseLiveStreamModel` absent from both and
  `hasattr(tortoise_extended, "BaseLiveStreamModel") is False`.
- plan.md matches the old name only in rename-narration notes: `plan.md:149`, `:1151`, §P, §R.
- CLI gate clean (ruff format/check, basedpyright, pytest).


**Status (2026-12-21):** done — RENAMETS-CODE `26bd3f6`, RENAMETS-TESTS `87b8994`, RENAMETS-DOCS
`7cc3617` (page rename landed in `148cb73`), RENAMETS-PLAN this edit. Gate measured: `uv run ruff
format --check src tests` 157 files already formatted, `uv run ruff check src tests` All checks
passed, `uv run basedpyright` 0 errors / 0 warnings / 0 notes, `uv run pytest tests/ -q` 2217
passed / 35 skipped (Redis live tests skipped without `REDIS_PASSWORD`; PG `postgres-ext` up).
Greps: `grep -rni "live[ -]stream|live_stream"` over `src/ tests/ docs/ README.md AGENTS.md
CHANGELOG.md` = 0; the only remaining `BaseLiveStreamModel` hits are the intentional negative
assertion sites in `tests/test_exports.py:119,124-127` (`TestTimeSeriesRename`). `plan.md` keeps
old names only in rename-narration notes (`:149`, `:1151`, §P, §R). RENAMETS-SKILL (row `4207`)
**done** (2026-12-21, `css-factory-sub`) after row `4201` settled: the factory session renamed
`css-mcp-planner` → `css-planner` (4201; tool-proxy §12 + session-reuse delegation rule added,
`verify-agent.py --skill/--agent/--selftest` PASS, fleet clean after 4244 fixed
`css-tester.md`'s dangling `css-py314-devel`, 4244; 4245 aligned its doctrine pointer with the
`css-tester-sub` twin — `devel-py314` `references/testing-doctrine.md`); fleet gate 0 FAIL /
312 PASS across 15 agents + 13 skills; devel-lib renamed
`libraries/tortoise/references/event-streams.md` → `time-series.md` and updated
`model-bases-and-fields.md` (row 31 → `BaseTimeSeriesModel`) + `timescaledb-hypertables.md:6` +
`references/tortoise.md:191,255`; grep for `BaseEventStreamModel|BaseLiveStreamModel|
event-streams` over devel-lib = 0, `--skill devel-lib` PASS. `.opencode/` is gitignored, so the
factory edits live on disk only. Umbrella RENAMETS (row `4203`) complete.

---

## S. README restructure + GitHub-rendered docs index (2026-12-21)

**Trigger (user, 2026-12-21, twice):** "make the main readme more concise, add instead of index
in docs README.md for github markdown and in main README begin with big feature list. next section
pointer to when to use each field, model, index, feature, etc. but don't remove the information if
its unique (README.md). migrate then to other doc file or create new".

**Decisions (planner, user direction explicit):**

| # | Decision | Answer |
|---|---|---|
| SD1 | README shape | (1) title + one-paragraph what; (2) **big grouped feature list**; (3) **"When to use what"** pointer table — every field, model base, index, and feature → its docs page; (4) short quickstart (install + one vector example); (5) import-order warning (3 lines); (6) testing/dev pointer; (7) docs pointer; (8) license. Hard budget: `wc -l README.md` ≤ 160. |
| SD2 | docs index | `git mv docs/index.md docs/README.md` — GitHub renders `docs/README.md` as the directory index; update the page title and keep the full TOC (add `api/time-series.md` and the new `guides/development.md`). No inbound repo links point at `docs/index.md` (verified by review 2026-12-21); CHANGELOG/plan history stays as written. |
| SD3 | no information loss | Every README section is mapped before trimming: module reference examples → matching `docs/api/*.md` (add the example there if missing); architecture tree → pointer to `AGENTS.md` §Repository Layout alone (`docs/architecture/overview.md` is the component/module map, not a file tree); graph-base note → **add** the `NotImplementedError` + `indexes = ()` opt-out paragraph to `docs/api/graph.md` (it exists only at `docs/api/models.md:470` today); design decisions → `docs/architecture/design-decisions.md` (covers all three, but **add** the `DISTINCT ON → latest_per_stream` row to its raw-SQL section); Docker → `docs/docker/setup.md` + `docs/docker/configuration.md` (the version pins live in configuration.md:108); dependencies → `docs/getting-started/installation.md`; testing/dev commands → **new** `docs/guides/development.md`. |
| SD4 | timing | after RENAMETS-DOCS so the README rewrite uses `BaseTimeSeriesModel` / `docs/api/time-series.md` from the start |

**Parts** (`Depends on` column encodes the row-level order):

| Part | TODO | Depends on | Files |
|---|---|---|---|
| migrate unique content | `READMES-MIGRATE` | RENAMETS-DOCS | `docs/api/{vector-field,indexes,graph-filters,recursive-cte,graph-traversal,pathfinding,hybrid-search,migrations,graph}.md`, `docs/architecture/{overview,design-decisions}.md`, **new** `docs/guides/development.md` |
| docs index | `READMES-DOCS-INDEX` | READMES-MIGRATE, RENAMETS-DOCS | `git mv docs/index.md docs/README.md` + TOC refresh (adds `guides/development.md`; `api/time-series.md` is already repointed by RENAMETS-DOCS) |
| README rewrite | `READMES-README` | READMES-MIGRATE, READMES-DOCS-INDEX | `README.md` (feature list first, "When to use what" table, trimmed sections) |
| verify + plan | `READMES-PLAN` | READMES-MIGRATE, READMES-DOCS-INDEX, READMES-README | §S Status line, link + line-budget verification — planner-direct |

**Acceptance:** `wc -l README.md` ≤ 160 and it opens with the feature list and a "When to use
what" table; every trimmed section has a working pointer; `docs/README.md` renders the full TOC;
no unique README content lost (mapping in `READMES-MIGRATE` completion note); every relative
markdown link resolves — checked with a shell loop: for each `f` in `README.md docs/**/*.md`, every
`](target.md)` (strip `#anchor`) resolves relative to `dirname "$f"`.

**Status (2026-12-21):** done — READMES-MIGRATE `9d27091` (mapping: README-unique content moved to
`docs/api/graph.md` Notes Meta.indexes/`NotImplementedError` paragraph, `docs/architecture/
design-decisions.md` raw-SQL capability table incl. `DISTINCT ON → BaseTimeSeriesModel.
latest_per_stream`, `docs/architecture/overview.md` module table completed for every README-tree
module, new `docs/guides/development.md`; the api pages already carried every README example /
parameter), READMES-DOCS-INDEX `d0e2fce` (`docs/index.md` → `docs/README.md`, TOC entry for
`guides/development.md`), READMES-README `464d467` (`README.md` 126 lines ≤ 160: grouped feature
list first, "When to use what" table with one row per field / model base / index / feature + LLM
Reference pointer, quick start, import-order section, dev/docs pointers, MIT), READMES-PLAN this
edit. Verification: 150 relative markdown links across `README.md` + `docs/**/*.md` all resolve;
`wc -l README.md` = 126; `docs/README.md` 54 lines; grep `live[ -]stream|BaseLiveStreamModel|
live-streams|live_stream` over README/docs/src/AGENTS/CHANGELOG = 0 (tests: negative assertions
only). New page created: `docs/guides/development.md`.

---

## T. Release 0.4.0 — extension coverage slices (2026-12-21)

**Trigger (user, 2026-12-21):** "after EVERYTHING is DONE, bump version and push".

**Decision.** Cut the accumulated `[Unreleased]` content as `0.4.0` (minor: new public API —
`SparseVectorField` / `BitVectorField`, L1, pg_trgm slice, ltree strict/ltxtquery filters +
builders, `JobsManager` + chunk ops/settings, `citext` extension — with two documented
`**Breaking:**` entries: Hamming/Jaccard moved off `VectorField`, `BaseEventStreamModel` →
`BaseTimeSeriesModel` rename, invalid ltree `?@>`/`?<@` pair removed). Same protocol as §O:
`pyproject.toml` 0.3.0 → 0.4.0, `uv lock` (one line, 28 packages unchanged), `[Unreleased]` cut
as `## [0.4.0] - 2026-12-21` and reopened empty, annotated tag `v0.4.0` on the release commit,
then `git push origin main --tags`. Install pins moved from `v0.3.0` to `v0.4.0` in the seven
places across six files (`README.md`, `docs/api/cache.md`, `docs/getting-started/installation.md`
×3, `docs/guides/migration.md`, `docs/guides/caching.md`).

**Gate (2026-12-21, working tree at the release commit).** `uv run ruff format --check src tests`
→ **170 files already formatted** · `uv run ruff check src tests` → **All checks passed** ·
`uv run basedpyright` → **0 errors, 0 warnings, 0 notes** · `uv run pytest tests/ -q` →
**2701 passed, 35 skipped** (Redis live tests skip without `REDIS_PASSWORD`). Docs truth pass
from the 0.3.0 release (§O) stands; no page quotes a test count.

---

## U. "When to use / when NOT to use" coverage for every export (2026-12-21)

**Trigger (user, 2026-12-21):** "look for the docs again and make sure every feature, field,
model, mixin, WHATEVER has its section in when to use when to use not."

**Audit finding.** `docs/guides/llm-reference.md` (declared the single when-to-use file) named
only ~70 of the 176 public exports (`tortoise_extended.__all__` + subpackage `__all__`); 83
top-level exports were absent, including `CharEnumField`, `CachedField`/`RedisPrimaryField`/
`CachedFieldsMixin`, `SampleMixin`, `SparseVectorField`/`BitVectorField`, `HammingDistance`/
`JaccardDistance`, `L1Distance`, `NodeTree`, `GraphVectorHit`, `TraversalNode`/`NeighborNode`,
`JobsManager`/`JobInfo`, `TimeBucketRow`, `CreateContinuousAggregate`, serializers, and most
exceptions. Neither file had a "Not when" column.

**Changes (planner-direct `.md`, TODO row `4246`):**
- `docs/guides/llm-reference.md` — Decision Tree extended to all subsystems; "Which Graph
  Layer?" and "Which Model Base?" tables gain "Not when"; old Module Map replaced by
  per-export tables grouped Fields/cached · Indexes · vector/bit/ltree/trigram filters,
  comparators and builders · Graph/pathfinding · Models/mixins/querysets · Time-series/
  TimescaleDB/migrations · Redis cache · Query helpers/windows/fusion/FTS · pgcrypto/lifecycle/
  errors, each row `Name | Import | Use when | Not when`, plus the full exception hierarchy.
  Fixed a relative link introduced during the edit (`api/exceptions.md` → `../api/exceptions.md`).
- `README.md` §When to use what — rewritten as area tables `Need | Use | Not when | Docs`
  covering every public field, model, mixin, manager, helper and error; kept 160 lines
  (`wc -l` = 160) and links to the llm-reference matrix for the per-export import paths.
- `docs/README.md` — guide entry renamed `LLM Reference — When to Use What (use / not-use
  matrix for every export)`.

**Verification (2026-12-21):** script over `tortoise_extended.__all__` + `fields/indexes/models/
expressions/timescale/cache` `__all__` + exceptions = 176 names → **0 missing** in both
`docs/guides/llm-reference.md` and `README.md`; **148** inline `from tortoise_extended … import`
statements in the matrix execute cleanly; relative markdown links across `README.md` +
`docs/**/*.md` (44 files) — new/edited links resolve (remaining checker hits are pre-existing
code-type false positives in `fusion.md`/`time-series.md` and GitHub-slug underscore handling).

**Follow-up (user, 2026-12-21):** "concise and feature centred … [when to use / not] belongs
somewhere in docs and should have a pointer reference directly after the feature section."
`README.md` §When to use what tables removed (content already in `docs/guides/llm-reference.md`,
token check: no README-only name); replaced by a 4-line pointer directly after the feature list
to the LLM Reference matrix + `docs/README.md`. `README.md` now 101 lines, feature-centred.

---

## V. Remove the symmetric pgcrypto pair (`PGPSymEncrypt` / `PGPSymDecrypt`) — 2026-12-22

**Trigger (user, 2026-12-22):** "remove the features symmetric de and encryption from pgcrypt" —
clarified: "we only need some functions like digest etc and the EncryptedField".

**Scope ruling (user, 2026-12-22).** Keep `Digest`, `DigestHex`, `HMACDigest` and
`PGPEncryptedField`. Remove the symmetric-encryption wrappers `PGPSymEncrypt` /
`PGPSymDecrypt` and their pypika terms (`_PGPSymFunction`, `_PGPSymEncryptFunction`,
`_PGPSymDecryptFunction`). Removal is **outright, no alias/deprecation shim**, recorded under
`CHANGELOG.md` `[Unreleased]` `### Removed` as **Breaking:** — same protocol as §P (PD4) and
§R (RD3).

**Nothing else changes:** `lifecycle.EXTENSIONS` keeps `pgcrypto` (digest/hmac still need it),
`PgCryptoError` stays (algorithm allowlist), `PGPEncryptedField` stays a `bytea` storage column
and is still registered in `fields/_cache_codec.py` (field list, untouched).

**Parts** (`Depends on` is the row-level dependency; disjoint file cells may run in parallel):

| Part | TODO | Depends on | Files |
|---|---|---|---|
| code | `PGCRYPTO-REMOVE-CODE` (`css-developer-sub`) | — | `src/tortoise_extended/expressions/pgcrypto.py`, `src/tortoise_extended/expressions/__init__.py`, `src/tortoise_extended/__init__.py`, `src/tortoise_extended/fields/pgcrypto.py` |
| tests | `PGCRYPTO-REMOVE-TESTS` (`css-tester-sub`) | code | `tests/test_pgcrypto.py`, `tests/test_pgp_encrypted_field.py` |
| docs | `PGCRYPTO-REMOVE-DOCS` (planner-direct `.md`) | code, tests | `docs/api/pgcrypto.md`, `docs/api/fields.md`, `docs/api/index.md`, `docs/architecture/overview.md`, `docs/guides/llm-reference.md`, `README.md`, `AGENTS.md`, `CHANGELOG.md` |
| skill | `PGCRYPTO-REMOVE-SKILL` (`css-factory-sub`, rule 11) | — | `.opencode/skills/devel-lib/libraries/tortoise/references/model-bases-and-fields.md:65`, `monkey-patches.md:11–13` (gitignored tree — on disk only) |
| plan | `PGCRYPTO-REMOVE-PLAN` | all | this §V status (planner-direct) |

**Contract — code:**

- `expressions/pgcrypto.py`: delete `_PGPSymFunction`, `_PGPSymEncryptFunction`,
  `_PGPSymDecryptFunction`, `PGPSymEncrypt`, `PGPSymDecrypt` (lines 216–328); `__all__` becomes
  `["Digest", "DigestHex", "HMACDigest"]`. Digest/HMAC classes, `_validate_algorithm`,
  `KeyArg`/`DataArg`, `_PGCRYPTO_ALGORITHMS` unchanged. (`app.encryption_key` stays as the
  example HMAC GUC name.)
- `expressions/__init__.py`: drop the `PGPSymDecrypt` / `PGPSymEncrypt` imports (lines 44–45)
  and `__all__` entries (96–97). `__init__.py`: drop the same two imports (140–141) and `__all__`
  entries (848–849). Both `__all__` lists stay sorted (top-level count drops by 2).
- `fields/pgcrypto.py` (docstrings + error message only, class contract unchanged):
  module docstring drops the `PGPSymEncrypt`/`PGPSymDecrypt` update/annotate example and the
  `Requires: … pgp_sym_* helpers need CREATE EXTENSION pgcrypto` sentence; class docstring pairs
  the field with an application-side encryptor (blind index via `HMACDigest` stays); the
  `to_db_value` `str` refusal message drops `PGPSymEncrypt(...)` and keeps the substring
  `stores ciphertext bytes, not str` (asserted by `test_str_is_refused_by_name`).

**Contract — tests:**

- `tests/test_pgcrypto.py`: module docstring `(hash/digest + symmetric PGP)` → `(hash/digest)`;
  drop the two `PGPSym*` imports and the two `_PGPSym*Function` imports; delete the six SQL
  tests (`test_pgp_sym_encrypt_renders_function_and_arguments`,
  `test_pgp_sym_encrypt_omits_options_when_none`, `test_pgp_sym_decrypt_renders_function`,
  `test_pgp_sym_key_expression_renders_verbatim`,
  `test_pgp_sym_string_key_escapes_embedded_quote`,
  `test_pgp_sym_outer_classes_render_through_function_chain`) and the two integration tests
  (`test_pgp_sym_encrypt_decrypt_roundtrip`, `test_pgp_sym_decrypt_wrong_key_raises`). The
  digest/HMAC/allowlist tests stay green untouched.
- `tests/test_pgp_encrypted_field.py`: drop the `PGPSym*` import; module docstring
  "decryption" → "ciphertext storage"; delete `test_pairs_with_pgp_sym_helpers`; rewrite
  `test_ciphertext_is_not_reversible_by_comparison` and `test_encrypt_into_the_column_then_decrypt`
  to application-side ciphertext bytes (no raw `pgp_sym_*` SQL, no pgcrypto calls) so the field
  still proves bytea round-trip + opaque bytes; drop the now-unused `plain_text` model field.
- Negative assertions: `not hasattr(tortoise_extended, "PGPSymEncrypt")` /
  `"PGPSymDecrypt"` and absent from `tortoise_extended.expressions.__all__` + root `__all__`;
  `tests/test_exports.py` stays green.

**Contract — docs:**

- `docs/api/pgcrypto.md`: title blurb "hash/digest and symmetric-encryption" → "hash/digest";
  overview drops "and the symmetric PGP family (`pgp_sym_encrypt`, `pgp_sym_decrypt`)"; Import
  block lists three names ("All three"); delete the `## PGPSymEncrypt` and `## PGPSymDecrypt`
  sections; Security Notes keep HMAC key guidance; Storage type paragraph keeps
  `PGPEncryptedField` without any pgp_sym wording.
- `docs/api/fields.md` (`## PGPEncryptedField`, 741–808): drop "(or by the `pgp_sym_*` helpers)";
  Usage example uses an application-side encryptor producing bytes; closing line says
  "Requires nothing beyond `bytea`".
- `docs/api/index.md:23` pgcrypto bullet → `(Digest, DigestHex, HMACDigest)`; import block
  126–133 drops the two names and the root-import comment.
- `docs/architecture/overview.md:110` → `Digest`, `DigestHex`, `HMACDigest`.
- `docs/guides/llm-reference.md`: decision-tree row 42 → `pgcrypto Digest / HMACDigest +
  PGPEncryptedField`; row 130 `PGPEncryptedField` drops `(`PGPSymEncrypt`)` and says
  application-supplied ciphertext bytes; delete row 302 (`PGPSymEncrypt` / `PGPSymDecrypt`).
- `README.md:36` → `Digest`, `DigestHex`, `HMACDigest` (feature list `:33` keeps
  `PGPEncryptedField`).
- `AGENTS.md:31–33` drops "and `PGPSymEncrypt` / `PGPSymDecrypt`"; `:243` comment →
  `# digest/hmac SQL wrappers`.
- `CHANGELOG.md` `[Unreleased]` new `### Removed` — **Breaking:** `PGPSymEncrypt` /
  `PGPSymDecrypt` (and their pypika terms) removed from `expressions/pgcrypto.py`,
  `tortoise_extended.expressions` and the package root; keep `Digest` / `DigestHex` /
  `HMACDigest` / `PGPEncryptedField`.

**Contract — skill (factory):** `model-bases-and-fields.md:65` devel-lib tortoise reference
drops the `PGPSymEncrypt`/`PGPSymDecrypt` clause; `monkey-patches.md:11–13` root re-export list
drops the pair. `PgCryptoError` row stays (allowlist).

**Acceptance / verify:**

- `grep -rn "PGPSym\|pgp_sym"` over `src/ docs/ README.md AGENTS.md` = **0**; the only matches
  in the tree are `tests/test_exports.py` negative-assertion rows (`TestRemovedPGPSymWrappers`,
  5 lines); `CHANGELOG.md` keeps the historical 0.3.0 entries and `plan.md` keeps historical notes.
- `tests/test_exports.py` green; CLI gate: `uv run ruff format --check src tests` ·
  `uv run ruff check src tests` · `uv run basedpyright` (0 errors) · `uv run pytest tests/ -q`
  with `postgres-ext` up on 127.0.0.1:5434 (unset `VIRTUAL_ENV PYTHONPATH
  UV_PROJECT_ENVIRONMENT`; re-measure the count, never copy).

**Status:** done 2026-12-22 — code (todo 4815), skill (4818), tests (4816) and docs (4817)
landed. Verified gate (worked from `.venv` directly): `ruff format --check src tests` → 170
files formatted; `ruff check src tests` → All checks passed; `basedpyright` → 0 errors, 0
warnings, 0 notes; `pytest tests/ -q` → **2692 passed, 35 skipped** (1 aggregator + 34
live-Redis tests AUTH-gated without `--env-file`); `pytest tests/test_pgcrypto.py
tests/test_pgp_encrypted_field.py tests/test_exports.py -q` → 351 passed (PG live tests
executed against `postgres-ext` on 127.0.0.1:5434). Commit pending — git proxy is bound to
`GIT_BASE_DIR=/home/daen/Projects/mcp-development/css-mcp` and rejects this repo path.

---

## W. Opt-in `MsgPackSerializer` (`msgspec.msgpack`) — 2026-12-22

**Trigger (user, 2026-12-22):** asked "what about msgpack"; confirmed planning an opt-in
`MsgPackSerializer` via `msgspec.msgpack`, documented alongside the three existing serializers.

**Context (verified 2026-12-22, msgspec 0.22.0 in `.venv`):** `cache/base.py` holds
`Serializer` ABC + `JSONSerializer` (default), `PickleSerializer` (restricted unpickler,
`max_pickle_size = 16 MiB`), `NullSerializer`; defaults to `JSONSerializer()` live in
`CacheBackend.__init__`, `RedisCache.get_backend` and `RedisCacheBackend.__init__`
(`RedisCache.init` takes **no** `serializer` — its `**kwargs` go to `aioredis.from_url`).
`CacheValue`
(`_types.py`) = `str | int | float | bool | bytes | None | list[CacheValue] | dict[str, CacheValue]`.
`msgspec.msgpack` ships inside the required `msgspec` dependency — **no new dependency**.
Probe results: `encode`/`decode` round-trip all `CacheValue` shapes incl. `bytes` (bin), with
ints bounded to `[-2**63, 2**64 - 1]` (out-of-range ints raise `OverflowError: can't serialize
ints < -2**63 or > 2**64 - 1` at encode); `Decoder(type=CacheValue)` fails with `TypeError:
Type unions may not contain more than one str-like type …` (recursive alias); untyped `decode`
also accepts non-`CacheValue` shapes (msgpack map `{1: "x"}` decodes to `{1: 'x'}`, array key →
tuple key); malformed/truncated input raises `msgspec.DecodeError` (runtime MRO `DecodeError ->
MsgspecError -> ValueError`, verified by probe 2026-12-22 — the installed `__init__.pyi` omits
`ValueError`; same family as `json.JSONDecodeError`); `b"\xdd\xff\xff\xff\xff"` raises
`DecodeError: Input data was truncated` without allocating; decoding deep nesting works in C
(`b"\x91" * 5000 + b"\xc0"` decodes fine, and `b"\x91" * 2000 + b"\xd4\x05\x00"` decodes to a
nested list whose leaf is `msgspec.msgpack.Ext`).

**Non-goals:** change default (`JSONSerializer`) in any constructor; change
`fields/_cache_codec.py` tagged JSON envelope; add `msgpack` package; change `CacheValue`; add a
root `tortoise_extended` re-export (serializers live only in `tortoise_extended.cache`).

**Decisions (user answers, 2026-12-22):**

- **WD1 — decode validation: strict validator.** `loads` walks the decoded value with an
  iterative validator and rejects anything outside `CacheValue` (non-`str` map keys, ext leaves,
  etc.) with `CacheSerializationError`, so the `Serializer -> CacheValue` contract holds on
  untrusted cache bytes.
- **WD2 — payload size cap: 16 MiB default.** `__init__(max_size: int = 16 * 1024 * 1024)`;
  `loads` rejects `len(data) > max_size` with `CacheSerializationError` (mirrors
  `PickleSerializer`'s `max_pickle_size`).

**Parts (code/test/doc cells; depends-on is row dependency):**

| Part | TODO | Owner | Depends on | Files |
|---|---|---|---|---|
| code | `MSGPACK-SERIALIZER-CODE` | `css-developer-sub` | — | `src/tortoise_extended/cache/base.py`, `src/tortoise_extended/cache/__init__.py` |
| tests | `MSGPACK-SERIALIZER-TESTS` | `css-tester-sub` | code | `tests/test_cache.py` |
| docs | `MSGPACK-SERIALIZER-DOCS` | planner-direct `.md` | code, tests | `docs/api/cache.md`, `docs/guides/llm-reference.md`, `CHANGELOG.md` |
| plan | `MSGPACK-SERIALIZER-PLAN` | planner-direct `.md` | all | this §W status |

**Contract — code:**

- `cache/base.py`: `import msgspec.msgpack` (top-level, third-party group);
  `from tortoise_extended.exceptions import CacheError, CacheKeyError, CacheSerializationError`
  (add the third import). New `class MsgPackSerializer(Serializer)` placed after
  `JSONSerializer`:
  - `__init__(self, max_size: int = 16 * 1024 * 1024) -> None` (WD2; positional like
    `PickleSerializer(max_pickle_size=…)`), stores `self.max_size`; stateless otherwise.
  - `@override def dumps(self, value: CacheValue) -> bytes:` `msgspec.msgpack.encode(value)`;
    `OverflowError` for ints outside `[-2**63, 2**64 - 1]` propagates (mirrors
    `JSONSerializer` letting `json` encode errors escape).
  - `@override def loads(self, data: bytes) -> CacheValue:` if `len(data) > self.max_size` →
    `CacheSerializationError(f"msgpack payload too large: {len(data)} > {self.max_size}")`;
    `raw = cast("CacheValue", msgspec.msgpack.decode(data))`; **iterative** validator (explicit
    stack, no Python recursion — hostile nesting must not hit `RecursionError`): leaf types
    `str | int | float | bool | bytes | None`, `list` → each element, `dict` → widen the
    mapping with `widened = cast("dict[CacheValue, CacheValue]", node)` before iterating (per
    `fields/_cache_codec.py` lines ~343–352 — a `str`-typed key would make `isinstance(k, str)`
    a `reportUnnecessaryIsInstance` error under basedpyright strict), then every key
    `isinstance(k, str)` and each value; anything else (int/tuple keys, `msgspec.msgpack.Ext`
    leaves, extras) → `CacheSerializationError`; malformed/truncated bytes keep raising
    `msgspec.DecodeError` uncaught.
  - Module docstring line 7 `- Serializer: Serialization strategies (JSON, Pickle, Null)` →
    include `MsgPack`.
  - No `Any` / `object` annotations (AGENTS.md `Any` policy; use `cast()`).
- `cache/__init__.py`: import `MsgPackSerializer` from `cache.base`; add `"MsgPackSerializer"`
  to `__all__` (sorted: `JSONSerializer`, `MsgPackSerializer`, `NullSerializer`, …).

**Contract — tests (`tests/test_cache.py`):** imports needed: `import msgspec`,
`import msgspec.msgpack`, add `CacheSerializationError` to the existing
`tortoise_extended.exceptions` import, add `MsgPackSerializer` to the
`tortoise_extended.cache.base` import block; add `class TestMsgPackSerializer` next to
`TestJSONSerializer`:

- `test_roundtrip` — nested `CacheValue` (`str/int/float/bool/None/list/dict[str,…]/bytes`);
  `bytes` stays `bytes` (e.g. `b"\x00\x01\xff"`), not str/JSON-escaped.
- `test_dumps_returns_bytes` — `isinstance(s.dumps({...}), bytes)`.
- `test_out_of_range_int_raises_overflow` — `s.dumps({"huge": 2**64})` raises `OverflowError`
  (msgspec's documented int bound; JSON stays the serializer for arbitrary-precision ints).
- `test_payload_over_max_size_rejected` — `MsgPackSerializer(max_size=64)`;
  `pytest.raises(CacheSerializationError, match="payload too large")`.
- `test_malformed_payload_raises_decode_error` — `loads(b"\xc1")` and trailing-garbage payload
  both raise `msgspec.DecodeError` (catch the explicit type — do not rely on `ValueError`).
- `test_non_string_map_keys_rejected` (WD1) — `loads(msgspec.msgpack.encode({1: "x"}))` and
  nested `{"a": {2: "b"}}` raise `CacheSerializationError`.
- `test_non_cachevalue_leaf_rejected` (WD1) — raw payloads `b"\xd4\x05\x00"` (fixext1 type 5 →
  `msgspec.msgpack.Ext`) and `b"\x91\xd4\x05\x00"` (nested) raise `CacheSerializationError`.
- `test_deep_nesting_validated_iteratively` — two raw-byte payloads: `loads(b"\x91" * 2000 +
  b"\xc0")` returns a 2000-deep nested list without `RecursionError` (verify depth with an
  iterative walk in the test; no Python recursion), and `loads(b"\x91" * 2000 + b"\xd4\x05\x00")`
  raises `CacheSerializationError` (not `RecursionError`) — proves the validator is iterative.
- `test_exists_in_cache_package` — `from tortoise_extended.cache import MsgPackSerializer`;
  in `cache.__all__`.
- Backend wiring: `CacheBackend(serializer=MsgPackSerializer())` (or existing mock backend
  subclass in `tests/test_cache.py`) `serialize`/`deserialize` round-trip uses it.

**Contract — docs:**

- `docs/api/cache.md` §Serializers table (~line 324–330): add row
  `| MsgPackSerializer | Compact binary, preserves bytes, strict CacheValue validation, 16 MiB cap; opt-in | Safe (no code execution); decodes only CacheValue shapes; ints limited to 64-bit msgpack range |`
  plus a short example using `RedisCache.get_backend(namespace=..., default_ttl=...,
  serializer=MsgPackSerializer())` or `RedisCacheBackend(serializer=MsgPackSerializer())` — NOT
  `RedisCache.init(serializer=...)` (that method takes no serializer; its `**kwargs` go to
  `aioredis.from_url`). State it is accepted wherever a `Serializer` is: `CacheBackend.__init__`,
  `RedisCache.get_backend`, `RedisCacheBackend.__init__`, `BaseCacheableModel._cache_serializer`
  (via `_get_backend`), cached-field `serializer=` (`CachedField`/`RedisPrimaryField`). Note the
  64-bit int range (out-of-range ints raise `OverflowError` from `dumps`; use JSON for
  arbitrary-precision ints).
- `docs/guides/llm-reference.md` serializers table (~line 269–272): add
  `| MsgPackSerializer | from tortoise_extended.cache import MsgPackSerializer | compact binary serialization for bytes-heavy/large payloads | human-readable or cross-language cache payloads — JSON |`.
- `CHANGELOG.md` `[Unreleased]` new `### Added`: `MsgPackSerializer` — opt-in MessagePack
  `Serializer` built on `msgspec.msgpack` (no new dependency), exported from
  `tortoise_extended.cache`; `JSONSerializer` stays the default.

**Acceptance / verify:** `uv run ruff format --check src tests` clean; `uv run ruff check src
tests` clean; `uv run basedpyright` 0 errors/0 warnings/0 notes; `pytest tests/test_cache.py -q`
green; full suite re-measured (never copied); `grep -rn "MsgPackSerializer"` covers code, tests,
docs.

**Status:** landed 2026-12-22 (ready confirmed by user; Track 3 batch review returned GO for CODE
with corrections applied — dict widening cast, corrected docs entry points, raw-bytes
deep-nesting tests, `OverflowError` int-range contract, runtime-verified `DecodeError` MRO).
TODOs 4821 CODE (`css-developer-sub` session `ses_d615c3f5effefS9Ymg0VyfNwGJ`), 4822 TESTS
(`css-tester-sub` session `ses_d6159b7e4ffe9fPm0sZRwGLeFX`), 4823 DOCS (planner-direct)
completed; 4824 = this record. Changes: `cache/base.py` (`MsgPackSerializer` + module docstring),
`cache/__init__.py` (export), `tests/test_cache.py` (`TestMsgPackSerializer`, 14 test items incl.
the boundary `payload_at_max_size` case), `docs/api/cache.md`, `docs/guides/llm-reference.md`,
`CHANGELOG.md`. Gate 2026-12-22: `ruff format --check src tests` → 170 files formatted; `ruff
check src tests` → All checks passed; `basedpyright` → 0 errors, 0 warnings, 0 notes; `pytest
tests/test_cache.py tests/test_exports.py -q` → 387 passed; full suite `pytest tests/ -q` →
**2706 passed, 35 skipped** (1 aggregator + 34 live-Redis AUTH-gated without env-file).

---

## X. Release 0.5.0 — pgcrypto cleanup + opt-in MsgPackSerializer (2026-12-22)

**Trigger (user, 2026-12-22):** "also bump version" after §V and §W landed.

**Decision.** Cut the accumulated `[Unreleased]` content as `0.5.0` (minor: new public API
`MsgPackSerializer`, with one documented `**Breaking:**` entry: `PGPSymEncrypt` / `PGPSymDecrypt`
+ pypika terms removed). Same protocol as §T: `pyproject.toml` 0.4.0 → 0.5.0, `uv.lock`
`tortoise-extended` version line, `[Unreleased]` cut as `## [0.5.0] - 2026-12-22` and reopened
empty, install pins moved `v0.4.0` → `v0.5.0` in six files (`README.md`, `docs/api/cache.md`,
`docs/getting-started/installation.md` ×3, `docs/guides/migration.md`, `docs/guides/caching.md`).
Annotated tag `v0.5.0` on the release commit, then push `origin main --tags`.

**Correction (2026-12-23):** the release landed late, in a catch-all commit, with the tag on
the wrong commit — the tag was moved to the 0.5.0 commit and the 0.6.0 release was cut; see §AB.

**Gate (2026-12-22, working tree).** `ruff format --check src tests` → 170 files already
formatted · `ruff check src tests` → All checks passed · `basedpyright` → 0 errors, 0 warnings,
0 notes · `pytest tests/ -q` → **2706 passed, 35 skipped** (1 aggregator + 34 live-Redis
AUTH-gated without env-file; `postgres-ext` on 127.0.0.1:5434 up).

---

## Y. Model primitive taxonomy redesign — design (2026-12-22)

**Trigger (user, 2026-12-22):** "I have Nodes (graph), Models (persistence storage), etc and
export BaseNode, BaseModel, etc. thats a dumb design. lets do q&a for better design".

**Intake answers (user, 2026-12-22):**
1. **Pains (all):** naming chaos (`Base*` vs `UnifiedIdModel` vs `NodeMixin(Model)` vs
   `NodeTree` in `models/`); graph vs storage conflation in one flat package/chain; root export
   flood (22 primitives in `__all__`); overlapping bases (`BaseNode`/`BaseUnifiedNode`/
   `BaseSoftDeleteNode`/`BaseSample`/`BaseTimeSeriesModel`); mixin-vs-base split.
2. **Naming rule:** drop `Base*`. New root primitive: alias Tortoise's `Model` (real module is
   `tortoise.models`, user wrote `tortoise.model`) as `_BaseModel`, add BigInt pk, expose
   `class Model(_BaseModel)` (abstract); every other model base inherits from it — "should be
   always bigint pk".
3. **Mixins:** plain classes (no `Model` parent) if it doesn't hurt the graph. Probe 2026-12-22:
   Tortoise `ModelMeta` scans plain base classes and collects their `Field` attributes
   (`class B(A, PlainMixin)` → fields `extra`, `id`, `x`), so field-bearing plain mixins are
   viable; `NodeMixin.__init_subclass__` / `SampleMixin` call sites still need a check before
   executing.
4. **Exports:** one import path — `tortoise_extended.models`; prune model primitives from root
   `tortoise_extended.__all__`.
5. **Scope:** design in plan.md first; no code edits until a later approval round.
6. **Compatibility:** clean removal (Breaking), no aliases.

**Pk inconsistency found (verified 2026-12-22):** bases inheriting Tortoise `Model` directly get
the implicit `IntField` pk (`BaseSoftDeleteModel`, `BaseCacheableModel`, `CachedFieldsMixin`,
`VersionMixin`); `BaseModel`/`UnifiedIdModel`/`BaseSample`/`BaseTimeSeriesModel`/`BaseHierarchyModel`
are BigInt; `BaseNode` is UUID7; `BaseGraphEdgeModel` is UUID4; `BaseGraphNodeModel` (deprecated)
is UUID4. The new `Model` root removes the implicit-Int class of problems.

**Proposed inventory map (all renames BREAKING, no aliases — `Base*` prefix gone):**

| Today | Proposed | Pk today | Pk after |
|---|---|---|---|
| `BaseModel` | `Model` — new root in `models/base.py` (`id = BigIntField(primary_key=True)`, abstract) | BigInt | BigInt |
| `BaseUserModel` | `UserModel` | BigInt | BigInt |
| `UnifiedIdModel` | `UnifiedId` (drops duplicate `id`; inherits `Model`; keeps `uid`) | BigInt + `uid` UUID7 | BigInt + `uid` |
| `BaseNode` | `Node` | UUID7 | **Q1** |
| `BaseGraphNodeModel` | — removed (deprecated alias) | UUID4 | — |
| `BaseGraphEdgeModel` | `Edge` / `GraphEdge` | UUID4 | **Q1** |
| `BaseHierarchyModel` | `Hierarchy` / `HierarchyModel` | BigInt | BigInt |
| `BaseCacheableModel` | `CacheableModel` | implicit Int | BigInt |
| `BaseSoftDeleteModel` | `SoftDeleteModel` | implicit Int | BigInt |
| `BaseSoftDeleteNode` | `SoftDeleteNode` | UUID7 (`NodeMixin`) | **Q1** |
| `BaseSample` | `Sample` | BigInt | BigInt |
| `BaseTimeSeriesModel` | `TimeSeriesModel` | BigInt | BigInt |
| `BaseUnifiedNode` | `UnifiedNode` | BigInt + `uid` | **Q1** (overlaps `Node`) |
| `NodeMixin` | `NodeMixin` (plain class) | — | — |
| `SampleMixin` | `SampleMixin` (plain class) | — | — |
| `CachedFieldsMixin` | `CachedFieldsMixin` (plain class) | — | — |
| `VersionMixin` | `VersionMixin` (plain class) | — | — |
| `TimestampMixin`, `TimestampEndMixin` | unchanged (plain) | — | — |
| `SoftDeleteQuerySet`, `SoftDeleteNodeQuerySet` | unchanged | — | — |
| `NodeTree` | not a model — **Q4** | — | — |

**Round-2 answers (user, 2026-12-22):** BigInt default with graph opt-out (UUID); two naming
families — `*Model` storage + bare graph; all four mixins plain; prune all model names from root;
`NodeTree` questioned ("sounds like it should be a field?" — pending clarification).

**Resolved mapping (all renames BREAKING, no aliases):**

| Today | New name | Pk after | Base chain after |
|---|---|---|---|
| `BaseModel` | `Model` (new root, `models/base.py`) | BigInt (default) | `tortoise.models.Model` |
| `BaseUserModel` | `UserModel` | BigInt | `Model` |
| `UnifiedIdModel` | `UnifiedIdModel` (inherits new root `Model`; keeps `uid` UUID7 — no duplicate `id` to drop) | BigInt + `uid` | `Model` |
| `BaseSoftDeleteModel` | `SoftDeleteModel` | BigInt (was implicit Int) | `Model` |
| `BaseCacheableModel` | `CacheableModel` | BigInt (was implicit Int) | `Model` |
| `BaseHierarchyModel` | `HierarchyModel` | BigInt | `Model` |
| `BaseSample` | `SampleModel` | BigInt | `SampleMixin, Model` |
| `BaseTimeSeriesModel` | `TimeSeriesModel` | BigInt | `SampleModel` |
| `BaseNode` | `Node` (graph family, bare) | UUID7 (overrides `Model.id`) | `NodeMixin, Model, TimestampMixin` |
| `BaseGraphEdgeModel` | `Edge` (graph family, bare) | UUID4 (overrides `Model.id`) | `Model` |
| `BaseUnifiedNode` | `UnifiedNode` (stays separate) | BigInt + `uid` | `NodeMixin, UnifiedIdModel` |
| `BaseSoftDeleteNode` | `SoftDeleteNode` | inherits `SoftDeleteModel` BigInt; concrete stack `Node` after for UUID7 as today | `NodeMixin, SoftDeleteModel` |
| `BaseGraphNodeModel` | removed (deprecated alias) | — | — |
| `NodeMixin`, `SampleMixin`, `CachedFieldsMixin`, `VersionMixin` | plain classes (no `Model` parent) | — | — |
| `TimestampMixin`, `TimestampEndMixin` | unchanged (plain) | — | — |
| `SoftDeleteQuerySet`, `SoftDeleteNodeQuerySet` | unchanged | — | — |
| `NodeTree` | custom lean slotted generic class (see round 3) | — | — |

Verified probe: overriding an inherited abstract `id` field works — `class N(Base)` with
`id = UUIDField(primary_key=True)` yields `N._meta.pk_attr == "id"` and a concrete subclass gets
the UUID field (so `Node`/`Edge` can opt out of the BigInt root cleanly).

**Open decision:** resolved round 3 — see below.

**Round-3 answers (user, 2026-12-22):**
- **NodeTree:** "custom, more lean class? if applicable" → replace the `msgspec.Struct` with a
  plain generic slotted class in `models/node.py`:
  `class NodeTree[ModelT]: __slots__ = ("node", "children")` with
  `__init__(self, node: ModelT, children: list[NodeTree[ModelT]] | None = None)` defaulting
  `children` to a fresh `[]`. Drop the `msgspec` import from `models/node.py`. Still exported
  from `tortoise_extended.models` (return element of `NodeMixin.to_tree`).
- **Execute approved** (2026-12-22): file TODOs, Track 3 review, implement as Breaking, no aliases.

**Execution spec (revised after Track 3 review, 2026-12-22):**

### A. Root model, renames, pk outcomes

- `models/base.py` → new root `Model`: `from tortoise.models import Model as _TortoiseModel`;
  `class Model(_TortoiseModel): id = fields.BigIntField(primary_key=True, description=...)`,
  `class Meta: abstract = True`. All model bases inherit from it. Modules that need both the
  raw Tortoise model and the new root alias the raw one as `TortoiseModel`.
- `models/graph_node.py` — deleted (deprecated `BaseGraphNodeModel` alias removed).
- Class renames (module files stay as today unless deleted): `BaseModel`→`Model`,
  `BaseUserModel`→`UserModel`, `UnifiedIdModel` (unchanged name; inherits new root `Model`
  BigInt id, keeps `uid` UUID7 — it has no duplicate `id` declaration today, do not search for
  one), `BaseSoftDeleteModel`→`SoftDeleteModel`, `BaseSoftDeleteNode`→`SoftDeleteNode`,
  `BaseCacheableModel`→`CacheableModel`, `BaseHierarchyModel`→`HierarchyModel`,
  `BaseSample`→`SampleModel`, `BaseTimeSeriesModel`→`TimeSeriesModel`, `BaseNode`→`Node`,
  `BaseGraphEdgeModel`→`Edge`, `BaseUnifiedNode`→`UnifiedNode`; `NodeMixin`, `SampleMixin`,
  `CachedFieldsMixin`, `VersionMixin` become plain classes (no `Model` parent);
  `TimestampMixin`, `TimestampEndMixin`, `SoftDeleteQuerySet`, `SoftDeleteNodeQuerySet`
  unchanged. `HierarchyModel` removes its now-redundant `id = fields.BigIntField(...)`
  declaration and inherits root `Model.id`.
- Pk outcomes: root `Model` and storage bases (`UserModel`, `UnifiedIdModel`,
  `SoftDeleteModel`, `CacheableModel`, `HierarchyModel`, `SampleModel`, `TimeSeriesModel`,
  `UnifiedNode`) → BigInt; `Node` overrides `id = UUID7Field(...)` and `parent_id` UUID;
  `Edge` overrides `id = UUIDField(default=uuid4)` (UUID4, source_id/target_id UUID);
  `SoftDeleteNode(NodeMixin, SoftDeleteModel)` inherits `SoftDeleteModel`'s BigInt id and a
  concrete node class stacks an identity base after it as today — `class SoftNode(SoftDeleteNode,
  Node)` yields the later `Node`'s UUID7 `id` (Tortoise abstract-base field merge; pinned by
  `tests/test_soft_delete_node.py`). Verified probe: overriding an inherited abstract `id`
  works — `N._meta.pk_attr == "id"`.

### B. Plain-mixin base-tuple order rule (BLOCKING — from Track 3 CRITICAL #1)

A plain mixin that defines/overrides any `Model` method or `__init_subclass__`
(`NodeMixin`, `SampleMixin`, `VersionMixin`, `CachedFieldsMixin`) **must precede the identity
base in the bases tuple**; otherwise `Model` comes first in C3 and shadows the mixin's
`save`/`delete`/`bulk_*` overrides and `super()` skips the mixin's intended successor.
`NodeMixin`/`VersionMixin`/`CachedFieldsMixin` have `super().save()`/`super(NodeMixin,
self).save()` calls that require the next MRO entry to be the identity base or its MRO's
`Model.save`.

Required internal chains (replacing the base-first chains earlier in this section):

| Class | Bases tuple (exact order) |
|---|---|
| `UserModel` | `(Model)` |
| `UnifiedIdModel` | `(Model)` |
| `SoftDeleteModel` | `(Model)` |
| `CacheableModel` | `(Model)` |
| `HierarchyModel` | `(Model)` |
| `SampleModel` | `(SampleMixin, Model)` |
| `TimeSeriesModel` | `(SampleModel)` |
| `Node` | `(NodeMixin, Model, TimestampMixin)` |
| `Edge` | `(Model)` |
| `UnifiedNode` | `(NodeMixin, UnifiedIdModel)` |
| `SoftDeleteNode` | `(NodeMixin, SoftDeleteModel)` |
| mixins | `class NodeMixin(_MixinBase)` etc., `_MixinBase` = `object` at runtime (see C) |

- `NodeMixin`'s `super(NodeMixin, self).save(...)` / `.delete(...)` and the
  `super(NodeMixin, instance).save(...)` call in `bulk_add_children` resolve to the identity
  base next in the concrete MRO — keep the explicit two-arg `super(NodeMixin, ...)` calls.
- `CachedFieldsMixin` remains **outermost** when stacked over `VersionMixin` /
  `CacheableModel` (its own docstring already requires this): `class Entity(CachedFieldsMixin,
  CacheableModel)`, `class Entity(CachedFieldsMixin, VersionMixin, Model)`; ordering among
  `VersionMixin`, `NodeMixin`, `SampleMixin` follows the same first-position rule.
- Field-only mixins (`TimestampMixin`, `TimestampEndMixin`) do **not** override methods and may
  stay after the base: `class Account(Model, TimestampMixin)` remains valid, as does
  `class Doc(VersionMixin, Model, TimestampMixin)`.
- **Never list root `Model` alongside a base that already inherits it** — that is either an
  invalid MRO (`TypeError: Cannot create a consistent method resolution order`, e.g.
  `class Account(Model, SoftDeleteModel)`) or redundant. Use the specific base alone or the
  sibling/mixin-first tuple (`class FullyStampedThing(SoftDeleteModel, TimestampMixin)`).
- Repo doctrine update: the blanket "base first, mixin after" rule in
  `.opencode/skills/devel-lib/references/tortoise.md` + the four devel-lib reference files and
  docs examples is replaced by "**method-overriding mixins first, then the identity base;
  field-only mixins after**". Examples to fix include `docs/api/graph.md` `class
  HybridNode(NodeMixin, Model)`, `docs/api/models.md` `class Document(VersionMixin, Model,
  TimestampMixin)` and `class Doc(CachedFieldsMixin, VersionMixin, Model)`, `docs/guides/
  llm-reference.md` `class Order(SoftDeleteModel, TimestampMixin)` (drop the double identity
  bases — `SoftDeleteModel` already carries the BigInt pk), test models `class
  UnitHybridNode(NodeMixin, Model)`, `class HybridNode(NodeMixin, Model)`, `class
  Doc(VersionMixin, Model, TimestampMixin)`, `class Plain(VersionMixin, Model)`,
  `class RequiredPlain(VersionMixin, Model)`, `class SoftNode(SoftDeleteNode, Node)`,
  `class LifecycleStream(SampleMixin, Model)`. `CachedFieldsMixin` examples drop the redundant
  explicit `models.Model`: `class Entity(CachedFieldsMixin, CacheableModel)`. Also fix the
  base-first/invalid-MRO example sites flagged in the 2026-12-22 re-review: `docs/api/models.md`
  `:441` `class Account(BaseModel, BaseSoftDeleteModel)` → `(SoftDeleteModel)`, `:53-56`
  ("do not combine them with BaseModel (two id definitions)") and `:206-207` ("real model base
  goes first, mixins after") wording; module docstrings in CORE scope: `models/soft_delete.py:33`
  `class Account(BaseModel, BaseSoftDeleteModel)` → `(SoftDeleteModel)`,
  `models/versioned.py:14` `class Document(BaseModel, VersionMixin)` →
  `(VersionMixin, Model, TimestampMixin)` or `(VersionMixin, Model)`,
  `models/soft_delete_node.py:11` bypass example; skills `references/tortoise.md:294` and
  `model-bases-and-fields.md:35-36` (VersionMixin is method-overriding → first). CORE
  acceptance: no `(Model, X)` tuple where `X` inherits root `Model`; docstring examples obey B.

### C. Plain-mixin typing strategy (BLOCKING — from Track 3 CRITICAL #2)

Each converted mixin keeps its full static `Model` surface without inheriting the Tortoise
metaclass at runtime. Verified 2026-12-22 with `.venv/bin/basedpyright` in this repo's stub
config (0 errors):

```python
if TYPE_CHECKING:
    from tortoise.models import Model as _MixinBase
else:
    _MixinBase = object

class NodeMixin(_MixinBase):    # same pattern for SampleMixin / VersionMixin / CachedFieldsMixin
    ...
```

- Static base `_MixinBase` gives the mixins `_meta`, `pk`, `_saved_in_db`, `_partial`, the
  manager classmethods (`filter`/`exclude`/`get`/...), and `super().save()`/`delete()`
  resolution; at runtime the class inherits `object` (plain class, no `_meta` of its own).
- Keep `@override` on `NodeMixin.save/delete/bulk_create/bulk_update`, `SampleMixin.__str__`,
  `VersionMixin.save`, `CachedFieldsMixin.save/delete` — their existing signatures match
  `stubs/tortoise-stubs/models/__init__.pyi` exactly (save 5-param keyword signature, bulk
  signatures verbatim). If the gate reports an incompatibility, align with the stub signature;
  do not drop the override contract.
- `NodeMixin` keeps its `if TYPE_CHECKING: id: UUID | int` declaration; `pk` comes from the
  static base. `to_tree`'s `node.pk` type-checks via `TortoiseModel.pk`.
- `NodeMixin.__init_subclass__`: immediately after `super().__init_subclass__(**kwargs)`, add
  `if getattr(cls, "_meta", None) is None: return` so a plain non-model subclass of the mixin
  does not raise `AttributeError`; document the mixin as for Tortoise Model classes. The
  existing Meta/indexes/`parent_id` guards stay after that.
- Generic/duck-typed annotation rule: keep raw Tortoise `Model` (aliased `TortoiseModel` when
  new root `Model` is also imported) for **every raw Tortoise `Model` annotation except
  concrete base declarations and `Self`-typed model bases** — including generic TypeVar bounds
  (`SoftDeleteQuerySet[MODELT: TortoiseModel]`, `SoftDeleteNodeQuerySet[MODELT: TortoiseModel]`)
  and duck-typed parameters (`edge_model: ClassVar[type[TortoiseModel] | None]`,
  `_require_edge_model() -> type[TortoiseModel]`, `connect(...) -> awaitable[Model]` at
  `node.py:682`, `_descendant_ids(model: type[TortoiseModel], ...)`, `NodeMixin.bulk_create`/
  `bulk_update` `objects: Iterable[TortoiseModel]` at `node.py:595,630` — root `Model` would
  fail the stub override widening — and existing raw annotations in `hierarchy_model.py:716,747`,
  `cacheable_model.py:198`); use the new root `Model` only for concrete base declarations and
  `Self`-typed model bases.
- `lifecycle.py`: no rename (`SampleMixin` unchanged); only verify the type-check after plain
  conversion (`stream_models: list[type[SampleMixin]]`, `issubclass(model, SampleMixin)`
  narrowing, `stream_model.setup()`); adjust with an explicit narrowing/cast only if the gate
  reports an error.
- Root `src/tortoise_extended/__init__.py` docstring line 11 (names `BaseGraphNodeModel /
  BaseGraphEdgeModel / BaseHierarchyModel`) is part of SRC.

### D. NodeTree (round 3)

Replace `msgspec.Struct` in `models/node.py` with a plain generic slotted class:
`class NodeTree[ModelT]: __slots__ = ("node", "children")`, `__init__(self, node: ModelT,
children: list[NodeTree[ModelT]] | None = None)` defaulting `children` to a fresh `[]` per
instance; supports `NodeTree(node=n)` and positional `NodeTree(n, [...])`; drop the `msgspec`
import. Still exported from `tortoise_extended.models` and returned by `NodeMixin.to_tree`.

### E. Exports, root prune, docs

- `models/__init__.py` `__all__` (21): `CacheableModel`, `CachedFieldsMixin`, `Edge`,
  `HierarchyModel`, `Model`, `Node`, `NodeMixin`, `NodeTree`, `SampleMixin`, `SampleModel`,
  `SoftDeleteModel`, `SoftDeleteNode`, `SoftDeleteNodeQuerySet`, `SoftDeleteQuerySet`,
  `TimeSeriesModel`, `TimestampEndMixin`, `TimestampMixin`, `UnifiedIdModel`, `UnifiedNode`,
  `UserModel`, `VersionMixin`. Module docstring rewritten to match (alphabetical, current
  names, no `msgspec.Struct` / `Base*` text).
- Root `src/tortoise_extended/__init__.py`: remove the `from tortoise_extended.models import
  (...)` block and all model primitive names from `__all__` (one import path:
  `tortoise_extended.models`); update its module docstring.
- `CHANGELOG.md` `[Unreleased]` `### Changed` / `### Removed` Breaking entries: rename map
  (no aliases), plain mixins + base-order rule, root export pruning, `BaseGraphNodeModel`
  removed, `NodeTree` no longer a `msgspec.Struct`, BigInt pk on `SoftDeleteModel`/
  `CacheableModel` (and `HierarchyModel` removing its redundant declaration), `Model` root.

### F. Parts (TODOs `MODEL-REDESIGN-*`)

| Part | Owner | Depends on | Exact files |
|---|---|---|---|
| umbrella `MODEL-REDESIGN` | planner | — | — |
| `-CORE-1` root + storage bases | `css-developer-sub` | — | `models/base.py` (new root `Model`), `models/user.py`, `models/unified.py`, `models/soft_delete.py`, `models/cacheable_model.py`, `models/hierarchy_model.py` |
| `-CORE-2` sample/time-series | `css-developer-sub` | CORE-1 (`Model` exists) | `models/sample.py`, `models/time_series.py` |
| `-CORE-3` node primitive | `css-developer-sub` | CORE-1 | `models/node.py` (plain `NodeMixin` + typing/guard, `Node(NodeMixin, Model, TimestampMixin)`, slotted `NodeTree`) |
| `-CORE-4` graph bases | `css-developer-sub` | CORE-1 | `models/graph_edge.py` (`Edge`), `models/unified_node.py` (`UnifiedNode`), `models/soft_delete_node.py` (`SoftDeleteNode`) |
| `-CORE-5` plain mixins | `css-developer-sub` | CORE-1 | `models/cached_mixin.py`, `models/versioned.py` |
| `-CORE-6` package exports | `css-developer-sub` | CORE-1..5 | `models/__init__.py` (21-name `__all__`, docstring), delete `models/graph_node.py` |
| `-SRC` root + non-model src | `css-developer-sub` | CORE-6 (names fixed) | `__init__.py` (import block, `__all__`, docstring line 11), `cache/__init__.py`, `cache/_coerce.py`, `expressions/distinct_on.py`, `expressions/_soft_delete.py`, `fields/cached.py`, `timescale/__init__.py`, `timescale/stream.py`, `exceptions.py`, `lifecycle.py` (type-check only), `bulk.py` |
| `-TESTS` | `css-tester-sub` | CORE-6, SRC | 27 test modules (listed below) |
| `-DOCS` | planner-direct `.md` | CORE-6, SRC | 27 docs/README/AGENTS files (listed below) + `CHANGELOG.md` |
| `-SKILLS` | `css-factory-sub` | CORE-6, SRC | 11 `.opencode/skills/devel-lib/**` files (listed below) |
| `-PLAN` | planner-direct `.md` | all | this §Y status |

CORE acceptance criteria: every module imports without `msgspec`/`Base*` leftovers; each
internal class has the exact bases tuple from section B and inherits `models.base.Model`
(except the four plain mixins, which inherit `object` at runtime and statically `_MixinBase`);
`issubclass(X, Model)` true for all bases; `Node._meta.fields_map["id"]` is `UUID7Field`,
`Edge`'s is `UUIDField(default=uuid4)`, `Model`/storage bases are `BigIntField`; the four
mixins have no `_meta` attribute; `NodeTree` is a slotted class with no `msgspec`; `models.__all__`
is the 21 names sorted; `models/graph_node.py` deleted and no `Base*` names remain in `models/`.

`-TESTS` module list (27 — all reference renamed/removed names, mixin-as-model behaviour or
root exports): `tests/test_base_models.py`, `tests/test_cacheable_live.py`,
`tests/test_cacheable_model.py`, `tests/test_cached_field.py`, `tests/test_cached_field_live.py`
(imports `CachedFieldsMixin` from root today — move to `tortoise_extended.models`; its models
are already mixin-first), `tests/test_cache_extended.py`,
`tests/test_cache_live.py`, `tests/test_cache.py`, `tests/test_exports.py`, `tests/test_graph.py`,
`tests/test_graph_edge_queries.py`, `tests/test_graph_node_integration.py`,
`tests/test_hierarchy_integration.py`, `tests/test_lifecycle.py`, `tests/test_node_mixin.py`,
`tests/test_node_mixin_integration.py`, `tests/test_pg_integration.py`,
`tests/test_sample_helpers.py`, `tests/test_sample_mixin.py`, `tests/test_soft_delete_node.py`,
`tests/test_stream_hybrid.py`, `tests/test_timescale_integration.py`,
`tests/test_timescale_live_errors.py`, `tests/test_unified_id_model.py`,
`tests/test_unified_node.py`, `tests/test_user_model.py`, `tests/test_versioned.py`.
Required test changes / new assertions:
- MRO rules per §Y B: never list root `Model` alongside a base inheriting it — fix
  `tests/test_node_mixin.py:38` `TwoIdentityBases(BaseModel, BaseNode)` → rework (e.g. two
  sibling identity bases such as `(Node, SoftDeleteModel)`/`(SoftDeleteModel, Node)` or pin
  `SoftNode(SoftDeleteNode, Node)` instead; assertions at :126/:128 follow) and
  `tests/test_base_models.py:69` `FullyStampedThing(BaseModel, BaseSoftDeleteModel,
  TimestampMixin)` → `(SoftDeleteModel, TimestampMixin)` (`:47` `SoftThing(SoftDeleteModel)`);
  all `(Model, NodeMixin)` tuples → `(NodeMixin, Model)`; `Doc(VersionMixin, Model,
  TimestampMixin)`; `Plain(VersionMixin, Model)`, `RequiredPlain(VersionMixin, Model)`;
  `LifecycleStream(SampleMixin, Model)`; `SoftNode(SoftDeleteNode, Node)`;
  `_CacheableCached(CachedFieldsMixin, CacheableModel)`.
- rewrite old-name imports/assertions to new names (no aliases); root `__all__`/attributes must
  NOT contain model primitives; `models.__all__` equals the 21-name set; add removed-name
  assertions mirroring `TestRemovedAlias` for `BaseGraphNodeModel` and every renamed `Base*`
  name (absent from root + `models` packages and their `__all__`);
- `test_node_mixin.py`: drop msgspec/`__struct_fields__` assertions → assert `NodeTree` is a
  plain class (not `msgspec.Struct`) with `__slots__ == ("node","children")` and fresh default
  list; `NodeMixin` has no `_meta`; plain mixin is not a `Model` subclass; `Node` is
  `issubclass(Node, Model)` with `UUID7Field` pk; remove `BaseGraphNodeModel` alias tests;
  reorder all `(BaseModel, NodeMixin)` test models to `(NodeMixin, Model)`;
- `test_node_mixin_integration.py`, `test_sample_mixin.py`, `test_versioned.py`,
  `test_lifecycle.py`: remove `NodeMixin._meta`/`SampleMixin._meta`/`VersionMixin._meta`
  assertions or move them to concrete subclasses; `class Plain(VersionMixin, Model)` and
  `class RequiredPlain(VersionMixin, Model)`; `class LifecycleStream(SampleMixin, Model)`;
  `class Doc(VersionMixin, Model, TimestampMixin)`;
- `test_cached_field.py`: update MRO/shape assertions (`CachedFieldsMixin` plain + outermost,
  `class _CacheableCached(CachedFieldsMixin, CacheableModel)`);
- `test_exports.py`: remove `BaseTimeSeriesModel` root assertions (root prune) and update the
  expected `models.__all__`; add root-absence + models-presence test for `TimeSeriesModel`;
- `test_base_models.py`: assert root `Model` abstract + BigInt pk; `SoftDeleteModel` and
  `CacheableModel` now BigInt pk; `UnifiedNode` BigInt + `uid`; `Edge` UUID4 override of
  `Model.id`; `SoftDeleteNode` chain + `SoftNode(SoftDeleteNode, Node)` UUID7 pk; all bases
  `issubclass(..., Model)`.

`-DOCS` file list: `AGENTS.md`, `README.md`, `docs/api/cache.md`, `docs/api/exceptions.md`,
`docs/api/fields.md`, `docs/api/graph.md`, `docs/api/graph-traversal.md`,
`docs/api/graph-vector-search.md`, `docs/api/indexes.md`, `docs/api/index.md`,
`docs/api/ltree-field.md`, `docs/api/models.md`, `docs/api/pathfinding.md`,
`docs/api/queryset.md`, `docs/api/timescale.md`, `docs/api/time-series.md`,
`docs/architecture/design-decisions.md`, `docs/architecture/graph-traversal.md`,
`docs/architecture/overview.md`, `docs/architecture/schema.md`,
`docs/getting-started/installation.md`, `docs/getting-started/quickstart.md`,
`docs/guides/caching.md`, `docs/guides/llm-reference.md`, `docs/guides/performance.md`,
`docs/guides/project-file-tree.md`, `docs/guides/troubleshooting.md`; plus `CHANGELOG.md`
(`[Unreleased]` entries only, never rewrite historical sections). All old names → new names;
examples obey the base-order rule (B), including the flagged sites: `docs/api/models.md:441`
`class Account(BaseModel, BaseSoftDeleteModel)` → `(SoftDeleteModel)`, `docs/api/models.md:53-56`
and `:206-207` "BaseModel needed / base first" wording, `docs/api/graph.md:235` →
`(NodeMixin, Model)`, `docs/api/models.md:220` → `(VersionMixin, Model, TimestampMixin)`,
`docs/guides/llm-reference.md:700` → `(SoftDeleteModel, TimestampMixin)`; never list root
`Model` alongside a base that inherits it; root import examples move to
`from tortoise_extended.models import ...`; verify no old-name reference remains in these 27
files except deliberate historical/decision text in `design-decisions.md` (if retained, mark
as historical).

`-SKILLS` file list (11): `.opencode/skills/devel-lib/references/tortoise.md` and
`.opencode/skills/devel-lib/libraries/tortoise/references/`:
`caching-and-soft-delete.md`, `config-and-lifespan.md`, `graph-and-hierarchies.md`,
`managers.md`, `model-bases-and-fields.md`, `model-relations.md`, `review-addendum.md`,
`review-checklist.md`, `time-series.md`, `troubleshooting.md`. Rewrite old names, root import
paths, and the "base first, mixin after" doctrine per B (including `references/tortoise.md:294`
and `model-bases-and-fields.md:35-36` where `VersionMixin` is method-overriding → first; drop
the "two id definitions" wording that assumed `Model` was optional/stackable); keep files
concise, no duplication.

**Status:** ✅ **implemented 2026-12-22** (umbrella 4825; CORE-1..6 = 4826/4832–4836,
SRC 4827, TESTS 4828, DOCS 4829, SKILLS 4830, PLAN 4831). Track 3 review findings
(2026-12-22) were addressed in the execution spec above and execution was authorized the
same day; `-DOCS` (27 files + `CHANGELOG.md` `[Unreleased]`) and `-SKILLS` (10 files edited,
11th clean, `verify-agent.py` PASS) landed. `-TESTS` updated all 27 modules and surfaced one
product regression: plain mixins keep their `Field` objects as class attributes, so
`hasattr(self, "version")` in `versioned.py` was true on a partial instance and passed a
`BigIntField` into the guard; fixed planner-direct (`models/versioned.py` now uses instance
`__dict__` presence checks). Broader plain-mixin partial-instance audit tracked as TODO 4837.
`test_lifecycle.py` keeps raw `tortoise.models.Model` for `LifecycleStream(SampleMixin,
Model)` deliberately (`created_at` must stay the sole pk; extended `Model` would add a
second). **Gate 2026-12-22 (post-fix):** `ruff format --check src tests` — 169 files
formatted; `ruff check src tests` — clean; `basedpyright` — 0 errors / 0 warnings / 0 notes;
`pytest tests/ -q` — 2726 passed, 35 skipped (34 live-Redis AUTH-gated + 1 aggregator).
**Commit (2026-12-23):** §V/§W/0.5.0 (4814/4820), §Y, §Z and §AA all landed together in
`1fd55f7` ("After dir change") after the workspace move; the v0.5.0 tag mis-point, the
`uv.lock` restoration and the 0.6.0 release cut are recorded in §AB.

## Z. Cross-relations layer — design draft (2026-12-22)

**Trigger (user, 2026-12-22):** "is everything prepared for cross relations? graph, model,
etc". Audit found direct Tortoise relations work across every extended base, but the
graph/edge layer is still single-identity-family. User chose **plan the cross-relations
round**: draft this section; no code until approved.

### Z.1 Readiness audit (verified 2026-12-22, live PG 18)

Probe: throwaway models on the current tree, `Tortoise.init` + `generate_schemas` +
create/prefetch + drop (tables `probe_*`).

**Works today:**
- Tortoise FK/M2M across bases regardless of pk type — the `<fk>_id` backing field copies
  the target pk field (`field_type`): `Model` → `Node` subclass (UUID7 pk), `Model` →
  `SoftDeleteModel`/`Model` (BigInt), a `Node` subclass → `Model` FK, M2M `Model` → `Node`.
- FK to `UnifiedIdModel` via `to_field="uid"` (unique UUID7) works.
- So storage ↔ graph relations via normal Tortoise relations are usable today; only the
  graph helpers below do not participate.

**Gaps:**
1. **Edge endpoints** (`models/graph_edge.py`): `source_id`/`target_id` are bare
   `UUIDField(...)` columns — no FK/relation, no endpoint-type column, no cascade. Only UUID
   identifiers fit: `Node` UUID7 pk, a `SoftDeleteNode` subclass stacked with `Node` (bare
   `SoftDeleteNode` inherits `SoftDeleteModel`'s BigInt pk), or a `UnifiedIdModel` /
   `UnifiedNode` `uid` written by hand. Cannot reference BigInt-pk bases (`Model`,
   `SoftDeleteModel`, `CacheableModel`, `HierarchyModel`, `SampleModel`, `UnifiedNode.id`).
2. **Traversal contract** (`expressions/graph_traversal.py`, `expressions/pathfinding.py`):
   SQL hardcodes `n.id`, `n.name`, `n.depth` and joins `e.<source> = n.id`. `UnifiedNode`
   (BigInt `id`, UUID7 `uid`) or a `UnifiedIdModel` cannot be traversed; `NodeMixin` declares
   no `name` column (`Node` adds it) and `UnifiedNode` subclasses inherit `depth` from
   `NodeMixin`, so only `name` is missing (they declare it). `GraphVectorSearch` uses
   `node_model._meta.db_pk_column` for the node join (so only pk-keyed edges work) and
   requires no `name`/`depth`.
3. **`Graph` facade** (`expressions/graph.py`): binds one node model (`isinstance(node,
   self._node_model)`) and reads/writes `node.pk`; no endpoint-key choice, no mixed node
   types.
4. **Polymorphic cross-table refs:** `UnifiedIdModel.uid` is the documented carrier and §F
   sketches `ref_uid` + `ref_type`, but nothing is shipped (no field/mixin/helper/registry).
5. **Adjacency** (`Node.parent_id` UUID; `HierarchyModel.parent_id` and
   `UnifiedNode.parent_id` BigInt): bare columns, no FK; same-family parent only.
6. **Time-series:** `SampleModel`/`TimeSeriesModel` require a composite PK covering time +
   stream via raw DDL (`models/sample.py`, `models/time_series.py`), so a normal FK to `id`
   has no unique target; FK *into* a hypertable is effectively unsupported (outbound FK from
   a stream table to a storage model is ordinary).
7. **Tests:** none mixes `Edge` endpoints with `UnifiedNode`/`UnifiedIdModel`, traversal join
   keys, or cross-domain FK matrices.
8. Incidental: `models/graph_edge.py` docstring Usage shows
   `Relationship.create(source=node1, target=node2)` while `Edge` declares only
   `source_id`/`target_id`.

### Z.2 Decisions (settled by user, 2026-12-22)

- **D1 → A — UUID endpoint rule.** `Edge.source_id` / `target_id` stay bare UUID columns (no
  FK, no cascade). An endpoint stores a UUID identifier: a `Node` UUID7 pk, a
  `SoftDeleteNode` subclass stacked with `Node` (UUID7 pk; a bare `SoftDeleteNode` is BigInt
  and is not a UUID endpoint), or a `UnifiedIdModel` / `UnifiedNode.uid`. Mixed-type graphs
  add a discriminator explicitly (`edge_type`, or endpoint-type columns). Matches §F: `id`
  internal FK target, `uid` cross-table reference. **Endpoint resolution helper**
  (`models/node.py`): inspect the edge model's endpoint columns (`source_id`/`target_id`).
  When **both** configured endpoint fields (`source_field` / `target_field`, default
  `source_id` / `target_id`) are UUID-derived (`tortoise.fields.UUIDField`), endpoint field
  = `uid` when the node model declares `uid`, else `pk`, and the endpoint value must be a
  `UUID` or `GraphError` is raised; when either endpoint is non-UUID (a mixed-endpoint edge
  model, or the duck-typed `BigInt`/`Int` edge models `NodeMixin` already supports, e.g.
  `HybridNode`/`HybridEdge`), resolve `pk` unchanged (existing pk-type-agnostic contract
  preserved). The predicate is centralized in `tortoise_extended/_endpoint.py`
  (`is_uuid_field(field)` / `has_uuid_endpoints(edge_model, source_field, target_field)`)
  and shared with the D2 validator. The endpoint helper requires the node to be persisted
  (`node._saved_in_db is True`, else `GraphError` whose message contains `unpersisted`,
  matching existing `match="unpersisted"` tests) — an unsaved `Node` already carries a
  non-`None` auto-UUID7 pk, so a `pk is None` check is insufficient. Applied consistently by
  `NodeMixin.connect` / `disconnect` / `neighbours` / `delete_edges`: `connect`/`disconnect`
  write and filter by the endpoint value, `neighbours` filters edges and hydrates peers by
  the resolved field (`uid__in` when declared and endpoints UUID, else `pk__in`). A
  BigInt-only node against UUID endpoints therefore raises `GraphError` instead of writing
  integers into UUID columns. `NodeMixin` edge sugar resolves `uid` automatically;
  traversal, pathfinding, `Graph` and `GraphVectorSearch` do not — D2 requires an explicit
  `node_key` for the same model (deliberate behavioral asymmetry).
- **D2 → A — `node_key` join key.** `node_key: str | None = None` parameter on
  `GraphTraversal`, `shortest_path` / `all_paths` / `find_cycles`, `GraphVectorSearch` and
  `Graph`; default field = the node model's pk attr (`getattr(_meta, "pk_attr", "id")` —
  the fallback keeps lightweight model doubles that omit `pk_attr` working); resolves through
  a shared validator to `(field_name, quoted_db_column)` from
  `node_model._meta.fields_db_projection` (`missing`/relation/generated names raise
  `GraphTraversalError` listing declared projectable fields). **UUID type guard (scoped to
  UUID-endpoint edge models):** when both configured edge endpoints satisfy
  `has_uuid_endpoints(edge_model, source_field, target_field)` (real `Edge`/UUID edge
  models; a mixed-endpoint model is non-UUID), the resolved node key field must also derive
  from `tortoise.fields.UUIDField`; a concrete non-UUID field (e.g. `UnifiedNode`'s BigInt
  `id` default) raises `GraphTraversalError` telling the caller to pass `node_key="uid"` (or
  a UUID field). Integer/duck-typed edge models (`SdEdge`/`PlainEdge`/`VecEdge`/`RenamedEdge`
  in tests) keep the unrestricted default (`pk_attr`), so existing integer-keyed
  traversal/pathfinding/vector-search tests stay green. Duck-typed doubles with `None` field
  entries skip the type check. Traversal outputs keep the `id` struct field / CTE alias (now
  holding the key value). `name` / `depth` stay required columns; `NodeMixin` supplies
  `depth`, so a `UnifiedNode` subclass declares only `name`. `Graph` reads endpoint values
  from the `node_key` field and hydrates by it. `Graph.__init__` passes `node_key` into the
  `GraphTraversal` it builds and delegates `shortest_path` / `find_cycles` / `search` with
  the same `node_key` (seed id read from the resolved field); unlike `NodeMixin` edge sugar,
  `node_key` is never auto-selected to `uid` — a `UnifiedNode`-style model requires
  `node_key="uid"`.
- **D3 → B — `PolymorphicRefMixin`.** New plain mixin (`models/polymorphic.py`) with fixed
  columns `ref_type` (nullable `CharField(max_length=64)`, TEXT) and `ref_uid` (nullable
  `tortoise.fields.UUIDField(db_index=True)` — base `UUIDField`, not `UUID7Field`, so no
  auto-generated value on rows without a ref), one ref per model, helpers
  `set_ref(target | None)` / `async get_ref()`; app-qualified label `"{app}.{ModelName}"`
  (Tortoise `_meta.app` + class name) resolved via `Tortoise.apps`; `ref_uid` holds the
  target's `uid` when declared, else its UUID pk (D1 rule); errors raise a new
  `PolymorphicRefError(TortoiseExtendedError)` in `exceptions.py`. Typing follows the
  existing strict pattern: `if TYPE_CHECKING` value annotations (`ref_type: str | None`,
  `ref_uid: UUID | None`) with runtime `Field` objects in the `else` branch (so basedpyright
  sees the value type, not `Field`). `set_ref` rejects unpersisted targets
  (`target._saved_in_db is not True`, which covers auto-generated UUID7 identities on
  unsaved `Node`/`UnifiedNode` instances) and targets whose selected identifier is `None`
  with `PolymorphicRefError`. `resolve_ref_model` requires
  exactly one non-empty `"app.Model"` pair and guards `Tortoise.apps is None`; malformed,
  uninitialized, missing-app or missing-model labels raise `PolymorphicRefError`. Concrete
  models redeclare the compound `(ref_type, ref_uid)` index in `Meta.indexes` (Tortoise does
  not propagate abstract `Meta.indexes`). Exported from `tortoise_extended.models` and
  `PolymorphicRefError` from the root `tortoise_extended` (exception convention).
- **D4 → A + B + C.** Support and document **both** patterns: (1) node wrapper + Tortoise FK
  (`Node` / `UnifiedNode` subclass holds an FK to the storage row; edges point at the node
  UUID / `uid`), and (2) polymorphic refs on nodes (`PolymorphicRefMixin` before the node
  base).
- **D5 → A — orphans + cleanup helpers.** Keep orphan-by-default (no Edge FK, opt-in
  `_block_orphan_delete` unchanged) and add helpers without DB cascades:
  `Edge.for_node(...)` / `Edge.delete_for_node(...)` (query / delete edges whose
  `source_field` or `target_field` equals a node identifier; optional `edge_type` /
  `namespace` filters; custom `source_field` / `target_field` names supported), and
  `NodeMixin.delete_edges(edge_model=None, *, edge_type=None, using_db=None) -> int`
  (uses the configured `edge_model`; endpoint resolution follows D1's edge-column rule —
  `uid` when the node model declares it and the edge endpoints are UUID-derived, else `pk`;
  UUID endpoints validate the value as `UUID` or raise `GraphError`; namespace-scoped when
  the edge model declares `namespace`).
- Constraints: none.

### Z.3 Execution spec (2026-12-22)

**Files / parts (TODO rows filed; Track 2 + Track 3 review before implementation):**

| Part | Owner | Depends on | Scope | Files |
|---|---|---|---|---|
| `CROSSREL` | umbrella | `CROSSREL-PLAN` | §Z cross-relations layer | — |
| `CROSSREL-REVIEW` | `css-reviewer-sub` | — | Track 2 (plan §Z) + Track 3 (TODO batch) pre-impl review | read-only |
| `CROSSREL-TRAVERSE-BUILDERS` | `css-developer-sub` | `CROSSREL-REVIEW` | D2 `node_key` shared validator + shared endpoint predicate (`_endpoint.py`) + traversal / pathfinding CTE builders (`PathNode` return types) | `_endpoint.py` (new), `expressions/_node_key.py` (new), `expressions/graph_traversal.py`, `expressions/pathfinding.py` |
| `CROSSREL-TRAVERSE-FACADE` | `css-developer-sub` | `CROSSREL-TRAVERSE-BUILDERS` | D2 `node_key` for vector search + `Graph` facade (forwarding to all delegates) | `expressions/graph_vector_search.py`, `expressions/graph.py` |
| `CROSSREL-POLYMORPHIC` | `css-developer-sub` | `CROSSREL-REVIEW` | D3 `PolymorphicRefMixin` + label/resolver helpers + `PolymorphicRefError` + `models`/root exports + `tests/test_exports.py` update in the same change | `models/polymorphic.py` (new), `exceptions.py`, `models/__init__.py`, `__init__.py`, `tests/test_exports.py` |
| `CROSSREL-ORPHAN` | `css-developer-sub` | `CROSSREL-REVIEW`, `CROSSREL-TRAVERSE-BUILDERS` | D1 / D5 endpoint resolution helper (apply to `connect`/`disconnect`/`neighbours`; shared `_endpoint.py` predicate; `_saved_in_db` guard) + cleanup helpers + docstrings (incl. stale `Edge` Usage example fix: `source_id`/`target_id`/`edge_type` and redeclared `Meta.indexes`; auto-`uid` vs explicit-`node_key` note) | `models/graph_edge.py`, `models/node.py` |
| `CROSSREL-TESTS` | `css-tester-sub` | `CROSSREL-TRAVERSE-BUILDERS`, `CROSSREL-TRAVERSE-FACADE`, `CROSSREL-POLYMORPHIC`, `CROSSREL-ORPHAN` | PG live tests for `node_key`, `PolymorphicRefMixin`, cleanup, endpoint matrix (incl. mixed-endpoint, unsaved UUID7 `Node`, `Graph` forwarding) | `tests/test_cross_relations.py` (new), `tests/test_graph_facade.py`, `tests/test_node_mixin_integration.py`, `tests/test_unified_node.py` |
| `CROSSREL-DOCS` | planner-direct | `CROSSREL-TRAVERSE-BUILDERS`, `CROSSREL-TRAVERSE-FACADE`, `CROSSREL-POLYMORPHIC`, `CROSSREL-ORPHAN` | D1 / D4 rules, `node_key`, mixin, cleanup, both linking patterns, module map/index + repo tree (entries for `_endpoint.py`, `expressions/_node_key.py`, `models/polymorphic.py`) + `README.md` model-bases bullet, `PathNode` shape, `NodeMixin` auto-`uid` vs explicit-`node_key` asymmetry, stale `_meta.db_pk_column` note in `docs/api/graph-vector-search.md`, `CHANGELOG.md` `[Unreleased]` Added, migration-guide example fix (`source_id`/`target_id`/`edge_type`, not `source`/`target`/`type`; note `Meta.indexes`) | `docs/api/models.md`, `docs/api/graph.md`, `docs/api/graph-traversal.md`, `docs/api/pathfinding.md`, `docs/api/graph-vector-search.md`, `docs/api/exceptions.md`, `docs/api/index.md`, `docs/guides/migration.md`, `docs/guides/llm-reference.md`, `docs/architecture/overview.md`, `AGENTS.md`, `README.md`, `CHANGELOG.md` |
| `CROSSREL-SKILLS` | `css-factory-sub` | `CROSSREL-DOCS` | devel-lib tortoise guides update + factory gate | `.opencode/skills/devel-lib/references/tortoise.md`, `.opencode/skills/devel-lib/libraries/tortoise/references/graph-and-hierarchies.md`, `.opencode/skills/devel-lib/libraries/tortoise/references/model-bases-and-fields.md` (`review-addendum.md` only if its deterministic checks need updating) |
| `CROSSREL-PLAN` | planner-direct | `CROSSREL-TESTS`, `CROSSREL-DOCS`, `CROSSREL-SKILLS` | plan.md §Z status + measured gate counts | `plan.md` |

**Type contracts:**

- **`node_key` (all four modules; BUILDERS then FACADE).**
  `node_key: str | None = None` keyword on
  `GraphTraversal.__init__` (after `target_field`), appended keyword parameter on
  `shortest_path`, `all_paths`, `find_cycles`, `GraphVectorSearch.__init__`,
  `Graph.__init__`. New top-level shared predicate module
  `src/tortoise_extended/_endpoint.py` (imports only `tortoise.fields` and a `TYPE_CHECKING`
  `Model` — cycle-free, like `_quote.py`): `is_uuid_field(field) -> bool` and
  `has_uuid_endpoints(edge_model, source_field="source_id", target_field="target_id") ->
  bool` = **both** configured endpoint fields present and `isinstance(field,
  tortoise.fields.UUIDField)`. Imported by `expressions/_node_key.py` and
  `models/node.py`, so one predicate governs both call sites (a mixed-endpoint model is
  non-UUID in both). Shared validator
  `node_key_column(node_model, node_key=None, *, edge_model=None, source_field="source_id",
  target_field="target_id") -> tuple[str, str]` in `expressions/_node_key.py` (BUILDERS):
  default field = `getattr(node_model._meta, "pk_attr", "id")`; validate the name against
  `node_model._meta.fields_db_projection` (reject unknown / relation / non-projectable names
  with `GraphTraversalError` listing projectable fields; relation field names such as
  `parent` are absent from `fields_db_projection` — only their projected column name is
  present — so the membership check rejects them; each builder validates the edge
  source/target fields before calling the helper so a missing endpoint field keeps its
  existing error); return
  `(field_name, quote_ident(fields_db_projection[field_name]))`. **UUID type guard (scoped
  to UUID-endpoint edge models):** when `edge_model` is provided and
  `has_uuid_endpoints(edge_model, source_field, target_field)` is True, require the resolved
  node key field to satisfy `is_uuid_field(...)`; a concrete non-UUID field (e.g.
  `UnifiedNode`'s BigInt `id` default) raises `GraphTraversalError` naming the model and
  directing the caller to `node_key="uid"` or a UUID field. Integer/duck-typed edge models
  (`SdEdge`/`PlainEdge`/`VecEdge`/`RenamedEdge`) keep the unrestricted default so existing
  integer-keyed tests stay green; doubles with `None` field entries skip the type check.
  `PathRow.path_ids` widens to `list[int | str | UUID]` (uses the already-imported `UUID`,
  updates `_as_path_row` docstring/cast) since UUID keys are valid path values. Dedicated
  `PathNode(TypedDict)` in `expressions/pathfinding.py` (`id: int | str | UUID`,
  `name: str`; module-level, not root-exported) replaces `RowMapping` in the public return
  types: `_path_from_row(...) -> list[PathNode]`, `shortest_path -> list[PathNode] | None`,
  `all_paths -> list[list[PathNode]]`, `find_cycles -> list[list[PathNode]]` (a `UUID` id
  is not assignable to `RowValue`, so `RowMapping` return annotations would fail
  basedpyright). `.id` aliases in CTE outputs unchanged (`TraversalNode.id`,
  `NeighborNode.id`, `PathRow.path_ids`, `GraphVectorHit` node hydration). `Graph` reads
  endpoint / seed values from the resolved field name (`getattr(node, field_name)` for
  `link` / `unlink` / `neighbours` / `shortest_path` / `find_cycles` / `search`), filters
  `_hydrate` by `{node_key}__in` and keys the hydrated result map by the resolved key value
  (`getattr(node, field_name)`, **not** `node.pk`), and `_require_node` requires
  `node._saved_in_db is True`, `node.pk is not None`, and the key value not `None` (an
  unsaved `Node` has a non-`None` UUID7 pk). The facade forwards `node_key` into every
  delegated call: `GraphTraversal(..., node_key=node_key)` in `__init__`,
  `_shortest_path(..., node_key=node_key)`, `_find_cycles(..., node_key=node_key)`,
  `GraphVectorSearch(..., node_key=node_key)` with `seed_id=getattr(seed, field_name)`
  (not `seed.pk`), and `_hydrate` key filters. A `node_key_column` failure propagates as
  `GraphTraversalError` (a `GraphError` subclass), preserving the facade's documented error
  contract.
  `GraphVectorSearch` replaces `_pk_col`
  (`_meta.db_pk_column`) with the resolved quoted column (including the soft-delete
  `nn.{pk}` join). BUILDERS owns `_endpoint.py`, `_node_key.py`, `graph_traversal.py`,
  `pathfinding.py`; FACADE owns `graph_vector_search.py`, `graph.py` and imports the helper.
- **`models/polymorphic.py`.**
  - `class PolymorphicRefMixin` (plain class): `if TYPE_CHECKING:` annotations
    `ref_type: str | None` / `ref_uid: UUID | None`, runtime fields in the `else` branch
    (matching the `Node`/`UnifiedNode` pattern: basedpyright must see value types, not
    `Field`): `ref_type = CharField(max_length=64, null=True, description=...)` (from
    `tortoise_extended.fields`, TEXT) and
    `ref_uid = tortoise.fields.UUIDField(null=True, db_index=True, description=...)`;
    methods `set_ref(self, target: TortoiseModel | None) -> None` (sets both columns from
    the target's label + `uid` / UUID pk, or clears both; non-UUID pk, unpersisted target
    `_saved_in_db is not True`, or `None` selected identifier raises `PolymorphicRefError`),
    `async def get_ref(self) ->
    TortoiseModel | None` (`None` when either column is NULL; fetches by `uid` when the
    resolved model declares `uid`, else by `pk`; missing row -> `None`).
  - `ref_label(model: type[TortoiseModel]) -> str` -> `f"{model._meta.app}.{model.__name__}"`
    (`PolymorphicRefError` when `_meta.app` is `None`/empty).
  - `resolve_ref_model(ref_type: str) -> type[TortoiseModel]`: require exactly one non-empty
    `"app.Model"` pair (split once, both parts non-empty), guard `Tortoise.apps is None`
    (uninitialized -> `PolymorphicRefError`), look up `Tortoise.apps[app][Model]`; malformed /
    uninitialized / unknown app or model -> `PolymorphicRefError`.
  - `models/polymorphic.py` does not import `models/node.py` or `models/graph_edge.py`
    (no cycles; only tortoise fields/framework, `fields.CharField`, the exception).
  - `exceptions.py`: `class PolymorphicRefError(TortoiseExtendedError)`; hierarchy line in
    the module docstring.
  - `models/__init__.py`: import + sorted `__all__` adds `PolymorphicRefMixin`, `ref_label`,
    `resolve_ref_model`; module docstring mentions the mixin.
  - `src/tortoise_extended/__init__.py`: import `PolymorphicRefError` in the exceptions
    import block and add the sorted `"PolymorphicRefError"` entry to root `__all__` (every
    exception is root-exported by convention).
- **`models/graph_edge.py`.**
  - `@classmethod def for_node(cls, node_id: UUID, *, source_field: str = "source_id",
    target_field: str = "target_id", edge_type: str | None = None,
    namespace: str | None = None) -> QuerySet[Self]`
  - `@classmethod async def delete_for_node(cls, node_id: UUID, *, source_field: str =
    "source_id", target_field: str = "target_id", edge_type: str | None = None,
    namespace: str | None = None, using_db: BaseDBAsyncClient | None = None) -> int`
  - Validate field names against `cls._meta.fields_map` (`GraphError`); filter
    `Q(**{source_field: node_id}) | Q(**{target_field: node_id})`; optional `edge_type` /
    `namespace` filters only when provided.
  - Docstrings: D1 endpoint UUID rule (endpoints store `Node` UUID7 pk, a
    `SoftDeleteNode` subclass stacked with `Node` — bare `SoftDeleteNode` is BigInt — or
    `UnifiedIdModel` / `UnifiedNode.uid`; no FK / cascade; mixed graphs add a
    discriminator), orphan cleanup example; fix `Usage` snippet (`source_id=node1.pk,
    target_id=node2.pk`).
- **`models/node.py`.** Endpoint resolution helper (module-private, used by all edge sugar
  methods), conditional on `has_uuid_endpoints(edge_model, source_field, target_field)` from
  `tortoise_extended/_endpoint.py` (**both** endpoints UUID-derived), and requiring the node
  to be persisted (`node._saved_in_db is True`, else `GraphError`): when both endpoint
  fields derive from `tortoise.fields.UUIDField`, endpoint field = `"uid"` when
  `type(node)._meta.fields_map` declares `uid`, else `"pk"`, and the endpoint value =
  `getattr(node, field)` must be `isinstance(..., UUID)` (else `GraphError` naming the model
  and requiring a UUID pk or declared `uid`); when endpoint columns are non-UUID (existing
  `BigInt`/`Int` duck-typed edge models such as `HybridEdge`), resolve `"pk"` unchanged and
  preserve the pk-type-agnostic contract.
  - Apply to `connect`: write `source_id` / `target_id` from endpoint values.
  - Apply to `disconnect`: filter `source_id` / `target_id` by endpoint values.
  - Apply to `neighbours`: filter edges by endpoint value; compare peer endpoints by value;
    hydrate peers with `filter(**{f"{endpoint_field}__in": peer_ids})` (`uid__in` when
    declared and endpoints UUID, else `pk__in`).
  - New `async def delete_edges(self, edge_model: type[TortoiseModel] | None = None, *,
    edge_type: str | None = None, using_db: BaseDBAsyncClient | None = None) -> int` —
    `edge_model` defaults to `type(self).edge_model` (missing -> `GraphError` like
    `_require_edge_model`); validates `source_id` / `target_id`; endpoint = endpoint value
    (UUID-validated only for UUID endpoint columns as above); filters
    `Q(source_id=endpoint) | Q(target_id=endpoint)` plus
    `namespace=self.namespace` when the edge model declares `namespace`, plus `edge_type`
    when provided (requires an `edge_type` field, like `disconnect`); runs
    `edge_model.filter(...).using_db(using_db).delete()` and returns the count.
  - `delete()` docstring notes edges are not cascaded and points to `delete_edges()` /
    `Edge.delete_for_node()`.
  - `connect` / `disconnect` / `neighbours` docstrings state the endpoint rule (`uid` when
    declared and endpoints UUID, else UUID pk; non-UUID pk against UUID endpoints raises
    `GraphError`; integer edge models keep pk) and note the asymmetry: `NodeMixin` edge
    sugar auto-selects `uid`, while traversal/pathfinding/`Graph`/`GraphVectorSearch`
    require an explicit `node_key="uid"`.

**Acceptance:** existing tests green — the only intentional existing-test update is
`tests/test_exports.py`, landed **inside CROSSREL-POLYMORPHIC's own change** (expected
`models.__all__` set gains `PolymorphicRefMixin`, `ref_label`, `resolve_ref_model`;
root-absence `_MODEL_PRIMITIVES` list gains them; root `__all__` gains
`PolymorphicRefError`), so POLYMORPHIC's gate is green before TESTS; existing integer-keyed
suites (`tests/test_soft_delete_traversal.py`) and BigInt edge-helper tests
(`HybridNode`/`HybridEdge` in `tests/test_node_mixin_integration.py`) stay green unchanged
(the UUID checks are scoped to UUID-endpoint edge models); new PG live tests cover
`node_key` on `Node` (`id` default unchanged) and a `UnifiedNode` subclass
(`node_key="uid"` works; default raises `GraphTraversalError`), integer-keyed
traversal/pathfinding/vector search unchanged, unknown/relation `node_key` rejection,
`PathNode` return shapes (UUID `id`), mixed-endpoint edge model (one UUID, one integer
endpoint) staying pk-agnostic in both the validator and the node helper,
traversal / pathfinding (UUID `path_ids`) / vector search / `Graph` delegation
(`link` / `unlink` / `neighbours` / `shortest_path` / `find_cycles` / `search`, seed id
from the resolved key); `PolymorphicRefMixin` `set_ref` / `get_ref` against
`UnifiedIdModel` and `Node` targets plus unknown-label / malformed-label / uninitialized /
`None`-ref / unsaved-target (`_saved_in_db` false, incl. auto-UUID7 `Node`/`UnifiedNode`)
cases plus root `PolymorphicRefError` export; endpoint helper on a `UnifiedNode` (`connect`
/ `disconnect` / `neighbours` / `delete_edges` using `uid` against UUID edge endpoints)
and non-UUID pk against UUID endpoints rejection; unsaved UUID7-pk `Node` (non-`None` pk,
`_saved_in_db` false) rejected by `connect` / `disconnect` / `neighbours` / `delete_edges`
and by `Graph._require_node`; `HybridNode` BigInt edge helpers unchanged;
`SoftDeleteNode` bare vs stacked-with-`Node` endpoint behavior; cleanup helpers query /
delete / orphan rule; exports; CLI gate clean
(`ruff format --check src tests`, `ruff check src tests`, `basedpyright`, `pytest tests/ -q`;
zero new `src/` warnings). No `[tool.ruff*]` / `[tool.basedpyright]` changes. Docs + skills
updated in the same round (`CHANGELOG.md` `[Unreleased]` `### Added`; additive, no renames).

**Status (design round, 2026-12-22):** decisions recorded 2026-12-22; execution spec + TODO rows
filed. Track 3 review
returned FIX-FIRST (missing `depends_on`, `NodeMixin` endpoint inconsistency, TRAVERSE scope
split, exact test/doc/skill paths, missing docs API pages + root exception export); fixes
applied to §Z.2/§Z.3 and CROSSREL rows 4838–4847. Track 2 review also returned FIX-FIRST
(bare `SoftDeleteNode` BigInt pk, `NodeMixin` endpoint helpers, non-UUID default `node_key`
guard, `test_exports.py` intentional update, `fields_db_projection` validation, `PathRow`
UUID widening, mixin/uid typing, `Tortoise.apps` guards, unsaved-target rejection); all
folded into §Z.2/§Z.3 and the CROSSREL rows on 2026-12-22. Re-verification found two
remaining HIGH regressions (UUID checks broke integer-keyed `HybridNode`/`SdNode` graph
models) plus the `set_ref` unsaved-UUID7 gap; fixed same day by scoping the endpoint and
`node_key` UUID guards to UUID-endpoint edge models and rejecting `_saved_in_db is not
True` targets. Track 2 re-review of the revised §Z returned FIX-FIRST (2 HIGH, 2 MEDIUM,
3 LOW); all folded 2026-12-22: `PathNode(TypedDict)` return types (`UUID` not assignable
to `RowValue`), `tests/test_exports.py` update moved into CROSSREL-POLYMORPHIC, `Graph`
`node_key` forwarding spelled out (incl. `find_cycles`, vector-search seed id),
`_saved_in_db` guard added to the D1 endpoint helper and `Graph._require_node`, shared
`_endpoint.py` predicate with the both-endpoints quantifier, auto-`uid` vs
explicit-`node_key` asymmetry documented, `README.md` added to CROSSREL-DOCS.

**Final status (2026-12-23, `CROSSREL-PLAN` row 4846):** implemented and shipped in the 0.6.0
release line. Rows 4839–4847 are `completed` (4839 review: Track 2 §Z GO + Track 3 batch GO);
umbrella 4838 closes with 4846. New files:
`src/tortoise_extended/_endpoint.py`, `src/tortoise_extended/expressions/_node_key.py`,
`src/tortoise_extended/models/polymorphic.py`, `tests/test_cross_relations.py` (89 tests).
Modified: `exceptions.py`, root `__init__.py`, `models/__init__.py`, `models/node.py`,
`models/graph_edge.py`, `expressions/{graph_traversal,pathfinding,graph_vector_search,graph}.py`,
`tests/{test_exports,test_graph_facade,test_node_mixin_integration,test_unified_node}.py`, the
`CROSSREL-DOCS` set (`docs/api/{models,graph,graph-traversal,pathfinding,graph-vector-search,exceptions,index}.md`,
`docs/guides/{migration,llm-reference}.md`, `docs/architecture/overview.md`, `README.md`,
`AGENTS.md`, `CHANGELOG.md` `[0.6.0]` `### Added`), and the three devel-lib skill references +
review addendum (4845; `verify-agent.py --skill devel-lib` 13/13 PASS).

**Measured gate (recorded by the slices; this planner session is bound to the css-mcp git root,
so `type_check_and_lint_files` cannot reach this tree):** `ruff format --check src tests` — 176
files already formatted (4843, 2026-12-22); `ruff check src tests` — All checks passed (4843);
`basedpyright` — 0 errors, 0 warnings, 0 notes (4843, after the `graph.py` cast cleanup);
`pytest tests/ -q` — full suite 3200 passed, 35 skipped at the §AB gate (2026-12-23, tree
already containing the CROSSREL slice and its 89 tests; the 61-test `tests/test_field_order.py`
from 4940 landed after that measurement). Focused runs: `tests/test_cross_relations.py` 89
passed; graph/node/unified/soft-delete slices 162 passed (4843); `tests/test_exports.py` 314
passed (4841).

**Commit:** the §Z code, docs and skills landed in `1fd55f7` ("After dir change") and ship in
0.6.0 (`v0.5.0` re-pointed to `1fd55f7`, `v0.6.0` tagged on the release commit, `origin main`
pushed — §AB). `CROSSREL-PLAN` only updates this section; the planner-direct `.md` edits
(§AC–§AE and this status block) ride with the plan file.

## AA. Future-proofing guide reconciliation (2026-12-22)

Reconciliation of `TORTOISE_EXTENDED_FUTURE.md` against the post-§Y tree and the §Z
cross-relations design, after two read-only `css-reviewer-sub` audits of the guide
(baseline/naming audit and gap/slicing audit). Both returned **no CRITICAL** findings;
verdict **HOLD for filing as written**: the guide was not wrong about the direction but
carried stale §Y-era names, an overstated namespace/soft-delete baseline, a stale trigram
claim, and items already shipped or deliberately ruled out. The guide was rewritten first
(statuses, names, rulings), the stale claims in the tree were fixed, and the planned work
was split into new TODO rows (4848–4859). No hard dependencies, no new config, read-only
review; implementation dispatch is gated on an explicit user ready (rule 8).

### AA.1 Naming map (guide / legacy → current)

| Legacy or guide name | Current tree (post-§Y) |
|---|---|
| `BaseNode` | `Node` (UUID7 pk, adjacency list) + plain `NodeMixin` (pk-free) |
| `BaseHierarchyModel` | `HierarchyModel` (ltree path, BigInt pk) |
| `BaseGraphEdgeModel` | `Edge` (UUID4 pk, typed/weighted edges) |
| abstract model bases (`BaseModel`, `BaseSoftDeleteModel`, …) | `Model` root (BigInt pk) + `SoftDeleteModel`, `UserModel`, `SampleModel`, `TimeSeriesModel`, `UnifiedIdModel`, `UnifiedNode`, `SoftDeleteNode`, `CacheableModel` |
| root re-exported model primitives | `tortoise_extended.models` package only (`tortoise_extended` root exports exceptions/fields/expressions/indexes, never model primitives) |
| "true pg_trgm similarity scoring → inline raw expression" | annotate builders in `expressions/trigram.py` (`similarity`, `word_similarity`, `strict_word_similarity`, `show_trgm`) + `expressions/trigram_filters.py` operators (`docs/api/trigram.md`) |
| "graph CTE builders take a namespace" | partial: model columns + `Graph` seed validation / `neighbours` scoping only; `GraphTraversal`, `pathfinding`, `GraphVectorSearch`, `HybridSearch` are table-wide (row 4852) |
| "generic `filters=` in `HybridSearch`" | not present (only `min_distance`); planned contract (row 4853) |
| `Relationship.create(source=..., target=...)` / `type=` (migration guide, `models/graph_edge.py` docstring) | `Edge` uses `source_id` / `target_id` / `edge_type` and requires `Meta.indexes` (docstring fix in 4842 `CROSSREL-ORPHAN`; migration-guide fix in 4844 `CROSSREL-DOCS`) |

The base-order rule from §Y holds throughout: method-overriding mixins before the identity
base, field-only mixins after it, never the identity base itself alongside a subclass; all
model primitives imported from `tortoise_extended.models` only.

### AA.2 Capability status matrix

| Surface | Status | Evidence / ruling |
|---|---|---|
| Vector fields (`VectorField`, `SparseVectorField`, `BitVectorField`) + HNSW/IVFFlat + distance filters | shipped | `fields/`, `indexes/hnsw_index.py`, `expressions/graph_filters.py` |
| ltree field, `HierarchyModel`, `GiSTIndex`, filters + function builders | shipped | `fields/ltree.py`, `expressions/ltree_*.py` |
| `pg_trgm` (`TrigramIndex`, filters, annotate builders) | shipped | `expressions/trigram.py`, `trigram_filters.py`, `docs/api/trigram.md` → `FUTURE-INDEX-DOCS-RECIPES` (links only) |
| TimescaleDB managers, hypertable/continuous-aggregate operations, `SampleModel`/`TimeSeriesModel` | shipped | `timescale/`, `migrations/operations.py` |
| pgcrypto `Digest`/`DigestHex`/`HMACDigest` + `PGPEncryptedField` (application-produced ciphertext) | shipped; symmetric wrappers removed §V — do not re-propose | `expressions/pgcrypto.py`, `fields/pgcrypto.py` |
| `HybridSearch` (vector + FTS `ts_rank_cd`) | shipped; **not** soft-delete-aware, no namespace scoping, no general filters | `expressions/hybrid_search.py` → rows 4850, 4852, 4853 |
| `GraphVectorSearch`, `Graph`, `GraphTraversal`, pathfinding | shipped; soft-delete-aware; partial namespace; defaults deeper than the guide target (`max_depth=10`/`max_hops=6`); no depth warning | `expressions/{graph_traversal,pathfinding,graph_vector_search,graph}.py` → row 4849; §Z reworks node identity (4838–4847) |
| Fusion utilities (`reciprocal_rank_fusion`, `weighted_score_fusion`, `diversity_rerank`, `ranking_from_hits`, `scores_from_hybrid_rows`) | shipped | `expressions/fusion.py`, `docs/api/fusion.md` |
| `rebuild_derived`/`validate_node`/`rebuild_paths`/`validate_hierarchy`, index types (`GIN` via upstream `GinIndex`; `PartialIndex` / expression indexes via `Index(*expressions)`) | shipped | `models/node.py`, `models/hierarchy_model.py`, `docs/api/indexes.md:360-383`, `docs/api/full-text-search.md:19,43` |
| Hybrid composition/reranker layer | **missing** | working name `HybridRetriever` → row 4851 |
| Agent-memory temporal / provenance / decay primitives | **missing** | rows 4854–4856 |
| Soft-delete + vector-tombstone consistency (HNSW indexing soft-deleted rows) | **open decision** (OD-7) | decision-gated row 4922 (§AC, filed 2026-12-23 — supersedes the earlier "no row filed" note; separate from §Z D5 orphan cleanup) |
| Observability / metrics hooks | deferred — **superseded 2026-12-23** | §I.4 item 7 — do not re-file; superseded by §AD → design-first rows 4930 (OD-14, cost/latency guardrails) and 4931 (OD-15, hooks) |
| `pg_stat_statements` | not installed — docs-only recipe | absent from `lifecycle.EXTENSIONS` and `00-extensions.sql`; needs `shared_preload_libraries`; bound parameter values are not shown (statements normalize to `$n`) → row 4857 |
| `pg_search` / ParadeDB (BM25) | optional integration only — **not integrated** | must never join `lifecycle.EXTENSIONS` (unconditional ensure) or Docker init; pinned `postgres:18` incompatible → rows 4851/4853/4859 |
| Apache AGE / pgGraph | rejected — recorded ruling | `docs/architecture/design-decisions.md` "Why No Apache AGE?", `docs/guides/migration.md`; adapter protocol only (row 4859) |
| Closure tables / materialized neighborhood helpers | rejected | §H.4 (adjacency list + `RecursiveCTE` deliberate) |
| In-database AI helpers | P3 / niche — opt-in protocol only | row 4859; never a hard dependency |
| RLS multi-tenant recipe | design note only — docs recipe planned | `docs/architecture/design-decisions.md` → row 4858 |
| Token-cost estimation | out of scope | ruling 8 / guide §3.5 (no tokenizer dependency) |
| Benchmarks, entity resolution, contribution guide, HNSW knob picker | deferred / parked | §I.4 items 6, 10, 11, 12 |

### AA.3 Rulings recorded (2026-12-22)

1. **Closure tables / materialized-neighborhood helpers rejected** (§H.4). Do not file.
2. **Apache AGE integration rejected** (`docs/architecture/design-decisions.md:34-69`, migration
   guide). Optional adapter protocol only.
3. **`pg_search` / ParadeDB optional only**, never in `lifecycle.EXTENSIONS` (unconditional
   ensure) and never in Docker init; the digest-pinned `postgres:18` image is incompatible.
4. **`pg_stat_statements` is not installed** (absent from `lifecycle.EXTENSIONS` and
   `docker/postgres-ext/scripts/00-extensions.sql:5-11`); docs-only opt-in recipe.
5. **Symmetric `PGPSymEncrypt` / `PGPSymDecrypt` were removed in §V** — do not re-propose;
   `PGPEncryptedField` stores application-produced ciphertext (no keys/encryption) and is
   not indexable.
6. **Already shipped — do not re-propose**: fusion utilities, `rebuild_derived` /
   `validate_node` / `rebuild_paths` / `validate_hierarchy`, `TrigramIndex`, upstream
   `PartialIndex` / `GinIndex` docs, `GraphVectorSearch`, `HybridSearch`.
7. **Observability overlaps §I.4 item 7 — deferred** until the §H ergonomics build-out
   ships; not re-filed. **Superseded 2026-12-23** by the user's SOTA-harness directive (§AD):
   design-first row 4931 (OD-15, observability hooks) and row 4930 (OD-14, cost/latency
   guardrails).
8. **Token-cost estimation out of scope** (no tokenizer dependency); benchmarks, HNSW knob
   picker, entity resolution, contribution guide already deferred/parked (§I.4 items 6,
   10, 11, 12).
9. **In-database AI (P3) is niche** — opt-in protocol only, never a hard dependency.
10. **RLS is only a design note**; no code enforces it; a docs recipe precedes any helper.
11. **Vector tombstones are unaddressed** (HNSW still indexes soft-deleted rows —
    post-filtering affects recall). Recorded as open decision OD-7; **superseded 2026-12-23**
    (§AC): the user selected it in the guide/TODO gap review, filed as decision-gated row 4922
    (no code before a recorded decision).
12. **Support boundary is PostgreSQL-only**; no exotic extension may become a hard
    dependency; optional integrations stay outside `EXTENSIONS`/Docker and degrade
    gracefully.

### AA.4 Planned slices and TODO rows

| Row | Tag | Priority | Scope | Depends on |
|---|---|---|---|---|
| 4848 | `FUTURE-GUIDE` | high | umbrella: reconciliation part done 2026-12-22 (guide rewrite + stale-doc fixes + guide links + §AA per AA.6); tracks rows 4849–4859 | 4849–4859 (closes when all parts complete) |
| 4849 | `FUTURE-DEPTH-GUARD-WARN` | high | optional `warnings.warn` depth guard (threshold 5) in graph/pathfinding/vector-search/facade (pathfinding hops from returned node-list length; no internal `PathRow` reliance); defaults unchanged; perf docs pointers | 4840, 4847, 4843, 4844 |
| 4850 | `FUTURE-HYBRID-SOFTDELETE-FILTERS` | high | `HybridSearch` raw-SQL branches exclude soft-deleted rows via `soft_delete_column` / `live_predicate` | — |
| 4851 | `FUTURE-HYBRID-RETRIEVER-COMPOSE` | high | `HybridRetriever` composition over existing builders + fusion + reranker hook (no general `filters`; row 4853 adds it) | 4850, 4841, 4844 |
| 4852 | `FUTURE-TENANT-NAMESPACE-SCOPE` | medium | optional `namespace` parameter across traversal/pathfinding/graph-vector/hybrid/`Graph`; no-column models byte-identical | 4840, 4847, 4844, 4851 |
| 4853 | `FUTURE-HYBRID-FILTERS` | medium | typed parameterized general `filters` on `HybridSearch`/`HybridRetriever` | 4852 |
| 4854 | `FUTURE-MEMORY-TEMPORAL-MIXIN` | medium | field-only `TemporalMemoryMixin` + `supersede` helper (`models/temporal.py`); exports in `models/__init__.py` + `tests/test_exports.py` expected set/`_MODEL_PRIMITIVES` | 4843, 4844 |
| 4855 | `FUTURE-MEMORY-PROVENANCE-MIXIN` | medium | field-only `ProvenanceMixin` (`models/provenance.py`); exports in `models/__init__.py` + `tests/test_exports.py` expected set/`_MODEL_PRIMITIVES` | 4854 |
| 4856 | `FUTURE-MEMORY-DECAY-SCORING` | medium | pure `decay_score` / `recency_score` (`expressions/decay.py`); root + `expressions` sorted `__all__` | 4855 |
| 4857 | `FUTURE-INDEX-DOCS-RECIPES` | medium | docs-only: index/hop-depth/switch/trigram/`pg_stat_statements` recipes (bound values not shown), `PartialIndex` honesty check | 4844 |
| 4858 | `FUTURE-TENANT-RLS-RECIPE` | medium | docs-only `docs/guides/tenant-security.md` RLS recipe + Guides-index registration | 4844 |
| 4859 | `FUTURE-ADAPTER-PROTOCOLS` | low | `src/tortoise_extended/adapters.py` Protocols for optional engines/rankers/rerankers/in-DB AI; root-only sorted `__all__` | 4851 |

Every code row (4849–4856, 4859) ships its own docs and changelog deliverables in the same
change: matching `docs/api/*.md` (or `docs/guides/`), `docs/README.md` + `docs/api/index.md`
registration, `AGENTS.md` / `docs/guides/llm-reference.md` entry, `README.md` model-bases
bullet where public model primitives are added (4854/4855), and `CHANGELOG.md`
`[Unreleased]`; no migration notes are needed (additive, no renames). Rows 4857/4858 are
docs-only. Export-bearing rows: 4854/4855 update `models/__init__.py` and `tests/test_exports.py`
(`TestModelsAllCoversReexports` expected set + `_MODEL_PRIMITIVES` root-absence); 4856 adds root
and `expressions/__init__.py` sorted `__all__` (fusion-style); 4859 adds root-only sorted
`__all__` (covered by `TestAllSorted`). Row 4848 is an umbrella and closes when its parts do.

Sequencing note: future slices touching `graph_traversal.py`, `pathfinding.py`,
`graph_vector_search.py`, `graph.py` or `hybrid_search.py` must sequence after
`4840 CROSSREL-TRAVERSE-BUILDERS` / `4847 CROSSREL-TRAVERSE-FACADE`; any slice (other than
`4841 CROSSREL-POLYMORPHIC`, which updates `models/__init__.py` and
`tests/test_exports.py` within its own change) touching `models/__init__.py` or
`tests/test_exports.py` must sequence after `4843 CROSSREL-TESTS`.
Edges were pruned to true file/contract collisions: 4850 is independent of 4849; 4854 depends on
the model/export and docs predecessors only (not hybrid rows); 4858 depends on the docs
predecessor only; 4859 depends on 4851 only.

Gap rows filed 2026-12-23 (`4920`–`4924`) are tracked in §AC — all decision-gated (no code
before a recorded decision and explicit user ready, rule 8), sequenced `4920 → 4921 → 4922`
(overlapping traversal/performance files) with `4923`/`4924` independent.

### AA.5 Open decisions (recorded, not blocking the doc rewrite)

- **OD-1** — **DECIDED 2026-12-24 (§AF / row 4920): keep defaults unchanged.** Lowering the
  default traversal depth (`GraphTraversal.ancestors`/`descendants` `max_depth=10`, `pathfinding`
  `max_hops=6`, `find_cycles`/`has_cycle` 10/20) to 2–3 is a breaking change and is not taken;
  row 4849's warnings stay and `docs/guides/performance.md` carries call-site capping guidance.
- **OD-2** — `HybridRetriever` final class name (avoids `HybridSearch` collision) and
  parameter names (`max_results` vs `k` vs `limit`, `query_vector`/`query_text`); settle at
  spec review of row 4851.
- **OD-3** — temporal/provenance mixins: field-only and placement settled (`models/temporal.py`,
  helper `supersede` in the same module; `models/provenance.py`); open only the supersession
  helper signature (explicit `at` timestamp?); rows 4854/4855.
- **OD-4** — decay helper module/name (`expressions/decay.py`, `decay_score`,
  `recency_score`); row 4856.
- **OD-5** — adapter module placement (`src/tortoise_extended/adapters.py` top-level vs
  `expressions/`) and top-level export list; row 4859.
- **OD-6** — shape of the general `filters` contract on the hybrid surface (mapping of field
  → scalar or tuple/list; equality + `__in` only; reject unknown field/operator); settled when
  row 4853 is specified, not part of row 4851.
- **OD-7** — **DECIDED 2026-12-24 (§AF / row 4922): post-filtering stays, documented.** HNSW
  still indexes soft-deleted rows; the recall trade-off, partial HNSW index on `deleted_at IS
  NULL` and iterative-scan recipe are in `docs/api/indexes.md#soft-deleted-rows-and-recall`;
  no tombstone protocol is planned; `Edge` stays not soft-delete-capable by default.
- **OD-8** — **DECIDED 2026-12-24 (§AF / row 4923): build an opt-in `TenantMixin` +
  `for_tenant()` helper, gated (rule 8).** Explicit `tenant_key` column, explicit helper call —
  never implicit filtering, no policy/partition DDL.
- **OD-9** — `GraphTraversal.has_cycle` returns bool with no depth exposure; no depth
  warning applies (documented in row 4849).
- **OD-10** — **DECIDED 2026-12-24 (§AF / row 4921): no new early-termination API.** Document
  the app-side predicate over a bounded walk and the raw `RecursiveCTE` escape hatch (prune
  predicate in the recursive term) in `docs/guides/performance.md`.
- **OD-11** — **DECIDED 2026-12-24 (§AF / row 4925): build both shapes in
  `models/document.py`, gated (rule 8).** Field-only `DocumentMixin` / `ChunkMixin` and
  abstract `BaseDocument` / `BaseChunk` (root `Model` BigInt pk); content columns,
  app-typed `metadata_json`, plain indexed `document_id` (no FK), no vector field, no
  auto-embedding; `FileNode`/Project out.
- **OD-12** — **DECIDED 2026-12-24 (§AF / row 4926): documented pattern + opt-in async
  helpers, gated (rule 8).** No save/delete hooks; explicit re-parent and cascade soft-delete
  helpers in `models/document.py`.
- **OD-13** — **DECIDED 2026-12-24 (§AF / row 4927): `content_hash` + explicit stale helpers
  and Redis/`CachedField` invalidation, gated (rule 8).** Caller supplies embeddings; no
  external deps.
- **OD-14** — **DECIDED 2026-12-24 (§AF / row 4930): opt-in guardrail helper module
  (`guards.py`), gated (rule 8).** Budget validation over `max_hops`/`max_results`/`max_depth`
  plus parameterized transaction-scoped `statement_timeout`; defaults unchanged; no token
  estimation; supersedes the §I.4-7 deferral.
- **OD-15** — **DECIDED 2026-12-24 (§AF / row 4931): opt-in no-op callbacks + `recall_at_k`
  helper (`observability.py`), gated (rule 8).** Zero-cost when disabled; supersedes the
  §I.4-7 deferral.
- **OD-16** — **DECIDED 2026-12-24 (§AF / row 4932): app-side max-sim recipe + companion-table
  helper (`expressions/multivector.py`), gated (rule 8).** Storage shapes unchanged
  (`VectorField` stays single-vector).
- **OD-17** — **DECIDED 2026-12-24 (§AF / row 4933): docs recipe (`VectorField` on an `Edge`
  subclass) + opt-in edge-scoring helper, gated (rule 8).** `Edge` stays not
  soft-delete-capable by default.
- **OD-18** — **DECIDED 2026-12-24 (§AF / row 4934): bounded fixed-iteration diffusion helper
  (`expressions/diffusion.py`) for a concrete use case, gated (rule 8), beside the raw-SQL
  pattern.** Community detection stays parked (§I.4-10).

### AA.6 Guide rewrite and doc sync (this round)

- `TORTOISE_EXTENDED_FUTURE.md` rewritten: current names (`Node`/`NodeMixin`,
  `HierarchyModel`, `Edge`, `Model` root, models package import path), status markers
  (present / partial / planned / deferred), current default tables, §Y base-order reminder,
  extension-status table, rulings cross-referenced to §H/§I/§V/§Y/§Z/§AA and
  `docs/architecture/design-decisions.md`; no stale `Base*` names and no re-proposals of
  shipped/removed items.
- `CONTRIBUTING.md:48` — stale `BaseGraphEdgeModel`/`BaseHierarchyModel` replaced by
  `Edge`/`HierarchyModel` (the `Meta.indexes` guard note stays accurate).
- `docs/architecture/graph-traversal.md:217` — stale "inline raw expression" trigram claim
  replaced with `expressions/trigram.py` annotate builders / filters and
  `docs/api/trigram.md` link.
- Guide registered in `docs/README.md` (Architecture list) and `README.md`
  (Development & documentation list).
- `CHANGELOG.md` `[Unreleased]` `### Fixed` — docs-correction bullet for this reconciliation
  round.

**Review:** Track 2/3 review of §AA + rows 4848–4859 returned FIX-FIRST (0 CRITICAL, 3 HIGH,
7 MEDIUM, 4 LOW); all findings folded 2026-12-22: per-row docs/CHANGELOG deliverables and export
acceptance spelled out (AA.4), `filters` removed from 4851 (deferred to 4853), expression-index
docs corrected (`Index(*expressions)`) and `GinIndex` pointer fixed
(`docs/api/full-text-search.md`), spurious dependency edges pruned (4850/4854/4858/4859), 4848
rescoped around its completed reconciliation part, temporal placement/`supersede` settled,
`pg_stat_statements` wording corrected, `PathRow.hops` removed from the public metadata list,
stale `Edge` docstring + migration `type=` assigned to 4844, guide status wording aligned
(tombstones deferred OD-7; §AA.4 map).

**Status:** guide rewritten, stale doc claims fixed, guide links registered, §AA appended,
new TODO rows 4848–4859 created; Track 2/3 review of the new batch returned FIX-FIRST and all
findings are folded. Track 2 §Z re-verification (`CROSSREL` batch 4838–4847) is pending;
**implementation dispatch remains gated on explicit user ready (rule 8)**. All §V/§W/§Y/§Z/§AA
edits remain uncommitted (local gate only; `css_git_*` proxy bound to another repository — see
§Z).

### AA.7 Slice specs settled at dispatch (2026-12-22)

#### OD-2 / row 4851 `FUTURE-HYBRID-RETRIEVER-COMPOSE` — `HybridRetriever`

- **Module:** `src/tortoise_extended/expressions/hybrid_retriever.py`,
  `__all__ = ["HybridRetriever", "RetrieverHit"]`; **root-only** exports in
  `src/tortoise_extended/__init__.py` (sorted `__all__`) — NOT in `expressions/__init__.py`
  (same pattern as `GraphVectorSearch` / `GraphVectorHit` and `HybridSearch`).
- **Result struct:** `class RetrieverHit[ModelT: Model](msgspec.Struct, Generic[ModelT])` with
  `node: ModelT`, `score: float`, `distance: float | None = None`, `hops: int | None = None`,
  `sources: tuple[str, ...] = ()` (`sources` = branch labels from
  `("hybrid", "graph_vector", "graph_neighbors")` in that fixed order).
- **Constructor:**
  `HybridRetriever(model, *, vector_field="embedding", text_field="description", tsvector_field=None, distance_metric="cosine", vector_weight=0.7, text_weight=0.3, fts_language="english", edge_model=None, source_field="source_id", target_field="target_id", edge_type_field="edge_type", node_key=None, fusion="rrf", fusion_k=60.0, normalization="minmax", weights=None, reranker=None)`
  - Eagerly builds one `HybridSearch(model, ...)` (validates fields/metric/fts language →
    `HybridSearchError`), resolves the node key via
    `node_key_column(model, node_key, edge_model=edge_model, source_field=source_field, target_field=target_field)`
    (`GraphTraversalError` on invalid key) and stores `node_key_field` + the raw row column
    `model._meta.fields_db_projection[node_key_field]`; when `edge_model is not None` eagerly
    builds `GraphTraversal(model, edge_model, source_field=..., target_field=..., node_key=node_key)`
    (validates edge fields).
  - Validates `fusion in {"rrf", "weighted"}` or callable and
    `normalization in {"minmax", "zscore", "none"}` → `HybridSearchError`. `fusion_k` / `weights`
    semantics stay those of the fusion helpers (`reciprocal_rank_fusion` / `weighted_score_fusion`
    raise `ValueError` on invalid values — validated at search time, documented).
- **Search:**
  `await search(query_vector: list[float] | str, query_text: str | None = None, *, seed: ModelT | None = None, max_hops: int = 2, max_results: int = 20, min_distance: float | None = None, edge_type: str | None = None, direction: str = "both") -> list[RetrieverHit[ModelT]]`
  - **Branches in fixed order** (all composition only — no new SQL, no raw-SQL duplication):
    1. `hybrid` — always: `HybridSearch.search(query_vector, query_text=query_text, max_results=max_results, min_distance=min_distance)`; ordered rows; keys from row `[row_column]`; score lists via `scores_from_hybrid_rows(rows, id_key=row_column)`; per-key distance from the row `distance` metadata.
    2. `graph_vector` — only when `seed is not None and edge_model is configured`: validate the seed (`isinstance(seed, model)`, `_saved_in_db is True`, resolved key value not None → else `HybridSearchError` naming `seed`/`unpersisted`); build `GraphVectorSearch(model, edge_model, query_vector=query_vector, seed_id=<resolved key of seed>, vector_field=..., max_hops=max_hops, direction=direction, edge_type=edge_type, distance_metric=..., max_results=max_results, min_distance=min_distance, source_field=..., target_field=..., node_key=node_key).search()`; keys in hit order via `getattr(hit.node, node_key_field)`; higher-is-better score = `hit.distance` when `distance_metric == "inner_product"` else `-hit.distance`; metadata `distance`/`hops` from the hit.
    3. `graph_neighbors` — only when `seed is not None and edge_model is configured`: `GraphTraversal.neighbors(seed_key, direction=direction, edge_type=edge_type, max_depth=max_hops)`; keys in returned order (`NeighborNode.id`); higher-is-better score = `-float(n.hops)`; metadata `hops`.
  - `seed is not None` without `edge_model` → `HybridSearchError`; builder validations
    (`direction`, `edge_type`, `node_key`, `max_hops`) propagate as `GraphTraversalError`.
  - **Fusion:** collect non-empty branch score lists in the fixed order above; if none → return
    `[]`. `"rrf"` → `reciprocal_rank_fusion([[key for key, _ in sl] for sl in score_lists], k=fusion_k)`;
    `"weighted"` → `weighted_score_fusion(score_lists, weights=weights, normalization=normalization)`;
    custom `FusionFn = Callable[[Sequence[Sequence[tuple[Hashable, float]]]], Sequence[tuple[Hashable, float]]]`
    called with the score lists and validated to return `(Hashable, int|float)` pairs (else
    `HybridSearchError`).
  - **Hydration + metadata:** unique fused keys in order; one
    `model.filter(**{f"{node_key_field}__in": keys})`; map
    `{getattr(node, node_key_field): node}`; skip vanished rows; `RetrieverHit` per key with fused
    `score`, `distance` = hybrid row distance when present else graph-vector hit distance,
    `hops` = graph-vector hit hops else neighbor hops, `sources` = branch labels that produced the
    key.
  - **Reranker hook:** optional `RerankerFn = Callable[[list[RetrieverHit[ModelT]]], Sequence[RetrieverHit[ModelT]]]`
    called on the hydrated fused order (before truncation); return coerced to `list`, items
    validated `isinstance(item, RetrieverHit)` else `HybridSearchError`; final result truncated
    to `max_results`. Without a reranker truncate fused order to `max_results`.
  - No `filters` parameter yet (row 4853); no `namespace` parameter yet (row 4852).
- **Deliverables:** new `docs/api/hybrid-retriever.md`; register in `docs/README.md` and
  `docs/api/index.md`; cross-refs in `docs/api/hybrid-search.md`, `docs/api/graph-vector-search.md`,
  `docs/api/fusion.md`; `docs/guides/llm-reference.md` (decision tree + which-graph-layer note +
  module map); `AGENTS.md` (package provides + expressions layout
  `hybrid_retriever.py`); `CHANGELOG.md` `[Unreleased]` `### Added`. Tests:
  `tests/test_hybrid_retriever.py` (tester subagent after the developer change) covering
  vector-only, vector+FTS, graph expansion (GraphVectorSearch + neighbors), rrf, weighted, custom
  fusion callable, custom reranker, soft-delete propagation, and validation errors.

## AB. v0.5.0 tag correction + Release 0.6.0 (2026-12-23)

**Trigger (user, 2026-12-23):** "fix everything yourself. then add,commit logical" →
"also version bump again and push".

**What was wrong.**
- §X's 0.5.0 work (4814/4820) + §Y/§Z/§AA sat uncommitted until the repo moved into the
  `css/` workspace, then landed in one catch-all commit `1fd55f7` ("After dir change",
  139 files) whose `pyproject.toml` reads `0.5.0`.
- The annotated tag `v0.5.0` had been created on the parent `49f7d0c` — whose
  `pyproject.toml` still reads `0.4.0` — so `v0.5.0` pointed at pre-release code and was
  already on `origin`.
- `uv.lock` was dropped from the index in `1fd55f7`, leaving it untracked (against the
  project rule that `uv.lock` stays synced and committed with `pyproject.toml`).
- An uncommitted `[tool.basedpyright] venvPath = ".."` experiment pointed the type gate at
  the shared workspace venv, whose `tortoise_extended` is the stale 0.4.0 git install.

**Resolution.**
- Reverted the `venvPath` experiment: the project's own `.venv` (editable `tortoise_extended`
  → `src/`) is the interpreter `uv run` uses, so `venvPath = "."` stays.
- `[Unreleased]` (breaking model-primitive rename, cross-relations, `HybridRetriever`,
  general `filters`, decay/recency scoring, memory/provenance primitives, namespace scoping,
  adapter protocols, depth warnings) cut as `## [0.6.0] - 2026-12-23` (minor bump per the
  project's 0.x scheme, as with 0.4.0 → 0.5.0): `pyproject.toml` 0.5.0 → 0.6.0, `uv.lock`
  restored to tracking with the 0.6.0 version line, install pins `v0.5.0` → `v0.6.0` in
  `README.md`, `docs/api/cache.md`, `docs/getting-started/installation.md` (×3),
  `docs/guides/migration.md`, `docs/guides/caching.md`.
- `v0.5.0` moved to `1fd55f7` (the commit whose `pyproject.toml` reads 0.5.0) and an
  annotated tag `v0.6.0` placed on the release commit; `origin main` + both tags pushed.

**Gate (2026-12-23, working tree).** `ruff format --check src tests` → 184 files already
formatted · `ruff check src tests` → All checks passed · `basedpyright` → 0 errors,
0 warnings, 0 notes · `pytest tests/ -q` → **3200 passed, 35 skipped** (1 aggregator + 34
live-Redis AUTH-gated without env-file; `postgres-ext` on 127.0.0.1:5434 up).

## AC. Guide/TODO gap review — rows 4920–4924 (2026-12-23)

**Trigger (user, 2026-12-23):** review `TORTOISE_EXTENDED_FUTURE.md` against the shared TODO
list and add missing rows. Prior `FUTURE-*` rows 4848–4860 are `completed` (owner session
`ses_e4e11e921ffeHHKpKSTeYCMOKW`); the guide's shipped/partial status claims matched the tree.

**User selection:** genuine gaps only — file the five untracked open items; deliberately
deferred/parked items stay untracked per §I.4 / §AA.3 rulings (observability hooks, benchmarks,
entity resolution/community detection, contribution guide/roadmap, HNSW knob picker,
`pg_search`/`ParadeDB`, Apache AGE, `pg_stat_statements`, closure tables, symmetric pgcrypto
wrappers).

| Row | Tag | Priority | Scope | Gate | Depends on |
|---|---|---|---|---|---|
| 4920 | `FUTURE-TRAVERSE-DEFAULT-DEPTH` | medium | record OD-1 decision on lowering hop-depth defaults to 2–3 (candidates: ancestors/descendants 10, pathfinding `max_hops=6`, `find_cycles` 10; `neighbors=1`, `has_cycle` 20, `NodeMixin.descendants` 1000, vector-search/`Graph.search` 2 unchanged unless decided) | decision only; implementation after approval in ≤2–3-file slices | — |
| 4921 | `FUTURE-TRAVERSE-EARLY-TERMINATION` | medium | design early-termination condition API for traversal/pathfinding/`Graph` (OD-10) | design note only; implementation after approval in ≤2–3-file slices | 4920 |
| 4922 | `FUTURE-VECTOR-TOMBSTONE-RECALL` | medium | settle soft-delete + HNSW/tombstone recall semantics (OD-7); shipped soft-delete filtering + §Z D5 orphan cleanup stay as-is; `Edge` not soft-delete-capable by default | decision only; implementation after approval in ≤2–3-file slices | 4921 |
| 4923 | `FUTURE-TENANT-QUERYSET-HELPERS` | low | decide on tenant-scoped QuerySet/traversal helpers after the RLS recipe (OD-8); design note fixes exact paths before implementation | decision only; implementation after approval in ≤2–3-file slices | — |
| 4924 | `FUTURE-INDB-AI-HELPERS` | low | optional in-DB embedding/LLM helpers on `BaseEmbeddingAdapter`/`BaseLLMAdapter` (ruling 9; never in `lifecycle.EXTENSIONS`/Docker init) | design-first (boundary note fixes paths); implementation after approval in ≤2–3-file slices | — |

**Recorded supersessions:** §AA.2 matrix row and §AA.3 ruling 11 for OD-7 ("deferred, no row
filed") are superseded by the user's 2026-12-23 selection → decision-gated row 4922; OD-8 now
maps to row 4923; OD-10 (early termination) added to §AA.5. Guide `TORTOISE_EXTENDED_FUTURE.md`
is intentionally unchanged this round (user selected genuine gaps only; its "deferred/partial"
wording remains accurate because implementation state is unchanged and both items stay
decision-gated).

**Sequencing:** `4921` depends on `4920`, `4922` depends on `4921` (they touch overlapping
traversal/performance/doc/test files); `4923`/`4924` are independent. Planner-direct `plan.md`
edits in any of these rows serialize with pending row 4846 (`CROSSREL-PLAN`, §Z edit) — never
concurrent. Nothing is dispatchable without a recorded decision and explicit user ready (rule 8).

**Track 3 review (2026-12-23, `css-reviewer-sub`):** FIX-FIRST returned (0 CRITICAL, 1 HIGH —
4922 contradicted the recorded "no row filed" ruling; 2 MEDIUM — inter-row ordering, bundled
implementation scope; 4 LOW — 4921 OD anchor, 4920 over-broad target, 4923/4924 wildcard paths,
4846 plan-edit collision). All findings folded the same day: §AC records the superseding
decision, rows 4920–4924 updated (dependency edges, decision/design-only immediate acceptance
with sliced implementation, precise candidates, fixed-path design-note rule, 4846 serialization
note). Follow-up verification (same day, same reviewer session): **PASS** — 0 findings; rows
4920–4924 clean as filed, implementation still gated on the decision/design note and user ready.

## AD. RAG / SOTA-harness gap review — rows 4925–4938 (2026-12-23)

**Trigger (user, 2026-12-23):** pasted "Gaps for future GraphRAG / VectorRAG / HybridRAG
implementations" assessment + extension list, answered the resulting Q&A round, then added the
"What a typical SOTA harness will miss until it is too late" list with the directive: create the
critical/high issues as TODOs immediately. `FileNode`/Project tree models dropped ("too
high-level for this project"); generic document/chunk layer kept.

**Q&A answers (one batched round, `question(multiple: true)`):**

- **Graph scoring** → design-gated rows: edge-vector support (4933, OD-17) + PPR/diffusion
  (4934, OD-18); community detection stays parked (§I.4-10, not folded in).
- **Vector scale** → all three split: multi-vector (4932, OD-16), filtered-ANN docs (4929),
  index-extension watch list (4936).
- **Document/chunk domain** → confirmed out of scope in the Q&A round; **superseded the same
  day** by the user's SOTA-harness directive → generic document/chunk layer reopened
  (4925/4926/4927, OD-11..OD-13); embedding generation stays application-layer
  (`design-decisions` What We Won't Do #1).
- **Extension recipes** → docs-only: FTS quality `unaccent`/`fuzzystrmatch` (4937),
  `auto_explain` recipe (4938), `pg_knowledge_graph`/newer index extensions on the guide watch
  list (4936) — never `lifecycle.EXTENSIONS`/Docker init.
- **Index consistency** → opclass-family cross-check row 4935 (low); `statement_timeout` stays
  documented (no cost-guard code there — cost guards split to 4930).
- **Guide clarifications** → recorded in §AD only; `TORTOISE_EXTENDED_FUTURE.md` intentionally
  unchanged this round (its edits are pending in every filed row except 4935 — each row's
  Files section names the guide §2/§3 part it touches).
- **Q&A record** → this section.

**SOTA-harness miss → row mapping:**

| Miss (2026-12-23 list) | Row | Gate |
|---|---|---|
| 1. Incremental / change-aware embedding pipeline (content hash → store → invalidation; FileNode part dropped) | 4927 | design-first, depends 4925 |
| 2. Multi-tenancy & RLS — tenant-scoped indexes / partitioning | 4928 (+ OD-8/4923 raised high; shipped RLS recipe 4858) | docs recipe |
| 3. Filtered ANN correctness at scale | 4929 (links OD-7/4922) | docs recipe |
| 4. Cost / latency budgets (planner/timeouts/caching layers) | 4930 (OD-14; supersedes "no new cost guard" Q&A answer; overlaps §I.4-7 deferral) | design-first |
| 5. Chunk ↔ parent ↔ file consistency (generic layer, no FileNode) | 4926 | design-first, depends 4925 |
| 6. Observability — drift, index health, recall@k, retrieval logging | 4931 (OD-15; supersedes §I.4-7) | design-first |
| 7. Concrete document model — `BaseDocument` + content storage + metadata schema | 4925 (OD-11; reopens §J ruling) | design-first |

**Rows filed (all `pending`, owner session `ses_e4e11e921ffeHHKpKSTeYCMOKW`):**

| Row | Tag | Priority | Depends on | Scope / immediate acceptance |
|---|---|---|---|---|
| 4925 | `FUTURE-DOCUMENT-CHUNK-MODEL` | high | — | design a generic `BaseDocument`/`BaseChunk` layer (body/content storage, typed metadata, parent pointers, versioning, optional ACL); `FileNode`/Project out; no auto-embedding — design note only |
| 4926 | `FUTURE-CHUNK-PARENT-CONSISTENCY` | high | 4925 | define chunk ↔ parent ↔ document coherence invariants (soft-delete/versioning/moves/content updates vs embeddings) — design note only |
| 4927 | `FUTURE-INCREMENTAL-EMBEDDING-INVALIDATION` | high | 4925 | design content-hash-keyed embedding store + invalidation (dedupe, update/delete/soft-delete/move triggers, cache-vs-DB authority); caller supplies embeddings — design note only |
| 4928 | `FUTURE-TENANT-INDEX-PARTITIONING` | high | — | docs recipe: tenant-scoped composite/partial indexes, partitioning vs shared RLS tables, planner/RLS predicate behavior; no automatic partitioning — docs only |
| 4929 | `FUTURE-FILTERED-ANN-SCALE` | high | — | docs recipe: pgvector 0.8 iterative scans (`SET LOCAL` GUCs), `ef_search`/`probes`, over-fetch + re-rank, seq-scan crossover, links OD-7/4922 — docs only |
| 4930 | `FUTURE-COST-LATENCY-GUARDS` | high | — | design/decide guardrail scope (timeout recipes, budget knobs over `max_hops`/`max_results`/`max_depth`, caching layers); no token-cost estimation — design note only |
| 4931 | `FUTURE-OBSERVABILITY-HOOKS` | high | — | design opt-in hooks: embedding drift, index health, recall@k measurement, structured retrieval logging; zero-cost defaults, no dep — design note only |
| 4932 | `FUTURE-MULTIVECTOR-LATE-INTERACTION` | high | — | decide multi-vector / late-interaction (max-sim) support: storage shape, scoring with pgvector primitives, index implications, raw-SQL escape hatch — design note only |
| 4933 | `FUTURE-EDGE-VECTOR-SUPPORT` | high | — | decide edge-vector scope (storage recipe vs optional scoring helper in traversal/`GraphVectorSearch`; `Edge` not soft-delete-capable by default) — design note only |
| 4934 | `FUTURE-PPR-DIFFUSION` | high | — | decide bounded PPR-style diffusion + embedding propagation helpers vs documented raw-SQL pattern; community detection stays parked — decision note only |
| 4935 | `FUTURE-OPCLASS-CONSISTENCY` | low | — | design-first: decision/design note in `plan.md` fixing the check contract (field type/`vector_type` → allowed opclass family, hook point, `IndexDefinitionError` message, mixed-type behaviour) and exact helper/test/doc paths; gated ≤2–3-file implementation (helper, `hnsw_index.py`, tests, `docs/api/indexes.md`, `CHANGELOG.md`) only after rule-8 ready |
| 4936 | `FUTURE-VECTOR-INDEX-EXTENSIONS-WATCH` | medium | — | guide §2 watch entries: `pgvectorscale`, `VectorChord`/`pgvecto.rs`, `pg_vectorsearch`, `pg_knowledge_graph` — optional/not-integrated only |
| 4937 | `FUTURE-FTS-QUALITY-RECIPES` | low | — | opt-in docs recipes for `unaccent`/`fuzzystrmatch` (immutable wrapper pattern, `pg_trgm` pairing), never in `EXTENSIONS` |
| 4938 | `FUTURE-AUTO-EXPLAIN-RECIPE` | low | — | opt-in `auto_explain` recipe beside the `pg_stat_statements` section (load, duration, sensitivity caveat), never in `EXTENSIONS` |

**Priority changes:** row 4923 `FUTURE-TENANT-QUERYSET-HELPERS` low → **high** (tenant isolation
context; recorded in row content — DB priority + tag updated 2026-12-23). §AC's historical row
4923 entry still shows the original low priority; §AD records the superseding change.

**Supersessions recorded:** §J `BaseDocument`/`FileNode` scope ruling — generic document/chunk
layer reopened (OD-11/row 4925) at line-level note in §J and its non-goals; `FileNode`/Project
still out. §I.4-7 observability deferral — superseded by OD-14/row 4930 and OD-15/row 4931
(item-line note added). §I.4-10 community detection unchanged (parked, do not re-file). §I.4-6
benchmarks / §I.4-11 contribution guide unchanged. Bit quantization stays a "What We Won't Do"
#5; token-cost estimation out of scope (no tokenizer dep); embedding generation stays
application-layer.

**Already shipped (assessment corrections, no rows):** cross-encoder re-rank hook
(`HybridRetriever(reranker=...)` + `BaseRerankerAdapter`, `docs/guides/adapters.md`);
`BaseBM25RankerAdapter` protocol (optional/non-integrated); `halfvec`
(`VectorField(vector_type="halfvec")`, `halfvec_*_ops`); modality-agnostic `VectorField`; RLS
recipe (row 4858) + namespace scoping shipped; OD-7 → row 4922; OD-8 → row 4923.

**Sequencing:** `4925 → 4926` and `4925 → 4927`; 4928–4938 independent. Planner-direct
`plan.md` edits serialize with pending 4846 (`CROSSREL-PLAN`) and 4920–4924 on any concurrent
plan edit. Gate classes: **design/decision-first rows** (4925–4927, 4930–4934, 4935) have
immediate acceptance = a decision/design note in `plan.md`; implementation needs a recorded
decision and explicit user ready (rule 8), split into ≤2–3-file sliced follow-up rows.
**Docs-only recipe rows** (4928, 4929, 4936, 4937, 4938) have immediate acceptance = the docs
edits listed in Files (no code, no dependency). Nothing is dispatchable now.

**Track 3 review (2026-12-23, `css-reviewer-sub`):** FIX-FIRST returned (0 CRITICAL, 2 HIGH —
4923 row tag/§AC priority record looked stale; 4935 was six-file direct implementation
bypassing the design/rule-8 gate; 3 MEDIUM — §AA.2/§AA.3 observability supersession pointers
missing, row 4935 `or` path alternatives, §AD sequencing overstated the gate for docs-only
rows; 4 LOW — §AD guide-edit list incomplete, `docs/api/*.md` wildcards in 4925/4930–4933,
4926 vague follow-up paths, 4934 slash path). All findings folded the same day: 4923 DB
priority verified `high` and content tag updated to HIGH (§AC note superseded here); 4935
recast design-first with fixed-path design note and ≤2–3-file slices; §AA.2/§AA.3 and row
4930/4931 wording aligned to the superseded §I.4-7 ruling; sequencing split into design-first
vs docs-only gates; guide-edit list and conditional file paths tightened to fixed-in-design
paths.

**Track 3 re-verification (2026-12-23, `css-reviewer-sub`):** PASS — 0 CRITICAL/HIGH/MEDIUM;
2 LOW folded the same day: §AD 4935 rows-table cell still described the pre-recast direct
implementation scope (now states design-note-only immediate acceptance + rule-8-gated slices),
and row 4935 `Files` listed `docs/api/indexes.md` outside the `if approved` gate (now
`Files: plan.md (design note only); if approved: … docs/api/indexes.md, CHANGELOG.md`).

## AE. Model column-order mechanism — rows 4939–4941 (2026-12-23)

**Request:** `class MyModel(Model, TimestampMixin)` emitted `created_at` / `updated_at`
before the class's own columns (Tortoise walks `reversed(cls.__mro__)`); user asked for a
mechanism in our root `Model` that orders columns in relation to the inheritance order.

**Q&A answers (2026-12-23, batched `question`):**
- Target order: primary key first, then the class's own declared fields, then inherited
  groups in declared base order.
- Activation: only for models inheriting our root `Model` — no global Tortoise patch
  ("we would recursively fuck things up").
- Shipped bases (`Node`, `Edge`, `UserModel`, …) follow the same rule.

**Rows:** 4939 `MODEL-FIELD-ORDER-MECHANISM` (high, completed), 4940
`MODEL-FIELD-ORDER-TESTS` (high, depends 4939), 4941 `MODEL-FIELD-ORDER-DOCS` (medium,
depends 4939; planner-direct).

**Rule (implemented 4939):** private `_ModelMeta(ModelMeta)` metaclass on root `Model`
(`src/tortoise_extended/models/base.py`): `_meta.pk_attr` first; own declared fields from
class-body `attrs` in body order; inherited groups per declared base (model base →
`_meta.fields_map` order; plain mixin → reverse-MRO ancestor `__dict__` Field order),
first occurrence wins, remaining appended. `fields_map` and `fields_db_projection`
reordered in place (dict identity preserved); `fields_db_projection_reverse`,
`generated_db_fields`, `db_default_db_columns` recomputed. Field objects, filters,
indexes, SQL untouched; relation fields appended later by Tortoise `Apps` stay appended;
plain `tortoise.models.Model` models keep Tortoise order.

**Measured orders (probe 2026-12-23, ALL_OK):** `MyModel(Model, TimestampMixin)` →
`id, name, age, created_at, updated_at`; `Reverse(TimestampMixin, Model)` → `id, name,
created_at, updated_at`; `Node` → `id, parent_id, name, depth, is_root, child_count,
namespace, metadata_json, created_at, updated_at`; `Edge` → `id, source_id, target_id,
edge_type, weight, properties, namespace, is_bidirectional, created_at, updated_at`;
`UnifiedNode` → `id, parent_id, depth, is_root, child_count, namespace, metadata_json,
uid`; `SoftDeleteNode` → `id, depth, is_root, child_count, namespace, metadata_json,
deleted_at`; `SoftDeleteModel` → `id, deleted_at`; `UnifiedIdModel` → `id, uid`;
`UserModel` → `id, email, password_hash, is_active, is_staff, is_superuser, last_login`;
`HierarchyModel` unchanged (`id, path, name, parent_id, depth, namespace, created_at,
updated_at`); concrete `Cat(Node)` → `id, code, parent_id, name, …`.

**Files:** `src/tortoise_extended/models/base.py` (4939), `tests/test_field_order.py`
(4940 — pure unit tests, no PG dependency), `docs/api/models.md`,
`docs/api/graph.md`, `docs/architecture/design-decisions.md`, `CHANGELOG.md` (`[Unreleased]`
→ Changed), this section (4941).

**Verification:** 4939 — `css_type_check_and_lint_files` + `css_ide_lint_files` clean on
`base.py`; probe ALL_OK; `uv run pytest tests/test_node_mixin.py tests/test_sample_mixin.py
tests/test_exports.py -q` 386 passed. 4940 — `tests/test_field_order.py` 61 tests passed
(pure metadata, no DB/skips; covers the 10 cases incl. dict identity, `source_field`
mapping, derived tuples, plain Tortoise model untouched); combined run with adjacent
suites 447 passed; `uv run ruff check --diff` clean; note `generated_db_fields` includes
the generated auto pk `id` on extended models (matches Tortoise `finalise_fields()`,
asserted as such). 4941 — docs edits applied (`docs/api/models.md` Column Order section,
`docs/api/graph.md` Node field table aligned, `docs/architecture/design-decisions.md`
section, `CHANGELOG.md` Unreleased/Changed); anchors/links checked.

## AF. Future-review decisions and design notes — rows 4920–4938 (2026-12-24)

**Trigger:** continuation of the 2026-12-23 guide/TODO review (§AC rows 4920–4924, §AD rows
4925–4938). All 19 rows were walked with the user in two batched `question(multiple: true)`
rounds on 2026-12-24; every answer is folded into §AA.5 (OD-1, OD-7, OD-8,
OD-10…OD-18), this section, and the guide/docs. Planning-mode rules hold: nothing below is
implementation; every gated helper needs an explicit user ready (rule 8) before any code
dispatch, in ≤2–3-file slices. `FileNode`/Project models stay out; no automatic embedding
generation; no tokenizer dependency; optional extensions never enter `lifecycle.EXTENSIONS`
or the Docker init; no `[tool.*]` edits anywhere.

**Docs-only rows applied this round (2026-12-24):** 4928 (tenant-scoped indexes &
partitioning), 4929 (filtered-ANN iterative scans), 4936 (extension watch list), 4937
(`unaccent` / `fuzzystrmatch`), 4938 (`auto_explain`). Edited docs:
`docs/guides/tenant-security.md`, `docs/api/indexes.md`, `docs/guides/performance.md`,
`docs/architecture/vector-search.md`, `docs/api/full-text-search.md`,
`docs/guides/adapters.md`, `docs/architecture/design-decisions.md`,
`TORTOISE_EXTENDED_FUTURE.md`, `CHANGELOG.md`.

**Verification limitation:** this session's MCP linter/git tools are bound to the `css-mcp`
worktree (`css_type_check_and_lint_files`, `css_git_*`, `css_git_set_working_dir`,
`css_ide_git_status`), so the tortoise-extended CLI gate and git commands could not be run
from here. Docs-only edits were verified by inspection against PostgreSQL 18 / pgvector
0.8.6 documentation (pgvector README + `src/hnsw.c` / `src/ivfflat.c` at v0.8.6 fetched to
`/tmp/opencode/`; PG 18 `unaccent`, `fuzzystrmatch`, `auto_explain` docs) and link/anchor
checks; no `.py` file was touched.

### AF.1 Recorded decisions — keep-current / docs-only rows

- **4920 `FUTURE-TRAVERSE-DEFAULT-DEPTH` (OD-1) — keep defaults unchanged.** All hop-depth
  defaults stay (`GraphTraversal.ancestors`/`descendants` 10, `neighbors` 1, `has_cycle` 20,
  `pathfinding` `max_hops=6`, `find_cycles` 10, `GraphVectorSearch`/`Graph.search` 2,
  `NodeMixin.descendants` 1000); lowering them would be a behaviour break. Guidance in
  `docs/guides/performance.md` (call-site capping, 5+ hops is a red flag) and
  `TORTOISE_EXTENDED_FUTURE.md` §3.2. No code row.
- **4921 `FUTURE-TRAVERSE-EARLY-TERMINATION` (OD-10) — no dedicated API.** Documented
  pattern only: an app-side predicate over a bounded fetch, or a raw `RecursiveCTE` whose
  recursive term carries the prune predicate (terminal-node condition, visited-set filter or
  node budget), kept parameterized/soft-delete/namespace aware — recipe in
  `docs/guides/performance.md` linking `docs/api/recursive-cte.md` / `docs/api/graph-traversal.md`.
  No code row.
- **4922 `FUTURE-VECTOR-TOMBSTONE-RECALL` (OD-7) — post-filtering kept, documented.** HNSW
  indexes soft-deleted rows until vacuum; recall trade-off + partial HNSW index on
  `deleted_at IS NULL` + iterative scans in
  `docs/api/indexes.md#soft-deleted-rows-and-recall`; `docs/guides/performance.md`,
  `TORTOISE_EXTENDED_FUTURE.md` §3.3, `docs/architecture/design-decisions.md` updated. No
  tombstone code planned; `Edge` stays not soft-delete-capable by default.
- **4923 `FUTURE-TENANT-QUERYSET-HELPERS` (OD-8) — build opt-in `TenantMixin` +
  `for_tenant()`, gated (rule 8).** Design note below (AF.2). Docs status updated in
  `docs/guides/tenant-security.md`, `docs/architecture/design-decisions.md`,
  `TORTOISE_EXTENDED_FUTURE.md` §3.4/§5.
- **4924 `FUTURE-INDB-AI-HELPERS` — protocols only; recipe shipped.** No in-core
  in-database embedding/LLM helper implementations: `BaseEmbeddingAdapter`/`BaseLLMAdapter`
  stay structural contracts, never called by core, never in `lifecycle.EXTENSIONS`. Recipe
  in `docs/guides/adapters.md#in-database-embedding-and-llm-adapters-recipe`; guide §3.7/§5
  and `design-decisions.md` updated. No code row.
- **4925 `FUTURE-DOCUMENT-CHUNK-MODEL` (OD-11) — build both shapes, gated (rule 8).**
  Design note AF.2.
- **4926 `FUTURE-CHUNK-PARENT-CONSISTENCY` (OD-12) — documented pattern + opt-in async
  helpers, gated (rule 8).** Design note AF.2.
- **4927 `FUTURE-INCREMENTAL-EMBEDDING-INVALIDATION` (OD-13) — `content_hash` + explicit
  stale helpers with Redis/`CachedField` invalidation, gated (rule 8).** Design note AF.2.
- **4928 `FUTURE-TENANT-INDEX-PARTITIONING` — docs recipe shipped.** New section
  `docs/guides/tenant-security.md#tenant-scoped-indexes-and-partitioning`: composite btree
  with the tenant key first, partial-index raw DDL (and the RLS-predicate/planner caveat),
  shared-pooled table vs `PARTITION BY LIST`/`HASH (tenant_id)` guidance (guidance only —
  no partitioning/RLS enforcement, no schema assumption), ANN sharing caveat; cross-refs in
  `docs/guides/performance.md` and `docs/api/indexes.md`; `TORTOISE_EXTENDED_FUTURE.md` §3.4.
- **4929 `FUTURE-FILTERED-ANN-SCALE` — docs recipe shipped.** `docs/api/indexes.md#filtered-vector-search-iterative-scans`
  + `#soft-deleted-rows-and-recall`: pgvector 0.8.6 GUCs (`hnsw.iterative_scan`
  off/relaxed_order/strict_order, `ivfflat.iterative_scan` off/relaxed_order,
  `hnsw.max_scan_tuples` 20000, `hnsw.scan_mem_multiplier` 1, `ivfflat.max_probes` 32768),
  `ef_search` default 40 / `probes` default 1, over-fetch + re-rank, materialized CTE
  `ORDER BY distance + 0` (PG 17+), selective-filter exact-plan crossover; propagated to
  `docs/guides/performance.md`, `docs/architecture/vector-search.md`,
  `TORTOISE_EXTENDED_FUTURE.md` §3.6. Scope note: the test suite does not measure recall
  and sets none of these GUCs.
- **4930 `FUTURE-COST-LATENCY-GUARDS` (OD-14) — opt-in guardrail helper module, gated
  (rule 8).** Design note below (AF.2). Supersedes the §I.4-7 deferral wording in
  `TORTOISE_EXTENDED_FUTURE.md` §3.5.
- **4931 `FUTURE-OBSERVABILITY-HOOKS` (OD-15) — opt-in no-op callbacks + `recall_at_k`
  helper, gated (rule 8).** Design note below (AF.2); supersedes the §I.4-7 deferral.
- **4932 `FUTURE-MULTIVECTOR-LATE-INTERACTION` (OD-16) — app-side max-sim recipe +
  companion-table helper, gated (rule 8).** Design note below (AF.2).
- **4933 `FUTURE-EDGE-VECTOR-SUPPORT` (OD-17) — docs recipe (`VectorField` on an `Edge`
  subclass) + opt-in edge-scoring helper, gated (rule 8).** Design note below (AF.2).
- **4934 `FUTURE-PPR-DIFFUSION` (OD-18) — bounded fixed-iteration diffusion helper,
  gated (rule 8), beside the raw-SQL pattern.** Design note below (AF.2); community
  detection stays parked (§I.4-10, not folded in).
- **4935 `FUTURE-OPCLASS-CONSISTENCY` — design fixed, gated (rule 8).** Design note below
  (AF.2); two slices (implementation, then docs).
- **4936 `FUTURE-VECTOR-INDEX-EXTENSIONS-WATCH` — docs applied.** `TORTOISE_EXTENDED_FUTURE.md`
  §2 table rows for `pgvectorscale`, `VectorChord`/`pgvecto.rs`, `pg_vectorsearch`,
  `pg_knowledge_graph` (optional/not integrated or inspiration only; raw-SQL DDL escape
  hatch; never `lifecycle.EXTENSIONS`/Docker init); short pointer in `docs/api/indexes.md`,
  `docs/guides/adapters.md`.
- **4937 `FUTURE-FTS-QUALITY-RECIPES` — docs recipe shipped.**
  `docs/api/full-text-search.md#optional-fts-quality-extensions-unaccent-fuzzystrmatch` and
  `docs/guides/performance.md#optional-fts-quality-unaccent-and-fuzzystrmatch`: opt-in
  `CREATE EXTENSION` (trusted extensions), text-search-configuration route + `IMMUTABLE`
  wrapper pinning the `unaccent` dictionary for index/generated expressions, `fuzzystrmatch`
  `levenshtein`/`levenshtein_less_equal`/`daitch_mokotoff` alongside `pg_trgm`, and the
  multibyte-UTF-8 caution for `soundex`/`metaphone`/`dmetaphone*`.
- **4938 `FUTURE-AUTO-EXPLAIN-RECIPE` — docs recipe shipped.**
  `docs/guides/performance.md#plan-logging-with-auto_explain-opt-in-not-installed` beside
  the `pg_stat_statements` section: preload vs per-session `LOAD`, default `-1` no-op,
  `log_min_duration`, `log_analyze` overhead + `log_timing`, `log_nested_statements`, and
  the `log_parameter_max_length` default `-1` sensitivity caveat; listed as optional/not
  installed in `TORTOISE_EXTENDED_FUTURE.md` §2/§6.

### AF.2 Design notes — gated helpers (fixed paths; no code before rule 8)

All paths are repo-relative and fixed: follow-up implementation rows must use these exact
files unless this note is revised first. Model primitives are exported from
`tortoise_extended.models` only (not the package root).

- **4923 — Tenant helper.** `src/tortoise_extended/models/tenant.py` (new),
  `src/tortoise_extended/models/__init__.py`, `tests/test_tenant_mixin.py` (new),
  `tests/test_exports.py`, `docs/api/models.md`, `docs/guides/tenant-security.md`,
  `docs/architecture/design-decisions.md`, `CHANGELOG.md`.
  - `TenantMixin` declares **no fields** (plain mixin; concrete model adds its own key
    column, e.g. `tenant_id` or the shipped `namespace`). Class attribute
    `tenant_key: ClassVar[str | None] = None` names the model column.
  - `for_tenant(cls, tenant: str) -> QuerySet[Self]` classmethod returns
    `cls.filter(**{cls.tenant_key: tenant})`; unset/unknown `tenant_key`, a non-string or
    blank `tenant` raises `FieldDefinitionError` naming the attribute and model.
  - Never implicit: no queryset/save/delete override, no default filter, no RLS policy/GUC/
    partition DDL, no new traversal kwargs (tenant-scoped walks stay `namespace=` on
    namespace-backed keys or explicit filters). The guide documents the manual call.
  - Slices: (1) `models/tenant.py` + `models/__init__.py`; (2) `tests/test_tenant_mixin.py` +
    `tests/test_exports.py`; (3) docs + `CHANGELOG.md`.

- **4925 — Document/chunk layer.** `src/tortoise_extended/models/document.py` (new),
  `src/tortoise_extended/models/__init__.py`, `tests/test_document_models.py` (new),
  `tests/test_exports.py`, `docs/api/models.md`, `docs/architecture/design-decisions.md`,
  `README.md`, `AGENTS.md` (layout), `CHANGELOG.md`.
  - Field-only mixins: `DocumentMixin` (`title CharField(255)`, `content TextField(null=True)`,
    `content_hash CharField(64, null=True, db_index=True)`, `metadata_json JSONField(default=dict)`)
    and `ChunkMixin` (`document_id BigIntField(db_index=True)`, `ordinal IntField(default=0)`,
    `content TextField`, `content_hash CharField(64, null=True, db_index=True)`,
    `metadata_json JSONField(default=dict)`).
  - Abstract base models: `BaseDocument(Model, DocumentMixin, TimestampMixin)` and
    `BaseChunk(Model, ChunkMixin, TimestampMixin)` (root `Model` BigInt pk; field-only mixins
    after the identity base per §Y; column order follows §AE).
  - Content lives in columns (external blob storage stays out of scope); parent pointer is a
    plain indexed `document_id` (no cross-table FK — apps subclass for that); metadata is an
    app-typed `JSONField` dict (no `Any` annotations); no vector column is declared (apps add
    `VectorField(dim)` to their chunk subclass and own embedding generation); concrete
    subclasses redeclare `Meta.indexes = (("document_id", "ordinal"),)` (Tortoise does not
    inherit `Meta.indexes`). `FileNode`/project models stay out.
  - Slices: (1) `models/document.py` + `models/__init__.py`; (2) `tests/test_document_models.py`
    + `tests/test_exports.py`; (3) docs/README/AGENTS/`CHANGELOG.md`.

- **4926 — Parent/chunk consistency helpers.** Helpers live in
  `src/tortoise_extended/models/document.py` (no new module); tests
  `tests/test_document_consistency.py` (new); docs `docs/api/models.md`,
  `docs/architecture/design-decisions.md`, `CHANGELOG.md`.
  - No automatic save/delete hooks. Explicit async helpers:
    - `reparent_chunks(chunk_model, *, document_id, chunk_ids, using_db=None) -> int` — one
      parameterized `UPDATE … SET document_id = $1 WHERE id IN (…)` (bounded id list);
      returns updated rows; `FieldDefinitionError` when the model is not a `ChunkMixin`.
    - `soft_delete_document(document, *, chunk_model, using_db=None) -> tuple[int, int]` —
      in one transaction stamps `deleted_at` on the document and its chunks via queryset
      `update()` (never hard DELETE), using the shipped soft-delete column detection;
      `FieldDefinitionError` when a model carries no `deleted_at` column.
  - Slices: (1) helpers + `tests/test_document_consistency.py`; (2) docs + `CHANGELOG.md`.

- **4927 — Content-hash invalidation.** Helpers in `src/tortoise_extended/models/document.py`;
  unit tests `tests/test_document_models.py`; live-Redis (AUTH-gated) leg in
  `tests/test_cached_field_live.py`; docs `docs/guides/caching.md`, `docs/api/models.md`,
  `docs/api/fields.md`, `docs/architecture/design-decisions.md`, `CHANGELOG.md`.
  - `content_digest(content: str) -> str` — UTF-8 `sha256` hex (stdlib `hashlib`); stored in
    `content_hash`.
  - `update_chunk_content(chunk, content: str, *, using_db=None) -> bool` — saves `content`
    plus the recomputed `content_hash` (`update_fields`), returns `True` when the digest
    changed (caller re-embeds explicitly); when the field is backed by
    `CachedField`/`RedisPrimaryField`/`CachedFieldsMixin`, invalidate the affected cache
    key through the shipped `cached_invalidate`/mixin path (cache-aside; column stays
    authoritative; never auto-embeds).
  - `stale_chunks(chunk_model, *, document_id=None, using_db=None) -> list[int]` — Python-side
    compare of stored `content_hash` against `content_digest(content)` (no DB crypto
    dependency), returns pks needing re-embedding.
  - Slices: (1) `content_digest` + `update_chunk_content` + `stale_chunks` + unit tests;
    (2) Redis invalidation wiring + live-Redis test; (3) docs + `CHANGELOG.md`.

- **4930 — Cost/latency guards.** `src/tortoise_extended/guards.py` (new);
  `tests/test_guards.py` (new); `docs/guides/performance.md`,
  `docs/guides/troubleshooting.md`; `CHANGELOG.md`.
  - Frozen slotted `QueryBudget` (`max_hops`, `max_depth`, `max_results`,
    `statement_timeout_ms`, each `int | None = None`) + `validate_budget(...)` rejecting
    non-positive/non-int values with `FieldDefinitionError`.
  - `async def apply_statement_timeout(connection, budget_or_ms)` executes the
    parameterized transaction-scoped `SELECT set_config('statement_timeout', $1, true)`
    (never string-formatted; resets at COMMIT/ROLLBACK).
  - Opt-in only: no core query builder applies a budget or timeout, defaults unchanged, no
    caching layer, no token estimation. Slices: (1) module + tests; (2) docs + `CHANGELOG.md`.

- **4931 — Observability hooks.** `src/tortoise_extended/observability.py` (new);
  `tests/test_observability.py` (new); `docs/guides/performance.md`,
  `docs/architecture/design-decisions.md`, `CHANGELOG.md`.
  - Frozen slotted `RetrievalEvent` (`op: str`, `namespace: str | None`, `result_count: int`,
    `duration_ms: float | None = None`, `recall_at_k: float | None = None`);
    `set_retrieval_hook(hook | None)` / `get_retrieval_hook()` over a `ContextVar` defaulting
    to `None` (no event constructed when unset → zero cost); a hook raising is caught and
    logged via the module logger, the query result is unaffected.
  - `recall_at_k(expected: Sequence[int], retrieved: Sequence[int], *, k: int = 10) -> float`
    — pure helper (share of expected pks present in `retrieved[:k]`, `0.0` when expected is
    empty).
  - Slices: (1) module + tests; (2) docs; (3) hook call sites (separate gated slice:
    `expressions/hybrid_search.py`, `expressions/graph_vector_search.py`,
    `expressions/hybrid_retriever.py`). No tokenizer.

- **4932 — Multi-vector / max-sim.** `src/tortoise_extended/expressions/multivector.py`
  (new); `tests/test_multivector.py` (new); `docs/api/vector-field.md`,
  `docs/architecture/design-decisions.md`, `CHANGELOG.md`.
  - Recipe (docs): one row per token vector in a companion table (`chunk_id bigint`,
    `token_index smallint`, `embedding vector(N)` with an HNSW index per migration raw DDL).
  - Helper: `max_sim(query_vectors: Sequence[Sequence[float]], doc_vectors:
    Sequence[Sequence[float]]) -> float` — cosine per pair, max per query token, summed
    (pure Python, no numpy); no new field type, `VectorField` stays single-vector. Slices:
    (1) helper + tests; (2) recipe docs + `CHANGELOG.md`.

- **4933 — Edge vectors.** Gated helper in
  `src/tortoise_extended/expressions/graph_vector_search.py`; tests
  `tests/test_graph_integration.py` and `tests/test_graph_edge_queries.py`; docs
  `docs/api/models.md`, `docs/api/graph-vector-search.md`, `docs/api/graph-traversal.md`,
  `CHANGELOG.md`.
  - Recipe (docs): an `Edge` subclass declares `embedding = VectorField(dimensions=N)`;
    `Edge` stays not soft-delete-capable by default.
  - Helper (opt-in): `edge_vector_scores(edge_model, *, node_id, query_embedding,
    field="embedding", limit=10, namespace=None, using_db=None)` annotating the pgvector
    distance on edge columns in one parameterized query; `GraphError` when the edge model
    declares no matching `VectorField`; existing traversal/graph-vector SQL byte-identical.
  - Slices: (1) helper + tests; (2) docs + `CHANGELOG.md`.

- **4934 — Bounded diffusion.** `src/tortoise_extended/expressions/diffusion.py` (new);
  `tests/test_diffusion.py` (new); `docs/api/graph-traversal.md`,
  `docs/api/pathfinding.md`, `docs/architecture/design-decisions.md`, `CHANGELOG.md`.
  - `async def diffuse_scores(node_model, edge_model, *, seeds: Mapping[UUID, float],
    iterations: int = 5, damping: float = 0.85, namespace: str | None = None,
    using_db=None) -> dict[UUID, float]` — fixed-iteration propagation built with
    `RecursiveCTE` (iteration counter in the recursive term, no convergence loop);
    parameterized seeds; soft-delete/namespace predicates through the shipped helpers
    (byte-identical SQL for models without the columns); edge `weight` when present else
    `1.0`; `GraphTraversalError` on `iterations < 1`, `damping` outside `[0, 1]` or empty
    seeds. Documentation carries the raw-SQL pattern beside the helper; community detection
    stays parked (§I.4-10). Slices: (1) helper + tests; (2) docs + `CHANGELOG.md`.

- **4935 — Opclass cross-check.** `src/tortoise_extended/indexes/_opclass.py` (new),
  `src/tortoise_extended/indexes/hnsw_index.py`, `tests/test_hnsw_index.py`;
  second slice `docs/api/indexes.md`, `CHANGELOG.md`.
  - Mapping: `vector_*` ↔ `VectorField` (`vector_type="vector"`); `halfvec_*` ↔
    `VectorField(vector_type="halfvec")` (the field ships a halfvec column type, so the
    family is matched from its `vector_type`); `sparsevec_*` ↔ `SparseVectorField`; `bit_*`
    ↔ `BitVectorField`. (Corrected 2026-12-24 while implementing: the note above originally
    read "`halfvec_*` has no shipped field"; `VectorField.vector_type` accepts `"halfvec"`
    and `tests/test_pg_integration.py` already declares a halfvec `VectorField` with
    `halfvec_cosine_ops`.)
  - Hook point: `HNSWIndex.get_sql` / `IVFFlatIndex.get_sql` after
    `resolve_expressions(model)`, so only real model fields are cross-checked; raw
    expression indexes (no field object) are skipped; each field in a mixed-type index is
    validated against its own field class. Mismatch raises `IndexDefinitionError` naming the
    field, field class, `dist_metric` and the allowed metrics; valid combinations unchanged;
    no write-time field check changes.
  - Slices: (1) `indexes/_opclass.py` + `indexes/hnsw_index.py` + `tests/test_hnsw_index.py`;
    (2) `docs/api/indexes.md` + `CHANGELOG.md`.

### AF.3 Verification and follow-up gating

- Docs-only rows (4920–4922, 4924, 4928, 4929, 4936–4938) and the status-alignment edits are
  complete on inspection; no `.py` changed, so no CLI gate applies beyond the docs link/anchor
  checks noted above.
- **Build round 2026-12-24 (ready recorded for rows 4959–4968):** build rows 4959–4961
  (TenantMixin; document/chunk primitives; consistency helpers) and 4963–4968 (guards,
  observability, multivector, edge vectors, diffusion, opclass cross-check) landed with tests
  and docs in the 0.7.0 release. Row 4962 (content-hash invalidation helpers) is **not
  built** — its slices remain pending a fresh explicit ready; `docs/guides/caching.md` keeps
  the "designed, gated" section and CHANGELOG does not claim it.
- Test files over the 600-line rule were split without changing assertions or counts:
  `tests/test_document_consistency.py` (+ `test_document_consistency_live.py`,
  `_document_consistency_cases.py`; 47 tests) and `tests/test_diffusion.py`
  (+ `test_diffusion_live.py`, `_diffusion_cases.py`; 54 tests).
- The earlier gated design rows (4923, 4925–4935) are superseded by their build rows; nothing
  further is dispatchable without a fresh ready (rule 8).

## AG. 0.7.1 review fixes, future-guide retirement and release (2026-12-24)

### AG.1 Code-review fixes — rows 5005–5011 (source: Track 1 review row 4976)

- **5005 / 5006 (`expressions/diffusion.py`):** edge endpoint columns resolve through
  `_meta.fields_db_projection` (`_edge_endpoint_columns`, `GraphTraversalError` when an
  endpoint is unprojectable); `diffuse_scores(..., *, node_key: str | None = None)`
  forwards to `node_key_column` and rejects a resolved non-UUID node key via
  `GraphTraversalError` when the edge model has non-UUID endpoints, while the node-key
  helper keeps its UUID-endpoint message. The recursive CTE addresses its own projected
  key as `d.id` (alias), not the underlying column — caught by the live `node_key="uid"`
  test and fixed before commit. Docs: `docs/api/graph-traversal.md`,
  `docs/guides/llm-reference.md`.
- **5007 (`observability.py`):** `recall_at_k` rejects non-`int` and `bool` `k` with
  `FieldDefinitionError` (`type(k) is not int or k < 1`). Docs: `docs/guides/performance.md`.
- **5008 (`models/document.py`):** `reparent_chunks` filters `pk__in` (`pk` alias) so a
  `ChunkMixin` model with a non-`id` primary key works. Docs: `docs/api/models.md`,
  `docs/architecture/design-decisions.md`.
- **5009 / 5010 (`fields/vector.py`):** constructor validates `vector_type`
  (`"vector"` / `"halfvec"`) and `dimensions` (`None` or int `>= 1`) with `ValueError`;
  `_decode_binary` returns `[]` for `b""` and raises `VectorFieldError` for 1–3-byte
  buffers (shorter than the 4-byte header). Docs: `docs/api/vector-field.md`.
- **5011 (`models/base.py`, `stubs/tortoise-stubs/models/__init__.pyi`):** `MetaInfo`
  stub declares `db_default_db_columns: tuple[str, ...]`; `_reorder_meta_fields` assigns
  `meta.db_default_db_columns` directly instead of `setattr`.
- Tests added for every fix in `tests/test_diffusion.py`, `tests/test_diffusion_live.py`,
  `tests/_diffusion_cases.py`, `tests/test_observability.py`,
  `tests/test_document_consistency_live.py`, `tests/_document_consistency_cases.py`,
  `tests/test_vector_field.py`, `tests/test_fields.py`.
- Gate (2026-12-24, after all fixes): `ruff format --check` clean, `ruff check` clean,
  `basedpyright` 0 errors / 0 warnings / 0 notes, `pytest tests/ -q` → **3714 passed,
  35 skipped** (1 `test_all.py` aggregator + 34 Redis AUTH-gated; live PG on
  `127.0.0.1:5434`).

### AG.2 Future-proofing guide retired (user request 2026-12-24)

- `TORTOISE_EXTENDED_FUTURE.md` removed. Its last open §2 rows were checked before
  removal and needed no new code or TODOs:
  - `pg_stat_statements` — docs-only recipe already shipped in `docs/guides/performance.md`
    (row 4857); absent from `lifecycle.EXTENSIONS` and Docker init; `$n` normalization /
    bound values not shown noted; also referenced in `docs/api/pgcrypto.md` and
    `docs/guides/tenant-security.md`.
  - `pg_search` / ParadeDB (BM25) — optional only, never integrated, never in
    `lifecycle.EXTENSIONS` or Docker init; `BaseBM25RankerAdapter` protocol surface and
    `docs/guides/adapters.md` note already shipped (row 4859; adapter-protocol table row
    `BaseBM25RankerAdapter` in `src/tortoise_extended/adapters.py`).
- References rewired: `README.md`, `docs/README.md`, `docs/api/indexes.md` (watch-list
  paragraph now self-contained), `docs/guides/adapters.md` (points at
  `../api/indexes.md#other-vector-index-extensions-optional-not-integrated`), and the
  historical CHANGELOG entries reworded without the dead path. `plan.md` references are
  retained as project history.

### AG.3 Release 0.7.1

- Cut `CHANGELOG.md` `[Unreleased]` into `## [0.7.1] - 2026-12-24`; version bump in
  `pyproject.toml` + `uv.lock`; install pins `@v0.7.0` → `@v0.7.1` in `README.md`,
  `docs/getting-started/installation.md`, `docs/api/cache.md`, `docs/guides/caching.md`,
  `docs/guides/migration.md`; annotated tag `v0.7.1`; branch and tag pushed.
- Row 4962 (content-hash invalidation helpers) stays `pending` / designed-and-gated.
