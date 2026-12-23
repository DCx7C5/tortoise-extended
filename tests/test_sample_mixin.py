"""Unit tests for the sample primitives in ``tortoise_extended.models.sample``.

Covers the BigInt :class:`SampleModel` identity base, the plain
:class:`SampleMixin`, the six ClassVar defaults reaching subclasses through
both ``SampleModel`` and the ``TimeSeriesModel`` base, and ``__str__``.
No database is used.
"""

import warnings

import pytest
from tortoise import fields

import tortoise_extended
from tortoise_extended.models import (
    Model,
    SampleMixin,
    SampleModel,
    TimeSeriesModel,
)

DEFAULT_CLASS_VARS = {
    "time_field": "created_at",
    "stream_field": "stream_id",
    "chunk_time_interval": "1 day",
    "number_partitions": 4,
    "compress_after": None,
    "drop_after": None,
}


class UnitSample(SampleModel):
    """Concrete stream table built on SampleModel."""

    created_at = fields.DatetimeField(auto_now_add=True, use_tz=True)
    stream_id = fields.IntField()
    value = fields.FloatField()

    class Meta:
        table = "sample_mixin_unit_events"


class UnitTimeSeriesEvent(TimeSeriesModel):
    """Same shape through the TimeSeriesModel subclass."""

    created_at = fields.DatetimeField(auto_now_add=True, use_tz=True)
    stream_id = fields.IntField()
    value = fields.FloatField()

    class Meta:
        table = "sample_mixin_unit_time_series_events"


class CustomUnitSample(SampleModel):
    """Overrides every ClassVar with a matching column."""

    time_field = "ts"
    stream_field = "device_id"
    chunk_time_interval = "6 hours"
    number_partitions = 8
    compress_after = "7 days"
    drop_after = "90 days"

    ts = fields.DatetimeField(auto_now_add=True, use_tz=True)
    device_id = fields.CharField(max_length=64)
    payload = fields.JSONField(default=dict)

    class Meta:
        table = "sample_mixin_unit_custom"


class TestIdentityBases:
    """SampleModel owns the BigInt pk; SampleMixin is a plain class owning none."""

    def test_sample_model_pk_is_a_single_bigint(self) -> None:
        fields_map = SampleModel._meta.fields_map
        assert SampleModel._meta.pk_attr == "id"
        assert sorted(fields_map) == ["id"]
        assert isinstance(fields_map["id"], fields.BigIntField)
        assert [name for name, field in fields_map.items() if field.pk] == ["id"]

    def test_sample_mixin_is_plain_and_has_no_primary_key(self) -> None:
        assert not hasattr(SampleMixin, "_meta")
        assert not issubclass(SampleMixin, Model)
        assert not hasattr(SampleMixin, "id")

    def test_time_series_base_extends_sample_model(self) -> None:
        assert TimeSeriesModel is not SampleModel
        assert issubclass(TimeSeriesModel, SampleModel)
        assert TimeSeriesModel._meta.pk_attr == "id"
        assert isinstance(TimeSeriesModel._meta.fields_map["id"], fields.BigIntField)

    def test_subclassing_time_series_base_emits_no_warning(self) -> None:
        """Subclassing TimeSeriesModel is silent — no warning is raised."""
        with warnings.catch_warnings():
            warnings.simplefilter("error")

            class TimeSeriesSubclassEvent(TimeSeriesModel):
                created_at = fields.DatetimeField(auto_now_add=True, use_tz=True)
                stream_id = fields.IntField()
                value = fields.FloatField()

                class Meta:
                    table = "sample_mixin_unit_time_series_subclass"

        assert issubclass(TimeSeriesSubclassEvent, SampleModel)
        assert TimeSeriesSubclassEvent._meta.pk_attr == "id"
        assert isinstance(
            TimeSeriesSubclassEvent._meta.fields_map["id"], fields.BigIntField
        )


class TestExports:
    """Sample primitives live under ``tortoise_extended.models`` only."""

    @pytest.mark.parametrize("name", ["SampleMixin", "SampleModel", "TimeSeriesModel"])
    def test_not_exported_from_root(self, name: str) -> None:
        assert not hasattr(tortoise_extended, name)
        assert name not in tortoise_extended.__all__


class TestClassVarDefaults:
    """The six ClassVars reach subclasses of both bases with their defaults."""

    @pytest.mark.parametrize(("attr", "expected"), sorted(DEFAULT_CLASS_VARS.items()))
    def test_defaults_reach_subclasses(self, attr: str, expected: object) -> None:
        for model in (UnitSample, UnitTimeSeriesEvent):
            assert getattr(model, attr) == expected

    def test_overrides_are_honoured(self) -> None:
        assert CustomUnitSample.time_field == "ts"
        assert CustomUnitSample.stream_field == "device_id"
        assert CustomUnitSample.chunk_time_interval == "6 hours"
        assert CustomUnitSample.number_partitions == 8
        assert CustomUnitSample.compress_after == "7 days"
        assert CustomUnitSample.drop_after == "90 days"


class TestStr:
    """__str__ carries the class name and the concrete table name."""

    def test_str_carries_the_table_name(self) -> None:
        assert str(UnitSample()) == "<UnitSample sample_mixin_unit_events>"
        assert str(UnitTimeSeriesEvent()) == (
            "<UnitTimeSeriesEvent sample_mixin_unit_time_series_events>"
        )
        assert str(CustomUnitSample()) == "<CustomUnitSample sample_mixin_unit_custom>"
