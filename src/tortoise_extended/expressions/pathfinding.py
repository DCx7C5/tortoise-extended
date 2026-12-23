"""Graph pathfinding algorithms via recursive CTE.

Provides shortest path, all paths, and cycle detection for graphs
stored in separate node and edge tables.

The node join key defaults to the model's primary-key attribute and can be
selected with the ``node_key`` keyword on each builder (for example
``node_key="uid"`` on a ``UnifiedNode``-style model whose UUID is not its
BigInt primary key). Path entries are :class:`PathNode` mappings carrying the
resolved key under ``id``.

Soft-delete aware: when the node model (or the edge model) projects a
``deleted_at`` column — as a field of that name, or as another field mapped
onto it (``removed_at = fields.DatetimeField(source_field="deleted_at")``) —
every walk term requires ``<column> IS NULL`` on that alias, so soft-deleted
nodes and edges are never walked through. Models without the column generate
unchanged SQL.

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended.expressions.pathfinding import shortest_path, all_paths

    path = await shortest_path(NodeModel, EdgeModel, from_id=1, to_id=42)
    paths = await all_paths(NodeModel, EdgeModel, from_id=1, to_id=42, max_hops=5)
"""

from typing import TYPE_CHECKING, TypedDict, cast
from uuid import UUID

from tortoise import connections

from tortoise_extended._quote import quote_ident
from tortoise_extended._types import RowMapping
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
from tortoise_extended.expressions.graph_traversal import warn_if_deep

if TYPE_CHECKING:
    from tortoise.models import Model


class PathNode(TypedDict):
    """One node on a pathfinding result.

    ``id`` holds the node key value: the primary key, or the resolved
    ``node_key`` field (which may be a UUID).
    """

    id: int | str | UUID
    name: str


class PathRow(TypedDict):
    """One result row from a recursive-CTE path query.

    ``path_ids`` / ``path_names`` are parallel PostgreSQL arrays; ``hops``
    is the path length.
    """

    path_ids: list[int | str | UUID]
    path_names: list[str]
    hops: int


def _as_path_row(row: RowMapping | PathRow) -> PathRow:
    """Narrow a raw result row to :class:`PathRow`.

    asyncpg returns PostgreSQL arrays as Python lists, so the concrete
    ``list[int | str | UUID]`` / ``list[str]`` shapes are guaranteed by the
    query.

    :param row: Raw row from ``execute_query``.
    :returns: The same row, statically narrowed.
    """
    return cast(PathRow, row)


def _validate_edge_fields(
    edge_model: type[Model], source_field: str, target_field: str
) -> None:
    """Validate source/target field names against the edge model.

    :param edge_model: The Tortoise ORM model for graph edges.
    :param source_field: FK field name on edge for source node.
    :param target_field: FK field name on edge for target node.
    :raises GraphTraversalError: If either field is not declared on the model.
    """
    edge_fields = edge_model._meta.fields_map
    for name in (source_field, target_field):
        if name not in edge_fields:
            raise GraphTraversalError(
                f"Unknown edge field {name!r} on {edge_model.__name__}; "
                f"expected one of {', '.join(sorted(edge_fields))}"
            )


def _validate_namespace(namespace: str | None) -> None:
    """Reject a blank namespace value before building any SQL.

    :param namespace: Optional tenant namespace.
    :raises GraphTraversalError: If *namespace* is given but blank.
    """
    if namespace is not None and not namespace.strip():
        raise GraphTraversalError(
            f"namespace must be a non-empty string; got {namespace!r}"
        )


def _namespace_predicates(
    namespace: str | None,
    node_column: str | None,
    edge_column: str | None,
    param_index: int,
) -> tuple[str, str, list[str]]:
    """Resolve the node/edge namespace predicates and their bound parameter.

    :param namespace: Optional tenant namespace.
    :param node_column: The node model's namespace column, or ``None``.
    :param edge_column: The edge model's namespace column, or ``None``.
    :param param_index: ``$N`` placeholder the namespace value binds to.
    :returns: ``(node_predicate, edge_predicate, params)``; predicates are
        bare ``<alias>.<column> = $N`` expressions, empty when the model does
        not project the column (so the emitted SQL stays unchanged).
    """
    if namespace is None:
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
    if not node_predicate and not edge_predicate:
        return "", "", []
    return node_predicate, edge_predicate, [namespace]


