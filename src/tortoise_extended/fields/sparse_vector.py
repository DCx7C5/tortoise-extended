"""PostgreSQL ``sparsevec`` field for pgvector sparse vectors.

Stores a fixed-dimension sparse float vector in a pgvector ``sparsevec(N)``
column: only the non-zero entries are kept (each element costs an index and a
value instead of a dense float), which makes high-dimensional embeddings with
few non-zero dimensions cheap to store and to index. Requires the ``vector``
extension (pgvector 0.7+ for ``sparsevec``).

The Python value is a **1-based** ``dict[int, float]``: key ``1`` is the first
dimension. Keys are positive integers no greater than ``dimensions`` and values
are finite floats; a missing key is an implicit ``0.0``.

Usage::

    from tortoise import models
    from tortoise_extended import SparseVectorField

    class Document(models.Model):
        sparse = SparseVectorField(dimensions=30000)

        class Meta:
            table = "documents"

    doc = await Document.create(sparse={1: 0.5, 7: 1.25})
    doc.sparse  # {1: 0.5, 7: 1.25}
"""

from math import isfinite
from typing import Unpack, cast, override

from tortoise.fields.base import Field
from tortoise.models import Model

from tortoise_extended._types import FieldDefaultValue, FieldInitKwargs
from tortoise_extended.exceptions import VectorFieldError

type SparseVectorValue = dict[int, float]
"""A 1-based sparse vector: ``{dimension_index: value}`` (missing = ``0.0``)."""

type SparseVectorInput = SparseVectorValue | list[float] | tuple[float, ...] | str
"""Shapes the validator accepts at runtime so a wrong type is a clear error.

``SparseVectorField`` itself stores :data:`SparseVectorValue`; the dense list /
tuple / literal string members exist so ``validate_sparse_vector`` can reject
them with :class:`VectorFieldError` instead of failing on ``.items()``.
"""


def validate_sparse_vector(
    values: SparseVectorInput, dimensions: int, label: str = "SparseVectorField"
) -> SparseVectorValue:
    """Validate a 1-based sparse mapping against ``dimensions``.

    Returns a plain ``dict[int, float]`` with every value coerced to
    ``float`` so callers can format a canonical literal.

    :param values: The mapping to validate (non-dict inputs are rejected with
        :class:`VectorFieldError`).
    :param dimensions: Column dimension count (the ``N`` of ``sparsevec(N)``).
    :param label: Name used in error messages (the bound field name).
    :returns: A validated ``dict[int, float]``.
    :raises VectorFieldError: If ``values`` is not a ``dict``, a key is not a
        positive ``int`` ``<= dimensions``, or a value is not a finite number.
    """
    if not isinstance(values, dict):
        raise VectorFieldError(
            f"{label}: expected a dict[int, float] sparse vector, got "
            f"{type(values).__name__}"
        )
    # Widen the typed view so the runtime key/value checks stay expressible
    # (a ``dict[int, float]`` view would make them static no-ops).
    raw = cast("dict[int | str, int | float | str]", values)
    validated: dict[int, float] = {}
    for index, value in raw.items():
        if isinstance(index, bool) or not isinstance(index, int):
            raise VectorFieldError(
                f"{label}: sparse vector indices must be positive ints "
                f"(1-based), got {index!r}"
            )
        if index < 1 or index > dimensions:
            raise VectorFieldError(
                f"{label}: sparse vector index {index} is outside 1..{dimensions}"
            )
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise VectorFieldError(
                f"{label}: sparse vector value for index {index} must be a "
                f"number, got {value!r}"
            )
        number = float(value)
        if not isfinite(number):
            raise VectorFieldError(
                f"{label}: sparse vector value for index {index} must be "
                f"finite, got {value!r}"
            )
        validated[index] = number
    return validated


