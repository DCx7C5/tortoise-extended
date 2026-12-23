"""Single-call hybrid retriever: vector + FTS + graph + fusion, composed.

:class:`HybridRetriever` wires the existing search builders into one
retrieval call. It adds no SQL of its own — every branch is a call to an
existing builder, and their results are fused and hydrated for you:

1. ``hybrid`` — always runs
   :meth:`~tortoise_extended.expressions.hybrid_search.HybridSearch.search`
   (pgvector distance + optional full-text ranking).
2. ``graph_vector`` — only when a persisted ``seed`` is supplied and an
   ``edge_model`` was configured: runs
   :meth:`~tortoise_extended.expressions.graph_vector_search.GraphVectorSearch.search`
   (vector-similar nodes reachable from the seed within ``max_hops``).
3. ``graph_neighbors`` — only when a persisted ``seed`` is supplied and an
   ``edge_model`` was configured: runs
   :meth:`~tortoise_extended.expressions.graph_traversal.GraphTraversal.neighbors`
   (bounded graph expansion, no vector predicate).

Every branch produces higher-is-better scores: ``HybridSearch``'s
``combined_score``; the negated distance from ``GraphVectorSearch`` (the
positive inner product for ``inner_product``); and ``-hops`` from
``GraphTraversal``. The non-empty branch score lists are fused in the fixed
order above with rank fusion (RRF, the default), weighted score fusion, or a
callable, then the fused keys are hydrated with one
``filter(<node_key>__in=...)`` query and returned as :class:`RetrieverHit`
structs. An optional ``reranker`` runs over the hydrated fused order before
truncation to ``max_results``.

Soft-delete awareness is inherited from the composed builders: when the node
model (or the edge model) projects a ``deleted_at`` column — as a field of
that name, or as another field mapped onto it
(``removed_at = fields.DatetimeField(source_field="deleted_at")``) — the
``HybridSearch``, ``GraphVectorSearch`` and ``GraphTraversal`` branches hide
soft-deleted rows and edges exactly as ``SoftDeleteQuerySet`` does. Models
without the column are unaffected and generate unchanged SQL.

Namespace scoping is inherited the same way: passing ``namespace=...`` forwards
the value to the composed ``HybridSearch``, ``GraphTraversal`` and
``GraphVectorSearch`` builders, each of which adds a parameterized
``<column> = $N`` predicate when its model projects a ``namespace`` column and
keeps its SQL byte-identical otherwise. A blank namespace raises
``HybridSearchError`` at construction.

General filters are accepted on :meth:`HybridRetriever.search`: they are
forwarded to the composed ``HybridSearch`` branch as parameterized SQL
predicates (the only composed builder that pushes them into SQL) and applied
to the hydrated fused hits so graph-branch results honour the same contract.
Keys are model field names, scalars are equality predicates (``None`` becomes
``IS NULL``) and tuples/lists (or ``"<field>__in"`` keys) are parameterized
``__in`` predicates; unknown fields/operators raise ``HybridSearchError`` and
omitting ``filters`` leaves the SQL and results unchanged.

``edge_type_field`` is accepted for signature parity with
:class:`~tortoise_extended.expressions.graph.Graph`, but the composed
``GraphVectorSearch`` / ``GraphTraversal`` builders filter the literal
``edge_type`` column only: any value other than ``"edge_type"`` is rejected
with :class:`~tortoise_extended.exceptions.HybridSearchError` at construction
instead of being silently ignored.

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended import HybridRetriever

    retriever = HybridRetriever(
        Entity,
        vector_field="embedding",
        text_field="description",
        edge_model=Relationship,
    )

    hits = await retriever.search(
        [0.1, 0.2, 0.3],
        query_text="machine learning",
        seed=anchor,
        max_hops=2,
        max_results=10,
    )

    for hit in hits:
        node: Entity = hit.node
        print(node.name, hit.score, hit.distance, hit.hops, hit.sources)
"""

from collections.abc import Callable, Hashable, Mapping, Sequence
from typing import Literal, cast
from uuid import UUID

import msgspec
from tortoise.models import Model

