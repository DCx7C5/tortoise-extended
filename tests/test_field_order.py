"""Field-order contract for ``tortoise_extended.models.Model`` subclasses.

Pure metadata unit tests — no database connection or ``Tortoise.init()``:
every model below is inspected through ``_meta.fields_map``,
``_meta.fields_db_projection``, ``_meta.fields_db_projection_reverse`` and
the derived tuples only.

Pinned order for every subclass of the extended :class:`Model` (abstract and
concrete, shipped bases included):

1. the primary key (``_meta.pk_attr``) first, when present;
2. the class's own declared fields in class-body order;
3. inherited groups in declared base order — a model base contributes its
   ``_meta.fields_map`` order, a plain mixin contributes Tortoise's collection
   order (reverse-MRO ancestor fields, then the mixin's own fields);
4. duplicates keep their first position; remaining fields are appended.

Plain ``tortoise.models.Model`` subclasses keep Tortoise's default order.
"""

from typing import cast

import pytest
from tortoise import fields
from tortoise.models import Model as TortoiseModel

from tortoise_extended.models import (
    Edge,
    Model,
    Node,
    SoftDeleteModel,
    SoftDeleteNode,
    TimestampEndMixin,
    TimestampMixin,
    UnifiedIdModel,
    UnifiedNode,
    UserModel,
)
from tortoise_extended.models import base as _models_base

_EXTENDED_METACLASS: type[type] = cast(type[type], getattr(_models_base, "_ModelMeta"))

# --- Test models ---------------------------------------------------------


class TimestampedAccount(Model, TimestampMixin):
    name = fields.CharField(max_length=64)
    age = fields.IntField(default=0)

    class Meta:
        table = "test_field_order_account"


class MultiTimestamp(Model, TimestampMixin, TimestampEndMixin):
    name = fields.CharField(max_length=64)

    class Meta:
        table = "test_field_order_multi_timestamp"


class ReversedBase(TimestampMixin, Model):
    name = fields.CharField(max_length=64)

    class Meta:
        table = "test_field_order_reversed_base"


class AbstractIntermediate(Model):
    a = fields.IntField(default=0)

    class Meta:
        abstract = True


class ChildOfAbstract(AbstractIntermediate, TimestampMixin):
    b = fields.IntField(default=0)

    class Meta:
        table = "test_field_order_child_of_abstract"


class OverriddenTimestamp(Model, TimestampMixin):
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "test_field_order_overridden_timestamp"


class PlainTortoiseSubclass(TortoiseModel, TimestampMixin):
    name = fields.CharField(max_length=64)

    class Meta:
        table = "test_field_order_plain_tortoise"


class IdentityParent(Model):
    parent_label = fields.CharField(max_length=32)

    class Meta:
        table = "test_field_order_identity_parent"


class SourceFieldMixin:
    title = fields.CharField(max_length=64, source_field="custom_col")
    note = fields.CharField(max_length=64, source_field="custom_note")


class SourceFieldModel(Model, SourceFieldMixin):
    count = fields.IntField(default=0, source_field="custom_count")

    class Meta:
        table = "test_field_order_source_field"


class ConcreteCat(Node):
    code = fields.CharField(max_length=8)

    class Meta:
        table = "test_field_order_cat"
        indexes = (("namespace", "depth"),)


class DerivedColumnsMixin:
    score = fields.IntField(db_default=1, source_field="score_col")


class DerivedColumnsModel(Model, DerivedColumnsMixin):
    computed = fields.IntField(generated=True, source_field="computed_col")
    count = fields.IntField(db_default=0, source_field="count_col")
    plain = fields.IntField(default=0)

    class Meta:
        table = "test_field_order_derived_columns"


# --- Expected orders -----------------------------------------------------


DECLARED_ORDERS: list[tuple[type[Model], list[str]]] = [
    (
        TimestampedAccount,
        ["id", "name", "age", "created_at", "updated_at"],
    ),
    (
        MultiTimestamp,
        ["id", "name", "created_at", "updated_at", "ended_at"],
    ),
    (
        ReversedBase,
        ["id", "name", "created_at", "updated_at"],
    ),
    (
        ChildOfAbstract,
        ["id", "b", "a", "created_at", "updated_at"],
    ),
    (
        OverriddenTimestamp,
        ["id", "created_at", "updated_at"],
    ),
    (
        SourceFieldModel,
        ["id", "count", "title", "note"],
    ),
    (
        ConcreteCat,
        [
            "id",
            "code",
            "parent_id",
            "name",
            "depth",
            "is_root",
            "child_count",
            "namespace",
            "metadata_json",
            "created_at",
            "updated_at",
        ],
    ),
]

