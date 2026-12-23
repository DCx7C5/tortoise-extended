"""Tests for :class:`ProvenanceMixin` and :class:`ExtractionMetadata`.

``ProvenanceMixin`` is a plain, field-only column set (``source``,
``confidence``, ``extraction_metadata``) that may follow the identity base, and
``ExtractionMetadata`` is the ``TypedDict(total=False)`` contract for the
metadata mapping.

Pure contract checks run without a database; the persistence cases run against
the live PostgreSQL test database resolved through :mod:`tests._pg_env` (see
``docker-compose.dev.yml``, override with ``TORTOISE_TEST_DB``).

Run with: uv run pytest tests/test_provenance_mixin.py -q
"""

from collections.abc import AsyncGenerator
from typing import get_type_hints, is_typeddict

import pytest
from tortoise import Tortoise, fields
from tortoise.exceptions import ValidationError

import tortoise_extended  # apply patches
import tortoise_extended.models as models_pkg
from tortoise_extended.models import (
    ExtractionMetadata,
    Model,
    ProvenanceMixin,
    TemporalMemoryMixin,
)
from tests._pg_env import database_url, pg_skip_reason

# --- Test models -----------------------------------------------------------

TABLE = "provenance_facts"
COMPOSED_TABLE = "provenance_composed_facts"

_TABLES = (TABLE, COMPOSED_TABLE)


class Fact(Model, ProvenanceMixin):
    """Field-only mixin after the identity base — the documented order."""

    body = fields.CharField(max_length=128)

    class Meta:
        table = TABLE


class ComposedFact(Model, TemporalMemoryMixin, ProvenanceMixin):
    """Provenance columns composed with bi-temporal validity columns."""

    body = fields.CharField(max_length=128)

    class Meta:
        table = COMPOSED_TABLE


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
        modules={"models": ["tests.test_provenance_mixin"]},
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


class TestProvenanceMixinContract:
    """The mixin is field-only and the metadata contract is a total=False TypedDict."""

    def test_mixin_is_plain_field_only_class(self) -> None:
        """No Model base, no ``_meta``, no save/delete override."""
        assert ProvenanceMixin.__mro__ == (ProvenanceMixin, object)
        assert not hasattr(ProvenanceMixin, "_meta")
        assert "save" not in ProvenanceMixin.__dict__
        assert "delete" not in ProvenanceMixin.__dict__

    def test_composes_after_identity_base(self) -> None:
        """``Fact(Model, ProvenanceMixin)`` keeps the base pk/save/delete."""
        assert issubclass(Fact, Model)
        assert issubclass(Fact, ProvenanceMixin)
        assert Fact.__mro__.index(Model) < Fact.__mro__.index(ProvenanceMixin)
        assert isinstance(Fact._meta.fields_map["id"], fields.BigIntField)
        assert Fact.save is Model.save
        assert Fact.delete is Model.delete

    @pytest.mark.parametrize("name", ["source", "confidence", "extraction_metadata"])
    def test_columns_are_nullable(self, name: str) -> None:
        assert Fact._meta.fields_map[name].null is True

    def test_source_is_char_field_255_default_none(self) -> None:
        field = Fact._meta.fields_map["source"]
        assert isinstance(field, fields.CharField)
        assert field.max_length == 255
        assert field.default is None

    def test_confidence_is_float_field_default_none(self) -> None:
        field = Fact._meta.fields_map["confidence"]
        assert isinstance(field, fields.FloatField)
        assert field.default is None

    def test_extraction_metadata_is_json_field_default_dict(self) -> None:
        field = Fact._meta.fields_map["extraction_metadata"]
        assert isinstance(field, fields.JSONField)
        assert field.default is dict

    def test_extraction_metadata_is_total_false_typeddict(self) -> None:
        """Every key is optional and the declared key set matches the docs."""
        assert is_typeddict(ExtractionMetadata)
        assert ExtractionMetadata.__total__ is False
        assert set(ExtractionMetadata.__annotations__) == {
            "extractor",
            "extractor_version",
            "model",
            "schema_version",
            "extracted_at",
            "language",
            "chunk_id",
            "page",
            "start_offset",
            "end_offset",
        }

    @pytest.mark.parametrize(
        ("key", "expected_type"),
        [
            ("extractor", str),
            ("extractor_version", str),
            ("model", str),
            ("schema_version", str),
            ("extracted_at", str),
            ("language", str),
            ("chunk_id", str),
            ("page", int),
            ("start_offset", int),
            ("end_offset", int),
        ],
    )
    def test_extraction_metadata_key_type(self, key: str, expected_type: type) -> None:
        hints = get_type_hints(ExtractionMetadata)
        assert hints[key] is expected_type

    def test_exported_from_models_only(self) -> None:
        """Both names live in ``tortoise_extended.models``, never the root."""
        assert "ProvenanceMixin" in models_pkg.__all__
        assert "ExtractionMetadata" in models_pkg.__all__
        assert not hasattr(tortoise_extended, "ProvenanceMixin")
        assert not hasattr(tortoise_extended, "ExtractionMetadata")
        assert "ProvenanceMixin" not in getattr(tortoise_extended, "__all__", [])
        assert "ExtractionMetadata" not in getattr(tortoise_extended, "__all__", [])


