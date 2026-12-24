# Pathfinding

BFS-based shortest path, all paths, and cycle detection via recursive CTE.

## Soft-delete awareness

When the node model (or the edge model) projects a `deleted_at` column — as a
field of that name (for example by inheriting `SoftDeleteModel`), or as
another field mapped onto it
(`removed_at = fields.DatetimeField(source_field="deleted_at")`) — every walk
term additionally requires `<column> IS NULL` on that alias, so soft-deleted
nodes and edges are never walked through. The rule keys on the **column**, not
the field name, so it is the same rule `distinct_on()` applies. Models without
the column are unaffected (identical SQL).

## Namespace scoping

Pass `namespace=...` to scope the walk to a tenant. When the node model or the
edge model projects a `namespace` column — a field of that name, or another
field mapped onto it (`tenant = fields.CharField(source_field="namespace")`) —
the walk adds a parameterized `<alias>.<column> = $N` predicate on each
applicable alias (the namespace value is bound as a `$N` parameter, never
interpolated). A blank namespace raises `GraphTraversalError`. Models without a
`namespace` column keep the exact SQL they generated before (byte-identical, no
extra parameter).

## Depth warning

When a result actually reaches `DEPTH_WARN_THRESHOLD` (`5`) hops — measured on
the returned node lists (`len(path) - 1` for `shortest_path` / `all_paths`,
the cycle node count for `find_cycles`), never on internal `PathRow` data —
the helper emits a `UserWarning` naming the operation, the measured depth and
the hop-depth guidance in [performance](../guides/performance.md#depth-limiting).
Shallower results are silent and the existing defaults (`max_hops=6`,
`max_depth=10` for `find_cycles`) are unchanged.

## Import

```python
from tortoise_extended import shortest_path, all_paths, find_cycles
```

## Types

Types live in `tortoise_extended.expressions.pathfinding`:

```python
from tortoise_extended.expressions.pathfinding import PathNode, PathRow
```

### PathNode

```python
class PathNode(TypedDict):
    id: int | str | UUID      # Resolved node key (pk by default; node_key field when set)
    name: str
```

Each entry of a path from `shortest_path` / `all_paths` / `find_cycles` is a
`PathNode` dict — `id` holds the resolved node key (a UUID when the node pk is
UUID, or the `node_key` field when set, e.g. `node_key="uid"` on a
`UnifiedNode`-style model).

### PathRow

```python
class PathRow(TypedDict):
    path_ids: list[int | str | UUID]
    path_names: list[str]
    hops: int
```

Internal path CTE row shape: parallel array columns (widened to include `UUID`
for UUID keys).

---

## shortest_path

```python
await shortest_path(
    node_model: type,
    edge_model: type,
    from_id: int | str | UUID,
    to_id: int | str | UUID,
    max_hops: int = 6,
    edge_type: str | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    node_key: str | None = None,
    namespace: str | None = None,
) -> list[PathNode] | None
```

Find shortest path between two nodes. Returns list of `PathNode` dicts or None.

```python
path = await shortest_path(
    Entity,
    Relationship,
    from_id=entity_a.id,
    to_id=entity_b.id,
    max_hops=5,
)
```

---

## all_paths

```python
await all_paths(
    node_model: type,
    edge_model: type,
    from_id: int | str | UUID,
    to_id: int | str | UUID,
    max_hops: int = 6,
    max_paths: int = 10,
    edge_type: str | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    node_key: str | None = None,
    namespace: str | None = None,
) -> list[list[PathNode]]
```

Find all paths between two nodes (up to `max_paths`). Ordered by length.

```python
paths = await all_paths(
    Entity,
    Relationship,
    from_id=entity_a.id,
    to_id=entity_b.id,
    max_hops=5,
    max_paths=10,
)
for path in paths:
    print(" → ".join(n["name"] for n in path))
```

---

## find_cycles

```python
await find_cycles(
    node_model: type,
    edge_model: type,
    max_depth: int = 10,
    edge_type: str | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    max_cycles: int | None = 100,
    node_key: str | None = None,
    namespace: str | None = None,
) -> list[list[PathNode]]
```

Detect cycles in the graph. Returns list of cycles (each a list of `PathNode` dicts).

```python
cycles = await find_cycles(Entity, Relationship, max_depth=5)
for cycle in cycles:
    print(" → ".join(n["name"] for n in cycle))
```

## node_key

`node_key` selects the node column joined against the edge endpoints (default:
the node model's primary-key attribute). It is validated against the node
model's projection; when both edge endpoints derive from `UUIDField` it must
be a UUID field, and a default non-UUID pk raises `GraphTraversalError` (pass
`node_key="uid"` for a `UnifiedNode`-style model). Unknown/unprojectable
fields raise `GraphTraversalError` as well.

```python
path = await shortest_path(
    UnifiedEntity, Relationship, from_id=uid_a, to_id=uid_b, node_key="uid"
)
```

## Notes

- All functions use raw SQL via `connections.get("default")`
- Path tracking uses PostgreSQL `ARRAY` type for cycle detection
- `max_hops` limits traversal depth to prevent runaway queries
- Supports bidirectional edges via `is_bidirectional` flag
- Path dicts carry the resolved key under `id` (UUID values included)
  in `PathNode`; internal rows use `PathRow` (`path_ids` widened to `UUID`)
- `namespace` is optional (`None` = unscoped); a blank string raises
  `GraphTraversalError`, and models without a `namespace` column keep their
  SQL unchanged

## See also — score diffusion

[`diffuse_scores`](graph-traversal.md#diffusion-diffuse_scores) in
`tortoise_extended.expressions.diffusion` propagates seed scores over a
node/edge model in bounded fixed iterations (personalized-PageRank-style,
one recursive CTE with an iteration counter) — use it alongside these
pathfinding helpers when you need ranked propagation rather than a single
path or cycle list.