def _walk_cte(
    node_table: str,
    edge_table: str,
    source_field: str,
    target_field: str,
    key_column: str,
    et_clause: str,
    node_soft_delete_column: str | None = None,
    node_namespace_predicate: str = "",
    edge_namespace_predicate: str = "",
) -> str:
    """Build the shared recursive-CTE walk used by pathfinding queries.

    Walks the edge table from the anchor node (``$1``) up to ``$2`` hops,
    tracking ``path_ids`` / ``path_names`` arrays and rejecting revisits.
    The optional ``et_clause`` (already parameterized) restricts the edge
    type; its placeholder offset is baked in by the caller.

    :param node_table: Node table name (quote_ident()-ed here).
    :param edge_table: Edge table name (quote_ident()-ed here).
    :param source_field: Edge field holding the source node id.
    :param target_field: Edge field holding the target node id.
    :param key_column: Node key column, already quote_ident()-wrapped (the
        second element from :func:`node_key_column`).
    :param et_clause: Optional edge-type filter fragment (empty when unused).
    :param node_soft_delete_column: The node model's soft-delete column, as
        :func:`tortoise_extended.expressions._soft_delete.soft_delete_column`
        resolves it, or ``None`` when the model projects none. When set, the
        node live-row predicate (``n.<column> IS NULL``) is added to both the
        anchor and the recursive term.
    :param node_namespace_predicate: Optional bare node namespace predicate
        (already parameterized); appended to the anchor and recursive terms
        when set.
    :param edge_namespace_predicate: Optional bare edge namespace predicate
        (already parameterized); appended to the recursive term when set.
    :returns: The ``WITH RECURSIVE paths AS (...)`` statement body.
    """
    src = quote_ident(source_field)
    tgt = quote_ident(target_field)
    key = key_column
    node_live = (
        f" AND {_live_predicate('n', node_soft_delete_column)}"
        if node_soft_delete_column is not None
        else ""
    )
    node_ns = f" AND {node_namespace_predicate}" if node_namespace_predicate else ""
    edge_ns = f" AND {edge_namespace_predicate}" if edge_namespace_predicate else ""
    return f"""
        WITH RECURSIVE paths AS (
            SELECT
                n.{key} AS id, n.name, n.depth,
                ARRAY[n.{key}] AS path_ids,
                ARRAY[n.name::text] AS path_names,
                0 AS hops
            FROM {quote_ident(node_table)} n
            WHERE n.{key} = $1{node_live}{node_ns}

            UNION

            SELECT
                n.{key} AS id, n.name, n.depth,
                p.path_ids || n.{key},
                p.path_names || n.name,
                p.hops + 1
            FROM paths p
            JOIN {quote_ident(edge_table)} e ON (
                e.{src} = p.id
                OR (e.is_bidirectional AND e.{tgt} = p.id)
            )
            JOIN {quote_ident(node_table)} n ON (
                (e.{src} = p.id AND n.{key} = e.{tgt})
                OR (e.is_bidirectional AND e.{tgt} = p.id AND n.{key} = e.{src})
            )
            WHERE p.hops < $2{node_live}{node_ns}
            AND NOT (n.{key} = ANY(p.path_ids))
            {et_clause}{edge_ns}
        )
    """


def _path_from_row(row: PathRow, *, strip_closing: bool = False) -> list[PathNode]:
    """Convert a pathfinding result row into a list of :class:`PathNode` dicts.

    :param row: Result row with parallel ``path_ids`` / ``path_names`` arrays.
    :param strip_closing: Drop the trailing entry — used for cycles, whose
        walk repeats the start node to close the loop.
    :returns: ``[{"id": ..., "name": ...}, ...]`` node list.
    """
    ids = row["path_ids"]
    names = row["path_names"]
    if strip_closing:
        ids = ids[:-1]
        names = names[:-1]
    return [{"id": pid, "name": pname} for pid, pname in zip(ids, names, strict=False)]


