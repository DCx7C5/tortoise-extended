"""Unit tests for HybridSearch — initialization, validation, and SQL structure.

No database connection required. Uses a real Tortoise model definition (no
mocks), shared with ``test_hybrid_search_integration.py``.
"""

import inspect
from uuid import uuid4

import pytest
from tortoise import fields
from tortoise.models import Model

from tortoise_extended.exceptions import HybridSearchError
from tortoise_extended.fields import CharField
from tortoise_extended.expressions.hybrid_search import (
    HybridFilters,
    HybridSearch,
    hybrid_filter_matches,
)
from tortoise_extended.fields.vector import VectorField


class SearchEntity(Model):
    """Concrete model used by unit and integration hybrid-search tests."""

    id = fields.UUIDField(primary_key=True)
    name = CharField(max_length=100)
    embedding = VectorField(dimensions=3)
    description = fields.TextField()

    class Meta:
        table = "hybrid_it_entities"


class CustomSearchEntity(Model):
    """Model with non-default vector/text field names."""

    id = fields.UUIDField(primary_key=True)
    vec = VectorField(dimensions=2)
    content = fields.TextField()

    class Meta:
        table = "hybrid_custom_entities"


class SoftSearchEntity(Model):
    """Model carrying the ordinary ``deleted_at`` soft-delete column."""

    id = fields.UUIDField(primary_key=True)
    name = CharField(max_length=100)
    embedding = VectorField(dimensions=3)
    description = fields.TextField()
    deleted_at = fields.DatetimeField(null=True)

    class Meta:
        table = "hybrid_it_soft_entities"


class RenamedSoftSearchEntity(Model):
    """Model whose ``deleted_at`` column is projected as ``removed_at``."""

    id = fields.UUIDField(primary_key=True)
    name = CharField(max_length=100)
    embedding = VectorField(dimensions=3)
    description = fields.TextField()
    removed_at = fields.DatetimeField(null=True, source_field="deleted_at")

    class Meta:
        table = "hybrid_it_renamed_soft_entities"


class NsSearchEntity(Model):
    """Model projecting a ``namespace`` column for tenant-scoped search."""

    id = fields.UUIDField(primary_key=True)
    name = CharField(max_length=100)
    embedding = VectorField(dimensions=3)
    description = fields.TextField()
    namespace = CharField(max_length=100, default="default")

    class Meta:
        table = "hybrid_it_ns_entities"


class RenamedNsSearchEntity(Model):
    """Model whose ``namespace`` column is projected as ``tenant``."""

    id = fields.UUIDField(primary_key=True)
    name = CharField(max_length=100)
    embedding = VectorField(dimensions=3)
    description = fields.TextField()
    tenant = CharField(max_length=100, default="default", source_field="namespace")

    class Meta:
        table = "hybrid_it_renamed_ns_entities"


_SEARCH_BRANCHES = pytest.mark.parametrize(
    ("query_text", "text_weight"),
    [
        pytest.param("machine learning", 0.3, id="combined"),
        pytest.param(None, 0.3, id="vector-only-no-text"),
        pytest.param("machine learning", 0.0, id="vector-only-zero-text-weight"),
    ],
)


class TestHybridSearchInit:
    """Test class initialization."""

    def test_defaults(self) -> None:
        search = HybridSearch(model=SearchEntity)

        assert search.model is SearchEntity
        assert search.vector_field == "embedding"
        assert search.text_field == "description"
        assert search.tsvector_field == "description_tsv"
        assert search.distance_metric == "cosine"
        assert search.vector_weight == 0.7
        assert search.text_weight == 0.3

    def test_custom_fields(self) -> None:
        search = HybridSearch(
            model=CustomSearchEntity,
            vector_field="vec",
            text_field="content",
            tsvector_field="content_fts",
            distance_metric="l2",
            vector_weight=0.5,
            text_weight=0.5,
        )

        assert search.vector_field == "vec"
        assert search.text_field == "content"
        assert search.tsvector_field == "content_fts"
        assert search.distance_metric == "l2"
        assert search.vector_weight == 0.5
        assert search.text_weight == 0.5

    def test_tsvector_auto_generated(self) -> None:
        search = HybridSearch(
            model=CustomSearchEntity, vector_field="vec", text_field="content"
        )
        assert search.tsvector_field == "content_tsv"


