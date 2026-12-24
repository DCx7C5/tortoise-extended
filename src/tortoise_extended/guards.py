"""Opt-in cost and latency guards for graph and retrieval queries.

This module ships two small, explicit building blocks — nothing in the core
query builders applies a budget or a timeout on its own, and defaults stay
unchanged:

* :class:`QueryBudget` — a frozen, slotted record of optional upper bounds
  (``max_hops``, ``max_depth``, ``max_results``, ``statement_timeout_ms``)
  that callers thread to their own query code.
* :func:`validate_budget` — validates those bounds and returns a
  :class:`QueryBudget`, raising :class:`FieldDefinitionError` when a supplied
  value is not a positive integer.
* :func:`apply_statement_timeout` — executes the parameterized,
  transaction-scoped ``SELECT set_config('statement_timeout', $1, true)``
  statement so the timeout resets automatically at ``COMMIT`` / ``ROLLBACK``.

No caching layer and no token estimation lives here; the guards are purely
opt-in helpers.

Usage::

    from tortoise_extended.guards import (
        QueryBudget,
        apply_statement_timeout,
        validate_budget,
    )

    try:
        budget = validate_budget(max_hops=3, max_results=20, statement_timeout_ms=500)
    except FieldDefinitionError as exc:
        raise SystemExit(str(exc)) from exc

    async with in_transaction() as conn:
        await apply_statement_timeout(conn, budget)
        rows = await run_bounded_query(conn, budget)

    # Or pass a bare millisecond value:
    await apply_statement_timeout(conn, 250)
"""

from dataclasses import dataclass

from tortoise.backends.base.client import BaseDBAsyncClient

from tortoise_extended.exceptions import FieldDefinitionError

__all__ = ["QueryBudget", "apply_statement_timeout", "validate_budget"]


@dataclass(frozen=True, slots=True)
class QueryBudget:
    """Upper bounds for an individual graph or retrieval query.

    Every field is optional and defaults to ``None`` meaning "no bound".
    Instances are validated through :func:`validate_budget`; constructing a
    ``QueryBudget`` directly does not validate its values.

    Attributes:
        max_hops: Maximum graph traversal hop count.
        max_depth: Maximum recursive traversal depth.
        max_results: Maximum number of result rows.
        statement_timeout_ms: Transaction-scoped PostgreSQL statement timeout
            in milliseconds.
    """

    max_hops: int | None = None
    max_depth: int | None = None
    max_results: int | None = None
    statement_timeout_ms: int | None = None


def _validate_positive_int(name: str, value: int | None) -> None:
    """Raise :class:`FieldDefinitionError` unless ``value`` is ``None`` or a positive int.

    :param name: Budget field name used in the error message.
    :param value: Value to validate.
    :raises FieldDefinitionError: When ``value`` is not ``None`` and is a
        ``bool``, a non-``int``, or not greater than zero.
    """
    if value is None:
        return
    # `type(x) is not int` rejects both bool (whose type is bool) and other
    # non-int values; an `isinstance(x, int)` on the narrowed `int | None`
    # view is flagged as unnecessary by basedpyright.
    if type(value) is not int or value <= 0:
        msg = f"{name} must be a positive int, got {value!r}"
        raise FieldDefinitionError(msg)


def validate_budget(
    *,
    max_hops: int | None = None,
    max_depth: int | None = None,
    max_results: int | None = None,
    statement_timeout_ms: int | None = None,
) -> QueryBudget:
    """Validate budget bounds and return a frozen :class:`QueryBudget`.

    Each non-``None`` argument must be an ``int`` (``bool`` is rejected) that
    is greater than zero.

    :param max_hops: Maximum graph traversal hop count.
    :param max_depth: Maximum recursive traversal depth.
    :param max_results: Maximum number of result rows.
    :param statement_timeout_ms: Transaction-scoped statement timeout in
        milliseconds.
    :returns: The validated frozen :class:`QueryBudget`.
    :raises FieldDefinitionError: When a supplied bound is not a positive
        integer; the message names the offending field and value.
    """
    values: tuple[tuple[str, int | None], ...] = (
        ("max_hops", max_hops),
        ("max_depth", max_depth),
        ("max_results", max_results),
        ("statement_timeout_ms", statement_timeout_ms),
    )
    for name, value in values:
        _validate_positive_int(name, value)
    return QueryBudget(
        max_hops=max_hops,
        max_depth=max_depth,
        max_results=max_results,
        statement_timeout_ms=statement_timeout_ms,
    )


def _validated_timeout_ms(budget_or_ms: QueryBudget | int) -> int:
    """Resolve and validate the millisecond timeout for a budget or bare int.

    :param budget_or_ms: A :class:`QueryBudget` or a bare millisecond value.
    :returns: The validated positive timeout in milliseconds.
    :raises FieldDefinitionError: When the value is missing, a ``bool``, a
        non-``int``, or not greater than zero.
    """
    value: int | None = (
        budget_or_ms.statement_timeout_ms
        if isinstance(budget_or_ms, QueryBudget)
        else budget_or_ms
    )
    # `type(x) is not int` rejects both bool (whose type is bool) and other
    # non-int values; an `isinstance(x, int)` on the narrowed `int | None`
    # view is flagged as unnecessary by basedpyright.
    if value is None or type(value) is not int or value <= 0:
        msg = f"statement_timeout_ms must be a positive int, got {value!r}"
        raise FieldDefinitionError(msg)
    return value


async def apply_statement_timeout(
    connection: BaseDBAsyncClient,
    budget_or_ms: QueryBudget | int,
) -> None:
    """Apply a transaction-scoped PostgreSQL ``statement_timeout``.

    The timeout is set with ``SELECT set_config('statement_timeout', $1, true)``
    where the third argument ``true`` marks the setting as local to the
    current transaction (it resets at ``COMMIT`` / ``ROLLBACK``). The duration
    is bound as a parameterized PostgreSQL text value (``"<ms>ms"``), never
    interpolated into the SQL string.

    :param connection: Database connection to execute the statement on.
    :param budget_or_ms: A :class:`QueryBudget` carrying a non-``None``
        ``statement_timeout_ms``, or a bare positive millisecond value.
    :raises FieldDefinitionError: When the millisecond value is missing,
        a ``bool``, a non-``int``, or not greater than zero.
    """
    timeout_ms = _validated_timeout_ms(budget_or_ms)
    duration = f"{timeout_ms}ms"
    sql = "SELECT set_config('statement_timeout', $1, true)"
    _ = await connection.execute_query(sql, [duration])
