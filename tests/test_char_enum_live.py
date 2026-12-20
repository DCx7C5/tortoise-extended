"""Live PostgreSQL tests for CharEnumField's ``TEXT`` column type.

Proves the extended field creates a ``text`` column with no length modifier,
while Tortoise's control ``CharEnumField`` still creates ``character varying``
with the auto-detected max length. The module skips when the PostgreSQL dev
container is unreachable (``tests/_pg_env.py``).
"""

from collections.abc import AsyncGenerator
from enum import Enum

import pytest
import tortoise_extended  # noqa: F401 — apply patches
from tortoise import Tortoise, fields, models

from tortoise_extended.fields import CharEnumField
from tests._pg_env import database_url, pg_skip_reason


class DeploymentState(Enum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    DECOMMISSIONED = "decommissioned"


DB_URL = database_url()

EXTENDED_TABLE = "char_enum_extended"
CONTROL_TABLE = "char_enum_control"
_TABLES = (EXTENDED_TABLE, CONTROL_TABLE)

MAX_LENGTH = len(DeploymentState.DECOMMISSIONED.value)

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# ---------------------------------------------------------------------------
# Test models
# ---------------------------------------------------------------------------


class ExtendedDeployment(models.Model):
    """Extended TEXT-backed enum column."""

    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=64)
    state = CharEnumField(DeploymentState)

    class Meta:
        table = EXTENDED_TABLE


class ControlDeployment(models.Model):
    """Upstream Tortoise CharEnumField control (VARCHAR)."""

    id = fields.IntField(primary_key=True)
    name = fields.CharField(max_length=64)
    state = fields.CharEnumField(DeploymentState)

    class Meta:
        table = CONTROL_TABLE


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise, own the probe tables, and drop them afterwards."""
    await Tortoise.init(db_url=DB_URL, modules={"models": [__name__]})
    conn = Tortoise.get_connection("default")
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.generate_schemas()
    yield
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean(_db: None) -> AsyncGenerator[None]:
    """Start every test from empty tables."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY")
    yield


# ---------------------------------------------------------------------------
# Live column type
# ---------------------------------------------------------------------------


class TestCharEnumColumnType:
    """Extended field emits TEXT; Tortoise control emits character varying."""

    pytestmark = pytest.mark.usefixtures("_clean")

    async def test_information_schema_column_types(self) -> None:
        conn = Tortoise.get_connection("default")
        result = await conn.execute_query(
            "SELECT table_name, column_name, data_type, "
            "character_maximum_length "
            "FROM information_schema.columns "
            f"WHERE table_name IN ('{EXTENDED_TABLE}', '{CONTROL_TABLE}') "
            "AND column_name = 'state'"
        )
        columns = {
            (record["table_name"], record["column_name"]): record
            for record in result[1]
        }

        extended = columns[(EXTENDED_TABLE, "state")]
        assert extended["data_type"] == "text"
        assert extended["character_maximum_length"] is None

        control = columns[(CONTROL_TABLE, "state")]
        assert control["data_type"] == "character varying"
        assert control["character_maximum_length"] == MAX_LENGTH

    async def test_get_db_field_type_reports_text(self) -> None:
        field = ExtendedDeployment._meta.fields_map["state"]
        assert field.get_db_field_type() == "TEXT"

    async def test_round_trip(self) -> None:
        created = await ExtendedDeployment.create(
            name="atlas", state=DeploymentState.SUSPENDED
        )
        loaded = await ExtendedDeployment.get(id=created.id)
        assert loaded.state is DeploymentState.SUSPENDED
