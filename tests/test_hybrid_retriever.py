"""Integration tests for HybridRetriever — live PostgreSQL composition layer.

Covers the three branches (``hybrid``, ``graph_vector``, ``graph_neighbors``),
fusion modes (RRF, weighted, custom callable), the reranker hook, soft-delete
and namespace propagation, validation errors, both node-key conventions and
the branch filters against real PostgreSQL.

Requires the docker stack (see ``docker-compose.dev.yml``): PostgreSQL 18 with
pgvector on ``127.0.0.1:5434``.  The DSN honours ``TORTOISE_TEST_DB``.
"""

import statistics
from collections.abc import AsyncGenerator, Callable, Hashable, Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from tortoise import Tortoise, fields
from tortoise.models import Model

import tortoise_extended  # noqa: F401 — apply patches
from tortoise_extended import HybridRetriever, RetrieverHit, VectorField
from tortoise_extended.exceptions import GraphTraversalError, HybridSearchError
from tortoise_extended.fields import CharField
from tortoise_extended.models import Edge
from tortoise_extended.models import UnifiedNode as UnifiedNodeBase
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Config — skip the module if PostgreSQL is not reachable
# ---------------------------------------------------------------------------

DB_URL = database_url()


_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)

# ---------------------------------------------------------------------------
# Test models
# ---------------------------------------------------------------------------


class HrEntity(Model):
    """Graph node with embedding, FTS text, traversal columns and namespace."""

    id = fields.UUIDField(primary_key=True, default=uuid4)
    name = CharField(max_length=100)
    description = fields.TextField()
    embedding = VectorField(dimensions=3)
    depth = fields.IntField(default=0)
    namespace = CharField(max_length=100, default="default")

    class Meta:
        table = "hr4851_entities"


class HrEdge(Edge):
    """UUID-endpoint edge model."""

    class Meta:
        table = "hr4851_edges"
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )


class HrSoftEntity(Model):
    """Node declaring the ordinary ``deleted_at`` soft-delete column."""

    id = fields.UUIDField(primary_key=True, default=uuid4)
    name = CharField(max_length=100)
    description = fields.TextField()
    embedding = VectorField(dimensions=3)
    depth = fields.IntField(default=0)
    deleted_at = fields.DatetimeField(null=True)

    class Meta:
        table = "hr4851_soft_entities"