def format_sparsevec(values: SparseVectorValue, dimensions: int) -> str:
    """Format a 1-based sparse mapping as a pgvector ``sparsevec`` literal.

    The text form is ``"{index:value,...}/N"``. The ``/N`` dimension suffix is
    mandatory — pgvector rejects ``"{1:1}"`` and ``"{}"`` (measured 2026-12-21)
    — so the empty vector's canonical literal is ``"{}/N"``. Entries are
    emitted in ascending index order.

    :param values: 1-based ``dict[int, float]`` sparse vector.
    :param dimensions: Column dimension count (the ``/N`` suffix).
    :returns: The ``"{i:v,...}/N"`` text literal.
    :raises VectorFieldError: If a key is not a positive ``int`` ``<=
        dimensions`` or a value is not a finite number.
    """
    validated = validate_sparse_vector(values, dimensions, "sparsevec")
    body = ",".join(f"{index}:{value!r}" for index, value in sorted(validated.items()))
    return f"{{{body}}}/{dimensions}"


def parse_sparsevec(text: str) -> SparseVectorValue:
    """Parse a pgvector ``sparsevec`` text literal into a 1-based mapping.

    Accepts the ``"{index:value,...}/N"`` form pgvector emits (including the
    empty ``"{}/N"``) and ignores whitespace around tokens. A malformed
    literal raises :class:`VectorFieldError` (never a bare ``ValueError``)
    naming the decoder and the offending payload.

    :param text: The pgvector text literal.
    :returns: A 1-based ``dict[int, float]``.
    :raises VectorFieldError: If the literal has no ``/N`` suffix, is not
        brace-wrapped, carries an out-of-range index, or a token is not a
        finite number.
    """
    body, separator, dimensions_text = text.strip().rpartition("/")
    if not separator or not body.startswith("{") or not body.endswith("}"):
        raise VectorFieldError(
            f"pgvector text decoder: cannot parse sparsevec literal {text!r} "
            f"(expected '{{index:value,...}}/N')"
        )
    try:
        dimensions = int(dimensions_text.strip())
    except ValueError as exc:
        raise VectorFieldError(
            f"pgvector text decoder: cannot parse sparsevec literal {text!r} "
            f"(offending dimension count {dimensions_text!r})"
        ) from exc
    if dimensions < 1:
        raise VectorFieldError(
            f"pgvector text decoder: sparsevec literal {text!r} has a "
            f"non-positive dimension count {dimensions}"
        )
    inner = body[1:-1].strip()
    if not inner:
        return {}
    values: SparseVectorValue = {}
    for token in inner.split(","):
        index_text, colon, value_text = token.partition(":")
        if not colon:
            raise VectorFieldError(
                f"pgvector text decoder: cannot parse sparsevec literal "
                f"{text!r} (offending token {token.strip()!r})"
            )
        try:
            index = int(index_text.strip())
            number = float(value_text.strip())
        except ValueError as exc:
            raise VectorFieldError(
                f"pgvector text decoder: cannot parse sparsevec literal "
                f"{text!r} (offending token {token.strip()!r})"
            ) from exc
        if index < 1 or index > dimensions:
            raise VectorFieldError(
                f"pgvector text decoder: sparsevec literal {text!r} has index "
                f"{index} outside 1..{dimensions}"
            )
        if not isfinite(number):
            raise VectorFieldError(
                f"pgvector text decoder: sparsevec literal {text!r} has a "
                f"non-finite value {value_text.strip()!r} at index {index}"
            )
        values[index] = number
    return values