async def shortest_path(
    node_model: type[Model],
    edge_model: type[Model],
    from_id: int | str | UUID,
    to_id: int | str | UUID,
    max_hops: int = 6,
    edge_type: str | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    node_key: str | None = None,
    namespace: str | None = None,
) -> list[PathNode] | None:
    """Find shortest path between two nodes using BFS in SQL.

    Uses a recursive CTE with level-order traversal and path tracking
    to find the shortest path. Detects cycles via path array.

    :param node_model: Tortoise ORM model for nodes.
    :param edge_model: Tortoise ORM model for edges.
    :param from_id: Source node ID.
    :param to_id: Target node ID.
    :param max_hops: Maximum path length.
    :param edge_type: Filter by edge type (None = all types).
    :param source_field: Edge field holding the source node id (default ``"source_id"``).
    :param target_field: Edge field holding the target node id (default ``"target_id"``).
    :param node_key: Node field to join on (default: the model's primary-key
        attribute); when both edge endpoints are UUID fields it must itself be
        a UUID field.
    :param namespace: Optional tenant namespace. When given and the node
        model (or the edge model) declares a ``namespace`` column, the walk
        adds a parameterized ``<column> = $N`` predicate on that alias; models
        without the column keep the exact SQL they generated before. A blank
        namespace raises ``GraphTraversalError``.
    :returns: List of :class:`PathNode` dicts forming the path, or None if no
        path exists.
    :raises GraphTraversalError: If ``source_field``/``target_field`` is not
        declared on the edge model, ``node_key`` is not projectable (or not
        a UUID field for a UUID-endpoint edge model), or ``namespace`` is
        blank.
    :warns UserWarning: When the returned path's hop count
        (``len(path) - 1``) reaches :data:`~tortoise_extended.expressions.graph_traversal.DEPTH_WARN_THRESHOLD`
        (5); the message names the measured hops and points at the
        hop-depth guidance in ``docs/guides/performance.md``.

    Usage (illustrative; needs async context + configured DB)::

        path = await shortest_path(
            Entity, Relationship,
            from_id=entity_a.id,
            to_id=entity_b.id,
            max_hops=5,
        )
        if path:
            for node in path:
                print(node["name"])
    """
    _validate_edge_fields(edge_model, source_field, target_field)
    _validate_namespace(namespace)
    _, key_column = _node_key_column(
        node_model,
        node_key,
        edge_model=edge_model,
        source_field=source_field,
        target_field=target_field,
    )
    node_table = node_model._meta.db_table
    edge_table = edge_model._meta.db_table
    node_soft_delete_column = _soft_delete_column(node_model)
    edge_soft_delete_column = _soft_delete_column(edge_model)
    et_clause, et_params = _et_clause(edge_type, 4, edge_soft_delete_column)
    node_ns, edge_ns, ns_params = _namespace_predicates(
        namespace,
        _namespace_column(node_model),
        _namespace_column(edge_model),
        4 + len(et_params),
    )

    walk_sql = _walk_cte(
        node_table,
        edge_table,
        source_field,
        target_field,
        key_column,
        et_clause,
        node_soft_delete_column,
        node_ns,
        edge_ns,
    )
    sql = f"""
        {walk_sql}
        SELECT path_ids, path_names, hops
        FROM paths
        WHERE id = $3
        ORDER BY hops
        LIMIT 1
    """

    conn = connections.get("default")
    params: list[int | str | UUID] = [from_id, max_hops, to_id, *et_params, *ns_params]
    _, results = await conn.execute_query(sql, params)
    if not results:
        return None
    path = _path_from_row(_as_path_row(results[0]))
    # Hops come from the returned node list, never the internal PathRow.
    warn_if_deep(len(path) - 1, operation="pathfinding.shortest_path")
    return path


