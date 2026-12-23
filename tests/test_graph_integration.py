"""Integration tests for graph traversal and pathfinding against live PostgreSQL.

Requires the docker stack (see ``docker-compose.dev.yml``): PostgreSQL 18 with
pgvector/TimescaleDB on ``127.0.0.1:5434``, database ``tortoise_test``.
The DSN honours ``TORTOISE_TEST_DB``.

Run with: uv run pytest tests/test_graph_integration.py -v
"""

import uuid

import pytest
from tortoise import Tortoise, fields
from tortoise.models import Model

import tortoise_extended  # noqa: F401 — apply patches
from tortoise_extended.exceptions import GraphTraversalError
from tortoise_extended.fields import CharField
from tortoise_extended.expressions.graph_traversal import (
    DEPTH_WARN_THRESHOLD,
    GraphTraversal,
)
from tortoise_extended.expressions.pathfinding import (
    all_paths,
    find_cycles,
    shortest_path,
)
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Config — skip entire module if PG is not available
# ---------------------------------------------------------------------------

DB_URL = database_url()


_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# ---------------------------------------------------------------------------
# Test models — defined fresh for integration tests
# ---------------------------------------------------------------------------


class ItNode(Model):
    """Graph node for traversal/pathfinding tests."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    name = CharField(max_length=100)
    depth = fields.IntField(default=0)

    class Meta:
        table = "graph_it_nodes"


class ItEdge(Model):
    """Directed edge (optionally bidirectional) with a type label."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    edge_type = CharField(max_length=50, default="rel")
    is_bidirectional = fields.BooleanField(default=False)

    class Meta:
        table = "graph_it_edges"


class ItCustomEdge(Model):
    """Edge model with custom source/target field names (H2 regression)."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    from_node = fields.UUIDField()
    to_node = fields.UUIDField()
    edge_type = CharField(max_length=50, default="rel")
    is_bidirectional = fields.BooleanField(default=False)

    class Meta:
        table = "graph_it_custom_edges"


class NsItNode(Model):
    """Graph node projecting a ``namespace`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    name = CharField(max_length=100)
    depth = fields.IntField(default=0)
    namespace = CharField(max_length=100, default="default")

    class Meta:
        table = "graph_it_ns_nodes"


class NsItEdge(Model):
    """Edge projecting a ``namespace`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    edge_type = CharField(max_length=50, default="rel")
    is_bidirectional = fields.BooleanField(default=False)
    namespace = CharField(max_length=100, default="default")

    class Meta:
        table = "graph_it_ns_edges"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


_TABLES = (
    "graph_it_custom_edges",
    "graph_it_edges",
    "graph_it_nodes",
    "graph_it_ns_edges",
    "graph_it_ns_nodes",
)


@pytest.fixture(scope="module", autouse=True)
async def _init_db():
    """Initialize Tortoise ORM for the test module."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_graph_integration"]},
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


@pytest.fixture(autouse=True)
async def _clean_tables():
    """Truncate graph tables before every test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(
        "TRUNCATE graph_it_custom_edges, graph_it_edges, graph_it_nodes, "
        "graph_it_ns_edges, graph_it_ns_nodes CASCADE"
    )
    yield


async def _make_tree() -> tuple[ItNode, ItNode, ItNode, ItNode, ItNode]:
    """Seed the canonical test graph:

    - chain ``a -> b -> c -> d`` via ``parent`` edges
    - shortcut ``b -> d`` via a ``skip`` edge
    - isolated node ``x`` reached from ``a`` via an ``other`` edge
    """
    a = await ItNode.create(name="a", depth=0)
    b = await ItNode.create(name="b", depth=1)
    c = await ItNode.create(name="c", depth=2)
    d = await ItNode.create(name="d", depth=3)
    x = await ItNode.create(name="x", depth=9)
    for src, tgt, et in [
        (a.id, b.id, "parent"),
        (b.id, c.id, "parent"),
        (c.id, d.id, "parent"),
        (b.id, d.id, "skip"),
        (a.id, x.id, "other"),
    ]:
        await ItEdge.create(source_id=src, target_id=tgt, edge_type=et)
    return a, b, c, d, x


