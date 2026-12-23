# Hybrid Retriever

One-call retrieval over hybrid search, graph vector search and graph neighbors —
composed from the existing builders and fused into typed hits. Adds no SQL of
its own.

`HybridRetriever` runs up to three branches, in fixed order, and merges them:

1. **`hybrid`** — always: `HybridSearch.search` (pgvector distance + optional
   `ts_rank_cd` full-text ranking).
2. **`graph_vector`** — only when a persisted `seed` is supplied and an
   `edge_model` was configured: `GraphVectorSearch.search` (vector-similar
   nodes reachable from the seed within `max_hops`).
3. **`graph_neighbors`** — only when a persisted `seed` is supplied and an
   `edge_model` was configured: `GraphTraversal.neighbors` (bounded graph
   expansion, no vector predicate).

Non-empty branch score lists are fused (reciprocal rank fusion by default,
weighted score fusion, or a custom callable), then the fused keys are hydrated
in one `filter(<node_key>__in=...)` query and returned as `RetrieverHit`
structs. An optional `reranker` runs on the hydrated fused order before
truncation to `max_results`.

## Import

```python
from tortoise_extended import HybridRetriever, RetrieverHit
```

## Constructor

```python
HybridRetriever(
    model: type[Model],
    *,
    vector_field: str = "embedding",
    text_field: str = "description",
    tsvector_field: str | None = None,
    distance_metric: str = "cosine",
    vector_weight: float = 0.7,
    text_weight: float = 0.3,
    fts_language: str = "english",
    edge_model: type[Model] | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    edge_type_field: str = "edge_type",
    node_key: str | None = None,
    namespace: str | None = None,
    fusion: str | Callable = "rrf",
    fusion_k: float = 60.0,
    normalization: str = "minmax",
    weights: Sequence[float] | None = None,
    reranker: Callable | None = None,
)
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `model` | `type[Model]` | Required | Node/row model to retrieve |
| `vector_field` | `str` | `"embedding"` | `VectorField` column on `model` |
| `text_field` | `str` | `"description"` | Text field for FTS in the hybrid branch |
| `tsvector_field` | `str \| None` | `None` | tsvector column (auto: `{text_field}_tsv`) |
| `distance_metric` | `str` | `"cosine"` | `"cosine"`, `"l2"`, or `"inner_product"` |
| `vector_weight` | `float` | `0.7` | Vector weight in the hybrid branch's combined score |
| `text_weight` | `float` | `0.3` | Text weight in the hybrid branch's combined score |
| `fts_language` | `str` | `"english"` | PostgreSQL text-search configuration (built-in regconfig allowlist) |
| `edge_model` | `type[Model] \| None` | `None` | Edge model; required for the graph branches and for `search(seed=...)` |
| `source_field` | `str` | `"source_id"` | Edge field holding the source node id |
| `target_field` | `str` | `"target_id"` | Edge field holding the target node id |
| `edge_type_field` | `str` | `"edge_type"` | Only `"edge_type"` is supported — the composed graph builders filter that literal column; any other value raises `HybridSearchError` |
| `node_key` | `str \| None` | `None` | Node field to join/hydrate on (default: the model's primary-key attribute); must be projectable, and a UUID field for UUID-endpoint edge models |
| `namespace` | `str \| None` | `None` | Optional tenant namespace forwarded to the composed `HybridSearch`, `GraphTraversal` and `GraphVectorSearch` builders; each scopes to its model's `namespace` column when one exists. A blank value raises `HybridSearchError` |
| `fusion` | `str \| Callable` | `"rrf"` | `"rrf"`, `"weighted"`, or a callable receiving the branch score lists and returning `(key, score)` pairs |
| `fusion_k` | `float` | `60.0` | RRF smoothing constant (validated by `reciprocal_rank_fusion` at search time) |
| `normalization` | `str` | `"minmax"` | Weighted-fusion normalization: `"minmax"`, `"zscore"`, or `"none"` |
| `weights` | `Sequence[float] \| None` | `None` | Per-branch weights for `"weighted"` fusion, aligned with the **non-empty** branches at search time |
| `reranker` | `Callable \| None` | `None` | Optional hook on the hydrated fused hits before truncation |

The constructor eagerly builds one `HybridSearch` (validating the fields,
`distance_metric`, `fts_language` and `namespace`), resolves the node key
through the shared `node_key_column` validator (storing the field name and its
row column), and — when `edge_model` is given — eagerly builds a `GraphTraversal`
(validating the edge fields and the `node_key` UUID rule against UUID
endpoints). The `namespace` is forwarded to both composed builders and to each
per-search `GraphVectorSearch`.

## Result struct

`RetrieverHit` is a `msgspec.Struct` generic over the model type:

```python
class RetrieverHit[ModelT: Model](msgspec.Struct):
    node: ModelT
    score: float
    distance: float | None = None
    hops: int | None = None
    sources: tuple[str, ...] = ()
