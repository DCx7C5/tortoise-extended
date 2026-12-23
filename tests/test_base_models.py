"""Tests for the Tier-1 base-model family.

Covers ``Model`` (BigInt pk), ``TimestampMixin``,
``TimestampEndMixin``, and ``SoftDeleteModel``/``SoftDeleteQuerySet``
(auto-filtered soft delete).  Runs against the live PostgreSQL test database
(see ``docker-compose.dev.yml``) — this package is PostgreSQL-only.
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from tortoise import Tortoise
from tortoise import fields as tf
from tortoise.exceptions import DoesNotExist

import tortoise_extended
from tortoise_extended.fields import CharField
from tortoise_extended.fields.uuid import UUID7Field
from tortoise_extended.models import (
    CacheableModel,
    Edge,
    HierarchyModel,
    Model,
    Node,
    NodeMixin,
    SampleModel,
    SoftDeleteModel,
    SoftDeleteNode,
    TimeSeriesModel,
    TimestampEndMixin,
    TimestampMixin,
    UnifiedIdModel,
    UnifiedNode,
    UserModel,
)
from tests._pg_env import database_url, pg_skip_reason

# --- Test models ---------------------------------------------------------


class BaseThing(Model):
    name = CharField(max_length=64)

    class Meta:
        table = "base_things"
        verbose_name = "Base Thing"
        verbose_name_plural = "Base Things"


class TimestampedThing(Model, TimestampMixin):
    name = CharField(max_length=64)

    class Meta:
        table = "timestamped_things"
        verbose_name = "Timestamped Thing"
        verbose_name_plural = "Timestamped Things"


class SoftThing(SoftDeleteModel):
    """SoftDeleteModel narrows Model.all/filter/delete return types."""

    name = CharField(max_length=64)

    class Meta:
        table = "soft_things"
        verbose_name = "Soft Thing"
        verbose_name_plural = "Soft Things"


class EndedThing(Model, TimestampEndMixin):
    """Model using TimestampEndMixin (created_at + ended_at)."""

    name = CharField(max_length=64)

    class Meta:
        table = "ended_things"
        verbose_name = "Ended Thing"
        verbose_name_plural = "Ended Things"


class FullyStampedThing(SoftDeleteModel, TimestampMixin):
    """Model stacking SoftDeleteModel + Timestamp (field-only mixin after base).

    SoftDeleteModel narrows Model.all/filter/delete return types.
    """

    name = CharField(max_length=64)

    class Meta:
        table = "fully_stamped_things"
        verbose_name = "Fully Stamped Thing"
        verbose_name_plural = "Fully Stamped Things"


class SoftNode(SoftDeleteNode, Node):
    """Abstract probe: SoftDeleteNode first, Node later — Node's UUID7 pk wins."""

    class Meta:
        abstract = True


# --- Config — skip entire module if PG is not available --------------------

DB_URL = database_url()


_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# --- Fixtures -------------------------------------------------------------

_TABLES = (
    "base_things",
    "timestamped_things",
    "soft_things",
    "ended_things",
    "fully_stamped_things",
)


