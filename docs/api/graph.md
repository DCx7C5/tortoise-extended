# Graph (Node / Edge / Hierarchy)

Base classes for graph traversal with adjacency list pattern and ltree hierarchies.

> **Naming:** `Node` (+ plain `NodeMixin`) and `SampleModel` (+ plain `SampleMixin`)
> are the primary bases; `TimeSeriesModel` is the time-series subclass of `SampleModel`
> (see [Time-Series Models](time-series.md)). All model primitives are imported from
> `tortoise_extended.models`.

## Imports

```python
from tortoise_extended import GiSTIndex
from tortoise_extended.models import (
    Edge,
    HierarchyModel,
    Node,
    NodeMixin,
)
```

---

## Node

Primary graph-node base `Node(NodeMixin, Model, TimestampMixin)`: the plain
`NodeMixin` adjacency-list fields and traversal helpers layered over root
`Model`'s identity (overridden to a time-ordered `UUID7Field` primary key) and
`TimestampMixin`. Subclass it and add only your extra columns.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | `UUID7Field` | Primary key (time-ordered, index-friendly) |
| `parent_id` | `UUIDField(null=True)` | Parent node ID (bare column, no FK) |
| `name` | `CharField(100)` | Node name |
| `depth` | `IntField(default=0)` | Hierarchy depth (root=0) |
| `is_root` | `BooleanField(default=False)` | True if root node |
| `child_count` | `IntField(default=0)` | Denormalized child count |
| `namespace` | `CharField(100, default="default")` | Multi-tenant namespace |
| `metadata_json` | `JSONField(default=dict)` | Arbitrary metadata |
| `created_at` / `updated_at` | `DatetimeField` | From `TimestampMixin` |

