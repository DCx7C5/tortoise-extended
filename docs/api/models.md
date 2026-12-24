# Model Bases

Reusable abstract model primitives: a `BigInt` primary-key base, a timestamp
mixin, bi-temporal memory and provenance fields ([Memory](memory.md)), soft delete, graph
node/edge/hierarchy bases, model-level Redis caching, field-level Redis
caching, and a TimescaleDB time-series base. All are opt-in — nothing is
forced on a model that doesn't need it.

## Imports

```python
from tortoise_extended.models import (
    CacheableModel,
    CachedFieldsMixin,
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
```

## Choosing a Base

| Need | Use | Notes |
|------|-----|-------|
| No extra columns, Tortoise default | plain `tortoise.models.Model` | auto `IntField` pk |
| 64-bit JOIN-fast primary key | `Model` | root abstract base (BigInt pk); every extended base inherits it |
| `created_at` / `updated_at` columns | `TimestampMixin` | field-only; may follow the identity base |
| Bi-temporal validity (`valid_from` / `valid_to` / `recorded_at`) | `TemporalMemoryMixin` | field-only; pair with `supersede()`, see [Memory](memory.md) |
| Provenance (`source` / `confidence` / `extraction_metadata`) | `ProvenanceMixin` | field-only; nullable, partial-tolerant, typed by `ExtractionMetadata`, see [Memory](memory.md) |
| Optimistic locking (`version` column) | `VersionMixin` | method-overriding — place first in the bases, see below |
| Soft delete (`deleted_at`, auto-filtered) | `SoftDeleteModel` | pairs with `SoftDeleteQuerySet` |
| Soft-deleted graph nodes (whole subtree) | `SoftDeleteNode` | `SoftDeleteModel` + `NodeMixin`, paired as `(SoftDeleteNode, Node)`, see below |
| Cross-table / external refs | `UnifiedIdModel` | BigInt pk + UUID7 `uid`, see below |
| Polymorphic ref to one saved model | `PolymorphicRefMixin` | field-only mixin (`ref_type` + `ref_uid`) with `set_ref` / `get_ref`, see below |
| Graph nodes / edges | `Node` / `Edge` | `Node` UUID7 pk, `Edge` UUID4 pk, see [Graph](graph.md) and endpoint rules below |
| BigInt-keyed graph nodes | `UnifiedNode` | `NodeMixin` + UUID7 `uid`, integer `parent_id`, see below |
| ltree trees | `HierarchyModel` | see [Graph](graph.md) |
| Redis row caching | `CacheableModel` | see [Cache](cache.md) |
| Field-level Redis cache (`CachedField` / `RedisPrimaryField`) | `CachedFieldsMixin` | mix in **outermost**, see below and [Caching](../guides/caching.md) |
| Time-series tables | `SampleModel` | `TimeSeriesModel` is the time-series subclass of `SampleModel`, see [Time-Series Models](time-series.md) |
| Django-style email/password auth | `UserModel` | argon2id, extends `Model`; pair with `TimestampMixin` |

