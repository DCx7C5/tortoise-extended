# Graph Vector Search

Single-query graph + vector compositor: find nodes that are both
vector-similar to a query **and** reachable from a seed node within a bounded
number of graph hops. Executes one parameterized SQL statement (recursive CTE
+ pgvector distance predicate) and hydrates the results into typed Tortoise
model instances.

## Soft-delete awareness

When the node model (or the edge model) projects a `deleted_at` column — as a
field of that name (for example by inheriting `SoftDeleteModel`), or as
another field mapped onto it
(`removed_at = fields.DatetimeField(source_field="deleted_at")`) — the CTE
anchor, the recursive step and the edge join additionally require
`<column> IS NULL`, so soft-deleted nodes and edges are neither returned nor
walked through. The rule keys on the **column**, not the field name, so it is
the same rule `distinct_on()` applies. Models without the column are unaffected
(identical SQL).

## Namespace scoping

Pass `namespace=...` to scope the search to a tenant. When the node model or
the edge model projects a `namespace` column — a field of that name, or another
field mapped onto it (`tenant = fields.CharField(source_field="namespace")`) —
the CTE anchor, the recursive step (edge and reached node) and the final result
query add a parameterized `<alias>.<column> = $N` predicate. The namespace value
is bound as a `$N` parameter, never interpolated; a blank value raises
`GraphTraversalError` at construction. Models without a `namespace` column keep
the exact SQL they generated before (byte-identical, no extra parameter).

## Depth warning

