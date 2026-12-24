"""Unit tests for the pure max-sim helper in ``tortoise_extended.expressions.multivector``.

``max_sim`` is a pure, synchronous, standard-library-only scoring function: no
database, no SQL, no Docker fixture and no network access is required, so this
module runs completely offline.
"""

import math
from itertools import permutations
from typing import cast

import pytest

from tortoise_extended.expressions.multivector import max_sim

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _assert_close(result: float, expected: float) -> None:
    """Assert two scores match within floating-point tolerance."""
    assert math.isclose(result, expected, rel_tol=1e-9, abs_tol=1e-12), (
        f"{result!r} != {expected!r}"
    )


# ---------------------------------------------------------------------------
# Single-token cosine semantics
# ---------------------------------------------------------------------------


class TestCosineSemantics:
    """Cosine similarity of one query token against one document token."""

    def test_identical_vectors_score_one(self) -> None:
        _assert_close(max_sim([[1.0, 0.0]], [[1.0, 0.0]]), 1.0)

    def test_scaled_identical_vectors_normalise_to_one(self) -> None:
        """Cosine divides by both norms, not just the dot product."""
        _assert_close(max_sim([[3.0, 4.0]], [[6.0, 8.0]]), 1.0)

    def test_known_two_dimensional_cosine(self) -> None:
        """cos([3, 4], [4, 3]) = 24 / (5 * 5) = 0.96."""
        _assert_close(max_sim([[3.0, 4.0]], [[4.0, 3.0]]), 0.96)

    def test_orthogonal_vectors_score_zero(self) -> None:
        _assert_close(max_sim([[1.0, 0.0]], [[0.0, 1.0]]), 0.0)

    def test_opposite_vectors_score_minus_one(self) -> None:
        _assert_close(max_sim([[1.0, 0.0]], [[-1.0, 0.0]]), -1.0)

    def test_negative_non_opposite_pair_keeps_its_sign(self) -> None:
        """A negative cosine must not be clamped to zero."""
        _assert_close(max_sim([[1.0, 0.0]], [[-0.6, 0.8]]), -0.6)

    @pytest.mark.parametrize(
        ("query_vectors", "doc_vectors"),
        [
            ([[0.0, 0.0]], [[1.0, 0.0]]),
            ([[1.0, 0.0]], [[0.0, 0.0]]),
            ([[0.0, 0.0]], [[0.0, 0.0]]),
        ],
        ids=["query-zero", "doc-zero", "both-zero"],
    )
    def test_zero_norm_pair_scores_zero_without_raising(
        self,
        query_vectors: list[list[float]],
        doc_vectors: list[list[float]],
    ) -> None:
        _assert_close(max_sim(query_vectors, doc_vectors), 0.0)

    def test_zero_norm_token_contributes_zero_alongside_a_real_match(self) -> None:
        _assert_close(
            max_sim([[0.0, 0.0], [1.0, 0.0]], [[1.0, 0.0]]),
            1.0,
        )

    def test_zero_norm_document_token_does_not_mask_a_real_match(self) -> None:
        _assert_close(
            max_sim([[1.0, 0.0]], [[0.0, 0.0], [1.0, 0.0]]),
            1.0,
        )

    def test_zero_norm_document_token_counts_as_zero_against_negative_match(
        self,
    ) -> None:
        """A zero-norm document token contributes 0.0, beating a -1.0 match.

        A NaN leak from an unguarded normalisation would poison the maximum
        and leave -1.0 instead of 0.0.
        """
        _assert_close(
            max_sim([[1.0, 0.0]], [[0.0, 0.0], [-1.0, 0.0]]),
            0.0,
        )

    def test_all_negative_matches_keep_the_least_negative_max(self) -> None:
        """The per-token maximum must be initialised below -1.0, not at 0.0."""
        _assert_close(
            max_sim([[1.0, 0.0]], [[-1.0, 0.0], [-0.6, 0.8]]),
            -0.6,
        )

    def test_zero_dimensional_pair_scores_zero(self) -> None:
        """An empty vector has zero norm, so its cosine is defined as 0.0."""
        _assert_close(max_sim([[]], [[]]), 0.0)


