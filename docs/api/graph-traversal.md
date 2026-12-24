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

## Diffusion (`diffuse_scores`)

Fixed-iteration, personalized-PageRank-style score propagation over the same
node/edge models, in one recursive CTE — no convergence loop, no Python-side
iteration between queries. Imported from
`tortoise_extended.expressions.diffusion`:

```python
from tortoise_extended.expressions.diffusion import diffuse_scores

scores = await diffuse_scores(
    Entity,
    Relationship,
    seeds={seed.pk: 1.0},
    iterations=5,
    damping=0.85,
    namespace="shop",
)
ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
```

### Signature

```python
async def diffuse_scores(
    node_model: type[Model],
    edge_model: type[Model],
    *,
    seeds: Mapping[UUID, float],
    iterations: int = 5,
    damping: float = 0.85,
    namespace: str | None = None,
    node_key: str | None = None,
    using_db: BaseDBAsyncClient | None = None,
) -> dict[UUID, float]
```

### Recurrence

Let `s_0(v) = seeds[v]` for each live, in-namespace seed node (all other nodes
start at `0`). For each iteration `t = 1 .. iterations`:

```text
s_t(v) = damping * sum_{u -> v} s_{t-1}(u) * w(u, v) / W(u)
```

`u -> v` ranges over `u`'s live outgoing edges (`source_id -> target_id`,
directed — `is_bidirectional` is not interpreted; renamed endpoint columns map
through the model projection) whose target node is live
and in the requested namespace; `W(u)` is the sum of those same edges'
weights. When the edge model declares no `weight` column, `w = 1.0` and `W(u)`
is the live out-degree. The returned score per node is the sum over all
iterations including the base term:

```text
score(v) = sum_{t=0}^{iterations} s_t(v)
```

Scores are **not rounded** (PostgreSQL `double precision` sums).

### Notes

- **Parameterized:** seed UUIDs and seed scores are bound as `$N` parameters,
  never interpolated.
- **Soft-delete & namespace:** the predicates come from the shipped helpers
  (`_soft_delete.py`, `_edge_filter.py`) and are emitted only when the models
  project those columns — models without them produce the same SQL as before
  (none). Both seeds/reached nodes and the edge join are filtered.
- **Validation (`GraphTraversalError`):** `iterations` must be a positive
  `int` (`bool` rejected); `damping` a finite number in `[0, 1]`; `seeds`
  non-empty with `UUID` keys and finite numeric scores; `namespace` non-blank;
  the edge model must declare projected `source_id` / `target_id` fields (a
  `source_field`-renamed endpoint is resolved through
  `_meta.fields_db_projection`); `node_key` (default: the pk attribute) must be
  a projectable UUID field — pass `node_key="uid"` for a `UnifiedNode`-style
  model whose UUID column is not the primary key.
- **Escape hatch:** a different normalization or teleport term is a raw
  `RecursiveCTE` statement; community detection is intentionally not part of
  this helper (`plan.md` §I.4 item 10).
- Related shortest-path/cycle helpers: [Pathfinding](pathfinding.md).

## Edge vectors

To score the edges incident to one node by vector similarity, annotate the
pgvector distance on the edge model via
[`edge_vector_scores`](graph-vector-search.md#edge-vectors) (one parameterized
queryset query — no raw SQL): declare a `VectorField` on an `Edge` subclass
and call `await edge_vector_scores(Relationship, node_id=..., query_embedding=...)`.
`Edge` stays not soft-delete-capable by default; the helper honours a
`deleted_at` / `namespace` column when the edge model declares one and leaves
the traversal SQL above byte-identical.
