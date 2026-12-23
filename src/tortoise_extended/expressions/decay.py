"""Decay and recency scoring helpers for agent memory.

Pure, deterministic, synchronous helpers that turn an elapsed age into a
bounded ``(0, 1]`` relevance weight using exponential half-life decay.  They
perform no database access and depend on nothing beyond the standard library,
so a caller can combine them with any retrieval score or re-ranking window.

The curve is the same for both helpers: an age equal to ``half_life_seconds``
scores ``0.5``, two half-lives score ``0.25``, and so on::

    weight = 0.5 ** (age_seconds / half_life_seconds)

Usage::

    from datetime import UTC, datetime, timedelta

    from tortoise_extended import decay_score, recency_score

    decay_score(0.0, half_life_seconds=3600.0)     # 1.0
    decay_score(3600.0, half_life_seconds=3600.0)  # 0.5

    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    observed = now - timedelta(hours=3)
    recency_score(observed, now=now, half_life_seconds=3600.0)  # 0.125
"""

import math
from datetime import UTC, datetime

__all__ = ["decay_score", "recency_score"]

_DEFAULT_HALF_LIFE_SECONDS = 86400.0


def _validated_half_life(half_life_seconds: float) -> float:
    """Return *half_life_seconds* as a finite positive float or raise."""
    value = float(half_life_seconds)
    if not math.isfinite(value) or value <= 0.0:
        raise ValueError(
            "half_life_seconds must be a finite positive number "
            f"(got {half_life_seconds!r})"
        )
    return value


def decay_score(age_seconds: float, *, half_life_seconds: float) -> float:
    """Return the exponential half-life weight for an age in seconds.

    Args:
        age_seconds: Elapsed age, in seconds; must be finite and non-negative.
        half_life_seconds: Age at which the weight halves; must be finite and
            positive.

    Returns:
        A weight in ``(0, 1]``: ``1.0`` for age ``0``, ``0.5`` at exactly
        ``half_life_seconds`` and monotonically smaller for older ages.

    Raises:
        ValueError: If *half_life_seconds* is not finite and positive, or
            *age_seconds* is negative or not finite.
    """
    half_life = _validated_half_life(half_life_seconds)
    age = float(age_seconds)
    if not math.isfinite(age) or age < 0.0:
        raise ValueError(
            f"age_seconds must be finite and non-negative (got {age_seconds!r})"
        )
    return 0.5 ** (age / half_life)


def recency_score(
    observed_at: datetime,
    *,
    now: datetime | None = None,
    half_life_seconds: float = _DEFAULT_HALF_LIFE_SECONDS,
) -> float:
    """Return the exponential half-life weight for an observation timestamp.

    The age is ``now - observed_at`` in seconds.  Both timestamps must be
    timezone-aware (the library's temporal columns are ``use_tz=True``);
    naive datetimes are rejected.  A timestamp ahead of *now* is treated as
    age zero (weight ``1.0``) — the helper never rewards a future
    observation.  Retired rows are not considered here: this is a pure age
    curve, so a caller filtering on ``valid_to IS NULL`` (see
    :mod:`tortoise_extended.models.temporal`) decides which rows count.

    Args:
        observed_at: Timezone-aware timestamp the observation happened.
        now: Timezone-aware reference time; defaults to the current UTC time.
        half_life_seconds: Age at which the weight halves; must be finite and
            positive.  Defaults to one day (``86400.0``).

    Returns:
        A weight in ``(0, 1]`` with the same curve as :func:`decay_score`.

    Raises:
        ValueError: If either timestamp is naive, or *half_life_seconds* is
            not finite and positive.
    """
    half_life = _validated_half_life(half_life_seconds)
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("observed_at must be timezone-aware")
    reference = datetime.now(UTC) if now is None else now
    if reference.tzinfo is None or reference.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    age_seconds = max(0.0, (reference - observed_at).total_seconds())
    return decay_score(age_seconds, half_life_seconds=half_life)