@pytest.fixture(scope="module", autouse=True)
async def _init_db() -> AsyncGenerator[None, None]:  # pyright: ignore[reportUnusedFunction]
    """Initialize Tortoise ORM against the live PostgreSQL test database."""
    _ = await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_base_models"]},
    )
    conn = Tortoise.get_connection("default")
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.generate_schemas()
    yield
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture(autouse=True)
async def _clean_tables() -> AsyncGenerator[None, None]:
    """Truncate every table before each test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} CASCADE")
    yield


# --- Tests -----------------------------------------------------------------


class TestBaseModel:
    """BigInt primary key behavior."""

    async def test_pk_is_bigint(self) -> None:
        pk_field = BaseThing._meta.fields_map["id"]
        assert isinstance(pk_field, tf.BigIntField)
        assert pk_field.pk  # Field.pk is the primary-key marker

    async def test_auto_increment(self) -> None:
        first = await BaseThing.create(name="a")
        second = await BaseThing.create(name="b")
        assert isinstance(first.pk, int)
        assert second.pk == first.pk + 1

    async def test_exports(self) -> None:
        from tortoise_extended.models import Model as ModelsModel

        assert ModelsModel is Model
        assert not hasattr(tortoise_extended, "Model")
        assert "Model" not in tortoise_extended.__all__


class TestTimestampMixin:
    """auto_now_add / auto_now timestamps."""

    async def test_created_and_updated_set_on_create(self) -> None:
        thing = await TimestampedThing.create(name="a")
        assert isinstance(thing.created_at, datetime)
        assert isinstance(thing.updated_at, datetime)
        assert thing.updated_at is not None
        # use_tz=True — timestamps are timezone-aware
        assert thing.created_at.tzinfo is not None
        assert thing.updated_at.tzinfo is not None

    async def test_updated_at_fires_on_full_save(self) -> None:
        """auto_now must fire on a full save (no update_fields)."""
        thing = await TimestampedThing.create(name="a")
        original_created = thing.created_at
        original_updated = thing.updated_at
        thing.name = "b"
        await thing.save()  # full save — auto_now fires
        await thing.refresh_from_db()
        assert thing.updated_at > original_updated
        assert thing.created_at == original_created

    async def test_updated_at_not_fired_on_partial_save(self) -> None:
        """Tortoise auto_now only fires when the field is in update_fields.

        A partial save with ``update_fields=[\"name\"]`` excludes
        ``updated_at``, so it must NOT be rewritten — documents the
        intentional Tortoise 1.1.7 behavior (differs from Django).
        """
        thing = await TimestampedThing.create(name="a")
        original_updated = thing.updated_at
        thing.name = "b"
        await thing.save(update_fields=["name"])
        await thing.refresh_from_db()
        assert thing.updated_at == original_updated


async def _seed() -> SoftThing:
    live = await SoftThing.create(name="live")
    dead = await SoftThing.create(name="dead")
    await dead.delete()
    assert dead.deleted_at is not None
    return live


class TestSoftDeleteModel:
    """Soft delete auto-filtering on every QuerySet entry point."""

    async def test_all_excludes_deleted(self) -> None:
        _ = await _seed()
        rows = await SoftThing.all()
        assert [r.name for r in rows] == ["live"]

    async def test_filter_excludes_deleted(self) -> None:
        _ = await _seed()
        assert await SoftThing.filter(name="dead").count() == 0
        assert await SoftThing.filter(name="live").count() == 1

    async def test_get_raises_for_deleted(self) -> None:
        dead = await SoftThing.create(name="dead")
        await dead.delete()
        with pytest.raises(DoesNotExist):
            _ = await SoftThing.get(name="dead")

    async def test_count_excludes_deleted(self) -> None:
        _ = await _seed()
        assert await SoftThing.all().count() == 1
        assert await SoftThing.filter().count() == 1

    async def test_exists_excludes_deleted(self) -> None:
        _ = await _seed()
        assert not await SoftThing.filter(name="dead").exists()
        assert await SoftThing.with_deleted().filter(name="dead").exists()

    async def test_with_deleted(self) -> None:
        _ = await _seed()
        rows = await SoftThing.with_deleted().order_by("name")
        assert [r.name for r in rows] == ["dead", "live"]

    async def test_only_deleted(self) -> None:
        _ = await _seed()
        rows = await SoftThing.only_deleted()
        assert [r.name for r in rows] == ["dead"]

    async def test_update_excludes_deleted(self) -> None:
        _ = await _seed()
        _ = await SoftThing.filter(name="dead").update(name="dead2")
        assert await SoftThing.with_deleted().filter(name="dead2").count() == 0
        assert await SoftThing.with_deleted().filter(name="dead").count() == 1

    async def test_instance_restore(self) -> None:
        dead = await SoftThing.create(name="dead")
        await dead.delete()
        await dead.restore()
        assert dead.deleted_at is None
        assert await SoftThing.filter(name="dead").count() == 1

    async def test_queryset_restore(self) -> None:
        _ = await SoftThing.create(name="a")
        _ = await SoftThing.create(name="b")
        for t in await SoftThing.with_deleted():
            await t.delete()
        restored = await SoftThing.only_deleted().restore()
        assert restored == 2
        assert await SoftThing.all().count() == 2

    async def test_hard_delete(self) -> None:
        _ = await _seed()
        deleted = await SoftThing.with_deleted().hard_delete()
        assert deleted == 2
        assert await SoftThing.with_deleted().count() == 0

    async def test_queryset_clone_keeps_mode(self) -> None:
        _ = await _seed()
        # Filtering after with_deleted() must not re-inject the live filter.
        rows = await SoftThing.with_deleted().filter(name="dead")
        assert [r.name for r in rows] == ["dead"]


# --- TimestampEndMixin tests -----------------------------------------------


class TestTimestampEndMixin:
    """created_at (auto) + ended_at (caller-managed) timestamps."""

    async def test_created_set_on_create(self) -> None:
        thing = await EndedThing.create(name="a")
        assert isinstance(thing.created_at, datetime)
        assert thing.created_at is not None

    async def test_ended_at_defaults_to_none(self) -> None:
        thing = await EndedThing.create(name="a")
        assert thing.ended_at is None

    async def test_ended_at_set_explicitly(self) -> None:
        thing = await EndedThing.create(name="a")
        now = datetime.now(UTC)
        thing.ended_at = now
        await thing.save(update_fields=["ended_at"])
        await thing.refresh_from_db()
        assert thing.ended_at is not None
        assert thing.ended_at == now

    async def test_ended_at_not_clobbered_by_later_save(self) -> None:
        """ended_at is caller-managed (NOT auto_now); it must survive saves."""
        thing = await EndedThing.create(name="a")
        now = datetime.now(UTC)
        thing.ended_at = now
        await thing.save(update_fields=["ended_at"])
        saved_end = thing.ended_at
        thing.name = "b"
        await thing.save()  # full save — must NOT clobber ended_at
        await thing.refresh_from_db()
        assert thing.ended_at == saved_end

    async def test_created_at_does_not_change_on_update(self) -> None:
        thing = await EndedThing.create(name="a")
        original_created = thing.created_at
        thing.name = "b"
        await thing.save(update_fields=["name"])
        await thing.refresh_from_db()
        assert thing.created_at == original_created

    async def test_created_at_survives_full_save(self) -> None:
        thing = await EndedThing.create(name="a")
        original_created = thing.created_at
        thing.name = "b"
        await thing.save()  # full save
        await thing.refresh_from_db()
        assert thing.created_at == original_created


# --- Mixin stacking tests --------------------------------------------------


class TestMixinStacking:
    """Model + SoftDelete + TimestampMixin (mixin-last) all compose correctly."""

    async def test_has_timestamp_fields(self) -> None:
        thing = await FullyStampedThing.create(name="a")
        assert isinstance(thing.created_at, datetime)
        assert isinstance(thing.updated_at, datetime)
        assert thing.created_at.tzinfo is not None
        assert thing.updated_at.tzinfo is not None

    async def test_has_soft_delete_field(self) -> None:
        thing = await FullyStampedThing.create(name="a")
        assert thing.deleted_at is None

    async def test_soft_delete_does_not_bump_updated_at(self) -> None:
        """Soft-delete uses save(update_fields=[\"deleted_at\"]) — auto_now is
        NOT in the list, so updated_at is not rewritten by a soft delete."""
        thing = await FullyStampedThing.create(name="a")
        orig_updated = thing.updated_at
        await thing.delete()  # soft delete
        await thing.refresh_from_db()
        assert thing.deleted_at is not None
        assert thing.updated_at == orig_updated

    async def test_soft_delete_filters(self) -> None:
        await FullyStampedThing.create(name="live")
        dead = await FullyStampedThing.create(name="dead")
        await dead.delete()
        rows = await FullyStampedThing.all()
        assert [r.name for r in rows] == ["live"]

    async def test_with_deleted_includes_all(self) -> None:
        await FullyStampedThing.create(name="live")
        dead = await FullyStampedThing.create(name="dead")
        await dead.delete()
        rows = await FullyStampedThing.with_deleted().order_by("name")
        assert [r.name for r in rows] == ["dead", "live"]

    async def test_pk_is_bigint(self) -> None:
        _ = await FullyStampedThing.create(name="a")
        pk_field = FullyStampedThing._meta.fields_map["id"]
        assert isinstance(pk_field, tf.BigIntField)


class TestTaxonomy:
    """Model-primitive taxonomy: root Model, BigInt storage bases, graph overrides."""

    def test_root_model_is_abstract_with_bigint_pk(self) -> None:
        assert Model.Meta.abstract is True
        pk_field = Model._meta.fields_map["id"]
        assert isinstance(pk_field, tf.BigIntField)
        assert pk_field.pk is True
        assert Model._meta.pk_attr == "id"

    @pytest.mark.parametrize(
        "base",
        [
            SoftDeleteModel,
            CacheableModel,
            HierarchyModel,
            UserModel,
            UnifiedIdModel,
            SampleModel,
            TimeSeriesModel,
            UnifiedNode,
        ],
    )
    def test_storage_bases_have_bigint_pk(self, base: type) -> None:
        pk_field = base._meta.fields_map["id"]
        assert isinstance(pk_field, tf.BigIntField)
        assert pk_field.pk is True
        assert base._meta.pk_attr == "id"

    def test_soft_delete_node_chain(self) -> None:
        assert issubclass(SoftDeleteNode, SoftDeleteModel)
        assert issubclass(SoftDeleteNode, NodeMixin)
        assert isinstance(SoftDeleteNode._meta.fields_map["id"], tf.BigIntField)

    def test_soft_node_stacks_node_uuid7_after_soft_delete_node(self) -> None:
        assert issubclass(SoftNode, SoftDeleteNode)
        assert issubclass(SoftNode, Node)
        assert isinstance(SoftNode._meta.fields_map["id"], UUID7Field)
        assert isinstance(SoftNode._meta.fields_map["parent_id"], tf.UUIDField)

    def test_unified_node_bigint_pk_and_uuid7_uid(self) -> None:
        assert issubclass(UnifiedNode, UnifiedIdModel)
        assert isinstance(UnifiedNode._meta.fields_map["id"], tf.BigIntField)
        assert isinstance(UnifiedNode._meta.fields_map["uid"], UUID7Field)

    def test_node_overrides_model_id_with_uuid7(self) -> None:
        assert issubclass(Node, Model)
        assert isinstance(Node._meta.fields_map["id"], UUID7Field)
        assert isinstance(Node._meta.fields_map["parent_id"], tf.UUIDField)

    def test_edge_overrides_model_id_with_uuid4(self) -> None:
        assert issubclass(Edge, Model)
        id_field = Edge._meta.fields_map["id"]
        assert isinstance(id_field, tf.UUIDField)
        assert id_field.pk is True
        assert id_field.default is uuid4
        assert isinstance(Edge._meta.fields_map["source_id"], tf.UUIDField)
        assert isinstance(Edge._meta.fields_map["target_id"], tf.UUIDField)

    @pytest.mark.parametrize(
        "base",
        [
            SoftDeleteModel,
            CacheableModel,
            HierarchyModel,
            UserModel,
            UnifiedIdModel,
            SampleModel,
            TimeSeriesModel,
            UnifiedNode,
            SoftDeleteNode,
            Node,
            Edge,
        ],
    )
    def test_all_bases_are_model_subclasses(self, base: type) -> None:
        assert issubclass(base, Model)
