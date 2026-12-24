# Tenant Security & Row Level Security (RLS)

Optional, database-enforced multi-tenant isolation recipe for PostgreSQL. The RLS and
partitioning parts are a **manual pattern**; the library ships only an opt-in `TenantMixin` +
`for_tenant()` **query helper** (`tortoise_extended.models.TenantMixin`) — no tenant middleware,
no automatic tenant filter, no RLS policy or partition generation. See
[Limits and deferred helpers](#limits-and-deferred-helpers) and the
[API reference → TenantMixin](../api/models.md#tenantmixin--explicit-tenant-scoped-reads).

> **Threat model:** application-level `WHERE tenant_id = ...` / `namespace = ...` clauses are
> easy to miss in one query path. Row Level Security (RLS) puts the predicate in PostgreSQL so
> every statement issued by the application role — including raw `GraphTraversal` /
> `pathfinding` / `GraphVectorSearch` / `HybridSearch` SQL — sees only the current tenant's rows.
> RLS is **also** not a substitute for correct queries: constrain the table, then keep the
> application filters for clarity and index efficiency.

## Enabling RLS on pooled tables

Use a dedicated **application role** that is neither the table owner nor `BYPASSRLS` /
superuser (owners and superusers bypass policies unless `FORCE ROW LEVEL SECURITY` is set):

```sql
-- Schema role owns the tables and runs migrations; the app connects as app_role.
CREATE ROLE app_role LOGIN PASSWORD '...';
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO app_role;

-- Every pooled table carrying tenant rows gets RLS enabled AND forced.
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
ALTER TABLE documents_edges ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents_edges FORCE ROW LEVEL SECURITY;

-- Policies cover reads (USING) and writes (WITH CHECK) for the same tenant key.
-- nullif(..., '') turns an unset/reset custom GUC into NULL, so the policy
-- matches no rows and rejects inserts instead of failing open.
CREATE POLICY documents_tenant_isolation ON documents
    USING (tenant_id = nullif(current_setting('app.current_tenant', true), ''))
    WITH CHECK (tenant_id = nullif(current_setting('app.current_tenant', true), ''));

CREATE POLICY documents_edges_tenant_isolation ON documents_edges
    USING (namespace = nullif(current_setting('app.current_tenant', true), ''))
    WITH CHECK (namespace = nullif(current_setting('app.current_tenant', true), ''));
```

- **Every pooled table** needs a policy — tenant tables, join/edge tables, queues outbox,
  and any cache-backing table stored in PostgreSQL. A table without a policy is either
  unprotected (no RLS) or empty for the app role (RLS with no matching policy).
- `USING` controls which rows `SELECT` / `UPDATE` / `DELETE` can see; `WITH CHECK` controls
  rows `INSERT` / `UPDATE` may write. **Write both** on every table.
- The key does not have to be named `tenant_id`: graph models already carry a `namespace`
  column (`NodeMixin`, `Edge`, `UnifiedNode`), so key the policy on `namespace` and store
  the tenant id there (or add a dedicated `tenant_id` column). Index the policy column.
- `FORCE ROW LEVEL SECURITY` also subjects the table owner to policies; keep a separate
  migration role (or temporarily `ALTER TABLE ... NO FORCE ROW LEVEL SECURITY` around
  schema changes — prefer migrations under the owner role).

## Setting `app.current_tenant`

The tenant GUC must be set on the **same connection and transaction** as the query. Use
`set_config(..., true)` (transaction-local, the parameterised `SET LOCAL`) inside
`in_transaction()`:

```python
from tortoise.transactions import in_transaction
from tortoise_extended.models import SoftDeleteModel


async def documents_for(tenant: str):
    async with in_transaction() as conn:
        # local = true -> reverts automatically at COMMIT/ROLLBACK; bound parameter,
        # never string-interpolated into the statement
        await conn.execute_query(
            "SELECT set_config('app.current_tenant', $1, true)", [tenant]
        )
        # Inside the same transaction Tortoise routes model queries to `conn`.
        return await Document.filter(kind="invoice").limit(20)
```

`SET LOCAL app.current_tenant = '...'` is the SQL-literal equivalent; prefer
`set_config(..., $1, true)` so the tenant id is a bound parameter (it also never lands in
statement logs as a literal).

### Pooled-connection caveats

Tortoise keeps a connection **pool** (`minsize` / `maxsize`); a connection is handed out per
transaction/query block and returned to the pool afterwards:

- **Do not use session-level `SET app.current_tenant = '...'`** (without `LOCAL`) in a pooled
  application. It sticks to the connection, and the next request that borrows that connection
  inherits the previous tenant's value — a cross-tenant leak. If you must use a session
  setting, reset it before the connection returns (`RESET app.current_tenant` / set to `''`)
  and still prefer transaction-local settings.
- `SET LOCAL` / `set_config(..., true)` lasts only until the transaction ends — issuing it in
  one transaction and running the query in a **separate** transaction or a bare
  `connections.get("default")` call may land on a different pooled connection and see no
  tenant. Keep the set and the queries inside one `async with in_transaction():` block (or
  use `async with in_transaction() as conn:` and run raw statements on `conn`).
- If an unset GUC leaves the policy predicate `NULL` (no rows) instead of raising, tests fail
  closed. Verify with a quick `SELECT current_setting('app.current_tenant', true)` inside the
  transaction while testing the setup.

## Tenant-scoped indexes and partitioning

RLS filters rows; it does not choose an access path. Keep the tenant key as the **leading
column** of the indexes tenant-scoped queries use, and let the query shape decide the rest:

- **Composite btree** — tenant key first, then the columns the query filters or orders by:
  `(tenant_id, kind)`, `(tenant_id, namespace, depth)` for tree reads, `(tenant_id, created_at
  DESC)` for listings. Declare these in `Meta.indexes` like any other index — Tortoise does
  not inherit `Meta.indexes` from abstract bases, so redeclare them on the concrete model.
- **Partial index** — when a predicate matches a small slice (one status, `deleted_at IS
  NULL`), add a partial index with raw DDL (upstream `PartialIndex` only renders equality
  conditions and cannot express `IS NULL` — see
  [Indexes → Partial and expression indexes](../api/indexes.md#partial-and-expression-indexes-upstream)):

  ```sql
  CREATE INDEX CONCURRENTLY ix_documents_tenant_live
  ON documents (tenant_id, kind) WHERE deleted_at IS NULL;

  CREATE INDEX CONCURRENTLY ix_documents_tenant_invoice
  ON documents (tenant_id, created_at DESC) WHERE kind = 'invoice';
  ```

  A partial index is used only when the query's own `WHERE` contains a predicate the planner
  can prove implies the index predicate. A policy written with
  `nullif(current_setting('app.current_tenant', true), '')` is not a literal, so under RLS
  rely on the composite index that starts with the tenant key; partial indexes fit queries
  that repeat the literal themselves (dedicated tables or partitions). Check the plan with
  `EXPLAIN (ANALYZE, BUFFERS)`.
- **Approximate vector indexes (HNSW / IVFFlat)** — pgvector documents that sharing an
  approximate index between tenants lets one tenant's vectors affect recall (and speed) for
  another. For strict separation use partitioning or separate tables (pgvector's multitenancy
  advice); for a small fixed set of tenants a partial ANN index on a literal tenant key is
  possible in raw DDL (`CREATE INDEX ... USING hnsw (embedding vector_cosine_ops) WHERE
  tenant_id = 'acme'`); for many tenants or selective filters see
  [Indexes → Filtered vector search (iterative scans)](../api/indexes.md#filtered-vector-search-iterative-scans)
  and [Soft-deleted rows and recall](../api/indexes.md#soft-deleted-rows-and-recall).

### Shared pooled table vs. list partitioning

| Layout | When it fits | Trade-offs |
|---|---|---|
| **Shared pooled table + RLS** (this guide's recipe) | Many tenants, modest per-tenant row counts, one schema and one ANN index to maintain | The ANN index is shared by all tenants (recall/speed coupling above); index size grows with total rows; RLS is the only isolation boundary |
| **`PARTITION BY LIST (tenant_id)`** | A modest number of large tenants, tenant isolation or per-tenant `DROP`/archive matters | The partition key must appear in primary keys / unique constraints; each tenant needs a partition (or a default partition); DDL/migrations per partition; queries that omit the tenant key touch every partition |
| **`PARTITION BY HASH (tenant_id)`** | Very many tenants, even distribution wanted | Coarser isolation — one partition still holds several tenants; same partition-key-in-unique-key rule |

```sql
CREATE TABLE documents (
    id bigint GENERATED BY DEFAULT AS IDENTITY,
    tenant_id text NOT NULL,
    kind text NOT NULL,
    title text NOT NULL,
    body text,
    embedding vector(1536),
    deleted_at timestamptz,
    PRIMARY KEY (tenant_id, id)          -- partition key must be part of the unique key
) PARTITION BY LIST (tenant_id);

CREATE TABLE documents_tenant_acme PARTITION OF documents FOR VALUES IN ('acme');
CREATE TABLE documents_tenant_globex PARTITION OF documents FOR VALUES IN ('globex');

-- RLS stays enabled on the partitioned parent; its policies apply across the partitions.
ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
CREATE POLICY documents_tenant_isolation ON documents
    USING (tenant_id = nullif(current_setting('app.current_tenant', true), ''))
    WITH CHECK (tenant_id = nullif(current_setting('app.current_tenant', true), ''));
```

- Partitioning is **guidance only**: tortoise-extended creates no partitions, no partition
  maintenance jobs and no tenant columns — your migrations own the schema. Do not rely on the
  policy predicate for partition pruning: include the tenant equality explicitly in queries so
  the planner can prune (`WHERE tenant_id = $1` beside the policy).
- Key columns on whatever carries the tenant — `namespace` on graph models is the usual
  choice (its `CharField(100)` already defaults to `"default"` and is indexed); a dedicated
  `tenant_id` column is a convention, not a requirement.
- Neither layout nor composite indexes are created automatically: the RLS recipe, the table
  DDL and the index DDL above are applied by your migrations.

## Interaction with tortoise-extended helpers

- **Soft delete:** `SoftDeleteModel` / `SoftDeleteQuerySet` add `deleted_at IS NULL` to default
  queries. RLS predicates are evaluated by PostgreSQL **in addition** to that filter — a
  soft-deleted row of another tenant stays invisible even through `with_deleted()` /
  `only_deleted()`. A partial index for the soft-delete predicate needs raw DDL (upstream
  `PartialIndex` cannot express `IS NULL`); see
  [Indexes → Soft-delete partial index](../api/indexes.md#soft-delete-partial-index-where-deleted_at-is-null).
- **Graph namespace:** `NodeMixin`, `Edge` and `UnifiedNode` declare a `namespace` column.
  `Graph(namespace=...)` validates the passed seed nodes and writes `namespace` to edges;
  `GraphTraversal`, `pathfinding` (`shortest_path` / `all_paths` / `find_cycles`),
  `GraphVectorSearch`, `HybridSearch` and `HybridRetriever` also accept an optional
  `namespace=` keyword, which adds a parameterized namespace predicate whenever the relevant
  model projects a `namespace` column (models without one keep their SQL unchanged). RLS on
  `namespace` (or `tenant_id`) remains the database-level backstop for queries that omit the
  keyword.
- **Vector and trigger-maintained columns:** `VectorField` columns are ordinary table
  columns and participate in RLS like any other — the policy does not need to mention the
  embedding. Filtered/indexed search still works under RLS, but the planner applies the
  policy predicate to every index scan; keep the tenant key indexed and in composite indexes
  with the columns you filter on (e.g. `(tenant_id, namespace, depth)` for tree reads).
- **pgcrypto / `PGPEncryptedField`:** RLS controls **row** visibility, not **column**
  confidentiality. `PGPEncryptedField` is a `bytea` column holding application-produced
  ciphertext and is deliberately **not indexable** — derive a blind index for equality
  lookups if needed. Keys are application-owned: never store keys in tables, policies or
  model definitions; resolve them from the environment/secret manager and, when they must be
  used in SQL, pass them as expressions (see
  [pgcrypto → Security Notes](../api/pgcrypto.md#security-notes)). pgcrypto keys and RLS
  tenant ids are independent secrets — rotating one does not require rotating the other.
- **Caching:** cached values (Redis) are **outside** PostgreSQL and therefore outside RLS.
  Cache keys must already be tenant-scoped if you cache tenant rows (e.g. include the
  tenant id in the key) — the cache will not re-apply the policy on a hit.

## Limits and deferred helpers

- **No automatic enforcement ships today.** Nothing in tortoise-extended enables RLS, sets
  `app.current_tenant`, or guarantees every query carries a tenant predicate; the recipe
  above is applied by your migrations and request code.
- **Traversal namespace filtering is opt-in.** `Graph` checks the facade namespace for
  passed nodes, and the CTE builders (`GraphTraversal`, `pathfinding`, `GraphVectorSearch`,
  `HybridSearch`, `HybridRetriever`) filter on a `namespace` column only when the caller
  passes `namespace=` and the model declares one; omitting it keeps the historical
  table-wide query. Database RLS is the reliable backstop for any query that omits it (see
  [Design Decisions → Future Considerations](../architecture/design-decisions.md#potential-enhancements)).
- **`TenantMixin` + `for_tenant()` is explicit only (shipped 2026-12-24):**
  `tortoise_extended.models.TenantMixin` is a plain field-only mixin declaring no fields; the
  concrete model sets `tenant_key` to its tenant column and calls
  `Model.for_tenant(value)` to get a lazy filtered queryset (see
  [API reference → TenantMixin](../api/models.md#tenantmixin--explicit-tenant-scoped-reads)).
  It never filters implicitly, overrides no `save()`/`delete()`, and sets no GUC, RLS policy
  or partition DDL — this guide makes **no** automatic tenant-filtering promise and nothing in
  tortoise-extended sets policies, partitions or GUC values for you. (Decision:
  `plan.md` §AF row 4923 / OD-8.)
- **`pg_stat_statements` / logs:** RLS predicate values are statement parameters; verify
  your PostgreSQL logging configuration does not log bound literals if tenant ids are
  sensitive (see [Performance Tuning](../guides/performance.md#statement-statistics-with-pg_stat_statements-opt-in-not-installed)).

## Related

- [Graph (Node / Edge / Hierarchy)](../api/graph.md) — `namespace` fields and `Graph` scoping
- [pgcrypto](../api/pgcrypto.md) — application-owned keys and `PGPEncryptedField`
- [Design Decisions → Future Considerations](../architecture/design-decisions.md#potential-enhancements)
  — multi-tenancy outlook
- [Performance Tuning](../guides/performance.md#graph-traversal-optimization) — index matrix
  including tenant/namespace keys