```

| Field | Type | Meaning |
|-------|------|---------|
| `node` | `ModelT` | Hydrated Tortoise model instance |
| `score` | `float` | Fused higher-is-better score from the configured fusion |
| `distance` | `float \| None` | `HybridSearch` row's `distance` when the key came from `hybrid`; otherwise the `GraphVectorSearch` hit's `distance`; `None` for neighbor-only hits |
| `hops` | `int \| None` | `GraphVectorSearch` hit's `hops` when the key came from `graph_vector`; otherwise the neighbor's `hops`; `None` for hybrid-only hits |
| `sources` | `tuple[str, ...]` | Branch labels that produced the key, in the fixed order `("hybrid", "graph_vector", "graph_neighbors")` |

## Methods

### search

```python
await retriever.search(
    query_vector: list[float] | str,
    query_text: str | None = None,
    *,
    seed: Model | None = None,
    max_hops: int = 2,
    max_results: int = 20,
    min_distance: float | None = None,
    filters: Mapping[str, Any] | None = None,
    edge_type: str | None = None,
    direction: str = "both",
) -> list[RetrieverHit[Model]]
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `query_vector` | `list[float] \| str` | Required | Query embedding (float list or pgvector literal string such as `"[0.1,0.2]"`) |
| `query_text` | `str \| None` | `None` | Text query for the hybrid branch's FTS (`None` = vector-only hybrid branch) |
| `seed` | `Model \| None` | `None` | Persisted node the graph branches start from; requires `edge_model` |
| `max_hops` | `int` | `2` | Maximum graph traversal depth (`graph_vector` and `graph_neighbors`) |
| `max_results` | `int` | `20` | Branch query limit and final hit limit |
| `min_distance` | `float \| None` | `None` | Distance threshold for the vector branches (`None` = no filter) |
| `filters` | `Mapping[str, Any] \| None` | `None` | General filters (model field name -> scalar, tuple/list or `"<field>__in"` key). Forwarded to the `HybridSearch` branch as parameterized SQL predicates and applied to the hydrated fused hits so graph-branch results honour the same contract; unknown fields/operators and invalid values raise `HybridSearchError` |
| `edge_type` | `str \| None` | `None` | Edge-type filter for the graph branches (`None` = all types) |
| `direction` | `str` | `"both"` | `"outgoing"`, `"incoming"`, or `"both"` for the graph branches |

Returns hydrated `RetrieverHit` structs in fused order (or the reranker's
order), truncated to `max_results`. Fused keys whose rows vanished before
hydration are skipped.

## Branches

Branches run sequentially in this fixed order; every branch composes an
existing builder (no new SQL):

| Branch | Label | Runs when | Key | Score (higher = better) | Metadata |
|--------|-------|-----------|-----|--------------------------|----------|
| hybrid | `"hybrid"` | always | row value at the resolved node-key row column | row `combined_score` | `distance` from the row |
| graph vector | `"graph_vector"` | `seed` is given and `edge_model` configured | `getattr(hit.node, node_key_field)` | `hit.distance` for `inner_product`, else `-hit.distance` | `distance`, `hops` from the hit |
| graph neighbors | `"graph_neighbors"` | `seed` is given and `edge_model` configured | `NeighborNode.id` | `-float(hops)` | `hops` |

