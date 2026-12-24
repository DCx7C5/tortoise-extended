"""Live PostgreSQL tests for bounded fixed-iteration score diffusion.

Covers the exact propagation recurrence, weighted/unweighted fan-out
normalisation, soft-delete awareness, namespace scoping and caller transaction
handling for ``diffuse_scores``.

These tests require the PostgreSQL dev container
(``docker-compose.dev.yml``: PostgreSQL 18 with pgvector on
``127.0.0.1:5434``, database ``tortoise_test``) and are skipped when it is
unreachable; the DSN honours ``TORTOISE_TEST_DB``.
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from uuid import UUID

import pytest
from tortoise import Tortoise
from tortoise.transactions import in_transaction

import tortoise_extended  # noqa: F401 — apply patches
from tortoise_extended.expressions.diffusion import diffuse_scores
from tests._diffusion_cases import (
    _TABLES,
    DiffEdge,
    DiffNode,
    NsEdge,
    NsNode,
    RenamedEndpointEdge,
    RenamedSoftEdge,
    RenamedSoftNode,
    SoftEdge,
    SoftNode,
    UnifiedDiffNode,
    WeightEdge,
    _node_key,
)
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Live PostgreSQL harness
# ---------------------------------------------------------------------------

DB_URL = database_url()
_PG_SKIP_REASON = pg_skip_reason()

_requires_pg = [
    pytest.mark.skipif(
        _PG_SKIP_REASON is not None,
        reason=_PG_SKIP_REASON or "",
    ),
    pytest.mark.usefixtures("_clean_rows"),
]


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise for the database-backed tests and own the schema."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests._diffusion_cases"]},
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
    """Truncate every diffusion table before each test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} CASCADE")
    yield


def _now() -> datetime:
    """A tombstone timestamp."""
    return datetime.now(UTC)


async def _chain() -> tuple[UUID, UUID, UUID]:
    """Seed a directed ``a -> b -> c`` chain of three nodes."""
    a, b, c = (_node_key(i) for i in (1, 2, 3))
    for nid in (a, b, c):
        await DiffNode.create(id=nid)
    await DiffEdge.create(source_id=a, target_id=b)
    await DiffEdge.create(source_id=b, target_id=c)
    return a, b, c


# ---------------------------------------------------------------------------
# Fixed-iteration recurrence
# ---------------------------------------------------------------------------


