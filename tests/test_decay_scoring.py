"""Unit tests for the pure decay/recency helpers in ``tortoise_extended.expressions.decay``.

Every function under test is pure and synchronous: no database, no SQL, no
clock dependence beyond the explicit ``now=`` parameter (except the
``now=None`` default case, asserted with a tolerant bound).
"""

import math
from datetime import UTC, datetime, timedelta, timezone
from itertools import pairwise

import pytest

from tortoise_extended import decay_score, recency_score

# ---------------------------------------------------------------------------
# decay_score
# ---------------------------------------------------------------------------


class TestDecayScore:
    """Exponential half-life curve: ``0.5 ** (age / half_life)``."""

    def test_age_zero_scores_one(self) -> None:
        assert decay_score(0.0, half_life_seconds=3600.0) == 1.0

    def test_age_at_half_life_scores_one_half(self) -> None:
        assert decay_score(3600.0, half_life_seconds=3600.0) == pytest.approx(0.5)

    def test_age_at_two_half_lives_scores_one_quarter(self) -> None:
        assert decay_score(7200.0, half_life_seconds=3600.0) == pytest.approx(0.25)

    def test_half_half_life_uses_binary_exponent(self) -> None:
        """Half a half-life maps to the square root of one half."""
        assert decay_score(1800.0, half_life_seconds=3600.0) == pytest.approx(
            math.sqrt(0.5)
        )

    def test_eighth_half_life_uses_binary_exponent(self) -> None:
        """An eighth of a half-life maps to the eighth power of one half."""
        assert decay_score(450.0, half_life_seconds=3600.0) == pytest.approx(
            0.5 ** (1.0 / 8.0)
        )

    def test_score_is_deterministic(self) -> None:
        first = decay_score(1234.5, half_life_seconds=600.0)
        second = decay_score(1234.5, half_life_seconds=600.0)
        assert first == second

    def test_score_monotonically_decreases_with_age(self) -> None:
        ages = [0.0, 1.0, 10.0, 100.0, 1000.0, 5000.0]
        scores = [decay_score(age, half_life_seconds=60.0) for age in ages]
        assert all(left > right for left, right in pairwise(scores))

    def test_very_large_age_underflows_to_zero(self) -> None:
        assert decay_score(1e12, half_life_seconds=1.0) == 0.0

    def test_accepts_integer_arguments(self) -> None:
        assert decay_score(0, half_life_seconds=1) == 1.0

    @pytest.mark.parametrize("half_life", [0.0, -1.0, math.nan, math.inf, -math.inf])
    def test_invalid_half_life_raises_value_error(self, half_life: float) -> None:
        with pytest.raises(ValueError, match="half_life_seconds"):
            decay_score(1.0, half_life_seconds=half_life)

    @pytest.mark.parametrize("age", [-0.001, -1.0, math.nan, math.inf, -math.inf])
    def test_invalid_age_raises_value_error(self, age: float) -> None:
        with pytest.raises(ValueError, match="age_seconds"):
            decay_score(age, half_life_seconds=60.0)


# ---------------------------------------------------------------------------
# recency_score
# ---------------------------------------------------------------------------


class TestRecencyScore:
    """Age-based weight from timezone-aware observation timestamps."""

    NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    def test_observed_now_scores_one(self) -> None:
        assert recency_score(self.NOW, now=self.NOW, half_life_seconds=3600.0) == 1.0

    def test_half_life_age_scores_one_half(self) -> None:
        observed = self.NOW - timedelta(hours=1)
        assert recency_score(
            observed, now=self.NOW, half_life_seconds=3600.0
        ) == pytest.approx(0.5)

    def test_matches_decay_score_for_the_same_age(self) -> None:
        observed = self.NOW - timedelta(seconds=450)
        assert recency_score(
            observed, now=self.NOW, half_life_seconds=3600.0
        ) == pytest.approx(decay_score(450.0, half_life_seconds=3600.0))

    def test_default_half_life_is_one_day(self) -> None:
        observed = self.NOW - timedelta(days=1)
        assert recency_score(observed, now=self.NOW) == pytest.approx(0.5)

    def test_future_timestamp_is_clamped_to_one(self) -> None:
        observed = self.NOW + timedelta(hours=5)
        assert recency_score(observed, now=self.NOW, half_life_seconds=3600.0) == 1.0

    def test_different_timezones_are_compared_by_instant(self) -> None:
        now_utc = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        observed_plus_two = datetime(
            2026, 1, 1, 13, 0, tzinfo=timezone(timedelta(hours=2))
        )
        # 13:00+02:00 is 11:00 UTC — one hour before now_utc.
        assert recency_score(
            observed_plus_two, now=now_utc, half_life_seconds=3600.0
        ) == pytest.approx(0.5)

    def test_now_defaults_to_current_utc_time(self) -> None:
        observed = datetime.now(UTC)
        score = recency_score(observed, half_life_seconds=3600.0)
        assert 0.0 < score <= 1.0

    def test_naive_observed_at_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="observed_at"):
            recency_score(datetime(2026, 1, 1, 12, 0), now=self.NOW)

    def test_naive_now_raises_value_error(self) -> None:
        with pytest.raises(ValueError, match="now"):
            recency_score(self.NOW, now=datetime(2026, 1, 1, 12, 0))

    @pytest.mark.parametrize("half_life", [0.0, -60.0, math.nan, math.inf])
    def test_invalid_half_life_raises_value_error(self, half_life: float) -> None:
        with pytest.raises(ValueError, match="half_life_seconds"):
            recency_score(self.NOW, now=self.NOW, half_life_seconds=half_life)
