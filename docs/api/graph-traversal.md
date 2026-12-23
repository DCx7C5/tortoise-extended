# Graph Traversal

CTE-based graph traversal for edge table patterns.

## Soft-delete awareness

When the node model (or the edge model) projects a `deleted_at` column — as a
field of that name (for example by inheriting `SoftDeleteModel`), or as
another field mapped onto it
(`removed_at = fields.DatetimeField(source_field="deleted_at")`) — every CTE
term additionally requires `<column> IS NULL` on that alias: soft-deleted nodes
are neither returned nor walked through, and soft-deleted edges are not
traversable. The rule keys on the **column**, not the field name, so it is the
same rule `distinct_on()` applies. Models without the column are unaffected
(identical SQL).

## Namespace scoping

Pass `namespace=...` to scope every CTE term to a tenant. When the node model
or the edge model projects a `namespace` column — a field of that name, or
another field mapped onto it (`tenant = fields.CharField(source_field="namespace")`)
— each applicable alias adds a parameterized `<alias>.<column> = $N` predicate
(the namespace value is always bound as a `$N` parameter, never interpolated).
`GraphTraversal.__init__` validates a non-empty namespace and raises
`GraphTraversalError` for a blank value. Models without a `namespace` column
keep the exact SQL they generated before (byte-identical, no extra parameter).

## Depth warning

When a traversal result actually reaches `DEPTH_WARN_THRESHOLD` (`5`) hops —
the maximum `path_depth` of the returned nodes for `ancestors` / `descendants`,
or the maximum `hops` for `neighbors` — the builder emits a `UserWarning`
naming the operation, the measured depth and the hop-depth guidance in
[performance](../guides/performance.md#depth-limiting). Results below the
threshold are silent. The existing defaults (`max_depth=10` for `ancestors` /
`descendants`, `max_depth=1` for `neighbors`) are unchanged — the warning only
surfaces deep results. `has_cycle` returns a plain boolean with no depth
exposure, so no warning applies to it.

## Import

```python
from tortoise_extended.expressions.graph_traversal import GraphTraversal
```

## Types

### TraversalNode

```python
class TraversalNode(msgspec.Struct):
    id: int | str | UUID      # Resolved node key (pk by default; node_key field when set)
    name: str                  # Display name of the node
    depth: int                 # Depth/hierarchy value from the node table
    path_depth: int            # Hop distance from the starting node
```

Returned by `ancestors` and `descendants`.

### NeighborNode

```python
class NeighborNode(msgspec.Struct):
    id: int | str | UUID      # Resolved node key (pk by default; node_key field when set)
    name: str                  # Display name of the node
    depth: int                 # Depth/hierarchy value from the node table
    hops: int                  # Hop distance from the starting node
```

Returned by `neighbors`. The `id` alias carries the **resolved node key**:
the model's primary key by default, or the field named by `node_key` (e.g.
`"uid"` on a `UnifiedNode`-style model, whose value is a UUID).

## Constructor

```python
GraphTraversal(
    node_model: type,
    edge_model: type,
    source_field: str = "source_id",
    target_field: str = "target_id",
    node_key: str | None = None,
    namespace: str | None = None,
)
```

`node_key` selects the node column joined against the edge endpoints (default:
the model's primary-key attribute). The field must be projectable on the node
model; when both edge endpoints derive from `UUIDField` it must also be a UUID
field, and a default non-UUID pk raises `GraphTraversalError` (pass
`node_key="uid"`). Integer/mixed-endpoint edge models keep the pk join.

`namespace` optionally scopes traversal to a tenant namespace (see
[Namespace scoping](#namespace-scoping)); `None` leaves the walk unscoped and
a blank string raises `GraphTraversalError`.

## Methods

### ancestors

```python
await traversal.ancestors(
    node_id: int | str | UUID,
    max_depth: int = 10,
    edge_type: str | None = None,
) -> list[TraversalNode]
```

Find all ancestors via recursive CTE. Supports bidirectional edges.

### descendants

```python
await traversal.descendants(
    node_id: int | str | UUID,
    max_depth: int = 10,
    edge_type: str | None = None,
) -> list[TraversalNode]
```

Find all descendants via recursive CTE.

### neighbors

```python
await traversal.neighbors(
    node_id: int | str | UUID,
    direction: str = "both",
    edge_type: str | None = None,
    max_depth: int = 1,
) -> list[NeighborNode]
```

Get neighbors within max_depth hops. Direction: `"outgoing"`, `"incoming"`, or `"both"`.

### has_cycle

```python
await traversal.has_cycle(
    edge_type: str | None = None,
    max_depth: int = 20,
) -> bool
```

Check if the graph contains any cycles.

## Usage

```python
from myapp.models import Entity, Relationship
from tortoise_extended.expressions.graph_traversal import GraphTraversal

traversal = GraphTraversal(Entity, Relationship)

# All ancestors of entity 42
ancestors = await traversal.ancestors(node_id=42, max_depth=5)
for node in ancestors:
    print(f"{node.name} at depth {node.path_depth}")

# Outgoing neighbors
neighbors = await traversal.neighbors(
    node_id=42,
    direction="outgoing",
    edge_type="knows",
    max_depth=2,
)
for n in neighbors:
    print(f"{n.name} ({n.hops} hops away)")

# Check for cycles
has_cycle = await traversal.has_cycle(max_depth=10)

# UnifiedNode-style model: explicit UUID join key
traversal = GraphTraversal(UnifiedEntity, Relationship, node_key="uid")
```

## Notes

- Uses raw SQL via `connections.get("default")` — requires initialized Tortoise ORM
- Bidirectional edges (`is_bidirectional=True`) are traversed in both directions
- Cycle detection uses path array tracking
- `edge_type` is bound as a query parameter (`$N`), never interpolated
- `node_key` is resolved once at construction and validated: unknown/unprojectable
  fields (or a non-UUID key against UUID endpoint columns) raise `GraphTraversalError`
- `namespace` is bound as a query parameter (`$N`), never interpolated; a blank
  value raises `GraphTraversalError` at construction