async def _make_deep_chain(length: int = 6) -> list[ItNode]:
    """Seed a linear chain of *length* nodes linked by ``parent`` edges.

    ``length`` nodes make ``length - 1`` hops; with the default threshold of
    five, a length of six is the shortest chain that triggers the warning.
    """
    nodes = [await ItNode.create(name=f"n{i}", depth=i) for i in range(length)]
    for i in range(length - 1):
        await ItEdge.create(
            source_id=nodes[i].id,
            target_id=nodes[i + 1].id,
            edge_type="parent",
        )
    return nodes


# ---------------------------------------------------------------------------
# GraphTraversal — ancestors / descendants / neighbors
# ---------------------------------------------------------------------------


class TestTraversal:
    """GraphTraversal against real PostgreSQL recursive CTEs."""

    @pytest.mark.asyncio
    async def test_ancestors(self) -> None:
        a, b, c, d, _ = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        ancestors = await trav.ancestors(d.id, max_depth=5)
        assert sorted(r.name for r in ancestors) == ["a", "b", "c"]

    @pytest.mark.asyncio
    async def test_descendants(self) -> None:
        a, b, c, d, x = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        descendants = await trav.descendants(a.id, max_depth=5)
        assert sorted(r.name for r in descendants) == ["b", "c", "d", "x"]

    @pytest.mark.asyncio
    async def test_descendants_deduplicated_by_node(self) -> None:
        """A node reachable via multiple paths appears once (C1 regression)."""
        a, b, c, d, _ = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        descendants = await trav.descendants(a.id, max_depth=5)
        names = [r.name for r in descendants]
        assert len(names) == len(set(names))
        # b is reachable at depth 1 (direct) and depth 2 (via c); report once
        assert names.count("b") == 1

    @pytest.mark.asyncio
    async def test_edge_type_filter(self) -> None:
        a, b, c, d, _ = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        descendants = await trav.descendants(a.id, max_depth=5, edge_type="parent")
        assert sorted(r.name for r in descendants) == ["b", "c", "d"]

    @pytest.mark.asyncio
    async def test_edge_type_injection_payload_is_parameterized(self) -> None:
        """Malicious edge_type strings must not widen the result (C2 regression)."""
        a, b, c, d, _ = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        result = await trav.descendants(a.id, max_depth=5, edge_type="x' OR 1=1 --")
        assert result == []

    @pytest.mark.asyncio
    async def test_neighbors_outgoing_and_incoming(self) -> None:
        a, b, c, d, x = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        outgoing = await trav.neighbors(a.id, direction="outgoing", max_depth=1)
        assert sorted(r.name for r in outgoing) == ["b", "x"]
        incoming = await trav.neighbors(d.id, direction="incoming", max_depth=1)
        assert sorted(r.name for r in incoming) == ["b", "c"]

    @pytest.mark.asyncio
    async def test_neighbors_both_directions(self) -> None:
        a, b, c, d, x = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        # b is reachable both ways: a->b (outgoing from a) and b->c (outgoing
        # from b, so incoming to b). "both" must follow edges in either direction.
        both = await trav.neighbors(b.id, direction="both", max_depth=1)
        assert sorted(r.name for r in both) == ["a", "c", "d"]

    @pytest.mark.asyncio
    async def test_custom_source_target_fields(self) -> None:
        """source_field/target_field must actually drive the SQL (H2 regression)."""
        a, b, c, d, _ = await _make_tree()
        for src, tgt in [(a.id, b.id), (b.id, c.id)]:
            await ItCustomEdge.create(from_node=src, to_node=tgt)
        trav = GraphTraversal(
            ItNode,
            ItCustomEdge,
            source_field="from_node",
            target_field="to_node",
        )
        descendants = await trav.descendants(a.id, max_depth=5)
        assert sorted(r.name for r in descendants) == ["b", "c"]

    @pytest.mark.asyncio
    async def test_unknown_edge_field_raises(self) -> None:
        """F2 — an undeclared source/target field is rejected at init."""
        with pytest.raises(GraphTraversalError, match="Unknown edge field"):
            GraphTraversal(ItNode, ItEdge, source_field="nope")
        with pytest.raises(GraphTraversalError, match="Unknown edge field"):
            GraphTraversal(ItNode, ItEdge, target_field="nope")

    @pytest.mark.asyncio
    async def test_invalid_direction_raises(self) -> None:
        """F7 — unsupported neighbors direction must raise, not fall through."""
        a, b, c, d, x = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        with pytest.raises(GraphTraversalError, match="Unsupported direction"):
            await trav.neighbors(a.id, direction="diagonal")

    @pytest.mark.asyncio
    async def test_cycle_not_involving_start_terminates(self) -> None:
        """F4 — a cycle away from the start must not cause re-expansion.

        a -> p -> q -> r -> q forms a cycle (q<->r) that never touches the
        start node; the path-array guard stops it after one lap, so each
        node is reported exactly once and the query terminates.
        """
        a = await ItNode.create(name="a", depth=0)
        p = await ItNode.create(name="p", depth=0)
        q = await ItNode.create(name="q", depth=0)
        r = await ItNode.create(name="r", depth=0)
        for src, tgt in [(a.id, p.id), (p.id, q.id), (q.id, r.id), (r.id, q.id)]:
            await ItEdge.create(source_id=src, target_id=tgt)
        trav = GraphTraversal(ItNode, ItEdge)
        descendants = await trav.descendants(a.id, max_depth=6)
        names = [r.name for r in descendants]
        assert sorted(names) == ["p", "q", "r"]
        assert len(names) == len(set(names))