class TestFixedIterationRecurrence:
    """Exact deterministic recurrence over the bounded iterations."""

    pytestmark = _requires_pg

    async def test_three_node_chain_two_iterations(self) -> None:
        """A -> B -> C, seed A=1.0, damping 0.85, 2 iterations."""
        a, b, c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=2, damping=0.85
        )
        assert isinstance(scores, dict)
        assert set(scores) == {a, b, c}
        assert all(isinstance(key, UUID) for key in scores)
        assert all(isinstance(value, float) for value in scores.values())
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert scores[c] == pytest.approx(0.7225, abs=1e-12)

    async def test_default_damping_applies_when_omitted(self) -> None:
        a, b, c = await _chain()
        scores = await diffuse_scores(DiffNode, DiffEdge, seeds={a: 1.0}, iterations=2)
        assert set(scores) == {a, b, c}
        assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert scores[c] == pytest.approx(0.7225, abs=1e-12)

    async def test_one_iteration_stops_after_one_hop(self) -> None:
        a, b, c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert c not in scores

    async def test_two_iterations_stop_before_three_hops(self) -> None:
        keys = [_node_key(i) for i in range(1, 5)]
        for nid in keys:
            await DiffNode.create(id=nid)
        for src, dst in zip(keys[:-1], keys[1:], strict=True):
            await DiffEdge.create(source_id=src, target_id=dst)
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={keys[0]: 1.0}, iterations=2, damping=0.85
        )
        assert set(scores) == set(keys[:3])
        assert keys[3] not in scores
        assert scores[keys[2]] == pytest.approx(0.7225, abs=1e-12)

    async def test_damping_one_is_allowed(self) -> None:
        a, b, c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=2, damping=1.0
        )
        assert set(scores) == {a, b, c}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(1.0, abs=1e-12)
        assert scores[c] == pytest.approx(1.0, abs=1e-12)

    async def test_zero_damping_reaches_nodes_with_zero_score(self) -> None:
        a, b, c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=2, damping=0.0
        )
        assert set(scores) == {a, b, c}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(0.0, abs=1e-12)
        assert scores[c] == pytest.approx(0.0, abs=1e-12)

    async def test_multiple_seeds_accumulate(self) -> None:
        a, b, c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0, b: 0.5}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b, c}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(1.35, abs=1e-12)
        assert scores[c] == pytest.approx(0.425, abs=1e-12)

    async def test_directed_edges_do_not_propagate_backwards(self) -> None:
        a, b = _node_key(1), _node_key(2)
        await DiffNode.create(id=a)
        await DiffNode.create(id=b)
        await DiffEdge.create(source_id=b, target_id=a)
        forward = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(forward) == {a}
        assert forward[a] == pytest.approx(1.0, abs=1e-12)
        backward = await diffuse_scores(
            DiffNode, DiffEdge, seeds={b: 1.0}, iterations=1, damping=0.85
        )
        assert set(backward) == {a, b}
        assert backward[a] == pytest.approx(0.85, abs=1e-12)

    @pytest.mark.parametrize(
        ("seed", "expected_seed", "expected_target"),
        [
            pytest.param(0.0, 0.0, 0.0, id="zero"),
            pytest.param(-1.0, -1.0, -0.85, id="negative"),
        ],
    )
    async def test_zero_and_negative_seed_scores_are_allowed(
        self, seed: float, expected_seed: float, expected_target: float
    ) -> None:
        a, b, _c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: seed}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b}
        assert scores[a] == pytest.approx(expected_seed, abs=1e-12)
        assert scores[b] == pytest.approx(expected_target, abs=1e-12)

    async def test_unknown_seed_node_yields_empty_mapping(self) -> None:
        await _chain()
        scores = await diffuse_scores(
            DiffNode,
            DiffEdge,
            seeds={_node_key(99): 1.0},
            iterations=2,
            damping=0.85,
        )
        assert scores == {}


# ---------------------------------------------------------------------------
# Weighted fan-out and unweighted out-degree normalisation
# ---------------------------------------------------------------------------