class HrSoftEdge(Model):
    """Edge whose ``removed_at`` is projected onto the ``deleted_at`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    edge_type = CharField(max_length=50, default="rel")
    is_bidirectional = fields.BooleanField(default=False)
    removed_at = fields.DatetimeField(source_field="deleted_at", null=True)

    class Meta:
        table = "hr4851_soft_edges"


class HrUnifiedNode(UnifiedNodeBase):
    """UnifiedNode-style node: BigInt pk + UUID7 ``uid``, embedding + FTS."""

    name = CharField(max_length=100)
    description = fields.TextField()
    embedding = VectorField(dimensions=3)

    class Meta:
        table = "hr4851_unified_nodes"
        indexes = (("namespace", "depth"),)


class HrUnifiedEdge(Edge):
    """UUID-endpoint edge model for the UnifiedNode-style retriever."""

    class Meta:
        table = "hr4851_unified_edges"
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )


_TABLES = (
    "hr4851_entities",
    "hr4851_edges",
    "hr4851_soft_entities",
    "hr4851_soft_edges",
    "hr4851_unified_nodes",
    "hr4851_unified_edges",
)

_TSVECTOR_TABLES = (
    "hr4851_entities",
    "hr4851_soft_entities",
    "hr4851_unified_nodes",
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module", autouse=True)
async def _init_db() -> AsyncGenerator[None, None]:
    """Initialize Tortoise ORM and add the generated tsvector columns."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_hybrid_retriever"]},
    )
    conn = Tortoise.get_connection("default")
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.generate_schemas()
    for table in _TSVECTOR_TABLES:
        await conn.execute_query(
            f"ALTER TABLE {table} ADD COLUMN description_tsv tsvector "
            "GENERATED ALWAYS AS (to_tsvector('english', description)) STORED"
        )
    yield
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture(autouse=True)
async def _clean_tables() -> AsyncGenerator[None, None]:
    """Truncate all retriever tables before every test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} CASCADE")
    yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_QUERY = [1.0, 0.0, 0.0]


async def _create_only() -> HrEntity:
    """Create a single connected-less entity for validation tests."""
    return await HrEntity.create(
        name="only",
        embedding=[1.0, 0.0, 0.0],
        description="only document",
        depth=0,
    )


async def _seed_graph() -> dict[str, HrEntity]:
    """Seed the standard graph: seed -> near -> deep and seed -> far.

    ``loose`` is unconnected (hybrid branch only).
    """
    seed = await HrEntity.create(
        name="seed",
        embedding=[0.1, 0.9, 0.0],
        description="seed document",
        depth=0,
    )
    near = await HrEntity.create(
        name="near",
        embedding=[0.95, 0.05, 0.0],
        description="machine learning guide",
        depth=1,
    )
    deep = await HrEntity.create(
        name="deep",
        embedding=[0.8, 0.2, 0.0],
        description="machine learning advanced",
        depth=2,
    )
    far = await HrEntity.create(
        name="far",
        embedding=[0.1, 0.0, 0.995],
        description="database systems",
        depth=1,
    )
    loose = await HrEntity.create(
        name="loose",
        embedding=[0.7, 0.3, 0.0],
        description="machine learning standalone",
        depth=0,
    )
    await HrEdge.create(
        source_id=seed.id,
        target_id=near.id,
        edge_type="rel",
        namespace="default",
    )
    await HrEdge.create(
        source_id=near.id,
        target_id=deep.id,
        edge_type="rel",
        namespace="default",
    )
    await HrEdge.create(
        source_id=seed.id,
        target_id=far.id,
        edge_type="rel",
        namespace="default",
    )
    return {
        "seed": seed,
        "near": near,
        "deep": deep,
        "far": far,
        "loose": loose,
    }


def _by_name(
    hits: Sequence[RetrieverHit[HrEntity]],
) -> dict[str, RetrieverHit[HrEntity]]:
    """Index hydrated hits by bound node name."""
    return {hit.node.name: hit for hit in hits}


# ---------------------------------------------------------------------------
# Vector-only branch
# ---------------------------------------------------------------------------


class TestVectorOnlyBranch:
    @pytest.mark.asyncio
    async def test_vector_only_returns_hydrated_hits_ordered_by_score(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(HrEntity)
        hits = await retriever.search(_QUERY)

        assert all(isinstance(hit, RetrieverHit) for hit in hits)
        assert all(isinstance(hit.node, HrEntity) for hit in hits)
        names = [hit.node.name for hit in hits]
        # near < deep < loose are strictly ordered by cosine distance; seed
        # and far are the two weakest matches and are asserted as a set so a
        # tie or fixture change cannot make the oracle order-dependent.
        assert names[:3] == ["near", "deep", "loose"]
        assert len(names) == 5
        assert set(names[3:]) == {"seed", "far"}
        scores = [hit.score for hit in hits]
        assert scores == sorted(scores, reverse=True)
        assert all(hit.sources == ("hybrid",) for hit in hits)
        assert all(hit.hops is None for hit in hits)
        distances = [hit.distance for hit in hits]
        assert all(distance is not None for distance in distances)
        assert [d for d in distances if d is not None] == sorted(
            d for d in distances if d is not None
        )

    @pytest.mark.asyncio
    async def test_no_seed_skips_graph_branches_even_with_edge_model(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(_QUERY)
        assert hits
        assert all(hit.sources == ("hybrid",) for hit in hits)
        assert all(hit.hops is None for hit in hits)


# ---------------------------------------------------------------------------
# Hybrid text branch
# ---------------------------------------------------------------------------


class TestHybridTextBranch:
    @pytest.mark.asyncio
    async def test_text_only_match_appears_and_scores_combine_signals(self) -> None:
        await HrEntity.create(
            name="vector-close",
            embedding=[0.9, 0.1, 0.0],
            description="quantum physics article",
            depth=0,
        )
        await HrEntity.create(
            name="text-close",
            embedding=[0.0, 0.0, 1.0],
            description="machine learning tutorial",
            depth=0,
        )
        retriever = HybridRetriever(
            HrEntity,
            vector_weight=0.1,
            text_weight=0.9,
        )
        vector_hits = await retriever.search(_QUERY)
        assert vector_hits[0].node.name == "vector-close"

        combined_hits = await retriever.search(
            _QUERY,
            query_text="machine learning",
        )
        names = [hit.node.name for hit in combined_hits]
        assert "text-close" in names
        assert names[0] == "text-close"
        scores = [hit.score for hit in combined_hits]
        assert scores == sorted(scores, reverse=True)


# ---------------------------------------------------------------------------
# Graph branches
# ---------------------------------------------------------------------------


class TestGraphBranches:
    @pytest.mark.asyncio
    async def test_all_three_branches_contribute_metadata(self) -> None:
        nodes = await _seed_graph()
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(_QUERY, seed=nodes["seed"])
        by_name = _by_name(hits)

        near = by_name["near"]
        assert near.sources == ("hybrid", "graph_vector", "graph_neighbors")
        assert near.hops == 1
        assert near.distance is not None

        deep = by_name["deep"]
        assert deep.sources == ("hybrid", "graph_vector", "graph_neighbors")
        assert deep.hops == 2

        seed_hit = by_name["seed"]
        assert seed_hit.sources == ("hybrid", "graph_vector")
        assert seed_hit.hops == 0

        far = by_name["far"]
        assert far.sources == ("hybrid", "graph_vector", "graph_neighbors")
        assert far.hops == 1

        loose = by_name["loose"]
        assert loose.sources == ("hybrid",)
        assert loose.hops is None

    @pytest.mark.asyncio
    async def test_max_hops_bounds_graph_expansion(self) -> None:
        nodes = await _seed_graph()
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(_QUERY, seed=nodes["seed"], max_hops=1)
        by_name = _by_name(hits)

        assert by_name["near"].sources == (
            "hybrid",
            "graph_vector",
            "graph_neighbors",
        )
        assert by_name["near"].hops == 1
        # deep is two hops away: only the hybrid branch reaches it
        assert by_name["deep"].sources == ("hybrid",)
        assert by_name["deep"].hops is None


# ---------------------------------------------------------------------------
# Fusion modes
# ---------------------------------------------------------------------------


class TestFusionModes:
    @pytest.mark.asyncio
    async def test_default_fusion_is_rrf_with_k_60(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(HrEntity)
        hits = await retriever.search(_QUERY)
        scores = [hit.score for hit in hits]
        expected = [1.0 / (60.0 + rank) for rank in range(1, len(hits) + 1)]
        assert scores == pytest.approx(expected)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("normalization", ["minmax", "zscore", "none"])
    async def test_weighted_fusion_normalization_options(
        self, normalization: str
    ) -> None:
        await _seed_graph()
        weight = 0.5
        retriever = HybridRetriever(
            HrEntity,
            fusion="weighted",
            weights=[weight],
            normalization=normalization,
        )
        hits = await retriever.search(_QUERY)
        assert len(hits) == 5
        raw: list[float] = []
        for hit in hits:
            assert hit.distance is not None
            raw.append(1.0 / (1.0 + hit.distance))
        if normalization == "none":
            expected = [weight * score for score in raw]
        elif normalization == "minmax":
            low, high = min(raw), max(raw)
            expected = [weight * (score - low) / (high - low) for score in raw]
        else:
            mean = statistics.fmean(raw)
            deviation = statistics.pstdev(raw)
            expected = [weight * (score - mean) / deviation for score in raw]
        assert [hit.score for hit in hits] == pytest.approx(expected)

    @pytest.mark.asyncio
    async def test_custom_fusion_receives_branch_lists_in_fixed_order(self) -> None:
        nodes = await _seed_graph()
        received: list[list[list[tuple[Hashable, float]]]] = []

        def custom(
            score_lists: Sequence[Sequence[tuple[Hashable, float]]],
        ) -> list[tuple[Hashable, float]]:
            received.append([list(branch) for branch in score_lists])
            first = score_lists[0]
            return [
                (key, float(index))
                for index, (key, _score) in enumerate(reversed(first))
            ]

        retriever = HybridRetriever(HrEntity, edge_model=HrEdge, fusion=custom)
        hits = await retriever.search(_QUERY, seed=nodes["seed"])

        assert len(received) == 1
        branches = received[0]
        assert len(branches) == 3
        assert all(score >= 0.0 for _, score in branches[0])
        assert all(score <= 0.0 for _, score in branches[1])
        assert all(score < 0.0 for _, score in branches[2])
        # the custom order (reversed hybrid ranking) is what gets hydrated
        assert len(hits) == 5
        assert [hit.score for hit in hits] == pytest.approx(
            [float(index) for index in range(len(hits))]
        )


# ---------------------------------------------------------------------------
# Reranker hook
# ---------------------------------------------------------------------------


class TestReranker:
    @pytest.mark.asyncio
    async def test_reranker_runs_before_truncation_and_reorders(self) -> None:
        nodes = await _seed_graph()
        seen: list[list[str]] = []

        def reranker(
            hits: list[RetrieverHit[HrEntity]],
        ) -> list[RetrieverHit[HrEntity]]:
            seen.append([hit.node.name for hit in hits])
            return list(reversed(hits))

        retriever = HybridRetriever(
            HrEntity,
            edge_model=HrEdge,
            reranker=reranker,
        )
        hits = await retriever.search(
            _QUERY,
            seed=nodes["seed"],
            max_results=2,
        )
        assert len(seen) == 1
        # the reranker saw more hydrated hits than max_results: truncation
        # happens after it runs
        assert len(seen[0]) > 2
        assert len(hits) == 2
        assert [hit.node.name for hit in hits] == seen[0][::-1][:2]

    @pytest.mark.asyncio
    async def test_reranker_can_limit_result(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(
            HrEntity,
            reranker=lambda hits: hits[-1:],
        )
        hits = await retriever.search(_QUERY)
        assert len(hits) == 1

    @pytest.mark.asyncio
    async def test_base_reranker_adapter_composes_with_reranker_hook(self) -> None:
        """A structural ``BaseRerankerAdapter`` works as the reranker hook."""
        from tortoise_extended import BaseRerankerAdapter

        nodes = await _seed_graph()

        class LowestScoreFirstReranker:
            def __call__(
                self, hits: list[RetrieverHit[HrEntity]]
            ) -> Sequence[RetrieverHit[HrEntity]]:
                return sorted(hits, key=lambda hit: hit.score)

        adapter: BaseRerankerAdapter[RetrieverHit[HrEntity]] = (
            LowestScoreFirstReranker()
        )
        retriever = HybridRetriever(
            HrEntity,
            edge_model=HrEdge,
            reranker=adapter,
        )
        hits = await retriever.search(
            _QUERY,
            seed=nodes["seed"],
            max_results=3,
        )

        assert len(hits) == 3
        assert [hit.score for hit in hits] == sorted(hit.score for hit in hits)


# ---------------------------------------------------------------------------
# Soft-delete propagation
# ---------------------------------------------------------------------------


class TestSoftDeletePropagation:
    @pytest.mark.asyncio
    async def test_deleted_nodes_and_edges_excluded_from_all_branches(self) -> None:
        tombstone = datetime(2026, 1, 1, tzinfo=UTC)
        seed = await HrSoftEntity.create(
            name="seed",
            embedding=[1.0, 0.0, 0.0],
            description="live seed",
            depth=0,
        )
        near = await HrSoftEntity.create(
            name="near",
            embedding=[0.9, 0.1, 0.0],
            description="live near",
            depth=1,
        )
        dead_node = await HrSoftEntity.create(
            name="dead-node",
            embedding=[0.99, 0.01, 0.0],
            description="live description dead node",
            depth=1,
            deleted_at=tombstone,
        )
        dead_edge = await HrSoftEntity.create(
            name="dead-edge",
            embedding=[0.8, 0.2, 0.0],
            description="live description dead edge",
            depth=1,
        )
        await HrSoftEdge.create(
            source_id=seed.id,
            target_id=near.id,
            edge_type="rel",
        )
        await HrSoftEdge.create(
            source_id=seed.id,
            target_id=dead_node.id,
            edge_type="rel",
        )
        await HrSoftEdge.create(
            source_id=seed.id,
            target_id=dead_edge.id,
            edge_type="rel",
            removed_at=tombstone,
        )
        retriever = HybridRetriever(HrSoftEntity, edge_model=HrSoftEdge)
        hits = await retriever.search(
            _QUERY,
            query_text="live description",
            seed=seed,
        )
        by_name = {hit.node.name: hit for hit in hits}

        assert "dead-node" not in by_name
        near_hit = by_name["near"]
        assert near_hit.sources == (
            "hybrid",
            "graph_vector",
            "graph_neighbors",
        )
        assert near_hit.hops == 1
        dead_edge_hit = by_name["dead-edge"]
        assert dead_edge_hit.sources == ("hybrid",)
        assert dead_edge_hit.hops is None


# ---------------------------------------------------------------------------
# Namespace scoping
# ---------------------------------------------------------------------------


class TestNamespaceScoping:
    @pytest.mark.asyncio
    async def test_namespace_scopes_all_branches(self) -> None:
        seed = await HrEntity.create(
            name="shop-seed",
            embedding=[1.0, 0.0, 0.0],
            description="seed document",
            namespace="shop",
            depth=0,
        )
        near = await HrEntity.create(
            name="shop-near",
            embedding=[0.9, 0.1, 0.0],
            description="machine learning guide",
            namespace="shop",
            depth=1,
        )
        foreign = await HrEntity.create(
            name="foreign",
            embedding=[0.95, 0.05, 0.0],
            description="machine learning other",
            namespace="other",
            depth=1,
        )
        edge_blocked = await HrEntity.create(
            name="edge-blocked",
            embedding=[0.85, 0.15, 0.0],
            description="machine learning blocked",
            namespace="shop",
            depth=1,
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=near.id,
            edge_type="rel",
            namespace="shop",
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=foreign.id,
            edge_type="rel",
            namespace="shop",
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=edge_blocked.id,
            edge_type="rel",
            namespace="other",
        )
        retriever = HybridRetriever(
            HrEntity,
            edge_model=HrEdge,
            namespace="shop",
        )
        hits = await retriever.search(
            _QUERY,
            query_text="machine learning",
            seed=seed,
        )
        by_name = {hit.node.name: hit for hit in hits}

        assert set(by_name) == {"shop-seed", "shop-near", "edge-blocked"}
        assert all(hit.node.namespace == "shop" for hit in hits)
        near_hit = by_name["shop-near"]
        assert near_hit.sources == (
            "hybrid",
            "graph_vector",
            "graph_neighbors",
        )
        assert near_hit.hops == 1
        # the edge's namespace blocks the walk even though the node is "shop"
        blocked_hit = by_name["edge-blocked"]
        assert blocked_hit.sources == ("hybrid",)
        assert blocked_hit.hops is None

    @pytest.mark.parametrize("namespace", ["", "   "])
    def test_blank_namespace_raises(self, namespace: str) -> None:
        with pytest.raises(HybridSearchError, match="non-empty string"):
            HybridRetriever(HrEntity, edge_model=HrEdge, namespace=namespace)


# ---------------------------------------------------------------------------
# Validation errors
# ---------------------------------------------------------------------------


class TestValidationErrors:
    @pytest.mark.asyncio
    async def test_seed_without_edge_model_raises(self) -> None:
        seed = await _create_only()
        retriever = HybridRetriever(HrEntity)
        with pytest.raises(HybridSearchError, match="requires an edge_model"):
            await retriever.search(_QUERY, seed=seed)

    @pytest.mark.asyncio
    async def test_seed_wrong_model_type_raises(self) -> None:
        await _create_only()
        other = await HrSoftEntity.create(
            name="other",
            embedding=[0.0, 1.0, 0.0],
            description="other document",
            depth=0,
        )
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        with pytest.raises(HybridSearchError, match="not a HrEntity"):
            await retriever.search(_QUERY, seed=other)

    @pytest.mark.asyncio
    async def test_unpersisted_seed_raises(self) -> None:
        await _create_only()
        unsaved = HrEntity(
            name="unsaved",
            embedding=[0.0, 1.0, 0.0],
            description="unsaved document",
            depth=0,
        )
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        with pytest.raises(HybridSearchError, match="unpersisted"):
            await retriever.search(_QUERY, seed=unsaved)

    def test_unknown_fusion_name_raises(self) -> None:
        with pytest.raises(HybridSearchError, match="Unsupported fusion"):
            HybridRetriever(HrEntity, fusion="median")

    def test_unknown_normalization_raises(self) -> None:
        with pytest.raises(HybridSearchError, match="Unsupported normalization"):
            HybridRetriever(HrEntity, normalization="robust")

    def test_non_default_edge_type_field_raises(self) -> None:
        with pytest.raises(HybridSearchError, match="edge_type_field"):
            HybridRetriever(
                HrEntity,
                edge_model=HrEdge,
                edge_type_field="kind",
            )

    def test_unknown_node_key_raises(self) -> None:
        with pytest.raises(GraphTraversalError, match="Unknown node key field"):
            HybridRetriever(HrEntity, node_key="missing")

    @pytest.mark.parametrize("fusion_k", [0.0, -1.0])
    @pytest.mark.asyncio
    async def test_non_positive_fusion_k_raises_value_error(
        self, fusion_k: float
    ) -> None:
        await _create_only()
        retriever = HybridRetriever(HrEntity, fusion_k=fusion_k)
        with pytest.raises(ValueError, match="k must be positive"):
            await retriever.search(_QUERY)

    @pytest.mark.asyncio
    async def test_weights_misaligned_with_non_empty_branches_raises(self) -> None:
        seed = await _create_only()
        retriever = HybridRetriever(
            HrEntity,
            edge_model=HrEdge,
            fusion="weighted",
            weights=[0.5, 0.5, 0.5],
        )
        # no edges: hybrid and graph_vector (the seed at hop 0) are non-empty,
        # graph_neighbors is empty, so the aligned weight count is 2
        with pytest.raises(ValueError, match="weights has 3 entries"):
            await retriever.search(_QUERY, seed=seed)

    @pytest.mark.asyncio
    async def test_weights_align_with_non_empty_branches_only(self) -> None:
        seed = await _create_only()
        retriever = HybridRetriever(
            HrEntity,
            edge_model=HrEdge,
            fusion="weighted",
            weights=[0.5, 0.5],
        )
        hits = await retriever.search(_QUERY, seed=seed)
        assert [hit.node.name for hit in hits] == ["only"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("fusion", "match"),
        [
            pytest.param(lambda lists: 5, "sequence", id="not-sequence"),
            pytest.param(lambda lists: [["key", 1.0]], "pairs", id="not-tuple"),
            pytest.param(
                lambda lists: [("key", 1.0, 2.0)], "3-tuple", id="wrong-length"
            ),
            pytest.param(lambda lists: [(None, 1.0)], "None key", id="none-key"),
            pytest.param(
                lambda lists: [("key", True)], "numeric scores", id="bool-score"
            ),
            pytest.param(
                lambda lists: [("key", "high")],
                "numeric scores",
                id="str-score",
            ),
        ],
    )
    async def test_malformed_custom_fusion_raises(
        self, fusion: Callable[..., object], match: str
    ) -> None:
        await _create_only()
        retriever = HybridRetriever(HrEntity, fusion=fusion)
        with pytest.raises(HybridSearchError, match=match):
            await retriever.search(_QUERY)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("reranker", "match"),
        [
            pytest.param(lambda hits: 5, "sequence", id="not-sequence"),
            pytest.param(
                lambda hits: ["not-a-hit"],
                "RetrieverHit items",
                id="not-a-hit",
            ),
        ],
    )
    async def test_malformed_reranker_result_raises(
        self, reranker: Callable[..., object], match: str
    ) -> None:
        await _create_only()
        retriever = HybridRetriever(HrEntity, reranker=reranker)
        with pytest.raises(HybridSearchError, match=match):
            await retriever.search(_QUERY)


# ---------------------------------------------------------------------------
# Hydration key conventions
# ---------------------------------------------------------------------------


class TestHydrationKeyConventions:
    @pytest.mark.asyncio
    async def test_uid_node_key_hydrates_bound_model(self) -> None:
        seed = await HrUnifiedNode.create(
            name="seed",
            description="seed document",
            embedding=[0.0, 1.0, 0.0],
        )
        neighbor = await HrUnifiedNode.create(
            name="neighbor",
            description="machine learning guide",
            embedding=[0.95, 0.05, 0.0],
        )
        await HrUnifiedEdge.create(
            source_id=seed.uid,
            target_id=neighbor.uid,
            edge_type="rel",
        )
        assert isinstance(seed.id, int)
        assert isinstance(seed.uid, UUID)

        retriever = HybridRetriever(
            HrUnifiedNode,
            edge_model=HrUnifiedEdge,
            node_key="uid",
        )
        hits = await retriever.search(
            _QUERY,
            query_text="machine learning",
            seed=seed,
        )
        by_name = {hit.node.name: hit for hit in hits}

        assert set(by_name) == {"seed", "neighbor"}
        assert all(isinstance(hit.node, HrUnifiedNode) for hit in hits)
        neighbor_hit = by_name["neighbor"]
        assert neighbor_hit.node.uid == neighbor.uid
        assert neighbor_hit.sources == (
            "hybrid",
            "graph_vector",
            "graph_neighbors",
        )
        assert neighbor_hit.hops == 1
        seed_hit = by_name["seed"]
        assert seed_hit.sources == ("hybrid", "graph_vector")
        assert seed_hit.hops == 0

    def test_default_node_key_on_unified_node_raises(self) -> None:
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            HybridRetriever(HrUnifiedNode, edge_model=HrUnifiedEdge)


# ---------------------------------------------------------------------------
# Branch filters
# ---------------------------------------------------------------------------


class TestBranchFilters:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("direction", "graph_names"),
        [
            pytest.param("outgoing", {"outgoing-node"}, id="outgoing"),
            pytest.param("incoming", {"incoming-node"}, id="incoming"),
            pytest.param(
                "both",
                {"outgoing-node", "incoming-node"},
                id="both",
            ),
        ],
    )
    async def test_direction_forwarded_to_graph_branches(
        self, direction: str, graph_names: set[str]
    ) -> None:
        seed = await HrEntity.create(
            name="seed",
            embedding=[0.0, 1.0, 0.0],
            description="seed document",
            depth=0,
        )
        out_node = await HrEntity.create(
            name="outgoing-node",
            embedding=[0.9, 0.1, 0.0],
            description="outgoing document",
            depth=1,
        )
        in_node = await HrEntity.create(
            name="incoming-node",
            embedding=[0.95, 0.05, 0.0],
            description="incoming document",
            depth=1,
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=out_node.id,
            edge_type="rel",
        )
        await HrEdge.create(
            source_id=in_node.id,
            target_id=seed.id,
            edge_type="rel",
        )
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(
            _QUERY,
            seed=seed,
            direction=direction,
        )
        by_name = {hit.node.name: hit for hit in hits}

        for name in ("outgoing-node", "incoming-node"):
            hit = by_name[name]
            if name in graph_names:
                assert hit.sources == (
                    "hybrid",
                    "graph_vector",
                    "graph_neighbors",
                )
                assert hit.hops == 1
            else:
                assert hit.sources == ("hybrid",)
                assert hit.hops is None

    @pytest.mark.asyncio
    async def test_edge_type_forwarded_to_graph_branches(self) -> None:
        seed = await HrEntity.create(
            name="seed",
            embedding=[0.0, 1.0, 0.0],
            description="seed document",
            depth=0,
        )
        liked = await HrEntity.create(
            name="liked",
            embedding=[0.9, 0.1, 0.0],
            description="liked document",
            depth=1,
        )
        blocked = await HrEntity.create(
            name="blocked",
            embedding=[0.95, 0.05, 0.0],
            description="blocked document",
            depth=1,
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=liked.id,
            edge_type="likes",
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=blocked.id,
            edge_type="blocks",
        )
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(_QUERY, seed=seed, edge_type="likes")
        by_name = {hit.node.name: hit for hit in hits}

        assert by_name["liked"].sources == (
            "hybrid",
            "graph_vector",
            "graph_neighbors",
        )
        assert by_name["blocked"].sources == ("hybrid",)
        assert by_name["blocked"].hops is None

    @pytest.mark.asyncio
    async def test_min_distance_forwarded_to_vector_branches(self) -> None:
        seed = await HrEntity.create(
            name="seed",
            embedding=[0.0, 1.0, 0.0],
            description="seed document",
            depth=0,
        )
        near = await HrEntity.create(
            name="near",
            embedding=[0.99, 0.01, 0.0],
            description="near document",
            depth=1,
        )
        deep = await HrEntity.create(
            name="deep",
            embedding=[0.8, 0.2, 0.0],
            description="deep document",
            depth=2,
        )
        far = await HrEntity.create(
            name="far",
            embedding=[0.0, 0.0, 1.0],
            description="far document",
            depth=1,
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=near.id,
            edge_type="rel",
        )
        await HrEdge.create(
            source_id=near.id,
            target_id=deep.id,
            edge_type="rel",
        )
        await HrEdge.create(
            source_id=seed.id,
            target_id=far.id,
            edge_type="rel",
        )
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(
            _QUERY,
            seed=seed,
            min_distance=0.5,
        )
        by_name = {hit.node.name: hit for hit in hits}

        # seed (distance 1.0) is dropped by both vector branches and is not a
        # neighbor (neighbors exclude the seed)
        assert "seed" not in by_name
        # far is dropped by both vector branches but graph_neighbors still
        # reaches it (no vector predicate)
        far_hit = by_name["far"]
        assert far_hit.sources == ("graph_neighbors",)
        assert far_hit.distance is None
        assert far_hit.hops == 1
        for name in ("near", "deep"):
            hit = by_name[name]
            assert hit.sources == (
                "hybrid",
                "graph_vector",
                "graph_neighbors",
            )
            assert hit.distance is not None
            assert hit.distance <= 0.5

    @pytest.mark.asyncio
    async def test_distance_uses_graph_vector_when_hybrid_row_absent(self) -> None:
        seed = await HrEntity.create(
            name="seed",
            embedding=[0.5, 0.5, 0.0],
            description="seed document",
            depth=0,
        )
        b_text = await HrEntity.create(
            name="b-text",
            embedding=[0.0, 1.0, 0.0],
            description="machine learning machine learning",
            depth=1,
        )
        c_text = await HrEntity.create(
            name="c-text",
            embedding=[0.0, 0.0, 1.0],
            description="machine learning guide",
            depth=1,
        )
        vector_star = await HrEntity.create(
            name="a-vector-star",
            embedding=[1.0, 0.0, 0.0],
            description="cooking recipes",
            depth=1,
        )
        for target in (b_text, c_text, vector_star):
            await HrEdge.create(
                source_id=seed.id,
                target_id=target.id,
                edge_type="rel",
            )
        retriever = HybridRetriever(
            HrEntity,
            vector_weight=0.0,
            text_weight=1.0,
            edge_model=HrEdge,
        )
        hits = await retriever.search(
            _QUERY,
            query_text="machine learning",
            seed=seed,
            max_results=2,
        )
        by_name = {hit.node.name: hit for hit in hits}

        assert set(by_name) == {"a-vector-star", "b-text"}
        vector_hit = by_name["a-vector-star"]
        assert vector_hit.sources == ("graph_vector", "graph_neighbors")
        assert vector_hit.distance == pytest.approx(0.0, abs=1e-6)
        assert vector_hit.hops == 1


# ---------------------------------------------------------------------------
# General filters
# ---------------------------------------------------------------------------


class TestGeneralFilters:
    """``filters`` narrow the hybrid branch and the hydrated graph hits."""

    @pytest.mark.asyncio
    async def test_equality_filter_narrows_hybrid_branch(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(HrEntity)
        hits = await retriever.search(_QUERY, filters={"name": "near"})
        assert [hit.node.name for hit in hits] == ["near"]

    @pytest.mark.asyncio
    async def test_in_filter_returns_only_listed_names(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(HrEntity)
        hits = await retriever.search(
            _QUERY,
            query_text="machine learning",
            filters={"name": ["near", "far"]},
        )
        assert {hit.node.name for hit in hits} == {"near", "far"}

    @pytest.mark.asyncio
    async def test_filters_apply_to_graph_branch_hits_too(self) -> None:
        nodes = await _seed_graph()
        retriever = HybridRetriever(HrEntity, edge_model=HrEdge)
        hits = await retriever.search(
            _QUERY,
            seed=nodes["seed"],
            filters={"name": "near"},
        )
        assert {hit.node.name for hit in hits} == {"near"}

    @pytest.mark.asyncio
    async def test_unknown_filter_field_raises(self) -> None:
        await _seed_graph()
        retriever = HybridRetriever(HrEntity)
        with pytest.raises(HybridSearchError, match="Unknown filter field"):
            await retriever.search(_QUERY, filters={"missing": "x"})