# ---------------------------------------------------------------------------
# GraphTraversal — has_cycle
# ---------------------------------------------------------------------------


class TestHasCycle:
    """Cycle detection against real PostgreSQL."""

    @pytest.mark.asyncio
    async def test_acyclic_graph(self) -> None:
        a, b, c, d, x = await _make_tree()
        trav = GraphTraversal(ItNode, ItEdge)
        assert await trav.has_cycle() is False

    @pytest.mark.asyncio
    async def test_directed_cycle(self) -> None:
        a, b, c, d, _ = await _make_tree()
        await ItEdge.create(source_id=d.id, target_id=a.id, edge_type="back")
        trav = GraphTraversal(ItNode, ItEdge)
        assert await trav.has_cycle() is True

    @pytest.mark.asyncio
    async def test_cycle_type_filtered_out(self) -> None:
        """A cycle using a different edge_type must not match the filter."""
        a, b, c, d, _ = await _make_tree()
        await ItEdge.create(source_id=d.id, target_id=a.id, edge_type="back")
        trav = GraphTraversal(ItNode, ItEdge)
        # the only cycle a->b->c->d->a mixes 'parent' and 'back' edges,
        # so a single-type filter must not report it
        assert await trav.has_cycle(edge_type="parent") is False
        assert await trav.has_cycle(edge_type="back") is False
        # a cycle made entirely of 'back' edges is detected
        p = await ItNode.create(name="p", depth=0)
        q = await ItNode.create(name="q", depth=0)
        await ItEdge.create(source_id=p.id, target_id=q.id, edge_type="back")
        await ItEdge.create(source_id=q.id, target_id=p.id, edge_type="back")
        assert await trav.has_cycle(edge_type="back") is True

    @pytest.mark.asyncio
    async def test_self_loop(self) -> None:
        a, b, c, d, _ = await _make_tree()
        y = await ItNode.create(name="y", depth=0)
        await ItEdge.create(source_id=y.id, target_id=y.id, edge_type="self")
        trav = GraphTraversal(ItNode, ItEdge)
        assert await trav.has_cycle() is True

    @pytest.mark.asyncio
    async def test_bidirectional_pair_is_cycle(self) -> None:
        """a<->b forms the closed walk a -> b -> a."""
        a, b, c, d, x = await _make_tree()
        await ItEdge.create(
            source_id=a.id, target_id=x.id, edge_type="undir", is_bidirectional=True
        )
        trav = GraphTraversal(ItNode, ItEdge)
        assert await trav.has_cycle() is True


