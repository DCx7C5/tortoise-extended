"""Tests for HNSWIndex and IVFFlatIndex."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from tortoise.expressions import RawSQL
from tortoise.fields import TextField
from tortoise.models import Model

from tortoise_extended.exceptions import IndexDefinitionError
from tortoise_extended.expressions.graph_filters import (
    CosineDistanceOp,
    InnerProductOp,
    L2DistanceOp,
    get_vector_filters,
)
from tortoise_extended.fields import (
    BitVectorField,
    SparseVectorField,
    VectorField,
)
from tortoise_extended.indexes.hnsw_index import HNSWIndex, IVFFlatIndex


class FakeSchemaGenerator:
    """Minimal schema-generator stand-in exposing the helper methods."""

    def _qualify_table_name(self, table_name: str, schema: str | None) -> str:
        if schema is None:
            return f'"{table_name}"'
        return f'"{schema}"."{table_name}"'

    def _get_index_name(
        self, prefix: str, model: FakeModel, field_names: list[str]
    ) -> str:
        return f"{prefix}_{type(model).__name__}_{'_'.join(field_names)}"

    def _format_index_fields(self, field_names: list[str]) -> str:
        return ", ".join(f'"{f}"' for f in field_names)


class FakeModel:
    """Minimal model stand-in with the _meta surface get_sql reads."""

    def __init__(self, db_table: str, schema: str | None = None) -> None:
        self._meta = SimpleNamespace(db_table=db_table, schema=schema)


class TestHNSWIndex:
    def test_default_params(self) -> None:
        idx = HNSWIndex(fields=("embedding",))
        assert idx.INDEX_TYPE == "hnsw"
        assert idx.m == 16
        assert idx.ef_construction == 200
        assert idx.dist_metric == "vector_l2_ops"

    def test_custom_params(self) -> None:
        idx = HNSWIndex(
            fields=("embedding",),
            m=32,
            ef_construction=400,
            dist_metric="vector_cosine_ops",
        )
        assert idx.m == 32
        assert idx.ef_construction == 400
        assert idx.dist_metric == "vector_cosine_ops"

    def test_dist_metric_validation(self) -> None:
        with pytest.raises(IndexDefinitionError, match="Invalid dist_metric"):
            HNSWIndex(fields=("embedding",), dist_metric="euclidean")

    @pytest.mark.parametrize(
        "metric",
        ["vector_unknown_ops", "bit_cosine_ops", "sparsevec_ip_l2_ops"],
    )
    def test_unknown_dist_metric_rejected(self, metric: str) -> None:
        with pytest.raises(IndexDefinitionError, match="Invalid dist_metric"):
            HNSWIndex(fields=("embedding",), dist_metric=metric)

    def test_dist_metric_valid_options(self) -> None:
        for metric in (
            "vector_l2_ops",
            "vector_ip_ops",
            "vector_cosine_ops",
            "vector_l1_ops",
            "halfvec_l2_ops",
            "halfvec_ip_ops",
            "halfvec_cosine_ops",
            "halfvec_l1_ops",
            "sparsevec_l2_ops",
            "sparsevec_ip_ops",
            "sparsevec_cosine_ops",
            "sparsevec_l1_ops",
            "bit_hamming_ops",
            "bit_jaccard_ops",
        ):
            idx = HNSWIndex(fields=("embedding",), dist_metric=metric)
            assert idx.dist_metric == metric

    def test_describe(self) -> None:
        idx = HNSWIndex(fields=("embedding",), m=32)
        desc = idx.describe()
        assert desc["type"] == "hnsw"
        assert desc["m"] == 32
        assert desc["ef_construction"] == 200

    def test_deconstruct(self) -> None:
        idx = HNSWIndex(fields=("embedding",), m=32, name="my_idx")
        path, _args, kwargs = idx.deconstruct()
        assert "HNSWIndex" in path
        assert kwargs["fields"] == ["embedding"]
        assert kwargs["m"] == 32
        assert kwargs["name"] == "my_idx"

    def test_repr(self) -> None:
        idx = HNSWIndex(fields=("embedding",))
        assert "HNSWIndex" in repr(idx)


class TestIVFFlatIndex:
    def test_default_params(self) -> None:
        idx = IVFFlatIndex(fields=("embedding",))
        assert idx.INDEX_TYPE == "ivfflat"
        assert idx.lists == 100
        assert idx.dist_metric == "vector_l2_ops"

    def test_custom_params(self) -> None:
        idx = IVFFlatIndex(
            fields=("embedding",), lists=200, dist_metric="vector_ip_ops"
        )
        assert idx.lists == 200
        assert idx.dist_metric == "vector_ip_ops"

    def test_dist_metric_validation(self) -> None:
        with pytest.raises(IndexDefinitionError, match="Invalid dist_metric"):
            IVFFlatIndex(fields=("embedding",), dist_metric="vector_cosine_ops")

    def test_dist_metric_valid_options(self) -> None:
        for metric in (
            "vector_l2_ops",
            "vector_ip_ops",
            "halfvec_l2_ops",
            "halfvec_ip_ops",
            "bit_hamming_ops",
        ):
            idx = IVFFlatIndex(fields=("embedding",), dist_metric=metric)
            assert idx.dist_metric == metric

    @pytest.mark.parametrize(
        "metric",
        [
            "bit_jaccard_ops",
            "sparsevec_l2_ops",
            "sparsevec_ip_ops",
            "sparsevec_cosine_ops",
            "sparsevec_l1_ops",
            "vector_l1_ops",
            "halfvec_l1_ops",
        ],
    )
    def test_dist_metric_rejected(self, metric: str) -> None:
        with pytest.raises(IndexDefinitionError, match="Invalid dist_metric"):
            IVFFlatIndex(fields=("bits",), dist_metric=metric)

    def test_describe(self) -> None:
        idx = IVFFlatIndex(fields=("embedding",), lists=200)
        desc = idx.describe()
        assert desc["type"] == "ivfflat"
        assert desc["lists"] == 200

    def test_deconstruct(self) -> None:
        idx = IVFFlatIndex(fields=("embedding",), lists=200, name="my_ivf")
        path, _args, kwargs = idx.deconstruct()
        assert "IVFFlatIndex" in path
        assert kwargs["lists"] == 200
        assert kwargs["name"] == "my_ivf"


class TestHNSWIndexSql:
    """HNSWIndex.get_sql() DDL generation."""

    def test_get_sql_safe(self) -> None:
        idx = HNSWIndex(fields=("embedding",), m=32, ef_construction=400)
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=True)
        assert sql.startswith('CREATE INDEX IF NOT EXISTS "hnsw_FakeModel_embedding"')
        assert '"chunks"' in sql
        assert 'USING hnsw ("embedding" vector_l2_ops)' in sql
        assert "WITH (m = 32, ef_construction = 400);" in sql

    def test_get_sql_unsafe_custom(self) -> None:
        idx = HNSWIndex(
            fields=("embedding",),
            name="emb_idx",
            dist_metric="vector_cosine_ops",
        )
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=False)
        assert sql.startswith('CREATE INDEX "emb_idx"')
        assert "IF NOT EXISTS" not in sql
        assert "vector_cosine_ops" in sql

    def test_get_sql_escapes_embedded_quote_name(self) -> None:
        """A custom name containing SQL must stay inside the quoted identifier."""
        idx = HNSWIndex(fields=("embedding",), name='x"; DROP TABLE t;--')
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=False)
        # The embedded double quote is escaped as "" — the full payload stays
        # inside one quoted identifier, so it cannot break out of the DDL.
        assert sql.startswith('CREATE INDEX "x""; DROP TABLE t;--" ON "chunks" ')


class TestIVFFlatIndexSql:
    """IVFFlatIndex.get_sql() DDL generation."""

    def test_get_sql_safe(self) -> None:
        idx = IVFFlatIndex(fields=("embedding",), lists=200)
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=True)
        assert sql.startswith(
            'CREATE INDEX IF NOT EXISTS "ivfflat_FakeModel_embedding"'
        )
        assert 'USING ivfflat ("embedding" vector_l2_ops)' in sql
        assert "WITH (lists = 200);" in sql

    def test_get_sql_unsafe_custom(self) -> None:
        idx = IVFFlatIndex(
            fields=("embedding",),
            name="ivf_idx",
            lists=50,
            dist_metric="vector_ip_ops",
        )
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=False)
        assert sql.startswith('CREATE INDEX "ivf_idx"')
        assert "IF NOT EXISTS" not in sql
        assert "vector_ip_ops" in sql
        assert "WITH (lists = 50);" in sql

    def test_get_sql_escapes_embedded_quote_name(self) -> None:
        """A custom name containing SQL must stay inside the quoted identifier."""
        idx = IVFFlatIndex(fields=("embedding",), name='x"; DROP TABLE t;--')
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=False)
        assert sql.startswith('CREATE INDEX "x""; DROP TABLE t;--" ON "chunks" ')


class TestDialectGuard:
    """G8 — HNSW/IVFFlat/GiST must refuse non-PostgreSQL schema generators."""

    def _sqlite_generator(self) -> FakeSchemaGenerator:
        gen = FakeSchemaGenerator()
        gen.DIALECT = "sqlite"
        return gen

    def test_hnsw_raises_on_sqlite(self) -> None:
        idx = HNSWIndex(fields=("embedding",))
        with pytest.raises(IndexDefinitionError, match="PostgreSQL-only"):
            idx.get_sql(self._sqlite_generator(), FakeModel("chunks"), safe=True)

    def test_ivfflat_raises_on_sqlite(self) -> None:
        idx = IVFFlatIndex(fields=("embedding",))
        with pytest.raises(IndexDefinitionError, match="PostgreSQL-only"):
            idx.get_sql(self._sqlite_generator(), FakeModel("chunks"), safe=True)

    def test_hnsw_accepts_postgres(self) -> None:
        gen = FakeSchemaGenerator()
        gen.DIALECT = "postgres"
        sql = HNSWIndex(fields=("embedding",)).get_sql(
            gen, FakeModel("chunks"), safe=False
        )
        assert sql.startswith('CREATE INDEX "hnsw_FakeModel_embedding"')


# ---------------------------------------------------------------------------
# TODO 3009 — opclass / operator / filter consistency (code and docs)
# ---------------------------------------------------------------------------

DOCS_INDEXES = Path(__file__).resolve().parents[1] / "docs" / "api" / "indexes.md"

_OPCLASS_PAIRINGS: tuple[tuple[str, str, str], ...] = (
    ("vector_l2_ops", "<->", "__l2_distance"),
    ("vector_ip_ops", "<#>", "__inner_product"),
    ("vector_cosine_ops", "<=>", "__cosine_distance"),
)

_OPCLASS_OPERATORS: dict[str, str] = {
    "vector_l2_ops": L2DistanceOp.l2_distance.value,
    "vector_ip_ops": InnerProductOp.inner_product.value,
    "vector_cosine_ops": CosineDistanceOp.cosine_distance.value,
}


def _distance_metrics_rows() -> list[list[str]]:
    """Return the data rows of the ``### Distance Metrics`` table in the docs."""
    text = DOCS_INDEXES.read_text(encoding="utf-8")
    # Fail loudly (IndexError) if the heading is renamed — the table is a contract.
    section = text.split("### Distance Metrics", 1)[1].split("\n### ", 1)[0]
    rows: list[list[str]] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 4 or not cells[0].startswith("`"):
            continue  # header / separator row
        rows.append(cells)
    return rows