# ---------------------------------------------------------------------------
# Multi-token aggregation
# ---------------------------------------------------------------------------


class TestMultiTokenAggregation:
    """Max over document tokens per query token, then sum over query tokens."""

    def test_max_is_selected_per_query_token(self) -> None:
        """Returns the max, not the sum, over document tokens."""
        _assert_close(max_sim([[1.0, 0.0]], [[0.6, 0.8], [1.0, 0.0]]), 1.0)

    def test_hand_computed_two_dimension_two_token_score(self) -> None:
        """q=[[1,0],[0,1]], d=[[1,0],[0.6,0.8]] -> max(1, 0.6) + max(0, 0.8) = 1.8."""
        _assert_close(
            max_sim([[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0], [0.6, 0.8]]),
            1.8,
        )

    def test_each_query_token_contributes_one(self) -> None:
        _assert_close(
            max_sim([[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0], [0.0, 1.0]]),
            2.0,
        )

    def test_duplicate_query_tokens_each_contribute(self) -> None:
        _assert_close(
            max_sim([[1.0, 0.0], [1.0, 0.0]], [[1.0, 0.0]]),
            2.0,
        )

    def test_duplicate_document_tokens_do_not_double_count(self) -> None:
        _assert_close(
            max_sim([[1.0, 0.0]], [[1.0, 0.0], [1.0, 0.0]]),
            1.0,
        )

    @pytest.mark.parametrize(
        "doc_vectors",
        list(
            permutations(
                [[1.0, 0.0], [0.6, 0.8], [-1.0, 0.0]],
            )
        ),
        ids=lambda docs: str(docs),
    )
    def test_document_token_order_does_not_change_score(
        self, doc_vectors: tuple[list[float], ...]
    ) -> None:
        query = [[1.0, 0.0], [0.0, 1.0]]
        _assert_close(max_sim(query, doc_vectors), 1.0 + 0.8)

    @pytest.mark.parametrize(
        "query_vectors",
        list(
            permutations(
                [[1.0, 0.0], [0.0, 1.0], [0.6, 0.8]],
            )
        ),
        ids=lambda vectors: str(vectors),
    )
    def test_query_token_order_does_not_change_score(
        self, query_vectors: tuple[list[float], ...]
    ) -> None:
        doc = [[1.0, 0.0], [0.6, 0.8]]
        _assert_close(max_sim(query_vectors, doc), 1.0 + 0.8 + 1.0)

    def test_score_stays_within_theoretical_bounds(self) -> None:
        """Bounds hold for large-magnitude vectors too (proves normalisation)."""
        query = [[10.0, 0.0], [0.0, 10.0], [-10.0, 0.0]]
        doc = [[10.0, 0.0], [-10.0, 0.0]]
        result = max_sim(query, doc)
        assert -float(len(query)) <= result <= float(len(query))
        _assert_close(result, 2.0)


# ---------------------------------------------------------------------------
# Empty collections
# ---------------------------------------------------------------------------


class TestEmptyCollections:
    """An empty query or document collection never scores above zero."""

    def test_empty_query_scores_zero(self) -> None:
        _assert_close(max_sim([], [[1.0, 0.0]]), 0.0)

    def test_empty_document_scores_zero(self) -> None:
        _assert_close(max_sim([[1.0, 0.0]], []), 0.0)

    def test_both_collections_empty_score_zero(self) -> None:
        _assert_close(max_sim([], []), 0.0)

    def test_empty_collection_ignores_otherwise_mismatched_dimensions(self) -> None:
        """No pair exists to compare when either side is empty."""
        _assert_close(max_sim([], [[1.0, 0.0, 0.0]]), 0.0)
        _assert_close(max_sim([[1.0, 0.0]], []), 0.0)


