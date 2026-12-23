"""CTE-based graph traversal for edge table patterns.

Provides recursive CTE traversal for graphs stored with separate node
and edge tables. Supports ancestor/descendant queries, neighbor discovery,
and cycle detection. The node join key defaults to the model's primary-key
attribute and can be selected with the ``node_key`` constructor keyword (for
example ``node_key="uid"`` on a ``UnifiedNode``-style model whose UUID is not
its BigInt primary key).

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended.expressions.graph_traversal import GraphTraversal

    traversal = GraphTraversal(NodeModel, EdgeModel)

    # Find all ancestors
    ancestors = await traversal.ancestors(node_id, max_depth=5)

    # Find all descendants
    descendants = await traversal.descendants(node_id, max_depth=5)

    # Get neighbors
    neighbors = await traversal.neighbors(node_id, direction="both")
"""

import warnings
from collections.abc import Sequence
from typing import TYPE_CHECKING, cast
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

if TYPE_CHECKING:
    from tortoise.models import Model

DEPTH_WARN_THRESHOLD = 5
"""Measured hop depth at which traversal builders emit a ``UserWarning``.

The canonical location for the threshold: the pathfinding helpers and
:class:`GraphVectorSearch` import this constant (through
:func:`warn_if_deep`) instead of redefining it. Existing defaults
(``max_depth=10``, ``max_hops=6``, ...) are deliberately unchanged; the
warning only surfaces actual results that reach the threshold. See
``docs/guides/performance.md`` (Depth Limiting / hop-depth table).
"""

_DEPTH_GUIDANCE = "docs/guides/performance.md#depth-limiting"


def warn_if_deep(measured_hops: int, *, operation: str, stacklevel: int = 3) -> None:
    """Emit a :class:`UserWarning` when *measured_hops* reaches the threshold.

    :param measured_hops: Actual hop depth measured on the returned result
        (the maximum ``path_depth`` / ``hops`` of returned nodes, or the
        node-list length / length minus one for pathfinding results).
    :param operation: Public operation name included in the message, e.g.
        ``"GraphTraversal.ancestors"``.
    :param stacklevel: ``warnings.warn`` stack level; the default ``3``
        points at the caller of the public builder (the warning helper frame
        is one, the builder frame is two).
    """
    if measured_hops < DEPTH_WARN_THRESHOLD:
        return
    warnings.warn(
        f"{operation} returned results reaching {measured_hops} hops, at or "
        f"above the depth warning threshold ({DEPTH_WARN_THRESHOLD}). "
        f"Recursive-CTE cost grows with hop depth — see the hop-depth "
        f"guidance in {_DEPTH_GUIDANCE}.",
        UserWarning,
        stacklevel=stacklevel,
    )


class TraversalNode(msgspec.Struct):
    """A node returned by :meth:`GraphTraversal.ancestors` or
    :meth:`GraphTraversal.descendants`.

    Attributes:
        id: Node key value (primary key or the resolved ``node_key`` field).
        name: Display name of the node.
        depth: Depth/hierarchy value stored on the node table.
        path_depth: Hop distance from the starting node to this node.
    """

    id: int | str | UUID
    name: str
    depth: int
    path_depth: int


class NeighborNode(msgspec.Struct):
    """A node returned by :meth:`GraphTraversal.neighbors`.

    Attributes:
        id: Node key value (primary key or the resolved ``node_key`` field).
        name: Display name of the node.
        depth: Depth/hierarchy value stored on the node table.
        hops: Hop distance from the starting node to this neighbor.
    """

    id: int | str | UUID
    name: str
    depth: int
    hops: int