class TestOpclassFilterDocConsistency:
    """TODO 3009 — every opclass/operator/filter pairing must agree in code AND docs.

    An index is only used by the operator of its opclass; a mismatched pair
    silently falls back to a sequential scan, so code and documentation must
    not drift apart.
    """

    @pytest.mark.parametrize(("opclass", "operator", "query_filter"), _OPCLASS_PAIRINGS)
    def test_code_states_pairing(
        self, opclass: str, operator: str, query_filter: str
    ) -> None:
        # The opclass is accepted by the index type (constructor validates it).
        idx = HNSWIndex(fields=("embedding",), dist_metric=opclass)
        assert idx.dist_metric == opclass
        # The comparator for this opclass carries exactly this operator.
        assert _OPCLASS_OPERATORS[opclass].strip() == operator
        # The matching query filter is registered for VectorField.
        filters = get_vector_filters("embedding", "embedding")
        assert f"embedding{query_filter}" in filters

    @pytest.mark.parametrize(("opclass", "operator", "query_filter"), _OPCLASS_PAIRINGS)
    def test_docs_state_pairing(
        self, opclass: str, operator: str, query_filter: str
    ) -> None:
        matching = [row for row in _distance_metrics_rows() if row[0] == f"`{opclass}`"]
        assert len(matching) == 1, f"expected exactly one docs row for {opclass}"
        _doc_opclass, doc_operator, _description, doc_filter = matching[0]
        assert doc_operator == f"`{operator}`"
        assert doc_filter == f"`{query_filter}`"


