"""Tests for :class:`tortoise_extended.models.TenantMixin` and its explicit
``for_tenant()`` helper.

``TenantMixin`` is a plain field-only mixin: it declares no columns, overrides
no ``save()``/``delete()`` and installs no implicit tenant filter.  A concrete
model declares its own tenant key column and names it in ``tenant_key``; the
classmethod returns the normal lazy queryset filtered on that key and refuses
an unset/unknown key, a blank tenant or a non-string tenant with
:class:`FieldDefinitionError`.

Pure contract checks run without a database; the persistence cases run against
the live PostgreSQL test database resolved through :mod:`tests._pg_env` (see
``docker-compose.dev.yml``, override with ``TORTOISE_TEST_DB``).

Run with: uv run pytest tests/test_tenant_mixin.py -q
"""

from collections.abc import AsyncGenerator
from typing import cast

import pytest
from tortoise import Tortoise, fields
from tortoise.queryset import QuerySet

import tortoise_extended  # apply patches
import tortoise_extended.models as models_pkg
from tortoise_extended.exceptions import FieldDefinitionError
from tortoise_extended.models import Model, TenantMixin
from tests._pg_env import database_url, pg_skip_reason

# --- Test models -----------------------------------------------------------

TABLE = "tenant_notes"
UNCONFIGURED_TABLE = "tenant_notes_unconfigured"
BAD_KEY_TABLE = "tenant_notes_bad_key"

_TABLES = (TABLE, UNCONFIGURED_TABLE, BAD_KEY_TABLE)


class Note(Model, TenantMixin):
    """Concrete tenant-scoped model: field-only mixin after the identity base."""

    tenant_key = "tenant_id"
    tenant_id = fields.CharField(max_length=64)
    body = fields.CharField(max_length=128)

    class Meta:
        table = TABLE


class UnconfiguredNote(Model, TenantMixin):
    """A model that never set ``tenant_key`` — inherits the ``None`` default."""

    body = fields.CharField(max_length=128)

    class Meta:
        table = UNCONFIGURED_TABLE


class BadKeyNote(Model, TenantMixin):
    """A model whose ``tenant_key`` names no declared field."""

    tenant_key = "missing_column"
    tenant_id = fields.CharField(max_length=64)

    class Meta:
        table = BAD_KEY_TABLE


# --- Live PostgreSQL harness -----------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()

#: Skip the database-backed class (not the pure contract checks) without Docker.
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
        modules={"models": ["tests.test_tenant_mixin"]},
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


class TestTenantMixinContract:
    """The mixin is plain and field-only; ``for_tenant`` validates explicitly."""

    def test_tenant_key_defaults_to_none(self) -> None:
        """The mixin attribute starts as ``None`` (not configured)."""
        assert TenantMixin.tenant_key is None
        assert UnconfiguredNote.tenant_key is None

    def test_mixin_is_plain_field_only_class(self) -> None:
        """No Model base, no ``_meta``, no field and no save/delete/filter override."""
        assert TenantMixin.__mro__ == (TenantMixin, object)
        assert not hasattr(TenantMixin, "_meta")
        assert "save" not in TenantMixin.__dict__
        assert "delete" not in TenantMixin.__dict__
        assert "filter" not in TenantMixin.__dict__
        assert "tenant_key" not in Note._meta.fields_map

    def test_composes_after_identity_base(self) -> None:
        """``class Note(Model, TenantMixin)`` keeps the base pk/save/delete."""
        assert issubclass(Note, Model)
        assert issubclass(Note, TenantMixin)
        assert Note.save is Model.save
        assert Note.delete is Model.delete
        assert set(Note._meta.fields_map) == {"id", "tenant_id", "body"}

    def test_exported_from_models_only(self) -> None:
        """``TenantMixin`` lives in ``tortoise_extended.models``, never the root."""
        assert models_pkg.TenantMixin is TenantMixin
        assert "TenantMixin" in models_pkg.__all__
        assert not hasattr(tortoise_extended, "TenantMixin")
        assert "TenantMixin" not in getattr(tortoise_extended, "__all__", [])

    def test_unset_tenant_key_raises_naming_class(self) -> None:
        """``tenant_key=None`` refuses instead of filtering on a ``None`` key."""
        with pytest.raises(FieldDefinitionError) as excinfo:
            UnconfiguredNote.for_tenant("acme")

        message = str(excinfo.value)
        assert "UnconfiguredNote" in message
        assert "tenant_key" in message

    def test_unknown_tenant_key_raises_naming_key_and_class(self) -> None:
        """A key not in ``_meta.fields_map`` is refused with the available names."""
        with pytest.raises(FieldDefinitionError) as excinfo:
            BadKeyNote.for_tenant("acme")

        message = str(excinfo.value)
        assert "BadKeyNote" in message
        assert "missing_column" in message
        assert "tenant_id" in message

    @pytest.mark.parametrize(
        "tenant",
        ["", "   ", "\t\n", None, 123, ["acme"]],
        ids=["empty", "spaces", "whitespace", "none", "int", "list"],
    )
    def test_invalid_tenant_value_raises(self, tenant: object) -> None:
        """Blank and non-string tenants are refused, not passed to ``filter()``."""
        with pytest.raises(FieldDefinitionError) as excinfo:
            Note.for_tenant(cast(str, tenant))

        assert "Note" in str(excinfo.value)


# --- Live PostgreSQL persistence -------------------------------------------


class TestTenantMixinLive:
    """``for_tenant()`` filters against real PostgreSQL rows."""

    pytestmark = _requires_pg

    def test_for_tenant_returns_lazy_queryset_on_declared_key(self) -> None:
        """The result is a lazy ``QuerySet`` whose WHERE clause binds the tenant."""
        qs = Note.for_tenant("acme")

        assert isinstance(qs, QuerySet)
        sql = qs.sql()
        assert '"tenant_id"=$1' in sql
        assert "acme" not in sql

    @pytest.mark.asyncio
    async def test_for_tenant_returns_only_matching_rows(self) -> None:
        """Rows of other tenants never appear in the scoped queryset."""
        await Note.create(tenant_id="acme", body="a1")
        await Note.create(tenant_id="acme", body="a2")
        await Note.create(tenant_id="globex", body="g1")

        rows = await Note.for_tenant("acme").all()

        assert {row.body for row in rows} == {"a1", "a2"}
        assert await Note.all().count() == 3

    @pytest.mark.asyncio
    async def test_for_tenant_does_not_strip_tenant_value(self) -> None:
        """The tenant is compared for equality as given, never trimmed."""
        await Note.create(tenant_id="acme", body="plain")
        await Note.create(tenant_id=" acme ", body="spaced")

        spaced = await Note.for_tenant(" acme ").all()
        plain = await Note.for_tenant("acme").all()

        assert [row.body for row in spaced] == ["spaced"]
        assert [row.body for row in plain] == ["plain"]

    @pytest.mark.asyncio
    async def test_for_tenant_queryset_is_lazy_and_chainable(self) -> None:
        """Nothing runs until awaited; rows inserted after the call are matched."""
        await Note.create(tenant_id="acme", body="first")

        qs = Note.for_tenant("acme")
        await Note.create(tenant_id="acme", body="late")

        rows = await qs.all()

        assert {row.body for row in rows} == {"first", "late"}
        assert await Note.for_tenant("acme").filter(body="late").count() == 1
