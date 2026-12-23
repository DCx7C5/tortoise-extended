"""Agent-memory temporal primitives: bi-temporal mixin and supersede helper.

:class:`TemporalMemoryMixin` is a plain, **field-only** mixin declaring the
bi-temporal columns of a memory row, all timezone-aware (``use_tz=True``):

* ``valid_from`` — start of the row's validity window in business time
  (``auto_now_add``: stamped on first insert);
* ``valid_to`` — end of the validity window; ``NULL`` while the row is the
  current version and stamped by :func:`supersede` when it is retired;
* ``recorded_at`` — when this version was recorded in the system
  (``auto_now_add`` on insert, restamped when the row is retired).

The mixin overrides no ``save()``/``delete()`` and inherits no identity base,
so it is field-only and may follow the identity base per the §Y base-order
rule: ``class Fact(Model, TemporalMemoryMixin)``.

:func:`supersede` retires a version **by timestamp** — it sets ``valid_to``
and ``recorded_at`` and saves with ``update_fields`` — never by hard
``DELETE``.  It composes with soft delete: ``deleted_at`` is left untouched,
and an instance loaded through ``with_deleted()`` can still be retired.

Requires: PostgreSQL + Tortoise ORM

Usage::

    from tortoise import fields
    from tortoise_extended.models import (
        Model,
        TemporalMemoryMixin,
        supersede,
    )

    class Fact(Model, TemporalMemoryMixin):
        body = fields.TextField()

        class Meta:
            table = "facts"

    old = await Fact.create(body="Paris is the capital of France")
    retired_at = await supersede(old)          # now (UTC)
    fresh = await Fact.create(body="Paris is the capital of France")
    # old.valid_to == old.recorded_at == retired_at; the row is not deleted
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol, cast

from tortoise import fields
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.models import MetaInfo

__all__ = ["TemporalMemoryMixin", "supersede"]


class _TemporalRecord(Protocol):
    """Structural view of a model carrying :class:`TemporalMemoryMixin`."""

    valid_to: datetime | None
    recorded_at: datetime

    async def save(
        self,
        using_db: BaseDBAsyncClient | None = None,
        update_fields: Iterable[str] | None = None,
        force_create: bool = False,
        force_update: bool = False,
    ) -> None: ...


class TemporalMemoryMixin:
    """Plain mixin adding bi-temporal validity columns.

    Field-only: it overrides no ``save()``/``delete()`` and inherits no
    identity base, so it may follow the identity base — ``class Fact(Model,
    TemporalMemoryMixin)``.

    Attributes:
        valid_from: Start of validity (timezone-aware); set on first insert.
        valid_to: End of validity (timezone-aware); ``NULL`` while the row is
            the current version, stamped by :func:`supersede`.
        recorded_at: When this version was recorded (timezone-aware); set on
            first insert and restamped when the row is retired.

    Note:
        On a partial/deferred instance (``.only()`` / ``.defer()``) these
        plain-mixin fields are not loaded: include them in the load or call
        ``refresh_from_db()`` before reading them (``supersede`` raises
        ``ValueError`` when ``valid_to`` is not loaded).
    """

    if TYPE_CHECKING:
        valid_from: datetime
        valid_to: datetime | None
        recorded_at: datetime
    else:
        valid_from = fields.DatetimeField(
            auto_now_add=True,
            use_tz=True,
            description="Start of validity (timezone-aware)",
        )
        valid_to = fields.DatetimeField(
            null=True,
            default=None,
            use_tz=True,
            description="End of validity (timezone-aware); NULL while current",
        )
        recorded_at = fields.DatetimeField(
            auto_now_add=True,
            use_tz=True,
            description="Recorded timestamp (timezone-aware); stamped on retire",
        )


async def supersede(
    instance: _TemporalRecord,
    *,
    at: datetime | None = None,
    using_db: BaseDBAsyncClient | None = None,
) -> datetime:
    """Retire a temporal-memory row by stamping ``valid_to``/``recorded_at``.

    Sets ``valid_to`` and ``recorded_at`` to *at* (default: ``datetime.now(UTC)``)
    and persists them with ``save(update_fields=["valid_to", "recorded_at"])``.
    The row is never hard-deleted and soft-delete state is untouched, so the
    helper works alongside ``SoftDeleteModel``.

    Behaviour:

    * **Active row** (``valid_to is None``) — both fields are stamped with
      *at*, the instance is saved, and the applied timestamp is returned.
    * **Already retired** (``valid_to`` already set) — no-op: nothing is
      written and the existing ``valid_to`` is returned.
    * **``at=None``** — defaults to ``datetime.now(UTC)``. A provided *at*
      must be timezone-aware (the columns use ``use_tz=True``); a naive value
      raises ``ValueError`` instead of letting Tortoise warn during the save.

    Args:
        instance: A model instance mixing in :class:`TemporalMemoryMixin`.
        at: Optional timezone-aware retirement timestamp; defaults to now UTC.
        using_db: Optional connection/transaction handle forwarded to
            ``save()``.

    Returns:
        The retirement timestamp — the applied *at*, or the existing
        ``valid_to`` for a row that was already retired.

    Raises:
        TypeError: If the model declares no ``valid_to`` or ``recorded_at``
            field (the instance does not mix in ``TemporalMemoryMixin``).
        ValueError: If *at* is naive, or ``valid_to`` is not loaded on a
            partial/deferred instance.
    """
    # ``_meta`` is protected; getattr is the sanctioned access path (same
    # spelling as the cache helpers' ``_write_policy`` lookup).
    meta = cast(MetaInfo, getattr(instance, "_meta"))
    missing = [
        name for name in ("valid_to", "recorded_at") if name not in meta.fields_map
    ]
    if missing:
        raise TypeError(
            f"{type(instance).__name__} has no {', '.join(missing)} field(s): "
            "supersede() requires TemporalMemoryMixin (valid_to, recorded_at)."
        )
    if "valid_to" not in instance.__dict__:
        raise ValueError(
            f"{type(instance).__name__}.valid_to is not loaded on this instance "
            "(partial/deferred load); load the field or call refresh_from_db()."
        )
    if at is not None and at.utcoffset() is None:
        raise ValueError(
            "supersede() requires a timezone-aware 'at' timestamp "
            "(TemporalMemoryMixin columns use use_tz=True)."
        )
    existing = instance.valid_to
    if existing is not None:
        return existing
    stamp = at if at is not None else datetime.now(UTC)
    instance.valid_to = stamp
    instance.recorded_at = stamp
    await instance.save(
        using_db=using_db,
        update_fields=["valid_to", "recorded_at"],
    )
    return stamp