# ---------------------------------------------------------------------------
# 4935 — opclass cross-check at get_sql: field family vs dist_metric family
# ---------------------------------------------------------------------------

_DIMS = 3


class OpclassVectorModel(Model):
    """Model with a plain ``vector`` column."""

    embedding = VectorField(dimensions=_DIMS)

    class Meta:
        table = "opclass_vector_model"


class OpclassHalfvecModel(Model):
    """Model with a ``halfvec`` column (a ``VectorField(vector_type="halfvec")``)."""

    embedding = VectorField(dimensions=_DIMS, vector_type="halfvec")

    class Meta:
        table = "opclass_halfvec_model"


class OpclassSparseVectorModel(Model):
    """Model with a ``sparsevec`` column."""

    embedding = SparseVectorField(dimensions=_DIMS)

    class Meta:
        table = "opclass_sparse_vector_model"


class OpclassBitVectorModel(Model):
    """Model with a ``bit`` column."""

    bits = BitVectorField(dimensions=_DIMS)

    class Meta:
        table = "opclass_bit_vector_model"


class OpclassTextModel(Model):
    """Model with a non-vector column."""

    text = TextField()

    class Meta:
        table = "opclass_text_model"


class OpclassMixedModel(Model):
    """Model with two vector-ish columns of different field classes."""

    embedding = VectorField(dimensions=_DIMS)
    bits = BitVectorField(dimensions=_DIMS)

    class Meta:
        table = "opclass_mixed_model"


