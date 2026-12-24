"""Bounded, fixed-iteration score diffusion over a graph.

Provides :func:`diffuse_scores`, a personalized-PageRank-style propagation
that runs entirely inside PostgreSQL as one recursive CTE.  The iteration
counter lives in the recursive term, so the number of propagation steps is
bounded by the ``iterations`` argument — there is no convergence loop and no
Python-side iteration between queries.

The recurrence is exact and deterministic (see :func:`diffuse_scores` for the
formula): seed nodes start with their seed score, and each iteration pushes
``damping * score / out-degree`` (or the edge-weighted equivalent when the
edge model declares a ``weight`` column) along live outgoing edges.  The
returned score per node is the sum over iterations ``0 .. iterations``; values
are not rounded.

Soft-delete and namespace filtering reuse the shipped helpers
(:func:`~tortoise_extended.expressions._soft_delete.soft_delete_column`,
:func:`~tortoise_extended.expressions._edge_filter.live_predicate`,
:func:`~tortoise_extended.expressions._edge_filter.namespace_column` and
:func:`~tortoise_extended.expressions._edge_filter.namespace_predicate`), so
models without those columns generate the same SQL they always did.

Usage::

    from tortoise_extended.expressions.diffusion import diffuse_scores

    scores = await diffuse_scores(
        NodeModel,
        EdgeModel,
        seeds={seed_uuid: 1.0},
        iterations=5,
        damping=0.85,
        namespace="tenant-a",
    )
    ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)

Raw-SQL pattern (escape hatch): the same propagation can be written directly
as a ``WITH RECURSIVE`` statement with an iteration counter, a ``VALUES`` list
of seeds and an out-degree normalization — use raw ``RecursiveCTE`` when the
normalization or teleport term differs.  Community detection is intentionally
not part of this helper and remains parked (``plan.md`` §I.4 item 10).
"""

import math
from collections.abc import Mapping
from typing import TYPE_CHECKING, cast, override
from uuid import UUID

from pypika_tortoise.context import SqlContext
from pypika_tortoise.queries import QueryBuilder, Table
from pypika_tortoise.terms import (
    Case,
    ContainsCriterion,
    Criterion,
    Field,
    LiteralValue,
    Parameter,
    Term,
    Tuple,
    ValueWrapper,
)
from pypika_tortoise.terms import Function as PypikaFunction
from tortoise import connections

from tortoise_extended._endpoint import is_uuid_field
from tortoise_extended._types import RowMapping, RowValue
from tortoise_extended.exceptions import GraphTraversalError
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
from tortoise_extended.expressions.recursive_cte import RecursiveCTE

if TYPE_CHECKING:
    from tortoise.backends.base.client import BaseDBAsyncClient
    from tortoise.models import Model

__all__ = ["diffuse_scores"]

_SOURCE_FIELD = "source_id"
_TARGET_FIELD = "target_id"
_DIFFUSION_CTE = "diffuse"


class _SqlCriterion(Criterion):
    """Criterion rendering an already-built, parameterized SQL predicate."""

    def __init__(self, sql: str) -> None:
        super().__init__()
        self._sql = sql

    @override
    def get_sql(self, ctx: SqlContext) -> str:
        return self._sql


def _validate_iterations(iterations: int) -> None:
    """Validate the fixed iteration bound.

    :param iterations: Iteration count supplied by the caller.
    :raises GraphTraversalError: When *iterations* is not a positive ``int``
        (``bool`` is rejected because its type is not ``int``).
    """
    if type(iterations) is not int or iterations < 1:
        raise GraphTraversalError(
            f"iterations must be a positive integer; got {iterations!r}"
        )


def _validate_damping(damping: float) -> None:
    """Validate the damping factor.

    :param damping: Damping factor supplied by the caller.
    :raises GraphTraversalError: When *damping* is non-numeric, non-finite or
        outside the closed interval ``[0, 1]``.
    """
    if type(damping) is not int and type(damping) is not float:
        raise GraphTraversalError(
            f"damping must be a number in [0, 1]; got {damping!r}"
        )
    value = float(damping)
    if not math.isfinite(value) or value < 0.0 or value > 1.0:
        raise GraphTraversalError(
            f"damping must be a finite number in [0, 1]; got {damping!r}"
        )