Listed in effective column order (pinned by root `Model`; see
[Models → Column Order](models.md#column-order--pinned-on-root-model)).

Traversal methods (`children()`, `descendants()`, `ancestors()`, `siblings()`,
`path_to_root()`, `subtree()`, `is_leaf`) are the same as listed below.

### Ergonomics methods

| Method | Result | Description |
|--------|--------|-------------|
| `add_child(**values)` | `Self` | Create a child with `parent_id` / `depth` / `namespace` derived (async) |
| `bulk_add_children(parent, rows, *, using_db=None)` | `list` | Seed one level in one transaction (classmethod; `parent=None` for roots) |
| `root()` | `Self` | Walk to the root node (async) |
| `is_ancestor_of(other)` / `is_descendant_of(other)` | `bool` | Ancestry checks (async) |
| `to_tree(nodes)` | `list[NodeTree]` | Classmethod: build a nested forest from a flat node slice |
| `move_to(new_parent)` | `None` | Re-parent a persisted node and shift the subtree (async) |
| `connect` / `disconnect` / `neighbours` | edge row / `int` / `list` | Node↔edge sugar over a duck-typed `edge_model` |
| `rebuild_derived(*, namespace=None)` | `int` | Recompute derived columns after out-of-band writes |
| `validate_node()` | `list[str]` | Invariant audit for one node; empty when clean |

`save()` refuses a **persisted** `parent_id` change (`GraphError`, naming
`move_to()`), and `bulk_create` / `bulk_update` raise — both bypass the derived
columns. Full contracts: [Models → NodeMixin](models.md).

### Usage

```python
from tortoise import fields
from tortoise_extended.models import Node


class Category(Node):
    description = fields.TextField(default="")

    class Meta:
        table = "categories"
        indexes = (("namespace", "depth"),)
```

---

## Edge

Abstract base class for typed, weighted graph edges. Extends root `Model`
and declares all of its own fields, overriding `id` with a `UUIDField`
(`default=uuid4`) primary key.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | `UUIDField(default=uuid4)` | Primary key (UUID4 override of root `Model.id`) |
| `source_id` | `UUIDField(index=True)` | Source node ID |
| `target_id` | `UUIDField(index=True)` | Target node ID |
| `edge_type` | `CharField(50, index=True)` | Relationship type |
| `weight` | `FloatField(default=1.0)` | Edge weight |
| `properties` | `JSONField(default=dict)` | Edge metadata |
| `namespace` | `CharField(100, default="default")` | Multi-tenant namespace |
| `is_bidirectional` | `BooleanField(default=False)` | Undirected edge flag |
| `created_at` | `DatetimeField(auto_now_add=True)` | Created timestamp |
| `updated_at` | `DatetimeField(auto_now=True)` | Updated timestamp |

### Class Methods (QuerySet-returning, sync)

| Method | Description |
|--------|-------------|
| `between(source_id, target_id, edge_type?, namespace?)` | Edges between two nodes |
| `between_any(node_id, edge_type?, namespace?)` | Edges where node is source OR target |
| `outgoing(source_id, edge_type?, namespace?)` | Outgoing edges from a node |
| `incoming(target_id, edge_type?, namespace?)` | Incoming edges to a node |
| `for_node(node_id, *, source_field="source_id", target_field="target_id", edge_type?, namespace?)` | Edges where `source_field` OR `target_field` equals `node_id` (field names validated; `edge_type`/`namespace` applied only when given) |
| `await delete_for_node(node_id, *, source_field="source_id", target_field="target_id", edge_type?, namespace?, using_db?)` | Delete edges touching `node_id` (via `for_node`); returns the row count |

### Properties

| Property | Type | Description |
|----------|------|-------------|
| `is_self_loop` | `bool` | True if source == target |

### Usage

```python
from tortoise import fields
from tortoise_extended.models import Edge


class Relationship(Edge):
    class Meta:
        table = "relationships"
        indexes = (("source_id", "target_id"),)  # abstract Meta.indexes is not inherited


# Create edge (endpoints store node UUID identifiers — Node's UUID7 pk)
rel = await Relationship.create(
    source_id=node1.pk,
    target_id=node2.pk,
    edge_type="parent_of",
    weight=1.0,
)

# Query edges
outgoing = await Relationship.outgoing(node1.pk, edge_type="parent_of")
between = await Relationship.between(node1.pk, node2.pk)
any_edge = await Relationship.between_any(node1.pk)
```

### Endpoint rule and orphan cleanup

`source_id` / `target_id` are plain `UUIDField` columns — **no foreign key and
no `ON DELETE` cascade**. The endpoint identifier is a UUID: a `Node`'s UUID7
`pk`, a `UnifiedIdModel` / `UnifiedNode` `uid`, or a `SoftDeleteNode` subclass
stacked with `Node`. A bare `SoftDeleteNode` has a `BigInt` pk (from
`SoftDeleteModel`), so stack `class X(SoftDeleteNode, Node)` when it should be
an endpoint of a default `Edge`; mixed graphs with several node types add a
discriminator column. Deleting a node leaves its edges in place — clean them up
explicitly:

```python
edges = await Relationship.for_node(node1.pk, edge_type="parent_of")
removed = await Relationship.delete_for_node(node1.pk)
assert removed == len(edges)
# or from the node side (NodeMixin edge sugar): await node1.delete_edges()
```

The runtime endpoint resolution rule applies **only when both configured
endpoint columns derive from `tortoise.fields.UUIDField`**: the node identifier
is `uid` when the node model declares that field, otherwise its UUID primary
key, and the value must be a `UUID` (else `GraphError`). Integer-keyed or
mixed-endpoint edge models (one UUID endpoint, one integer endpoint, like the
`HybridEdge` below) keep the pk-type-agnostic contract: endpoints are the
node's `pk` unchanged. The node must be persisted (`_saved_in_db is True`),
otherwise `GraphError` (`unpersisted`) — an unsaved `Node` already holds a
non-`None` UUID7 pk.

---

## Node ↔ edge sugar (`connect` / `disconnect` / `neighbours`)

`NodeMixin` can talk to an edge model without importing it. Point a concrete
node class at one and the three helpers become available:

```python
from tortoise_extended.models import Model, NodeMixin


class HybridEdge(Model):
    source_id = fields.BigIntField(db_index=True)
    target_id = fields.BigIntField(db_index=True)
    edge_type = fields.CharField(max_length=50, default="link")
    weight = fields.FloatField(default=1.0)
    namespace = fields.CharField(max_length=100, default="default")

    class Meta:
        table = "hybrid_edges"
        indexes = (("source_id", "target_id"),)


class HybridNode(NodeMixin, Model):
    parent_id = fields.BigIntField(null=True, db_index=True)
    edge_model = HybridEdge  # duck-typed: no import from models/node.py

    class Meta:
        table = "hybrid_nodes"
        indexes = (("namespace", "depth"),)
```

| Method | Returns | Description |
|--------|---------|-------------|
| `connect(other, *, edge_type?, weight?, **attrs)` | `Model` | Create an edge from this node to `other` |
| `disconnect(other, *, edge_type?)` | `int` | Delete edges from this node to `other`; returns the count |
| `delete_edges(edge_model=None, *, edge_type?, using_db?)` | `int` | Delete every edge touching this node (orphan cleanup); returns the count |
| `neighbours(*, edge_type?, direction="both", namespace?)` | `list[Self]` | Peer nodes reached through `edge_model` |

The edge model is **duck-typed**: only `source_id` and `target_id` are
required. `namespace`, `edge_type` and `weight` are passed only when the model
declares them, and any other keyword must name a real field (unknown names
raise `GraphError`). A node without `edge_model` raises `GraphError` listing
the missing configuration.

**Endpoint rule:** when both configured edge endpoint fields derive from
`UUIDField`, the helper writes/filters the node identifier as `uid` when the
node model declares it (else the UUID `pk`), requires the value to be a
`UUID` and the node to be persisted (`_saved_in_db is True`, else `GraphError`
containing `unpersisted`). Integer-keyed edge models (`HybridEdge` with
`BigInt` endpoints, or mixed-endpoint models) keep the node's `pk` unchanged.
`delete_edges()` deletes rows matching `source_id=endpoint OR
target_id=endpoint` (plus `namespace` when the edge model declares it and
`edge_type` when passed). Note the asymmetry: the edge sugar **auto-selects**
`uid` when declared, while `GraphTraversal`, pathfinding, `GraphVectorSearch`
and `Graph` default to the primary key and need an explicit `node_key="uid"`.

```python
a = await HybridNode.create(namespace="shop", depth=0, is_root=True)
b = await HybridNode.create(namespace="shop", depth=0, is_root=True)

edge = await a.connect(b, edge_type="cites", weight=0.5)
assert [n.pk for n in await a.neighbours(direction="out")] == [b.pk]
assert [n.pk for n in await b.neighbours(direction="in")] == [a.pk]
assert await a.disconnect(b, edge_type="cites") == 1
```

Rules:

- **Directed writes, symmetric reads.** `connect` writes one row
  `source_id=a, target_id=b`; `disconnect` deletes rows in that direction
  only. `neighbours(direction="both")` (the default) reads both directions, so
  a link is visible from either end and peers are deduplicated.
- **Same namespace only.** A cross-namespace link raises `GraphError`.
- **No self-links unless declared.** `a.connect(a)` raises `GraphError`; add a
  plain `allow_self_loops = True` attribute to the edge model to permit it.
- Both nodes must be persisted, and `neighbours` orders peers by the node's
  `ordering_field`.

---

## HierarchyModel

Abstract base class providing tree operations over a PostgreSQL `LTreeField`
materialized path. It extends root `Model` (inheriting its `BigIntField` `id`)
and declares all of its own remaining fields — subclass it and add only your
extra columns.

### Declared Fields

| Field | Type | Description |
|-------|------|-------------|
| `id` | `BigIntField` | Primary key (inherited from root `Model`) |
| `path` | `LTreeField(1024)` | Materialized path (`"root.parent.child"`) |
| `name` | `CharField(255)` | Node name (must equal the last path component) |
| `parent_id` | `BigIntField(null=True, index=True)` | Parent node id (NULL for roots) |
| `depth` | `IntField(default=0)` | Denormalized depth (root=0) |
| `namespace` | `CharField(100, default="default", index=True)` | Multi-tenant partition key |
| `created_at` | `DatetimeField(auto_now_add=True)` | Created timestamp |
| `updated_at` | `DatetimeField(auto_now=True)` | Updated timestamp |

The abstract `Meta` also adds `GiSTIndex(path)` and the composite
`(namespace, depth)` / `(parent_id, depth)` indexes.

### Methods

QuerySet-returning helpers are **sync** and Tortoise QuerySets are awaitable,
so `await node.get_ancestors()` executes the query:

| Method | Returns | Description |
|--------|---------|-------------|
| `get_ancestors(*, include_self=False, namespace=None)` | `QuerySet` | All ancestors via ltree (namespace defaults to the instance namespace) |
| `get_descendants(*, include_self=False, namespace=None)` | `QuerySet` | All descendants via ltree (namespace defaults to the instance namespace) |
| `get_children()` | `QuerySet` | Direct children (one level) |
| `get_siblings(include_self=False)` | `QuerySet` | Siblings (same parent) |
| `get_root()` | `Model \| None` | Root node of this tree (async) |
| `get_path_to_root()` | `list` | Nodes from root to this node (async) |
| `move_to(new_parent)` | `None` | Move subtree to new parent (async, atomic) |
| `bulk_add_children(parent, rows, *, using_db=None)` | `list` | Insert a level with `path`/`depth` derived (async, classmethod) |
| `bulk_create(...)` / `bulk_update(...)` | — | **Refused** — they skip `save()`, so `path`/`depth` would drift |
| `validate_hierarchy()` | `list[str]` | Integrity check — list of errors (async) |
| `rebuild_paths(*, namespace?)` | `int` | Recompute `path`/`depth` for the tree; returns rows changed (async) |

### Bulk seeding

`bulk_add_children(parent, rows, *, using_db=None)` inserts a whole level with
`path` and `depth` derived: each row's `path` is the parent's path plus its own
`name`, `depth` is the parent's depth `+ 1`, and `parent_id`/`namespace` are
inherited. Pass `parent=None` to seed roots — their `path` is the `name` and
their `depth` is `0`.

```python
roots = await Category.bulk_add_children(None, [{"name": "electronics"}])
children = await Category.bulk_add_children(
    roots[0], [{"name": "laptops"}, {"name": "phones"}]
)

assert [c.path_str for c in children] == ["electronics.laptops", "electronics.phones"]
assert all(await c.validate_hierarchy() == [] for c in children)
```

`name` is required and must be one ltree label (non-empty, no `"."`); rows may
not set `path`, `parent_id` or `depth` (they raise `HierarchyError`), and a
row's `namespace` must match the parent's. The batch shares one transaction and
inserts row by row — Tortoise's `bulk_create` returns no generated keys, and the
next level needs them.

`bulk_create()` and `bulk_update()` themselves **raise** on this base:
neither runs `save()`, so `path`/`depth` (and every descendant path, on a
reparent) would silently keep their old values. Use `move_to()` to reparent and
`rebuild_paths()` to repair a load that bypassed the ORM.

### Repairing a hierarchy

`validate_hierarchy()` detects drift; `rebuild_paths()` repairs it. It walks
the tree from the roots (parents before children) and rewrites `path` and
`depth`, writing only rows that differ — so it is idempotent and safe to run
after a raw-SQL migration or a bulk load.

```python
changed = await Category.rebuild_paths(namespace="shop")  # 0 when consistent
assert await category.validate_hierarchy() == []
```

Nodes unreachable from a root (an orphan, or a parent cycle) are skipped:
their `parent_id` gives no path to derive, and `validate_hierarchy()` reports
them per node.

### Usage

```python
from tortoise import fields
from tortoise_extended import GiSTIndex
from tortoise_extended.models import HierarchyModel


class Category(HierarchyModel):
    description = fields.TextField(default="")

    class Meta:
        table = "categories"
        # Tortoise does NOT inherit Meta.indexes from the abstract base —
        # redeclare them on every concrete subclass.
        indexes = (
            GiSTIndex(fields=("path",)),
            ("namespace", "depth"),
            ("parent_id", "depth"),
        )


# Create hierarchy (fields are inherited — no manual path/name/depth setup)
root = await Category.create(name="Electronics", path="electronics")
laptops = await Category.create(
    name="Laptops", path="electronics.laptops", parent_id=root.id
)
macbook = await Category.create(
    name="MacBook", path="electronics.laptops.macbook", parent_id=laptops.id
)

# Query ancestors (awaitable QuerySet)
ancestors = await macbook.get_ancestors()
# => [root, laptops]

# Query descendants
descendants = await root.get_descendants()
# => [laptops, macbook]

# Move subtree
phones = await Category.create(
    name="Phones", path="electronics.phones", parent_id=root.id
)
await macbook.move_to(phones)
# macbook.path = "electronics.phones.macbook"

# Reparent only through move_to(): save() refuses a parent_id change
# (HierarchyError), because one row cannot rewrite a subtree's paths.

# Validate integrity
errors = await root.validate_hierarchy()
```

## Notes

- `Node` and `Edge` are abstract — subclass them for concrete models
- QuerySet-returning methods on `Edge` are sync (not async) — they return lazy QuerySets
- `HierarchyModel.move_to()` updates all descendant paths atomically; `save()` refuses a persisted `parent_id` change
- `Meta.indexes` is not inherited from an abstract base. Tortoise does not propagate it, so every
  concrete subclass must redeclare it — and the three graph bases enforce that at class-creation
  time: `NodeMixin`, `Edge`, and `HierarchyModel` raise `NotImplementedError`
  when a concrete subclass omits `Meta.indexes`. Opt out deliberately with `indexes = ()`.
- Use `namespace` field for multi-tenant graph isolation. `Graph(namespace=...)` validates
  passed nodes, writes `namespace` to edges, and forwards the namespace to `GraphTraversal`,
  the pathfinding helpers and `GraphVectorSearch`, so their recursive CTEs filter on a
  projected `namespace` column when the node or edge model declares one (models without the
  column keep their SQL byte-identical). A model that maps a differently named field onto
  the column (`source_field="namespace"`) is resolved through the projection, so validation
  reads and edge writes use the real attribute. The low-level builders also accept an
  optional `namespace=` directly; `HybridSearch` likewise scopes when its model declares a
  `namespace` column, and accepts a general `filters=` mapping (parameterized equality /
  `__in` predicates). For PostgreSQL-enforced tenant isolation see
  [Tenant Security & Row Level Security](../guides/tenant-security.md).

---

## Graph facade

`Graph` binds a node model and an edge model once and exposes the graph
operations against **model instances** instead of raw table/column names. It
is a composition facade over `GraphTraversal`, the pathfinding helpers
(`shortest_path` / `find_cycles`) and `GraphVectorSearch` — it adds no SQL of
its own.

The node model must declare `name` and `depth` plus the resolved node key
field (the model's primary-key attribute by default, or the field named by
`node_key` — the recursive-CTE contract of the traversal builders and
pathfinding); the edge model must declare `source_id` / `target_id`
(customizable). `node_key` accepts any projectable node field (for example
`node_key="uid"` on a `UnifiedNode`-style model whose UUID is not its pk) and
is forwarded unchanged to `GraphTraversal`, `_shortest_path`, `_find_cycles`
and `GraphVectorSearch`; for UUID-endpoint edge models it must be a UUID
field, and the **default** (no `node_key`) is the node model's primary key —
a `GraphTraversalError` is raised if that default is not a UUID field against
UUID endpoints. `namespace` is validated (a blank value raises `GraphError`)
and forwarded to the traversal, pathfinding and vector-search builders so they
scope on a projected `namespace` column; `edge_type` and `weight` are written
only when the edge model declares them.

Node results are hydrated with a query keyed by the **resolved node key**
(`uid__in` when `node_key="uid"`), and the seed for `search()` also reads its
`seed_id` from the resolved key (not `seed.pk`).

### Constructor

```python
from tortoise_extended import Graph

graph = Graph(
    node_model,                      # type[Model] — name / depth + node key columns
    edge_model,                      # type[Model] — source_id / target_id
    *,
    namespace: str = "default",      # written to edges; required of every node; scopes the builders
    source_field: str = "source_id",
    target_field: str = "target_id",
    edge_type_field: str = "edge_type",
    node_key: str | None = None,     # join key field; default = node model pk
)
```

Raises `GraphError` when the edge model does not declare the configured
source/target/edge-type fields or when `namespace` is blank. A `node_key` that
is not projectable (or not a UUID field against UUID endpoint columns) raises
`GraphTraversalError` (a `GraphError` subclass).

### Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `link(source, target, *, edge_type?, weight?, **attrs)` | `Model` | Create an edge through the owned edge model (unconditional `edge_model.create(...)`) |
| `unlink(source, target, *, edge_type?)` | `int` | Delete directed edges; returns the row count |
| `neighbours(node, *, edge_type?, direction="both")` | `list[Model]` | Direct neighbours, hydrated; `direction` is `"outgoing"`, `"incoming"` or `"both"` |
| `shortest_path(source, target, *, max_depth?)` | `list[Model]` | Shortest path nodes in order (empty when unreachable) |
| `find_cycles()` | `list[list[Model]]` | Every simple cycle, hydrated (builder defaults: depth 10, 100 cycles) |
| `search(vector, *, seed, k=10, max_hops=2, metric="cosine", min_distance?)` | `list[GraphVectorHit]` | Vector-similar nodes reachable from `seed` within `max_hops`, ordered by distance |

`search` requires `seed` (a node instance): `GraphVectorSearch` is a
graph-scoped search — its constructor takes `seed_id` / `max_hops` — and the
facade does not invent a vector-only mode.

### Depth warnings

`Graph` adds no SQL and no warning of its own: the delegated builders warn.
`neighbours` delegates to `GraphTraversal.neighbors`, `shortest_path` /
`find_cycles` to the pathfinding helpers and `search` to
`GraphVectorSearch.search`, so a result reaching `DEPTH_WARN_THRESHOLD` (`5`)
hops raises the same `UserWarning` (naming the inner operation, the measured
depth and the hop-depth guidance in [performance](../guides/performance.md#depth-limiting)).
A single call produces at most one warning — the facade never duplicates it.

### Errors

`GraphError` is raised for:

- a node whose class is not the facade `node_model`;
- a node outside the facade `namespace`;
- an unpersisted node (`_saved_in_db` is not `True`, message contains `unpersisted`);
- a blank `namespace`;
- an edge model missing the configured `source_field` / `target_field` / `edge_type_field`;
- a `node_key` that is not projectable on the node model or is not a UUID field
  against UUID-derived edge endpoints (`GraphTraversalError`).

### Usage

```python
from tortoise_extended import Graph

graph = Graph(Entity, Relationship, namespace="shop")

a = await Entity.create(name="a", depth=0, namespace="shop")
b = await Entity.create(name="b", depth=1, namespace="shop")

edge = await graph.link(a, b, edge_type="cites", weight=0.5)
peers = await graph.neighbours(a, direction="outgoing")   # [b]
path = await graph.shortest_path(a, b, max_depth=4)      # [a, b]
cycles = await graph.find_cycles()                       # []
hits = await graph.search([0.1, 0.2, 0.3], seed=a, k=5)  # GraphVectorHit list

# UnifiedNode-style model: declare node_key="uid" on the facade (or on each builder)
graph = Graph(UnifiedEntity, Relationship, namespace="shop", node_key="uid")
```
