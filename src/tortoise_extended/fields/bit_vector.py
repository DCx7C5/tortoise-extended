"""PostgreSQL ``bit(N)`` field for fixed-length binary vectors.

Stores a binary vector as a native PostgreSQL ``bit(N)`` column — the type
pgvector's binary distance operators ``<~>`` (Hamming) and ``<%>`` (Jaccard)
are defined on. The Python value is a ``'0'``/``'1'`` string of exactly
``dimensions`` characters.

asyncpg ships a native codec for ``bit`` / ``varbit`` and returns
:class:`asyncpg.types.BitString`; the field translates at the value boundary
(``BitString`` → ``str`` on read, ``str`` → ``BitString`` on write) so the
codec itself is untouched.

Usage::

    from tortoise import models
    from tortoise_extended import BitVectorField

    class Fingerprint(models.Model):
        bits = BitVectorField(dimensions=256)

        class Meta:
            table = "fingerprints"

    fp = await Fingerprint.create(bits="10101" + "0" * 251)
    fp.bits[:5]  # '10101'

    near = await Fingerprint.filter(bits__hamming_distance=["10101" + "0" * 251, 3])
"""

from typing import Protocol, Unpack, override

from asyncpg.types import BitString
from tortoise.fields.base import Field
from tortoise.models import Model

from tortoise_extended._types import FieldDefaultValue, FieldInitKwargs
from tortoise_extended.exceptions import VectorFieldError


class BitStringLike(Protocol):
    """Structural surface of an asyncpg ``BitString`` used at the boundary.

    Declared locally so the field's public annotations do not depend on
    typing information asyncpg does not ship (the package has no ``py.typed``
    marker); the real :class:`asyncpg.types.BitString` satisfies it.
    """

    def as_string(self) -> str: ...


def _bits_from_value(value: str | BitStringLike) -> str:
    """Normalise a ``str`` or ``BitString``-like value to a ``'0'``/``'1'`` str.

    asyncpg's ``BitString.as_string`` groups bits in fours separated by
    spaces (``"1010 1"``); the spaces are stripped so the Python value is the
    plain ``'0'``/``'1'`` string.

    :param value: The value to normalise.
    :returns: The plain ``'0'``/``'1'`` string.
    """
    if isinstance(value, str):
        return value
    return "".join(value.as_string().split())


def to_bitstring(
    value: str | BitStringLike,
    dimensions: int | None = None,
    label: str = "BitVectorField",
) -> BitString:
    """Validate a bit string and wrap it in an asyncpg ``BitString``.

    asyncpg's native ``bit`` codec accepts only a ``BitString`` (or bytes) as
    a bind parameter — a plain string fails with ``DataError: a bytes-like
    object is required, not 'str'`` (measured 2026-12-21). Both
    :meth:`BitVectorField.to_db_value` and the filter value encoder use this
    helper so writes and distance-filter query vectors bind identically.

    :param value: A ``'0'``/``'1'`` string or a ``BitString``-like value.
    :param dimensions: Expected bit count; ``None`` skips the length check.
    :param label: Name used in error messages.
    :returns: The asyncpg ``BitString``.
    :raises VectorFieldError: If the value is empty, contains a non-binary
        character, or its length differs from ``dimensions``.
    """
    bits = _bits_from_value(value)
    if not bits:
        raise VectorFieldError(f"{label}: a bit string must not be empty")
    if dimensions is not None and len(bits) != dimensions:
        raise VectorFieldError(
            f"{label}: expected a bit string with {dimensions} bits, got {len(bits)}"
        )
    if bits.strip("01"):
        raise VectorFieldError(
            f"{label}: a bit string may contain only '0' and '1', got {bits!r}"
        )
    return BitString.from_int(int(bits, 2), len(bits))


class BitVectorField(Field[str]):
    """PostgreSQL ``bit(N)`` column for fixed-length binary vectors.

    The Python value is a ``'0'``/``'1'`` string of exactly ``dimensions``
    characters. On write the string is validated and wrapped in an asyncpg
    :class:`~asyncpg.types.BitString` for the native ``bit`` codec; on read
    the returned ``BitString`` is unwrapped back to the plain string. Pair it
    with the binary distance filters ``__hamming_distance`` (``<~>``) and
    ``__jaccard_distance`` (``<%>``) registered on ``BitVectorField`` only.

    :param dimensions: Number of bits (``N`` of ``bit(N)``, required and
        ``>= 1``). Writes of any other length raise :class:`VectorFieldError`
        before any SQL is sent.
    :param null: Allow NULL values.
    :param default: Default bit string.
    :param description: Column comment.

    Usage::

        class Fingerprint(Model):
            bits = BitVectorField(dimensions=64)

            class Meta:
                indexes = [
                    HNSWIndex(fields=("bits",), dist_metric="bit_hamming_ops")
                ]
    """

    SQL_TYPE = "bit"
    indexable = True

    class _db_postgres:
        def __init__(self, field: BitVectorField) -> None:
            self.field = field

        @property
        def SQL_TYPE(self) -> str:
            return f"bit({self.field.dimensions})"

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
            raise ValueError("BitVectorField 'dimensions' must be >= 1")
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
        return self.model_field_name or "BitVectorField"

    @override
    def to_db_value(
        self, value: str | BitStringLike | None, instance: type[Model] | Model | None
    ) -> BitString | None:
        """Convert a Python bit string to the asyncpg ``bit`` representation.

        asyncpg's native ``bit`` codec accepts only a ``BitString`` (or
        bytes), so the validated string is wrapped with
        ``BitString.from_int``; a ``None`` passes through unchanged.

        :param value: The bit string (or a ``BitString``), or ``None``.
        :param instance: The model instance being saved (unused).
        :returns: An asyncpg ``BitString``, or ``None``.
        :raises VectorFieldError: If the value is not exactly ``dimensions``
            ``'0'``/``'1'`` characters.
        """
        if value is None:
            return None
        return to_bitstring(value, self.dimensions, self._field_label())

    @override
    def to_python_value(self, value: str | BitStringLike | None) -> str | None:
        """Convert a database value to a plain ``'0'``/``'1'`` string.

        asyncpg returns a ``BitString`` for ``bit`` columns; it is normalised
        to the plain string (leading zeros preserved). A ``str`` or ``None``
        passes through unchanged.

        :param value: Raw value from the driver, or ``None``.
        :returns: A ``'0'``/``'1'`` string, or ``None``.
        """
        if value is None:
            return None
        return _bits_from_value(value)

    @override
    def __repr__(self) -> str:
        return f"BitVectorField(dimensions={self.dimensions})"
