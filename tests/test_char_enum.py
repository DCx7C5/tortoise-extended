"""Unit tests for CharEnumField (TEXT-backed character enum field).

Covers SQL type resolution, automatic and explicit max_length/description,
validator ordering, enum round-trips, invalid values, and null handling.
No database connection required.
"""

from enum import Enum
from types import SimpleNamespace

import pytest
from tortoise.exceptions import ValidationError
from tortoise.validators import MaxLengthValidator

from tortoise_extended.fields.char_enum import CharEnumField, CharEnumFieldInstance


class Colour(Enum):
    RED = "red"
    YELLOW = "yellow"


# ---------------------------------------------------------------------------
# SQL type
# ---------------------------------------------------------------------------


class TestCharEnumFieldSQLType:
    """Verify CharEnumField resolves TEXT for PostgreSQL and every dialect."""

    def test_sql_type_property(self) -> None:
        """Instance SQL_TYPE should be TEXT, not VARCHAR."""
        field = CharEnumField(Colour)
        assert field.SQL_TYPE == "TEXT"

    def test_get_for_dialect_postgres(self) -> None:
        """get_for_dialect('postgres', 'SQL_TYPE') should resolve TEXT."""
        field = CharEnumField(Colour)
        assert field.get_for_dialect("postgres", "SQL_TYPE") == "TEXT"

    def test_get_for_dialect_all_dialects(self) -> None:
        """SQLite and Oracle must also see TEXT (no inherited NVARCHAR2)."""
        field = CharEnumField(Colour)
        assert field.get_for_dialect("sqlite", "SQL_TYPE") == "TEXT"
        assert field.get_for_dialect("oracle", "SQL_TYPE") == "TEXT"

    def test_get_db_field_type_postgres(self) -> None:
        """get_db_field_type() should return TEXT for the postgres dialect."""
        field = CharEnumField(Colour)
        field.model = SimpleNamespace(
            _meta=SimpleNamespace(
                db=SimpleNamespace(capabilities=SimpleNamespace(dialect="postgres"))
            )
        )
        assert field.get_db_field_type() == "TEXT"

    def test_db_field_types_reports_text(self) -> None:
        """The dialect override table should collapse to the TEXT default."""
        field = CharEnumField(Colour)
        assert field.get_db_field_types() == {"": "TEXT"}

    def test_field_type(self) -> None:
        """field_type should still be str, as upstream CharEnumField declares."""
        assert CharEnumFieldInstance.field_type is str


# ---------------------------------------------------------------------------
# factory
# ---------------------------------------------------------------------------


class TestCharEnumFieldFactory:
    """Verify the factory builds the extended instance class."""

    def test_factory_returns_extended_instance(self) -> None:
        field = CharEnumField(Colour)
        assert isinstance(field, CharEnumFieldInstance)


# ---------------------------------------------------------------------------
# max_length
# ---------------------------------------------------------------------------


class TestCharEnumFieldMaxLength:
    """Verify automatic and explicit max_length handling."""

    def test_auto_max_length_uses_longest_value(self) -> None:
        field = CharEnumField(Colour)
        assert field.max_length == len("yellow")

    def test_auto_max_length_stringifies_values(self) -> None:
        class Coded(Enum):
            ONE = 1
            TWELVE = 12
            HUNDRED = 100

        field = CharEnumField(Coded)
        assert field.max_length == len(str(100))

    def test_explicit_max_length_preserved(self) -> None:
        field = CharEnumField(Colour, max_length=40)
        assert field.max_length == 40

    def test_zero_max_length_triggers_detection(self) -> None:
        field = CharEnumField(Colour, max_length=0)
        assert field.max_length == 6

    def test_constraints_reflect_max_length(self) -> None:
        field = CharEnumField(Colour, max_length=15)
        assert field.constraints == {"max_length": 15}


# ---------------------------------------------------------------------------
# description
# ---------------------------------------------------------------------------