from tortoise_extended._types import RowMapping, RowValue
from tortoise_extended.exceptions import HybridSearchError
from tortoise_extended.expressions._node_key import node_key_column as _node_key_column
from tortoise_extended.expressions.fusion import (
    reciprocal_rank_fusion,
    scores_from_hybrid_rows,
    weighted_score_fusion,
)
from tortoise_extended.expressions.graph_traversal import GraphTraversal
from tortoise_extended.expressions.graph_vector_search import (
    GraphVectorHit,
    GraphVectorSearch,
)
from tortoise_extended.expressions.hybrid_search import (
    HybridFilters,
    HybridSearch,
    hybrid_filter_matches,
)

__all__ = ["HybridRetriever", "RetrieverHit"]

#: Fixed branch labels reported in :attr:`RetrieverHit.sources`, best order.
_SOURCE_LABELS: tuple[str, ...] = ("hybrid", "graph_vector", "graph_neighbors")


class RetrieverHit[ModelT: Model](msgspec.Struct):
    """One fused retrieval hit: a hydrated node plus its retrieval metadata.

    Attributes:
        node: The hydrated Tortoise model instance (typed via ``ModelT``).
        score: Fused higher-is-better score produced by the configured fusion.
        distance: Vector distance/metadata when a vector branch produced the
            key — the ``HybridSearch`` row's ``distance`` first, else the
            ``GraphVectorSearch`` hit's ``distance``.
        hops: Graph hop count when a graph branch produced the key — the
            ``GraphVectorSearch`` hit's ``hops`` first, else the neighbor's
            ``hops``.
        sources: Branch labels that produced the key, in the fixed order
            ``("hybrid", "graph_vector", "graph_neighbors")``.
    """

    node: ModelT
    score: float
    distance: float | None = None
    hops: int | None = None
    sources: tuple[str, ...] = ()


type FusionMode = Literal["rrf", "weighted"]
"""String fusion strategies accepted by :class:`HybridRetriever`."""

type Normalization = Literal["minmax", "zscore", "none"]
"""Normalization modes accepted by :func:`weighted_score_fusion`."""

type FusionFn = Callable[
    [Sequence[Sequence[tuple[Hashable, float]]]],
    Sequence[tuple[Hashable, float]],
]
"""Custom fusion callable: branch score lists -> fused ``(key, score)`` pairs."""

type RerankerFn[ModelT: Model] = Callable[
    [list[RetrieverHit[ModelT]]],
    Sequence[RetrieverHit[ModelT]],
]
"""Custom reranker: hydrated fused hits -> reordered ``RetrieverHit`` items."""