class TestHybridSearchFieldValidation:
    """F1 — unknown search fields are rejected at construction time."""

    def test_unknown_vector_field_raises(self) -> None:
        with pytest.raises(HybridSearchError, match="Unknown search field"):
            HybridSearch(model=SearchEntity, vector_field="nope")

    def test_unknown_text_field_raises(self) -> None:
        with pytest.raises(HybridSearchError, match="Unknown search field"):
            HybridSearch(model=SearchEntity, text_field="nope")

    def test_unknown_vector_field_message_names_model(self) -> None:
        with pytest.raises(HybridSearchError, match="SearchEntity"):
            HybridSearch(model=SearchEntity, vector_field="nope")


class TestHybridSearchFtsLanguage:
    """SEC-M02 — FTS language must be a valid built-in regconfig name."""

    def test_allows_built_in_languages(self) -> None:
        for lang in ("english", "simple", "spanish", "german"):
            search = HybridSearch(model=SearchEntity, fts_language=lang)
            assert search.fts_language == lang

    def test_rejects_unknown_language(self) -> None:
        with pytest.raises(HybridSearchError, match="Unsupported fts_language"):
            HybridSearch(model=SearchEntity, fts_language="nope")

    def test_rejects_injection_attempt(self) -> None:
        payload = "english'; DROP TABLE foo; --"
        with pytest.raises(HybridSearchError, match="Unsupported fts_language"):
            HybridSearch(model=SearchEntity, fts_language=payload)


class TestHybridSearchDistanceMetrics:
    """Test distance SQL generation for different metrics."""

    def test_cosine_distance_sql(self) -> None:
        search = HybridSearch(model=SearchEntity, distance_metric="cosine")
        sql = search._distance_sql("embedding", 1)
        assert "<=>" in sql
        assert "embedding" in sql
        assert "$1::vector" in sql

    def test_l2_distance_sql(self) -> None:
        search = HybridSearch(model=SearchEntity, distance_metric="l2")
        sql = search._distance_sql("embedding", 2)
        assert "<->" in sql
        assert "$2::vector" in sql

    def test_inner_product_distance_sql(self) -> None:
        search = HybridSearch(model=SearchEntity, distance_metric="inner_product")
        sql = search._distance_sql("embedding", 3)
        assert "<#>" in sql
        assert "(-1)" in sql
        assert "$3::vector" in sql

    def test_invalid_distance_metric_raises(self) -> None:
        with pytest.raises(HybridSearchError, match="distance_metric"):
            HybridSearch(model=SearchEntity, distance_metric="hamming")


class TestHybridSearchMethod:
    """Test search method signature."""

    def test_search_signature(self) -> None:
        search = HybridSearch(model=SearchEntity)
        sig = inspect.signature(search.search)
        params = list(sig.parameters.keys())
        assert "query_vector" in params
        assert "query_text" in params
        assert "max_results" in params
        assert "min_distance" in params

    def test_search_defaults(self) -> None:
        search = HybridSearch(model=SearchEntity)
        sig = inspect.signature(search.search)
        assert sig.parameters["max_results"].default == 20
        assert sig.parameters["min_distance"].default is None
        assert sig.parameters["query_text"].default is None


