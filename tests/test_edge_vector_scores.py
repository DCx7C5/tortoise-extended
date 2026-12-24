"""Integration tests for ``edge_vector_scores()`` against live PostgreSQL.

``edge_vector_scores`` scores the edges incident to one node by pgvector cosine
distance on a declared ``VectorField`` / ``SparseVectorField`` column.  These
tests exercise the real queryset/SQL path (ordering, limit, NULL exclusion,
custom fields, sparse vectors, soft-delete and namespace filters, renamed
endpoints) and the up-front ``GraphError`` validation paths.

Requires the docker stack (see ``docker-compose.dev.yml``): PostgreSQL on
``127.0.0.1:5434``, database ``tortoise_test``.  The module is skipped when that
database is not reachable.  The DSN honours ``TORTOISE_TEST_DB``.
"""

import datetime as dt
import math
import uuid
from collections.abc import AsyncGenerator

import pytest
from tortoise import Tortoise, fields
from tortoise.models import Model

import tortoise_extended  # noqa: F401 — apply patches
from tortoise_extended import VectorField
from tortoise_extended.exceptions import GraphError
from tortoise_extended.expressions.graph_vector_search import edge_vector_scores
from tortoise_extended.fields import SparseVectorField
from tortoise_extended.models import Edge, Node
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Test models
# ---------------------------------------------------------------------------


class VecNode(Node):
    """Node providing UUID endpoint ids for the incident-edge tests."""

    class Meta:
        table = "evs_nodes"
        indexes = (("namespace", "depth"),)


class VectorEdge(Edge):
    """Edge declaring a nullable dense 3-dimensional embedding column."""

    embedding = VectorField(dimensions=3, null=True)

    class Meta:
        table = "evs_vector_edges"
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )


class RenamedVectorEdge(Edge):
    """Edge whose vector column is named ``vec`` instead of ``embedding``."""

    vec = VectorField(dimensions=3, null=True)

    class Meta:
        table = "evs_renamed_vector_edges"
        indexes = ()


class SparseVectorEdge(Edge):
    """Edge declaring a sparse 4-dimensional vector column."""

    sparse = SparseVectorField(dimensions=4, null=True)

    class Meta:
        table = "evs_sparse_vector_edges"
        indexes = ()


class SoftVectorEdge(Edge):
    """Edge whose soft-delete field is renamed onto the ``deleted_at`` column."""

    embedding = VectorField(dimensions=3, null=True)
    removed_at = fields.DatetimeField(source_field="deleted_at", null=True)

    class Meta:
        table = "evs_soft_vector_edges"
        indexes = ()


class RenamedEndpointEdge(Model):
    """Plain model without a ``namespace`` column, endpoints mapped by source_field."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    from_id = fields.UUIDField(source_field="source_id")
    to_id = fields.UUIDField(source_field="target_id")
    embedding = VectorField(dimensions=3, null=True)

    class Meta:
        table = "evs_renamed_endpoint_edges"


class NoEndpointEdge(Model):
    """Model lacking the ``source_id`` / ``target_id`` endpoint columns."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    embedding = VectorField(dimensions=3, null=True)

    class Meta:
        table = "evs_no_endpoint_edges"


class NoTargetEdge(Model):
    """Model declaring ``source_id`` but no ``target_id`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    embedding = VectorField(dimensions=3, null=True)

    class Meta:
        table = "evs_no_target_edges"


class ShiftedColumnEdge(Model):
    """Fields named ``source_id`` / ``target_id`` projecting other columns."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField(source_field="src")
    target_id = fields.UUIDField(source_field="dst")
    embedding = VectorField(dimensions=3, null=True)

    class Meta:
        table = "evs_shifted_column_edges"


# ---------------------------------------------------------------------------
# Config — skip the entire module if PG is not available
# ---------------------------------------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)