def _validate_namespace(namespace: str | None) -> None:
    """Reject a blank namespace before building any SQL.

    :param namespace: Optional tenant namespace.
    :raises GraphTraversalError: If *namespace* is given but blank.
    """
    if namespace is not None and not namespace.strip():
        raise GraphTraversalError(
            f"namespace must be a non-empty string; got {namespace!r}"
        )


def _edge_endpoint_columns(edge_model: type[Model]) -> tuple[str, str]:
    """Resolve the projected columns of the conventional edge endpoints.

    ``source_id`` / ``target_id`` are the conventional endpoint field names;
    a model may map a renamed field onto a renamed column
    (``source_id = fields.UUIDField(source_field="src_id")``), so the SQL
    builder reads the column names from ``_meta.fields_db_projection``.

    :param edge_model: The Tortoise ORM model for graph edges.
    :returns: ``(source_column, target_column)`` projected column names.
    :raises GraphTraversalError: If ``source_id`` or ``target_id`` is not
        declared on the edge model's ``_meta.fields_map`` or has no projected
        column in ``_meta.fields_db_projection``.
    """
    edge_fields = edge_model._meta.fields_map
    projection = edge_model._meta.fields_db_projection
    for name in (_SOURCE_FIELD, _TARGET_FIELD):
        if name not in edge_fields:
            raise GraphTraversalError(
                f"Unknown edge field {name!r} on {edge_model.__name__}; "
                f"expected one of {', '.join(sorted(edge_fields))}"
            )
        if name not in projection:
            raise GraphTraversalError(
                f"Edge field {name!r} on {edge_model.__name__} has no "
                "projected column; expected one of "
                f"{', '.join(sorted(projection))}"
            )
    return projection[_SOURCE_FIELD], projection[_TARGET_FIELD]


def _validated_seeds(seeds: Mapping[UUID, float]) -> list[tuple[UUID, float]]:
    """Validate and normalize the seed mapping.

    :param seeds: Seed node keys mapped to initial scores.
    :returns: Seed entries in mapping insertion order as ``(UUID, float)``.
    :raises GraphTraversalError: When *seeds* is empty, a key is not a
        :class:`~uuid.UUID`, or a score is not a finite number.
    """
    if not seeds:
        raise GraphTraversalError(
            f"seeds must be a non-empty mapping of UUID to score; got {seeds!r}"
        )
    items: list[tuple[UUID, float]] = []
    for key, raw_score in seeds.items():
        if type(key) is not UUID:
            raise GraphTraversalError(f"seeds keys must be UUID instances; got {key!r}")
        if type(raw_score) is not int and type(raw_score) is not float:
            raise GraphTraversalError(
                f"seed score for {key!r} must be a finite number; got {raw_score!r}"
            )
        score = float(raw_score)
        if not math.isfinite(score):
            raise GraphTraversalError(
                f"seed score for {key!r} must be a finite number; got {raw_score!r}"
            )
        items.append((key, score))
    return items


def _weight_column(edge_model: type[Model]) -> str | None:
    """Return the column an edge model projects for its ``weight`` field.

    :param edge_model: The Tortoise ORM model for graph edges.
    :returns: The projected weight column name, or ``None`` when the model
        declares no weight column.
    """
    projection = edge_model._meta.fields_db_projection
    if "weight" in projection:
        return projection["weight"]
    if "weight" in projection.values():
        return "weight"
    return None