# --- Live PostgreSQL persistence -------------------------------------------


class TestProvenanceMixinLive:
    """Provenance columns persist and round-trip against real PostgreSQL."""

    pytestmark = _requires_pg

    async def test_create_without_provenance_persists_nulls_and_empty_dict(
        self,
    ) -> None:
        """Omitted provenance values become NULL columns and an empty dict."""
        fact = await Fact.create(body="bare")

        assert fact.source is None
        assert fact.confidence is None
        assert fact.extraction_metadata == {}
        loaded = await Fact.get(pk=fact.pk)
        assert loaded.source is None
        assert loaded.confidence is None
        assert loaded.extraction_metadata == {}

    async def test_default_extraction_metadata_is_fresh_dict_per_instance(
        self,
    ) -> None:
        """Two instances never share the default dict."""
        first = Fact(body="one")
        second = Fact(body="two")

        assert first.extraction_metadata == {}
        assert second.extraction_metadata == {}
        assert first.extraction_metadata is not second.extraction_metadata
        assert first.extraction_metadata is not None
        first.extraction_metadata["extractor"] = "mutated"
        assert second.extraction_metadata == {}

    async def test_loaded_extraction_metadata_dicts_are_independent(self) -> None:
        """Rows decoded from JSON never alias one another."""
        first = await Fact.create(body="first")
        second = await Fact.create(body="second")

        loaded_first = await Fact.get(pk=first.pk)
        loaded_second = await Fact.get(pk=second.pk)
        assert loaded_first.extraction_metadata is not loaded_second.extraction_metadata
        assert loaded_first.extraction_metadata is not None
        loaded_first.extraction_metadata["mutated"] = True
        assert loaded_second.extraction_metadata == {}

    async def test_populated_roundtrip_through_jsonb(self) -> None:
        """source, confidence and typed metadata survive PostgreSQL jsonb."""
        metadata: ExtractionMetadata = {
            "extractor": "web-ingest",
            "page": 3,
            "language": "en",
        }
        fact = await Fact.create(
            body="Paris is the capital of France",
            source="https://example.org/paris",
            confidence=0.92,
            extraction_metadata=metadata,
        )

        loaded = await Fact.get(pk=fact.pk)
        assert loaded.source == "https://example.org/paris"
        assert loaded.confidence == pytest.approx(0.92)
        assert isinstance(loaded.confidence, float)
        assert loaded.extraction_metadata == metadata

    async def test_source_at_255_char_boundary_roundtrips(self) -> None:
        """The full declared max_length is persisted unchanged."""
        source = "s" * 255
        fact = await Fact.create(body="boundary", source=source)

        loaded = await Fact.get(pk=fact.pk)
        assert loaded.source == source
        assert len(loaded.source or "") == 255

    async def test_source_over_255_chars_is_rejected(self) -> None:
        """A 256-character source is rejected instead of silently truncated."""
        with pytest.raises(ValidationError):
            await Fact.create(body="too long", source="s" * 256)

        assert await Fact.all().count() == 0

    async def test_explicit_none_extraction_metadata_stores_sql_null(self) -> None:
        """An explicit ``None`` stays NULL rather than falling back to ``{}``."""
        fact = await Fact.create(body="null metadata", extraction_metadata=None)

        loaded = await Fact.get(pk=fact.pk)
        assert loaded.extraction_metadata is None

    async def test_extra_application_keys_roundtrip_unchanged(self) -> None:
        """JSONField performs no runtime validation of the mapping keys."""
        metadata = {
            "extractor": "custom",
            "application_specific": {"nested": [1, 2, 3]},
        }
        fact = await Fact.create(body="extras", extraction_metadata=metadata)

        loaded = await Fact.get(pk=fact.pk)
        assert loaded.extraction_metadata == metadata

    async def test_refresh_from_db_reloads_provenance_columns(self) -> None:
        """``refresh_from_db`` discards unsaved edits to every provenance field."""
        fact = await Fact.create(
            body="original",
            source="https://example.org/original",
            confidence=0.5,
            extraction_metadata={"extractor": "original"},
        )
        fact.source = "https://example.org/mutated"
        fact.confidence = 0.9
        fact.extraction_metadata = {"extractor": "mutated"}

        await fact.refresh_from_db()

        assert fact.source == "https://example.org/original"
        assert fact.confidence == pytest.approx(0.5)
        assert fact.extraction_metadata == {"extractor": "original"}

    async def test_ddl_nullability_and_column_types(self) -> None:
        """All three columns are nullable with the declared PostgreSQL types."""
        columns = await Tortoise.get_connection("default").execute_query_dict(
            "SELECT column_name, data_type, is_nullable, character_maximum_length "
            "FROM information_schema.columns WHERE table_name = $1",
            [TABLE],
        )
        by_name = {column["column_name"]: column for column in columns}
        assert by_name["source"]["data_type"] == "character varying"
        assert by_name["source"]["character_maximum_length"] == 255
        assert by_name["source"]["is_nullable"] == "YES"
        assert by_name["confidence"]["data_type"] == "double precision"
        assert by_name["confidence"]["is_nullable"] == "YES"
        assert by_name["extraction_metadata"]["data_type"] == "jsonb"
        assert by_name["extraction_metadata"]["is_nullable"] == "YES"

    async def test_no_check_constraint_on_confidence(self) -> None:
        """``confidence`` range is a caller contract — no DB check is emitted."""
        checks = await Tortoise.get_connection("default").execute_query_dict(
            "SELECT conname, pg_get_constraintdef(oid) AS definition "
            "FROM pg_constraint WHERE conrelid = $1::regclass AND contype = 'c'",
            [TABLE],
        )
        assert checks == []

    async def test_composes_with_temporal_memory_mixin(self) -> None:
        """``class ComposedFact(Model, TemporalMemoryMixin, ProvenanceMixin)`` works."""
        assert ComposedFact.save is Model.save
        assert ComposedFact.delete is Model.delete

        fact = await ComposedFact.create(
            body="combined",
            source="https://example.org/combined",
            confidence=0.75,
            extraction_metadata={"extractor": "web-ingest", "page": 1},
        )

        loaded = await ComposedFact.get(pk=fact.pk)
        assert loaded.source == "https://example.org/combined"
        assert loaded.confidence == pytest.approx(0.75)
        assert loaded.extraction_metadata == {"extractor": "web-ingest", "page": 1}
        assert loaded.valid_to is None
        assert loaded.valid_from is not None
        assert loaded.recorded_at is not None