class HybridRetriever[ModelT: Model]:
    """One-call retrieval over hybrid search, graph vector search and neighbors.

    Composes :class:`~tortoise_extended.expressions.hybrid_search.HybridSearch`,
    :class:`~tortoise_extended.expressions.graph_vector_search.GraphVectorSearch`
    and :class:`~tortoise_extended.expressions.graph_traversal.GraphTraversal`
    with the fusion helpers in
    :mod:`~tortoise_extended.expressions.fusion`; it adds no SQL. The node
    join key is resolved once with the shared ``node_key`` validator (the
    primary-key attribute by default; pass ``node_key="uid"`` for a
    ``UnifiedNode``-style model, which is never auto-selected).

    :param model: The Tortoise ORM model to retrieve (nodes / rows).
    :param vector_field: Name of the ``VectorField`` column (default:
        ``"embedding"``).
    :param text_field: Name of the text field for FTS (default:
        ``"description"``).
    :param tsvector_field: Name of the tsvector column (default:
        ``{text_field}_tsv``).
    :param distance_metric: ``"cosine"``, ``"l2"``, or ``"inner_product"``.
    :param vector_weight: Weight for vector similarity in the hybrid branch
        (default: 0.7).
    :param text_weight: Weight for text ranking in the hybrid branch
        (default: 0.3).
    :param fts_language: PostgreSQL text-search configuration name (default:
        ``"english"``).
    :param edge_model: Optional edge model. Required to enable the graph
        branches (``graph_vector`` and ``graph_neighbors``) and to pass a
        ``seed`` to :meth:`search`.
    :param source_field: Edge field holding the source node id (default:
        ``"source_id"``).
    :param target_field: Edge field holding the target node id (default:
        ``"target_id"``).
    :param edge_type_field: Only ``"edge_type"`` is supported: the composed
        ``GraphVectorSearch`` / ``GraphTraversal`` builders filter the literal
        ``edge_type`` column, so any other value raises
        :class:`~tortoise_extended.exceptions.HybridSearchError`.
    :param node_key: Node field to join on (default: the model's primary-key
        attribute). Must be projectable; against a UUID-endpoint edge model it
        must also be a UUID field.
    :param namespace: Optional tenant namespace forwarded to the composed
        ``HybridSearch``, ``GraphTraversal`` and ``GraphVectorSearch``
        builders. Each builder scopes to its model's ``namespace`` column when
        one exists and keeps its SQL unchanged otherwise. A blank namespace
        raises ``HybridSearchError``.
    :param fusion: ``"rrf"`` (reciprocal rank fusion, default), ``"weighted"``
        (weighted score fusion), or a callable receiving the non-empty branch
        score lists and returning ``(key, score)`` pairs.
    :param fusion_k: RRF smoothing constant (default ``60.0``); validated by
        :func:`~tortoise_extended.expressions.fusion.reciprocal_rank_fusion`
        at search time.
    :param normalization: ``"minmax"`` (default), ``"zscore"``, or ``"none"``
        for weighted score fusion.
    :param weights: Per-branch weights for weighted score fusion, aligned
        positionally with the non-empty branches present at search time;
        validated by
        :func:`~tortoise_extended.expressions.fusion.weighted_score_fusion`
        at search time.
    :param reranker: Optional callable receiving the hydrated hits in fused
        order before truncation, returning ``RetrieverHit`` items.
    :raises HybridSearchError: If the hybrid search configuration, node key,
        ``edge_type_field``, ``namespace``, ``fusion`` or ``normalization`` is
        invalid.
    :raises GraphTraversalError: If the edge model is missing the configured
        source/target fields or ``node_key`` is not projectable (or not a UUID
        field for a UUID-endpoint edge model).

    Usage (illustrative; needs async context + configured DB)::

        retriever = HybridRetriever(
            Entity,
            edge_model=Relationship,
            fusion="weighted",
            weights=[0.5, 0.3, 0.2],
        )

        hits = await retriever.search(
            [0.1, 0.2, 0.3],
            query_text="machine learning",
            seed=anchor,
        )
    """

    def __init__(
        self,
        model: type[ModelT],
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
        fusion: str | FusionFn = "rrf",
        fusion_k: float = 60.0,
        normalization: str = "minmax",
        weights: Sequence[float] | None = None,
        reranker: RerankerFn[ModelT] | None = None,
    ) -> None:
        self._model = model
        self._vector_field = vector_field
        self._distance_metric = distance_metric
        self._source_field = source_field
        self._target_field = target_field
        self._edge_model = edge_model
        self._namespace = namespace
        self._hybrid = HybridSearch(
            model,
            vector_field=vector_field,
            text_field=text_field,
            tsvector_field=tsvector_field,
            distance_metric=distance_metric,
            vector_weight=vector_weight,
            text_weight=text_weight,
            fts_language=fts_language,
            namespace=namespace,
        )
        resolved_key, _ = _node_key_column(
            model,
            node_key,
            edge_model=edge_model,
            source_field=source_field,
            target_field=target_field,
        )
        self._node_key_field = resolved_key
        self._node_key_row_column = model._meta.fields_db_projection[resolved_key]
        self._traversal: GraphTraversal | None = None
        if edge_model is not None:
            self._traversal = GraphTraversal(
                model,
                edge_model,
                source_field=source_field,
                target_field=target_field,
                node_key=resolved_key,
                namespace=namespace,
            )
        if edge_type_field != "edge_type":
            raise HybridSearchError(
                f"Unsupported edge_type_field {edge_type_field!r}; the composed "
                "GraphVectorSearch and GraphTraversal builders filter the "
                "literal 'edge_type' column, so only 'edge_type' is supported."
            )
        self._fusion: FusionMode | FusionFn = _resolve_fusion(fusion)
        self._fusion_k = fusion_k
        self._normalization: Normalization = _resolve_normalization(normalization)
        self._weights: list[float] | None = (
            list(weights) if weights is not None else None
        )
        self._reranker = reranker

    def _require_seed(self, seed: ModelT) -> int | str | UUID:
        """Validate *seed* and return its resolved node-key value.

        :raises HybridSearchError: If *seed* is not an instance of the bound
            model, is unpersisted (``_saved_in_db is not True``), or has no
            value on the resolved node-key field.
        """
        if not isinstance(seed, self._model):
            raise HybridSearchError(
                f"seed is a {type(seed).__name__}, not a "
                f"{self._model.__name__}: this retriever is bound to "
                f"{self._model.__name__} nodes."
            )
        if seed._saved_in_db is not True:
            raise HybridSearchError("seed is unpersisted: save it before using it.")
        seed_key = getattr(seed, self._node_key_field, None)
        if seed_key is None:
            raise HybridSearchError(
                f"seed is unpersisted or has no {self._node_key_field!r} "
                "value: save it before using it."
            )
        return cast(int | str | UUID, seed_key)

    def _fuse(
        self, score_lists: list[list[tuple[Hashable, float]]]
    ) -> list[tuple[Hashable, float]]:
        """Fuse the non-empty branch score lists in fixed branch order."""
        if self._fusion == "rrf":
            rankings = [[key for key, _ in scores] for scores in score_lists]
            return reciprocal_rank_fusion(rankings, k=self._fusion_k)
        if self._fusion == "weighted":
            return weighted_score_fusion(
                score_lists,
                weights=self._weights,
                normalization=self._normalization,
            )
        return _coerce_fused_pairs(self._fusion(score_lists))

    async def _assemble(
        self,
        fused: Sequence[tuple[Hashable, float]],
        *,
        produced: Mapping[str, set[Hashable]],
        hybrid_distances: Mapping[Hashable, float],
        graph_vector_meta: Mapping[Hashable, tuple[float, int]],
        neighbor_hops: Mapping[Hashable, int],
        max_results: int,
        filters: HybridFilters | None = None,
    ) -> list[RetrieverHit[ModelT]]:
        """Hydrate the fused keys in one query and build the result hits."""
        if not fused:
            return []
        unique_keys = list(dict.fromkeys(key for key, _ in fused))
        rows = await self._model.filter(**{f"{self._node_key_field}__in": unique_keys})
        by_key: dict[Hashable, ModelT] = {
            cast(Hashable, getattr(node, self._node_key_field)): node for node in rows
        }
        hits: list[RetrieverHit[ModelT]] = []
        for key, score in fused:
            node = by_key.get(key)
            if node is None:
                continue
            if not hybrid_filter_matches(self._model, node, filters):
                continue
            graph_meta = graph_vector_meta.get(key)
            distance = hybrid_distances.get(key)
            if distance is None and graph_meta is not None:
                distance = graph_meta[0]
            hops = graph_meta[1] if graph_meta is not None else neighbor_hops.get(key)
            sources = tuple(label for label in _SOURCE_LABELS if key in produced[label])
            hits.append(
                RetrieverHit(
                    node=node,
                    score=score,
                    distance=distance,
                    hops=hops,
                    sources=sources,
                )
            )
        if self._reranker is not None:
            hits = _coerce_reranked(self._model, self._reranker(hits))
        return hits[:max_results]

    async def search(
        self,
        query_vector: list[float] | str,
        query_text: str | None = None,
        *,
        seed: ModelT | None = None,
        max_hops: int = 2,
        max_results: int = 20,
        min_distance: float | None = None,
        filters: HybridFilters | None = None,
        edge_type: str | None = None,
        direction: str = "both",
    ) -> list[RetrieverHit[ModelT]]:
        """Run the configured branch set, fuse and hydrate the hits.

        Branch order is fixed: ``hybrid`` always runs; ``graph_vector`` and
        ``graph_neighbors`` run only when *seed* is given and an
        ``edge_model`` was configured. All branches compose the existing
        builders and inherit their soft-delete filtering and namespace
        scoping.

        :param query_vector: Query embedding (list of floats or a pgvector
            string such as ``"[0.1,0.2]"``).
        :param query_text: Text query for FTS (``None`` = vector-only hybrid
            branch).
        :param seed: Persisted node (an instance of the bound model) the graph
            branches start from. Requires ``edge_model`` on the retriever.
        :param max_hops: Maximum graph traversal depth from the seed.
        :param max_results: Maximum number of hits returned (also the branch
            query limits).
        :param min_distance: Optional distance threshold for the vector
            branches (``None`` = no filter).
        :param filters: Optional general filters. They are forwarded to the
            composed ``HybridSearch`` branch as parameterized SQL predicates
            and applied to the hydrated fused hits so graph-branch results
            honour the same contract. Keys are model field names; scalars are
            equality predicates (``None`` becomes ``IS NULL``) and
            tuples/lists (or ``"<field>__in"`` keys) are ``__in`` predicates.
            Unknown fields, other operators and invalid values raise
            ``HybridSearchError``; omitting *filters* changes nothing.
            Each graph branch caps its own rows at *max_results* before the
            Python filter pass, so a selective *filters* mapping can yield fewer
            than *max_results* hits even when further matching graph hits
            exist beyond the branch limit — raise *max_results* to widen the
            candidate set.
        :param edge_type: Optional edge-type filter for the graph branches
            (``None`` = all types).
        :param direction: ``"outgoing"``, ``"incoming"``, or ``"both"`` for the
            graph branches.
        :returns: Hydrated hits in fused order (after the optional reranker),
            truncated to *max_results*. Keys whose rows vanished before
            hydration are skipped.
        :raises HybridSearchError: If *seed* is passed without an
            ``edge_model``, is not an instance of the bound model, is
            unpersisted or has no node-key value; if *filters* names an unknown
            field, an unsupported operator or an invalid value; or if a custom
            fusion or reranker callable returns malformed entries.
        :raises GraphTraversalError: If the graph builders reject the
            configuration (*direction*, *edge_type*, ``node_key``,
            *max_hops*).
        :raises ValueError: From
            :func:`~tortoise_extended.expressions.fusion.reciprocal_rank_fusion`
            (``fusion_k <= 0``) or
            :func:`~tortoise_extended.expressions.fusion.weighted_score_fusion`
            (weights not aligned with the non-empty branches, or an invalid
            normalization).
        """
        seed_id: int | str | UUID | None = None
        if seed is not None:
            if self._edge_model is None:
                raise HybridSearchError(
                    "seed requires an edge_model: configure "
                    "HybridRetriever(..., edge_model=...) to enable the graph "
                    "branches"
                )
            seed_id = self._require_seed(seed)

        node_column = self._node_key_row_column

        # Branch 1 — hybrid (always).
        hybrid_rows = await self._hybrid.search(
            query_vector,
            query_text=query_text,
            max_results=max_results,
            min_distance=min_distance,
            filters=filters,
        )
        hybrid_scores = scores_from_hybrid_rows(hybrid_rows, id_key=node_column)
        hybrid_distances: dict[Hashable, float] = {}
        for row in hybrid_rows:
            key = cast(Hashable, _row_value(row, node_column))
            hybrid_distances[key] = _row_float(row, "distance")

        # Branch 2 — graph_vector (seed + edge model only).
        graph_vector_scores: list[tuple[Hashable, float]] = []
        graph_vector_meta: dict[Hashable, tuple[float, int]] = {}
        if seed_id is not None and self._edge_model is not None:
            graph_hits: list[GraphVectorHit[ModelT]] = await GraphVectorSearch(
                self._model,
                self._edge_model,
                query_vector=query_vector,
                seed_id=seed_id,
                vector_field=self._vector_field,
                max_hops=max_hops,
                direction=direction,
                edge_type=edge_type,
                distance_metric=self._distance_metric,
                max_results=max_results,
                min_distance=min_distance,
                source_field=self._source_field,
                target_field=self._target_field,
                node_key=self._node_key_field,
                namespace=self._namespace,
            ).search()
            for hit in graph_hits:
                key = cast(Hashable, getattr(hit.node, self._node_key_field))
                score = (
                    hit.distance
                    if self._distance_metric == "inner_product"
                    else -hit.distance
                )
                graph_vector_scores.append((key, score))
                graph_vector_meta[key] = (hit.distance, hit.hops)

        # Branch 3 — graph_neighbors (seed + edge model only).
        neighbor_scores: list[tuple[Hashable, float]] = []
        neighbor_hops: dict[Hashable, int] = {}
        if seed_id is not None and self._traversal is not None:
            neighbors = await self._traversal.neighbors(
                seed_id,
                direction=direction,
                edge_type=edge_type,
                max_depth=max_hops,
            )
            for neighbor in neighbors:
                key = cast(Hashable, neighbor.id)
                neighbor_scores.append((key, -float(neighbor.hops)))
                neighbor_hops[key] = neighbor.hops

        score_lists: list[list[tuple[Hashable, float]]] = [
            branch
            for branch in (hybrid_scores, graph_vector_scores, neighbor_scores)
            if branch
        ]
        if not score_lists:
            return []
        fused = self._fuse(score_lists)
        produced: dict[str, set[Hashable]] = {
            "hybrid": {key for key, _ in hybrid_scores},
            "graph_vector": {key for key, _ in graph_vector_scores},
            "graph_neighbors": {key for key, _ in neighbor_scores},
        }
        return await self._assemble(
            fused,
            produced=produced,
            hybrid_distances=hybrid_distances,
            graph_vector_meta=graph_vector_meta,
            neighbor_hops=neighbor_hops,
            max_results=max_results,
            filters=filters,
        )


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _is_callable(value: str | FusionFn) -> bool:
    """Runtime ``callable`` probe (kept out of the caller's narrowing flow)."""
    return callable(value)


