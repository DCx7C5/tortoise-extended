"""pg_trgm similarity filter operators for tortoise-orm.

``pg_trgm`` compares text by its trigram sets. PostgreSQL exposes nine
``text, text`` operators for it (measured 2026-12-21 against ``pg_operator`` /
``pg_proc`` on PostgreSQL 18 with pg_trgm 1.6) — the four boolean threshold
operators and two distance/commutator pairs. Every spelling below is from that
catalog:

=========================  ======  ==========  ========================================
Filter suffix              SQL     Result      pg_trgm function
=========================  ======  ==========  ========================================
``__trigram_similarity``   ``%``   boolean     ``similarity_op``
``__word_similarity``      ``<%``  boolean     ``word_similarity_op``
``__word_similarity_commutator``  ``%>``  boolean  ``word_similarity_commutator_op``
``__strict_word_similarity``  ``<<%``  boolean  ``strict_word_similarity_op``
``__similarity_distance``  ``<->``  real       ``similarity_dist``
``__word_similarity_distance``  ``<<->``  real  ``word_similarity_dist_op``
``__word_similarity_distance_commutator``  ``<->>``  real  ``word_similarity_dist_commutator_op``
``__strict_word_similarity_distance``  ``<<<->``  real  ``strict_word_similarity_dist_op``
``__strict_word_similarity_distance_commutator``  ``<->>>``  real  ``strict_word_similarity_dist_commutator_op``
=========================  ======  ==========  ========================================

The boolean operators compare against the session GUC thresholds
(``pg_trgm.similarity_threshold`` default 0.3, ``word_similarity_threshold``
default 0.6, ``strict_word_similarity_threshold`` default 0.5):

- ``a % b`` — ``similarity(a, b) >= similarity_threshold``. Symmetric.
- ``a <% b`` — ``word_similarity(a, b) >= word_similarity_threshold``: the
  whole of ``a`` against the most similar continuous extent of ``b``
  (measured: ``'word' <% 'two words'`` is true at 0.8). Not symmetric.
- ``a %> b`` — the commutator of ``<%``: exactly ``b <% a`` (measured:
  ``'two words' %> 'word'`` is true). This is the "does the column contain a
  word similar to my query" direction when the column sits on the left.
- ``a <<% b`` — ``strict_word_similarity(a, b) >= strict_word_similarity_threshold``:
  as ``<%``, but the matched extent must span whole words.

The distance operators return ``1 - similarity`` in the range 0–1 (smaller is
more similar) and are compared with ``<=``. ``<<->`` is the word-similarity
distance (left → right); ``<->>`` is its commutator (``a <->> b`` is
``b <<-> a``); ``<<<->`` / ``<->>>`` are the strict-word pair. ``<->`` is the
plain trigram distance and equals ``1 - similarity(a, b)``.

Filter value shapes:

- the four boolean operators take a **plain pattern string** — their threshold
  is the session GUC. A compound ``[pattern, threshold]`` value raises
  :class:`ValueError` naming the distance filter (or ``similarity()``
  annotation) that carries an explicit threshold.
- the five distance operators take the plain pattern string (default threshold
  ``1.0``, i.e. every non-null row) or the compound ``[pattern, threshold]``
  shape (distance ``<=`` threshold) — the same contract as the pgvector
  distance filters in :mod:`tortoise_extended.expressions.graph_filters`.

The filter ``value_encoder`` is an identity passthrough: a trigram pattern is
arbitrary text and must never be coerced by the column's ``to_db_value`` (a
``CharEnumField`` would try to turn it into an enum member).

Registration: :func:`get_trigram_filters` is merged over the base filter map
(never replacing it) for text-backed columns only — ``tortoise`` ``TextField``
and ``CharField``, :class:`~tortoise_extended.fields.char.CharField`,
:class:`~tortoise_extended.fields.citext.CitextField` and
:class:`~tortoise_extended.fields.url.URLField`. ``CharEnumFieldInstance``
inherits tortoise's ``CharField``, so it matches and gets the filters too (its
column is text-backed and the identity encoder keeps the pattern from being
coerced). ``PathField``, ``LTreeField`` and the vector fields are never
matched.
"""

from typing import TYPE_CHECKING

from pypika_tortoise.enums import Comparator
from pypika_tortoise.terms import BasicCriterion, Field, Term, ValueWrapper
from tortoise.fields import Field as TortoiseField
from tortoise.filters import FilterInfoDict
from tortoise_extended._types import RowValue

if TYPE_CHECKING:
    from tortoise.models import Model

type TrigramFilterValue = str | list[str | float] | tuple[str | float, ...]
"""A trigram filter value: a plain pattern string or ``[pattern, threshold]``."""

_DEFAULT_DISTANCE_THRESHOLD = 1.0
"""Default threshold for a distance filter given a plain pattern string.

Distances run 0–1, so ``<= 1.0`` admits every row that has a value.
"""


# pg_trgm operator comparators — plain string holders for BasicCriterion


class TrigramSimilarityOp(Comparator):
    trigram_similarity = " % "


class WordSimilarityOp(Comparator):
    word_similarity = " <% "


