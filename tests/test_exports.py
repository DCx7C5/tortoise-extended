"""Regression test: every symbol in ``__all__`` must be importable.

Verifies that the top-level ``tortoise_extended.__all__`` list contains only
symbols that can be imported from ``tortoise_extended``, and that key
subpackage-level ``__all__`` entries are importable from their respective
package. Catches accidental missing re-exports and stale ``__all__`` entries.
"""

import importlib

import pytest

import tortoise_extended

_top_level_all: list[str] = getattr(tortoise_extended, "__all__", [])


class TestTopLevelAllImportable:
    """Every name in ``tortoise_extended.__all__`` must be importable."""

    def test_all_list_is_nonempty(self) -> None:
        """__all__ should not be empty."""
        assert len(_top_level_all) > 0

    @pytest.mark.parametrize("symbol_name", _top_level_all)
    def test_symbol_importable(self, symbol_name: str) -> None:
        """Each symbol in __all__ must be an attribute of the top-level module."""
        assert hasattr(tortoise_extended, symbol_name), (
            f"tortoise_extended.__all__ contains {symbol_name!r} "
            f"but it is not importable from the top-level module"
        )

    @pytest.mark.parametrize("symbol_name", _top_level_all)
    def test_symbol_not_none(self, symbol_name: str) -> None:
        """Each symbol in __all__ should be a real object, not None."""
        obj = getattr(tortoise_extended, symbol_name)
        assert obj is not None


class TestAllSorted:
    """__all__ should be alphabetically sorted for maintainability."""

    def test_sorted(self) -> None:
        """__all__ entries should be in lexicographic order."""
        assert _top_level_all == sorted(_top_level_all)


class TestSubpackageAllImportable:
    """Every symbol in a subpackage's __all__ must be importable from that subpackage."""

    @pytest.mark.parametrize(
        "pkg_path",
        [
            "tortoise_extended.expressions",
            "tortoise_extended.fields",
            "tortoise_extended.indexes",
            "tortoise_extended.models",
            "tortoise_extended.timescale",
        ],
    )
    def test_all_symbols_importable(self, pkg_path: str) -> None:
        """Each symbol in a subpackage's __all__ must be an attribute of that subpackage."""
        pkg = importlib.import_module(pkg_path)
        sub_all: list[str] = getattr(pkg, "__all__", [])
        for name in sub_all:
            assert hasattr(pkg, name), (
                f"{pkg_path}.__all__ contains {name!r} "
                f"but it is not importable from {pkg_path}"
            )


class TestModelsAllCoversReexports:
    """``tortoise_extended.models.__all__`` must cover all model re-exports."""

    def test_models_all_match_imports(self) -> None:
        """models.__all__ should contain all names imported in models/__init__.py."""
        models_pkg = importlib.import_module("tortoise_extended.models")
        models_all: list[str] = getattr(models_pkg, "__all__", [])
        expected = {
            "BaseChunk",
            "BaseDocument",
            "CacheableModel",
            "CachedFieldsMixin",
            "ChunkMixin",
            "DocumentMixin",
            "Edge",
            "ExtractionMetadata",
            "HierarchyModel",
            "Model",
            "Node",
            "NodeMixin",
            "NodeTree",
            "PolymorphicRefMixin",
            "ProvenanceMixin",
            "SampleMixin",
            "SampleModel",
            "SoftDeleteModel",
            "SoftDeleteNode",
            "SoftDeleteNodeQuerySet",
            "SoftDeleteQuerySet",
            "TemporalMemoryMixin",
            "TenantMixin",
            "TimeSeriesModel",
            "TimestampEndMixin",
            "TimestampMixin",
            "UnifiedIdModel",
            "UnifiedNode",
            "UserModel",
            "VersionMixin",
            "ref_label",
            "resolve_ref_model",
            "supersede",
        }
        assert set(models_all) == expected
        assert models_all == sorted(models_all)


_MODEL_PRIMITIVES = (
    "BaseChunk",
    "BaseDocument",
    "CacheableModel",
    "CachedFieldsMixin",
    "ChunkMixin",
    "DocumentMixin",
    "Edge",
    "ExtractionMetadata",
    "HierarchyModel",
    "Model",
    "Node",
    "NodeMixin",
    "NodeTree",
    "PolymorphicRefMixin",
    "ProvenanceMixin",
    "SampleMixin",
    "SampleModel",
    "SoftDeleteModel",
    "SoftDeleteNode",
    "SoftDeleteNodeQuerySet",
    "SoftDeleteQuerySet",
    "TemporalMemoryMixin",
    "TenantMixin",
    "TimeSeriesModel",
    "TimestampEndMixin",
    "TimestampMixin",
    "UnifiedIdModel",
    "UnifiedNode",
    "UserModel",
    "VersionMixin",
    "ref_label",
    "resolve_ref_model",
    "supersede",
)


class TestRootDoesNotExportModelPrimitives:
    """Model primitives live under ``tortoise_extended.models`` only."""

    @pytest.mark.parametrize("primitive", _MODEL_PRIMITIVES)
    def test_primitive_absent_from_root(self, primitive: str) -> None:
        assert not hasattr(tortoise_extended, primitive)
        assert primitive not in _top_level_all