When any returned hit reaches `DEPTH_WARN_THRESHOLD` (`5`) hops (its `hops`
field is the hop count from the seed), `search()` emits a `UserWarning` naming
the operation, the maximum measured hops and the hop-depth guidance in
[performance](../guides/performance.md#depth-limiting). Shallower results are
silent and the existing `max_hops=2` default is unchanged.

## Import

```python
from tortoise_extended import GraphVectorSearch, GraphVectorHit
```

## Constructor

```python
GraphVectorSearch(
    node_model: type[Model],
    edge_model: type[Model],
    *,
    query_vector: list[float] | str,
    seed_id: int | str | UUID,
    vector_field: str = "embedding",
    max_hops: int = 2,
    direction: str = "both",
    edge_type: str | None = None,
    distance_metric: str = "l2",
    max_results: int = 20,
    min_distance: float | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    node_key: str | None = None,
    namespace: str | None = None,
)
```

Raises `GraphTraversalError` for unsupported `distance_metric` (`"l2"`,
`"cosine"`, `"inner_product"`) or `direction` (`"outgoing"`, `"incoming"`,
`"both"`), for a `vector_field` that does not exist on the node model, for
unknown `source_field`/`target_field`, for an invalid `node_key`
(unprojectable, or not a UUID field when both edge endpoints derive from
`UUIDField`; the default is the node model's primary-key attribute), and for a
blank `namespace`.

## Methods

### search

```python
await search.search() -> list[GraphVectorHit[Model]]
```

Execute the single-query search. Returns typed hits ordered by similarity
(best first). `GraphVectorHit` is a `msgspec.Struct` with:

| Field      | Type            | Meaning                                             |
|------------|-----------------|-----------------------------------------------------|
| `node`     | the node model  | Hydrated Tortoise model instance (fully typed)      |
| `distance` | `float`         | L2/cosine distance, or positive inner product       |
| `hops`     | `int`           | Graph hops from the seed (0 = the seed itself)      |

The typing layer maps each raw row's DB column names back to model field names
and hydrates via `Model._init_from_db`, so `hit.node` is a real, typed model
instance — not a dict.

## Usage

```python
from tortoise_extended import GraphVectorSearch

results = await GraphVectorSearch(
    node_model=Entity,
    edge_model=Relationship,
    query_vector=[0.1, 0.2, 0.3],
    seed_id="uuid-of-seed",
    max_hops=2,
    distance_metric="cosine",
    max_results=10,
).search()

for hit in results:
    entity: Entity = hit.node
    print(entity.title, f"distance={hit.distance:.3f}", f"hops={hit.hops}")
```

## Notes

- **Requires PostgreSQL** with the `vector` extension; the module is skipped in
  non-PG test runs.
- Edge model must declare `source_id` / `target_id` (customizable via
  `source_field` / `target_field`). An `is_bidirectional` boolean column is
  optional — it is detected and used only when present.
- The node join column is resolved once through the shared `node_key`
  validator: the model's primary-key attribute by default, or the field named
  by `node_key` (must be projectable, and a UUID field when both edge endpoints
  derive from `UUIDField`; `node_key="uid"` for a `UnifiedNode`-style model).
  Node hydration and the seed id use the resolved key, not a hardcoded column.
- `min_distance` semantics follow `HybridSearch`: distance `<=` threshold for
  `l2`/`cosine`, inner product `>=` threshold for `inner_product`.
- Uses raw SQL via `connections.get("default")` — requires initialized
  Tortoise ORM. All values are bound as query parameters (`$1`–`$7`), never
  interpolated.
- The vector predicate runs over reachable nodes only (the recursive CTE
  bounds the work), so it scales to huge graphs better than fetch-then-filter
  in Python.

## Via the `Graph` facade

`Graph.search()` wraps this builder with models instead of table names and
returns the same `GraphVectorHit` structs — ordered by distance, `hops` counted
from the seed:

```python
from tortoise_extended import Graph, GraphVectorHit

graph = Graph(Entity, Relationship, namespace="shop")
hits: list[GraphVectorHit[Entity]] = await graph.search(
    [0.1, 0.2, 0.3], seed=anchor, k=5, metric="cosine", max_hops=2
)
```

`seed` is required: the search is graph-scoped by construction, so there is no
seedless (vector-only) mode on the facade.

## Edge vectors

A pgvector column may live on an `Edge` subclass (the recipe is a plain
`VectorField` on the edge model — `Edge` itself stays not soft-delete-capable):

```python
from tortoise import fields
from tortoise_extended import VectorField
from tortoise_extended.models import Edge


class Relationship(Edge):
    embedding = VectorField(dimensions=1536)

    class Meta:
        table = "relationships"
```

`edge_vector_scores` is the opt-in helper that scores the edges **incident to
one node** (where `source_id` or `target_id` equals the node) by cosine
distance to a query vector, in one parameterized queryset query (no raw SQL):

```python
from tortoise_extended.expressions.graph_vector_search import edge_vector_scores

scores = await edge_vector_scores(
    Relationship,
    node_id=anchor.pk,
    query_embedding=[0.1, 0.2, 0.3],
    limit=10,
)
# [(edge_pk, cosine_distance), ...] — closest (smallest distance) first
for edge_id, distance in scores:
    print(edge_id, distance)
```

### Signature

```python
async def edge_vector_scores(
    edge_model: type[Model],
    *,
    node_id: UUID,
    query_embedding: Sequence[float],
    field: str = "embedding",
    limit: int = 10,
    namespace: str | None = None,
    using_db: BaseDBAsyncClient | None = None,
) -> list[tuple[UUID, float]]
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `edge_model` | `type[Model]` | — | Edge model declaring `source_id` / `target_id` endpoint columns and the vector field |
| `node_id` | `UUID` | — | Endpoint value; matches edges whose source **or** target equals it |
| `query_embedding` | `Sequence[float]` | — | Dense query vector |
| `field` | `str` | `"embedding"` | Declared `VectorField` or `SparseVectorField` column on the edge model |
| `limit` | `int` | `10` | Maximum rows returned; integer `>= 1` (`bool` rejected) |
| `namespace` | `str \| None` | `None` | Tenant namespace, applied only when the edge model projects a `namespace` column |
| `using_db` | `BaseDBAsyncClient \| None` | `None` | Optional DB connection |

### Notes

- The annotation is the pgvector **cosine distance** (`<=>`, i.e.
  `1 - cosine_similarity` — `0` for parallel vectors, `2` for opposite),
  ordered ascending so the most similar edges come first.
- Rows whose vector column is `NULL` are excluded, so every returned distance
  is a float.
- **Soft-delete awareness:** when the edge model projects a `deleted_at`
  column, soft-deleted edges are excluded (`<column> IS NULL`), using the same
  column-based rule as `SoftDeleteQuerySet`; an edge model without the column
  is unaffected.
- **Namespace scoping:** applied only when the edge model projects a
  `namespace` column; the value is bound as a query parameter.
- `GraphError` is raised when `limit` is not an integer `>= 1`, `field` is not
  a declared field of the edge model, `field` is not a `VectorField` /
  `SparseVectorField`, or the edge model lacks the `source_id` / `target_id`
  endpoint columns.
- Purely additive: existing `GraphTraversal` / `GraphVectorSearch` SQL is
  unchanged.
- Import from `tortoise_extended.expressions.graph_vector_search`; the helper
  is not re-exported at the package root.

## See also

- [Hybrid Retriever](hybrid-retriever.md) — composes this builder with `HybridSearch` and
  `GraphTraversal` into one fused, hydrated retrieval call