class WordSimilarityCommutatorOp(Comparator):
    word_similarity_commutator = " %> "


class StrictWordSimilarityOp(Comparator):
    strict_word_similarity = " <<% "


class SimilarityDistanceOp(Comparator):
    similarity_distance = " <-> "


class WordSimilarityDistanceOp(Comparator):
    word_similarity_distance = " <<-> "


class WordSimilarityDistanceCommutatorOp(Comparator):
    word_similarity_distance_commutator = " <->> "


class StrictWordSimilarityDistanceOp(Comparator):
    strict_word_similarity_distance = " <<<-> "


class StrictWordSimilarityDistanceCommutatorOp(Comparator):
    strict_word_similarity_distance_commutator = " <->>> "


# Criterion wrappers — these generate the actual SQL


class TrigramSimilarity(BasicCriterion):
    """``%`` operator: trigram similarity above ``pg_trgm.similarity_threshold``."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            TrigramSimilarityOp.trigram_similarity, left, right, alias=alias
        )


class WordSimilarity(BasicCriterion):
    """``<%`` operator: word similarity above ``pg_trgm.word_similarity_threshold``.

    Measures the whole of the left operand against the most similar continuous
    extent of the right operand; not symmetric (see
    :class:`WordSimilarityCommutator`).
    """

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(WordSimilarityOp.word_similarity, left, right, alias=alias)


class WordSimilarityCommutator(BasicCriterion):
    """``%>`` operator: commutator of ``<%`` — ``a %> b`` is ``b <% a``."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            WordSimilarityCommutatorOp.word_similarity_commutator,
            left,
            right,
            alias=alias,
        )


class StrictWordSimilarity(BasicCriterion):
    """``<<%`` operator: strict word similarity (whole-word match extent)."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            StrictWordSimilarityOp.strict_word_similarity, left, right, alias=alias
        )


class SimilarityDistance(BasicCriterion):
    """``<->`` operator: trigram distance, ``1 - similarity`` (0–1)."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            SimilarityDistanceOp.similarity_distance, left, right, alias=alias
        )


class WordSimilarityDistance(BasicCriterion):
    """``<<->`` operator: word-similarity distance, ``1 - word_similarity``."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            WordSimilarityDistanceOp.word_similarity_distance,
            left,
            right,
            alias=alias,
        )


class WordSimilarityDistanceCommutator(BasicCriterion):
    """``<->>`` operator: commutator of ``<<->`` — ``a <->> b`` is ``b <<-> a``."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            WordSimilarityDistanceCommutatorOp.word_similarity_distance_commutator,
            left,
            right,
            alias=alias,
        )


class StrictWordSimilarityDistance(BasicCriterion):
    """``<<<->`` operator: strict word-similarity distance (0–1)."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            StrictWordSimilarityDistanceOp.strict_word_similarity_distance,
            left,
            right,
            alias=alias,
        )


class StrictWordSimilarityDistanceCommutator(BasicCriterion):
    """``<->>>`` operator: commutator of ``<<<->``."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            StrictWordSimilarityDistanceCommutatorOp.strict_word_similarity_distance_commutator,
            left,
            right,
            alias=alias,
        )


# Filter value handling


def _trigram_value_encoder(
    value: TrigramFilterValue,
    _instance: Model | None = None,
    _field: TortoiseField[RowValue] | None = None,
) -> TrigramFilterValue:
    """Identity encoder for the Tortoise filter ``value_encoder`` slot.

    A trigram pattern is arbitrary text: running it through the column's
    ``to_db_value`` would let a typed field (``CharEnumFieldInstance``) try to
    coerce or reject it. Both documented shapes — a plain pattern string and
    the compound ``[pattern, threshold]`` pair — pass through unchanged; the
    distance filters parse the compound shape themselves.
    """
    return value


def _require_pattern(value: TrigramFilterValue, operator: str) -> str:
    """Return the plain pattern string for a boolean similarity filter.

    :raises ValueError: When the value is not a plain string (a compound
        ``[pattern, threshold]`` value has no meaning for an operator whose
        threshold is the session GUC).
    """
    if isinstance(value, str):
        return value
    raise ValueError(
        f"{operator} takes a plain pattern string: the boolean pg_trgm operators "
        f"compare against the session GUC thresholds (pg_trgm.similarity_threshold, "
        f"word_similarity_threshold, strict_word_similarity_threshold). For an "
        f"explicit threshold use the matching distance filter "
        f"(e.g. ['pattern', 0.4]) or annotate with the similarity() builder and "
        f"filter the annotation. Got {value!r}"
    )


def _parse_distance_value(
    value: TrigramFilterValue, operator: str
) -> tuple[str, float]:
    """Parse a distance-filter value into ``(pattern, threshold)``.

    Accepts the plain pattern string (default threshold ``1.0``) or the
    compound ``[pattern, threshold]`` pair.

    :raises ValueError: When the value is neither shape, or the compound second
        element is not a number.
    """
    if isinstance(value, (list, tuple)) and len(value) == 2:
        pattern, threshold = value[0], value[1]
        if isinstance(pattern, str):
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
                raise ValueError(
                    f"{operator} compound value must be [pattern, threshold]; "
                    f"threshold must be a number, got {threshold!r}"
                )
            return pattern, float(threshold)
    if isinstance(value, str):
        return value, _DEFAULT_DISTANCE_THRESHOLD
    raise ValueError(
        f"{operator} takes a pattern string or a [pattern, threshold] pair, "
        f"got {value!r}"
    )