class OpclassMixedPrecisionModel(Model):
    """Model with a ``vector`` column and a ``halfvec`` column."""

    full = VectorField(dimensions=_DIMS)
    half = VectorField(dimensions=_DIMS, vector_type="halfvec")

    class Meta:
        table = "opclass_mixed_precision_model"


_IndexCls = type[HNSWIndex] | type[IVFFlatIndex]

# (index_cls, model, field_name, dist_metric) — every metric is in the index's
# constructor-valid set AND matches the field's family.
_VALID_OPCLASS_CASES: tuple[tuple[_IndexCls, type[Model], str, str], ...] = (
    (HNSWIndex, OpclassVectorModel, "embedding", "vector_l2_ops"),
    (HNSWIndex, OpclassVectorModel, "embedding", "vector_ip_ops"),
    (HNSWIndex, OpclassVectorModel, "embedding", "vector_cosine_ops"),
    (HNSWIndex, OpclassVectorModel, "embedding", "vector_l1_ops"),
    (HNSWIndex, OpclassHalfvecModel, "embedding", "halfvec_l2_ops"),
    (HNSWIndex, OpclassHalfvecModel, "embedding", "halfvec_ip_ops"),
    (HNSWIndex, OpclassHalfvecModel, "embedding", "halfvec_cosine_ops"),
    (HNSWIndex, OpclassHalfvecModel, "embedding", "halfvec_l1_ops"),
    (HNSWIndex, OpclassSparseVectorModel, "embedding", "sparsevec_l2_ops"),
    (HNSWIndex, OpclassSparseVectorModel, "embedding", "sparsevec_ip_ops"),
    (HNSWIndex, OpclassSparseVectorModel, "embedding", "sparsevec_cosine_ops"),
    (HNSWIndex, OpclassSparseVectorModel, "embedding", "sparsevec_l1_ops"),
    (HNSWIndex, OpclassBitVectorModel, "bits", "bit_hamming_ops"),
    (HNSWIndex, OpclassBitVectorModel, "bits", "bit_jaccard_ops"),
    (IVFFlatIndex, OpclassVectorModel, "embedding", "vector_l2_ops"),
    (IVFFlatIndex, OpclassVectorModel, "embedding", "vector_ip_ops"),
    (IVFFlatIndex, OpclassHalfvecModel, "embedding", "halfvec_l2_ops"),
    (IVFFlatIndex, OpclassHalfvecModel, "embedding", "halfvec_ip_ops"),
    (IVFFlatIndex, OpclassBitVectorModel, "bits", "bit_hamming_ops"),
)