def _resolve_fusion(fusion: str | FusionFn) -> FusionMode | FusionFn:
    """Validate *fusion* and return it as a mode literal or a callable."""
    if isinstance(fusion, str):
        if fusion == "rrf" or fusion == "weighted":
            return fusion
        raise HybridSearchError(
            f"Unsupported fusion {fusion!r}; expected 'rrf', 'weighted', or a callable"
        )
    if not _is_callable(fusion):
        raise HybridSearchError(
            f"fusion must be 'rrf', 'weighted', or a callable; "
            f"got {type(fusion).__name__}"
        )
    return fusion


def _resolve_normalization(normalization: str) -> Normalization:
    """Validate *normalization* and narrow it to the accepted literal union."""
    if (
        normalization == "minmax"
        or normalization == "zscore"
        or normalization == "none"
    ):
        return normalization
    raise HybridSearchError(
        f"Unsupported normalization {normalization!r}; "
        "expected 'minmax', 'zscore', or 'none'"
    )


def _coerce_fused_pairs[ItemT](
    raw: Sequence[ItemT],
) -> list[tuple[Hashable, float]]:
    """Validate a custom fusion callable's result as ``(key, score)`` pairs."""
    try:
        entries = list(raw)
    except TypeError as exc:
        raise HybridSearchError(
            "fusion callable must return a sequence of (key, score) pairs; "
            f"got {type(raw).__name__}"
        ) from exc
    fused: list[tuple[Hashable, float]] = []
    for entry in entries:
        if not isinstance(entry, tuple):
            raise HybridSearchError(
                "fusion callable must return (key, score) pairs; "
                f"got {type(entry).__name__}"
            )
        pair = cast(tuple[Hashable, ...], entry)
        if len(pair) != 2:
            raise HybridSearchError(
                "fusion callable must return (key, score) pairs; "
                f"got a {len(pair)}-tuple"
            )
        key, score = pair
        if key is None:
            raise HybridSearchError("fusion callable returned a pair with a None key")
        if isinstance(score, bool) or not isinstance(score, int | float):
            raise HybridSearchError(
                "fusion callable must return numeric scores; "
                f"got {type(score).__name__} for key {key!r}"
            )
        fused.append((key, float(score)))
    return fused