def get_trigram_filters(
    field_name: str, source_field: str
) -> dict[str, FilterInfoDict]:
    """Return the pg_trgm filter definitions for a text-backed column.

    Only the trigram filters are returned — the caller merges them over the
    standard filter map (:func:`~tortoise.filters.get_filters_for_field`) so
    the base ``__eq`` / ``__contains`` / ``__in`` / ``__isnull`` filters stay
    available.

    The boolean operators (``__trigram_similarity``, ``__word_similarity``,
    ``__word_similarity_commutator``, ``__strict_word_similarity``) take a
    plain pattern string; the distance operators (``__similarity_distance``,
    ``__word_similarity_distance``, ``__word_similarity_distance_commutator``,
    ``__strict_word_similarity_distance``,
    ``__strict_word_similarity_distance_commutator``) take a plain pattern
    string or ``[pattern, threshold]``.
    """
    return {
        f"{field_name}__trigram_similarity": {
            "field": field_name,
            "source_field": source_field,
            "operator": _trigram_similarity_filter,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__word_similarity": {
            "field": field_name,
            "source_field": source_field,
            "operator": _word_similarity_filter,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__word_similarity_commutator": {
            "field": field_name,
            "source_field": source_field,
            "operator": _word_similarity_commutator_filter,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__strict_word_similarity": {
            "field": field_name,
            "source_field": source_field,
            "operator": _strict_word_similarity_filter,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__similarity_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _similarity_distance_lte,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__word_similarity_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _word_similarity_distance_lte,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__word_similarity_distance_commutator": {
            "field": field_name,
            "source_field": source_field,
            "operator": _word_similarity_distance_commutator_lte,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__strict_word_similarity_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _strict_word_similarity_distance_lte,
            "value_encoder": _trigram_value_encoder,
        },
        f"{field_name}__strict_word_similarity_distance_commutator": {
            "field": field_name,
            "source_field": source_field,
            "operator": _strict_word_similarity_distance_commutator_lte,
            "value_encoder": _trigram_value_encoder,
        },
    }


# Filter operator functions


def _trigram_similarity_filter(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: ``field % pattern`` (similarity above the session threshold)."""
    pattern = _require_pattern(value, "__trigram_similarity")
    return TrigramSimilarity(field, ValueWrapper(pattern))


def _word_similarity_filter(field: Term, value: TrigramFilterValue) -> BasicCriterion:
    """Filter: ``field <% pattern`` (word similarity above the session threshold)."""
    pattern = _require_pattern(value, "__word_similarity")
    return WordSimilarity(field, ValueWrapper(pattern))


def _word_similarity_commutator_filter(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: ``field %> pattern`` (``pattern <% field``)."""
    pattern = _require_pattern(value, "__word_similarity_commutator")
    return WordSimilarityCommutator(field, ValueWrapper(pattern))


def _strict_word_similarity_filter(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: ``field <<% pattern`` (strict word similarity)."""
    pattern = _require_pattern(value, "__strict_word_similarity")
    return StrictWordSimilarity(field, ValueWrapper(pattern))


def _similarity_distance_lte(field: Term, value: TrigramFilterValue) -> BasicCriterion:
    """Filter: trigram distance ``<->`` <= threshold."""
    pattern, threshold = _parse_distance_value(value, "__similarity_distance")
    return SimilarityDistance(field, ValueWrapper(pattern)).lte(threshold)


def _word_similarity_distance_lte(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: word-similarity distance ``<<->`` <= threshold."""
    pattern, threshold = _parse_distance_value(value, "__word_similarity_distance")
    return WordSimilarityDistance(field, ValueWrapper(pattern)).lte(threshold)


def _word_similarity_distance_commutator_lte(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: commutator distance ``<->>`` <= threshold."""
    pattern, threshold = _parse_distance_value(
        value, "__word_similarity_distance_commutator"
    )
    return WordSimilarityDistanceCommutator(field, ValueWrapper(pattern)).lte(threshold)


def _strict_word_similarity_distance_lte(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: strict word-similarity distance ``<<<->`` <= threshold."""
    pattern, threshold = _parse_distance_value(
        value, "__strict_word_similarity_distance"
    )
    return StrictWordSimilarityDistance(field, ValueWrapper(pattern)).lte(threshold)


def _strict_word_similarity_distance_commutator_lte(
    field: Term, value: TrigramFilterValue
) -> BasicCriterion:
    """Filter: strict word commutator distance ``<->>>`` <= threshold."""
    pattern, threshold = _parse_distance_value(
        value, "__strict_word_similarity_distance_commutator"
    )
    return StrictWordSimilarityDistanceCommutator(field, ValueWrapper(pattern)).lte(
        threshold
    )