# (index_cls, model, field_name, field_class, dist_metric, allowed text)
_MISMATCH_CASES: tuple[tuple[_IndexCls, type[Model], str, str, str, str], ...] = (
    (
        HNSWIndex,
        OpclassBitVectorModel,
        "bits",
        "BitVectorField",
        "vector_cosine_ops",
        "bit_hamming_ops, bit_jaccard_ops",
    ),
    (
        HNSWIndex,
        OpclassVectorModel,
        "embedding",
        "VectorField",
        "bit_hamming_ops",
        "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
    ),
    (
        HNSWIndex,
        OpclassVectorModel,
        "embedding",
        "VectorField",
        "sparsevec_l2_ops",
        "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
    ),
    (
        HNSWIndex,
        OpclassVectorModel,
        "embedding",
        "VectorField",
        "halfvec_cosine_ops",
        "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
    ),
    (
        HNSWIndex,
        OpclassSparseVectorModel,
        "embedding",
        "SparseVectorField",
        "vector_cosine_ops",
        "sparsevec_cosine_ops, sparsevec_ip_ops, sparsevec_l1_ops, sparsevec_l2_ops",
    ),
    (
        HNSWIndex,
        OpclassHalfvecModel,
        "embedding",
        "VectorField",
        "vector_cosine_ops",
        "halfvec_cosine_ops, halfvec_ip_ops, halfvec_l1_ops, halfvec_l2_ops",
    ),
    (
        HNSWIndex,
        OpclassHalfvecModel,
        "embedding",
        "VectorField",
        "sparsevec_l2_ops",
        "halfvec_cosine_ops, halfvec_ip_ops, halfvec_l1_ops, halfvec_l2_ops",
    ),
    (
        HNSWIndex,
        OpclassTextModel,
        "text",
        "TextField",
        "vector_cosine_ops",
        "none",
    ),
    (
        IVFFlatIndex,
        OpclassBitVectorModel,
        "bits",
        "BitVectorField",
        "vector_l2_ops",
        "bit_hamming_ops",
    ),
    (
        IVFFlatIndex,
        OpclassVectorModel,
        "embedding",
        "VectorField",
        "bit_hamming_ops",
        "vector_ip_ops, vector_l2_ops",
    ),
    (
        IVFFlatIndex,
        OpclassVectorModel,
        "embedding",
        "VectorField",
        "halfvec_l2_ops",
        "vector_ip_ops, vector_l2_ops",
    ),
    (
        IVFFlatIndex,
        OpclassHalfvecModel,
        "embedding",
        "VectorField",
        "vector_l2_ops",
        "halfvec_ip_ops, halfvec_l2_ops",
    ),
    (
        IVFFlatIndex,
        OpclassSparseVectorModel,
        "embedding",
        "SparseVectorField",
        "vector_l2_ops",
        "none",
    ),
    (
        IVFFlatIndex,
        OpclassTextModel,
        "text",
        "TextField",
        "bit_hamming_ops",
        "none",
    ),
)


