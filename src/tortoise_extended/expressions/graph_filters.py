"""pgvector distance filter operators for tortoise-orm.

Custom Criterion subclasses for pgvector distance operators:
<-> L2 distance, <#> inner product, <=> cosine distance, <+> L1 distance,
<~> Hamming distance, <%> Jaccard distance.

Operator classes are shared, but registration is per column type — the
operators are not all defined on every pgvector type (measured against the
``pg_operator`` catalog, pgvector 0.8.6):

- ``VectorField`` / ``SparseVectorField``: ``<->``, ``<#>``, ``<=>``, ``<+>``
- ``BitVectorField``: ``<~>`` (Hamming) and ``<%>`` (Jaccard) — ``bit`` only
"""

from typing import TYPE_CHECKING, TypeAlias, cast

from asyncpg.types import BitString
from pypika_tortoise.enums import Comparator
from pypika_tortoise.terms import BasicCriterion, Field, Term, ValueWrapper
from tortoise.fields import Field as TortoiseField
from tortoise.filters import FilterInfoDict
from tortoise.filters import is_null as _is_null
from tortoise.filters import not_null as _not_null
from tortoise_extended._types import RowValue
from tortoise_extended.exceptions import VectorFieldError
from tortoise_extended.fields.bit_vector import to_bitstring
from tortoise_extended.fields.sparse_vector import format_sparsevec

if TYPE_CHECKING:
    from tortoise.models import Model

_VectorValue: TypeAlias = (
    list[float] | tuple[float, ...] | str | dict[int, float] | BitString
)
"""A query vector: a dense float sequence, a pgvector literal string, a
1-based ``dict[int, float]`` sparse vector (encoded by the filter encoder), or
an asyncpg ``BitString`` (the encoded form of a ``bit`` query vector)."""

_VectorFilterValue: TypeAlias = (
    _VectorValue | list[_VectorValue | float] | tuple[_VectorValue | float, ...]
)
"""A similarity-filter value: plain vector or ``[vector, threshold]`` compound."""


# pgvector operator comparators — define as simple value holders for BasicCriterion


class L2DistanceOp(Comparator):
    l2_distance = " <-> "


class L1DistanceOp(Comparator):
    l1_distance = " <+> "


class InnerProductOp(Comparator):
    inner_product = " <#> "


class CosineDistanceOp(Comparator):
    cosine_distance = " <=> "


class HammingDistanceOp(Comparator):
    hamming_distance = " <~> "


class JaccardDistanceOp(Comparator):
    jaccard_distance = " <%> "


# Criterion wrappers — these generate the actual SQL


class L2Distance(BasicCriterion):
    """<-> operator: L2 (Euclidean) distance between vectors."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(L2DistanceOp.l2_distance, left, right, alias=alias)


class L1Distance(BasicCriterion):
    """<+> operator: L1 (Manhattan) distance between vectors."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(L1DistanceOp.l1_distance, left, right, alias=alias)


class InnerProduct(BasicCriterion):
    """<#> operator: inner product (negative) between vectors."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(InnerProductOp.inner_product, left, right, alias=alias)


class CosineDistance(BasicCriterion):
    """<=> operator: cosine distance between vectors."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(CosineDistanceOp.cosine_distance, left, right, alias=alias)


class HammingDistance(BasicCriterion):
    """<~> operator: Hamming distance between binary vectors.

    pgvector defines ``<~>`` on ``bit`` only (``bit <~> bit`` — measured
    against ``pg_operator``); use it on a :class:`BitVectorField` column.
    """

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(HammingDistanceOp.hamming_distance, left, right, alias=alias)


class JaccardDistance(BasicCriterion):
    """<%> operator: Jaccard distance between binary vectors.

    pgvector defines ``<%>`` on ``bit`` only (``bit <%> bit`` — measured
    against ``pg_operator``); use it on a :class:`BitVectorField` column. It
    is not a sparse-vector operator.
    """

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(JaccardDistanceOp.jaccard_distance, left, right, alias=alias)


# Vector-specific encoders


