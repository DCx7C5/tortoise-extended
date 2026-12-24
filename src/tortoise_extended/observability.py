"""Opt-in observability hooks for retrieval operations.

This module is a zero-cost-when-disabled hook surface: when no hook is
installed, :func:`emit_retrieval_event` returns immediately after a single
``ContextVar`` lookup and the caller can skip building a
:class:`RetrievalEvent` entirely. Install a hook with
:func:`set_retrieval_hook`; the hook receives a frozen :class:`RetrievalEvent`
describing the operation, namespace, result count and optional timing or
recall metrics. Hooks are context-local (``ContextVar``), so concurrent
tasks can install different hooks without sharing mutable state.

A hook that raises is caught and logged through this module's logger — the
query or result the caller is producing is unaffected. This module adds no
third-party dependency (standard library plus the package's own ``exceptions``
module), adds no tokenizer and never imports a model or query layer: wiring the
hook into retrieval call sites is a separate opt-in slice.

Usage::

    from tortoise_extended.observability import (
        RetrievalEvent,
        emit_retrieval_event,
        get_retrieval_hook,
        recall_at_k,
        set_retrieval_hook,
    )

    def print_event(event: RetrievalEvent) -> None:
        print(event.op, event.result_count, event.recall_at_k)

    set_retrieval_hook(print_event)
    emit_retrieval_event(
        RetrievalEvent(op="hybrid_search", namespace="docs", result_count=5)
    )
    assert get_retrieval_hook() is print_event
    recall_at_k([1, 2, 3], [3, 2, 9], k=2)  # 2/3
"""

import logging
from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Protocol

from tortoise_extended.exceptions import FieldDefinitionError

__all__ = [
    "RetrievalEvent",
    "RetrievalHook",
    "emit_retrieval_event",
    "get_retrieval_hook",
    "recall_at_k",
    "set_retrieval_hook",
]

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RetrievalEvent:
    """One retrieval operation's telemetry payload.

    Frozen and slotted: the event is a value object handed to a hook and never
    mutated afterwards.

    :param op: Operation name (for example ``"hybrid_search"``).
    :param namespace: Optional tenant or namespace scope of the operation.
    :param result_count: Number of results returned.
    :param duration_ms: Optional elapsed time in milliseconds.
    :param recall_at_k: Optional recall@k value (see :func:`recall_at_k`).
    """

    op: str
    namespace: str | None
    result_count: int
    duration_ms: float | None = None
    recall_at_k: float | None = None


class RetrievalHook(Protocol):
    """Structural contract for a retrieval hook callback."""

    def __call__(self, event: RetrievalEvent) -> None:
        """Receive *event* for one completed retrieval operation."""
        ...


_retrieval_hook: ContextVar[RetrievalHook | None] = ContextVar(
    "tortoise_extended_retrieval_hook",
    default=None,
)


def set_retrieval_hook(hook: RetrievalHook | None) -> None:
    """Install *hook* for the current context, or pass ``None`` to clear it.

    Args:
        hook: Callback receiving a :class:`RetrievalEvent`, or ``None`` to
            disable hooks in this context.
    """
    _ = _retrieval_hook.set(hook)


def get_retrieval_hook() -> RetrievalHook | None:
    """Return the hook installed in this context, if any."""
    return _retrieval_hook.get()


def emit_retrieval_event(event: RetrievalEvent) -> None:
    """Deliver *event* to the installed hook when one is set.

    No-op when no hook is installed. Any exception raised by the hook is
    caught and logged as a warning so the caller's query or result is
    unaffected.

    Args:
        event: The retrieval telemetry payload to deliver.
    """
    hook = _retrieval_hook.get()
    if hook is None:
        return
    try:
        hook(event)
    except Exception:
        _logger.warning(
            "retrieval hook raised for op=%r namespace=%r result_count=%d",
            event.op,
            event.namespace,
            event.result_count,
            exc_info=True,
        )


def recall_at_k(
    expected: Sequence[int],
    retrieved: Sequence[int],
    *,
    k: int = 10,
) -> float:
    """Return the share of expected pks present in the first *k* results.

    Args:
        expected: Relevant primary keys (treated as a set of relevant pks).
        retrieved: Ordered retrieved primary keys; only ``retrieved[:k]`` is
            considered.
        k: Cutoff rank; must be an ``int`` at least ``1`` (``bool`` is
            rejected).

    Returns:
        Fraction in ``[0.0, 1.0]`` of relevant pks retrieved in the top *k*,
        or ``0.0`` when *expected* is empty.

    Raises:
        FieldDefinitionError: If *k* is not an ``int`` or is less than ``1``
            (``bool`` is rejected).
    """
    if type(k) is not int or k < 1:
        raise FieldDefinitionError(f"k must be >= 1 (got {k!r})")
    relevant = set(expected)
    if not relevant:
        return 0.0
    hits = relevant.intersection(retrieved[:k])
    return len(hits) / len(relevant)