> **Root `Model` and base order.** The extended `Model` is the abstract root of
> the hierarchy: `UserModel`, `SoftDeleteModel`, `CacheableModel`,
> `HierarchyModel`, `UnifiedIdModel`, `SampleModel` and `TimeSeriesModel` all
> inherit its `BigInt` `id`. `Node` overrides the primary key with `UUID7Field`;
> `Edge` overrides it with `UUIDField(default=uuid4)`; `UnifiedNode`
> (`UnifiedNode(NodeMixin, UnifiedIdModel)`) keeps `BigInt` `id` + UUID7 `uid`.
> A plain `tortoise.models.Model` still gives Tortoise's default `IntField` pk.
>
> **Never list root `Model` alongside a base that already inherits it** — e.g.
> `(Model, SoftDeleteModel)` raises an MRO `TypeError`; write
> `class X(SoftDeleteModel)`. All model primitives are imported from
> `tortoise_extended.models`, never from the package root.
>
> **Plain mixins — order matters.** `NodeMixin`, `SampleMixin`,
> `CachedFieldsMixin` and `VersionMixin` are plain classes (no `_meta`, no pk)
> that override methods, so they go **first**, before the identity base:
> `class X(NodeMixin, Model)`, `class X(VersionMixin, Model)`,
> `class X(CachedFieldsMixin, CacheableModel)`. Field-only mixins
> (`TimestampMixin`, `TimestampEndMixin`, `PolymorphicRefMixin`,
> `TemporalMemoryMixin`, `ProvenanceMixin`) may follow the base:
> `class X(Model, TimestampMixin)`. Base order still decides method resolution and the
> grouping order of inherited fields — field order itself is pinned separately (see
> [Column Order](#column-order--pinned-on-root-model)).

## Column Order — pinned on root `Model`

Every model that inherits `tortoise_extended.models.Model` (abstract or concrete,
including the shipped bases) gets a deterministic field / column order applied by a
private `ModelMeta` metaclass:

1. the primary key (`_meta.pk_attr`) first, when present;
2. the class's own declared fields in class-body order;
3. inherited fields per declared base, left to right — a model base contributes its
   `_meta.fields_map` order, a plain mixin contributes Tortoise's collection order
   (reverse-MRO ancestor classes first, then the mixin's own fields).

Duplicate names keep their first position; any remaining fields are appended at the end.
Only metadata order is rewritten (`fields_map`, `fields_db_projection`,
`fields_db_projection_reverse`, `generated_db_fields`, `db_default_db_columns`); field
objects, `source_field` column names, indexes and query behaviour are unchanged. Plain
`tortoise.models.Model` models keep Tortoise's default order — there is no global patch.
Relation fields (`ForeignKeyField`, `ManyToManyField`, backward relations) are appended
later by Tortoise's app registry, after this static order.

```python
from tortoise import fields
from tortoise_extended.models import Model, TimestampEndMixin, TimestampMixin

class Account(Model, TimestampMixin):
    name = fields.CharField(max_length=64)
    age = fields.IntField(default=0)

# fields_map / CREATE TABLE order: id, name, age, created_at, updated_at

class Reversed(TimestampMixin, Model):
    name = fields.CharField(max_length=64)

# id, name, created_at, updated_at  — pk stays first regardless of base order

class Multi(Model, TimestampMixin, TimestampEndMixin):
    name = fields.CharField(max_length=64)

# id, name, created_at, updated_at, ended_at  — duplicate created_at kept once
```

Shipped base orders (concrete columns, before any subclass fields):

| Base | Field order |
|------|-------------|
| `Node` | `id`, `parent_id`, `name`, `depth`, `is_root`, `child_count`, `namespace`, `metadata_json`, `created_at`, `updated_at` |
| `Edge` | `id`, `source_id`, `target_id`, `edge_type`, `weight`, `properties`, `namespace`, `is_bidirectional`, `created_at`, `updated_at` |
| `UnifiedNode` | `id`, `parent_id`, `depth`, `is_root`, `child_count`, `namespace`, `metadata_json`, `uid` |
| `SoftDeleteNode` | `id`, `depth`, `is_root`, `child_count`, `namespace`, `metadata_json`, `deleted_at` |
| `SoftDeleteModel` | `id`, `deleted_at` |
| `UnifiedIdModel` | `id`, `uid` |
| `UserModel` | `id`, `email`, `password_hash`, `is_active`, `is_staff`, `is_superuser`, `last_login` |

A concrete subclass adds its own declared fields directly after the pk and before its
parent's inherited group — e.g. `class Category(Node): code = ...` starts
`id, code, parent_id, name, …`.

**Migrations / existing tables.** PostgreSQL keeps an existing table's column order —
`ALTER TABLE` does not reorder columns. Only newly created tables (`generate_schemas`,
fresh migrations), `describe()` and generated column lists (e.g. the `bulk_insert` COPY
column list) follow the pinned order.

---

## Model.bulk_insert — COPY ingestion (any model)

`bulk_insert(instances)` is installed on **every** model by the patch set
(site 7), so it is not tied to TimescaleDB streams. It writes rows with a single
asyncpg `COPY` statement — 3–10× faster than `bulk_create`, which renders one
multi-row `INSERT` per batch.

```python
from tortoise import fields
from tortoise.models import Model


class Reading(Model):
    id = fields.IntField(primary_key=True)
    sensor = fields.CharField(max_length=64)
    value = fields.FloatField()

    class Meta:
        table = "readings"


await Reading.bulk_insert(
    [Reading(id=i, sensor="a", value=0.5 * i) for i in range(1, 5)]
)
```

### Rules

| Rule | Why |
|------|-----|
| Explicit primary keys on every instance | `COPY` cannot use identity/serial defaults; a missing id would insert a row the ORM cannot address (`ValueError` before any connection is used) |
| No relation fields on the model | A `COPY` record is a flat column list: an FK, M2M or backward relation would be silently dropped. The call raises `ValueError` naming the fields and pointing at `bulk_create` |
| `db_default` columns: all instances defer, or all set a value | Mirrors `bulk_create`; mixed usage raises `OperationalError` because one statement cannot express both |
| Empty list returns `0` | No connection is acquired |

`source_field` mappings are honoured — the `COPY` targets the real column, so a
mapped field is never silently left at its default. `auto_now` / `auto_now_add`
columns are stamped through the field's `to_db_value`, exactly as `bulk_create`
does. Every instance is marked persisted after a successful `COPY`, so a later
`instance.save()` updates the row instead of inserting a duplicate.

Requires PostgreSQL (asyncpg backend). For stream tables the same method is also
available on `SampleMixin` / `SampleModel`, which delegates to this
implementation — see [Time-Series Models](time-series.md#ingestion--copy).

## Model

Root abstract base declaring `id = BigIntField(primary_key=True)`; every model
base in `tortoise_extended.models` inherits from it.

Tortoise auto-creates `id = IntField(primary_key=True)` when a model declares
no primary key; `Model` exists for models that want a 64-bit key instead
(JOIN-fast ints, large tables). Deliberately minimal — use
`UnifiedIdModel` when a cross-table/external `uid` is needed too, or `Node` /
`Edge` for their UUID primary keys.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | `BigIntField` | 64-bit auto-increment primary key |

### Usage

```python
from tortoise import fields
from tortoise_extended.models import Model


class Account(Model):
    name = fields.CharField(max_length=64)

    class Meta:
        table = "accounts"
```

---

## UnifiedIdModel

Abstract base extending `Model` with a time-ordered UUID7 `uid` column.
The BigInt `id` stays the internal FK target; `uid` is the globally unique
reference used when a key must point at "any table" (graph edges, polymorphic
refs, cache keys, public API identifiers) without shared-sequence coordination.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | `BigIntField` | 64-bit auto-increment primary key (inherited) |
| `uid` | `UUID7Field(unique=True)` | Time-ordered UUID7 for cross-table / external refs |

### Usage

```python
from tortoise import fields
from tortoise_extended.models import UnifiedIdModel


class Document(UnifiedIdModel):
    title = fields.CharField(max_length=200)

    class Meta:
        table = "documents"


doc = await Document.create(title="Design Doc")
doc.id   # int (internal FK target)
doc.uid  # UUID7 (cross-table reference)
```

> `uid` is opt-in: forcing it on every model adds a unique-index write per
> insert and introduces two-ID confusion on internal-only tables.

---

## PolymorphicRefMixin — polymorphic references to saved models

Plain, **field-only** mixin for a row that points at one saved model instance
across tables without a per-target FK table: `class Mention(Model,
PolymorphicRefMixin)`. It adds no methods overriding `save` / `delete`, so it
may follow the identity base (like `TimestampMixin`).

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `ref_type` | `CharField(max_length=64, null=True)` (`TEXT`-backed) | Target label `"{app}.{ModelName}"` |
| `ref_uid` | `UUIDField(null=True, db_index=True)` | Target UUID identifier (declared `uid` when the target model has one, otherwise its UUID pk) |

### Methods and helpers

| Name | Description |
|------|-------------|
| `set_ref(target)` | Set both columns from `target`'s label and identifier (`uid` when the resolved model declares one, else UUID pk); `target=None` clears both columns. Raises `PolymorphicRefError` for a non-UUID pk, an unpersisted target (`_saved_in_db` is not `True` — incl. auto-UUID7 `Node` / `UnifiedNode` instances never saved), or a `None` identifier. The caller still calls `save()` to persist the columns. |
| `await get_ref()` | Return `None` when either column is `NULL`; otherwise resolve the model from `ref_type` and fetch by `uid` when it declares one (else by `pk`); a missing row returns `None`. |
| `ref_label(model)` | `f"{model._meta.app}.{model.__name__}"`; raises `PolymorphicRefError` when `_meta.app` is unset or empty. |
| `resolve_ref_model(ref_type)` | Split one `"app.Model"` pair (both parts non-empty); guard `Tortoise.apps is None` and look up `Tortoise.apps[app][Model]`. Malformed, uninitialized, unknown app or unknown model raises `PolymorphicRefError`. |

`models/polymorphic.py` imports no graph model module (no cycles).

```python
from tortoise import fields
from tortoise_extended.models import Model, Node, PolymorphicRefMixin


class Note(Model, PolymorphicRefMixin):
    body = fields.TextField()

    class Meta:
        table = "notes"


target = await Node.create(name="anchor")
note = Note(body="see anchor")
note.set_ref(target)     # ref_type="app.Node", ref_uid=target.pk
await note.save()
assert await note.get_ref() is not None
```

### Linking graph nodes and storage — both patterns

| Pattern | Shape | When |
|---------|-------|------|
| Node wrapper + FK | One node row per referencable entity, and ordinary FK columns (or an `Edge`) on the referring rows | The referencing table is relational, and you want FK integrity and joins |
| Polymorphic refs on nodes | `ref_type` / `ref_uid` columns via `PolymorphicRefMixin` on the referencing row, pointing at a saved `Node` (UUID7 pk), a `UnifiedNode.uid`, or a `UnifiedIdModel.uid` | One row must point at one of several model types without a per-target table |

---

## Graph endpoint rules and orphan cleanup

`Edge`'s default `source_id` / `target_id` columns are `UUIDField`s and store
a UUID identifier (a `Node` UUID7 pk, a `SoftDeleteNode` subclass stacked with
`Node`, or a `UnifiedIdModel` / `UnifiedNode` `uid`). There is no foreign key
and no `ON DELETE` cascade: deleting a node leaves its edges in place (the
documented orphan policy). Clean them up explicitly with
`Edge.for_node(node_id, ...)` (a QuerySet) or `await Edge.delete_for_node(...)`
and `await node.delete_edges(...)` — see [Graph](graph.md#edge).

**Endpoint resolution rule (scoped to UUID-endpoint edge models):**

- Only when **both** configured endpoint fields (`source_id` / `target_id` by
  default) derive from `tortoise.fields.UUIDField` does the node helper
  validate UUID identifiers: it selects `"uid"` when the node model declares a
  `uid` field, otherwise the primary key, and requires the value to be a
  `UUID` (`GraphError` naming the model otherwise).
- Mixed-endpoint models (one UUID, one non-UUID) and integer-keyed duck-typed
  edge models (e.g. `HybridEdge` with `BigInt` endpoints) keep the
  pk-type-agnostic contract: endpoints are the node's `pk` unchanged.
- The node must be persisted (`_saved_in_db is True`), else `GraphError`
  (`unpersisted`): an unsaved `Node` already has a non-`None` UUID7 pk.
- **Asymmetry:** `NodeMixin` edge sugar (`connect` / `disconnect` /
  `neighbours` / `delete_edges`) **auto-selects** `uid` when the node model
  declares one, while `GraphTraversal`, pathfinding, `GraphVectorSearch` and
  `Graph` join on the primary key by default and require an explicit
  `node_key="uid"` (e.g. on a `UnifiedNode` model). Bare `SoftDeleteNode` has
  a `BigInt` pk — stack `(SoftDeleteNode, Node)` for UUID7 identity.
- **Edge vectors:** an `Edge` subclass may declare a `VectorField` (e.g.
  `embedding = VectorField(dimensions=1536)`) to store an embedding on the
  edge itself; `Edge` remains not soft-delete-capable by default. Score the
  edges incident to a node in one query with
  [`edge_vector_scores`](graph-vector-search.md#edge-vectors)
  (`from tortoise_extended.expressions.graph_vector_search import edge_vector_scores`) —
  it returns `[(edge_pk, cosine_distance), ...]` ordered closest-first, with
  `GraphError` when the edge model lacks the vector field or the
  `source_id` / `target_id` endpoint columns.

---

## TimestampMixin

Adds timezone-aware `created_at` / `updated_at` columns. Tortoise documents
`auto_now_add`/`auto_now` but ships no ready-made mixin — this is the
canonical one. Stackable with any abstract base.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `created_at` | `DatetimeField(auto_now_add=True, use_tz=True)` | Set on first insert |
| `updated_at` | `DatetimeField(auto_now=True, use_tz=True)` | Set on every save/update |

### Usage

```python
from tortoise import fields
from tortoise_extended.models import Model, TimestampMixin


class Account(Model, TimestampMixin):
    name = fields.CharField(max_length=64)

    class Meta:
        table = "accounts"
```

> **Base order:** method-overriding mixins (`NodeMixin`, `SampleMixin`,
> `CachedFieldsMixin`, `VersionMixin`) go **first**, then the identity base;
> field-only mixins (`TimestampMixin`, `TimestampEndMixin`,
> `PolymorphicRefMixin`, `TemporalMemoryMixin`, `ProvenanceMixin`) may go
> **after** the base —
> `class Account(Model, TimestampMixin)` is correct. Never list root `Model`
> alongside a base that already inherits it.

---

## TemporalMemoryMixin — bi-temporal validity

Field-only mixin adding timezone-aware `valid_from`, `valid_to` and
`recorded_at` columns plus the `supersede()` retirement helper (stamps
`valid_to`/`recorded_at` with `update_fields`, never hard DELETE, composes
with soft delete). Because it is field-only it follows the identity base:
`class Fact(Model, TemporalMemoryMixin)`. Full API and behaviour —
[Memory Primitives](memory.md).

---

## ProvenanceMixin — fact provenance

Field-only mixin adding nullable `source` (`CharField(255)`), `confidence`
(`FloatField`, `0.0`–`1.0` caller contract, no database check constraint) and
`extraction_metadata` (`JSONField`, default `{}`, shape typed by
`ExtractionMetadata`) columns. All three columns are partial-tolerant — each
accepts `NULL`. Because it is field-only it follows the identity base:
`class Fact(Model, ProvenanceMixin)`. Full API and behaviour —
[Memory Primitives](memory.md#provenancemixin).

---

## VersionMixin — optimistic locking

`VersionMixin` adds a `version` column (`BigIntField`, default `0`) and a
`save()` that refuses to overwrite a newer row:

```python
from tortoise_extended.models import Model, TimestampMixin, VersionMixin

class Document(VersionMixin, Model, TimestampMixin):
    title = fields.CharField(max_length=200)

    class Meta:
        table = "documents"

doc = await Document.get(pk=1)       # version 0
doc.title = "Draft"
await doc.save()                     # UPDATE … WHERE id = 1 AND version = 0
                                     # SET …, version = version + 1

first = await Document.get(pk=1)     # someone else loaded the same row
doc.title = "Mine"
await doc.save()                     # still holds version 0 -> conflict
first.title = "Theirs"
await first.save()                   # version 1 -> 2, succeeds
await doc.save()                     # VersionMismatchError
```

What the guarded `save()` does:

- **Inserts are untouched.** `force_create`, an instance with no `pk` yet, or
  an unsaved instance saved without `update_fields` delegate to the next
  `save` in the MRO, so defaults, generated keys, `auto_now_add` and other
  mixins' hooks behave as upstream. `update_fields=[]` is treated as `None` —
  a full save — matching upstream's `if self._saved_in_db or update_fields`.
- **An instance that was never loaded is refused.** `Doc(id=5, title="x")`
  with `update_fields` set carries no version to check (`_saved_in_db` is
  `False`), so `save()` raises `IncompleteInstanceError` instead of running
  the guarded `UPDATE` against a row it never read. This deliberately diverges
  from upstream `Model.save()`, which updates in that shape: reload the row,
  or pass `force_update=True` if you really mean to write it unguarded.
- **Updates are one statement**: `UPDATE <table> SET …, version = version + 1
  WHERE <pk> = $1 AND version = $2`, built through the queryset API — no raw
  SQL. `version` is bumped in the database with `F("version") + 1`, so two
  writers cannot both read `0` and both write `1`.
- **`auto_now` fields are stamped explicitly.** The queryset executor converts
  values without an instance, so `auto_now` would never fire — the same reason
  it does not fire through `QuerySet.update()`. The mixin writes the timestamp
  itself and mirrors it onto the instance. The stamp is an **aware** instant in
  both modes: tortoise's `to_db_value` only adds a timezone when `use_tz` is on
  and the value is naive — it never strips one — so an aware value stores the
  right instant under `use_tz=False` too, and the instance receives the field's
  own conversion (naive there, aware under `use_tz=True`). Converting the stamp
  to naive before the write would be a bug, not a fix: asyncpg encodes a naive
  datetime in the *host's* timezone, so a project whose `TIME_ZONE` differs from
  the host's offset would store an instant off by that offset.
- **`update_fields` narrows the payload**; `version` is always written. An
  empty iterable means "all fields". Naming an unknown field, a field without
  a database column (M2M / backward relation), the primary key or a generated
  column raises `OperationalError` before any query or `pre_save` listener
  runs.
- **On conflict** nothing is written — in the database or in memory, the
  `auto_now` stamps `_pre_save` applied included — and `VersionMismatchError`
  names the model, `pk`, expected version and the version now in the row, so
  the caller can reload and retry. Reloading is not cosmetic: the instance is
  exactly as it was before the call. A row that disappeared raises
  `IntegrityError` (upstream's message for a forced update of a missing
  object), with the same guarantee.
- **Partial instances** (`.only(...)`) must have `version` loaded *and* must
  pass `update_fields`; without a version there is nothing to guard, so
  `IncompleteInstanceError` is raised rather than an unguarded write.

**Not covered — deliberately.** `bulk_create`, `bulk_update` and
`QuerySet.update()` bypass model `save()` entirely: they do not check the
version and do not bump it. They are the bulk escape hatch; use
`instance.save()` for anything that must be race-safe, and treat the bulk
paths as last-write-wins.

The guard uses a plain `QuerySet` internally, so it also works on soft-delete
models: a soft-deleted row is still version-checked (the auto-filtering
`SoftDeleteQuerySet` is not involved and cannot hide the row from the guard).

**Transactions and stale instances.** `version` and `_saved_in_db` are updated
in memory when the guarded `UPDATE` succeeds, inside whatever transaction
`using_db` belongs to. A rollback therefore leaves the instance advertising a
version the committed row does not have, and the next `save()` raises a
spurious `VersionMismatchError`. The instance is only as current as the last
*committed* save: after a rollback — or after another writer touched the row —
call `refresh_from_db()` before saving again.

---

## TenantMixin — explicit tenant-scoped reads

`TenantMixin` is a plain mixin that declares no fields (`class Note(Model, TenantMixin)`) and adds one
explicit helper — `for_tenant()` — and **nothing else**: no fields, no `save()`/`delete()`
override, no default queryset filter, no GUC, RLS policy or partition DDL. Tenancy is
never implicit.

```python
from tortoise import fields
from tortoise_extended.models import Model, TenantMixin

class Note(Model, TenantMixin):
    tenant_key = "tenant_id"          # names an existing column on this model
    tenant_id = fields.CharField(max_length=64)
    body = fields.TextField()

    class Meta:
        table = "notes"

notes = await Note.for_tenant("acme").all()
```

- `tenant_key` (class attribute, `str | None = None`) names the model's tenant column; the
  concrete model declares the column itself and sets `tenant_key` to its name.
- `for_tenant(cls, tenant: str) -> QuerySet[Self]` returns the lazy
  `cls.filter(**{cls.tenant_key: tenant})` queryset — no query is executed and the caller
  chains `order_by()` / `limit()` / `all()` as usual.
- Raises `FieldDefinitionError` when `tenant_key` is unset, names no declared field of the
  model, or `tenant` is not a non-empty, non-whitespace string.
- Other reads (`.all()`, `.filter()`, traversal helpers) stay unscoped unless you filter
  explicitly — see the [Tenant security guide](../guides/tenant-security.md) for the index
  and partitioning recipes.

---

## Document/chunk layer — `DocumentMixin`, `ChunkMixin`, `BaseDocument`, `BaseChunk`

An opt-in two-layer layout for RAG/retrieval applications: a document row owns its full text
and metadata, and chunk rows hold the pieces. All four symbols are exported from
`tortoise_extended.models`:

| Symbol | Kind | Adds |
|---|---|---|
| `DocumentMixin` | plain field-only mixin | `title CharField(255)`, `content TextField(null=True)`, `content_hash CharField(64, null=True, db_index=True)`, `metadata_json JSONField(default=dict)` |
| `ChunkMixin` | plain field-only mixin | `document_id BigIntField(db_index=True)`, `ordinal IntField(default=0)`, `content TextField`, `content_hash CharField(64, null=True, db_index=True)`, `metadata_json JSONField(default=dict)` |
| `BaseDocument` | abstract base | root `Model` (`BigInt` pk) + `DocumentMixin` + `TimestampMixin` |
| `BaseChunk` | abstract base | root `Model` (`BigInt` pk) + `ChunkMixin` + `TimestampMixin` |

```python
from tortoise_extended.fields.vector import VectorField
from tortoise_extended.models import BaseChunk, BaseDocument

class Document(BaseDocument):
    class Meta:
        table = "documents"

class Chunk(BaseChunk):
    embedding = VectorField(dimensions=1536)   # your embedding column; no auto-embedding

    class Meta:
        table = "chunks"
        # Tortoise does not inherit Meta.indexes from abstract bases.
        indexes = (("document_id", "ordinal"),)
```

- **No cross-table FK:** `document_id` is a plain indexed `BigInt` pointer — add a foreign
  key in your own subclass if you want database-level referential integrity. Delete
  semantics are yours (chunks are not cascaded automatically).
- **No vector column, no auto-embedding, no blob store:** content lives in the columns;
  add `VectorField(dimensions=N)` (or any field) to your chunk subclass and generate
  embeddings in your own code. `content_hash` is a nullable 64-char column you fill yourself
  (see the [Caching guide → Content-change invalidation](../guides/caching.md#content-change-invalidation-designed-gated)
  for the digest helper pattern).
- **`metadata_json`** is a `JSONField` with a per-instance `{}` default; its keys are your
  application contract.
- **Field-only mixins** follow the identity base (`class Doc(Model, DocumentMixin)`) and
  impose no methods — no `save()`/`delete()` hooks.
- **`Meta.indexes` is not inherited** from abstract bases, so each concrete chunk subclass
  redeclares its own indexes.

### Consistency helpers (explicit — no hooks)

Two async helpers live beside the bases in `tortoise_extended.models.document` (import them
from that module — they are not re-exported from `tortoise_extended.models` or the package
root) and run only when called — no `save()`/`delete()` hook and no implicit cascade:

```python
from tortoise_extended.models.document import reparent_chunks, soft_delete_document

# Move chunks to another parent document (one parameterized UPDATE)
moved = await reparent_chunks(Chunk, document_id=target_doc.pk, chunk_ids=[1, 2, 3])

# Soft-delete a document and its chunks in one transaction (never a hard DELETE)
doc_rows, chunk_rows = await soft_delete_document(doc, chunk_model=Chunk)
```

| Helper | Signature | Behaviour |
|---|---|---|
| `reparent_chunks` | `(chunk_model, *, document_id: int, chunk_ids: Sequence[int], using_db=None) -> int` | One parameterized `UPDATE … SET document_id = $1 WHERE <pk> IN (…)` (`filter(pk__in=…)`, so any primary-key attribute name works) targeting the `ChunkMixin` `document_id` field; returns the number of rows updated. Empty `chunk_ids` returns `0` without SQL; the list is bounded at 10 000 ids per call (larger raises — never truncated or split). Soft-deleted chunks stay untouched and uncounted when the model is a `SoftDeleteModel` (its default live-only filter). `FieldDefinitionError` for a non-`ChunkMixin` model, non-int/bool `document_id`, non-int/bool ids, or an oversized list. |
| `soft_delete_document` | `(document: Model, *, chunk_model, using_db=None) -> tuple[int, int]` | Stamps `deleted_at = now` (timezone-aware UTC) on the document row and every chunk row whose resolved `document_id` equals `document.pk`, in one transaction (opened on the default connection when `using_db=None`, or on the given connection as-is). Returns `(document_rows_updated, chunk_rows_updated)`. Uses the shipped soft-delete column detection (`deleted_at`, or a renamed field mapped onto that column); the in-memory soft-delete attribute is set on `document` when its row changed. Never issues a `DELETE`. Already soft-deleted rows are not re-stamped when the model applies its live-only filter. `FieldDefinitionError` for an unsaved document (`pk is None`), a non-int/bool `pk`, either model lacking a `deleted_at` column, or the chunk model lacking a `document_id` column. |

---

## CachedFieldsMixin — field-level cache lifecycle

Supplies the `save()` / `delete()` hooks for models that declare
`CachedField` or `RedisPrimaryField` columns. The fields themselves and the
codec are documented in [Fields](fields.md); the semantics, failure matrix and
bypass paths are in the [Caching guide](../guides/caching.md). This section
covers only what the mixin adds to the model.

**Order matters — mix it in outermost.** `CachedFieldsMixin` must come first in
the bases, before `VersionMixin` and before `CacheableModel`:

```python
class Doc(CachedFieldsMixin, VersionMixin, Model):
    ...
```

`VersionMixin.save()` overrides `Model.save()` without chaining into a mixin
that sits *inside* it, so an inner `CachedFieldsMixin` would never run its
hooks. Put an outer one and the guarded `UPDATE` executes through
`super().save()` and the cache keys are refreshed after it returns.

What the hooks do:

| Situation | Behaviour |
|---|---|
| Full `save()` | every loaded cache field is re-encoded and written |
| `save(update_fields=[...])` | a cache field **omitted** from `update_fields` is invalidated, because the column may have changed by another writer |
| Partial instance, field **not loaded** | skipped — writing `None` over a live key would be data loss |
| Insert (pk unknown before `INSERT`) | keys are computed after `super().save()` returns, so the pk is populated |
| `delete()` | each cache field's key is removed after the row is gone |
| Backend unreachable / not initialised | every hook catches `CacheError` and logs; the database write still succeeds |

The helpers (`cached_get`, `cached_set`, `cached_invalidate`,
`prefetch_cached`) are the explicit async API and do **not** swallow errors —
they raise. Only the automatic hooks fail open.

Automatic prefetch on load is deliberately not implemented: it would patch the
core load path and needs its own decision.

---

## UserModel

Django-style email/password auth base. Extends `Model` (BigInt pk);
email is the login identifier (normalized to lowercase), admins are
distinguished by `is_staff` / `is_superuser` flags on the same table
(single-table Django pattern) rather than a separate admin model. Django's
`username` field is deliberately omitted. Hashing uses `argon2-cffi`
(PHC format) and runs in `asyncio.to_thread` — the event loop is never
blocked.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `email` | `CharField(255, unique=True)` | Login identifier, normalized to lowercase (unique index) |
| `password_hash` | `CharField(255)` | argon2id hash, PHC format `$argon2id$v=19$m=...,t=...,p=...$salt$hash` |
| `is_active` | `BooleanField(default=True)` | Login allowed |
| `is_staff` | `BooleanField(default=False)` | Admin-area access |
| `is_superuser` | `BooleanField(default=False)` | All permissions |
| `last_login` | `DatetimeField(null=True, use_tz=True)` | Last successful login time |
| `USERNAME_FIELD` | `ClassVar[str] = "email"` | Login field (Django naming) |

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `create_user(email, password, **kwargs)` | `Self` | Create + save; normalizes email, hashes password |
| `create_superuser(email, password, **kwargs)` | `Self` | Same, forces `is_active`/`is_staff`/`is_superuser` |
| `set_password(raw_password)` | `None` | Hash + assign `password_hash` (call `save()` to persist) |
| `check_password(raw_password)` | `bool` | Constant-time verify; `False` on malformed/no hash |
| `normalize_email(email)` | `str` | `strip().lower()` |

### Usage

```python
from tortoise_extended.models import UserModel


class User(UserModel):
    class Meta:
        table = "users"


admin = await User.create_superuser("Admin@Example.com", "hunter2")
await admin.check_password("hunter2")  # True

user = await User.create_user("alice@example.com", "s3cret!")
user.email  # "alice@example.com" (normalized)
await user.set_password("new-password")  # re-hash in place
await user.save()
```

### Notes

- `create_user`/`create_superuser` raise `ValueError` on empty email/password.
- Hashing is CPU-bound — always use the async methods; never call
  argon2 hashing directly in the event loop.
- `check_password` returns `False` for an empty/malformed `password_hash`.

---

## SoftDeleteModel + SoftDeleteQuerySet

Soft-delete base (`deleted_at` column) paired with a queryset that
auto-filters `deleted_at IS NULL`. Every `all()` / `filter()` / `get()` /
`count()` / `exists()` / `update()` / `delete()` call on the default manager
excludes soft-deleted rows; opt out per-query with `.with_deleted()` /
`.only_deleted()`.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `deleted_at` | `DatetimeField(null=True, default=None, db_index=True)` | `NULL` = live row |

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `Model.all()/.filter()/.exclude()` | `SoftDeleteQuerySet` | Live rows only |
| `Model.get()` | `QuerySetSingle[Self]` | Single live row; raises `DoesNotExist` |
| `Model.get_or_none()` | `QuerySetSingle[Self \| None]` | Single live row or `None` |
| `Model.with_deleted()` | `SoftDeleteQuerySet` | Include soft-deleted rows |
| `Model.only_deleted()` | `SoftDeleteQuerySet` | Soft-deleted rows only |
| `instance.delete()` | `None` | Soft delete (sets `deleted_at`) |
| `instance.restore()` | `None` | Clear `deleted_at` |
| `qs.restore()` | `int` | Restore all rows matched by queryset |
| `qs.hard_delete()` | `int` | Physically delete matched rows |

### Usage

```python
from tortoise import fields
from tortoise_extended.models import SoftDeleteModel


class Account(SoftDeleteModel):
    name = fields.CharField(max_length=64)

    class Meta:
        table = "accounts"


account = await Account.create(name="alice")

await Account.all()  # live rows only
await Account.filter(name="alice")  # live rows only
await Account.with_deleted()  # everything
await Account.only_deleted()  # soft-deleted only

await account.delete()  # soft delete (sets deleted_at)
await account.restore()  # back to live
await Account.only_deleted().restore()  # restore all deleted rows
await Account.with_deleted().hard_delete()  # physical delete
```

### Notes

- `instance.delete()` keeps the PK and fires `pre_save`/`post_save` signals
  (it uses `save(update_fields=["deleted_at"])`).
- `SoftDeleteQuerySet.restore()` operates on the soft-deleted rows it
  matches; `hard_delete()` physically removes them.
- Tortoise does **not** inherit `Meta.indexes` from abstract bases — redeclare
  indexes on every concrete subclass. `NodeMixin`, `Edge`, and
  `HierarchyModel` enforce this at class-creation time
  (`NotImplementedError`); opt out deliberately with `indexes = ()`.

---

## SoftDeleteNode + SoftDeleteNodeQuerySet

Subtree-aware soft delete: `SoftDeleteModel` (the `deleted_at` column and
the live-only manager surface) layered over `NodeMixin` (adjacency list,
`child_count`, traversal helpers). Pair it with `Node` for UUID7 identity —
`class Category(SoftDeleteNode, Node)` (the later `Node` base overrides the
BigInt pk with UUID7) — and redeclare `Meta.indexes`.

> **Bare `SoftDeleteNode` is BigInt-keyed.** `SoftDeleteNode` itself derives
> its pk from `SoftDeleteModel` (root `Model`, `BigIntField`), so it is **not**
> a UUID endpoint for default `Edge` columns. Stack `(SoftDeleteNode, Node)`
> for a UUID7-keyed soft-deleting tree; bare `SoftDeleteNode` works with
> integer-keyed edge models (the pk-agnostic path).

A plain `class X(NodeMixin, SoftDeleteModel)` would bypass
`NodeMixin.delete()` (the MRO reaches `SoftDeleteModel.delete()`, which
only stamps `deleted_at`), so neither the parent `child_count` nor the
children themselves would be handled. This base replaces both halves.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `deleted_at` | `DatetimeField(null=True, default=None, db_index=True)` | `NULL` = live row (from `SoftDeleteModel`) |
| `parent_id` | inherited from the identity base (`Node` UUID, `UnifiedNode` BigInt), or declared by the concrete class over a bare identity base | Adjacency-list parent key |
| `depth` / `is_root` / `child_count` / `namespace` / `metadata_json` | — | from `NodeMixin` |

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `instance.delete(using_db=None)` | `None` | Soft-delete the node **and its live subtree** in one transaction |
| `instance.restore()` | `None` | Restore the node and its soft-deleted subtree |
| `qs.delete()` | `int` | Soft-delete the matched rows **and their subtrees** |
| `qs.restore()` | `int` | Restore the matched soft-deleted rows and their subtrees |
| `qs.hard_delete()` | `int` | Physical delete of the matched rows only (base behaviour) |

`delete()` / `restore()` are no-ops on a row already in the target state.
Siblings are never touched; the subtree is the set of rows reachable through
`parent_id` links in the queryset's visibility mode (live rows for a delete,
soft-deleted rows for a restore).

### `child_count`

`child_count` counts **live** children. A subtree soft delete zeroes the
counters inside the subtree and decrements each **live** parent by the number
of children it lost — exactly one for the usual single-root delete;
`restore()` recomputes every restored node's counter from its live children
and re-increments each live parent. A hidden row's counter reads `0` until it
is restored.

### Notes

- `_block_orphan_delete` is a **hard**-delete guard and never fires for a soft
  delete: children are hidden, not orphaned.
- The subtree write is one bulk `UPDATE`, so no per-row `pre_save`/`post_save`
  signals fire; the instance's `deleted_at` is updated in memory.
- The CTE builders (`GraphTraversal`, `shortest_path`, `GraphVectorSearch`)
  auto-filter `deleted_at IS NULL`, so soft-deleted nodes disappear from
  traversal and pathfinding without extra calls.
- `rebuild_derived()` is a raw-SQL hard-delete repair that counts deleted
  children too — do not use it on a soft-delete node tree.

### Usage

```python
from tortoise_extended.models import Node, SoftDeleteNode


class Category(SoftDeleteNode, Node):
    class Meta:
        table = "categories"
        indexes = (("namespace", "depth"),)


root = await Category.create(name="Electronics")
laptops = await root.add_child(name="Laptops")
macbooks = await laptops.add_child(name="MacBooks")
phones = await root.add_child(name="Phones")

await laptops.delete()   # Laptops + MacBooks hidden, Phones untouched
await laptops.restore()  # both live again

await Category.filter(name="Electronics").delete()  # root + whole subtree
await Category.only_deleted().filter(name="Electronics").restore()
```

---

## NodeMixin traversal helpers

`NodeMixin` (and every `Node` subclass) carries write/ancestry helpers on
top of the adjacency-list fields. The field tables and the query helpers
(`children()`, `descendants()`, `subtree()`, `path_to_root()`, ...) are in
[Graph](graph.md); this section covers the helpers added on top of them.

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `add_child(*, using_db=None, **fields)` | `Self` | Insert a child linked to this node |
| `bulk_add_children(parent, rows, *, using_db=None)` | `list[Self]` | Insert a whole level with derived columns; `parent=None` seeds roots (classmethod) |
| `bulk_create(...)` / `bulk_update(...)` | — | **Refused** — they skip `save()`, so the derived columns would drift |
| `move_to(new_parent)` | `None` | Reparent this node and its subtree under `new_parent` (or detach to root with `None`) |
| `connect(other, *, edge_type?, weight?, **attrs)` | `Model` | Create an edge to `other` through the configured `edge_model` |
| `disconnect(other, *, edge_type?)` | `int` | Delete edges to `other`; returns the count |
| `delete_edges(edge_model=None, *, edge_type?, using_db=None)` | `int` | Delete every edge referencing this node (orphan cleanup); returns the count |
| `neighbours(*, edge_type?, direction="both", namespace?)` | `list[Self]` | Peer nodes reached through `edge_model` |
| `validate_node()` | `list[str]` | Check this node's own invariants; empty list when valid |
| `rebuild_derived(*, namespace?)` | `int` | Recompute `depth`/`is_root`/`child_count` from `parent_id`; returns rows changed |
| `root()` | `Self` | Topmost node on this node's parent chain |
| `is_ancestor_of(other)` | `bool` | `True` when this node is a strict ancestor of `other` |
| `is_descendant_of(other)` | `bool` | `True` when this node is a strict descendant of `other` |
| `to_tree(nodes)` | `list[NodeTree[Self]]` | Build a forest from a flat node slice (classmethod) |

### add_child

Creates and persists a child with `parent_id`, `depth + 1`, `is_root=False`
and this node's `namespace` pre-filled; pass any of those explicitly to
override the inherited value. Raises `GraphError` when this node has not been
saved yet.

`child_count` is maintained by `save()` itself, so `add_child` issues **no**
second counter update — it only syncs the in-memory counter, keeping the
database at exactly +1 per child.

`using_db` selects the connection for the child INSERT. You rarely need it:
tortoise already routes writes made on the default connection to the ambient
`in_transaction()` connection, so creating a parent and its children inside one
transaction is atomic without passing anything. Pass the handle explicitly to
target a specific connection, such as a transaction opened on another
connection name.

```python
root = await Category.create(name="Electronics")
laptops = await root.add_child(name="Laptops")

assert laptops.parent_id == root.pk
assert laptops.depth == root.depth + 1
assert root.child_count == 1  # in-memory copy matches the single DB bump
```

### bulk_add_children

Seeds one level of a tree. Each row is a mapping of ordinary field values —
like `add_child` keyword arguments — and the derived columns are computed for
you: `parent_id`, `depth = parent.depth + 1`, `is_root=False` and
`child_count=0`, plus the parent's own `child_count` bump (one `UPDATE` for
the whole batch). Pass `parent=None` to seed roots (`parent_id=None`,
`depth=0`, `is_root=True`).

```python
roots = await Category.bulk_add_children(
    None, [{"namespace": "shop"}, {"namespace": "shop"}]
)
children = await Category.bulk_add_children(
    roots[0], [{"metadata_json": {"label": "laptops"}}]
)

assert children[0].depth == 1 and children[0].is_root is False
assert await children[0].validate_node() == []
```

Rows may **not** set `parent_id`, `depth`, `is_root` or `child_count` (they are
derived — that raises `GraphError`), and a row's `namespace` must match the
parent's. The batch shares one transaction; the rows are inserted one at a
time because Tortoise's `bulk_create` returns no database-generated keys and
the next level needs the parents' `pk`. For a raw `COPY`-speed load, insert
outside the library and repair with `rebuild_derived()`.

`bulk_create()` and `bulk_update()` themselves **raise** on these bases: they
do not run `save()`, so a bulk-inserted child keeps `depth=0` and the parent's
`child_count` stays at zero — silently. `move_to()` is the reparent path, and
`rebuild_derived()` is the repair path.

### move_to

Reparents the node and its entire subtree in one transaction. `parent_id`,
`depth` and `is_root` are updated on the moved node, every descendant's
`depth` shifts by the same delta in a single bulk `UPDATE`, and the old and
new parents' `child_count` counters are adjusted. Passing `None` detaches the
node to a root (`parent_id=None`, `depth=0`, `is_root=True`). Raises
`GraphError` for a cross-namespace move, a move under itself, or a move into
one of its own descendants.

The source and target rows are locked with `SELECT ... FOR UPDATE` in a
deterministic (sorted primary key) order, so concurrent `A → B` / `B → A`
moves serialise on the same first row instead of deadlocking. The cycle guard
itself is a point-in-time check: adjacency lists carry no path column, so the
descendant set is materialised with a recursive CTE over **unlocked** rows,
and the bulk `UPDATE` does not re-check it — a concurrent write that changes
the subtree in between can defeat the guard or leave a moved-in node with a
stale `depth`. Serialise concurrent writers per tree (for example with a
PostgreSQL advisory lock on the namespace) when that race matters.

```python
await laptops.move_to(kitchen)
assert laptops.parent_id == kitchen.pk
assert laptops.depth == kitchen.depth + 1

await laptops.move_to(None)  # detach: depth == 0, is_root is True
```

`move_to()` is the **only** reparent path. `save()` raises `GraphError` when an
update would persist a different `parent_id`: a single-row save cannot shift
each descendant's `depth` or update `is_root`, so it would leave a tree that
only `validate_node()` ever notices. A partial
`save(update_fields=[...])` that omits `parent_id` writes no parent change and
is still allowed.

### connect / disconnect / neighbours

`NodeMixin` also carries node → edge sugar. Point a concrete class at an edge
model (`edge_model = Relationship`) and `connect(other, ...)`,
`disconnect(other, ...)` and `neighbours(...)` become available; the edge
model is duck-typed — only `source_id` and `target_id` are required — and is
never imported by `models/node.py`, so there is no import cycle.

```python
edge = await laptops.connect(kitchen, edge_type="related", weight=0.5)
assert [n.pk for n in await laptops.neighbours(direction="out")] == [kitchen.pk]
assert await laptops.disconnect(kitchen, edge_type="related") == 1
```

Writes are directed; `neighbours()` defaults to `direction="both"` and
deduplicates peers. Cross-namespace links and self-links raise `GraphError`
(a self-link is allowed only when the edge model declares
`allow_self_loops = True`). Full details: [graph](graph.md).

**Endpoint rule:** when both configured edge endpoint fields derive from
`UUIDField`, the endpoint identifier is `uid` when the node model declares one
(else the UUID pk), the value must be a `UUID` (else `GraphError`), and the
node must be persisted (`_saved_in_db is True`). Integer-keyed and
mixed-endpoint edge models keep `pk` unchanged. `delete_edges()` removes every
edge whose `source_id` or `target_id` equals this node's endpoint value (plus
`namespace` when the edge model declares it, and `edge_type` when passed) —
the explicit counterpart to the no-cascade orphan policy. See
[Graph endpoint rules](#graph-endpoint-rules-and-orphan-cleanup) and
[Graph cleanup helpers](graph.md#edge) for `Edge.for_node` / `delete_for_node`.
Note the asymmetry: this edge sugar auto-selects `uid`, while traversal,
pathfinding, `Graph` and `GraphVectorSearch` require an explicit
`node_key="uid"`.

### validate_node

`validate_node()` audits **one** node against its persisted row and returns a
list of human-readable errors (empty when valid): `is_root` vs `parent_id`,
`depth` vs the parent's depth + 1, `child_count` vs the live child count, a
missing parent (or one in another namespace), and a cycle in the parent
chain. It is the adjacency-list counterpart of
`HierarchyModel.validate_hierarchy()`.

```python
assert await laptops.validate_node() == []
```

It validates a single node; call it in a loop to survey a whole tree, or call
it once per node after a raw SQL / `COPY` load to find the rows
`rebuild_derived()` needs to repair.

### rebuild_derived

The repair path for rows written outside the library (raw SQL, a migration, a
bulk load): one recursive-CTE `UPDATE` walks `parent_id` from the roots and
rewrites `depth`, `is_root` and `child_count`. Only rows that differ are
written, so a second call returns `0`; `namespace=` scopes it to one tenant.
Nodes unreachable from a root (an orphan, or inside a parent cycle) are left
alone — `validate_node()` reports them.

```python
assert await HybridNode.rebuild_derived() == 0   # already consistent
```

### root / is_ancestor_of / is_descendant_of

`root()` is `(await node.path_to_root())[0]`: `path_to_root()` returns the
chain sorted by ascending `depth`, so index `0` is the root and `-1` is the
node itself.

The two ancestry predicates walk the `parent_id` chain of the other node
(link-exact, unlike the depth-range `ancestors()`), so they are correct even
when `depth` values are inconsistent or a namespace is shared. A node is
neither its own ancestor nor its own descendant.

```python
assert await electronics.is_ancestor_of(macbook) is True
assert await macbook.is_descendant_of(electronics) is True
assert await macbook.is_ancestor_of(macbook) is False
assert (await macbook.root()).pk == electronics.pk
```

### NodeTree

`NodeTree` is a plain generic slotted class (`__slots__ = ("node", "children")`,
not a `msgspec.Struct`) pairing a hydrated node with its nested
children (`node`, `children` — empty list for a leaf). `NodeMixin.to_tree(nodes)`
(the classmethod is inherited by every node model) builds a whole forest in one
O(n) pass keyed by `parent_id` — no per-node query and no recursion.

A node whose `parent_id` is `None` **or** points outside the input slice
becomes a root of the returned forest: promotion is the normal case for a
`descendants()` slice, whose parent lives outside it. A genuine `parent_id`
cycle leaves nodes unreachable from every root and raises `GraphError`.

```python
from tortoise_extended.models import NodeTree

forest = Category.to_tree(await electronics.descendants().all())


def walk(tree: NodeTree[Category], level: int = 0) -> None:
    print("  " * level, tree.node.name)
    for child in tree.children:
        walk(child, level + 1)
```

---

## SampleMixin

Pk-free mixin behind `SampleModel` for TimescaleDB stream tables. The full
surface — hypertable DDL (`setup()`), COPY ingestion (`bulk_insert()`) and the
query helpers (`latest_per_stream()`, `time_series()`, `in_range()`) — lives in
[Time-Series Models](time-series.md); the four ergonomic classmethods below cover
the common single-row / single-stream cases.

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `record(*, stream=None, at=None, **fields)` | `Self` | Create one row; maps `stream` → `stream_field`, `at` → `time_field` |
| `latest_for_stream(stream)` | `Self \| None` | Newest row for one stream (wraps `latest_per_stream()`) |
| `downsample(interval, *, agg="avg", field=None, stream=None, start=None, end=None)` | `list[TimeBucketRow]` | Per-stream `time_bucket` rollup; open bounds default to the whole series |
| `gapfill(interval, *, method="locf", field, stream=None, start=None, end=None)` | `list[TimeBucketRow]` | Gap-filled `time_bucket_gapfill` buckets; `method` is `locf`, `interpolate` or `null` (no fill); `start` / `end` are required |

### Usage

```python
from datetime import UTC, datetime

import tortoise_extended  # noqa: F401 — apply patches
from tortoise import fields
from tortoise_extended.models import SampleModel


class Event(SampleModel):
    created_at = fields.DatetimeField(use_tz=True)
    stream_id = fields.IntField()
    value = fields.FloatField()

    class Meta:
        table = "events"


event = await Event.record(stream=7, at=datetime.now(UTC), value=0.5)

newest = await Event.latest_for_stream(7)  # Event | None

buckets = await Event.downsample(
    "1 hour", agg="avg", field="value", stream=7
)
# → [TimeBucketRow(stream_id=7, bucket=..., value=..., count=...)]
```

`record()` takes its time value from `at=` (or an explicit `created_at=`
field). With `at=None` it only falls back to the time column's Python-level
`default`: `SampleModel` declares no time column, so a subclass whose time
column has no default raises `TimescaleError` instead of inserting a row
without a timestamp. A mapped shorthand that collides with an explicit field
(`record(stream=1, stream_id=2)`) also raises `TimescaleError`.

The ORM's `Model.latest(*orderings)` remains available on sample models, and
`latest_per_stream()` is the multi-stream form.

`downsample()` validates `field` against the model and raises `TimescaleError`
for an unknown name; `start` / `end` default to the earliest row and the latest
row plus one microsecond (the upper bound is exclusive).

### gapfill

`gapfill()` wraps TimescaleDB `time_bucket_gapfill()`: every bucket in the
`start` .. `end` range comes back, including the buckets that hold no raw rows.
`method` decides how those gaps are filled — `"locf"` (the default) carries the
last observation forward, `"interpolate"` linearly interpolates between the
neighbouring observations, and `"null"` applies no fill function at all, so gap
buckets keep `NULL` values. The bucket value is the `avg` of `field`; `count`
is the number of raw rows in the bucket (`0` for a gap bucket).

```python
base = datetime(2026, 8, 1, 12, 0, tzinfo=UTC)

await Event.record(stream=7, at=base, value=1.0)
await Event.record(stream=7, at=base + timedelta(hours=3), value=4.0)

buckets = await Event.gapfill(
    "1 hour",
    method="locf",
    field="value",
    stream=7,
    start=base,
    end=base + timedelta(hours=4),
)
# 4 buckets: 1.0, 1.0, 1.0, 4.0 — the middle two carried forward

await Event.gapfill(
    "1 hour",
    method="interpolate",
    field="value",
    stream=7,
    start=base,
    end=base + timedelta(hours=4),
)
# 4 buckets: 1.0, 2.0, 3.0, 4.0
```

`start` and `end` are required — a `TimescaleError` when either is missing or
`end <= start` — because TimescaleDB derives the synthesised buckets from that
range, so it cannot be inferred from the data the way `downsample()` infers its
bounds. `field` must be numeric: `IntField` / `BigIntField` / `SmallIntField` /
`FloatField` / `DecimalField` (anything whose `field_type` is `int`, `float` or
`Decimal`); an unknown name or a text / datetime / UUID / JSON column raises
`TimescaleError`. With `stream=None` every stream is gap-filled independently
over the same range. The table must be a hypertable (`setup()`), and a range
holding no rows returns an empty list — TimescaleDB anchors the buckets to real
series data.

---

## UnifiedNode

The BigInt-keyed graph node: `NodeMixin`'s adjacency-list fields and traversal
helpers over `UnifiedIdModel`'s BigInt `id` + UUID7 `uid`. `parent_id` is a
`BigIntField`, so tree links and JOINs stay integer-cheap; the cost is a `uid`
unique-index write per insert and two identities per row (`id` for internal FK
targets, `uid` for cross-table / external references). Use `Node` when
UUID7 keys are enough; use this base when integer adjacency is the priority.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | `BigIntField` | 64-bit auto-increment primary key (inherited) |
| `uid` | `UUID7Field(unique=True)` | Time-ordered UUID7 for cross-table / external refs (inherited) |
| `parent_id` | `BigIntField(null=True, db_index=True)` | Parent node key; `NULL` for a root |

Plus the `NodeMixin` fields (`depth`, `is_root`, `child_count`, `namespace`,
`metadata_json`) and its full helper surface — see [Graph](graph.md) and the
`NodeMixin traversal helpers` section above.

### Usage

```python
from tortoise_extended.models import UnifiedNode


class Category(UnifiedNode):
    class Meta:
        table = "categories"
        indexes = (("namespace", "depth"),)  # must be redeclared


root = await Category.create(namespace="shop", is_root=True)
laptops = await root.add_child()
assert isinstance(laptops.parent_id, int)  # BigInt adjacency list
assert laptops.uid != root.uid  # UUID7 cross-table identifier

forest = Category.to_tree(await root.descendants().all())
```

> Concrete subclasses must redeclare `Meta.indexes`: Tortoise does not
> propagate `Meta.indexes` from abstract bases, and `NodeMixin`'s
> `__init_subclass__` raises at class-creation time when it is missing.
> `parent_id` itself is declared on the base, so subclasses never repeat it.

> **UUID join key:** with default UUID-keyed `Edge` columns, the node helper
> (`connect` / `disconnect` / `neighbours` / `delete_edges`) auto-selects `uid`
> because `UnifiedNode` declares one, while `GraphTraversal`, pathfinding,
> `GraphVectorSearch` and `Graph` default to the node primary key (`id`, here
> `BigInt`) and require an explicit `node_key="uid"` (the UUID-field guard
> rejects a concrete non-UUID default on UUID-endpoint edge models).
