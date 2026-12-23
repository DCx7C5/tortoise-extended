"""Integration tests for ``UnifiedNode`` — the BigInt-keyed node base.

Requires the docker stack (see ``docker-compose.dev.yml``): PostgreSQL on
``127.0.0.1:5434``, database ``tortoise_test_unified``.  The module skips when
the socket is closed; ``TORTOISE_TEST_DB`` overrides the URL.

Run with: uv run pytest tests/test_unified_node.py -v
"""

from collections.abc import AsyncGenerator
from uuid import UUID

import pytest
from tortoise import Tortoise
from tortoise import fields as tf

import tortoise_extended  # noqa: F401 — apply patches
from tortoise_extended import Graph
from tortoise_extended.exceptions import GraphError, GraphTraversalError
from tortoise_extended.expressions._node_key import node_key_column
from tortoise_extended.expressions.graph_traversal import GraphTraversal
from tortoise_extended.fields.uuid import UUID7Field
from tortoise_extended.models import (
    Edge,
    NodeMixin,
    UnifiedIdModel,
    UnifiedNode as UnifiedNodeBase,
)
from tests._pg_env import database_url, pg_skip_reason

# --- Test model ------------------------------------------------------------


class UnifiedNode(UnifiedNodeBase):
    """Concrete BigInt-keyed node: only ``Meta.table`` and ``Meta.indexes``."""

    name = tf.CharField(max_length=64, description="Human-readable node name")

    class Meta:
        table = "unified_nodes"
        indexes = (("namespace", "depth"),)


class UnifiedEdge(Edge):
    """UUID-endpoint edge model for the ``UnifiedNode`` uid edge helpers."""

    class Meta:
        table = "unified_node_edges"
        indexes = ()


UnifiedNode.edge_model = UnifiedEdge


# --- Config — skip entire module if PG is not available --------------------


DB_URL = database_url()


_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)


# --- Fixtures --------------------------------------------------------------

_TABLES = ("unified_nodes", "unified_node_edges")


