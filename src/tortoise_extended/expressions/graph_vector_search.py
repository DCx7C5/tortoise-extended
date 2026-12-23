"""Single-query graph + vector compositor with typed results.

Combines a recursive-CTE graph traversal (seed node, bounded hops) with a
pgvector distance predicate in ONE SQL statement, then hydrates the raw
result rows back into typed Tortoise model instances.

Typing layer:
    Raw rows from ``conn.execute_query`` are :data:`~tortoise_extended._types.RowMapping`
    dicts. The typing layer maps each row's DB column names back to model
    field names (``field.source_field or field_name``), then hands the keyword
    arguments to ``Model._init_from_db`` — Tortoise's own row-hydration entry
    point — so every result node is a real typed model instance wrapped in a
    :class:`GraphVectorHit`. The private upstream method is invoked through
    ``getattr`` to keep ``reportPrivateUsage`` at zero warnings (see
    ``_types.py`` for the sanctioned pattern).

Requires: PostgreSQL + the ``vector`` extension, and an edge model that
declares ``source_id`` / ``target_id`` (customizable) plus — when
bidirectional edges are used — an ``is_bidirectional`` boolean column.

The node join key defaults to the node model's primary-key attribute and can
be selected with the ``node_key`` keyword (for example ``node_key="uid"`` on a
``UnifiedNode``-style model whose UUID is not its BigInt primary key); the
``seed_id`` value is the value of that key field.

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended import GraphVectorSearch

    results = await GraphVectorSearch(
        node_model=Entity,
        edge_model=Relationship,
        query_vector=[0.1, 0.2, 0.3],
        seed_id="uuid-of-seed",
        max_hops=2,
    ).search()

    for hit in results:
        entity: Entity = hit.node  # typed model instance
        print(entity.name, hit.distance, hit.hops)
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Generic, TypeVar, cast
from uuid import UUID

import msgspec
from tortoise import connections

from tortoise_extended._quote import quote_ident
from tortoise_extended._types import RowMapping, RowValue
from tortoise_extended.exceptions import GraphTraversalError
from tortoise_extended.expressions._edge_filter import et_clause as _et_clause
from tortoise_extended.expressions._edge_filter import live_predicate as _live_predicate
from tortoise_extended.expressions._edge_filter import (
    namespace_column as _namespace_column,
)
from tortoise_extended.expressions._edge_filter import (
    namespace_predicate as _namespace_predicate,
)
from tortoise_extended.expressions._node_key import node_key_column as _node_key_column
from tortoise_extended.expressions._soft_delete import (
    soft_delete_column as _soft_delete_column,
)
from tortoise_extended.expressions.graph_filters import vector_encoder
from tortoise_extended.expressions.graph_traversal import warn_if_deep

if TYPE_CHECKING:
    from tortoise.models import Model

ModelT = TypeVar("ModelT", bound="Model")

__all__ = ["GraphVectorHit", "GraphVectorSearch"]


class GraphVectorHit(msgspec.Struct, Generic[ModelT]):
    """A typed vector+graph hit: a hydrated node model plus search metadata.

    Attributes:
        node: The hydrated Tortoise model instance (typed via ``ModelT``).
        distance: Distance for ``l2``/``cosine`` metrics, or the positive
            inner product for the ``inner_product`` metric.
        hops: Number of graph hops from the seed node (0 = the seed).
    """

    node: ModelT
    distance: float
    hops: int


class GraphVectorSearch:
    """Find nodes that are both vector-similar and reachable from a seed.

    Executes a single parameterized SQL statement: a recursive CTE walks the
    graph from *seed_id* up to *max_hops*, then the reachable nodes are joined
    against their pgvector distance from *query_vector*, filtered by
    *min_distance* when given, ordered by similarity, and limited to
    *max_results*.

    :param node_model: The Tortoise ORM model for graph nodes.
    :param edge_model: The Tortoise ORM model for graph edges.
    :param query_vector: Query embedding (list of floats or a pgvector string
        such as ``"[0.1,0.2]"``).
    :param seed_id: Starting node key value (the ``node_key`` field value,
        default the primary key).
    :param vector_field: Name of the VectorField column on *node_model*
        (default: ``"embedding"``).
    :param max_hops: Maximum traversal depth from the seed (0 = seed only).
    :param direction: ``"outgoing"``, ``"incoming"``, or ``"both"``.
    :param edge_type: Optional edge type filter (``None`` = all types). The
        edge model must declare an ``edge_type`` column when set.
    :param distance_metric: ``"l2"``, ``"cosine"``, or ``"inner_product"``.
    :param max_results: Maximum number of hits to return.
    :param min_distance: Optional threshold — distance ``<=`` threshold for
        ``l2``/``cosine``, inner product ``>=`` threshold for
        ``inner_product`` (``None`` = no filter).
    :param source_field: Edge field holding the source node id (default ``"source_id"``).
    :param target_field: Edge field holding the target node id (default ``"target_id"``).
    :param node_key: Node field to join on (default: the model's primary-key
        attribute). Must be a projectable field on ``node_model``; when both
        configured edge endpoints are UUID fields it must also be a UUID
        field (otherwise the default ``id`` on a BigInt-pk node model raises
        ``GraphTraversalError`` — pass ``node_key="uid"``). Unlike
        ``NodeMixin`` edge sugar, ``uid`` is never auto-selected.
    :param namespace: Optional tenant namespace. When given and the node
        model (or the edge model) declares a ``namespace`` column, the CTE
        anchor, recursive step and final row filter add a parameterized
        ``<column> = $N`` predicate on that alias; models without the column
        keep the exact SQL they generated before. A blank namespace raises
        ``GraphTraversalError``.
    :raises GraphTraversalError: If *distance_metric* or *direction* is
        unsupported, a referenced field is not declared on the model,
        ``node_key`` is not projectable (or not a UUID field for a
        UUID-endpoint edge model), or ``namespace`` is blank.

    Soft-delete aware: when the node model (or the edge model) projects a
    ``deleted_at`` column — as a field of that name, or as another field
    mapped onto it (``removed_at = fields.DatetimeField(source_field="deleted_at")``)
    — the CTE anchor, the recursive step and the edge join additionally
    require ``<column> IS NULL``, so soft-deleted nodes and edges are neither
    returned nor walked through. Models without the column generate unchanged
    SQL.

    Depth-guard warning: :meth:`search` emits a :class:`UserWarning` when the
    returned hits reach
    :data:`~tortoise_extended.expressions.graph_traversal.DEPTH_WARN_THRESHOLD`
    (``5``) hops (maximum ``hops`` among the returned hits). Defaults are
    unchanged.
    """

    _METRICS: tuple[str, ...] = ("l2", "cosine", "inner_product")
    _DIRECTIONS: tuple[str, ...] = ("outgoing", "incoming", "both")

    def __init__(
        self,
        node_model: type[ModelT],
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
    ) -> None:
        if distance_metric not in self._METRICS:
            raise GraphTraversalError(
                f"Unsupported distance_metric {distance_metric!r}; "
                f"expected one of {', '.join(self._METRICS)}"
            )
        if direction not in self._DIRECTIONS:
            raise GraphTraversalError(
                f"Unsupported direction {direction!r}; "
                f"expected one of {', '.join(self._DIRECTIONS)}"
            )
        if namespace is not None and not namespace.strip():
            raise GraphTraversalError(
                f"namespace must be a non-empty string; got {namespace!r}"
            )
        if vector_field not in node_model._meta.fields_map:
            raise GraphTraversalError(
                f"Unknown vector field {vector_field!r} on {node_model.__name__}; "
                f"expected one of {', '.join(sorted(node_model._meta.fields_map))}"
            )
        edge_fields = edge_model._meta.fields_map
        for name in (source_field, target_field):
            if name not in edge_fields:
                raise GraphTraversalError(
                    f"Unknown edge field {name!r} on {edge_model.__name__}; "
                    f"expected one of {', '.join(sorted(edge_fields))}"
                )
        if edge_type is not None and "edge_type" not in edge_fields:
            raise GraphTraversalError(
                f"edge_type filtering requires an 'edge_type' field on "
                f"{edge_model.__name__}; found {', '.join(sorted(edge_fields))}"
            )
        self._node_model = node_model
        self._edge_model = edge_model
        # Quoted once at construction; every SQL block interpolates only
        # quote_ident()-wrapped identifiers (never raw caller input). The node
        # join key is resolved through the shared validator: projectable field
        # and, for UUID-endpoint edge models, a UUID field.
        self._node_table = quote_ident(node_model._meta.db_table)
        self._edge_table = quote_ident(edge_model._meta.db_table)
        _, self._node_key_col = _node_key_column(
            node_model,
            node_key,
            edge_model=edge_model,
            source_field=source_field,
            target_field=target_field,
        )
        self._vector_field = quote_ident(vector_field)
        self._source_field = quote_ident(source_field)
        self._target_field = quote_ident(target_field)
        self._has_bidirectional = "is_bidirectional" in edge_model._meta.fields_map
        # Soft-delete awareness: the projected column decides, so a renamed
        # field mapped onto ``deleted_at`` is filtered like the ordinary field
        # and a ``deleted_at``-named field mapped elsewhere never emits a
        # phantom identifier. A model that projects no such column keeps the
        # exact SQL it generated before this check existed.
        self._node_delete_column: str | None = _soft_delete_column(node_model)
        self._edge_delete_column: str | None = _soft_delete_column(edge_model)
        # Namespace scoping keys on the projected column: a model that
        # declares no ``namespace`` column keeps the exact SQL emitted before.
        self._namespace = namespace
        self._node_namespace_column: str | None = _namespace_column(node_model)
        self._edge_namespace_column: str | None = _namespace_column(edge_model)
        self._seed_id: int | str | UUID = seed_id
        self._max_hops = max_hops
        self._direction = direction
        self._edge_type = edge_type
        self._metric = distance_metric
        self._max_results = max_results
        self._min_distance = min_distance
        if isinstance(query_vector, str):
            self._vector_literal = query_vector.strip().strip("'\"")
        else:
            self._vector_literal = vector_encoder(query_vector)

    # ------------------------------------------------------------------
    # SQL assembly
    # ------------------------------------------------------------------

    def _distance_sql(self, column: str, param_index: int) -> tuple[str, str, str]:
        """Return ``(distance_expr, threshold_op, order_dir)`` for the metric.

        ``l2``/``cosine`` use pgvector distance operators directly (smaller is
        better, threshold is a maximum distance). ``inner_product`` uses the
        negated ``<#>`` operator so the value is the positive inner product
        (larger is better, threshold is a minimum) — matching ``HybridSearch``.
        """
        if self._metric == "l2":
            return f"(n.{column} <-> ${param_index}::vector)", "<=", "ASC"
        if self._metric == "cosine":
            return f"(n.{column} <=> ${param_index}::vector)", "<=", "ASC"
        return f"((-1) * (n.{column} <#> ${param_index}::vector))", ">=", "DESC"

    def _recursion_sql(self) -> tuple[str, str]:
        """Return ``(edge_join, next_node_expr)`` for the recursive step."""
        src = self._source_field
        tgt = self._target_field
        if self._has_bidirectional:
            if self._direction == "outgoing":
                join = f"e.{src} = b.node_id OR (e.is_bidirectional AND e.{tgt} = b.node_id)"
                nxt = f"CASE WHEN e.{src} = b.node_id THEN e.{tgt} ELSE e.{src} END"
            elif self._direction == "incoming":
                join = f"e.{tgt} = b.node_id OR (e.is_bidirectional AND e.{src} = b.node_id)"
                nxt = f"CASE WHEN e.{tgt} = b.node_id THEN e.{src} ELSE e.{tgt} END"
            else:
                join = f"e.{src} = b.node_id OR e.{tgt} = b.node_id"
                nxt = f"CASE WHEN e.{src} = b.node_id THEN e.{tgt} ELSE e.{src} END"
        else:
            if self._direction == "outgoing":
                join = f"e.{src} = b.node_id"
                nxt = f"e.{tgt}"
            elif self._direction == "incoming":
                join = f"e.{tgt} = b.node_id"
                nxt = f"e.{src}"
            else:
                join = f"e.{src} = b.node_id OR e.{tgt} = b.node_id"
                nxt = f"CASE WHEN e.{src} = b.node_id THEN e.{tgt} ELSE e.{src} END"
        return join, nxt

    # ------------------------------------------------------------------
    # Typing layer — raw rows -> typed model instances
    # ------------------------------------------------------------------

    def _node_kwargs(self, row: RowMapping) -> dict[str, RowValue]:
        """Map DB column names in *row* back to model field names.

        ``n.*`` returns columns using their DB names; ``_init_from_db`` expects
        model attribute names. The mapping comes from
        ``model._meta.fields_db_projection`` (field name -> column) so fields
        whose DB column differs from their name by more than ``source_field``
        (e.g. relation backing columns) map back correctly too.
        """
        kwargs: dict[str, RowValue] = {}
        projection = self._node_model._meta.fields_db_projection
        for field_name, column in projection.items():
            if column in row:
                kwargs[field_name] = row[column]
        return kwargs

    def _hydrate(self, row: RowMapping) -> GraphVectorHit[ModelT]:
        """Hydrate one raw result row into a typed hit.

        ``Model._init_from_db`` is Tortoise's row-hydration entry point. It is
        invoked via ``getattr`` (string lookup) so pyright's
        ``reportPrivateUsage`` stays quiet — the sanctioned pattern from
        ``_types.py``.
        """
        init_from_db = cast(
            Callable[..., ModelT],
            getattr(self._node_model, "_init_from_db"),
        )
        node = init_from_db(**self._node_kwargs(row))
        # Metadata aliases are prefixed (_gvs_*) so they can never collide with
        # a node column named "distance" / "hops" in the raw row.
        return GraphVectorHit(
            node=node,
            distance=cast(float, row["_gvs_distance"]),
            hops=cast(int, row["_gvs_hops"]),
        )

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    async def search(self) -> list[GraphVectorHit[ModelT]]:
        """Execute the single-query graph + vector search.

        :returns: Typed hits ordered by similarity (best first), each wrapping
            a hydrated node model instance plus ``distance`` / ``hops``.
        :warns UserWarning: When the maximum ``hops`` among the returned hits
            reaches
            :data:`~tortoise_extended.expressions.graph_traversal.DEPTH_WARN_THRESHOLD`
            (5); the message names the measured hops and points at the
            hop-depth guidance in ``docs/guides/performance.md``. An empty
            result (or one whose deepest hit is under 5 hops) does not warn.
        """
        key = self._node_key_col
        vf = self._vector_field
        join, nxt = self._recursion_sql()
        dist, threshold_op, order_dir = self._distance_sql(vf, 4)

        # Parameter layout: $1 seed, $2 max_hops, $3 max_results, $4 vector,
        # then optionally $5 edge_type, $6 min_distance, and the namespace
        # value last when scoping applies.
        et_clause, et_params = _et_clause(self._edge_type, 5, self._edge_delete_column)
        threshold_index = 5 + len(et_params)
        namespace_index = threshold_index + (1 if self._min_distance is not None else 0)
        node_namespace_column = (
            self._node_namespace_column if self._namespace is not None else None
        )
        edge_namespace_column = (
            self._edge_namespace_column if self._namespace is not None else None
        )
        node_namespace = (
            _namespace_predicate("n", node_namespace_column, namespace_index)
            if node_namespace_column is not None
            else ""
        )
        edge_namespace = (
            _namespace_predicate("e", edge_namespace_column, namespace_index)
            if edge_namespace_column is not None
            else ""
        )
        anchor_conditions: list[str] = []
        if self._node_delete_column is not None:
            anchor_conditions.append(_live_predicate("n", self._node_delete_column))
        if node_namespace:
            anchor_conditions.append(node_namespace)
        node_anchor = (
            "".join(f" AND {condition}" for condition in anchor_conditions)
            if anchor_conditions
            else ""
        )
        # The recursive step has no node join today; a soft-delete-aware or
        # namespace-scoped node model gets one so the walk cannot enter a
        # tombstoned or foreign-namespace node (and the reached id is
        # guaranteed to exist in the node table).
        node_join = ""
        node_live = ""
        reached_conditions: list[str] = []
        if self._node_delete_column is not None:
            reached_conditions.append(_live_predicate("nn", self._node_delete_column))
        if node_namespace_column is not None:
            reached_conditions.append(
                _namespace_predicate("nn", node_namespace_column, namespace_index)
            )
        if reached_conditions:
            node_join = (
                f"\n                JOIN {self._node_table} nn ON nn.{key} = {nxt}"
            )
            node_live = "".join(
                f"\n                  AND {condition}"
                for condition in reached_conditions
            )
        edge_namespace_clause = (
            f"\n                  AND {edge_namespace}" if edge_namespace else ""
        )
        final_namespace = (
            f"\n              AND {node_namespace}" if node_namespace else ""
        )
        if self._min_distance is not None:
            threshold_clause = f"AND {dist} {threshold_op} ${threshold_index}"
        else:
            threshold_clause = ""

        sql = f"""
            WITH RECURSIVE reach AS (
                SELECT n.{key} AS node_id, 0 AS hops,
                       ARRAY[n.{key}] AS path_ids
                FROM {self._node_table} n
                WHERE n.{key} = $1{node_anchor}

                UNION

                SELECT {nxt} AS node_id, b.hops + 1,
                       b.path_ids || {nxt}
                FROM reach b
                JOIN {self._edge_table} e ON ({join}){node_join}
                WHERE b.hops < $2
                  AND NOT ({nxt} = ANY(b.path_ids)){node_live}
                  {et_clause}{edge_namespace_clause}
            )
            SELECT
                n.*,
                {dist} AS _gvs_distance,
                r.hops AS _gvs_hops
            FROM (
                -- One row per reachable node with its minimum hop count; the
                -- aggregate stays off the node table so any unique node_key
                -- works (functional-dependency inference only covers the PK).
                SELECT node_id, MIN(hops) AS hops
                FROM reach
                GROUP BY node_id
            ) r
            JOIN {self._node_table} n ON n.{key} = r.node_id
            WHERE n.{vf} IS NOT NULL{final_namespace}
              {threshold_clause}
            ORDER BY {dist} {order_dir}, n.{key}
            LIMIT $3
        """

        params: list[int | str | UUID | float | None] = [
            self._seed_id,
            self._max_hops,
            self._max_results,
            self._vector_literal,
            *et_params,
        ]
        if self._min_distance is not None:
            params.append(self._min_distance)
        if node_namespace_column is not None or edge_namespace_column is not None:
            params.append(self._namespace)

        conn = connections.get("default")
        _, results = await conn.execute_query(sql, params)
        hits: list[GraphVectorHit[ModelT]] = [self._hydrate(row) for row in results]
        warn_if_deep(
            max((hit.hops for hit in hits), default=0),
            operation="GraphVectorSearch.search",
        )
        return hits