_TABLES = (
    "evs_nodes",
    "evs_vector_edges",
    "evs_renamed_vector_edges",
    "evs_sparse_vector_edges",
    "evs_soft_vector_edges",
    "evs_renamed_endpoint_edges",
    "evs_no_endpoint_edges",
    "evs_no_target_edges",
    "evs_shifted_column_edges",
)


@pytest.fixture(scope="module", autouse=True)
async def _init_db() -> AsyncGenerator[None, None]:
    """Initialize Tortoise against the live PostgreSQL test database."""
    _ = await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_edge_vector_scores"]},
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
    """Truncate all module tables before every test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} CASCADE")
    yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_QUERY = [1.0, 0.0, 0.0]
_DIAG_DISTANCE = 1.0 - 1.0 / math.sqrt(2.0)


async def _incident_pair() -> tuple[VecNode, VecNode]:
    """Create two persisted nodes used as edge endpoints."""
    node = await VecNode.create(name="hub", depth=0)
    other = await VecNode.create(name="other", depth=0)
    return node, other


async def _edge(
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    embedding: list[float] | None = None,
    *,
    namespace: str = "default",
) -> VectorEdge:
    return await VectorEdge.create(
        source_id=source_id,
        target_id=target_id,
        edge_type="rel",
        embedding=embedding,
        namespace=namespace,
    )


async def _soft_edge(
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    embedding: list[float] | None = None,
    *,
    namespace: str = "default",
    removed_at: dt.datetime | None = None,
) -> SoftVectorEdge:
    return await SoftVectorEdge.create(
        source_id=source_id,
        target_id=target_id,
        edge_type="rel",
        embedding=embedding,
        namespace=namespace,
        removed_at=removed_at,
    )


async def _renamed_vec_edge(
    source_id: uuid.UUID, target_id: uuid.UUID, vec: list[float]
) -> RenamedVectorEdge:
    return await RenamedVectorEdge.create(
        source_id=source_id, target_id=target_id, edge_type="rel", vec=vec
    )


async def _sparse_edge(
    source_id: uuid.UUID,
    target_id: uuid.UUID,
    sparse: dict[int, float] | None,
) -> SparseVectorEdge:
    return await SparseVectorEdge.create(
        source_id=source_id, target_id=target_id, edge_type="rel", sparse=sparse
    )


async def _renamed_edge(
    from_id: uuid.UUID, to_id: uuid.UUID, embedding: list[float]
) -> RenamedEndpointEdge:
    return await RenamedEndpointEdge.create(
        from_id=from_id, to_id=to_id, embedding=embedding
    )


# ---------------------------------------------------------------------------
# Core scoring
# ---------------------------------------------------------------------------


class TestEdgeVectorScores:
    """``edge_vector_scores()`` against live PostgreSQL."""

    @pytest.mark.asyncio
    async def test_orders_incident_edges_by_cosine_distance(self) -> None:
        node, other = await _incident_pair()
        unrelated = await VecNode.create(name="unrelated", depth=0)
        close = await _edge(node.pk, other.pk, [1.0, 0.0, 0.0])
        diag = await _edge(other.pk, node.pk, [1.0, 1.0, 0.0])
        ortho = await _edge(node.pk, other.pk, [0.0, 1.0, 0.0])
        opposite = await _edge(other.pk, node.pk, [-1.0, 0.0, 0.0])
        await _edge(unrelated.pk, other.pk, [1.0, 0.0, 0.0])

        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY
        )

        assert [pk for pk, _ in scores] == [
            close.pk,
            diag.pk,
            ortho.pk,
            opposite.pk,
        ]
        assert all(isinstance(pk, uuid.UUID) for pk, _ in scores)
        assert [distance for _, distance in scores] == pytest.approx(
            [0.0, _DIAG_DISTANCE, 1.0, 2.0], abs=1e-6
        )

    @pytest.mark.asyncio
    async def test_self_loop_edge_returned_once(self) -> None:
        node = await VecNode.create(name="loop", depth=0)
        loop = await _edge(node.pk, node.pk, [1.0, 0.0, 0.0])
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY
        )
        assert len(scores) == 1
        pk, distance = scores[0]
        assert pk == loop.pk
        assert distance == pytest.approx(0.0, abs=1e-6)

    @pytest.mark.asyncio
    async def test_null_embedding_rows_excluded(self) -> None:
        node, other = await _incident_pair()
        await _edge(node.pk, other.pk, None)
        await _edge(other.pk, node.pk, None)
        live = await _edge(node.pk, other.pk, [1.0, 0.0, 0.0])
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY
        )
        assert [pk for pk, _ in scores] == [live.pk]

    @pytest.mark.asyncio
    async def test_limit_caps_and_keeps_closest(self) -> None:
        node, other = await _incident_pair()
        embeddings = [
            [1.0, 0.0, 0.0],
            [1.0, 0.2, 0.0],
            [0.0, 1.0, 0.0],
            [-1.0, 0.0, 0.0],
        ]
        edges = [await _edge(node.pk, other.pk, emb) for emb in embeddings]
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY, limit=2
        )
        assert [pk for pk, _ in scores] == [edges[0].pk, edges[1].pk]

    @pytest.mark.asyncio
    async def test_default_limit_is_ten(self) -> None:
        node, other = await _incident_pair()
        created: list[VectorEdge] = []
        for index in range(12):
            angle = math.radians(15 * index)
            created.append(
                await _edge(
                    node.pk,
                    other.pk,
                    [math.cos(angle), math.sin(angle), 0.0],
                )
            )
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY
        )
        assert len(scores) == 10
        assert [pk for pk, _ in scores] == [edge.pk for edge in created[:10]]
        assert [distance for _, distance in scores] == sorted(
            distance for _, distance in scores
        )

    @pytest.mark.asyncio
    async def test_no_incident_edges_returns_empty(self) -> None:
        scores = await edge_vector_scores(
            VectorEdge, node_id=uuid.uuid4(), query_embedding=_QUERY
        )
        assert scores == []

    @pytest.mark.asyncio
    async def test_using_db_runs_on_given_connection(self) -> None:
        node, other = await _incident_pair()
        edge = await _edge(node.pk, other.pk, [1.0, 0.0, 0.0])
        conn = Tortoise.get_connection("default")
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY, using_db=conn
        )
        assert [pk for pk, _ in scores] == [edge.pk]


# ---------------------------------------------------------------------------
# Field selection and endpoint resolution
# ---------------------------------------------------------------------------


class TestEdgeVectorScoresFieldSelection:
    """``field=`` selects the vector column; invalid columns raise ``GraphError``."""

    @pytest.mark.asyncio
    async def test_custom_vector_field_name(self) -> None:
        node, other = await _incident_pair()
        edge = await _renamed_vec_edge(node.pk, other.pk, [0.0, 1.0, 0.0])
        scores = await edge_vector_scores(
            RenamedVectorEdge, node_id=node.pk, query_embedding=_QUERY, field="vec"
        )
        assert [pk for pk, _ in scores] == [edge.pk]
        assert scores[0][1] == pytest.approx(1.0, abs=1e-6)

    @pytest.mark.asyncio
    async def test_custom_field_requires_explicit_field_argument(self) -> None:
        with pytest.raises(GraphError, match="Unknown vector field 'embedding'"):
            await edge_vector_scores(
                RenamedVectorEdge, node_id=uuid.uuid4(), query_embedding=_QUERY
            )

    @pytest.mark.asyncio
    async def test_sparse_vector_field(self) -> None:
        node, other = await _incident_pair()
        close = await _sparse_edge(node.pk, other.pk, {1: 1.0})
        ortho = await _sparse_edge(other.pk, node.pk, {2: 1.0})
        await _sparse_edge(node.pk, other.pk, None)
        scores = await edge_vector_scores(
            SparseVectorEdge,
            node_id=node.pk,
            query_embedding=[1.0, 0.0, 0.0, 0.0],
            field="sparse",
        )
        assert [pk for pk, _ in scores] == [close.pk, ortho.pk]
        assert [distance for _, distance in scores] == pytest.approx(
            [0.0, 1.0], abs=1e-6
        )

    @pytest.mark.asyncio
    async def test_unknown_field_raises(self) -> None:
        with pytest.raises(GraphError, match="Unknown vector field 'nope'"):
            await edge_vector_scores(
                VectorEdge, node_id=uuid.uuid4(), query_embedding=_QUERY, field="nope"
            )

    @pytest.mark.asyncio
    async def test_non_vector_field_raises(self) -> None:
        with pytest.raises(GraphError, match="not a pgvector vector field"):
            await edge_vector_scores(
                VectorEdge,
                node_id=uuid.uuid4(),
                query_embedding=_QUERY,
                field="edge_type",
            )

    @pytest.mark.asyncio
    async def test_renamed_endpoint_fields_mapped_to_endpoint_columns(self) -> None:
        node_id, other_id = uuid.uuid4(), uuid.uuid4()
        outgoing = await _renamed_edge(node_id, other_id, [1.0, 0.0, 0.0])
        incoming = await _renamed_edge(uuid.uuid4(), node_id, [0.0, 1.0, 0.0])
        await _renamed_edge(uuid.uuid4(), other_id, [1.0, 0.0, 0.0])
        scores = await edge_vector_scores(
            RenamedEndpointEdge, node_id=node_id, query_embedding=_QUERY
        )
        assert [pk for pk, _ in scores] == [outgoing.pk, incoming.pk]

    @pytest.mark.asyncio
    async def test_endpoint_named_fields_projecting_other_columns(self) -> None:
        node_id, other_id = uuid.uuid4(), uuid.uuid4()
        edge = await ShiftedColumnEdge.create(
            source_id=node_id, target_id=other_id, embedding=_QUERY
        )
        scores = await edge_vector_scores(
            ShiftedColumnEdge, node_id=node_id, query_embedding=_QUERY
        )
        assert [pk for pk, _ in scores] == [edge.pk]

    @pytest.mark.asyncio
    async def test_model_without_endpoint_columns_raises(self) -> None:
        with pytest.raises(GraphError, match="has no 'source_id' column"):
            await edge_vector_scores(
                NoEndpointEdge, node_id=uuid.uuid4(), query_embedding=_QUERY
            )

    @pytest.mark.asyncio
    async def test_model_without_target_column_raises(self) -> None:
        with pytest.raises(GraphError, match="has no 'target_id' column"):
            await edge_vector_scores(
                NoTargetEdge, node_id=uuid.uuid4(), query_embedding=_QUERY
            )


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestEdgeVectorScoresValidation:
    """Hostile ``limit`` values are rejected before any query runs."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("limit", [0, -1, -10, True, False])
    async def test_invalid_limit_raises(self, limit: int) -> None:
        with pytest.raises(GraphError, match="limit must be an integer >= 1"):
            await edge_vector_scores(
                VectorEdge, node_id=uuid.uuid4(), query_embedding=_QUERY, limit=limit
            )


