"""Tests for :class:`TemporalMemoryMixin` and :func:`supersede`.

The mixin is a plain, field-only bi-temporal column set (``valid_from``,
``valid_to``, ``recorded_at``); ``supersede`` retires a row by stamping
``valid_to``/``recorded_at`` with a targeted ``update_fields`` save — never a
hard ``DELETE`` — and composes with soft delete.

Pure contract checks run without a database; the persistence cases run against
the live PostgreSQL test database resolved through :mod:`tests._pg_env` (see
``docker-compose.dev.yml``, override with ``TORTOISE_TEST_DB``).

Run with: uv run pytest tests/test_temporal_mixin.py -q
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta, timezone

import pytest
from tortoise import Tortoise, fields
from tortoise.transactions import in_transaction

import tortoise_extended  # noqa: F401 — apply patches
from tortoise_extended.models import (
    Model,
    SoftDeleteModel,
    TemporalMemoryMixin,
    supersede,
)
from tests._pg_env import database_url, pg_skip_reason

# --- Test models -----------------------------------------------------------

TABLE = "temporal_memory_facts"
SOFT_TABLE = "temporal_memory_soft_facts"
PLAIN_TABLE = "temporal_memory_plain_facts"
HALF_TABLE = "temporal_memory_half_facts"

_TABLES = (TABLE, SOFT_TABLE, PLAIN_TABLE, HALF_TABLE)


class Fact(Model, TemporalMemoryMixin):
    """Field-only mixin after the identity base — the documented order."""

    body = fields.CharField(max_length=128)

    class Meta:
        table = TABLE


class SoftFact(SoftDeleteModel, TemporalMemoryMixin):
    """Bi-temporal columns composed with soft delete."""

    body = fields.CharField(max_length=128)

    class Meta:
        table = SOFT_TABLE


class PlainFact(Model):
    """No temporal columns at all — ``supersede`` must refuse it."""

    body = fields.CharField(max_length=128)

    class Meta:
        table = PLAIN_TABLE


class HalfTemporalFact(Model):
    """Only half of the pair declared — names the missing ``recorded_at``."""

    body = fields.CharField(max_length=128)
    valid_to = fields.DatetimeField(null=True, default=None, use_tz=True)

    class Meta:
        table = HALF_TABLE


# --- Live PostgreSQL harness -----------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()

#: Skip the database-backed classes (not the pure contract checks) without Docker.
_requires_pg = [
    pytest.mark.skipif(
        _PG_SKIP_REASON is not None,
        reason=_PG_SKIP_REASON or "",
    ),
    pytest.mark.usefixtures("_clean_rows"),
]


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise ORM for the module and own its schema."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_temporal_mixin"]},
    )
    conn = Tortoise.get_connection("default")
    # DROP before CREATE: generate_schemas() is IF NOT EXISTS, so a stale table
    # left behind by an aborted run would be silently reused.
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.generate_schemas()
    yield
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean_rows(_db: None) -> AsyncGenerator[None]:
    """Start every database test from empty tables with fresh identities."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY")
    yield


# --- Pure contract checks (no database) ------------------------------------


class TestTemporalMemoryMixinContract:
    """The mixin is field-only and ``supersede`` validates its inputs first."""

    def test_mixin_is_plain_field_only_class(self) -> None:
        """No Model base, no ``_meta``, no save/delete override."""
        assert TemporalMemoryMixin.__mro__ == (TemporalMemoryMixin, object)
        assert not hasattr(TemporalMemoryMixin, "_meta")
        assert "save" not in TemporalMemoryMixin.__dict__
        assert "delete" not in TemporalMemoryMixin.__dict__

    def test_composes_after_identity_base(self) -> None:
        """``Fact(Model, TemporalMemoryMixin)`` keeps the base pk/save/delete."""
        assert issubclass(Fact, Model)
        assert issubclass(Fact, TemporalMemoryMixin)
        assert Fact.__mro__.index(Model) < Fact.__mro__.index(TemporalMemoryMixin)
        assert isinstance(Fact._meta.fields_map["id"], fields.BigIntField)
        assert Fact.save is Model.save
        assert Fact.delete is Model.delete

    @pytest.mark.parametrize("name", ["valid_from", "valid_to", "recorded_at"])
    def test_columns_are_datetime_fields(self, name: str) -> None:
        field = Fact._meta.fields_map[name]
        assert isinstance(field, fields.DatetimeField)
        assert field.auto_now is False

    def test_valid_to_is_nullable_and_defaults_to_none(self) -> None:
        field = Fact._meta.fields_map["valid_to"]
        assert field.null is True
        assert field.default is None
        assert field.auto_now_add is False

    @pytest.mark.parametrize("name", ["valid_from", "recorded_at"])
    def test_valid_from_and_recorded_at_are_non_null_auto_now_add(
        self, name: str
    ) -> None:
        field = Fact._meta.fields_map[name]
        assert field.null is False
        assert field.auto_now_add is True

    async def test_supersede_rejects_non_mixin_model(self) -> None:
        """A model without the temporal fields raises TypeError naming both."""
        plain = PlainFact(body="no temporal columns")
        with pytest.raises(TypeError, match=r"has no valid_to, recorded_at field"):
            await supersede(plain)

    async def test_supersede_names_only_the_missing_field(self) -> None:
        """A half-declared model names the missing column, not the present one."""
        half = HalfTemporalFact(body="half temporal")
        with pytest.raises(TypeError, match=r"has no recorded_at field"):
            await supersede(half)

    async def test_supersede_rejects_naive_at_without_mutating(self) -> None:
        """A naive ``at`` raises ValueError instead of warning during save."""
        fact = Fact(body="naive timestamp")
        naive = datetime(2026, 1, 1, 12, 0, 0)

        with pytest.raises(ValueError, match="timezone-aware"):
            await supersede(fact, at=naive)

        assert fact.valid_to is None
        assert fact.recorded_at is None


