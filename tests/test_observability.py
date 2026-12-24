"""Unit tests for the opt-in observability hooks in ``tortoise_extended.observability``.

Every function under test is synchronous and standard-library only: no
database, no network, and no Docker fixture is required, so the module runs
offline. The two async tests exist only to prove per-task ``ContextVar``
isolation of installed hooks.
"""

import asyncio
import logging
from collections.abc import Iterator
from contextvars import Context, copy_context
from dataclasses import FrozenInstanceError

import pytest

from tortoise_extended.exceptions import FieldDefinitionError
from tortoise_extended.observability import (
    RetrievalEvent,
    RetrievalHook,
    emit_retrieval_event,
    get_retrieval_hook,
    recall_at_k,
    set_retrieval_hook,
)

LOGGER_NAME = "tortoise_extended.observability"


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clear_retrieval_hook() -> Iterator[None]:
    """Start each test with no hook installed and always clear it afterwards."""
    set_retrieval_hook(None)
    try:
        yield
    finally:
        set_retrieval_hook(None)


def _capturing_hook(captured: list[RetrievalEvent]) -> RetrievalHook:
    """Return a hook that appends every delivered event to *captured*."""

    def hook(event: RetrievalEvent) -> None:
        captured.append(event)

    return hook


def _event(
    *,
    op: str = "hybrid_search",
    namespace: str | None = "docs",
    result_count: int = 1,
    duration_ms: float | None = None,
    recall_value: float | None = None,
) -> RetrievalEvent:
    """Build a RetrievalEvent with sensible defaults for hook tests."""
    return RetrievalEvent(
        op=op,
        namespace=namespace,
        result_count=result_count,
        duration_ms=duration_ms,
        recall_at_k=recall_value,
    )


# ---------------------------------------------------------------------------
# RetrievalEvent value object
# ---------------------------------------------------------------------------


class TestRetrievalEvent:
    """Frozen, slotted telemetry payload handed to retrieval hooks."""

    def test_required_fields_and_optional_defaults(self) -> None:
        event = RetrievalEvent(op="graph_search", namespace=None, result_count=0)
        assert event.op == "graph_search"
        assert event.namespace is None
        assert event.result_count == 0
        assert event.duration_ms is None
        assert event.recall_at_k is None

    def test_explicit_metrics_are_preserved(self) -> None:
        event = RetrievalEvent(
            op="hybrid_search",
            namespace="tenant-a",
            result_count=5,
            duration_ms=12.5,
            recall_at_k=0.8,
        )
        assert event.op == "hybrid_search"
        assert event.namespace == "tenant-a"
        assert event.result_count == 5
        assert event.duration_ms == 12.5
        assert event.recall_at_k == 0.8

    def test_event_has_no_instance_dict(self) -> None:
        event = RetrievalEvent(op="hybrid_search", namespace="docs", result_count=1)
        assert not hasattr(event, "__dict__")

    @pytest.mark.parametrize(
        ("field_name", "new_value"),
        [
            ("op", "other"),
            ("namespace", "other"),
            ("result_count", 99),
            ("duration_ms", 1.0),
            ("recall_at_k", 0.5),
        ],
    )
    def test_field_mutation_raises_frozen_instance_error(
        self, field_name: str, new_value: str | int | float
    ) -> None:
        event = RetrievalEvent(op="hybrid_search", namespace="docs", result_count=3)
        with pytest.raises(FrozenInstanceError):
            setattr(event, field_name, new_value)


# ---------------------------------------------------------------------------
# Hook registry
# ---------------------------------------------------------------------------


class TestRetrievalHookRegistry:
    """``set_retrieval_hook`` / ``get_retrieval_hook`` over the ContextVar."""

    def test_default_hook_is_none(self) -> None:
        assert get_retrieval_hook() is None

    def test_fresh_context_uses_none_as_the_contextvar_default(self) -> None:
        # An empty Context has never had set_retrieval_hook called; the getter
        # must fall back to the ContextVar default of None.
        assert Context().run(get_retrieval_hook) is None

    def test_set_then_get_returns_the_same_hook(self) -> None:
        hook = _capturing_hook([])
        set_retrieval_hook(hook)
        assert get_retrieval_hook() is hook

    def test_clear_with_none_restores_default(self) -> None:
        set_retrieval_hook(_capturing_hook([]))
        set_retrieval_hook(None)
        assert get_retrieval_hook() is None

    def test_setting_a_second_hook_replaces_the_first(self) -> None:
        first = _capturing_hook([])
        second = _capturing_hook([])
        set_retrieval_hook(first)
        set_retrieval_hook(second)
        assert get_retrieval_hook() is second

    def test_clearing_when_unset_is_a_no_op(self) -> None:
        set_retrieval_hook(None)
        assert get_retrieval_hook() is None


