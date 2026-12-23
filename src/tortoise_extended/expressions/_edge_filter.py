"""Shared raw-SQL helpers for graph expression modules.

The recursive-CTE based modules (``graph_traversal``, ``pathfinding``,
``graph_vector_search``) and the hybrid builders each build parameterized
``edge_type`` filters, soft-delete predicates and optional namespace predicates
for their statements. The helpers live here so the SQL shape, the predicate
text and the ``$N`` placeholder numbering stay consistent across callers.

The soft-delete predicate keys on the **column** a model projects — the rule
:func:`tortoise_extended.expressions._soft_delete.soft_delete_column`
implements — so a renamed soft-delete field (``removed_at`` mapped onto
``deleted_at``) is filtered like the ordinary ``deleted_at`` field. Callers
pass ``None`` for a model with no such column and generate the SQL they always
did. The namespace helpers follow the same column-based rule: a model that
projects no ``namespace`` column keeps the exact SQL it generated before.
"""

import keyword

from pglast.keywords import RESERVED_KEYWORDS
from tortoise.models import Model

from tortoise_extended._quote import quote_ident


def _bare_column(column: str) -> bool:
    """Return whether *column* can be emitted unquoted unchanged.

    A plain lowercase ASCII identifier that is neither a Python keyword nor a
    reserved PostgreSQL keyword folds to the same name unquoted; anything else
    (mixed case, spaces, keywords such as ``order``) must be quoted so the
    predicate targets the column the model actually projects.
    """
    return (
        column.isascii()
        and column.isidentifier()
        and column.islower()
        and not keyword.iskeyword(column)
        and column not in RESERVED_KEYWORDS
    )


def namespace_column(model: type[Model]) -> str | None:
    """Return the column a model projects for its ``namespace`` partition.

    Mirrors
    :func:`~tortoise_extended.expressions._soft_delete.soft_delete_column`:
    an ordinary ``namespace`` field declares the column through its
    ``source_field``, and a renamed field mapped onto it
    (``tenant = fields.CharField(source_field="namespace")``) projects the
    same column. A model with no namespace column returns ``None`` so callers
    can keep the emitted SQL byte-identical.

    Args:
        model: The model the statement selects from.

    Returns:
        The namespace column name, or ``None`` when the model projects none.
    """
    projection = model._meta.fields_db_projection
    if "namespace" in projection:
        return projection["namespace"]
    if "namespace" in projection.values():
        return "namespace"
    return None


def namespace_field(model: type[Model]) -> str | None:
    """Return the model field name that projects the ``namespace`` column.

    Complements :func:`namespace_column`: the raw SQL builders need the
    projected *column*, while a queryset/attribute-based caller (the
    :class:`~tortoise_extended.expressions.graph.Graph` facade) needs the
    model *field* name to read or filter on. An ordinary ``namespace`` field
    returns ``"namespace"``; a renamed field mapped onto the column
    (``tenant = fields.CharField(source_field="namespace")``) returns
    ``"tenant"``. A model projecting no namespace column returns ``None``.

    Args:
        model: The model to inspect.

    Returns:
        The field name mapped onto the ``namespace`` column, or ``None``.
    """
    projection = model._meta.fields_db_projection
    if "namespace" in projection:
        return "namespace"
    for field_name, column in projection.items():
        if column == "namespace":
            return field_name
    return None


def namespace_predicate(alias: str, column: str, param_index: int) -> str:
    """Return the parameterized namespace predicate for *alias*.

    Args:
        alias: SQL alias of the node, edge or row table inside the query.
        column: The namespace column the model projects, as
            :func:`namespace_column` resolves it.
        param_index: Positional ``$N`` parameter number to bind the namespace
            value to (never interpolated into the SQL text).

    Returns:
        ``"<alias>.<quoted column> = $<param_index>"``.
    """
    return f"{alias}.{quote_ident(column)} = ${param_index}"


def live_predicate(alias: str, column: str = "deleted_at") -> str:
    """Return the soft-delete predicate for *alias* (no leading ``AND``).

    Args:
        alias: SQL alias of the node or edge table inside the CTE.
        column: The soft-delete column the model projects, as
            :func:`tortoise_extended.expressions._soft_delete.soft_delete_column`
            resolves it. The default is the ordinary ``deleted_at`` shape, so
            the emitted text is unchanged for it.

    Returns:
        ``"<alias>.<column> IS NULL"`` — the same condition
        ``SoftDeleteQuerySet`` injects eagerly at queryset construction. A
        plain lowercase identifier is emitted bare (byte-identical for the
        default ``deleted_at``); any other projected column name is
        double-quoted.
    """
    if _bare_column(column):
        return f"{alias}.{column} IS NULL"
    return f"{alias}.{quote_ident(column)} IS NULL"


def et_clause(
    edge_type: str | None,
    param_index: int,
    soft_delete_column: str | None = None,
) -> tuple[str, list[str]]:
    """Build a parameterized ``edge_type`` filter for the recursive step.

    Args:
        edge_type: Optional edge type to filter on.
        param_index: Positional ``$N`` parameter number to use.
        soft_delete_column: The edge model's soft-delete column, as
            :func:`tortoise_extended.expressions._soft_delete.soft_delete_column`
            resolves it, or ``None`` when the edge model projects none. When
            set, the edge live-row predicate (``e.<column> IS NULL``) is
            appended.

    Returns:
        Tuple of ``(sql_clause, params)`` where the clause is empty and
        params is an empty list when neither filter applies.
    """
    clauses: list[str] = []
    params: list[str] = []
    if edge_type is not None:
        clauses.append(f"e.edge_type = ${param_index}")
        params.append(edge_type)
    if soft_delete_column is not None:
        clauses.append(live_predicate("e", soft_delete_column))
    if not clauses:
        return "", []
    return "AND " + " AND ".join(clauses), params