class GraphTraversal:
    """CTE-based graph traversal with depth limits and cycle detection.

    Traverses graphs stored in separate node and edge tables using
    PostgreSQL recursive CTEs. Handles bidirectional edges and
    edge type filtering.

    Depth-guard warning: :meth:`ancestors`, :meth:`descendants` and
    :meth:`neighbors` emit a :class:`UserWarning` when the returned nodes
    actually reach :data:`DEPTH_WARN_THRESHOLD` (``5``) hops (maximum
    ``path_depth`` / ``hops`` among the returned nodes). Defaults are
    unchanged; the warning only names the measured depth and points at the
    hop-depth guidance in ``docs/guides/performance.md``. :meth:`has_cycle`
    returns a bool with no depth exposure, so it never warns.

    :param node_model: The Tortoise ORM model for graph nodes.
    :param edge_model: The Tortoise ORM model for graph edges.
    :param source_field: FK field name on edge for source node (default: ``source_id``).
    :param target_field: FK field name on edge for target node (default: ``target_id``).
    :param node_key: Node field to join on (default: the model's primary-key
        attribute). Must be a projectable field on ``node_model``; when both
        configured edge endpoints are UUID fields it must also be a UUID
        field (otherwise the default ``id`` on a BigInt-pk node model raises
        ``GraphTraversalError`` — pass ``node_key="uid"``).
    :param namespace: Optional tenant namespace. When given and the node
        model (or the edge model) declares a ``namespace`` column, every
        CTE term adds a parameterized ``<column> = $N`` predicate on that
        alias; models without the column keep the exact SQL they generated
        before. A blank namespace raises ``GraphTraversalError``.
    :raises GraphTraversalError: If ``source_field``/``target_field`` is not
        declared on the edge model, ``node_key`` is not a projectable (and,
        for UUID-endpoint edge models, UUID) field, or ``namespace`` is blank.

    The node and edge models must declare the following schema contract:

    - the node key column (``n.<pk>`` by default, or the quoted ``node_key``
      field column) — joined against the edge endpoints and returned as the
      ``id`` result field
    - ``n.name`` — display-name column on the node table
    - ``n.depth`` — integer depth/hierarchy column on the node table
    - ``e.is_bidirectional`` — boolean column on the edge table (``True`` =
      the edge may be followed in both directions)
    - ``e.edge_type`` — string column on the edge table; required only when
      ``edge_type`` filtering is used

    Soft-delete aware: when the node model (or the edge model) projects a
    ``deleted_at`` column — as a field of that name, or as another field mapped
    onto it (``removed_at = fields.DatetimeField(source_field="deleted_at")``)
    — every CTE term additionally requires ``<column> IS NULL`` on that alias,
    so soft-deleted nodes and edges are never traversed: the same visibility
    rule ``SoftDeleteQuerySet`` applies to ordinary queries. Models without the
    column generate unchanged SQL.

    Usage (illustrative; needs async context + configured DB)::

        from myapp.models import Entity, Relationship

        traversal = GraphTraversal(Entity, Relationship)

        # Ancestors of entity 42
        ancestors = await traversal.ancestors(
            node_id=42,
            max_depth=5,
            edge_type="parent_of",
        )

        # Neighbors of entity 42
        neighbors = await traversal.neighbors(
            node_id=42,
            direction="outgoing",
            edge_type="knows",
        )
    """

    _DIRECTIONS: tuple[str, ...] = ("outgoing", "incoming", "both")

    def __init__(
        self,
        node_model: type[Model],
        edge_model: type[Model],
        source_field: str = "source_id",
        target_field: str = "target_id",
        node_key: str | None = None,
        namespace: str | None = None,
    ) -> None:
        edge_fields = edge_model._meta.fields_map
        for name in (source_field, target_field):
            if name not in edge_fields:
                raise GraphTraversalError(
                    f"Unknown edge field {name!r} on {edge_model.__name__}; "
                    f"expected one of {', '.join(sorted(edge_fields))}"
                )
        if namespace is not None and not namespace.strip():
            raise GraphTraversalError(
                f"namespace must be a non-empty string; got {namespace!r}"
            )
        # Resolve the node join key once: validates the field against the
        # node model's projection and requires a UUID field when the edge
        # endpoints are UUID-derived.
        self._node_key_field, self._node_key_column = _node_key_column(
            node_model,
            node_key,
            edge_model=edge_model,
            source_field=source_field,
            target_field=target_field,
        )
        self.node_model = node_model
        self.edge_model = edge_model
        # Namespace scoping keys on the projected column: a model that
        # declares no ``namespace`` column keeps the exact SQL it emitted
        # before (no predicate, no extra parameter).
        self._namespace = namespace
        self._node_namespace_column = _namespace_column(node_model)
        self._edge_namespace_column = _namespace_column(edge_model)
        # Quoted once at construction; every SQL block interpolates only
        # quote_ident()-wrapped identifiers (never raw caller input).
        self._node_table = quote_ident(node_model._meta.db_table)
        self._edge_table = quote_ident(edge_model._meta.db_table)
        self._source_field = quote_ident(source_field)
        self._target_field = quote_ident(target_field)
        # Soft-delete awareness: the projected column decides, so a renamed
        # field mapped onto ``deleted_at`` is filtered like the ordinary field
        # and a ``deleted_at``-named field mapped elsewhere never emits a
        # phantom identifier. A model that projects no such column keeps the
        # exact SQL it generated before this check existed.
        node_delete_column = _soft_delete_column(node_model)
        self._edge_delete_column = _soft_delete_column(edge_model)
        self._node_live = (
            f" AND {_live_predicate('n', node_delete_column)}"
            if node_delete_column is not None
            else ""
        )

    def _namespace_predicates(
        self,
        param_index: int,
        *,
        include_node: bool = True,
        include_edge: bool = True,
    ) -> tuple[str, str, list[str]]:
        """Resolve the namespace predicates and their bound parameter.

        :param param_index: ``$N`` placeholder the namespace value binds to.
        :param include_node: Include a node-table predicate when the node
            model declares a namespace column.
        :param include_edge: Include an edge-table predicate when the edge
            model declares a namespace column.
        :returns: ``(node_predicate, edge_predicate, params)`` where each
            predicate is the bare ``<alias>.<column> = $N`` expression (empty
            when not applicable) and ``params`` holds the namespace value once
            when at least one predicate was emitted. When no namespace was
            configured or neither model declares the column all three are
            empty, leaving the generated SQL unchanged.
        """
        if self._namespace is None:
            return "", "", []
        node_column = self._node_namespace_column if include_node else None
        edge_column = self._edge_namespace_column if include_edge else None
        if node_column is None and edge_column is None:
            return "", "", []
        node_predicate = (
            _namespace_predicate("n", node_column, param_index)
            if node_column is not None
            else ""
        )
        edge_predicate = (
            _namespace_predicate("e", edge_column, param_index)
            if edge_column is not None
            else ""
        )
        return node_predicate, edge_predicate, [self._namespace]

    async def ancestors(
        self,
        node_id: int | str | UUID,
        max_depth: int = 10,
        edge_type: str | None = None,
    ) -> list[TraversalNode]:
        """Find all ancestors of a node using recursive CTE.

        Traverses edges in reverse (target → source) to find all nodes
        that can reach the given node. Supports bidirectional edges.

        :param node_id: Starting node ID.
        :param max_depth: Maximum traversal depth.
        :param edge_type: Filter by edge type (None = all types).
        :returns: List of :class:`TraversalNode` ordered by depth ascending
            (root first).
        :warns UserWarning: When the maximum ``path_depth`` among the
            returned nodes reaches :data:`DEPTH_WARN_THRESHOLD` (5); the
            message names the measured depth and points at the hop-depth
            guidance in ``docs/guides/performance.md``.
        """
        et_clause, et_params = _et_clause(edge_type, 3, self._edge_delete_column)
        node_ns, edge_ns, ns_params = self._namespace_predicates(3 + len(et_params))
        node_ns_clause = f" AND {node_ns}" if node_ns else ""
        edge_ns_clause = f" AND {edge_ns}" if edge_ns else ""

        key = self._node_key_column
        sql = f"""
            WITH RECURSIVE ancestors AS (
                SELECT n.{key} AS id, n.name, n.depth, 0 AS path_depth,
                       ARRAY[n.{key}] AS path_ids
                FROM {self._node_table} n
                WHERE n.{key} = $1{self._node_live}{node_ns_clause}

                UNION

                SELECT n.{key} AS id, n.name, n.depth, a.path_depth + 1,
                       a.path_ids || n.{key}
                FROM ancestors a
                JOIN {self._edge_table} e ON (
                    e.{self._target_field} = a.id
                    OR (e.is_bidirectional AND e.{self._source_field} = a.id)
                )
                JOIN {self._node_table} n ON (
                    n.{key} = e.{self._source_field}
                    OR (e.is_bidirectional AND n.{key} = e.{self._target_field})
                )
                WHERE a.path_depth < $2 {et_clause}{self._node_live}{node_ns_clause}{edge_ns_clause}
                AND n.{key} != $1
                AND NOT (n.{key} = ANY(a.path_ids))
            )
            SELECT id, MIN(name) AS name, MIN(depth) AS depth, MIN(path_depth) AS path_depth
            FROM ancestors
            WHERE id != $1
            GROUP BY id
            ORDER BY MIN(path_depth), MIN(name)
        """

        conn = connections.get("default")
        params: list[int | str | UUID] = [node_id, max_depth, *et_params, *ns_params]
        _, results = await conn.execute_query(sql, params)
        rows = cast(Sequence[RowMapping | tuple[RowValue, ...]], results)
        out: list[TraversalNode] = []
        for row in rows:
            if isinstance(row, dict):
                out.append(
                    TraversalNode(
                        id=cast(int | str | UUID, row["id"]),
                        name=cast(str, row["name"]),
                        depth=cast(int, row["depth"]),
                        path_depth=cast(int, row["path_depth"]),
                    )
                )
            else:
                out.append(
                    TraversalNode(
                        cast(int | str | UUID, row[0]),
                        cast(str, row[1]),
                        cast(int, row[2]),
                        cast(int, row[3]),
                    )
                )
        warn_if_deep(
            max((node.path_depth for node in out), default=0),
            operation="GraphTraversal.ancestors",
        )
        return out

    async def descendants(
        self,
        node_id: int | str | UUID,
        max_depth: int = 10,
        edge_type: str | None = None,
    ) -> list[TraversalNode]:
        """Find all descendants of a node using recursive CTE.

        Traverses edges forward (source → target) to find all nodes
        reachable from the given node. Supports bidirectional edges.

        :param node_id: Starting node ID.
        :param max_depth: Maximum traversal depth.
        :param edge_type: Filter by edge type (None = all types).
        :returns: List of :class:`TraversalNode` ordered by depth ascending
            (children first).
        :warns UserWarning: When the maximum ``path_depth`` among the
            returned nodes reaches :data:`DEPTH_WARN_THRESHOLD` (5); the
            message names the measured depth and points at the hop-depth
            guidance in ``docs/guides/performance.md``.
        """
        et_clause, et_params = _et_clause(edge_type, 3, self._edge_delete_column)
        node_ns, edge_ns, ns_params = self._namespace_predicates(3 + len(et_params))
        node_ns_clause = f" AND {node_ns}" if node_ns else ""
        edge_ns_clause = f" AND {edge_ns}" if edge_ns else ""

        key = self._node_key_column
        sql = f"""
            WITH RECURSIVE descendants AS (
                SELECT n.{key} AS id, n.name, n.depth, 0 AS path_depth,
                       ARRAY[n.{key}] AS path_ids
                FROM {self._node_table} n
                WHERE n.{key} = $1{self._node_live}{node_ns_clause}

                UNION

                SELECT n.{key} AS id, n.name, n.depth, d.path_depth + 1,
                       d.path_ids || n.{key}
                FROM descendants d
                JOIN {self._edge_table} e ON (
                    e.{self._source_field} = d.id
                    OR (e.is_bidirectional AND e.{self._target_field} = d.id)
                )
                JOIN {self._node_table} n ON (
                    n.{key} = e.{self._target_field}
                    OR (e.is_bidirectional AND n.{key} = e.{self._source_field})
                )
                WHERE d.path_depth < $2 {et_clause}{self._node_live}{node_ns_clause}{edge_ns_clause}
                AND n.{key} != $1
                AND NOT (n.{key} = ANY(d.path_ids))
            )
            SELECT id, MIN(name) AS name, MIN(depth) AS depth, MIN(path_depth) AS path_depth
            FROM descendants
            WHERE id != $1
            GROUP BY id
            ORDER BY MIN(path_depth), MIN(name)
        """

        conn = connections.get("default")
        params: list[int | str | UUID] = [node_id, max_depth, *et_params, *ns_params]
        _, results = await conn.execute_query(sql, params)
        rows = cast(Sequence[RowMapping | tuple[RowValue, ...]], results)
        out: list[TraversalNode] = []
        for row in rows:
            if isinstance(row, dict):
                out.append(
                    TraversalNode(
                        id=cast(int | str | UUID, row["id"]),
                        name=cast(str, row["name"]),
                        depth=cast(int, row["depth"]),
                        path_depth=cast(int, row["path_depth"]),
                    )
                )
            else:
                out.append(
                    TraversalNode(
                        cast(int | str | UUID, row[0]),
                        cast(str, row[1]),
                        cast(int, row[2]),
                        cast(int, row[3]),
                    )
                )
        warn_if_deep(
            max((node.path_depth for node in out), default=0),
            operation="GraphTraversal.descendants",
        )
        return out

    async def neighbors(
        self,
        node_id: int | str | UUID,
        direction: str = "both",
        edge_type: str | None = None,
        max_depth: int = 1,
    ) -> list[NeighborNode]:
        """Get neighbors within max_depth hops.

        :param node_id: Starting node ID.
        :param direction: ``"outgoing"``, ``"incoming"``, or ``"both"``.
        :param edge_type: Filter by edge type (None = all types).
        :param max_depth: Maximum traversal depth (1 = direct neighbors only).
        :returns: List of :class:`NeighborNode` (node columns plus ``hops``),
            ordered by hops ascending (closest neighbors first).
        :raises GraphTraversalError: If *direction* is not one of
            ``"outgoing"``, ``"incoming"``, or ``"both"``.
        :warns UserWarning: When the maximum ``hops`` among the returned
            nodes reaches :data:`DEPTH_WARN_THRESHOLD` (5); the message
            names the measured depth and points at the hop-depth guidance
            in ``docs/guides/performance.md``.
        """
        if direction not in self._DIRECTIONS:
            raise GraphTraversalError(
                f"Unsupported direction {direction!r}; "
                f"expected one of {', '.join(self._DIRECTIONS)}"
            )
        et_clause, et_params = _et_clause(edge_type, 3, self._edge_delete_column)
        node_ns, edge_ns, ns_params = self._namespace_predicates(3 + len(et_params))
        node_ns_clause = f" AND {node_ns}" if node_ns else ""
        edge_ns_clause = f" AND {edge_ns}" if edge_ns else ""

        key = self._node_key_column
        if direction == "outgoing":
            edge_join = (
                f"e.{self._source_field} = b.id "
                f"OR (e.is_bidirectional AND e.{self._target_field} = b.id)"
            )
            node_join = (
                f"(e.{self._source_field} = b.id AND n.{key} = e.{self._target_field}) "
                f"OR (e.is_bidirectional AND e.{self._target_field} = b.id AND n.{key} = e.{self._source_field})"
            )
        elif direction == "incoming":
            edge_join = (
                f"e.{self._target_field} = b.id "
                f"OR (e.is_bidirectional AND e.{self._source_field} = b.id)"
            )
            node_join = (
                f"(e.{self._target_field} = b.id AND n.{key} = e.{self._source_field}) "
                f"OR (e.is_bidirectional AND e.{self._source_field} = b.id AND n.{key} = e.{self._target_field})"
            )
        else:
            # "both" — follow edges in either direction.
            edge_join = (
                f"e.{self._source_field} = b.id OR e.{self._target_field} = b.id"
            )
            node_join = (
                f"(e.{self._source_field} = b.id AND n.{key} = e.{self._target_field}) "
                f"OR (e.{self._target_field} = b.id AND n.{key} = e.{self._source_field})"
            )

        sql = f"""
            WITH RECURSIVE bfs AS (
                SELECT n.{key} AS id, n.name, n.depth, 0 AS hops,
                       ARRAY[n.{key}] AS path_ids
                FROM {self._node_table} n
                WHERE n.{key} = $1{self._node_live}{node_ns_clause}

                UNION

                SELECT n.{key} AS id, n.name, n.depth, b.hops + 1,
                       b.path_ids || n.{key}
                FROM bfs b
                JOIN {self._edge_table} e ON ({edge_join})
                JOIN {self._node_table} n ON ({node_join})
                WHERE b.hops < $2 {et_clause}{self._node_live}{node_ns_clause}{edge_ns_clause}
                AND n.{key} != $1
                AND NOT (n.{key} = ANY(b.path_ids))
            )
            SELECT id, MIN(name) AS name, MIN(depth) AS depth, MIN(hops) AS hops
            FROM bfs WHERE id != $1
            GROUP BY id
            ORDER BY MIN(hops), MIN(name)
        """

        conn = connections.get("default")
        params: list[int | str | UUID] = [node_id, max_depth, *et_params, *ns_params]
        _, results = await conn.execute_query(sql, params)
        rows = cast(Sequence[RowMapping | tuple[RowValue, ...]], results)
        out: list[NeighborNode] = []
        for row in rows:
            if isinstance(row, dict):
                out.append(
                    NeighborNode(
                        id=cast(int | str | UUID, row["id"]),
                        name=cast(str, row["name"]),
                        depth=cast(int, row["depth"]),
                        hops=cast(int, row["hops"]),
                    )
                )
            else:
                out.append(
                    NeighborNode(
                        cast(int | str | UUID, row[0]),
                        cast(str, row[1]),
                        cast(int, row[2]),
                        cast(int, row[3]),
                    )
                )
        warn_if_deep(
            max((node.hops for node in out), default=0),
            operation="GraphTraversal.neighbors",
        )
        return out

    async def has_cycle(
        self,
        edge_type: str | None = None,
        max_depth: int = 20,
    ) -> bool:
        """Check if the graph contains any cycles.

        Follows every directed edge (plus both directions of bidirectional
        edges) and checks whether any node can reach itself via one or more
        hops. Self-loops are detected as depth-1 cycles.

        :param edge_type: Filter by edge type (None = all types).
        :param max_depth: Maximum traversal depth to check.
        :returns: True if a cycle is detected.
        :note: ``has_cycle`` returns only a boolean with no depth exposure,
            so no depth-guard warning applies (plan.md §AA OD-9).
        """
        et_clause, et_params = _et_clause(edge_type, 2, self._edge_delete_column)
        _, edge_ns, ns_params = self._namespace_predicates(
            2 + len(et_params), include_node=False
        )
        edge_ns_clause = f" AND {edge_ns}" if edge_ns else ""
        anchor_conditions: list[str] = []
        if edge_type is not None:
            anchor_conditions.append("e.edge_type = $2")
        if self._edge_delete_column is not None:
            anchor_conditions.append(_live_predicate("e", self._edge_delete_column))
        if edge_ns:
            anchor_conditions.append(edge_ns)
        anchor_filter = (
            f"WHERE {' AND '.join(anchor_conditions)}" if anchor_conditions else ""
        )

        sql = f"""
            SELECT EXISTS (
                WITH RECURSIVE reach AS (
                    SELECT e.id AS eid, e.{self._source_field} AS from_id,
                           e.{self._target_field} AS to_id, 1 AS depth
                    FROM {self._edge_table} e
                    {anchor_filter}

                    UNION

                    SELECT r.eid, r.from_id,
                           CASE
                               WHEN e.{self._source_field} = r.to_id THEN e.{self._target_field}
                               ELSE e.{self._source_field}
                           END AS to_id,
                           r.depth + 1
                    FROM reach r
                    JOIN {self._edge_table} e ON (
                        e.{self._source_field} = r.to_id
                        OR (e.is_bidirectional AND e.{self._target_field} = r.to_id)
                    )
                    WHERE r.depth < $1 {et_clause}{edge_ns_clause}
                )
                SELECT 1 FROM reach WHERE from_id = to_id LIMIT 1
            ) AS has_cycle
        """

        conn = connections.get("default")
        params: list[int | str] = [max_depth, *et_params, *ns_params]
        _, results = await conn.execute_query(sql, params)
        return bool(results[0]["has_cycle"])