def _namespace_bindings(
    namespace: str | None,
    node_column: str | None,
    edge_column: str | None,
) -> tuple[str | None, str | None, list[str]]:
    """Resolve which aliases need a namespace predicate and bind the value.

    :param namespace: Optional tenant namespace.
    :param node_column: The node model's namespace column, or ``None``.
    :param edge_column: The edge model's namespace column, or ``None``.
    :returns: ``(node_column, edge_column, params)``; the columns are returned
        only when a predicate will actually be emitted, and *params* holds the
        single namespace value (empty when no model projects the column, so
        models without it emit unchanged SQL).
    """
    if namespace is None:
        return None, None, []
    if node_column is None and edge_column is None:
        return None, None, []
    return node_column, edge_column, [namespace]


def _seed_score_case(node_key: Field, seeds: list[tuple[UUID, float]]) -> Case:
    """Build the anchor ``CASE`` selecting each seed's score by node key."""
    case = Case()
    for index, _ in enumerate(seeds):
        id_param = Parameter(f"${2 * index + 1}")
        score_param = Parameter(f"${2 * index + 2}::double precision")
        case = case.when(node_key == id_param, score_param)
    return case.else_(0.0)


def _weighted_contribution(
    d: Table, e: Table, weight_column: str | None, damping_index: int
) -> Term:
    """Build the recursive-step score expression for one edge row."""
    score = Field("score", table=d)
    damping = Parameter(f"${damping_index}::double precision")
    if weight_column is None:
        return damping * score
    return damping * score * Field(weight_column, table=e)


def _seed_row_float(row: RowMapping, key: str) -> float:
    """Read a numeric result cell, raising when the cell is not a number."""
    value = row.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise GraphTraversalError(
            f"diffusion result column {key!r} must be numeric; got {value!r}"
        )
    return float(value)


def _row_node_uuid(row: RowMapping) -> UUID:
    """Read the node key result cell and narrow it to :class:`~uuid.UUID`."""
    value = cast(int | str | UUID | None, row.get("id"))
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError as exc:
            raise GraphTraversalError(
                f"diffusion result node id {value!r} is not a UUID"
            ) from exc
    raise GraphTraversalError(f"diffusion result node id must be a UUID; got {value!r}")