# --- Live PostgreSQL persistence -------------------------------------------


class TestTemporalMemoryLive:
    """``supersede`` persists the retirement stamps against real PostgreSQL."""

    pytestmark = _requires_pg

    async def test_insert_stamps_valid_from_and_recorded_at(self) -> None:
        """Insert leaves ``valid_to`` NULL and fills both ``auto_now_add`` columns."""
        fact = await Fact.create(body="hello")

        row = await Fact.get(pk=fact.pk)
        assert row.valid_to is None
        assert row.valid_from is not None
        assert row.recorded_at is not None
        assert row.valid_from.tzinfo is not None
        assert row.recorded_at.tzinfo is not None
        assert row.valid_from <= row.recorded_at

    async def test_ddl_nullability_and_timestamp_types(self) -> None:
        """Only ``valid_to`` is nullable; all three columns are timestamptz."""
        columns = await Tortoise.get_connection("default").execute_query_dict(
            "SELECT column_name, data_type, is_nullable "
            "FROM information_schema.columns WHERE table_name = $1",
            [TABLE],
        )
        by_name = {column["column_name"]: column for column in columns}
        for name in ("valid_from", "valid_to", "recorded_at"):
            assert by_name[name]["data_type"] == "timestamp with time zone"
            assert by_name[name]["is_nullable"] == (
                "YES" if name == "valid_to" else "NO"
            )

    async def test_supersede_with_explicit_at_stamps_both_fields(self) -> None:
        """Both columns take the supplied ``at`` in memory and in the row."""
        fact = await Fact.create(body="retire me")
        stamp = datetime(2026, 3, 1, 12, 30, 45, 123456, tzinfo=UTC)

        returned = await supersede(fact, at=stamp)

        assert returned == stamp
        assert fact.valid_to == stamp
        assert fact.recorded_at == stamp
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == stamp
        assert row.recorded_at == stamp
        assert row.valid_from == fact.valid_from

    @pytest.mark.parametrize(
        "stamp",
        [
            pytest.param(
                datetime(
                    2026,
                    3,
                    1,
                    12,
                    0,
                    tzinfo=timezone(timedelta(hours=5, minutes=30)),
                ),
                id="plus0530",
            ),
            pytest.param(
                datetime(2026, 3, 1, 12, 0, tzinfo=timezone(timedelta(hours=-8))),
                id="minus0800",
            ),
        ],
    )
    async def test_supersede_accepts_aware_non_utc_at(self, stamp: datetime) -> None:
        """A non-UTC aware ``at`` is stored as the same instant."""
        fact = await Fact.create(body="offset")

        returned = await supersede(fact, at=stamp)

        assert returned == stamp
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == stamp
        assert row.recorded_at == stamp
        assert row.valid_to is not None
        assert row.valid_to.utcoffset() is not None

    async def test_supersede_without_at_defaults_to_current_utc(self) -> None:
        """The default stamp is timezone-aware now, persisted to both columns."""
        before = datetime.now(UTC)
        fact = await Fact.create(body="retire now")

        returned = await supersede(fact)

        after = datetime.now(UTC)
        assert returned.tzinfo == UTC
        assert before <= returned <= after
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == returned
        assert row.recorded_at == returned

    async def test_supersede_writes_only_validity_fields(self) -> None:
        """``update_fields`` keeps an unsaved edit to another column out of the DB."""
        fact = await Fact.create(body="original")
        fact.body = "unsaved-edit"
        stamp = datetime(2026, 3, 1, tzinfo=UTC)

        await supersede(fact, at=stamp)

        row = await Fact.get(pk=fact.pk)
        assert row.body == "original"
        assert row.valid_to == stamp

    async def test_supersede_leaves_the_row_present(self) -> None:
        """Retirement is an UPDATE, never a hard DELETE."""
        fact = await Fact.create(body="survives")

        await supersede(fact, at=datetime(2026, 3, 1, tzinfo=UTC))

        assert await Fact.filter(pk=fact.pk).exists()
        assert await Fact.all().count() == 1

    async def test_supersede_after_retirement_is_a_noop(self) -> None:
        """A second call returns the first ``valid_to`` and writes nothing."""
        fact = await Fact.create(body="once")
        first = datetime(2026, 1, 1, tzinfo=UTC)
        second = datetime(2026, 6, 1, tzinfo=UTC)
        assert await supersede(fact, at=first) == first

        returned = await supersede(fact, at=second)

        assert returned == first
        assert fact.valid_to == first
        assert fact.recorded_at == first
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == first
        assert row.recorded_at == first

    async def test_already_retired_noop_leaves_recorded_at_alone(self) -> None:
        """A retired row returns ``valid_to`` without restamping ``recorded_at``."""
        fact = await Fact.create(body="noop-recorded")
        stamp = datetime(2026, 1, 1, tzinfo=UTC)
        earlier = datetime(2025, 1, 1, tzinfo=UTC)
        fact.valid_to = stamp
        fact.recorded_at = earlier
        await fact.save(update_fields=["valid_to", "recorded_at"])

        returned = await supersede(fact, at=datetime(2026, 6, 1, tzinfo=UTC))

        assert returned == stamp
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == stamp
        assert row.recorded_at == earlier

    async def test_supersede_using_db_commits_with_transaction(self) -> None:
        """``using_db`` accepts a transaction handle and persists the stamps."""
        fact = await Fact.create(body="tx-commit")
        stamp = datetime(2026, 3, 1, tzinfo=UTC)

        async with in_transaction() as conn:
            returned = await supersede(fact, at=stamp, using_db=conn)

        assert returned == stamp
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == stamp
        assert row.recorded_at == stamp

    async def test_supersede_using_db_rolls_back_with_transaction(self) -> None:
        """A rollback on the caller's transaction discards the retirement."""
        fact = await Fact.create(body="tx-rollback")
        original_recorded = fact.recorded_at
        stamp = datetime(2026, 3, 1, tzinfo=UTC)

        with pytest.raises(RuntimeError, match="rollback"):
            async with in_transaction() as conn:
                await supersede(fact, at=stamp, using_db=conn)
                raise RuntimeError("rollback")

        row = await Fact.get(pk=fact.pk)
        assert row.valid_to is None
        assert row.recorded_at == original_recorded

    @pytest.mark.parametrize(
        "loaded_fields",
        [
            pytest.param(("id",), id="without-validity-fields"),
            pytest.param(("id", "recorded_at"), id="without-valid-to"),
        ],
    )
    async def test_partial_instance_without_valid_to_raises_value_error(
        self, loaded_fields: tuple[str, ...]
    ) -> None:
        """A partial load missing ``valid_to`` raises ValueError and writes nothing."""
        fact = await Fact.create(body="partial")

        partial = await Fact.all().only(*loaded_fields).get(pk=fact.pk)
        with pytest.raises(ValueError, match=r"valid_to is not loaded"):
            await supersede(partial, at=datetime(2026, 3, 1, tzinfo=UTC))

        row = await Fact.get(pk=fact.pk)
        assert row.valid_to is None
        assert row.recorded_at == fact.recorded_at

    async def test_partial_instance_with_validity_fields_can_be_superseded(
        self,
    ) -> None:
        """Loading ``valid_to``/``recorded_at`` explicitly allows the retirement."""
        fact = await Fact.create(body="partial ok")
        partial = await Fact.all().only("id", "valid_to", "recorded_at").get(pk=fact.pk)
        stamp = datetime(2026, 3, 1, tzinfo=UTC)

        returned = await supersede(partial, at=stamp)

        assert returned == stamp
        row = await Fact.get(pk=fact.pk)
        assert row.valid_to == stamp
        assert row.recorded_at == stamp


