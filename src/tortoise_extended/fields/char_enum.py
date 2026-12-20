"""PostgreSQL-optimized character enum field using ``TEXT`` instead of ``VARCHAR``.

In PostgreSQL, ``TEXT`` and ``VARCHAR(n)`` have identical storage and
performance. The only difference is that ``VARCHAR(n)`` enforces a max
length at the database level — a constraint that TimescaleDB's
``create_hypertable()`` warns about with ``HINT: Use datatype TEXT instead.``
(PostgreSQL itself does not warn; the check runs at hypertable creation).

This ``CharEnumField`` maps the enum column to ``TEXT`` while keeping
Tortoise's ``MaxLengthValidator`` for Python-side safety. Application-layer
validation remains the primary guard; the DB-level ``VARCHAR(n)`` check is
redundant when the ORM already validates.

Usage::

    from enum import Enum

    from tortoise import models
    from tortoise_extended.fields import CharEnumField

    class Role(Enum):
        ADMIN = "admin"
        USER = "user"

    class Account(models.Model):
        role = CharEnumField(Role)

        class Meta:
            table = "accounts"

.. note::
    ``max_length`` defaults to the longest ``str(value)`` in the enum. It is
    still enforced in Python by ``MaxLengthValidator`` and is **not** emitted
    as a SQL type constraint (the column is ``TEXT``, not ``VARCHAR(n)``).

    It cannot change a column that already exists:
    ``generate_schemas(safe=True)`` is ``CREATE TABLE IF NOT EXISTS`` and never
    alters, so a pre-existing ``VARCHAR(n)`` column keeps the warning until it
    is widened with ``ALTER TABLE <table> ALTER COLUMN <column> TYPE text;``.
"""

from collections.abc import Callable
from enum import Enum
from typing import Literal, Unpack, override, overload

from tortoise.fields.base import Field
from tortoise.fields.data import CharEnumFieldInstance as TortoiseCharEnumFieldInstance
from tortoise.validators import Validator

from tortoise_extended._types import FieldDefaultValue, FieldInitKwargs


class CharEnumFieldInstance(TortoiseCharEnumFieldInstance):
    """Character enum field backed by PostgreSQL ``TEXT`` instead of ``VARCHAR(N)``.

    Drop-in replacement for ``tortoise.fields.CharEnumField``. The enum member
    is stored as its string value in a ``TEXT`` column on every backend; the
    Python-side ``MaxLengthValidator`` still enforces ``max_length`` so values
    remain bounded in application code. This eliminates TimescaleDB's
    hypertable ``character varying`` warning for columns created through this
    field and removes future migration risk when enum values change length.

    It cannot change a column that already exists:
    ``generate_schemas(safe=True)`` is ``CREATE TABLE IF NOT EXISTS`` and never
    alters, so a pre-existing ``VARCHAR(n)`` column keeps the warning until it
    is widened with ``ALTER TABLE <table> ALTER COLUMN <column> TYPE text;``.

    Supports ``unique=True``, ``db_index=True``, and ``primary_key=True``.

    :param enum_type: The enum class stored as its string values.
    :param description: Column comment; auto-generated from the enum members
        when omitted.
    :param max_length: Maximum character count (enforced in Python, not SQL);
        auto-detected from the longest ``str(member.value)`` when ``0``.
    :param null: Allow NULL values.
    :param default: Default value or callable.
    :param validators: Extra validators applied after the built-in
        ``MaxLengthValidator``.
    """

    @property
    @override
    def SQL_TYPE(self) -> str:
        """PostgreSQL column type — ``TEXT``, not ``VARCHAR(N)``."""
        return "TEXT"

    class _db_oracle:
        """Oracle override: ``TEXT`` rather than upstream ``NVARCHAR2(N)``."""

        SQL_TYPE = "TEXT"

    def __init__(
        self,
        enum_type: type[Enum],
        description: str | None = None,
        max_length: int = 0,
        *,
        null: bool = False,
        default: FieldDefaultValue = None,
        validators: list[Validator | Callable[..., None]] | None = None,
        **kwargs: Unpack[FieldInitKwargs],
    ) -> None:
        super().__init__(
            enum_type,
            description,
            max_length,
            null=null,
            default=default,
            **kwargs,
        )
        # Upstream CharField.__init__ appends its MaxLengthValidator after
        # Field.__init__ initialises the list. Passing no validators above
        # keeps that list private to this field, then caller validators are
        # merged after the built-in one — matching CharField in fields/char.py.
        self.validators.extend(list(validators or []))


@overload
def CharEnumField[CharEnumType: Enum](
    enum_type: type[CharEnumType],
    description: str | None = None,
    max_length: int = 0,
    *,
    null: Literal[False] = False,
    default: FieldDefaultValue = None,
    validators: list[Validator | Callable[..., None]] | None = None,
    **kwargs: Unpack[FieldInitKwargs],
) -> Field[CharEnumType]: ...


@overload
def CharEnumField[CharEnumType: Enum](
    enum_type: type[CharEnumType],
    description: str | None = None,
    max_length: int = 0,
    *,
    null: Literal[True],
    default: FieldDefaultValue = None,
    validators: list[Validator | Callable[..., None]] | None = None,
    **kwargs: Unpack[FieldInitKwargs],
) -> Field[CharEnumType | None]: ...


def CharEnumField[CharEnumType: Enum](
    enum_type: type[CharEnumType],
    description: str | None = None,
    max_length: int = 0,
    *,
    null: bool = False,
    default: FieldDefaultValue = None,
    validators: list[Validator | Callable[..., None]] | None = None,
    **kwargs: Unpack[FieldInitKwargs],
) -> Field[CharEnumType] | Field[CharEnumType | None]:
    """Create a ``TEXT``-backed character enum field.

    :param enum_type: The enum class stored as its string values.
    :param description: Column comment; auto-generated when omitted.
    :param max_length: Maximum character count; auto-detected when ``0``.
    :param null: Allow NULL values.
    :param default: Default value or callable.
    :param validators: Extra validators merged after the built-in
        ``MaxLengthValidator``.
    :returns: A ``CharEnumFieldInstance`` typed as ``Field[CharEnumType]`` (or
        ``Field[CharEnumType | None]`` when ``null=True``).
    """
    return CharEnumFieldInstance(
        enum_type,
        description,
        max_length,
        null=null,
        default=default,
        validators=validators,
        **kwargs,
    )