SHIPPED_BASE_ORDERS: list[tuple[type[Model], list[str]]] = [
    (
        Node,
        [
            "id",
            "parent_id",
            "name",
            "depth",
            "is_root",
            "child_count",
            "namespace",
            "metadata_json",
            "created_at",
            "updated_at",
        ],
    ),
    (
        Edge,
        [
            "id",
            "source_id",
            "target_id",
            "edge_type",
            "weight",
            "properties",
            "namespace",
            "is_bidirectional",
            "created_at",
            "updated_at",
        ],
    ),
    (
        UnifiedNode,
        [
            "id",
            "parent_id",
            "depth",
            "is_root",
            "child_count",
            "namespace",
            "metadata_json",
            "uid",
        ],
    ),
    (
        SoftDeleteNode,
        [
            "id",
            "depth",
            "is_root",
            "child_count",
            "namespace",
            "metadata_json",
            "deleted_at",
        ],
    ),
    (
        SoftDeleteModel,
        ["id", "deleted_at"],
    ),
    (
        UnifiedIdModel,
        ["id", "uid"],
    ),
    (
        UserModel,
        [
            "id",
            "email",
            "password_hash",
            "is_active",
            "is_staff",
            "is_superuser",
            "last_login",
        ],
    ),
]

ALL_MODELS: list[type[Model]] = [
    *(model for model, _ in DECLARED_ORDERS),
    *(model for model, _ in SHIPPED_BASE_ORDERS),
    IdentityParent,
    DerivedColumnsModel,
]


def _ids(models: list[tuple[type[Model], list[str]]]) -> list[str]:
    return [model.__name__ for model, _ in models]


def _db_default_columns(model: type[Model]) -> tuple[str, ...]:
    columns = getattr(model._meta, "db_default_db_columns")
    assert isinstance(columns, tuple)
    return cast(tuple[str, ...], columns)


# --- Tests: declared field order -----------------------------------------


class TestDeclaredFieldOrder:
    """Own fields precede inherited groups; pk stays first."""

    @pytest.mark.parametrize(
        ("model", "expected"),
        DECLARED_ORDERS,
        ids=_ids(DECLARED_ORDERS),
    )
    def test_fields_map_order(self, model: type[Model], expected: list[str]) -> None:
        assert list(model._meta.fields_map) == expected

    @pytest.mark.parametrize(
        ("model", "expected"),
        DECLARED_ORDERS,
        ids=_ids(DECLARED_ORDERS),
    )
    def test_fields_db_projection_order(
        self, model: type[Model], expected: list[str]
    ) -> None:
        assert list(model._meta.fields_db_projection) == expected

    def test_overridden_field_lands_directly_after_pk(self) -> None:
        names = list(OverriddenTimestamp._meta.fields_map)
        assert names[0] == "id"
        assert names[1] == "created_at"

    def test_concrete_node_subclass_order(self) -> None:
        expected = [
            "id",
            "code",
            "parent_id",
            "name",
            "depth",
            "is_root",
            "child_count",
            "namespace",
            "metadata_json",
            "created_at",
            "updated_at",
        ]
        assert list(ConcreteCat._meta.fields_map) == expected


# --- Tests: shipped base orders ------------------------------------------


class TestShippedBaseOrder:
    """Shipped bases expose their exact pinned field order at import time."""

    @pytest.mark.parametrize(
        ("model", "expected"),
        SHIPPED_BASE_ORDERS,
        ids=_ids(SHIPPED_BASE_ORDERS),
    )
    def test_fields_map_order(self, model: type[Model], expected: list[str]) -> None:
        assert list(model._meta.fields_map) == expected

    @pytest.mark.parametrize(
        ("model", "expected"),
        SHIPPED_BASE_ORDERS,
        ids=_ids(SHIPPED_BASE_ORDERS),
    )
    def test_fields_db_projection_order(
        self, model: type[Model], expected: list[str]
    ) -> None:
        assert list(model._meta.fields_db_projection) == expected

    @pytest.mark.parametrize(
        "model",
        [model for model, _ in SHIPPED_BASE_ORDERS],
        ids=[model.__name__ for model, _ in SHIPPED_BASE_ORDERS],
    )
    def test_derived_tuples_are_tuples(self, model: type[Model]) -> None:
        assert isinstance(model._meta.generated_db_fields, tuple)
        assert isinstance(getattr(model._meta, "db_default_db_columns"), tuple)