class TestDepthWarnings:
    """Traversal and pathfinding warn only when the result reaches the threshold."""

    @pytest.mark.asyncio
    async def test_descendants_warns_at_threshold(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD + 1)
        trav = GraphTraversal(ItNode, ItEdge)
        with pytest.warns(
            UserWarning,
            match=rf"GraphTraversal\.descendants.*{DEPTH_WARN_THRESHOLD} hops",
        ):
            result = await trav.descendants(nodes[0].id, max_depth=10)
        assert len(result) == DEPTH_WARN_THRESHOLD

    @pytest.mark.asyncio
    async def test_descendants_silent_below_threshold(self) -> None:
        # One node fewer: DEPTH_WARN_THRESHOLD - 1 hops -> silent.
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD)
        trav = GraphTraversal(ItNode, ItEdge)
        result = await trav.descendants(nodes[0].id, max_depth=10)
        assert len(result) == DEPTH_WARN_THRESHOLD - 1

    @pytest.mark.asyncio
    async def test_ancestors_warns_at_threshold(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD + 1)
        trav = GraphTraversal(ItNode, ItEdge)
        with pytest.warns(
            UserWarning,
            match=rf"GraphTraversal\.ancestors.*{DEPTH_WARN_THRESHOLD} hops",
        ):
            result = await trav.ancestors(nodes[-1].id, max_depth=10)
        assert len(result) == DEPTH_WARN_THRESHOLD

    @pytest.mark.asyncio
    async def test_neighbors_warns_at_threshold(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD + 1)
        trav = GraphTraversal(ItNode, ItEdge)
        with pytest.warns(
            UserWarning,
            match=rf"GraphTraversal\.neighbors.*{DEPTH_WARN_THRESHOLD} hops",
        ):
            result = await trav.neighbors(
                nodes[0].id,
                direction="outgoing",
                max_depth=DEPTH_WARN_THRESHOLD,
            )
        assert len(result) == DEPTH_WARN_THRESHOLD

    @pytest.mark.asyncio
    async def test_has_cycle_never_warns(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD + 1)
        await ItEdge.create(
            source_id=nodes[-1].id,
            target_id=nodes[0].id,
            edge_type="back",
        )
        trav = GraphTraversal(ItNode, ItEdge)
        # has_cycle returns a bool with no depth exposure -> no warning, even
        # though the graph contains a cycle at the threshold.
        assert await trav.has_cycle() is True

    @pytest.mark.asyncio
    async def test_shortest_path_warns_at_threshold(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD + 1)
        with pytest.warns(
            UserWarning,
            match=rf"pathfinding\.shortest_path.*{DEPTH_WARN_THRESHOLD} hops",
        ):
            path = await shortest_path(
                ItNode,
                ItEdge,
                from_id=nodes[0].id,
                to_id=nodes[-1].id,
                max_hops=DEPTH_WARN_THRESHOLD + 1,
            )
        assert path is not None
        assert len(path) == DEPTH_WARN_THRESHOLD + 1

    @pytest.mark.asyncio
    async def test_shortest_path_silent_below_threshold(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD)
        path = await shortest_path(
            ItNode,
            ItEdge,
            from_id=nodes[0].id,
            to_id=nodes[-1].id,
            max_hops=DEPTH_WARN_THRESHOLD,
        )
        assert path is not None
        assert len(path) == DEPTH_WARN_THRESHOLD

    @pytest.mark.asyncio
    async def test_all_paths_warns_at_threshold(self) -> None:
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD + 1)
        with pytest.warns(
            UserWarning,
            match=rf"pathfinding\.all_paths.*{DEPTH_WARN_THRESHOLD} hops",
        ):
            paths = await all_paths(
                ItNode,
                ItEdge,
                from_id=nodes[0].id,
                to_id=nodes[-1].id,
                max_hops=DEPTH_WARN_THRESHOLD + 1,
            )
        assert len(paths) == 1

    @pytest.mark.asyncio
    async def test_find_cycles_warns_at_threshold(self) -> None:
        # A cycle of DEPTH_WARN_THRESHOLD nodes: its node count equals the hops.
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD)
        await ItEdge.create(
            source_id=nodes[-1].id,
            target_id=nodes[0].id,
            edge_type="back",
        )
        with pytest.warns(
            UserWarning,
            match=rf"pathfinding\.find_cycles.*{DEPTH_WARN_THRESHOLD} hops",
        ):
            cycles = await find_cycles(ItNode, ItEdge, max_depth=10)
        assert len(cycles) == 1
        assert len(cycles[0]) == DEPTH_WARN_THRESHOLD

    @pytest.mark.asyncio
    async def test_find_cycles_silent_below_threshold(self) -> None:
        # DEPTH_WARN_THRESHOLD - 1 nodes in the loop -> below the threshold.
        nodes = await _make_deep_chain(DEPTH_WARN_THRESHOLD - 1)
        await ItEdge.create(
            source_id=nodes[-1].id,
            target_id=nodes[0].id,
            edge_type="back",
        )
        cycles = await find_cycles(ItNode, ItEdge, max_depth=10)
        assert len(cycles) == 1
        assert len(cycles[0]) == DEPTH_WARN_THRESHOLD - 1