A `seed` passed without `edge_model` raises `HybridSearchError`. The seed is
validated: it must be an instance of the bound `model`, be persisted
(`_saved_in_db is True`), and have a non-`None` value on the resolved node-key
field — otherwise `HybridSearchError`.

## Fusion

The non-empty branch score lists are collected in the fixed branch order
(`hybrid`, `graph_vector`, `graph_neighbors`). If none is non-empty, `search`
returns `[]`.

- **`"rrf"`** (default) — `reciprocal_rank_fusion([[key for key, _ in sl] for sl
  in score_lists], k=fusion_k)`. Order-only fusion; `fusion_k <= 0` raises
  `ValueError` from the fusion helper at search time.
- **`"weighted"`** — `weighted_score_fusion(score_lists, weights=weights,
  normalization=normalization)`. `weights` align positionally with the
  **non-empty** lists present at search time — the count changes when `seed`
  is omitted (one list) versus supplied (two or three lists). A length mismatch
  raises `ValueError` from the fusion helper at search time. `normalization`
  is validated at construction (`"minmax"`, `"zscore"`, `"none"`), but the
  fused scale only makes sense over compatible inputs — see
  [Fusion](fusion.md).
- **custom callable** — receives
  `Sequence[Sequence[tuple[Hashable, float]]]` (the non-empty branch lists, in
  fixed order) and must return `(key, score)` pairs with `int`/`float` scores;
  any other return raises `HybridSearchError`.

## General filters