async def all_paths(
    node_model: type[Model],
    edge_model: type[Model],
    from_id: int | str | UUID,
    to_id: int | str | UUID,
    max_hops: int = 6,
    max_paths: int = 10,
    edge_type: str | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    node_key: str | None = None,
    namespace: str | None = None,
) -> list[list[PathNode]]:
    """Find all paths between two nodes.

    Returns up to ``max_paths`` distinct paths, each as a list of
    :class:`PathNode` dicts. Paths are ordered by length (shortest first).

    :param node_model: Tortoise ORM model for nodes.
    :param edge_model: Tortoise ORM model for edges.
    :param from_id: Source node ID.
    :param to_id: Target node ID.
    :param max_hops: Maximum path length.
    :param max_paths: Maximum number of paths to return.
    :param edge_type: Filter by edge type (None = all types).
    :param source_field: Edge field holding the source node id (default ``"source_id"``).
    :param target_field: Edge field holding the target node id (default ``"target_id"``).
    :param node_key: Node field to join on (default: the model's primary-key
        attribute); when both edge endpoints are UUID fields it must itself be
        a UUID field.
    :param namespace: Optional tenant namespace. When given and the node
        model (or the edge model) declares a ``namespace`` column, the walk
        adds a parameterized ``<column> = $N`` predicate on that alias; models
        without the column keep the exact SQL they generated before. A blank
        namespace raises ``GraphTraversalError``.
    :returns: List of paths, each path is a list of :class:`PathNode` dicts.
    :raises GraphTraversalError: If ``source_field``/``target_field`` is not
        declared on the edge model, ``node_key`` is not projectable (or not
        a UUID field for a UUID-endpoint edge model), or ``namespace`` is
        blank.
    :warns UserWarning: When the longest returned path's hop count
        (``len(path) - 1``) reaches :data:`~tortoise_extended.expressions.graph_traversal.DEPTH_WARN_THRESHOLD`
        (5); the message names the measured hops and points at the
        hop-depth guidance in ``docs/guides/performance.md``.

    Usage (illustrative; needs async context + configured DB)::

        paths = await all_paths(
            Entity, Relationship,
            from_id=entity_a.id,
            to_id=entity_b.id,
            max_hops=5,
            max_paths=10,
        )
        for path in paths:
            print(" → ".join(n["name"] for n in path))
    """
    _validate_edge_fields(edge_model, source_field, target_field)
    _validate_namespace(namespace)
    _, key_column = _node_key_column(
        node_model,
        node_key,
        edge_model=edge_model,
        source_field=source_field,
        target_field=target_field,
    )
    node_table = node_model._meta.db_table
    edge_table = edge_model._meta.db_table
    node_soft_delete_column = _soft_delete_column(node_model)
    edge_soft_delete_column = _soft_delete_column(edge_model)
    et_clause, et_params = _et_clause(edge_type, 5, edge_soft_delete_column)
    node_ns, edge_ns, ns_params = _namespace_predicates(
        namespace,
        _namespace_column(node_model),
        _namespace_column(edge_model),
        5 + len(et_params),
    )

    walk_sql = _walk_cte(
        node_table,
        edge_table,
        source_field,
        target_field,
        key_column,
        et_clause,
        node_soft_delete_column,
        node_ns,
        edge_ns,
    )
    sql = f"""
        {walk_sql}
        SELECT DISTINCT path_ids, path_names, hops
        FROM paths
        WHERE id = $3
        ORDER BY hops
        LIMIT $4
    """

    conn = connections.get("default")
    params: list[int | str | UUID] = [
        from_id,
        max_hops,
        to_id,
        max_paths,
        *et_params,
        *ns_params,
    ]
    _, results = await conn.execute_query(sql, params)

    paths = [_path_from_row(_as_path_row(row)) for row in results]
    # Hops come from the returned node lists, never the internal PathRow.
    warn_if_deep(
        max((len(path) - 1 for path in paths), default=0),
        operation="pathfinding.all_paths",
    )
    return paths