def vector_encoder(
    value: RowValue | list[float] | tuple[float, ...],
    _instance: Model | None = None,
    _field: TortoiseField[list[float]] | None = None,
) -> str | None:
    """Encode a list/tuple of floats into pgvector ``'[1.0,0.0,...]'`` string.

    Called directly in annotation expressions::

        .annotate(distance=L2Distance("embedding", ValueWrapper(vector_encoder(q))))

    For filter value encoding, use ``_vector_value_passthrough`` instead — the
    operator functions handle compound ``[vector, threshold]`` values internally.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(str(float(x)) for x in value) + "]"
    return str(value)


def _vector_value_passthrough(
    value: _VectorFilterValue,
    _instance: Model | None = None,
    _field: TortoiseField[list[float]] | None = None,
) -> _VectorFilterValue:
    """Identity encoder for Tortoise filter value_encoder slot.

    The distance operators (``_l2_distance_lte`` etc.) receive the raw
    ``[vector, threshold]`` or ``[vector]`` value and call ``vector_encoder``
    on the vector component internally.  Using ``vector_encoder`` here would
    corrupt compound values by trying to iterate the threshold.
    """
    return value


# Filter definitions for VectorField / SparseVectorField / BitVectorField


def _vector_eq_guard(_field: Term, _value: bool) -> BasicCriterion:
    """Reject bare equality filters on pgvector vector columns.

    pgvector has no ``=`` operator for ``vector``, ``halfvec`` or
    ``sparsevec``.  ``filter(embedding=<vec>)`` with a non-None value
    previously compiled to ``IS NULL`` — the ``bool_encoder`` coerced the
    vector to ``True`` — silently returning the wrong rows.  Tortoise redirects
    ``None`` to the ``__isnull`` filter before this operator runs, so any value
    reaching here is non-None and is an error.

    Args:
        _field: The vector column term (unused — always raises).
        _value: The ``bool_encoder``-encoded filter value (unused).

    Raises:
        VectorFieldError: Always, with guidance to the supported operators.
    """
    raise VectorFieldError(
        "Bare equality filters are not supported on vector columns. "
        "Use None (IS NULL), embedding__isnull, embedding__not_isnull, or "
        "the similarity operators (__l1_distance, __l2_distance, "
        "__cosine_distance, __inner_product)."
    )


def get_vector_filters(field_name: str, source_field: str) -> dict[str, FilterInfoDict]:
    """Return filter definitions for a VectorField.

    pgvector does not support ``=`` on vector columns, so the base filter
    only allows ``isnull`` checks.  Use the distance operators for
    similarity queries.  A bare non-None value raises :class:`VectorFieldError`
    instead of silently compiling to ``IS NULL``.

    The registered operators are the ones pgvector defines on ``vector`` /
    ``halfvec``: ``<->`` (``__l2_distance``), ``<=>`` (``__cosine_distance``),
    ``<#>`` (``__inner_product``) and ``<+>`` (``__l1_distance``).  Hamming
    (``<~>``) and Jaccard (``<%>``) are ``bit``-only and live on
    :func:`get_bit_vector_filters`.
    """
    from tortoise.filters import bool_encoder

    return {
        field_name: {
            "field": field_name,
            "source_field": source_field,
            "operator": _vector_eq_guard,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__l2_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _l2_distance_lte,
            "value_encoder": _vector_value_passthrough,
        },
        f"{field_name}__l1_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _l1_distance_lte,
            "value_encoder": _vector_value_passthrough,
        },
        f"{field_name}__cosine_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _cosine_distance_lte,
            "value_encoder": _vector_value_passthrough,
        },
        f"{field_name}__inner_product": {
            "field": field_name,
            "source_field": source_field,
            "operator": _inner_product_gte,
            "value_encoder": _vector_value_passthrough,
        },
    }


def get_sparse_vector_filters(
    field_name: str, source_field: str
) -> dict[str, FilterInfoDict]:
    """Return filter definitions for a SparseVectorField.

    ``sparsevec`` supports the same four distance operators as ``vector`` —
    ``<->``, ``<#>``, ``<=>`` and ``<+>`` (measured against ``pg_operator``)
    — and, like ``vector``, has no ``=`` operator, so a bare non-None value
    raises :class:`VectorFieldError` through the same guard.

    Filter values may be a 1-based ``dict[int, float]`` (encoded to the
    pgvector ``"{i:v,...}/N"`` literal using the field's ``dimensions``), an
    already-formatted literal string, or the compound ``[query, threshold]``
    shape.  Hamming / Jaccard are ``bit``-only and are not registered here.
    """
    from tortoise.filters import bool_encoder

    return {
        field_name: {
            "field": field_name,
            "source_field": source_field,
            "operator": _vector_eq_guard,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__l2_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _l2_distance_lte,
            "value_encoder": _sparse_value_encoder,
        },
        f"{field_name}__l1_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _l1_distance_lte,
            "value_encoder": _sparse_value_encoder,
        },
        f"{field_name}__cosine_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _cosine_distance_lte,
            "value_encoder": _sparse_value_encoder,
        },
        f"{field_name}__inner_product": {
            "field": field_name,
            "source_field": source_field,
            "operator": _inner_product_gte,
            "value_encoder": _sparse_value_encoder,
        },
    }


def get_bit_vector_filters(
    field_name: str, source_field: str
) -> dict[str, FilterInfoDict]:
    """Return filter definitions for a BitVectorField.

    A PostgreSQL ``bit(N)`` column has native ``=`` / ``<>`` operators (unlike
    pgvector's ``vector``), so exact equality and inequality are registered
    directly.  pgvector's binary distance operators — ``<~>`` (Hamming,
    ``__hamming_distance``) and ``<%>`` (Jaccard, ``__jaccard_distance``) — are
    defined on ``bit`` only (measured against ``pg_operator``) and belong to
    this map, not to :func:`get_vector_filters`.

    The base string filters (``contains``, ``startswith``, ``like``, ...) are
    deliberately not registered: PostgreSQL defines no pattern-matching
    operator for ``bit``.
    """
    from tortoise.filters import bool_encoder
    from tortoise.filters import not_equal
    from tortoise.filters import operator

    return {
        field_name: {
            "field": field_name,
            "source_field": source_field,
            "operator": operator.eq,
        },
        f"{field_name}__not": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_equal,
        },
        f"{field_name}__isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__hamming_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _hamming_distance_lte,
            "value_encoder": _bit_value_encoder,
        },
        f"{field_name}__jaccard_distance": {
            "field": field_name,
            "source_field": source_field,
            "operator": _jaccard_distance_lte,
            "value_encoder": _bit_value_encoder,
        },
    }


def _bit_value_encoder(
    value: _VectorFilterValue,
    _instance: Model | None = None,
    field: TortoiseField[str] | None = None,
) -> _VectorFilterValue:
    """Encode bit filter values for the asyncpg ``bit`` bind codec.

    asyncpg's native ``bit`` codec accepts only a ``BitString`` (or bytes) as
    a bind parameter, so a plain query string fails with ``DataError: a
    bytes-like object is required, not 'str'`` (measured 2026-12-21). The
    query bit string — plain ``'10101'`` or the first element of the compound
    ``['10101', threshold]`` — is validated against the field's ``dimensions``
    and converted with :func:`~tortoise_extended.fields.bit_vector.to_bitstring`;
    the threshold passes through.
    """
    raw_dimensions = getattr(field, "dimensions", None)
    dimensions = raw_dimensions if isinstance(raw_dimensions, int) else None
    if isinstance(value, str | BitString):
        return to_bitstring(value, dimensions)
    if isinstance(value, list | tuple) and len(value) == 2:
        first, threshold = value[0], value[1]
        if isinstance(first, str | BitString):
            return [to_bitstring(first, dimensions), threshold]
    return value


def _sparse_literal(values: dict[int, float], dimensions: int | None) -> str:
    """Format a sparse mapping using the field's dimension count.

    :raises VectorFieldError: If the field's ``dimensions`` are unavailable
        (a bare mapping cannot be formatted without the ``/N`` suffix).
    """
    if dimensions is None:
        raise VectorFieldError(
            "a sparse vector distance filter needs the field's dimensions to "
            "format a dict value; pass the pgvector literal string "
            "'{index:value,...}/N' instead"
        )
    return format_sparsevec(values, dimensions)


def _field_dimensions(field: TortoiseField[dict[int, float]] | None) -> int | None:
    """Read ``dimensions`` off a SparseVectorField, or ``None``."""
    dimensions = getattr(field, "dimensions", None)
    return dimensions if isinstance(dimensions, int) else None


def _sparse_value_encoder(
    value: _VectorFilterValue,
    _instance: Model | None = None,
    field: TortoiseField[dict[int, float]] | None = None,
) -> _VectorFilterValue:
    """Encode sparse filter values for the Tortoise ``value_encoder`` slot.

    A 1-based ``dict[int, float]`` is formatted into the pgvector
    ``"{i:v,...}/N"`` literal using the column's ``dimensions`` (supplied by
    Tortoise as ``field``); the compound ``[mapping, threshold]`` shape only
    has its vector component encoded.  Literal strings pass through unchanged.
    """
    dimensions = _field_dimensions(field)
    if isinstance(value, dict):
        return _sparse_literal(value, dimensions)
    if isinstance(value, list | tuple) and len(value) == 2:
        first, threshold = value[0], value[1]
        if isinstance(first, dict):
            return [_sparse_literal(first, dimensions), threshold]
    return value


def _parse_vector_threshold(
    value: _VectorFilterValue,
    default_threshold: float,
    operator: str,
) -> tuple[_VectorValue, float]:
    """Parse a similarity-filter value into ``(query_vector, threshold)``.

    Supports two documented shapes:

    - plain vector: ``[0.1, 0.2, ...]`` (or ``'10101'`` for ``bit``, or a
      ``dict[int, float]`` / literal for ``sparsevec``) → default threshold
    - compound: ``[[0.1, 0.2, ...], 0.5]`` (or ``['10101', 0.5]``,
      ``[mapping, 0.5]``, ``[literal, 0.5]``) → explicit threshold

    A compound-looking value whose second element is not a number (e.g. a
    flat ``[[v1], [v2]]`` where the caller meant two vectors) raises
    :class:`VectorFieldError` instead of silently producing invalid SQL
    (G20).
    """
    if isinstance(value, (list, tuple)) and len(value) == 2:
        first, threshold = value[0], value[1]
        if isinstance(first, (list, str, dict, BitString)):
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)):
                raise VectorFieldError(
                    f"{operator} compound value must be [query_vector, threshold]; "
                    f"threshold must be a number, got {threshold!r}"
                )
            return first, float(threshold)
    return cast(_VectorValue, value), default_threshold


def _l2_distance_lte(field: Term, value: _VectorFilterValue) -> BasicCriterion:
    """Filter: L2 distance <= threshold."""
    query_vector, threshold = _parse_vector_threshold(value, 1.0, "__l2_distance")
    return L2Distance(field, ValueWrapper(query_vector)).lte(threshold)


def _l1_distance_lte(field: Term, value: _VectorFilterValue) -> BasicCriterion:
    """Filter: L1 (Manhattan) distance <= threshold."""
    query_vector, threshold = _parse_vector_threshold(value, 1.0, "__l1_distance")
    return L1Distance(field, ValueWrapper(query_vector)).lte(threshold)


def _cosine_distance_lte(field: Term, value: _VectorFilterValue) -> BasicCriterion:
    """Filter: cosine distance <= threshold."""
    query_vector, threshold = _parse_vector_threshold(value, 1.0, "__cosine_distance")
    return CosineDistance(field, ValueWrapper(query_vector)).lte(threshold)


def _inner_product_gte(field: Term, value: _VectorFilterValue) -> BasicCriterion:
    """Filter: inner product >= threshold (higher = more similar).

    pgvector's ``<#>`` operator returns the **negative** inner product, so
    ``inner_product >= threshold`` translates to ``<#> <= -threshold``.
    """
    query_vector, threshold = _parse_vector_threshold(value, 0.0, "__inner_product")
    return InnerProduct(field, ValueWrapper(query_vector)).lte(-threshold)


def _hamming_distance_lte(field: Term, value: _VectorFilterValue) -> BasicCriterion:
    """Filter: Hamming distance <= threshold."""
    query_vector, threshold = _parse_vector_threshold(value, 1.0, "__hamming_distance")
    return HammingDistance(field, ValueWrapper(query_vector)).lte(threshold)


def _jaccard_distance_lte(field: Term, value: _VectorFilterValue) -> BasicCriterion:
    """Filter: Jaccard distance <= threshold."""
    query_vector, threshold = _parse_vector_threshold(value, 1.0, "__jaccard_distance")
    return JaccardDistance(field, ValueWrapper(query_vector)).lte(threshold)