@pytest.fixture(scope="module", autouse=True)
async def _init_db() -> AsyncGenerator[None, None]:
    """Initialize Tortoise ORM against the live PostgreSQL test database."""
    _ = await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_unified_node"]},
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
async def _clean_tables() -> AsyncGenerator[None, None]:
    """Truncate the node table before every test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query("TRUNCATE unified_nodes, unified_node_edges CASCADE")
    yield


async def _seed_chain() -> tuple[UnifiedNode, UnifiedNode, UnifiedNode]:
    """Create ``root -> child -> grandchild`` in the ``shop`` namespace."""
    root = await UnifiedNode.create(namespace="shop", is_root=True, name="root")
    child = await root.add_child(name="child")
    grandchild = await child.add_child(name="grandchild")
    return root, child, grandchild


# --- Shape: the merged identity, uid and integer parent key ----------------


class TestUnifiedNodeShape:
    """UnifiedNode merges BigInt identity, UUID7 uid and NodeMixin."""

    def test_identity_is_bigint_pk_plus_uuid7_uid(self) -> None:
        fields_map = UnifiedNode._meta.fields_map
        assert UnifiedNode._meta.pk_attr == "id"
        assert isinstance(fields_map["id"], tf.BigIntField)
        assert fields_map["id"].pk is True
        assert isinstance(fields_map["uid"], UUID7Field)
        assert fields_map["uid"].unique is True

    def test_parent_id_is_a_bigint_column(self) -> None:
        parent_field = UnifiedNode._meta.fields_map["parent_id"]
        assert isinstance(parent_field, tf.BigIntField)
        assert parent_field.null is True

    def test_inherits_both_halves_and_the_node_helpers(self) -> None:
        assert issubclass(UnifiedNode, UnifiedIdModel)
        assert issubclass(UnifiedNode, NodeMixin)
        # NodeMixin's default ordering is the BigInt pk.
        assert UnifiedNode.ordering_field == "id"

    def test_base_is_abstract_and_declares_the_index(self) -> None:
        assert UnifiedNodeBase.Meta.abstract is True
        assert UnifiedNodeBase.Meta.indexes == (("namespace", "depth"),)

    async def test_postgres_column_types(self) -> None:
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = $1 "
            "AND column_name IN ('id', 'parent_id', 'uid') ORDER BY column_name",
            ["unified_nodes"],
        )
        assert [(row["column_name"], row["data_type"]) for row in rows] == [
            ("id", "bigint"),
            ("parent_id", "bigint"),
            ("uid", "uuid"),
        ]


# --- A 3-level BigInt-keyed tree ------------------------------------------


class TestThreeLevelTree:
    """add_child / descendants / move_to / to_tree on integer parent keys."""

    async def test_add_child_builds_integer_parent_links(self) -> None:
        root, child, grandchild = await _seed_chain()

        assert isinstance(root.id, int)
        assert isinstance(root.uid, UUID)
        assert isinstance(child.parent_id, int)
        assert child.parent_id == root.id
        assert grandchild.parent_id == child.id
        assert (child.depth, grandchild.depth) == (1, 2)
        assert root.child_count == 1
        stored = await UnifiedNode.get(pk=grandchild.pk)
        assert stored.parent_id == child.id

    async def test_descendants_walk_the_chain(self) -> None:
        root, child, grandchild = await _seed_chain()

        descendants = await root.descendants().all()
        assert [node.name for node in descendants] == ["child", "grandchild"]
        assert [node.id for node in descendants] == [child.id, grandchild.id]
        assert all(isinstance(node.parent_id, int) for node in descendants)

    async def test_move_to_reparents_with_integer_keys(self) -> None:
        root, child, grandchild = await _seed_chain()
        kitchen = await UnifiedNode.create(
            namespace="shop", is_root=True, name="kitchen"
        )
        shelf = await kitchen.add_child(name="shelf")

        await child.move_to(shelf)

        # The moved instance reflects its new position, still BigInt-keyed.
        assert child.parent_id == shelf.id
        assert isinstance(child.parent_id, int)
        assert child.depth == shelf.depth + 1

        stored_child = await UnifiedNode.get(pk=child.id)
        stored_grandchild = await UnifiedNode.get(pk=grandchild.id)
        assert stored_child.parent_id == shelf.id
        assert stored_grandchild.parent_id == child.id
        assert stored_grandchild.depth == shelf.depth + 2
        # Counters: old parent lost the branch, new parent gained it.
        assert (await UnifiedNode.get(pk=root.id)).child_count == 0
        assert (await UnifiedNode.get(pk=shelf.id)).child_count == 1
        assert await stored_child.validate_node() == []
        assert await stored_grandchild.validate_node() == []

    async def test_to_tree_nests_the_descendants_slice(self) -> None:
        root, child, grandchild = await _seed_chain()

        forest = UnifiedNode.to_tree(await root.descendants().all())

        # The slice's top node is promoted: its parent lives outside it.
        assert len(forest) == 1
        assert forest[0].node.id == child.id
        assert isinstance(forest[0].node.parent_id, int)
        assert [tree.node.id for tree in forest[0].children] == [grandchild.id]
        assert forest[0].children[0].children == []

    async def test_uid_stays_unique_across_rows(self) -> None:
        root, child, grandchild = await _seed_chain()
        other = await UnifiedNode.create(namespace="shop", is_root=True, name="other")

        nodes = [root, child, grandchild, other]
        uids = [node.uid for node in nodes]
        assert all(isinstance(uid, UUID) for uid in uids)
        assert len(set(uids)) == len(nodes)
        assert all(isinstance(node.id, int) for node in nodes)

        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT count(*) AS total, count(DISTINCT uid) AS distinct_uids "
            "FROM unified_nodes"
        )
        assert rows[0]["total"] == rows[0]["distinct_uids"] == len(nodes)


# --- node_key and uid-keyed edge helpers ----------------------------------


class TestUidNodeKey:
    """Traversal / Graph / edge helpers use ``uid`` for UUID endpoints."""

    def test_default_node_key_rejected_for_uuid_endpoints(self) -> None:
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            GraphTraversal(UnifiedNode, UnifiedEdge)
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            Graph(UnifiedNode, UnifiedEdge)

    def test_uid_node_key_resolves(self) -> None:
        assert node_key_column(UnifiedNode, "uid", edge_model=UnifiedEdge) == (
            "uid",
            '"uid"',
        )
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            node_key_column(UnifiedNode, edge_model=UnifiedEdge)

    async def test_edge_helpers_store_and_filter_uid(self) -> None:
        a = await UnifiedNode.create(namespace="shop", is_root=True, name="a")
        b = await UnifiedNode.create(namespace="shop", is_root=True, name="b")

        edge = await a.connect(b, edge_type="cites")
        assert edge.source_id == a.uid
        assert edge.target_id == b.uid
        assert edge.source_id != a.pk

        peers = await a.neighbours()
        assert [node.uid for node in peers] == [b.uid]
        assert await a.delete_edges() == 1
        assert await UnifiedEdge.all().count() == 0

    async def test_edge_helper_disconnect_filters_by_uid(self) -> None:
        a = await UnifiedNode.create(namespace="shop", is_root=True, name="a")
        b = await UnifiedNode.create(namespace="shop", is_root=True, name="b")
        _ = await a.connect(b, edge_type="cites")
        _ = await a.connect(b, edge_type="mentions")

        assert await a.disconnect(b, edge_type="cites") == 1

        remaining = await UnifiedEdge.all()
        assert len(remaining) == 1
        assert remaining[0].source_id == a.uid
        assert remaining[0].target_id == b.uid
        assert remaining[0].edge_type == "mentions"

    async def test_unpersisted_node_rejected_by_edge_helpers(self) -> None:
        saved = await UnifiedNode.create(namespace="shop", is_root=True, name="saved")
        unsaved = UnifiedNode(namespace="shop", is_root=True, name="unsaved")
        assert unsaved.pk is None
        assert unsaved._saved_in_db is not True

        with pytest.raises(GraphError, match="unpersisted"):
            await unsaved.connect(saved, edge_type="cites")

    async def test_uid_node_key_traversal_walks_uid(self) -> None:
        a = await UnifiedNode.create(namespace="shop", is_root=True, name="a")
        b = await UnifiedNode.create(namespace="shop", is_root=True, name="b")
        _ = await a.connect(b, edge_type="cites")

        rows = await GraphTraversal(
            UnifiedNode, UnifiedEdge, node_key="uid"
        ).descendants(a.uid)

        assert [(row.id, row.name) for row in rows] == [(b.uid, "b")]
        assert isinstance(rows[0].id, UUID)

    async def test_graph_facade_node_key_uid_links_and_reads(self) -> None:
        a = await UnifiedNode.create(namespace="shop", is_root=True, name="a")
        b = await UnifiedNode.create(namespace="shop", is_root=True, name="b")
        graph = Graph(UnifiedNode, UnifiedEdge, namespace="shop", node_key="uid")

        edge = await graph.link(a, b, edge_type="cites")

        assert edge.source_id == a.uid
        assert edge.target_id == b.uid
        outgoing = await graph.neighbours(a, direction="outgoing")
        assert [node.uid for node in outgoing] == [b.uid]
        path = await graph.shortest_path(a, b)
        assert [node.uid for node in path] == [a.uid, b.uid]

    async def test_unpersisted_node_rejected_by_graph(self) -> None:
        saved = await UnifiedNode.create(namespace="shop", is_root=True, name="saved")
        unsaved = UnifiedNode(namespace="shop", is_root=True, name="unsaved")
        graph = Graph(UnifiedNode, UnifiedEdge, namespace="shop", node_key="uid")

        assert unsaved.pk is None
        assert unsaved._saved_in_db is not True
        with pytest.raises(GraphError, match="unpersisted"):
            await graph.link(unsaved, saved, edge_type="cites")


# --- Exports ---------------------------------------------------------------


class TestExports:
    """``UnifiedNode`` is exported from the models package only."""

    def test_exports(self) -> None:
        from tortoise_extended.models import UnifiedNode as ModelsLevel

        assert ModelsLevel is UnifiedNodeBase
        assert not hasattr(tortoise_extended, "UnifiedNode")
        assert "UnifiedNode" not in tortoise_extended.__all__