# ---------------------------------------------------------------------------
# Dimension mismatch
# ---------------------------------------------------------------------------


class TestDimensionMismatch:
    """Any compared pair with unequal lengths raises ValueError."""

    def test_query_and_document_dimension_mismatch_raises(self) -> None:
        with pytest.raises(ValueError, match="dimension mismatch"):
            max_sim([[1.0, 0.0]], [[1.0, 0.0, 0.0]])

    def test_mismatch_in_later_document_pair_still_raises(self) -> None:
        """The first pair matches; a later document token has a different length."""
        with pytest.raises(ValueError, match="dimension mismatch"):
            max_sim([[1.0, 0.0]], [[1.0, 0.0], [1.0, 0.0, 0.0]])

    def test_mismatch_in_later_query_token_still_raises(self) -> None:
        """The first query token matches; a later query token has a different length."""
        with pytest.raises(ValueError, match="dimension mismatch"):
            max_sim([[1.0, 0.0], [1.0, 0.0, 0.0]], [[1.0, 0.0]])

    def test_mismatch_in_later_pair_of_multi_token_inputs_raises(self) -> None:
        with pytest.raises(ValueError, match="dimension mismatch"):
            max_sim(
                [[1.0, 0.0], [0.0, 1.0]],
                [[1.0, 0.0], [0.0, 1.0, 0.0]],
            )

    def test_zero_dimensional_vector_against_nonzero_dimension_raises(self) -> None:
        with pytest.raises(ValueError, match="dimension mismatch"):
            max_sim([[]], [[1.0]])


# ---------------------------------------------------------------------------
# Input sequences and return type
# ---------------------------------------------------------------------------


class TestInputSequencesAndReturnType:
    """The helper accepts generic Sequence inputs and always returns float."""

    def test_accepts_tuples(self) -> None:
        result = max_sim(((1.0, 0.0),), ((1.0, 0.0),))
        _assert_close(result, 1.0)
        assert isinstance(result, float)

    def test_accepts_mixed_list_and_tuple_sequences(self) -> None:
        result = max_sim([(1.0, 0.0)], [[1.0, 0.0]])
        _assert_close(result, 1.0)
        assert isinstance(result, float)

    @pytest.mark.parametrize(
        ("query_vectors", "doc_vectors"),
        [
            ([], []),
            ([[1.0, 0.0]], [[1.0, 0.0]]),
            ([[0.0, 0.0]], [[1.0, 0.0]]),
            ([[1.0, 0.0]], [[-1.0, 0.0]]),
        ],
        ids=["empty", "identity", "zero-norm", "opposite"],
    )
    def test_returns_float_for_every_input_shape(
        self,
        query_vectors: list[list[float]],
        doc_vectors: list[list[float]],
    ) -> None:
        assert isinstance(max_sim(query_vectors, doc_vectors), float)

    def test_accepts_integer_components(self) -> None:
        result = max_sim([[1, 0]], [[1, 0]])
        assert isinstance(result, float)
        _assert_close(result, 1.0)


# ---------------------------------------------------------------------------
# Hostile inputs
# ---------------------------------------------------------------------------


class TestHostileInputs:
    """Malformed token payloads are rejected rather than silently scored."""

    def test_non_numeric_vector_components_raise_type_error(self) -> None:
        bad = cast(list[list[float]], [["a", "b"]])
        with pytest.raises(TypeError):
            max_sim(bad, bad)

    def test_non_numeric_document_component_raises_type_error(self) -> None:
        bad = cast(list[list[float]], [["x", "y"]])
        with pytest.raises(TypeError):
            max_sim([[1.0, 0.0]], bad)

    def test_none_as_a_token_vector_raises_type_error(self) -> None:
        bad = cast(list[list[float]], [None])
        with pytest.raises(TypeError):
            max_sim(bad, [[1.0]])