class TestTemporalSoftDeleteComposition:
    """``supersede`` never touches the soft-delete marker."""

    pytestmark = _requires_pg

    async def test_supersede_on_live_row_leaves_deleted_at_none(self) -> None:
        """Retiring a live soft-delete row does not soft-delete it."""
        fact = await SoftFact.create(body="live")
        stamp = datetime(2026, 3, 1, tzinfo=UTC)

        await supersede(fact, at=stamp)

        row = await SoftFact.get(pk=fact.pk)
        assert row.deleted_at is None
        assert row.valid_to == stamp
        assert row.recorded_at == stamp

    async def test_soft_deleted_row_can_be_retired_via_with_deleted(self) -> None:
        """A row loaded through ``with_deleted()`` is retired and stays deleted."""
        fact = await SoftFact.create(body="gone")
        await fact.delete()
        loaded = await SoftFact.with_deleted().get(pk=fact.pk)
        original_deleted_at = loaded.deleted_at
        stamp = datetime(2026, 3, 1, tzinfo=UTC)

        returned = await supersede(loaded, at=stamp)

        assert returned == stamp
        row = await SoftFact.with_deleted().get(pk=fact.pk)
        assert row.deleted_at == original_deleted_at
        assert row.valid_to == stamp
        assert row.recorded_at == stamp
        assert await SoftFact.all().filter(pk=fact.pk).count() == 0