class SparseVectorField(Field[SparseVectorValue]):
    """PostgreSQL ``sparsevec(N)`` column for pgvector sparse vectors.

    The Python value is a 1-based ``dict[int, float]`` (key ``1`` is the first
    dimension; absent keys are ``0.0``). On write the mapping is validated and
    handed to the asyncpg text codec as the pgvector literal
    ``"{index:value,...}/N"``; on read the decoder returns the 1-based
    mapping.

    :param dimensions: Number of dimensions (``N`` of ``sparsevec(N)``,
        required and ``>= 1``). Writes of a key outside ``1..N`` raise
        :class:`VectorFieldError` before any SQL is sent.
    :param null: Allow NULL values.
    :param default: Default sparse mapping.
    :param description: Column comment.

    Usage::

        class Document(Model):
            sparse = SparseVectorField(dimensions=30000)

        class IndexedDocument(Model):
            sparse = SparseVectorField(dimensions=30000)

            class Meta:
                indexes = [
                    HNSWIndex(fields=("sparse",), dist_metric="sparsevec_l2_ops")
                ]
    """

    SQL_TYPE = "sparsevec"
    indexable = True

    class _db_postgres:
        def __init__(self, field: SparseVectorField) -> None:
            self.field = field

        @property
        def SQL_TYPE(self) -> str:
            return f"sparsevec({self.field.dimensions})"

    def __init__(
        self,
        dimensions: int,
        *,
        null: bool = False,
        default: FieldDefaultValue = None,
        description: str | None = None,
        **kwargs: Unpack[FieldInitKwargs],
    ) -> None:
        if type(dimensions) is not int or dimensions < 1:
            raise ValueError("SparseVectorField 'dimensions' must be >= 1")
        super().__init__(
            null=null,
            default=default,
            description=description,
            **kwargs,
        )
        self.dimensions = dimensions

    def _field_label(self) -> str:
        """Return the name used for this field in error messages.

        The bound model field name when Tortoise has attached the field to a
        model, otherwise the bare class name.
        """
        return self.model_field_name or "SparseVectorField"

    @override
    def to_db_value(
        self, value: SparseVectorValue | None, instance: type[Model] | Model | None
    ) -> str | None:
        """Convert a Python sparse mapping to the database representation.

        The mapping is validated (1-based positive integer keys within
        ``1..dimensions``, finite float values) and formatted as the pgvector
        ``"{index:value,...}/N"`` text literal — the shape the asyncpg text
        codec passes through and the ``sparsevec`` input function accepts. A
        ``None`` passes through unchanged.

        :param value: The sparse mapping, or ``None``.
        :param instance: The model instance being saved (unused).
        :returns: The ``sparsevec`` text literal, or ``None``.
        :raises VectorFieldError: If the value is not a ``dict``, a key is not
            a positive int ``<= dimensions``, or a value is not finite.
        """
        if value is None:
            return None
        validated = validate_sparse_vector(value, self.dimensions, self._field_label())
        return format_sparsevec(validated, self.dimensions)

    @override
    def to_python_value(
        self, value: SparseVectorInput | bytes | memoryview | None
    ) -> SparseVectorValue | None:
        """Convert a database value to a 1-based ``dict[int, float]``.

        Accepts every shape the driver or codec can produce: the decoded
        mapping (the live codec path; revalidated against ``dimensions``),
        pgvector's ``"{index:value,...}/N"`` text (when no codec was
        registered, or under its raw ``bytes`` transport), or a native mapping.

        :param value: Raw value from the driver, or ``None``.
        :returns: A 1-based ``dict[int, float]``, or ``None``.
        :raises VectorFieldError: If a string literal cannot be parsed or the
            value has an unexpected type.
        """
        if value is None:
            return None
        if isinstance(value, dict):
            # Revalidate the mapping: the declared boundary value is a 1-based
            # ``dict[int, float]`` within ``1..dimensions`` with finite values.
            return validate_sparse_vector(value, self.dimensions, self._field_label())
        if isinstance(value, str):
            return parse_sparsevec(value)
        if not isinstance(value, bytes | bytearray | memoryview):
            raise VectorFieldError(
                f"{self._field_label()}: expected a sparse vector mapping, "
                f"sparsevec literal or bytes, got {type(value).__name__}"
            )
        try:
            text = bytes(value).decode()
        except UnicodeDecodeError as exc:
            raise VectorFieldError(
                f"{self._field_label()}: sparsevec bytes are not valid "
                f"UTF-8 text ({exc})"
            ) from exc
        return parse_sparsevec(text)

    @override
    def __repr__(self) -> str:
        return f"SparseVectorField(dimensions={self.dimensions})"