def _coerce_reranked[ModelT: Model, ItemT](
    model: type[ModelT], raw: Sequence[ItemT]
) -> list[RetrieverHit[ModelT]]:
    """Validate a custom reranker's result as ``RetrieverHit`` items."""
    try:
        items = list(raw)
    except TypeError as exc:
        raise HybridSearchError(
            "reranker must return a sequence of RetrieverHit items; "
            f"got {type(raw).__name__}"
        ) from exc
    hits: list[RetrieverHit[ModelT]] = []
    for item in items:
        if not isinstance(item, RetrieverHit):
            raise HybridSearchError(
                "reranker must return RetrieverHit items; "
                f"got {type(item).__name__} for {model.__name__}"
            )
        hits.append(cast(RetrieverHit[ModelT], item))
    return hits


def _row_value(row: RowMapping, key: str) -> RowValue:
    """Return ``row[key]``, raising a self-describing ``KeyError`` when absent."""
    if key not in row:
        available = ", ".join(sorted(row)) or "<empty row>"
        raise KeyError(
            f"row is missing required key {key!r}; available keys: {available}"
        )
    return row[key]


def _row_float(row: RowMapping, key: str) -> float:
    """Return ``row[key]`` as a ``float``, rejecting non-numeric values."""
    value = _row_value(row, key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(
            f"row value for {key!r} must be int or float, got {type(value).__name__}"
        )
    return float(value)