async def find_cycles(
    node_model: type[Model],
    edge_model: type[Model],
    max_depth: int = 10,
    edge_type: str | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
    max_cycles: int | None = 100,
    node_key: str | None = None,
    namespace: str | None = None,
) -> list[list[PathNode]]:
    """Detect cycles in the graph.

    Walks every edge (plus both directions of bidirectional edges) and
    returns each simple cycle exactly once — the cycle is canonicalized
    so the walk always starts at its minimum node ID, rotations are not
    duplicated, and walks never circle a cycle more than once.

    :param node_model: Tortoise ORM model for nodes.
    :param edge_model: Tortoise ORM model for edges.
    :param max_depth: Maximum cycle length to detect.
    :param edge_type: Filter by edge type (None = all types).
    :param source_field: Edge field holding the source node id (default ``"source_id"``).
    :param target_field: Edge field holding the target node id (default ``"target_id"``).
    :param max_cycles: Maximum number of cycles to return (``None`` = no limit).
    :param node_key: Node field to join on (default: the model's primary-key
        attribute); when both edge endpoints are UUID fields it must itself be
        a UUID field.
    :param namespace: Optional tenant namespace. When given and the node
        model (or the edge model) declares a ``namespace`` column, the walk
        adds a parameterized ``<column> = $N`` predicate on that alias; models
        without the column keep the exact SQL they generated before. A blank
        namespace raises ``GraphTraversalError``.
    :returns: List of cycles, each cycle is a list of :class:`PathNode` dicts
        (without the repeated closing node).
    :raises GraphTraversalError: If ``source_field``/``target_field`` is not
        declared on the edge model, ``node_key`` is not projectable (or not
        a UUID field for a UUID-endpoint edge model), or ``namespace`` is
        blank.
    :warns UserWarning: When the longest returned cycle's node count
        (``len(cycle)`` — the closing node is stripped, so this equals the
        hop count) reaches :data:`~tortoise_extended.expressions.graph_traversal.DEPTH_WARN_THRESHOLD`
        (5); the message names the measured hops and points at the
        hop-depth guidance in ``docs/guides/performance.md``.

    Usage (illustrative; needs async context + configured DB)::

        cycles = await find_cycles(Entity, Relationship, max_depth=5)
        for cycle in cycles:
            print(" → ".join(n["name"] for n in cycle) + " → " + cycle[0]["name"])
    """
    _validate_edge_fields(edge_model, source_field, target_field)
    _validate_namespace(namespace)
    _, key_column = _node_key_column(
        node_model,
        node_key,
        edge_model=edge_model,
        source_field=source_field,
        target_field=target_field,
    )
    node_table = node_model._meta.db_table
    edge_table = edge_model._meta.db_table
    node_soft_delete_column = _soft_delete_column(node_model)
    edge_soft_delete_column = _soft_delete_column(edge_model)
    et_clause, et_params = _et_clause(edge_type, 2, edge_soft_delete_column)
    limit_cycle_index = 2 + len(et_params)
    if max_cycles is None:
        limit_clause = ""
        cycle_param_count = 0
    else:
        limit_clause = f"\n        LIMIT ${limit_cycle_index}"
        cycle_param_count = 1
    node_ns, edge_ns, ns_params = _namespace_predicates(
        namespace,
        _namespace_column(node_model),
        _namespace_column(edge_model),
        limit_cycle_index + cycle_param_count,
    )
    node_ns_clause = f" AND {node_ns}" if node_ns else ""
    edge_ns_clause = f" AND {edge_ns}" if edge_ns else ""
    # The anchor term selects every node (no WHERE today); the live-row and
    # namespace predicates add one only when the node model projects them.
    anchor_conditions: list[str] = []
    if node_soft_delete_column is not None:
        anchor_conditions.append(_live_predicate("n", node_soft_delete_column))
    if node_ns:
        anchor_conditions.append(node_ns)
    node_anchor = (
        f"\n            WHERE {' AND '.join(anchor_conditions)}"
        if anchor_conditions
        else ""
    )
    node_live = (
        f" AND {_live_predicate('n', node_soft_delete_column)}"
        if node_soft_delete_column is not None
        else ""
    )

    if max_cycles is None:
        params: list[int | str | UUID] = [max_depth, *et_params, *ns_params]
    else:
        params = [max_depth, *et_params, max_cycles, *ns_params]

    key = key_column
    sql = f"""
        WITH RECURSIVE walk AS (
            SELECT
                n.{key} AS start_id,
                n.{key} AS curr_id,
                ARRAY[n.{key}] AS path_ids,
                ARRAY[n.name::text] AS path_names,
                0 AS depth
            FROM {quote_ident(node_table)} n{node_anchor}

            UNION

            SELECT
                w.start_id,
                n.{key} AS curr_id,
                w.path_ids || n.{key},
                w.path_names || n.name,
                w.depth + 1
            FROM walk w
            JOIN {quote_ident(edge_table)} e ON (
                e.{quote_ident(source_field)} = w.curr_id
                OR (e.is_bidirectional AND e.{quote_ident(target_field)} = w.curr_id)
            )
            JOIN {quote_ident(node_table)} n ON (
                (e.{quote_ident(source_field)} = w.curr_id AND n.{key} = e.{quote_ident(target_field)})
                OR (
                    e.is_bidirectional
                    AND e.{quote_ident(target_field)} = w.curr_id
                    AND n.{key} = e.{quote_ident(source_field)}
                )
            )
            WHERE w.depth < $1 {et_clause}{node_live}{node_ns_clause}{edge_ns_clause}
            -- Allow the anchor (depth 0) to take its first hop, but never
            -- extend a walk that has already closed (curr_id = start_id).
            AND (w.depth = 0 OR w.curr_id <> w.start_id)
            -- Close the walk when returning to the start; otherwise only
            -- visit unvisited nodes that sort after the start so each
            -- cycle is reported once, starting at its minimum node.
            AND (n.{key} = w.start_id OR (NOT (n.{key} = ANY(w.path_ids)) AND n.{key} > w.start_id))
        )
        SELECT DISTINCT path_ids, path_names, depth
        FROM walk
        WHERE depth > 0
        AND curr_id = path_ids[1]
        ORDER BY depth
        {limit_clause}
    """

    conn = connections.get("default")
    _, results = await conn.execute_query(sql, params)

    cycles = [
        # The closing start node is repeated at the end of the walk —
        # strip it so the printed cycle reads "a → b → a".
        _path_from_row(_as_path_row(row), strip_closing=True)
        for row in results
    ]
    # Hops come from the returned node lists, never the internal PathRow.
    warn_if_deep(
        max((len(cycle) for cycle in cycles), default=0),
        operation="pathfinding.find_cycles",
    )
    return cycles