# ---------------------------------------------------------------------------
# Pathfinding — shortest_path / all_paths / find_cycles
# ---------------------------------------------------------------------------


class TestShortestPath:
    """shortest_path against real PostgreSQL."""

    @pytest.mark.asyncio
    async def test_shortest_path_with_type_filter(self) -> None:
        a, b, c, d, _ = await _make_tree()
        path = await shortest_path(
            ItNode, ItEdge, from_id=a.id, to_id=d.id, max_hops=6, edge_type="parent"
        )
        assert path is not None
        assert [n["name"] for n in path] == ["a", "b", "c", "d"]

    @pytest.mark.asyncio
    async def test_shortest_path_uses_fastest_route(self) -> None:
        a, b, c, d, _ = await _make_tree()
        path = await shortest_path(ItNode, ItEdge, from_id=a.id, to_id=d.id, max_hops=6)
        assert path is not None
        # the 'skip' edge b -> d makes this shorter than the parent chain
        assert [n["name"] for n in path] == ["a", "b", "d"]

    @pytest.mark.asyncio
    async def test_no_path_returns_none(self) -> None:
        a, b, c, d, x = await _make_tree()
        isolated = await ItNode.create(name="iso", depth=0)
        path = await shortest_path(
            ItNode, ItEdge, from_id=a.id, to_id=isolated.id, max_hops=6
        )
        assert path is None

    @pytest.mark.asyncio
    async def test_injection_payload_returns_none(self) -> None:
        a, b, c, d, _ = await _make_tree()
        path = await shortest_path(
            ItNode,
            ItEdge,
            from_id=a.id,
            to_id=d.id,
            max_hops=6,
            edge_type="x' OR 1=1 --",
        )
        assert path is None

    @pytest.mark.asyncio
    async def test_custom_source_target_fields(self) -> None:
        """F3 — source_field/target_field must drive the pathfinding SQL."""
        a, b, c, d, _ = await _make_tree()
        for src, tgt in [(a.id, b.id), (b.id, c.id), (c.id, d.id)]:
            await ItCustomEdge.create(from_node=src, to_node=tgt)
        path = await shortest_path(
            ItNode,
            ItCustomEdge,
            from_id=a.id,
            to_id=d.id,
            max_hops=6,
            source_field="from_node",
            target_field="to_node",
        )
        assert path is not None
        assert [n["name"] for n in path] == ["a", "b", "c", "d"]

    @pytest.mark.asyncio
    async def test_unknown_edge_field_raises(self) -> None:
        """F3 — an undeclared source/target field is rejected up front."""
        with pytest.raises(GraphTraversalError, match="Unknown edge field"):
            await shortest_path(ItNode, ItEdge, from_id=1, to_id=2, source_field="nope")
        with pytest.raises(GraphTraversalError, match="Unknown edge field"):
            await all_paths(ItNode, ItEdge, from_id=1, to_id=2, target_field="nope")


class TestAllPaths:
    """all_paths against real PostgreSQL."""

    @pytest.mark.asyncio
    async def test_all_paths_with_type_filter(self) -> None:
        a, b, c, d, _ = await _make_tree()
        paths = await all_paths(
            ItNode,
            ItEdge,
            from_id=a.id,
            to_id=d.id,
            max_hops=6,
            max_paths=10,
            edge_type="parent",
        )
        names = ["-".join(n["name"] for n in p) for p in paths]
        assert names == ["a-b-c-d"]

    @pytest.mark.asyncio
    async def test_all_paths_unfiltered(self) -> None:
        a, b, c, d, _ = await _make_tree()
        paths = await all_paths(
            ItNode, ItEdge, from_id=a.id, to_id=d.id, max_hops=6, max_paths=10
        )
        names = sorted("-".join(n["name"] for n in p) for p in paths)
        # both routes a->b->d and a->b->c->d exist; shortest first per row
        assert "a-b-d" in names
        assert "a-b-c-d" in names

    @pytest.mark.asyncio
    async def test_max_paths_limit(self) -> None:
        a, b, c, d, _ = await _make_tree()
        paths = await all_paths(
            ItNode, ItEdge, from_id=a.id, to_id=d.id, max_hops=6, max_paths=1
        )
        assert len(paths) == 1