def _build_sql_and_params(
    node_model: type[Model],
    edge_model: type[Model],
    seeds: list[tuple[UUID, float]],
    iterations: int,
    damping: float,
    namespace: str | None,
    *,
    node_key: str | None,
    endpoint_columns: tuple[str, str],
) -> tuple[str, list[RowValue | UUID]]:
    """Build the single recursive-CTE diffusion statement and bound values."""
    node_table = node_model._meta.db_table
    edge_table = edge_model._meta.db_table
    node_soft_delete_column = _soft_delete_column(node_model)
    edge_soft_delete_column = _soft_delete_column(edge_model)
    source_column, target_column = endpoint_columns
    key_field, _ = _node_key_column(
        node_model,
        node_key,
        edge_model=edge_model,
        source_field=_SOURCE_FIELD,
        target_field=_TARGET_FIELD,
    )
    key_field_obj = node_model._meta.fields_map.get(key_field)
    if key_field_obj is not None and not is_uuid_field(key_field_obj):
        raise GraphTraversalError(
            f"diffuse_scores() requires a UUID node key on "
            f"{node_model.__name__}; key field {key_field!r} is not a UUID "
            "field (pass node_key='uid' for a UUID column)"
        )
    key_column = node_model._meta.fields_db_projection[key_field]
    weight_column = _weight_column(edge_model)

    seed_count = len(seeds)
    damping_index = 2 * seed_count + 1
    iterations_index = 2 * seed_count + 2
    namespace_index = 2 * seed_count + 3
    node_ns_column, edge_ns_column, ns_params = _namespace_bindings(
        namespace,
        _namespace_column(node_model),
        _namespace_column(edge_model),
    )

    n = Table(node_table, alias="n")
    e = Table(edge_table, alias="e")
    d = Table(_DIFFUSION_CTE, alias="d")
    n_target = Table(node_table, alias="n_target")
    e_target = Table(edge_table, alias="e_target")

    node_key_field = Field(key_column, table=n)
    # The recursive CTE projects its node key under the fixed alias ``id``, so
    # CTE-side references (``table=d``) always address ``d.id`` even when the
    # underlying join column is renamed (``node_key='uid'``).
    node_key_d = Field("id", table=d)
    node_key_target = Field(key_column, table=n_target)
    edge_source = Field(source_column, table=e)
    edge_target = Field(target_column, table=e)
    edge_target_source = Field(source_column, table=e_target)
    edge_target_target = Field(target_column, table=e_target)

    seed_id_params = [Parameter(f"${2 * index + 1}") for index in range(seed_count)]
    anchor = (
        QueryBuilder()
        .from_(n)
        .select(
            node_key_field.as_("id"),
            _seed_score_case(node_key_field, seeds).as_("score"),
            ValueWrapper(0).as_("iteration"),
        )
        .where(ContainsCriterion(node_key_field, Tuple(*seed_id_params)))
    )
    if node_soft_delete_column is not None:
        anchor = anchor.where(
            _SqlCriterion(_live_predicate("n", node_soft_delete_column))
        )
    if node_ns_column is not None:
        anchor = anchor.where(
            _SqlCriterion(_namespace_predicate("n", node_ns_column, namespace_index))
        )

    degree_query = (
        QueryBuilder()
        .from_(e_target)
        .join(n_target)
        .on(node_key_target == edge_target_target)
        .select(
            PypikaFunction("SUM", Field(weight_column, table=e_target))
            if weight_column is not None
            else PypikaFunction("COUNT", LiteralValue("*"))
        )
        .where(edge_target_source == node_key_d)
    )
    if edge_soft_delete_column is not None:
        degree_query = degree_query.where(
            _SqlCriterion(_live_predicate("e_target", edge_soft_delete_column))
        )
    if edge_ns_column is not None:
        degree_query = degree_query.where(
            _SqlCriterion(
                _namespace_predicate("e_target", edge_ns_column, namespace_index)
            )
        )
    if node_soft_delete_column is not None:
        degree_query = degree_query.where(
            _SqlCriterion(_live_predicate("n_target", node_soft_delete_column))
        )
    if node_ns_column is not None:
        degree_query = degree_query.where(
            _SqlCriterion(
                _namespace_predicate("n_target", node_ns_column, namespace_index)
            )
        )
    numerator = _weighted_contribution(d, e, weight_column, damping_index)
    if weight_column is None:
        contribution: Term = numerator / degree_query
    else:
        contribution = PypikaFunction(
            "COALESCE",
            numerator / PypikaFunction("NULLIF", degree_query, ValueWrapper(0.0)),
            ValueWrapper(0.0),
        )

    step = (
        QueryBuilder()
        .from_(d)
        .join(e)
        .on(edge_source == node_key_d)
        .join(n)
        .on(node_key_field == edge_target)
        .select(
            node_key_field.as_("id"),
            contribution.as_("score"),
            (Field("iteration", table=d) + 1).as_("iteration"),
        )
        .where(Field("iteration", table=d) < Parameter(f"${iterations_index}::integer"))
    )
    if edge_soft_delete_column is not None:
        step = step.where(_SqlCriterion(_live_predicate("e", edge_soft_delete_column)))
    if edge_ns_column is not None:
        step = step.where(
            _SqlCriterion(_namespace_predicate("e", edge_ns_column, namespace_index))
        )
    if node_soft_delete_column is not None:
        step = step.where(_SqlCriterion(_live_predicate("n", node_soft_delete_column)))
    if node_ns_column is not None:
        step = step.where(
            _SqlCriterion(_namespace_predicate("n", node_ns_column, namespace_index))
        )

    built = RecursiveCTE(_DIFFUSION_CTE).anchor(anchor).union(step).build()
    final_query = (
        QueryBuilder()
        .from_(built)
        .select(Field("id"), PypikaFunction("SUM", Field("score")).as_("score"))
        .groupby(Field("id"))
        .orderby(Field("id"))
    )
    sql = final_query.get_sql()
    params: list[RowValue | UUID] = []
    for seed_key, seed_score in seeds:
        params.append(seed_key)
        params.append(seed_score)
    params.append(float(damping))
    params.append(iterations)
    params.extend(ns_params)
    return sql, params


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
) -> dict[UUID, float]:
    """Diffuse seed scores across a graph in bounded fixed iterations.

    Uses one recursive CTE with an iteration counter in the recursive term.
    Let ``s_0(v) = seeds[v]`` for each live, in-namespace seed node (other
    nodes start at ``0``).  For each iteration ``t = 1 .. iterations``::

        s_t(v) = damping * sum_{u -> v} s_{t-1}(u) * w(u, v) / W(u)

    where ``u -> v`` ranges over the live outgoing edges of ``u`` (restricted
    by the edge's soft-delete and namespace predicates) whose target node is
    live and in the requested namespace, and ``W(u)`` is the sum of those
    same edges' weights.  When the edge model declares no ``weight`` column,
    ``w(u, v) = 1.0`` and ``W(u)`` is the live out-degree.

    The returned value for each reached node is the sum over all iterations,
    including the base term::

        score(v) = sum_{t=0}^{iterations} s_t(v)

    Seed nodes therefore keep their seed score and also accumulate any flow
    that returns to them.  Scores are not rounded; the returned ``float``
    values are the PostgreSQL ``double precision`` sums.

    Soft-delete and namespace predicates are applied to both seeds (anchor)
    and reached nodes, and to edges; models lacking those columns generate
    the exact same predicates as before (none).  Edge endpoint fields must be
    declared as ``source_id`` / ``target_id`` on ``edge_model``; their
    projected column names are resolved from ``_meta.fields_db_projection``,
    so models mapping the endpoint fields onto renamed columns are supported.
    The node join key must be a UUID field.

    :param node_model: Tortoise ORM model for nodes.
    :param edge_model: Tortoise ORM model for edges.
    :param seeds: Seed node UUIDs mapped to their initial score values.
    :param iterations: Number of propagation steps (must be a positive
        integer; ``bool`` is rejected).
    :param damping: Damping factor in ``[0, 1]`` (finite number).
    :param namespace: Optional tenant namespace; a blank value is rejected.
    :param node_key: Node field to join on; ``None`` selects the model's
        primary-key attribute.  The resolved field must be a UUID field —
        pass ``node_key="uid"`` for models (such as ``UnifiedNode``) whose
        UUID column is not the primary key.
    :param using_db: Optional DB connection; ``None`` uses the default.
    :returns: Mapping of every reached node UUID to its unrounded score.
    :raises GraphTraversalError: If ``iterations`` is not a positive int,
        ``damping`` is non-numeric/non-finite/outside ``[0, 1]``, ``seeds`` is
        empty or has a non-UUID key or non-finite score, ``namespace`` is
        blank, ``edge_model`` lacks projected ``source_id`` / ``target_id``
        endpoints, or the resolved node key field is unknown, not projectable
        or not a UUID field.
    """
    _validate_iterations(iterations)
    _validate_damping(damping)
    _validate_namespace(namespace)
    endpoint_columns = _edge_endpoint_columns(edge_model)
    seed_items = _validated_seeds(seeds)

    sql, params = _build_sql_and_params(
        node_model,
        edge_model,
        seed_items,
        iterations,
        damping,
        namespace,
        node_key=node_key,
        endpoint_columns=endpoint_columns,
    )
    conn = using_db if using_db is not None else connections.get("default")
    # asyncpg accepts UUID parameters; the local client stub's Sequence type
    # predates UUID support, so narrow the values at this driver boundary.
    driver_params = cast(list[str | int | float | None], params)
    _, results = await conn.execute_query(sql, driver_params)
    scores: dict[UUID, float] = {}
    for row in results:
        scores[_row_node_uuid(row)] = _seed_row_float(row, "score")
    return scores
