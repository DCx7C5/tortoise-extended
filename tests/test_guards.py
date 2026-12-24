"""Unit tests for the opt-in cost/latency guards in ``tortoise_extended.guards``.

Every test is offline: :class:`QueryBudget` and :func:`validate_budget` are
pure, and :func:`apply_statement_timeout` is exercised against a small async
recording connection that mirrors ``FakeConn`` in
``test_graph_traversal_struct.py`` — no Postgres, no Docker, no skip marker.
"""

from collections.abc import Sequence
from dataclasses import FrozenInstanceError
from typing import cast

import pytest
from tortoise.backends.base.client import BaseDBAsyncClient

from tortoise_extended._types import RowMapping, RowValue
from tortoise_extended.exceptions import FieldDefinitionError
from tortoise_extended.guards import (
    QueryBudget,
    apply_statement_timeout,
    validate_budget,
)

_FIELDS: tuple[str, ...] = (
    "max_hops",
    "max_depth",
    "max_results",
    "statement_timeout_ms",
)


# ---------------------------------------------------------------------------
# Fake connection infrastructure
# ---------------------------------------------------------------------------


class FakeConn:
    """Records every ``execute_query(sql, params)`` call and returns empty rows."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[RowValue]]] = []

    async def execute_query(
        self, sql: str, params: list[RowValue] | None = None
    ) -> tuple[int, Sequence[RowMapping | tuple[RowValue, ...]]]:
        self.calls.append((sql, list(params or [])))
        return (0, ())


def _client(conn: FakeConn) -> BaseDBAsyncClient:
    """Cast the recording double to the connection type the guard annotates."""
    return cast(BaseDBAsyncClient, cast(object, conn))


def _validate_with(field: str, value: object) -> QueryBudget:
    """Call ``validate_budget`` with exactly one keyword field set to ``value``."""
    typed = cast(int | None, value)
    match field:
        case "max_hops":
            return validate_budget(max_hops=typed)
        case "max_depth":
            return validate_budget(max_depth=typed)
        case "max_results":
            return validate_budget(max_results=typed)
        case "statement_timeout_ms":
            return validate_budget(statement_timeout_ms=typed)
        case _:
            raise AssertionError(f"unknown budget field: {field!r}")


# ---------------------------------------------------------------------------
# QueryBudget
# ---------------------------------------------------------------------------


class TestQueryBudget:
    """Frozen, slotted record with all-``None`` defaults."""

    def test_defaults_are_all_none(self) -> None:
        budget = QueryBudget()
        assert budget.max_hops is None
        assert budget.max_depth is None
        assert budget.max_results is None
        assert budget.statement_timeout_ms is None

    def test_direct_construction_does_not_validate(self) -> None:
        """Direct construction stores raw values; ``validate_budget`` is the gate."""
        budget = QueryBudget(max_hops=0, statement_timeout_ms=-5)
        assert budget.max_hops == 0
        assert budget.statement_timeout_ms == -5

    def test_instance_is_slotted(self) -> None:
        assert not hasattr(QueryBudget(), "__dict__")

    @pytest.mark.parametrize("field", _FIELDS)
    def test_assignment_raises_frozen_instance_error(self, field: str) -> None:
        budget = QueryBudget()
        with pytest.raises(FrozenInstanceError):
            setattr(budget, field, 1)
        assert getattr(budget, field) is None


# ---------------------------------------------------------------------------
# validate_budget
# ---------------------------------------------------------------------------


class TestValidateBudget:
    """Positive-int validation and field-named ``FieldDefinitionError`` rejection."""

    def test_all_none_returns_default_budget(self) -> None:
        assert validate_budget() == QueryBudget()

    def test_explicit_none_is_accepted(self) -> None:
        budget = validate_budget(
            max_hops=None,
            max_depth=None,
            max_results=None,
            statement_timeout_ms=None,
        )
        assert budget == QueryBudget()

    @pytest.mark.parametrize("value", [1, 7, 250])
    @pytest.mark.parametrize("field", _FIELDS)
    def test_positive_int_passes_through(self, field: str, value: int) -> None:
        budget = _validate_with(field, value)
        assert getattr(budget, field) == value
        for other in _FIELDS:
            if other != field:
                assert getattr(budget, other) is None

    def test_all_fields_together(self) -> None:
        budget = validate_budget(
            max_hops=3,
            max_depth=4,
            max_results=20,
            statement_timeout_ms=500,
        )
        assert budget == QueryBudget(
            max_hops=3,
            max_depth=4,
            max_results=20,
            statement_timeout_ms=500,
        )

    @pytest.mark.parametrize(
        "value",
        [0, -1, -250, True, False, 1.5, 0.0, 250.0, "250", "3", "1; DROP TABLE nodes"],
    )
    @pytest.mark.parametrize("field", _FIELDS)
    def test_invalid_value_rejected(self, field: str, value: object) -> None:
        with pytest.raises(FieldDefinitionError) as excinfo:
            _validate_with(field, value)
        message = str(excinfo.value)
        assert field in message
        assert repr(value) in message


# ---------------------------------------------------------------------------
# apply_statement_timeout
# ---------------------------------------------------------------------------


class TestApplyStatementTimeout:
    """Parameterized, transaction-scoped ``set_config('statement_timeout', ...)``."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("milliseconds", "expected_param"),
        [(1, "1ms"), (250, "250ms"), (60_000, "60000ms")],
    )
    async def test_bare_int_executes_parameterized_set_config(
        self, milliseconds: int, expected_param: str
    ) -> None:
        conn = FakeConn()
        await apply_statement_timeout(_client(conn), milliseconds)
        assert len(conn.calls) == 1
        sql, params = conn.calls[0]
        assert sql == "SELECT set_config('statement_timeout', $1, true)"
        assert expected_param not in sql
        assert params == [expected_param]

    @pytest.mark.asyncio
    async def test_budget_timeout_executes_parameterized_set_config(self) -> None:
        conn = FakeConn()
        budget = QueryBudget(max_hops=3, max_results=20, statement_timeout_ms=250)
        await apply_statement_timeout(_client(conn), budget)
        assert len(conn.calls) == 1
        sql, params = conn.calls[0]
        assert sql == "SELECT set_config('statement_timeout', $1, true)"
        assert "250" not in sql
        assert params == ["250ms"]

    @pytest.mark.asyncio
    async def test_sql_is_value_independent(self) -> None:
        """Changing the timeout never changes the SQL text, only the bound params."""
        first, second = FakeConn(), FakeConn()
        await apply_statement_timeout(_client(first), 250)
        await apply_statement_timeout(_client(second), 9999)
        assert first.calls[0][0] == second.calls[0][0]
        assert "250" not in first.calls[0][0]
        assert "9999" not in second.calls[0][0]
        assert first.calls[0][1] == ["250ms"]
        assert second.calls[0][1] == ["9999ms"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "budget",
        [
            QueryBudget(),
            QueryBudget(max_hops=3),
            QueryBudget(max_depth=2, max_results=10),
        ],
    )
    async def test_budget_without_timeout_raises(self, budget: QueryBudget) -> None:
        conn = FakeConn()
        with pytest.raises(FieldDefinitionError) as excinfo:
            await apply_statement_timeout(_client(conn), budget)
        message = str(excinfo.value)
        assert "statement_timeout_ms" in message
        assert "None" in message
        assert conn.calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "value",
        [0, -1, -250, True, False, 1.5, "250", "250ms", "250; DROP TABLE nodes", None],
    )
    async def test_invalid_bare_value_raises_without_touching_connection(
        self, value: object
    ) -> None:
        conn = FakeConn()
        with pytest.raises(FieldDefinitionError) as excinfo:
            await apply_statement_timeout(_client(conn), cast(int, value))
        message = str(excinfo.value)
        assert "statement_timeout_ms" in message
        assert repr(value) in message
        assert conn.calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", [0, -1, True, False, 1.5, None])
    async def test_invalid_unvalidated_budget_timeout_raises_and_skips_connection(
        self, value: object
    ) -> None:
        """A directly constructed budget skips ``validate_budget``; apply re-checks."""
        budget = QueryBudget(statement_timeout_ms=cast(int | None, value))
        conn = FakeConn()
        with pytest.raises(FieldDefinitionError) as excinfo:
            await apply_statement_timeout(_client(conn), budget)
        message = str(excinfo.value)
        assert "statement_timeout_ms" in message
        assert repr(value) in message
        assert conn.calls == []
