"""Live PostgreSQL tests for CharField's ``TEXT`` column DDL.

Proves the extended field generates a ``text`` column with no length modifier,
while Tortoise's control ``CharField`` still generates ``character varying``
with the declared max length — so a schema-generator regression that resolved
the type from ``field_type`` instead of ``SQL_TYPE`` would fail here. Also
proves the ``MaxLengthValidator`` still rejects an overlong value on a real
``save()``. The module skips when the PostgreSQL dev container is unreachable
(``tests/_pg_env.py``).
"""

from collections.abc import AsyncGenerator

import pytest
import tortoise_extended  # noqa: F401 — apply patches
from tortoise import Tortoise, fields, models
from tortoise.exceptions import ValidationError

from tortoise_extended.fields import CharField
from tests._pg_env import database_url, pg_skip_reason


DB_URL = database_url()

EXTENDED_TABLE = "char_field_live_extended"
CONTROL_TABLE = "char_field_live_control"
_TABLES = (EXTENDED_TABLE, CONTROL_TABLE)

MAX_LENGTH = 64

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# ---------------------------------------------------------------------------
# Test models
# ---------------------------------------------------------------------------


class ExtendedArticle(models.Model):
    """Extended TEXT-backed character column."""

    id = fields.IntField(primary_key=True)
    title = CharField(max_length=MAX_LENGTH)

    class Meta:
        table = EXTENDED_TABLE


class ControlArticle(models.Model):
    """Upstream Tortoise CharField control (VARCHAR(64))."""

    id = fields.IntField(primary_key=True)
    title = fields.CharField(max_length=MAX_LENGTH)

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


class TestCharFieldColumnType:
    """Extended field emits TEXT; Tortoise control emits character varying."""

    pytestmark = pytest.mark.usefixtures("_clean")

    async def test_information_schema_column_types(self) -> None:
        conn = Tortoise.get_connection("default")
        result = await conn.execute_query(
            "SELECT table_name, column_name, data_type, "
            "character_maximum_length "
            "FROM information_schema.columns "
            f"WHERE table_name IN ('{EXTENDED_TABLE}', '{CONTROL_TABLE}') "
            "AND column_name = 'title'"
        )
        columns = {
            (record["table_name"], record["column_name"]): record
            for record in result[1]
        }

        extended = columns[(EXTENDED_TABLE, "title")]
        assert extended["data_type"] == "text"
        assert extended["character_maximum_length"] is None

        control = columns[(CONTROL_TABLE, "title")]
        assert control["data_type"] == "character varying"
        assert control["character_maximum_length"] == MAX_LENGTH

    async def test_max_length_enforced_on_real_save(self) -> None:
        ok = ExtendedArticle(title="x" * MAX_LENGTH)
        await ok.save()
        loaded = await ExtendedArticle.get(id=ok.id)
        assert loaded.title == "x" * MAX_LENGTH

        overlong = ExtendedArticle(title="x" * (MAX_LENGTH + 1))
        with pytest.raises(ValidationError, match="Length of 'x"):
            await overlong.save()
        assert await ExtendedArticle.all().count() == 1