# ---------------------------------------------------------------------------
# Soft-delete awareness
# ---------------------------------------------------------------------------


class TestEdgeVectorScoresSoftDelete:
    """A projected ``deleted_at`` column excludes tombstoned edge rows."""

    @pytest.mark.asyncio
    async def test_tombstoned_edges_excluded(self) -> None:
        node, other = await _incident_pair()
        live_out = await _soft_edge(node.pk, other.pk, [1.0, 0.0, 0.0])
        live_in = await _soft_edge(other.pk, node.pk, [0.0, 1.0, 0.0])
        tombstone = dt.datetime.now(dt.UTC)
        await _soft_edge(node.pk, other.pk, [1.0, 0.0, 0.0], removed_at=tombstone)
        await _soft_edge(other.pk, node.pk, [1.0, 0.0, 0.0], removed_at=tombstone)
        scores = await edge_vector_scores(
            SoftVectorEdge, node_id=node.pk, query_embedding=_QUERY
        )
        assert [pk for pk, _ in scores] == [live_out.pk, live_in.pk]

    @pytest.mark.asyncio
    async def test_plain_edge_model_has_no_soft_delete_filter(self) -> None:
        node, other = await _incident_pair()
        first = await _edge(node.pk, other.pk, [1.0, 0.0, 0.0])
        second = await _edge(other.pk, node.pk, [0.0, 1.0, 0.0])
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY
        )
        assert {pk for pk, _ in scores} == {first.pk, second.pk}

    @pytest.mark.asyncio
    async def test_namespace_and_soft_delete_filters_combine(self) -> None:
        node, other = await _incident_pair()
        live_a = await _soft_edge(
            node.pk, other.pk, [1.0, 0.0, 0.0], namespace="tenant-a"
        )
        await _soft_edge(
            node.pk,
            other.pk,
            [1.0, 0.0, 0.0],
            namespace="tenant-a",
            removed_at=dt.datetime.now(dt.UTC),
        )
        await _soft_edge(node.pk, other.pk, [1.0, 0.0, 0.0], namespace="tenant-b")
        scores = await edge_vector_scores(
            SoftVectorEdge,
            node_id=node.pk,
            query_embedding=_QUERY,
            namespace="tenant-a",
        )
        assert [pk for pk, _ in scores] == [live_a.pk]