# ---------------------------------------------------------------------------
# emit_retrieval_event
# ---------------------------------------------------------------------------


class TestEmitRetrievalEvent:
    """Delivery, silent default and exception containment."""

    def test_no_hook_is_a_silent_no_op(self) -> None:
        event = _event()
        assert emit_retrieval_event(event) is None

    def test_installed_hook_receives_the_event_object(self) -> None:
        captured: list[RetrievalEvent] = []
        set_retrieval_hook(_capturing_hook(captured))
        event = _event(result_count=7, duration_ms=3.5)
        emit_retrieval_event(event)
        assert captured == [event]
        assert captured[0] is event

    def test_events_are_delivered_in_call_order(self) -> None:
        captured: list[RetrievalEvent] = []
        set_retrieval_hook(_capturing_hook(captured))
        first = _event(op="first", result_count=1)
        second = _event(op="second", result_count=2)
        emit_retrieval_event(first)
        emit_retrieval_event(second)
        assert captured == [first, second]

    def test_raising_hook_is_caught_and_logged_as_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        def exploding_hook(event: RetrievalEvent) -> None:
            raise RuntimeError("hook exploded")

        set_retrieval_hook(exploding_hook)
        event = _event(op="hybrid_search", namespace="tenant-a", result_count=4)
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            assert emit_retrieval_event(event) is None
        records = [r for r in caplog.records if r.name == LOGGER_NAME]
        assert len(records) == 1
        record = records[0]
        assert record.levelno == logging.WARNING
        assert "retrieval hook raised" in record.getMessage()
        assert "hybrid_search" in record.getMessage()
        assert "tenant-a" in record.getMessage()
        assert record.exc_info is not None

    def test_delivery_continues_after_a_hook_raises(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        calls: list[str] = []

        def flaky_hook(event: RetrievalEvent) -> None:
            calls.append(event.op)
            if event.op == "first":
                raise ValueError("boom")

        set_retrieval_hook(flaky_hook)
        with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
            emit_retrieval_event(_event(op="first"))
            emit_retrieval_event(_event(op="second"))
        assert calls == ["first", "second"]
        assert any(
            r.name == LOGGER_NAME and r.levelno == logging.WARNING
            for r in caplog.records
        )


# ---------------------------------------------------------------------------
# Context isolation
# ---------------------------------------------------------------------------


class TestRetrievalHookContextIsolation:
    """Hooks are ContextVar-local: copied contexts and tasks do not leak."""

    def test_hook_installed_in_copied_context_does_not_leak_back(self) -> None:
        captured: list[RetrievalEvent] = []
        hook = _capturing_hook(captured)

        def install() -> None:
            set_retrieval_hook(hook)
            assert get_retrieval_hook() is hook

        copy_context().run(install)
        assert get_retrieval_hook() is None
        emit_retrieval_event(_event())
        assert captured == []

    def test_outer_hook_is_visible_inside_copied_context(self) -> None:
        hook = _capturing_hook([])
        set_retrieval_hook(hook)
        observed = copy_context().run(get_retrieval_hook)
        assert observed is hook

    def test_copied_context_can_diverge_from_the_outer_context(self) -> None:
        outer = _capturing_hook([])
        set_retrieval_hook(outer)
        inner_captured: list[RetrievalEvent] = []
        inner = _capturing_hook(inner_captured)

        def replace() -> None:
            set_retrieval_hook(inner)
            assert get_retrieval_hook() is inner

        copy_context().run(replace)
        assert get_retrieval_hook() is outer
        event = _event(op="outer")
        emit_retrieval_event(event)
        assert inner_captured == []

    @pytest.mark.asyncio
    async def test_hook_installed_in_separate_task_does_not_leak_back(self) -> None:
        captured: list[RetrievalEvent] = []
        hook = _capturing_hook(captured)

        async def worker() -> None:
            set_retrieval_hook(hook)
            assert get_retrieval_hook() is hook
            emit_retrieval_event(_event(op="inside-task"))

        assert get_retrieval_hook() is None
        await asyncio.create_task(worker())
        assert get_retrieval_hook() is None
        emit_retrieval_event(_event(op="outer"))
        assert [event.op for event in captured] == ["inside-task"]

    @pytest.mark.asyncio
    async def test_concurrent_tasks_keep_independent_hooks(self) -> None:
        events_a: list[RetrievalEvent] = []
        events_b: list[RetrievalEvent] = []

        async def worker(captured: list[RetrievalEvent], op: str) -> None:
            set_retrieval_hook(_capturing_hook(captured))
            await asyncio.sleep(0)
            emit_retrieval_event(_event(op=op))
            assert get_retrieval_hook() is not None

        await asyncio.gather(
            worker(events_a, "op-a"),
            worker(events_b, "op-b"),
        )
        assert [event.op for event in events_a] == ["op-a"]
        assert [event.op for event in events_b] == ["op-b"]
        assert get_retrieval_hook() is None


# ---------------------------------------------------------------------------
# recall_at_k
# ---------------------------------------------------------------------------


class TestRecallAtK:
    """Pure ``recall@k`` helper over ordered primary-key sequences."""

    def test_empty_expected_scores_zero(self) -> None:
        assert recall_at_k([], [1, 2, 3]) == 0.0

    def test_empty_expected_and_empty_retrieved_scores_zero(self) -> None:
        assert recall_at_k([], []) == 0.0

    def test_full_hit_scores_one(self) -> None:
        assert recall_at_k([1, 2, 3], [1, 2, 3]) == 1.0

    def test_partial_hit_scores_fraction(self) -> None:
        assert recall_at_k([1, 2, 3], [3, 2, 9], k=2) == pytest.approx(2 / 3)

    def test_expected_pk_outside_top_k_is_not_counted(self) -> None:
        # Expected pk 3 sits at index 2, outside retrieved[:2].
        assert recall_at_k([3], [1, 2, 3], k=2) == 0.0

    def test_kth_position_is_included(self) -> None:
        # retrieved[:2] includes index 1, so the second item counts.
        assert recall_at_k([2], [1, 2, 3], k=2) == 1.0

    def test_expected_duplicates_are_treated_as_a_set(self) -> None:
        # Unique relevant set is {1, 2}: one hit out of two -> 0.5.
        assert recall_at_k([1, 1, 1, 2], [1], k=10) == pytest.approx(0.5)

    def test_retrieved_duplicates_do_not_inflate_recall(self) -> None:
        assert recall_at_k([1, 2], [1, 1, 1], k=10) == pytest.approx(0.5)

    def test_default_k_is_ten_excludes_eleventh_result(self) -> None:
        # Expected pk 99 sits at index 10, outside the default top-10 window.
        retrieved = [*range(10), 99]
        assert recall_at_k([99], retrieved) == 0.0

    def test_default_k_is_ten_includes_tenth_result(self) -> None:
        # Index 9 is the tenth result and is inside the default top-10 window.
        retrieved = [*range(9), 42, 99]
        assert recall_at_k([42], retrieved) == 1.0
        assert recall_at_k([99], retrieved) == 0.0

    def test_explicit_k_can_include_past_the_default_window(self) -> None:
        retrieved = [*range(10), 99]
        assert recall_at_k([99], retrieved, k=11) == 1.0

    @pytest.mark.parametrize(
        "k",
        [
            pytest.param(0, id="zero"),
            pytest.param(-1, id="negative"),
            pytest.param(-10, id="large-negative"),
            pytest.param(True, id="bool-true"),
            pytest.param(False, id="bool-false"),
            pytest.param(1.5, id="float"),
            pytest.param("2", id="str"),
        ],
    )
    def test_k_not_a_positive_int_raises_with_k_in_the_message(
        self, k: int | bool | float | str
    ) -> None:
        with pytest.raises(FieldDefinitionError) as excinfo:
            recall_at_k([1, 2], [1, 2], k=k)
        message = str(excinfo.value)
        assert "k must be >= 1" in message
        assert str(k) in message

    def test_k_equal_one_considers_only_the_first_result(self) -> None:
        assert recall_at_k([1], [1, 2], k=1) == 1.0
        assert recall_at_k([2], [1, 2], k=1) == 0.0

    def test_k_validation_runs_even_when_expected_is_empty(self) -> None:
        with pytest.raises(FieldDefinitionError):
            recall_at_k([], [], k=0)