# --- Tests: plain Tortoise model unaffected ------------------------------


class TestPlainTortoiseModel:
    """Plain ``tortoise.models.Model`` keeps Tortoise's default order."""

    def test_keeps_tortoise_field_order(self) -> None:
        assert list(PlainTortoiseSubclass._meta.fields_map) == [
            "id",
            "created_at",
            "updated_at",
            "name",
        ]

    def test_metaclass_is_not_extended_metaclass(self) -> None:
        assert type(PlainTortoiseSubclass) is not _EXTENDED_METACLASS

    def test_extended_model_uses_extended_metaclass(self) -> None:
        assert type(Model) is _EXTENDED_METACLASS


# --- Tests: dict identity and source_field mapping -----------------------


class TestMapIdentity:
    """Child creation must not mutate or replace the parent's maps."""

    def test_parent_maps_keep_identity_and_order_across_child(self) -> None:
        parent_map = IdentityParent._meta.fields_map
        parent_projection = IdentityParent._meta.fields_db_projection
        map_id = id(parent_map)
        projection_id = id(parent_projection)
        parent_order = list(parent_map)
        parent_projection_order = list(parent_projection)

        class IdentityChild(IdentityParent, TimestampMixin):
            child_label = fields.CharField(max_length=32)

            class Meta:
                table = "test_field_order_identity_child"

        assert id(IdentityParent._meta.fields_map) == map_id
        assert id(IdentityParent._meta.fields_db_projection) == projection_id
        assert list(IdentityParent._meta.fields_map) == parent_order
        assert list(IdentityParent._meta.fields_db_projection) == (
            parent_projection_order
        )
        assert IdentityChild._meta.fields_map is not parent_map
        assert IdentityChild._meta.fields_db_projection is not parent_projection
        assert list(IdentityChild._meta.fields_map) == [
            "id",
            "child_label",
            "parent_label",
            "created_at",
            "updated_at",
        ]


class TestSourceFieldMapping:
    """``source_field`` column mappings survive the reorder."""

    def test_source_field_columns_survive_reorder(self) -> None:
        projection = SourceFieldModel._meta.fields_db_projection
        assert projection["id"] == "id"
        assert projection["count"] == "custom_count"
        assert projection["title"] == "custom_col"
        assert projection["note"] == "custom_note"
        assert list(projection) == list(SourceFieldModel._meta.fields_map)


class TestProjectionReverse:
    """``fields_db_projection_reverse`` is the exact inverse mapping."""

    @pytest.mark.parametrize(
        "model",
        ALL_MODELS,
        ids=[model.__name__ for model in ALL_MODELS],
    )
    def test_reverse_map_is_exact_inverse(self, model: type[Model]) -> None:
        projection = model._meta.fields_db_projection
        expected = {column: name for name, column in projection.items()}
        assert model._meta.fields_db_projection_reverse == expected


# --- Tests: derived metadata tuples --------------------------------------


class TestDerivedMetadataTuples:
    """Derived tuples follow the reordered field maps."""

    def test_generated_db_fields_follow_field_order(self) -> None:
        # Tortoise marks the auto primary key (``id``) as generated, so the
        # tuple starts with it and then follows ``fields_map`` order.
        assert DerivedColumnsModel._meta.generated_db_fields == (
            "id",
            "computed_col",
        )

    def test_db_default_db_columns_follow_field_order(self) -> None:
        assert _db_default_columns(DerivedColumnsModel) == (
            "count_col",
            "score_col",
        )

    def test_plain_model_has_empty_db_default_columns(self) -> None:
        # The auto primary key is Tortoise-generated; no extra generated
        # columns exist on a model without a ``generated=True`` field.
        assert TimestampedAccount._meta.generated_db_fields == ("id",)
        assert _db_default_columns(TimestampedAccount) == ()