class TestFindCycles:
    """find_cycles against real PostgreSQL."""

    @pytest.mark.asyncio
    async def test_acyclic_graph_has_no_cycles(self) -> None:
        a, b, c, d, x = await _make_tree()
        cycles = await find_cycles(ItNode, ItEdge, max_depth=10)
        assert cycles == []

    @pytest.mark.asyncio
    async def test_cycles_are_canonical_and_complete(self) -> None:
        a, b, c, d, x = await _make_tree()
        await ItEdge.create(source_id=d.id, target_id=a.id, edge_type="back")
        y = await ItNode.create(name="y", depth=0)
        await ItEdge.create(source_id=y.id, target_id=y.id, edge_type="self")

        cycles = await find_cycles(ItNode, ItEdge, max_depth=10)
        names = [tuple(n["name"] for n in cyc) for cyc in cycles]

        # exactly the 3 simple cycles, each reported once (no rotations):
        # the 4-cycle a->b->c->d->a, the triangle a->b->d->a (via 'skip'),
        # and the self-loop y->y
        assert len(names) == 3, names
        assert any(set(t) == {"a", "b", "c", "d"} for t in names), names
        assert any(set(t) == {"a", "b", "d"} for t in names), names
        assert ("y",) in names, names

    @pytest.mark.asyncio
    async def test_bidirectional_pair_cycle(self) -> None:
        a, b, c, d, x = await _make_tree()
        await ItEdge.create(
            source_id=a.id, target_id=x.id, edge_type="undir", is_bidirectional=True
        )
        cycles = await find_cycles(ItNode, ItEdge, max_depth=10)
        names = [tuple(n["name"] for n in cyc) for cyc in cycles]
        assert len(names) == 1, names
        assert set(names[0]) == {"a", "x"}, names

    @pytest.mark.asyncio
    async def test_max_cycles_limit(self) -> None:
        """F8 — max_cycles caps the result; None removes the LIMIT."""
        a, b, c, d, _ = await _make_tree()
        await ItEdge.create(source_id=d.id, target_id=a.id, edge_type="back")
        y = await ItNode.create(name="y", depth=0)
        await ItEdge.create(source_id=y.id, target_id=y.id, edge_type="self")
        # 3 simple cycles: 4-cycle, triangle (via skip), and self-loop
        unlimited = await find_cycles(ItNode, ItEdge, max_depth=10, max_cycles=None)
        assert len(unlimited) == 3
        limited = await find_cycles(ItNode, ItEdge, max_depth=10, max_cycles=2)
        assert len(limited) == 2

    @pytest.mark.asyncio
    async def test_custom_source_target_fields(self) -> None:
        """F3 — find_cycles respects custom source/target field names."""
        a, b, c, d, _ = await _make_tree()
        p = await ItNode.create(name="p", depth=0)
        q = await ItNode.create(name="q", depth=0)
        await ItCustomEdge.create(from_node=p.id, to_node=q.id)
        await ItCustomEdge.create(from_node=q.id, to_node=p.id)
        cycles = await find_cycles(
            ItNode,
            ItCustomEdge,
            max_depth=10,
            source_field="from_node",
            target_field="to_node",
        )
        names = [tuple(n["name"] for n in cyc) for cyc in cycles]
        assert len(names) == 1, names
        assert set(names[0]) == {"p", "q"}, names

    @pytest.mark.asyncio
    async def test_unknown_edge_field_raises(self) -> None:
        """F3 — an undeclared source/target field is rejected up front."""
        with pytest.raises(GraphTraversalError, match="Unknown edge field"):
            await find_cycles(ItNode, ItEdge, max_depth=5, target_field="nope")


# ---------------------------------------------------------------------------
# Namespace scoping — tenant isolation on the live CTEs
# ---------------------------------------------------------------------------


async def _make_ns_chain(
    namespace: str, *, length: int = 3, cycle: bool = False
) -> list[NsItNode]:
    """Seed a linear chain (optionally closed into a cycle) for one tenant."""
    nodes = [
        await NsItNode.create(name=f"{namespace}-{i}", depth=i, namespace=namespace)
        for i in range(length)
    ]
    for i in range(length - 1):
        await NsItEdge.create(
            source_id=nodes[i].id,
            target_id=nodes[i + 1].id,
            edge_type="parent",
            namespace=namespace,
        )
    if cycle:
        await NsItEdge.create(
            source_id=nodes[-1].id,
            target_id=nodes[0].id,
            edge_type="back",
            namespace=namespace,
        )
    return nodes


