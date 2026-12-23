"""Reusable model mixins (timestamping).

Tortoise documents ``auto_now_add``/``auto_now`` but ships no ready-made
mixin — this is the canonical one, timezone-aware.  Stackable with any
identity base (:class:`~tortoise_extended.models.base.Model` or plain
``tortoise.models.Model``); field-only mixins stay after the base.

Usage::

    from tortoise import fields
    from tortoise_extended.models import Model, TimestampMixin

    class Account(Model, TimestampMixin):
        name = fields.CharField(max_length=64)

        class Meta:
            table = "accounts"
"""

from tortoise import fields


class TimestampMixin:
    """Add ``created_at``/``updated_at`` timestamp columns to a model.

    Attributes:
        created_at: Set automatically on first insert.
        updated_at: Set automatically on every save/update.

    Note:
        On a partial/deferred instance (``.only()`` / ``.defer()``) these
        plain-mixin fields are not loaded: include them in the load or call
        ``refresh_from_db()`` before reading them.
    """

    created_at = fields.DatetimeField(
        auto_now_add=True,
        use_tz=True,
        description="Creation timestamp (timezone-aware)",
    )
    updated_at = fields.DatetimeField(
        auto_now=True,
        use_tz=True,
        description="Last modification timestamp (timezone-aware)",
    )


class TimestampEndMixin:
    """Add ``created_at``/``ended_at`` timestamp columns to a model.

    ``ended_at`` is a **caller-managed** nullable timestamp (e.g. the moment
    a process/workflow finished) — it is deliberately *not* ``auto_now``,
    because ``auto_now`` would silently rewrite the end time on every later
    save, turning it into a misnamed ``updated_at``.  Set it explicitly when
    the entity ends::

        entity.ended_at = datetime.now(UTC)
        await entity.save(update_fields=["ended_at"])

    Attributes:
        created_at: Set automatically on first insert.
        ended_at: ``NULL`` until the caller marks the entity ended.

    Note:
        On a partial/deferred instance (``.only()`` / ``.defer()``) these
        plain-mixin fields are not loaded: include them in the load or call
        ``refresh_from_db()`` before reading them.
    """

    created_at = fields.DatetimeField(
        auto_now_add=True,
        use_tz=True,
        description="Creation timestamp (timezone-aware)",
    )
    ended_at = fields.DatetimeField(
        null=True,
        default=None,
        use_tz=True,
        description="Caller-set end timestamp (timezone-aware); NULL while active",
    )