class TestOpclassCrossCheckValid:
    """4935 — matching field family and opclass emit the same DDL as before."""

    @pytest.mark.parametrize(
        ("index_cls", "model", "field_name", "metric"),
        _VALID_OPCLASS_CASES,
    )
    def test_valid_opclass_emits_ddl(
        self,
        index_cls: _IndexCls,
        model: type[Model],
        field_name: str,
        metric: str,
    ) -> None:
        idx = index_cls(fields=(field_name,), dist_metric=metric)
        sql = idx.get_sql(FakeSchemaGenerator(), model, safe=False)
        assert f"USING {idx.INDEX_TYPE}" in sql
        assert f'ON "{model._meta.db_table}"' in sql
        assert f'"{field_name}" {metric}' in sql


class TestOpclassCrossCheckMismatch:
    """4935 — a field whose family cannot use dist_metric raises on get_sql."""

    @pytest.mark.parametrize(
        ("index_cls", "model", "field_name", "field_class", "metric", "allowed"),
        _MISMATCH_CASES,
    )
    def test_mismatch_raises_with_full_context(
        self,
        index_cls: _IndexCls,
        model: type[Model],
        field_name: str,
        field_class: str,
        metric: str,
        allowed: str,
    ) -> None:
        idx = index_cls(fields=(field_name,), dist_metric=metric)
        with pytest.raises(IndexDefinitionError) as exc_info:
            idx.get_sql(FakeSchemaGenerator(), model, safe=False)
        message = str(exc_info.value)
        assert message.startswith(f"{index_cls.__name__} field {field_name!r}")
        assert f"on {model.__name__} is a {field_class}" in message
        assert f"cannot use dist_metric {metric!r}" in message
        assert f"allowed metrics for {field_class}: {allowed}" in message


class TestOpclassCrossCheckMixedIndex:
    """4935 — mixed-type indexes are checked field by field, both orderings."""

    @pytest.mark.parametrize(
        ("fields", "index_cls", "metric", "offender", "field_class", "allowed"),
        [
            (
                ("embedding", "bits"),
                HNSWIndex,
                "vector_cosine_ops",
                "bits",
                "BitVectorField",
                "bit_hamming_ops, bit_jaccard_ops",
            ),
            (
                ("bits", "embedding"),
                HNSWIndex,
                "vector_cosine_ops",
                "bits",
                "BitVectorField",
                "bit_hamming_ops, bit_jaccard_ops",
            ),
            (
                ("embedding", "bits"),
                HNSWIndex,
                "bit_hamming_ops",
                "embedding",
                "VectorField",
                "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
            ),
            (
                ("bits", "embedding"),
                HNSWIndex,
                "bit_hamming_ops",
                "embedding",
                "VectorField",
                "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
            ),
            (
                ("embedding", "bits"),
                IVFFlatIndex,
                "vector_l2_ops",
                "bits",
                "BitVectorField",
                "bit_hamming_ops",
            ),
        ],
    )
    def test_mixed_index_names_offending_field(
        self,
        fields: tuple[str, ...],
        index_cls: _IndexCls,
        metric: str,
        offender: str,
        field_class: str,
        allowed: str,
    ) -> None:
        idx = index_cls(fields=fields, dist_metric=metric)
        with pytest.raises(IndexDefinitionError) as exc_info:
            idx.get_sql(FakeSchemaGenerator(), OpclassMixedModel, safe=False)
        message = str(exc_info.value)
        assert f"field {offender!r}" in message
        assert f"on OpclassMixedModel is a {field_class}" in message
        assert f"cannot use dist_metric {metric!r}" in message
        assert f"allowed metrics for {field_class}: {allowed}" in message