`filters` accepts the same mapping as
[`HybridSearch.search`](hybrid-search.md#general-filters): model field names mapped to a
scalar (equality; `None` -> `IS NULL`) or a tuple/list (or `"<field>__in"` key) for a
parameterized `__in` predicate. They are pushed into the composed `HybridSearch` branch
as numbered SQL parameters and also enforced in Python on the hydrated fused hits, so
results produced only by the graph branches obey the same predicate. Unknown fields,
operators other than `__in`, and non-scalar values raise `HybridSearchError`. Omitting
`filters` leaves both the SQL and the returned hits unchanged.

## Reranker hook

```python
def reranker(hits: list[RetrieverHit[Model]]) -> Sequence[RetrieverHit[Model]]: ...
```

When configured, the reranker receives the hydrated hits in fused order
**before** truncation, and the returned sequence becomes the new order (then
truncated to `max_results`). Non-`RetrieverHit` items in the result raise
`HybridSearchError`. Without a reranker the fused order is truncated directly.

## Hydration

The unique fused keys are fetched with one
`await model.filter(**{f"{node_key_field}__in": keys})` query and mapped back
by `getattr(node, node_key_field)`. Each fused key produces one `RetrieverHit`
in fused order (skipping keys whose rows no longer exist), with:

- `score` — the fused score;
- `distance` — the hybrid row's `distance` when present, else the graph-vector
  hit's `distance`;
- `hops` — the graph-vector hit's `hops` when present, else the neighbor's
  `hops`;
- `sources` — the branch labels that produced the key, in the fixed order
  `("hybrid", "graph_vector", "graph_neighbors")`.

## Usage

```python
from tortoise_extended import HybridRetriever, RetrieverHit

retriever = HybridRetriever(
    Entity,
    vector_field="embedding",
    text_field="description",
    edge_model=Relationship,
)

hits: list[RetrieverHit[Entity]] = await retriever.search(
    [0.1, 0.2, 0.3],
    query_text="machine learning",
    seed=anchor,
    max_hops=2,
    max_results=10,
)

for hit in hits:
    entity: Entity = hit.node
    print(
        entity.name,
        f"score={hit.score:.3f}",
        f"distance={hit.distance}",
        f"hops={hit.hops}",
        hit.sources,
    )

# Vector-only, no graph branches (no seed):
vector_hits = await retriever.search([0.1, 0.2, 0.3], max_results=5)

# Weighted fusion with a reranker:
from tortoise_extended import diversity_rerank

weighted = HybridRetriever(
    Entity,
    edge_model=Relationship,
    fusion="weighted",
    weights=[0.5, 0.3, 0.2],
    reranker=lambda hits: diversity_rerank(
        hits,
        relevance=lambda hit: hit.score,
        similarity=lambda a, b: 0.0,
        key=lambda hit: hit.node.pk,
        max_results=10,
    ),
)
```

## Validation errors

- **`HybridSearchError`** at construction:
  - unsupported `distance_metric` / `fts_language`, unknown
    `vector_field`/`text_field`, or a blank `namespace` (raised by the composed
    `HybridSearch`);
  - unsupported `fusion` (must be `"rrf"`, `"weighted"`, or callable);
  - unsupported `normalization` (must be `"minmax"`, `"zscore"`, or `"none"`);
  - any `edge_type_field` other than `"edge_type"`.
- **`GraphTraversalError`** at construction: unknown `source_field` /
  `target_field` on the edge model, or an invalid `node_key` (not projectable,
  or a non-UUID field against UUID-endpoint edges — pass `node_key="uid"` for a
  `UnifiedNode`-style model).
- **`HybridSearchError`** at search time:
  - `seed` given without `edge_model`;
  - `seed` is not an instance of the bound model, is unpersisted, or has no
    value on the resolved node-key field;
  - `filters` names an unknown field, uses an operator other than `__in`, or
    carries an invalid value (empty `__in` list, `None` inside a list,
    non-scalar);
  - a custom fusion callable returns non-pair entries, a `None` key, or
    non-numeric scores;
  - the reranker returns a non-`RetrieverHit` item.
- **`GraphTraversalError`** at search time: the graph builders reject
  `direction`, `edge_type`, `node_key`, or `max_hops` (e.g. `edge_type` set on
  an edge model without an `edge_type` field).
- **`ValueError`** at search time from the fusion helpers: `fusion_k <= 0`
  (RRF) or `weights` not aligned with the non-empty branches (weighted).

## Notes

- **No new SQL / no raw-SQL duplication.** Every branch calls the existing
  `HybridSearch`, `GraphVectorSearch` or `GraphTraversal` builder; hydration
  is an ordinary Tortoise `filter()`; fusion is pure Python.
- **Soft-delete awareness is inherited** from the composed builders. When the
  node model (or the edge model) projects a `deleted_at` column — as a field
  of that name or as another field mapped onto it
  (`removed_at = fields.DatetimeField(source_field="deleted_at")`) — the
  hybrid, graph-vector and neighbor branches hide soft-deleted nodes and
  edges exactly like `SoftDeleteQuerySet`; the hydration `filter()` runs
  through the model's queryset (including soft-delete filtering where the base
  applies it). Models without the column are unaffected.
- **Namespace awareness is inherited** from the composed builders: pass
  `namespace=...` and each branch scopes to its model's `namespace` column
  when one exists (a field of that name or mapped via `source_field="namespace"`);
  models without the column keep their SQL unchanged.
- **General filters** are forwarded to the composed `HybridSearch` branch as
  numbered SQL parameters and applied to the hydrated fused hits in Python (see
  [General filters](#general-filters)); omitting them leaves SQL and results
  unchanged.
- **`node_key` is never auto-selected**: the default is the model's
  primary-key attribute; a `UnifiedNode`-style model must pass
  `node_key="uid"` (the shared validator raises `GraphTraversalError`
  otherwise when the edge endpoints are UUID fields).
- **`edge_type_field`**: the composed `GraphVectorSearch` / `GraphTraversal`
  builders filter the literal `edge_type` column only, so a non-default
  `edge_type_field` is rejected at construction rather than silently ignored.
- Requires PostgreSQL with pgvector (plus `tsvector` columns for the hybrid
  text branch) and an initialized Tortoise ORM connection.

## See also

- [Hybrid Search](hybrid-search.md) — the `hybrid` branch builder
- [Graph Vector Search](graph-vector-search.md) — the `graph_vector` branch builder
- [Graph Traversal](graph-traversal.md) — the `graph_neighbors` branch builder
- [Fusion](fusion.md) — RRF, weighted score fusion and diversity re-ranking