class TestHybridSearchSQL:
    """Inspect the generated SQL/params without a database.

    ``_execute`` is stubbed to capture its arguments, so ``search()`` can run
    with no live connection. Covers the F5 threshold operator, F6 normalized
    $N-parameterized scoring, and F1 quote_ident() identifiers.
    """

    @pytest.fixture
    def captured(self, monkeypatch) -> dict[str, object]:
        box: dict[str, object] = {}

        async def _fake_execute(
            sql: str, params: list[str | int | float | None]
        ) -> list[object]:
            box["sql"] = sql
            box["params"] = params
            return []

        monkeypatch.setattr(HybridSearch, "_execute", staticmethod(_fake_execute))
        return box

    @pytest.mark.asyncio
    async def test_identifiers_are_quoted(self, captured) -> None:
        """F1 — table and column names must go through quote_ident()."""
        await HybridSearch(model=SearchEntity).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text="machine learning",
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert '"hybrid_it_entities"' in sql
        assert 't."embedding"' in sql
        assert 't."description_tsv"' in sql

    @pytest.mark.asyncio
    async def test_cosine_threshold_is_lte(self, captured) -> None:
        await HybridSearch(model=SearchEntity).search(
            query_vector=[0.1, 0.2, 0.3], min_distance=0.5
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert ") <= $3" in sql

    @pytest.mark.asyncio
    async def test_inner_product_threshold_is_gte(self, captured) -> None:
        """F5 — inner_product is larger-is-better, so the threshold is >=."""
        await HybridSearch(model=SearchEntity, distance_metric="inner_product").search(
            query_vector=[0.1, 0.2, 0.3], min_distance=0.5
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert ") >= $3" in sql

    @pytest.mark.asyncio
    async def test_combined_inner_product_threshold_is_gte(self, captured) -> None:
        await HybridSearch(model=SearchEntity, distance_metric="inner_product").search(
            query_vector=[0.1, 0.2, 0.3],
            query_text="machine learning",
            min_distance=0.5,
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert ") >= $6" in sql

    @pytest.mark.asyncio
    async def test_weights_bound_as_parameters(self, captured) -> None:
        """F6 — w_v/w_t must be $N params, never interpolated literals."""
        await HybridSearch(model=SearchEntity).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text="machine learning",
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert "$4 * " in sql
        assert "$5 * " in sql
        assert "0.7" not in sql
        assert "0.3" not in sql
        params = captured["params"]
        assert isinstance(params, list)
        assert params[3] == 0.7
        assert params[4] == 0.3

    @pytest.mark.asyncio
    async def test_combined_scoring_is_normalized(self, captured) -> None:
        """F6 — vector component uses 1/(1+dist), not (1 - dist)."""
        await HybridSearch(model=SearchEntity).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text="machine learning",
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert "1.0 / (1.0 + " in sql
        assert "1.0 - " not in sql

    @pytest.mark.asyncio
    async def test_vector_only_scoring_is_normalized(self, captured) -> None:
        await HybridSearch(model=SearchEntity).search(query_vector=[0.1, 0.2, 0.3])
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert "1.0 / (1.0 + " in sql
        assert "1.0 - " not in sql

    @pytest.mark.asyncio
    async def test_inner_product_similarity_is_metric_scaled(self, captured) -> None:
        """F6 — inner-product similarity must increase with the value."""
        await HybridSearch(model=SearchEntity, distance_metric="inner_product").search(
            query_vector=[0.1, 0.2, 0.3]
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert "/ (1.0 + abs(" in sql

    @pytest.mark.asyncio
    async def test_params_are_typed(self, captured) -> None:
        """F6/F10 — params annotation is list[str | int | float | None]."""
        await HybridSearch(model=SearchEntity).search(query_vector=[0.1, 0.2, 0.3])
        params = captured["params"]
        assert isinstance(params, list)
        assert all(isinstance(p, (str, int, float)) or p is None for p in params)

    @pytest.mark.asyncio
    async def test_fts_language_default_is_english(self, captured) -> None:
        """FTS language defaults to 'english' in the plainto_tsquery config slot."""
        await HybridSearch(model=SearchEntity).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text="machine learning",
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert "plainto_tsquery('english', $2)" in sql

    @pytest.mark.asyncio
    async def test_fts_language_simple_is_rendered(self, captured) -> None:
        """A non-default language reaches the plainto_tsquery config slot."""
        await HybridSearch(model=SearchEntity, fts_language="simple").search(
            query_vector=[0.1, 0.2, 0.3],
            query_text="machine learning",
        )
        sql = captured["sql"]
        assert isinstance(sql, str)
        assert "plainto_tsquery('simple', $2)" in sql
        assert "'english'" not in sql

    def test_fts_language_rejects_injection(self) -> None:
        """SEC-M02 — an injection-shaped FTS language is rejected at construction.

        The language must match the built-in regconfig allowlist; it is never
        passed through to SQL generation, so no escaping is relied upon.
        """
        payload = "english'; DROP TABLE x; --"
        with pytest.raises(HybridSearchError, match="Unsupported fts_language"):
            HybridSearch(model=SearchEntity, fts_language=payload)

    def test_execute_is_staticmethod(self) -> None:
        """F10 — _execute is a static method (no instance state)."""
        assert isinstance(
            inspect.getattr_static(HybridSearch, "_execute"), staticmethod
        )


# ---------------------------------------------------------------------------
# Soft-delete filtering in generated SQL
# ---------------------------------------------------------------------------


class TestHybridSearchSoftDeleteSQL:
    """Models with a soft-delete column filter live rows in both branches.

    ``_execute`` is stubbed only to capture the SQL/params; every model is a
    real Tortoise model and the SQL is exactly what ``search()`` would send.
    """

    @pytest.fixture
    def captured(self, monkeypatch) -> dict[str, object]:
        box: dict[str, object] = {"calls": []}

        async def _fake_execute(
            sql: str, params: list[str | int | float | None]
        ) -> list[object]:
            calls = box["calls"]
            assert isinstance(calls, list)
            calls.append((sql, params))
            return []

        monkeypatch.setattr(HybridSearch, "_execute", staticmethod(_fake_execute))
        return box

    async def _capture(
        self,
        captured: dict[str, object],
        model: type[Model],
        query_text: str | None,
        text_weight: float,
    ) -> tuple[str, list[str | int | float | None]]:
        await HybridSearch(
            model=model,
            vector_weight=1.0 - text_weight,
            text_weight=text_weight,
        ).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text=query_text,
        )
        calls = captured["calls"]
        assert isinstance(calls, list)
        sql, params = calls[-1]
        assert isinstance(sql, str)
        assert isinstance(params, list)
        return sql, params

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_soft_delete_predicate_in_both_branches(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        """A soft-deleted row can never be returned, combined or vector-only.

        Catches a branch that omits the predicate, a predicate appended only
        to the combined SQL, or one that also adds a parameter (the source
        has no placeholder for it).
        """
        soft_sql, soft_params = await self._capture(
            captured, SoftSearchEntity, query_text, text_weight
        )
        plain_sql, plain_params = await self._capture(
            captured, SearchEntity, query_text, text_weight
        )

        assert "AND t.deleted_at IS NULL" in soft_sql
        assert "deleted_at" not in plain_sql
        assert soft_params == plain_params

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_renamed_soft_delete_predicate_uses_column(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        """``removed_at`` mapped to ``deleted_at`` filters on the real column.

        Catches a field-name probe that misses the renamed shape (leaking
        tombstones) or emits ``t.removed_at``, a column the table lacks.
        """
        sql, params = await self._capture(
            captured, RenamedSoftSearchEntity, query_text, text_weight
        )

        assert "AND t.deleted_at IS NULL" in sql
        assert "t.removed_at" not in sql
        params_per_branch = 5 if query_text and text_weight > 0 else 2
        assert len(params) == params_per_branch

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_model_without_soft_delete_column_generates_unchanged_sql(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        """No soft-delete column means byte-identical pre-change SQL.

        Catches an empty live-filter string still injecting a line break or a
        stray ``AND ... IS NULL`` conjunct.
        """
        sql, params = await self._capture(
            captured, SearchEntity, query_text, text_weight
        )

        assert "deleted_at" not in sql
        assert "IS NULL" not in sql
        combined = bool(query_text) and text_weight > 0
        if combined:
            assert sql.count("IS NOT NULL") == 2
            assert (
                'WHERE t."embedding" IS NOT NULL\n'
                '                AND t."description_tsv" IS NOT NULL' in sql
            )
            assert len(params) == 5
        else:
            assert sql.count("IS NOT NULL") == 1
            assert (
                'WHERE t."embedding" IS NOT NULL\n'
                "                \n"
                "                ORDER BY combined_score DESC" in sql
            )
            assert len(params) == 2


# ---------------------------------------------------------------------------
# Namespace scoping in generated SQL
# ---------------------------------------------------------------------------


class TestHybridSearchNamespaceSQL:
    """A ``namespace`` column scopes both branches via a bound ``$N`` param.

    ``_execute`` is stubbed only to capture the SQL/params; every model is a
    real Tortoise model and the SQL is exactly what ``search()`` would send.
    """

    @pytest.fixture
    def captured(self, monkeypatch) -> dict[str, object]:
        box: dict[str, object] = {"calls": []}

        async def _fake_execute(
            sql: str, params: list[str | int | float | None]
        ) -> list[object]:
            calls = box["calls"]
            assert isinstance(calls, list)
            calls.append((sql, params))
            return []

        monkeypatch.setattr(HybridSearch, "_execute", staticmethod(_fake_execute))
        return box

    async def _capture(
        self,
        captured: dict[str, object],
        model: type[Model],
        query_text: str | None,
        text_weight: float,
        namespace: str | None = None,
        min_distance: float | None = None,
    ) -> tuple[str, list[str | int | float | None]]:
        await HybridSearch(
            model=model,
            vector_weight=1.0 - text_weight,
            text_weight=text_weight,
            namespace=namespace,
        ).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text=query_text,
            min_distance=min_distance,
        )
        calls = captured["calls"]
        assert isinstance(calls, list)
        sql, params = calls[-1]
        assert isinstance(sql, str)
        assert isinstance(params, list)
        return sql, params

    @pytest.mark.parametrize("namespace", ["", "   "])
    def test_blank_namespace_raises(self, namespace: str) -> None:
        with pytest.raises(
            HybridSearchError, match="namespace must be a non-empty string"
        ):
            HybridSearch(model=SearchEntity, namespace=namespace)

    def test_namespace_defaults_to_none(self) -> None:
        assert HybridSearch(model=SearchEntity).namespace is None

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_model_without_namespace_column_keeps_sql_identical(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        """No namespace column means the SQL/params stay byte-identical."""
        scoped_sql, scoped_params = await self._capture(
            captured,
            SearchEntity,
            query_text,
            text_weight,
            namespace="tenant-a",
        )
        plain_sql, plain_params = await self._capture(
            captured, SearchEntity, query_text, text_weight
        )

        assert scoped_sql == plain_sql
        assert scoped_params == plain_params

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_namespace_predicate_in_both_branches(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        sql, params = await self._capture(
            captured,
            NsSearchEntity,
            query_text,
            text_weight,
            namespace="tenant-a",
        )

        assert 'AND t."namespace" = ' in sql
        assert "tenant-a" in params
        assert "tenant-a" not in sql
        combined = bool(query_text) and text_weight > 0
        placeholder = "$6" if combined else "$3"
        assert f'AND t."namespace" = {placeholder}' in sql
        if combined:
            assert params[5] == "tenant-a"
        else:
            assert params[2] == "tenant-a"

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_namespace_placeholder_follows_min_distance(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        sql, params = await self._capture(
            captured,
            NsSearchEntity,
            query_text,
            text_weight,
            namespace="tenant-a",
            min_distance=0.5,
        )

        combined = bool(query_text) and text_weight > 0
        placeholder = "$7" if combined else "$4"
        assert f'AND t."namespace" = {placeholder}' in sql
        assert params[-1] == "tenant-a"

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_renamed_namespace_field_uses_projected_column(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        """``tenant`` mapped onto ``namespace`` filters on the real column."""
        sql, params = await self._capture(
            captured,
            RenamedNsSearchEntity,
            query_text,
            text_weight,
            namespace="tenant-a",
        )

        assert 'AND t."namespace" = ' in sql
        assert 't."tenant"' not in sql
        assert "tenant-a" in params

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_namespace_omitted_keeps_sql_unchanged_for_ns_model(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        """Constructing with no namespace adds no predicate even on an NS model."""
        sql, params = await self._capture(
            captured, NsSearchEntity, query_text, text_weight
        )

        assert '"namespace"' not in sql
        combined = bool(query_text) and text_weight > 0
        assert len(params) == (5 if combined else 2)


# ---------------------------------------------------------------------------
# General filters in generated SQL
# ---------------------------------------------------------------------------


class TestHybridSearchFilterSQL:
    """General ``filters`` compile to parameterized ``AND`` predicates."""

    @pytest.fixture
    def captured(self, monkeypatch) -> dict[str, object]:
        box: dict[str, object] = {"calls": []}

        async def _fake_execute(
            sql: str, params: list[str | int | float | None]
        ) -> list[object]:
            calls = box["calls"]
            assert isinstance(calls, list)
            calls.append((sql, params))
            return []

        monkeypatch.setattr(HybridSearch, "_execute", staticmethod(_fake_execute))
        return box

    async def _capture(
        self,
        captured: dict[str, object],
        model: type[Model],
        query_text: str | None,
        text_weight: float,
        *,
        namespace: str | None = None,
        min_distance: float | None = None,
        filters: dict[str, object] | None = None,
    ) -> tuple[str, list[object]]:
        await HybridSearch(
            model=model,
            vector_weight=1.0 - text_weight,
            text_weight=text_weight,
            namespace=namespace,
        ).search(
            query_vector=[0.1, 0.2, 0.3],
            query_text=query_text,
            min_distance=min_distance,
            filters=filters,
        )
        calls = captured["calls"]
        assert isinstance(calls, list)
        sql, params = calls[-1]
        assert isinstance(sql, str)
        assert isinstance(params, list)
        return sql, params

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_no_filters_keeps_sql_identical(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        omitted_sql, omitted_params = await self._capture(
            captured, SearchEntity, query_text, text_weight
        )
        empty_sql, empty_params = await self._capture(
            captured, SearchEntity, query_text, text_weight, filters={}
        )

        assert empty_sql == omitted_sql
        assert empty_params == omitted_params

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_equality_filter_binds_value_as_parameter(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        sql, params = await self._capture(
            captured,
            SearchEntity,
            query_text,
            text_weight,
            filters={"name": "alice"},
        )

        combined = bool(query_text) and text_weight > 0
        placeholder = "$6" if combined else "$3"
        assert f't."name" = {placeholder}' in sql
        assert "alice" not in sql
        assert params[-1] == "alice"

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_none_equality_uses_is_null(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        sql, params = await self._capture(
            captured,
            SearchEntity,
            query_text,
            text_weight,
            filters={"name": None},
        )

        assert 't."name" IS NULL' in sql
        assert 't."name" =' not in sql
        combined = bool(query_text) and text_weight > 0
        assert len(params) == (5 if combined else 2)

    @pytest.mark.asyncio
    @_SEARCH_BRANCHES
    async def test_list_value_uses_in_with_numbered_params(
        self, captured, query_text: str | None, text_weight: float
    ) -> None:
        sql, params = await self._capture(
            captured,
            SearchEntity,
            query_text,
            text_weight,
            filters={"name": ["alice", "bob"]},
        )

        combined = bool(query_text) and text_weight > 0
        first = "$6" if combined else "$3"
        second = "$7" if combined else "$4"
        assert f't."name" IN ({first}, {second})' in sql
        assert "alice" not in sql
        assert "bob" not in sql
        assert params[-2:] == ["alice", "bob"]

    @pytest.mark.asyncio
    async def test_in_operator_key_and_tuple_value(self, captured) -> None:
        sql, params = await self._capture(
            captured,
            SearchEntity,
            None,
            0.3,
            filters={"name__in": ("alice", "bob")},
        )

        assert 't."name" IN ($3, $4)' in sql
        assert params[-2:] == ["alice", "bob"]

    @pytest.mark.asyncio
    async def test_filter_placeholder_follows_min_distance_and_namespace(
        self, captured
    ) -> None:
        sql, params = await self._capture(
            captured,
            NsSearchEntity,
            "machine learning",
            0.3,
            namespace="tenant-a",
            min_distance=0.5,
            filters={"name": "alice"},
        )

        # combined: $1..$5 base, $6 min_distance, $7 namespace, $8 filter
        assert 'AND t."namespace" = $7' in sql
        assert 'AND t."name" = $8' in sql
        assert params[-2:] == ["tenant-a", "alice"]

    @pytest.mark.asyncio
    async def test_filter_placeholder_in_vector_only_branch(self, captured) -> None:
        sql, params = await self._capture(
            captured,
            NsSearchEntity,
            None,
            0.3,
            namespace="tenant-a",
            filters={"name": "alice"},
        )

        # vector-only: $1 vector, $2 max_results, $3 namespace, $4 filter
        assert 'AND t."namespace" = $3' in sql
        assert 'AND t."name" = $4' in sql
        assert params[-2:] == ["tenant-a", "alice"]

    @pytest.mark.asyncio
    async def test_multiple_filters_are_anded(self, captured) -> None:
        sql, params = await self._capture(
            captured,
            SearchEntity,
            None,
            0.3,
            filters={"name": "alice", "description": ["a", "b"]},
        )

        assert 't."name" = $3 AND t."description" IN ($4, $5)' in sql
        assert params[-3:] == ["alice", "a", "b"]

    @pytest.mark.asyncio
    async def test_mapped_field_filters_on_projected_column(self, captured) -> None:
        """The ``tenant`` field projects ``namespace`` — filter uses the column."""
        sql, params = await self._capture(
            captured,
            RenamedNsSearchEntity,
            None,
            0.3,
            filters={"tenant": "tenant-a"},
        )

        assert 't."namespace" = $3' in sql
        assert 't."tenant"' not in sql
        assert params[-1] == "tenant-a"

    @pytest.mark.asyncio
    async def test_unknown_field_raises(self, captured) -> None:
        with pytest.raises(HybridSearchError, match="Unknown filter field"):
            await self._capture(
                captured, SearchEntity, None, 0.3, filters={"missing": "x"}
            )

    @pytest.mark.asyncio
    @pytest.mark.parametrize("key", ["name__gte", "name__contains", "name__lt"])
    async def test_unsupported_operator_raises(self, captured, key: str) -> None:
        with pytest.raises(HybridSearchError, match="Unsupported filter operator"):
            await self._capture(captured, SearchEntity, None, 0.3, filters={key: "x"})

    @pytest.mark.asyncio
    async def test_empty_in_list_raises(self, captured) -> None:
        with pytest.raises(HybridSearchError, match="at least one value"):
            await self._capture(captured, SearchEntity, None, 0.3, filters={"name": []})

    @pytest.mark.asyncio
    async def test_none_inside_in_list_raises(self, captured) -> None:
        with pytest.raises(HybridSearchError, match="does not accept None"):
            await self._capture(
                captured, SearchEntity, None, 0.3, filters={"name": ["alice", None]}
            )

    @pytest.mark.asyncio
    async def test_in_operator_needs_sequence(self, captured) -> None:
        with pytest.raises(HybridSearchError, match="needs a list/tuple"):
            await self._capture(
                captured, SearchEntity, None, 0.3, filters={"name__in": "alice"}
            )

    @pytest.mark.asyncio
    async def test_unsupported_value_type_raises(self, captured) -> None:
        with pytest.raises(HybridSearchError, match="Unsupported filter value"):
            await self._capture(
                captured, SearchEntity, None, 0.3, filters={"name": {"a": 1}}
            )

    @pytest.mark.asyncio
    async def test_empty_key_raises(self, captured) -> None:
        with pytest.raises(HybridSearchError, match="non-empty model field"):
            await self._capture(captured, SearchEntity, None, 0.3, filters={"": "x"})


# ---------------------------------------------------------------------------
# hybrid_filter_matches — Python-side filter evaluation for hydrated hits
# ---------------------------------------------------------------------------


class TestHybridFilterMatches:
    """``hybrid_filter_matches`` evaluates general filters against an instance.

    Graph-branch hits are hydrated after their SQL statement runs; this helper
    applies the same filter contract in Python so branches the composed
    builders cannot filter in SQL still respect ``filters``.
    """

    @staticmethod
    def _instance() -> SearchEntity:
        return SearchEntity(
            id=uuid4(),
            name="near",
            embedding=[1.0, 0.0, 0.0],
            description="doc",
        )

    def test_no_filters_matches(self) -> None:
        instance = self._instance()
        assert hybrid_filter_matches(SearchEntity, instance, None) is True
        assert hybrid_filter_matches(SearchEntity, instance, {}) is True

    @pytest.mark.parametrize(
        ("filters", "expected"),
        [
            ({"name": "near"}, True),
            ({"name": "far"}, False),
            ({"name": ["near", "far"]}, True),
            ({"name__in": ("far", "other")}, False),
            ({"name": None}, False),
        ],
        ids=["equality-hit", "equality-miss", "in-hit", "in-miss", "is-null-miss"],
    )
    def test_scalar_and_membership_terms(
        self, filters: HybridFilters, expected: bool
    ) -> None:
        instance = self._instance()
        assert hybrid_filter_matches(SearchEntity, instance, filters) is expected

    def test_null_field_matches_none_filter(self) -> None:
        instance = self._instance()
        instance.__dict__["description"] = None
        assert (
            hybrid_filter_matches(SearchEntity, instance, {"description": None}) is True
        )
        assert (
            hybrid_filter_matches(SearchEntity, instance, {"description": "doc"})
            is False
        )

    def test_missing_instance_attribute_matches_no_filter(self) -> None:
        """A partial instance never loaded the column — excluded, not NULL."""
        instance = self._instance()
        instance.__dict__.pop("description")
        assert (
            hybrid_filter_matches(SearchEntity, instance, {"description": None})
            is False
        )
        assert (
            hybrid_filter_matches(SearchEntity, instance, {"description": "doc"})
            is False
        )
        # Unrelated terms still evaluate normally.
        assert hybrid_filter_matches(SearchEntity, instance, {"name": "near"}) is True

    def test_unknown_field_raises(self) -> None:
        instance = self._instance()
        with pytest.raises(HybridSearchError, match="Unknown filter field"):
            hybrid_filter_matches(SearchEntity, instance, {"missing": "x"})