class TestFanOutNormalisation:
    pytestmark = _requires_pg

    async def test_weighted_fan_out_uses_edge_weights(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        for nid in (a, b, c):
            await DiffNode.create(id=nid)
        await WeightEdge.create(source_id=a, target_id=b, weight=3.0)
        await WeightEdge.create(source_id=a, target_id=c, weight=1.0)
        scores = await diffuse_scores(
            DiffNode, WeightEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b, c}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(0.6375, abs=1e-12)
        assert scores[c] == pytest.approx(0.2125, abs=1e-12)

    async def test_unweighted_model_splits_by_out_degree(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        dangling = _node_key(4)
        for nid in (a, b, c):
            await DiffNode.create(id=nid)
        await DiffEdge.create(source_id=a, target_id=b)
        await DiffEdge.create(source_id=a, target_id=c)
        # No node row for ``dangling``: the edge is neither traversed nor
        # counted in the out-degree denominator.
        await DiffEdge.create(source_id=a, target_id=dangling)
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b, c}
        assert scores[b] == pytest.approx(0.425, abs=1e-12)
        assert scores[c] == pytest.approx(0.425, abs=1e-12)
        assert dangling not in scores


# ---------------------------------------------------------------------------
# Soft-delete awareness
# ---------------------------------------------------------------------------


class TestSoftDeleteAwareness:
    pytestmark = _requires_pg

    async def test_soft_deleted_seed_yields_empty_mapping(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        for nid in (a, b, c):
            await SoftNode.create(id=nid)
        await SoftEdge.create(source_id=a, target_id=b)
        await SoftEdge.create(source_id=b, target_id=c)

        live = await diffuse_scores(
            SoftNode, SoftEdge, seeds={a: 1.0}, iterations=2, damping=0.85
        )
        assert set(live) == {a, b, c}

        await SoftNode.filter(id=a).update(deleted_at=_now())
        scores = await diffuse_scores(
            SoftNode, SoftEdge, seeds={a: 1.0}, iterations=2, damping=0.85
        )
        assert scores == {}

    async def test_soft_deleted_target_node_receives_nothing(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        for nid in (a, b, c):
            await SoftNode.create(id=nid)
        await SoftEdge.create(source_id=a, target_id=b)
        await SoftEdge.create(source_id=b, target_id=c)
        await SoftNode.filter(id=b).update(deleted_at=_now())
        scores = await diffuse_scores(
            SoftNode, SoftEdge, seeds={a: 1.0}, iterations=2, damping=0.85
        )
        assert set(scores) == {a}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert b not in scores
        assert c not in scores

    async def test_soft_deleted_target_excluded_from_degree_denominator(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        for nid in (a, b, c):
            await SoftNode.create(id=nid)
        await SoftEdge.create(source_id=a, target_id=b)
        await SoftEdge.create(source_id=a, target_id=c)
        await SoftNode.filter(id=c).update(deleted_at=_now())
        scores = await diffuse_scores(
            SoftNode, SoftEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b}
        assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert c not in scores

    async def test_soft_deleted_edge_not_traversed_or_counted_in_degree(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        for nid in (a, b, c):
            await SoftNode.create(id=nid)
        await SoftEdge.create(source_id=a, target_id=b)
        await SoftEdge.create(source_id=a, target_id=c, deleted_at=_now())
        scores = await diffuse_scores(
            SoftNode, SoftEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(scores) == {a, b}
        assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert c not in scores

    async def test_model_without_soft_delete_column_is_unaffected(self) -> None:
        a, b, c = await _chain()
        scores = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=2, damping=0.85
        )
        assert set(scores) == {a, b, c}
        assert scores[c] == pytest.approx(0.7225, abs=1e-12)

    async def test_renamed_soft_delete_field_filters_edges_and_nodes(self) -> None:
        a, b, c = (_node_key(i) for i in (1, 2, 3))
        for nid in (a, b, c):
            await RenamedSoftNode.create(id=nid)
        await RenamedSoftEdge.create(source_id=a, target_id=b)
        await RenamedSoftEdge.create(source_id=a, target_id=c, removed_at=_now())
        edge_scores = await diffuse_scores(
            RenamedSoftNode, RenamedSoftEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(edge_scores) == {a, b}
        assert edge_scores[b] == pytest.approx(0.85, abs=1e-12)
        await RenamedSoftNode.filter(id=b).update(removed_at=_now())
        node_scores = await diffuse_scores(
            RenamedSoftNode, RenamedSoftEdge, seeds={a: 1.0}, iterations=1, damping=0.85
        )
        assert set(node_scores) == {a}
        assert node_scores[a] == pytest.approx(1.0, abs=1e-12)


# ---------------------------------------------------------------------------
# Namespace scoping
# ---------------------------------------------------------------------------


class TestNamespaceScoping:
    pytestmark = _requires_pg

    async def _seed(self) -> tuple[UUID, UUID, UUID, UUID]:
        a, b, c, d = (_node_key(i) for i in (1, 2, 3, 4))
        nodes = ((a, "tenant-a"), (b, "tenant-a"), (c, "tenant-b"), (d, "tenant-b"))
        for nid, ns in nodes:
            await NsNode.create(id=nid, namespace=ns)
        await NsEdge.create(source_id=a, target_id=b, namespace="tenant-a")
        await NsEdge.create(source_id=b, target_id=c, namespace="tenant-a")
        await NsEdge.create(source_id=a, target_id=d, namespace="tenant-a")
        await NsEdge.create(source_id=a, target_id=b, namespace="tenant-b")
        await NsEdge.create(source_id=c, target_id=d, namespace="tenant-b")
        return a, b, c, d

    async def test_tenant_scope_restricts_nodes_edges_and_degree(self) -> None:
        a, b, c, _d = await self._seed()
        scores = await diffuse_scores(
            NsNode,
            NsEdge,
            seeds={a: 1.0},
            iterations=2,
            damping=0.85,
            namespace="tenant-a",
        )
        assert set(scores) == {a, b}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert c not in scores

    async def test_seed_outside_namespace_is_not_activated(self) -> None:
        a, _b, _c, _d = await self._seed()
        scores = await diffuse_scores(
            NsNode,
            NsEdge,
            seeds={a: 1.0},
            iterations=1,
            damping=0.85,
            namespace="tenant-b",
        )
        assert scores == {}

    async def test_tenant_b_chain_propagates_within_scope(self) -> None:
        _a, _b, c, d = await self._seed()
        scores = await diffuse_scores(
            NsNode,
            NsEdge,
            seeds={c: 1.0},
            iterations=1,
            damping=0.85,
            namespace="tenant-b",
        )
        assert set(scores) == {c, d}
        assert scores[c] == pytest.approx(1.0, abs=1e-12)
        assert scores[d] == pytest.approx(0.85, abs=1e-12)

    async def test_models_without_namespace_column_ignore_namespace(self) -> None:
        a, _b, _c = await _chain()
        plain = await diffuse_scores(
            DiffNode, DiffEdge, seeds={a: 1.0}, iterations=2, damping=0.85
        )
        scoped = await diffuse_scores(
            DiffNode,
            DiffEdge,
            seeds={a: 1.0},
            iterations=2,
            damping=0.85,
            namespace="tenant-a",
        )
        assert scoped.keys() == plain.keys()
        for key, value in plain.items():
            assert scoped[key] == pytest.approx(value, abs=1e-12)


# ---------------------------------------------------------------------------
# Endpoint projection and node_key
# ---------------------------------------------------------------------------


class TestEdgeEndpointProjectionLive:
    """Edge endpoints mapped to renamed columns propagate like ordinary edges."""

    pytestmark = _requires_pg

    async def test_renamed_endpoint_columns_propagate_scores(self) -> None:
        a, b = _node_key(1), _node_key(2)
        await DiffNode.create(id=a)
        await DiffNode.create(id=b)
        await RenamedEndpointEdge.create(source_id=a, target_id=b)
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT src_id, tgt_id FROM diffuse_renamed_endpoint_edges"
        )
        assert len(rows) == 1
        assert rows[0]["src_id"] == a
        assert rows[0]["tgt_id"] == b

        scores = await diffuse_scores(
            DiffNode,
            RenamedEndpointEdge,
            seeds={a: 1.0},
            iterations=1,
            damping=0.85,
        )

        assert set(scores) == {a, b}
        assert scores[a] == pytest.approx(1.0, abs=1e-12)
        assert scores[b] == pytest.approx(0.85, abs=1e-12)


class TestUnifiedNodeKeyLive:
    """A UnifiedNode-style model diffuses on its separate UUID ``uid`` column."""

    pytestmark = _requires_pg

    async def test_node_key_uid_diffuses_between_uids(self) -> None:
        a = await UnifiedDiffNode.create(name="a")
        b = await UnifiedDiffNode.create(name="b")
        c = await UnifiedDiffNode.create(name="c")
        await DiffEdge.create(source_id=a.uid, target_id=b.uid)
        await DiffEdge.create(source_id=b.uid, target_id=c.uid)

        scores = await diffuse_scores(
            UnifiedDiffNode,
            DiffEdge,
            seeds={a.uid: 1.0},
            iterations=2,
            damping=0.85,
            node_key="uid",
        )

        assert set(scores) == {a.uid, b.uid, c.uid}
        assert scores[a.uid] == pytest.approx(1.0, abs=1e-12)
        assert scores[b.uid] == pytest.approx(0.85, abs=1e-12)
        assert scores[c.uid] == pytest.approx(0.7225, abs=1e-12)


# ---------------------------------------------------------------------------
# Connection handling
# ---------------------------------------------------------------------------


class TestUsingDb:
    pytestmark = _requires_pg

    async def test_using_db_runs_on_caller_transaction(self) -> None:
        a, b = _node_key(1), _node_key(2)
        async with in_transaction() as conn:
            await DiffNode(id=a).save(using_db=conn)
            await DiffNode(id=b).save(using_db=conn)
            await DiffEdge(source_id=a, target_id=b).save(using_db=conn)
            scores = await diffuse_scores(
                DiffNode,
                DiffEdge,
                seeds={a: 1.0},
                iterations=1,
                damping=0.85,
                using_db=conn,
            )
            assert set(scores) == {a, b}
            assert scores[b] == pytest.approx(0.85, abs=1e-12)
        assert await DiffNode.filter(id=a).exists()
        assert await DiffNode.filter(id=b).exists()
        assert await DiffEdge.filter(source_id=a, target_id=b).exists()