class TestNamespaceScope:
    """A ``namespace=`` walk sees only that tenant's rows."""

    @pytest.mark.asyncio
    async def test_descendants_and_ancestors_scoped_to_namespace(self) -> None:
        a_nodes = await _make_ns_chain("tenant-a")
        await _make_ns_chain("tenant-b")
        trav = GraphTraversal(NsItNode, NsItEdge, namespace="tenant-a")

        descendants = await trav.descendants(a_nodes[0].id, max_depth=5)
        assert [r.name for r in descendants] == ["tenant-a-1", "tenant-a-2"]

        ancestors = await trav.ancestors(a_nodes[-1].id, max_depth=5)
        # Ordered by hop distance (path_depth ascending): nearest parent first.
        assert [r.name for r in ancestors] == ["tenant-a-1", "tenant-a-0"]

    @pytest.mark.asyncio
    async def test_unscoped_traversal_sees_every_namespace(self) -> None:
        a_nodes = await _make_ns_chain("tenant-a")
        await _make_ns_chain("tenant-b")
        trav = GraphTraversal(NsItNode, NsItEdge)

        descendants = await trav.descendants(a_nodes[0].id, max_depth=5)
        assert sorted(r.name for r in descendants) == ["tenant-a-1", "tenant-a-2"]

    @pytest.mark.asyncio
    async def test_shortest_path_scoped_to_namespace(self) -> None:
        a_nodes = await _make_ns_chain("tenant-a")
        path = await shortest_path(
            NsItNode,
            NsItEdge,
            from_id=a_nodes[0].id,
            to_id=a_nodes[-1].id,
            max_hops=5,
            namespace="tenant-a",
        )
        assert path is not None
        assert [n["name"] for n in path] == ["tenant-a-0", "tenant-a-1", "tenant-a-2"]
        # A different tenant cannot reach this tenant's nodes.
        other = await shortest_path(
            NsItNode,
            NsItEdge,
            from_id=a_nodes[0].id,
            to_id=a_nodes[-1].id,
            max_hops=5,
            namespace="tenant-b",
        )
        assert other is None

    @pytest.mark.asyncio
    async def test_all_paths_scoped_to_namespace(self) -> None:
        a_nodes = await _make_ns_chain("tenant-a")
        paths = await all_paths(
            NsItNode,
            NsItEdge,
            from_id=a_nodes[0].id,
            to_id=a_nodes[-1].id,
            max_hops=5,
            namespace="tenant-a",
        )
        assert len(paths) == 1
        assert (
            await all_paths(
                NsItNode,
                NsItEdge,
                from_id=a_nodes[0].id,
                to_id=a_nodes[-1].id,
                max_hops=5,
                namespace="tenant-b",
            )
            == []
        )

    @pytest.mark.asyncio
    async def test_find_cycles_scoped_to_namespace(self) -> None:
        await _make_ns_chain("tenant-a", cycle=True)
        b_nodes = await _make_ns_chain("tenant-b", length=2, cycle=True)

        a_cycles = await find_cycles(
            NsItNode, NsItEdge, max_depth=10, namespace="tenant-a"
        )
        assert len(a_cycles) == 1
        assert {n["name"] for n in a_cycles[0]} == {
            "tenant-a-0",
            "tenant-a-1",
            "tenant-a-2",
        }

        b_cycles = await find_cycles(
            NsItNode, NsItEdge, max_depth=10, namespace="tenant-b"
        )
        names = {n["name"] for n in b_cycles[0]}
        assert names == {n.name for n in b_nodes}

    @pytest.mark.asyncio
    async def test_blank_namespace_raises(self) -> None:
        a_nodes = await _make_ns_chain("tenant-a")
        with pytest.raises(GraphTraversalError, match="namespace"):
            await shortest_path(
                NsItNode,
                NsItEdge,
                from_id=a_nodes[0].id,
                to_id=a_nodes[-1].id,
                namespace="",
            )
        with pytest.raises(GraphTraversalError, match="namespace"):
            await all_paths(
                NsItNode,
                NsItEdge,
                from_id=a_nodes[0].id,
                to_id=a_nodes[-1].id,
                namespace="  ",
            )
        with pytest.raises(GraphTraversalError, match="namespace"):
            await find_cycles(NsItNode, NsItEdge, namespace="")