_REMOVED_MODEL_NAMES = (
    "BaseGraphNodeModel",
    "BaseModel",
    "BaseUserModel",
    "BaseSoftDeleteModel",
    "BaseSoftDeleteNode",
    "BaseCacheableModel",
    "BaseHierarchyModel",
    "BaseSample",
    "BaseTimeSeriesModel",
    "BaseNode",
    "BaseGraphEdgeModel",
    "BaseUnifiedNode",
)


class TestRemovedBaseNames:
    """Every ``Base*`` primitive name was renamed or removed outright — no alias remains."""

    @pytest.mark.parametrize("removed_name", _REMOVED_MODEL_NAMES)
    def test_old_name_is_gone_from_both_packages(self, removed_name: str) -> None:
        models_pkg = importlib.import_module("tortoise_extended.models")
        assert not hasattr(tortoise_extended, removed_name)
        assert removed_name not in _top_level_all
        assert not hasattr(models_pkg, removed_name)
        assert removed_name not in getattr(models_pkg, "__all__", [])


class TestRemovedAlias:
    """``BaseEventStreamModel`` was removed outright — no shim remains."""

    def test_old_event_stream_name_is_gone(self) -> None:
        """The removed name is absent from both packages and their __all__ lists."""
        models_pkg = importlib.import_module("tortoise_extended.models")
        assert not hasattr(tortoise_extended, "BaseEventStreamModel")
        assert "BaseEventStreamModel" not in _top_level_all
        assert not hasattr(models_pkg, "BaseEventStreamModel")
        assert "BaseEventStreamModel" not in getattr(models_pkg, "__all__", [])


class TestRemovedPGPSymWrappers:
    """``PGPSymEncrypt`` / ``PGPSymDecrypt`` were removed outright — no shim remains."""

    @pytest.mark.parametrize("removed_name", ["PGPSymEncrypt", "PGPSymDecrypt"])
    def test_name_is_gone_from_package_attributes(self, removed_name: str) -> None:
        """The removed name is not an attribute of the root, expressions or pgcrypto module."""
        expr_pkg = importlib.import_module("tortoise_extended.expressions")
        pgcrypto_mod = importlib.import_module("tortoise_extended.expressions.pgcrypto")
        assert not hasattr(tortoise_extended, removed_name)
        assert not hasattr(expr_pkg, removed_name)
        assert not hasattr(pgcrypto_mod, removed_name)

    @pytest.mark.parametrize("removed_name", ["PGPSymEncrypt", "PGPSymDecrypt"])
    def test_name_is_gone_from_all_lists(self, removed_name: str) -> None:
        """The removed name is absent from the root, expressions and module __all__ lists."""
        expr_pkg = importlib.import_module("tortoise_extended.expressions")
        pgcrypto_mod = importlib.import_module("tortoise_extended.expressions.pgcrypto")
        assert removed_name not in _top_level_all
        assert removed_name not in getattr(expr_pkg, "__all__", [])
        assert removed_name not in getattr(pgcrypto_mod, "__all__", [])


class TestTimeSeriesRename:
    """``BaseTimeSeriesModel`` was renamed to ``TimeSeriesModel`` — models only."""

    @pytest.mark.parametrize(
        "removed_name", ["BaseLiveStreamModel", "BaseTimeSeriesModel"]
    )
    def test_removed_identifier_is_gone(self, removed_name: str) -> None:
        """The removed names are absent from both packages and their __all__ lists."""
        models_pkg = importlib.import_module("tortoise_extended.models")
        assert not hasattr(tortoise_extended, removed_name)
        assert removed_name not in _top_level_all
        assert not hasattr(models_pkg, removed_name)
        assert removed_name not in getattr(models_pkg, "__all__", [])

    def test_time_series_name_is_models_only(self) -> None:
        """The new name lives in ``tortoise_extended.models``, not the root."""
        models_pkg = importlib.import_module("tortoise_extended.models")
        time_series_mod = importlib.import_module(
            "tortoise_extended.models.time_series"
        )
        assert "TimeSeriesModel" in getattr(models_pkg, "__all__", [])
        assert "TimeSeriesModel" not in _top_level_all
        assert not hasattr(tortoise_extended, "TimeSeriesModel")
        assert models_pkg.TimeSeriesModel is time_series_mod.TimeSeriesModel


class TestFieldsAllSubsetOfTopLevel:
    """``tortoise_extended.fields.__all__`` entries must all appear in the top-level __all__."""

    def test_fields_all_subset(self) -> None:
        fields_pkg = importlib.import_module("tortoise_extended.fields")
        fields_all: list[str] = getattr(fields_pkg, "__all__", [])
        top_set = set(_top_level_all)
        missing = [s for s in fields_all if s not in top_set]
        assert not missing, (
            f"fields.__all__ contains {missing!r} "
            f"but they are NOT in tortoise_extended.__all__"
        )


class TestIndexesAllSubsetOfTopLevel:
    """``tortoise_extended.indexes.__all__`` entries must all appear in the top-level __all__."""

    def test_indexes_all_subset(self) -> None:
        indexes_pkg = importlib.import_module("tortoise_extended.indexes")
        indexes_all: list[str] = getattr(indexes_pkg, "__all__", [])
        top_set = set(_top_level_all)
        missing = [s for s in indexes_all if s not in top_set]
        assert not missing, (
            f"indexes.__all__ contains {missing!r} "
            f"but they are NOT in tortoise_extended.__all__"
        )