# ---------------------------------------------------------------------------
# Namespace scoping
# ---------------------------------------------------------------------------


class TestEdgeVectorScoresNamespace:
    """``namespace=`` filters only when the model projects a namespace column."""

    @pytest.mark.asyncio
    async def test_edge_model_namespace_filters_tenants(self) -> None:
        node, other = await _incident_pair()
        tenant_a = await _edge(node.pk, other.pk, [1.0, 0.0, 0.0], namespace="tenant-a")
        await _edge(node.pk, other.pk, [1.0, 0.0, 0.0], namespace="tenant-b")
        scores = await edge_vector_scores(
            VectorEdge,
            node_id=node.pk,
            query_embedding=_QUERY,
            namespace="tenant-a",
        )
        assert [pk for pk, _ in scores] == [tenant_a.pk]

    @pytest.mark.asyncio
    async def test_unscoped_returns_every_namespace(self) -> None:
        node, other = await _incident_pair()
        first = await _edge(node.pk, other.pk, [1.0, 0.0, 0.0], namespace="tenant-a")
        second = await _edge(other.pk, node.pk, [0.0, 1.0, 0.0], namespace="tenant-b")
        scores = await edge_vector_scores(
            VectorEdge, node_id=node.pk, query_embedding=_QUERY
        )
        assert [pk for pk, _ in scores] == [first.pk, second.pk]

    @pytest.mark.asyncio
    async def test_model_without_namespace_column_ignores_argument(self) -> None:
        node_id, other_id = uuid.uuid4(), uuid.uuid4()
        edge = await _renamed_edge(node_id, other_id, [1.0, 0.0, 0.0])
        scores = await edge_vector_scores(
            RenamedEndpointEdge,
            node_id=node_id,
            query_embedding=_QUERY,
            namespace="tenant-a",
        )
        assert [pk for pk, _ in scores] == [edge.pk]

    @pytest.mark.asyncio
    async def test_injection_shaped_namespace_is_parameterized(self) -> None:
        node, other = await _incident_pair()
        await _edge(node.pk, other.pk, [1.0, 0.0, 0.0], namespace="tenant-a")
        scores = await edge_vector_scores(
            VectorEdge,
            node_id=node.pk,
            query_embedding=_QUERY,
            namespace="tenant-a' OR '1'='1",
        )
        assert scores == []