class TestCharEnumFieldDescription:
    """Verify automatic and explicit description handling."""

    def test_auto_description(self) -> None:
        field = CharEnumField(Colour)
        assert field.description == "RED: red\nYELLOW: yellow"

    def test_explicit_description(self) -> None:
        field = CharEnumField(Colour, description="Account role")
        assert field.description == "Account role"


# ---------------------------------------------------------------------------
# validators
# ---------------------------------------------------------------------------


class TestCharEnumFieldValidators:
    """Verify MaxLengthValidator is wired first and caller validators follow."""

    def test_max_length_validator_first(self) -> None:
        field = CharEnumField(Colour)
        validator = field.validators[0]
        assert isinstance(validator, MaxLengthValidator)
        assert validator.max_length == 6

    def test_user_validators_follow_builtin_without_mutating_input(self) -> None:
        def noop(value: object) -> None: ...

        caller_validators = [noop]
        field = CharEnumField(Colour, validators=caller_validators)
        assert isinstance(field.validators[0], MaxLengthValidator)
        assert field.validators[1] is noop
        assert caller_validators == [noop]

    def test_max_length_validator_rejects_overlong_enum(self) -> None:
        field = CharEnumField(Colour, max_length=3)
        with pytest.raises(ValidationError, match="Length of 'yellow'"):
            field.to_db_value(Colour.YELLOW, None)


# ---------------------------------------------------------------------------
# conversions
# ---------------------------------------------------------------------------


class TestCharEnumFieldConversions:
    """Verify values round-trip between Python Enum and TEXT strings."""

    def test_to_python_value_valid(self) -> None:
        field = CharEnumField(Colour)
        assert field.to_python_value("red") is Colour.RED

    def test_to_python_value_none(self) -> None:
        field = CharEnumField(Colour)
        assert field.to_python_value(None) is None

    def test_to_db_value_enum(self) -> None:
        field = CharEnumField(Colour)
        assert field.to_db_value(Colour.YELLOW, None) == "yellow"

    def test_to_db_value_accepts_valid_str(self) -> None:
        field = CharEnumField(Colour)
        assert field.to_db_value("red", None) == "red"

    def test_to_db_value_unknown_value_raises(self) -> None:
        field = CharEnumField(Colour)
        with pytest.raises(ValueError, match="not a valid Colour"):
            field.to_db_value("grey", None)

    def test_to_db_value_overlong_str_raises_validation_error(self) -> None:
        field = CharEnumField(Colour)
        with pytest.raises(ValidationError, match="Length of 'turquoise'"):
            field.to_db_value("turquoise", None)


# ---------------------------------------------------------------------------
# null handling
# ---------------------------------------------------------------------------


class TestCharEnumFieldNull:
    """Verify null parameter storage and runtime None handling."""

    def test_not_null_by_default(self) -> None:
        field = CharEnumField(Colour)
        assert field.null is False

    def test_null_allowed(self) -> None:
        field = CharEnumField(Colour, null=True)
        assert field.null is True

    def test_null_true_allows_none_round_trip(self) -> None:
        field = CharEnumField(Colour, null=True)
        assert field.to_db_value(None, None) is None
        assert field.to_python_value(None) is None

    def test_null_false_rejects_none(self) -> None:
        field = CharEnumField(Colour)
        with pytest.raises(ValidationError):
            field.to_db_value(None, None)


# ---------------------------------------------------------------------------
# constructor kwargs passthrough
# ---------------------------------------------------------------------------


class TestCharEnumFieldKwargs:
    """Verify kwargs are forwarded to the base Field."""

    def test_unique(self) -> None:
        field = CharEnumField(Colour, unique=True)
        assert field.unique is True

    def test_db_index(self) -> None:
        field = CharEnumField(Colour, db_index=True)
        assert field.index is True

    def test_default(self) -> None:
        field = CharEnumField(Colour, default=Colour.RED)
        assert field.default is Colour.RED

    def test_blank_accepted(self) -> None:
        """Tortoise 1.1.9 ignores blank; the field must still build."""
        field = CharEnumField(Colour, blank=True)
        assert isinstance(field, CharEnumFieldInstance)