class TestOpclassCrossCheckMixedPrecision:
    """4935 — ``vector`` and ``halfvec`` VectorFields are distinct families."""

    @pytest.mark.parametrize(
        ("fields", "metric", "offender", "allowed"),
        [
            (
                ("full", "half"),
                "vector_l2_ops",
                "half",
                "halfvec_cosine_ops, halfvec_ip_ops, halfvec_l1_ops, halfvec_l2_ops",
            ),
            (
                ("full", "half"),
                "halfvec_l2_ops",
                "full",
                "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
            ),
            (
                ("half", "full"),
                "halfvec_l2_ops",
                "full",
                "vector_cosine_ops, vector_ip_ops, vector_l1_ops, vector_l2_ops",
            ),
        ],
    )
    def test_vector_type_mismatch_names_offender(
        self,
        fields: tuple[str, ...],
        metric: str,
        offender: str,
        allowed: str,
    ) -> None:
        idx = HNSWIndex(fields=fields, dist_metric=metric)
        with pytest.raises(IndexDefinitionError) as exc_info:
            idx.get_sql(FakeSchemaGenerator(), OpclassMixedPrecisionModel, safe=False)
        message = str(exc_info.value)
        assert f"field {offender!r}" in message
        assert "on OpclassMixedPrecisionModel is a VectorField" in message
        assert f"allowed metrics for VectorField: {allowed}" in message


class TestOpclassCrossCheckSkippedPaths:
    """4935 — expression indexes and models/fields without real field objects are skipped."""

    @pytest.mark.parametrize(
        ("index_cls", "metric"),
        [
            (HNSWIndex, "halfvec_cosine_ops"),
            (HNSWIndex, "bit_hamming_ops"),
            (HNSWIndex, "sparsevec_l2_ops"),
            (IVFFlatIndex, "halfvec_l2_ops"),
            (IVFFlatIndex, "bit_hamming_ops"),
        ],
    )
    def test_raw_expression_index_skips_cross_check(
        self, index_cls: _IndexCls, metric: str
    ) -> None:
        # Every metric is mismatched for OpclassVectorModel's column, yet a raw
        # SQL expression carries no field object to cross-check.
        idx = index_cls(RawSQL("embedding"), dist_metric=metric)
        sql = idx.get_sql(FakeSchemaGenerator(), OpclassVectorModel, safe=False)
        assert f"USING {idx.INDEX_TYPE}" in sql
        assert metric in sql

    @pytest.mark.parametrize("index_cls", [HNSWIndex, IVFFlatIndex])
    def test_unknown_field_name_skips_cross_check(self, index_cls: _IndexCls) -> None:
        idx = index_cls(fields=("missing",), dist_metric="bit_hamming_ops")
        sql = idx.get_sql(FakeSchemaGenerator(), OpclassVectorModel, safe=False)
        assert '"missing" bit_hamming_ops' in sql

    @pytest.mark.parametrize("index_cls", [HNSWIndex, IVFFlatIndex])
    def test_model_without_fields_map_skips_cross_check(
        self, index_cls: _IndexCls
    ) -> None:
        idx = index_cls(fields=("embedding",), dist_metric="bit_hamming_ops")
        sql = idx.get_sql(FakeSchemaGenerator(), FakeModel("chunks"), safe=False)
        assert '"embedding" bit_hamming_ops' in sql
