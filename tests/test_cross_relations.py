"""Integration tests for the §Z cross-relations layer.

Covers the ``node_key`` join key across traversal / pathfinding / vector search
/ the ``Graph`` facade, ``PolymorphicRefMixin``, the UUID endpoint rule in the
``NodeMixin`` edge helpers, ``Edge`` / ``NodeMixin`` orphan-cleanup helpers and
the cross-domain FK matrix — all against live PostgreSQL.

Requires the docker stack (see ``docker-compose.dev.yml``): PostgreSQL 18 with
pgvector/TimescaleDB on ``127.0.0.1:5434``.  The DSN honours
``TORTOISE_TEST_DB``.
"""

import importlib
from collections.abc import AsyncGenerator
from typing import get_args
from uuid import UUID, uuid4

import pytest
from tortoise import Tortoise, fields
from tortoise.queryset import QuerySet

import tortoise_extended
from tortoise_extended import (
    Graph,
    GraphVectorHit,
    GraphVectorSearch,
    VectorField,
)
from tortoise_extended._endpoint import has_uuid_endpoints
from tortoise_extended.exceptions import (
    GraphError,
    GraphTraversalError,
    PolymorphicRefError,
)
from tortoise_extended.expressions._node_key import node_key_column
from tortoise_extended.expressions.graph_traversal import GraphTraversal
from tortoise_extended.expressions.pathfinding import (
    PathNode,
    PathRow,
    all_paths,
    find_cycles,
    shortest_path,
)
from tortoise_extended.fields import CharField
from tortoise_extended.models import (
    Edge,
    Model,
    Node,
    NodeMixin,
    PolymorphicRefMixin,
    SoftDeleteNode,
    UnifiedIdModel,
    UnifiedNode as UnifiedNodeBase,
    ref_label,
    resolve_ref_model,
)
from tortoise_extended.models.node import _resolve_endpoint
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Test models
# ---------------------------------------------------------------------------


class UniNode(UnifiedNodeBase):
    """UnifiedNode-style node: BigInt pk + UUID7 uid, name and embedding."""

    name = CharField(max_length=100)
    embedding = VectorField(dimensions=3, null=True)

    class Meta:
        table = "cross_uni_nodes"
        indexes = (("namespace", "depth"),)


class UniEdge(Edge):
    """UUID-endpoint Edge subclass used across the cross-relations tests."""

    class Meta:
        table = "cross_uni_edges"
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )


UniNode.edge_model = UniEdge


class PlainNode(Node):
    """UUID7-pk Node subclass (default node_key is its UUID primary key)."""

    class Meta:
        table = "cross_plain_nodes"
        indexes = (("namespace", "depth"),)


PlainNode.edge_model = UniEdge


class UuidModel(Model):
    """Plain Model with a UUID pk — default node_key unchanged."""

    id = fields.UUIDField(primary_key=True, default=uuid4)
    name = CharField(max_length=100)
    depth = fields.IntField(default=0)

    class Meta:
        table = "cross_uuid_models"


class UniModel(UnifiedIdModel):
    """UnifiedIdModel target: BigInt pk + UUID7 uid."""

    title = CharField(max_length=64)

    class Meta:
        table = "cross_uni_models"


class RefDoc(PolymorphicRefMixin, Model):
    """Model holding one polymorphic cross-table reference."""

    action = CharField(max_length=64)

    class Meta:
        table = "cross_ref_docs"
        indexes = (("ref_type", "ref_uid"),)


class BigTarget(Model):
    """BigInt-pk model — not a valid polymorphic ref target."""

    label = CharField(max_length=64)

    class Meta:
        table = "cross_big_targets"


class BigNode(NodeMixin, Model):
    """BigInt-pk node paired with the UUID-endpoint ``UniEdge``."""

    parent_id = fields.BigIntField(null=True, db_index=True)

    class Meta:
        table = "cross_big_nodes"
        indexes = (("namespace", "depth"),)


BigNode.edge_model = UniEdge


class BareSoft(SoftDeleteNode):
    """Bare SoftDeleteNode: BigInt pk, not a UUID endpoint."""

    parent_id = fields.BigIntField(null=True, db_index=True)

    class Meta:
        table = "cross_bare_soft"
        indexes = (("namespace", "depth"),)


BareSoft.edge_model = UniEdge


class StackedSoftNode(SoftDeleteNode, Node):
    """SoftDeleteNode stacked with Node: UUID7 pk, a valid UUID endpoint."""

    class Meta:
        table = "cross_stacked_soft"
        indexes = (("namespace", "depth"),)


StackedSoftNode.edge_model = UniEdge


class CustomEndpointEdge(Edge):
    """Edge subclass with custom endpoint columns for cleanup-helper tests."""

    src = fields.UUIDField(db_index=True)
    dst = fields.UUIDField(db_index=True)

    class Meta:
        table = "cross_custom_endpoint_edges"
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )


class MixedEdge(Model):
    """Mixed endpoints: BigInt source, UUID target (non-UUID predicate)."""

    source_id = fields.BigIntField(db_index=True)
    target_id = fields.UUIDField(db_index=True)
    edge_type = CharField(max_length=32, default="rel")

    class Meta:
        table = "cross_mixed_edges"
        indexes = ()


class MixedNode(NodeMixin, Model):
    """BigInt-pk node whose ``edge_model`` has mixed endpoint columns."""

    parent_id = fields.BigIntField(null=True, db_index=True)

    class Meta:
        table = "cross_mixed_nodes"
        indexes = (("namespace", "depth"),)


MixedNode.edge_model = MixedEdge


class LonelyNode(NodeMixin, Model):
    """Node with no configured ``edge_model``."""

    parent_id = fields.BigIntField(null=True, db_index=True)

    class Meta:
        table = "cross_lonely_nodes"
        indexes = (("namespace", "depth"),)


class BadEdge(Model):
    """Edge model missing ``source_id`` — validation must refuse it."""

    target_id = fields.UUIDField()

    class Meta:
        abstract = True


class NoTypeEdge(Model):
    """Edge model without ``edge_type`` — filtering must refuse it."""

    source_id = fields.UUIDField()
    target_id = fields.UUIDField()

    class Meta:
        abstract = True


class FkToNode(Model):
    """Model → Node foreign key (target pk is a UUID7)."""

    node = fields.ForeignKeyField(
        "models.PlainNode",
        related_name="back_fk_docs",
        null=True,
        on_delete=fields.OnDelete.SET_NULL,
    )

    class Meta:
        table = "cross_fk_to_node"


class FkToModel(Node):
    """Node → Model foreign key (target pk is a BigInt)."""

    target = fields.ForeignKeyField(
        "models.UniModel",
        related_name="node_fks",
        null=True,
        on_delete=fields.OnDelete.SET_NULL,
    )

    class Meta:
        table = "cross_fk_to_model"
        indexes = (("namespace", "depth"),)


class FkToUidOnModel(Model):
    """Model FK to ``UnifiedIdModel.uid`` via ``to_field="uid"``."""

    target = fields.ForeignKeyField(
        "models.UniModel",
        to_field="uid",
        related_name="uid_model_fks",
        null=True,
        on_delete=fields.OnDelete.SET_NULL,
    )

    class Meta:
        table = "cross_fk_uid_model"


class FkToUidOnUnified(UnifiedIdModel):
    """UnifiedIdModel FK to ``UnifiedNode.uid`` via ``to_field="uid"``."""

    target = fields.ForeignKeyField(
        "models.UniNode",
        to_field="uid",
        related_name="uid_unified_fks",
        null=True,
        on_delete=fields.OnDelete.SET_NULL,
    )

    class Meta:
        table = "cross_fk_uid_unified"


class FkToUidOnNode(Node):
    """Node FK to ``UnifiedIdModel.uid`` via ``to_field="uid"``."""

    target = fields.ForeignKeyField(
        "models.UniModel",
        to_field="uid",
        related_name="uid_node_fks",
        null=True,
        on_delete=fields.OnDelete.SET_NULL,
    )

    class Meta:
        table = "cross_fk_uid_node"
        indexes = (("namespace", "depth"),)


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
# Fixtures
# ---------------------------------------------------------------------------

_TABLES = (
    "cross_uni_nodes",
    "cross_uni_edges",
    "cross_plain_nodes",
    "cross_uuid_models",
    "cross_uni_models",
    "cross_ref_docs",
    "cross_big_targets",
    "cross_big_nodes",
    "cross_bare_soft",
    "cross_stacked_soft",
    "cross_custom_endpoint_edges",
    "cross_mixed_edges",
    "cross_mixed_nodes",
    "cross_lonely_nodes",
    "cross_fk_to_node",
    "cross_fk_to_model",
    "cross_fk_uid_model",
    "cross_fk_uid_unified",
    "cross_fk_uid_node",
)


@pytest.fixture(scope="module", autouse=True)
async def _init_db() -> AsyncGenerator[None, None]:
    """Initialize Tortoise ORM against the live PostgreSQL test database."""
    _ = await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests.test_cross_relations"]},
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
    """Truncate every table in this module before each test."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query("TRUNCATE " + ", ".join(_TABLES) + " CASCADE")
    yield


async def _seed_uid_chain() -> tuple[UniNode, UniNode, UniNode]:
    """Create ``a -> b -> c`` keyed by ``uid`` in the ``shop`` namespace."""
    a = await UniNode.create(namespace="shop", is_root=True, name="a")
    b = await UniNode.create(namespace="shop", is_root=True, name="b")
    c = await UniNode.create(namespace="shop", is_root=True, name="c")
    _ = await UniEdge.create(
        source_id=a.uid, target_id=b.uid, edge_type="rel", namespace="shop"
    )
    _ = await UniEdge.create(
        source_id=b.uid, target_id=c.uid, edge_type="rel", namespace="shop"
    )
    return a, b, c


# ---------------------------------------------------------------------------
# node_key — traversal
# ---------------------------------------------------------------------------


class TestNodeKeyTraversal:
    """GraphTraversal joins on an explicit ``node_key`` field."""

    async def test_uid_node_key_walks_by_uid(self) -> None:
        a, b, c = await _seed_uid_chain()
        traversal = GraphTraversal(UniNode, UniEdge, node_key="uid")

        descendants = await traversal.descendants(a.uid)
        assert [(row.id, row.name) for row in descendants] == [
            (b.uid, "b"),
            (c.uid, "c"),
        ]
        assert all(isinstance(row.id, UUID) for row in descendants)

        ancestors = await traversal.ancestors(c.uid)
        # ancestors are ordered closest-first (path_depth ascending): b then a.
        assert [(row.id, row.name) for row in ancestors] == [
            (b.uid, "b"),
            (a.uid, "a"),
        ]
        assert all(isinstance(row.id, UUID) for row in ancestors)

        neighbors = await traversal.neighbors(a.uid, direction="outgoing")
        assert [(row.id, row.name) for row in neighbors] == [(b.uid, "b")]
        assert isinstance(neighbors[0].id, UUID)

    def test_default_node_key_raises_on_uid_node_and_uuid_edges(self) -> None:
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            GraphTraversal(UniNode, UniEdge)

    async def test_default_node_key_unchanged_on_plain_uuid_node(self) -> None:
        a = await PlainNode.create(namespace="shop", name="a")
        b = await PlainNode.create(namespace="shop", name="b")
        _ = await UniEdge.create(source_id=a.pk, target_id=b.pk, edge_type="rel")

        rows = await GraphTraversal(PlainNode, UniEdge).descendants(a.pk)

        assert [(row.id, row.name) for row in rows] == [(b.pk, "b")]

    async def test_default_node_key_unchanged_on_uuid_model(self) -> None:
        a = await UuidModel.create(name="a")
        b = await UuidModel.create(name="b")
        _ = await UniEdge.create(source_id=a.pk, target_id=b.pk, edge_type="rel")

        rows = await GraphTraversal(UuidModel, UniEdge).descendants(a.pk)

        assert [(row.id, row.name) for row in rows] == [(b.pk, "b")]

    @pytest.mark.parametrize("bad_key", ["missing", "edge_model"])
    def test_unknown_node_key_raises(self, bad_key: str) -> None:
        with pytest.raises(GraphTraversalError, match="Unknown node key field"):
            GraphTraversal(UniNode, UniEdge, node_key=bad_key)

    def test_relation_node_key_raises(self) -> None:
        # ``node`` is a relation field; only its backing ``node_id`` column is
        # in fields_db_projection, so the validator must reject the name.
        with pytest.raises(GraphTraversalError, match="Unknown node key field"):
            GraphTraversal(FkToNode, UniEdge, node_key="node")


# ---------------------------------------------------------------------------
# node_key — pathfinding and result shapes
# ---------------------------------------------------------------------------


class TestNodeKeyPathfinding:
    """shortest_path / all_paths / find_cycles accept ``node_key="uid"``."""

    async def test_shortest_path_returns_uuid_path_nodes(self) -> None:
        a, b, c = await _seed_uid_chain()

        path = await shortest_path(
            UniNode,
            UniEdge,
            from_id=a.uid,
            to_id=c.uid,
            max_hops=3,
            node_key="uid",
        )

        assert path == [
            {"id": a.uid, "name": "a"},
            {"id": b.uid, "name": "b"},
            {"id": c.uid, "name": "c"},
        ]
        assert all(isinstance(node["id"], UUID) for node in path)

    async def test_all_paths_returns_uuid_path_nodes(self) -> None:
        a, b, c = await _seed_uid_chain()
        _ = await UniEdge.create(source_id=a.uid, target_id=c.uid, edge_type="rel")

        paths = await all_paths(
            UniNode,
            UniEdge,
            from_id=a.uid,
            to_id=c.uid,
            max_hops=3,
            node_key="uid",
        )

        assert [[node["id"] for node in path] for path in paths] == [
            [a.uid, c.uid],
            [a.uid, b.uid, c.uid],
        ]

    async def test_find_cycles_returns_uuid_ids(self) -> None:
        a, b, c = await _seed_uid_chain()
        _ = await UniEdge.create(source_id=c.uid, target_id=a.uid, edge_type="rel")

        cycles = await find_cycles(UniNode, UniEdge, max_depth=5, node_key="uid")

        assert len(cycles) == 1
        cycle = cycles[0]
        assert len(cycle) == 3
        assert {node["id"] for node in cycle} == {a.uid, b.uid, c.uid}
        assert all(isinstance(node["id"], UUID) for node in cycle)
        assert {node["name"] for node in cycle} == {"a", "b", "c"}

    async def test_default_node_key_raises_without_uid(self) -> None:
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            await shortest_path(UniNode, UniEdge, from_id=1, to_id=2)
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            await all_paths(UniNode, UniEdge, from_id=1, to_id=2)
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            await find_cycles(UniNode, UniEdge)

    async def test_default_node_key_unchanged_on_plain_uuid_node(self) -> None:
        a = await PlainNode.create(namespace="shop", name="a")
        b = await PlainNode.create(namespace="shop", name="b")
        _ = await UniEdge.create(source_id=a.pk, target_id=b.pk, edge_type="rel")

        path = await shortest_path(PlainNode, UniEdge, from_id=a.pk, to_id=b.pk)

        assert path == [
            {"id": a.pk, "name": "a"},
            {"id": b.pk, "name": "b"},
        ]


class TestPathShapes:
    """PathNode / PathRow typing accepts UUID keys."""

    def test_path_node_shape(self) -> None:
        assert set(PathNode.__annotations__) == {"id", "name"}
        assert UUID in get_args(PathNode.__annotations__["id"])

    def test_path_row_shape(self) -> None:
        assert set(PathRow.__annotations__) == {
            "path_ids",
            "path_names",
            "hops",
        }
        path_ids = PathRow.__annotations__["path_ids"]
        assert UUID in get_args(get_args(path_ids)[0])


# ---------------------------------------------------------------------------
# node_key — GraphVectorSearch
# ---------------------------------------------------------------------------


class TestGraphVectorSearchNodeKey:
    """GraphVectorSearch joins on ``node_key`` and reads the seed key."""

    async def test_search_with_uid_node_key_returns_hits(self) -> None:
        seed = await UniNode.create(
            namespace="default",
            is_root=True,
            name="seed",
            embedding=[1.0, 0.0, 0.0],
        )
        near = await UniNode.create(
            namespace="default",
            is_root=True,
            name="near",
            embedding=[0.9, 0.1, 0.0],
        )
        far = await UniNode.create(
            namespace="default",
            is_root=True,
            name="far",
            embedding=[0.0, 1.0, 0.0],
        )
        _ = await UniEdge.create(
            source_id=seed.uid, target_id=near.uid, edge_type="rel"
        )
        _ = await UniEdge.create(source_id=seed.uid, target_id=far.uid, edge_type="rel")

        hits = await GraphVectorSearch(
            node_model=UniNode,
            edge_model=UniEdge,
            query_vector=[1.0, 0.0, 0.0],
            seed_id=seed.uid,
            node_key="uid",
            distance_metric="cosine",
        ).search()

        assert [hit.node.name for hit in hits] == ["seed", "near", "far"]
        assert all(isinstance(hit, GraphVectorHit) for hit in hits)
        assert all(isinstance(hit.node, UniNode) for hit in hits)
        assert hits[0].hops == 0

    def test_search_without_node_key_raises(self) -> None:
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            GraphVectorSearch(
                node_model=UniNode,
                edge_model=UniEdge,
                query_vector=[1.0, 0.0, 0.0],
                seed_id=1,
            )


# ---------------------------------------------------------------------------
# node_key — Graph facade forwarding
# ---------------------------------------------------------------------------


class TestGraphFacadeUidKey:
    """Graph forwards ``node_key`` to every delegate and reads key values."""

    def test_default_node_key_raises_on_uid_model(self) -> None:
        with pytest.raises(GraphTraversalError, match="not a UUID field"):
            Graph(UniNode, UniEdge)

    async def test_link_and_unlink_use_uid_values(self) -> None:
        a = await UniNode.create(namespace="shop", is_root=True, name="a")
        b = await UniNode.create(namespace="shop", is_root=True, name="b")
        graph = Graph(UniNode, UniEdge, namespace="shop", node_key="uid")

        edge = await graph.link(a, b, edge_type="cites")

        assert isinstance(edge.source_id, UUID)
        assert edge.source_id == a.uid
        assert edge.target_id == b.uid
        assert edge.source_id != a.pk
        assert await graph.unlink(a, b, edge_type="cites") == 1
        assert await UniEdge.all().count() == 0

    async def test_neighbours_reads_seed_uid_and_hydrates(self) -> None:
        a, b, _ = await _seed_uid_chain()
        graph = Graph(UniNode, UniEdge, namespace="shop", node_key="uid")

        outgoing = await graph.neighbours(a, direction="outgoing")
        assert [node.uid for node in outgoing] == [b.uid]
        assert all(isinstance(node, UniNode) for node in outgoing)

        both = await graph.neighbours(b, direction="both")
        assert sorted(node.name for node in both) == ["a", "c"]

    async def test_shortest_path_and_find_cycles_use_uid(self) -> None:
        a, b, c = await _seed_uid_chain()
        graph = Graph(UniNode, UniEdge, namespace="shop", node_key="uid")

        path = await graph.shortest_path(a, c, max_depth=3)
        assert [node.uid for node in path] == [a.uid, b.uid, c.uid]
        assert all(isinstance(node, UniNode) for node in path)
        assert await graph.find_cycles() == []

        _ = await graph.link(c, a, edge_type="rel")
        cycles = await graph.find_cycles()
        assert len(cycles) == 1
        assert {node.uid for node in cycles[0]} == {a.uid, b.uid, c.uid}

    async def test_search_reads_seed_uid(self) -> None:
        seed = await UniNode.create(
            namespace="shop",
            is_root=True,
            name="seed",
            embedding=[1.0, 0.0, 0.0],
        )
        near = await UniNode.create(
            namespace="shop",
            is_root=True,
            name="near",
            embedding=[0.9, 0.1, 0.0],
        )
        graph = Graph(UniNode, UniEdge, namespace="shop", node_key="uid")
        _ = await graph.link(seed, near, edge_type="rel")

        hits = await graph.search([1.0, 0.0, 0.0], seed=seed, metric="cosine")

        assert [hit.node.name for hit in hits] == ["seed", "near"]
        assert all(isinstance(hit.node, UniNode) for hit in hits)


# ---------------------------------------------------------------------------
# Mixed-endpoint edge models
# ---------------------------------------------------------------------------


class TestMixedEndpointEdge:
    """One UUID + one integer endpoint stays pk-agnostic (non-UUID)."""

    def test_has_uuid_endpoints_is_false_for_mixed_model(self) -> None:
        assert has_uuid_endpoints(MixedEdge) is False
        assert has_uuid_endpoints(UniEdge) is True

    def test_node_key_validator_uses_pk_default(self) -> None:
        assert node_key_column(UniNode, edge_model=MixedEdge) == ("id", '"id"')
        assert node_key_column(MixedNode, edge_model=MixedEdge) == ("id", '"id"')

    def test_builders_accept_default_key_for_mixed_edges(self) -> None:
        GraphTraversal(UniNode, MixedEdge)
        GraphTraversal(MixedNode, MixedEdge)
        Graph(UniNode, MixedEdge)

    async def test_endpoint_resolution_and_connect_use_pk(self) -> None:
        mixed = await MixedNode.create(namespace="mix", depth=0, is_root=True)
        plain = await PlainNode.create(namespace="mix", name="plain")
        uni = await UniNode.create(namespace="mix", is_root=True, name="uni")

        assert _resolve_endpoint(mixed, MixedEdge) == ("pk", mixed.pk)
        assert _resolve_endpoint(plain, MixedEdge) == ("pk", plain.pk)
        # Even a model declaring ``uid`` keeps the pk contract for mixed edges.
        assert _resolve_endpoint(uni, MixedEdge) == ("pk", uni.pk)

        edge = await mixed.connect(plain)
        stored = await MixedEdge.get(pk=edge.pk)
        assert stored.source_id == mixed.pk
        assert isinstance(stored.source_id, int)
        assert stored.target_id == plain.pk
        assert isinstance(stored.target_id, UUID)
        assert await mixed.disconnect(plain) == 1
        assert await MixedEdge.all().count() == 0

        _ = await mixed.connect(plain)
        assert await mixed.delete_edges() == 1
        assert await MixedEdge.all().count() == 0

    async def test_neighbours_out_filter_uses_pk_without_uuid_error(self) -> None:
        mixed = await MixedNode.create(namespace="mix", depth=0, is_root=True)
        plain = await PlainNode.create(namespace="mix", name="plain")

        # Empty-edge path exercises every direction branch with pk values.
        # ``both``/``out`` on the mixed node must only filter ``source_id``
        # (the BigInt column) and never bind the integer pk to the UUID
        # target column; ``in`` must skip the target filter entirely.
        assert await mixed.neighbours(direction="out") == []
        assert await mixed.neighbours(direction="in") == []
        assert await mixed.neighbours(direction="both") == []
        assert await plain.neighbours(direction="in") == []
        assert await plain.neighbours(direction="both") == []


# ---------------------------------------------------------------------------
# PolymorphicRefMixin — exports, labels, resolution
# ---------------------------------------------------------------------------


class TestPolymorphicExports:
    """Mixin and helpers live in models; the error lives at the root."""

    def test_models_package_exports(self) -> None:
        models_pkg = importlib.import_module("tortoise_extended.models")
        assert models_pkg.PolymorphicRefMixin is PolymorphicRefMixin
        assert models_pkg.ref_label is ref_label
        assert models_pkg.resolve_ref_model is resolve_ref_model
        for name in ("PolymorphicRefMixin", "ref_label", "resolve_ref_model"):
            assert name in models_pkg.__all__

    def test_root_exports_error_not_model_primitives(self) -> None:
        assert tortoise_extended.PolymorphicRefError is PolymorphicRefError
        assert "PolymorphicRefError" in tortoise_extended.__all__
        for name in (
            "PolymorphicRefMixin",
            "ref_label",
            "resolve_ref_model",
        ):
            assert not hasattr(tortoise_extended, name)
            assert name not in tortoise_extended.__all__


class TestPolymorphicLabels:
    """ref_label / resolve_ref_model round-trip and reject bad labels."""

    def test_ref_label_formats_app_and_class(self) -> None:
        assert ref_label(UniModel) == "models.UniModel"
        assert ref_label(PlainNode) == "models.PlainNode"
        assert ref_label(UniNode) == "models.UniNode"

    def test_resolve_ref_model_round_trips(self) -> None:
        assert resolve_ref_model(ref_label(UniModel)) is UniModel
        assert resolve_ref_model(ref_label(PlainNode)) is PlainNode
        assert resolve_ref_model(ref_label(UniNode)) is UniNode

    def test_unregistered_model_has_no_app_label(self) -> None:
        class Unregistered(Model):
            label = CharField(max_length=32)

            class Meta:
                table = "cross_unregistered_probe"

        with pytest.raises(PolymorphicRefError, match="app is unset"):
            ref_label(Unregistered)

    @pytest.mark.parametrize(
        "label",
        ["", "NoDot", ".Model", "app.", "a.b.c"],
    )
    def test_malformed_label_raises(self, label: str) -> None:
        with pytest.raises(PolymorphicRefError, match="Invalid polymorphic ref label"):
            resolve_ref_model(label)

    @pytest.mark.parametrize("label", ["missing.Model", "models.Nope"])
    def test_unknown_label_raises(self, label: str) -> None:
        with pytest.raises(PolymorphicRefError, match="Unknown"):
            resolve_ref_model(label)

    def test_resolve_requires_initialized_tortoise(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Tortoise 1.1 exposes ``apps`` as a classproperty resolving from the
        # active TortoiseContext (assignment to Tortoise.apps is refused), so
        # clearing the context lookup is how ``Tortoise.apps`` becomes None.
        monkeypatch.setattr(Tortoise, "_get_context", classmethod(lambda cls: None))
        assert Tortoise.apps is None
        with pytest.raises(PolymorphicRefError, match="not initialized"):
            resolve_ref_model("models.UniModel")


class TestPolymorphicRefRoundTrip:
    """set_ref / get_ref against UnifiedIdModel, Node and UnifiedNode targets."""

    def test_ref_columns_are_nullable_text_and_uuid(self) -> None:
        fields_map = RefDoc._meta.fields_map
        assert fields_map["ref_type"].null is True
        assert fields_map["ref_uid"].null is True
        assert isinstance(fields_map["ref_uid"], fields.UUIDField)
        assert type(fields_map["ref_uid"]) is fields.UUIDField

    async def test_polymorphic_columns_in_postgres(self) -> None:
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            "SELECT column_name, data_type FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = $1 "
            "AND column_name IN ('ref_type', 'ref_uid') ORDER BY column_name",
            ["cross_ref_docs"],
        )
        assert [(row["column_name"], row["data_type"]) for row in rows] == [
            ("ref_type", "text"),
            ("ref_uid", "uuid"),
        ]

    async def test_set_ref_to_unified_model_stores_uid(self) -> None:
        target = await UniModel.create(title="t")
        doc = RefDoc(action="update")
        doc.set_ref(target)

        assert doc.ref_type == "models.UniModel"
        assert doc.ref_uid == target.uid

        await doc.save()
        stored = await RefDoc.get(pk=doc.pk)
        assert stored.ref_type == "models.UniModel"
        assert stored.ref_uid == target.uid
        got = await stored.get_ref()
        assert isinstance(got, UniModel)
        assert got.pk == target.pk
        assert got.uid == target.uid

    async def test_set_ref_to_node_stores_uuid7_pk(self) -> None:
        target = await PlainNode.create(namespace="default", name="node")
        doc = RefDoc(action="update")
        doc.set_ref(target)

        assert doc.ref_type == "models.PlainNode"
        assert doc.ref_uid == target.pk
        assert isinstance(doc.ref_uid, UUID)

        await doc.save()
        stored = await RefDoc.get(pk=doc.pk)
        got = await stored.get_ref()
        assert isinstance(got, PlainNode)
        assert got.pk == target.pk

    async def test_set_ref_to_unified_node_stores_uid(self) -> None:
        target = await UniNode.create(namespace="default", is_root=True, name="unified")
        doc = RefDoc(action="update")
        doc.set_ref(target)

        assert doc.ref_type == "models.UniNode"
        assert doc.ref_uid == target.uid
        assert doc.ref_uid != target.pk

        await doc.save()
        stored = await RefDoc.get(pk=doc.pk)
        got = await stored.get_ref()
        assert isinstance(got, UniNode)
        assert got.pk == target.pk

    async def test_set_ref_none_clears_both_columns(self) -> None:
        target = await UniModel.create(title="t")
        doc = RefDoc(action="update")
        doc.set_ref(target)
        await doc.save()

        stored = await RefDoc.get(pk=doc.pk)
        stored.set_ref(None)
        assert stored.ref_type is None
        assert stored.ref_uid is None
        await stored.save()

        reloaded = await RefDoc.get(pk=doc.pk)
        assert reloaded.ref_type is None
        assert reloaded.ref_uid is None
        assert await reloaded.get_ref() is None

    async def test_get_ref_none_when_unset_or_partially_null(self) -> None:
        doc = await RefDoc.create(action="update")
        assert await doc.get_ref() is None

        doc.ref_type = "models.UniModel"
        assert await doc.get_ref() is None

        doc.ref_type = None
        doc.ref_uid = uuid4()
        assert await doc.get_ref() is None

    async def test_get_ref_none_when_target_deleted(self) -> None:
        target = await UniModel.create(title="gone")
        doc = RefDoc(action="update")
        doc.set_ref(target)
        await doc.save()

        await target.delete()

        assert await doc.get_ref() is None

    async def test_set_ref_rejects_unpersisted_targets(self) -> None:
        doc = RefDoc(action="update")
        unsaved_node = PlainNode(namespace="default", name="unsaved")
        unsaved_unified_node = UniNode(
            namespace="default", is_root=True, name="unsaved"
        )
        unsaved_model = UniModel(title="unsaved")

        assert unsaved_node.pk is not None
        assert unsaved_unified_node.pk is None
        assert unsaved_node._saved_in_db is not True
        assert unsaved_unified_node._saved_in_db is not True
        assert unsaved_model._saved_in_db is not True

        for target in (unsaved_node, unsaved_unified_node, unsaved_model):
            with pytest.raises(PolymorphicRefError, match="unsaved"):
                doc.set_ref(target)

    async def test_set_ref_rejects_bigint_pk_target(self) -> None:
        big = await BigTarget.create(label="big")
        doc = RefDoc(action="update")

        with pytest.raises(PolymorphicRefError, match="requires a UUID identifier"):
            doc.set_ref(big)

        assert doc.ref_type is None
        assert doc.ref_uid is None


# ---------------------------------------------------------------------------
# NodeMixin edge helpers — UUID endpoint rule
# ---------------------------------------------------------------------------


class TestNodeMixinUuidEndpoints:
    """Edge helpers resolve uid / UUID pk for UUID-endpoint edge models."""

    async def test_uinode_helpers_store_and_filter_uid(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")

        edge = await a.connect(b, edge_type="cites")
        assert edge.source_id == a.uid
        assert edge.target_id == b.uid
        assert edge.source_id != a.pk

        peers = await a.neighbours()
        assert [node.uid for node in peers] == [b.uid]
        assert all(isinstance(node, UniNode) for node in peers)

        assert await a.disconnect(b) == 1
        assert await a.neighbours() == []

    async def test_uinode_delete_edges_uses_uid(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")
        _ = await a.connect(b, edge_type="cites")
        _ = await b.connect(a, edge_type="mentions")

        assert await a.delete_edges() == 2
        assert await UniEdge.all().count() == 0

    async def test_uid_connect_self_link_and_namespace_rules_unchanged(self) -> None:
        a = await UniNode.create(namespace="shop", is_root=True, name="a")
        b = await UniNode.create(namespace="office", is_root=True, name="b")

        with pytest.raises(GraphError, match="to itself"):
            await a.connect(a)
        with pytest.raises(GraphError, match="across namespaces"):
            await a.connect(b)

        assert await UniEdge.all().count() == 0

    async def test_stacked_soft_delete_node_uses_uuid_pk(self) -> None:
        a = await StackedSoftNode.create(
            namespace="default", depth=0, is_root=True, name="a"
        )
        b = await StackedSoftNode.create(
            namespace="default", depth=0, is_root=True, name="b"
        )
        assert isinstance(a.pk, UUID)

        edge = await a.connect(b, edge_type="rel")
        assert edge.source_id == a.pk
        assert edge.target_id == b.pk
        assert [node.pk for node in await a.neighbours()] == [b.pk]
        assert await a.disconnect(b) == 1

        _ = await a.connect(b, edge_type="rel")
        assert await a.delete_edges() == 1
        assert await UniEdge.all().count() == 0

    @pytest.mark.parametrize(
        "helper", ["connect", "disconnect", "neighbours", "delete_edges"]
    )
    async def test_bigint_node_against_uuid_endpoints_raises(self, helper: str) -> None:
        a = await BigNode.create(namespace="default", depth=0, is_root=True)
        b = await BigNode.create(namespace="default", depth=0, is_root=True)
        calls = {
            "connect": lambda: a.connect(b, edge_type="rel"),
            "disconnect": lambda: a.disconnect(b),
            "neighbours": lambda: a.neighbours(),
            "delete_edges": lambda: a.delete_edges(),
        }

        with pytest.raises(GraphError, match="UUID"):
            await calls[helper]()

    @pytest.mark.parametrize(
        "helper", ["connect", "disconnect", "neighbours", "delete_edges"]
    )
    async def test_bare_soft_delete_node_against_uuid_endpoints_raises(
        self, helper: str
    ) -> None:
        a = await BareSoft.create(namespace="default", depth=0, is_root=True)
        b = await BareSoft.create(namespace="default", depth=0, is_root=True)
        assert isinstance(a.pk, int)
        calls = {
            "connect": lambda: a.connect(b, edge_type="rel"),
            "disconnect": lambda: a.disconnect(b),
            "neighbours": lambda: a.neighbours(),
            "delete_edges": lambda: a.delete_edges(),
        }

        with pytest.raises(GraphError, match="UUID"):
            await calls[helper]()

    @pytest.mark.parametrize(
        "helper", ["connect", "disconnect", "neighbours", "delete_edges"]
    )
    async def test_unpersisted_uuid7_node_rejected_by_helpers(
        self, helper: str
    ) -> None:
        saved = await PlainNode.create(namespace="default", name="saved")
        unsaved = PlainNode(namespace="default", name="unsaved")
        assert unsaved.pk is not None
        assert unsaved._saved_in_db is not True
        calls = {
            "connect": lambda: unsaved.connect(saved, edge_type="rel"),
            "disconnect": lambda: unsaved.disconnect(saved),
            "neighbours": lambda: unsaved.neighbours(),
            "delete_edges": lambda: unsaved.delete_edges(),
        }

        with pytest.raises(GraphError, match="unpersisted"):
            await calls[helper]()

    async def test_graph_require_node_rejects_unpersisted_uuid7_node(self) -> None:
        saved = await PlainNode.create(namespace="default", name="saved")
        unsaved = PlainNode(namespace="default", name="unsaved")
        graph = Graph(PlainNode, UniEdge)

        with pytest.raises(GraphError, match="unpersisted"):
            await graph.link(unsaved, saved, edge_type="rel")

    async def test_graph_require_node_rejects_unpersisted_uinode(self) -> None:
        saved = await UniNode.create(namespace="default", is_root=True, name="saved")
        unsaved = UniNode(namespace="default", is_root=True, name="unsaved")
        graph = Graph(UniNode, UniEdge, node_key="uid")

        with pytest.raises(GraphError, match="unpersisted"):
            await graph.link(unsaved, saved, edge_type="rel")


# ---------------------------------------------------------------------------
# Edge / NodeMixin cleanup helpers and orphan policy
# ---------------------------------------------------------------------------


class TestEdgeCleanupHelpers:
    """Edge.for_node / Edge.delete_for_node query and remove edges."""

    async def test_for_node_returns_queryset_for_either_endpoint(self) -> None:
        a = await PlainNode.create(namespace="default", name="a")
        b = await PlainNode.create(namespace="default", name="b")
        c = await PlainNode.create(namespace="default", name="c")
        out = await UniEdge.create(
            source_id=a.pk, target_id=b.pk, edge_type="cites", namespace="default"
        )
        incoming = await UniEdge.create(
            source_id=c.pk, target_id=a.pk, edge_type="mentions", namespace="other"
        )
        _ = await UniEdge.create(
            source_id=b.pk, target_id=c.pk, edge_type="cites", namespace="default"
        )

        queryset = UniEdge.for_node(a.pk)

        assert isinstance(queryset, QuerySet)
        assert {edge.pk for edge in await queryset} == {out.pk, incoming.pk}

    async def test_for_node_applies_optional_filters_only_when_given(self) -> None:
        a = await PlainNode.create(namespace="default", name="a")
        b = await PlainNode.create(namespace="default", name="b")
        c = await PlainNode.create(namespace="default", name="c")
        default_edge = await UniEdge.create(
            source_id=a.pk, target_id=b.pk, edge_type="cites", namespace="default"
        )
        other_edge = await UniEdge.create(
            source_id=c.pk, target_id=a.pk, edge_type="mentions", namespace="other"
        )
        _ = await UniEdge.create(
            source_id=b.pk, target_id=c.pk, edge_type="cites", namespace="default"
        )

        assert {edge.pk for edge in await UniEdge.for_node(a.pk)} == {
            default_edge.pk,
            other_edge.pk,
        }
        assert [
            edge.pk for edge in await UniEdge.for_node(a.pk, edge_type="cites")
        ] == [default_edge.pk]
        assert [
            edge.pk for edge in await UniEdge.for_node(a.pk, namespace="other")
        ] == [other_edge.pk]
        assert (
            await UniEdge.for_node(a.pk, edge_type="cites", namespace="other").count()
            == 0
        )

    @pytest.mark.parametrize("field_kwarg", ["source_field", "target_field"])
    async def test_cleanup_helpers_reject_unknown_endpoint_field(
        self, field_kwarg: str
    ) -> None:
        kwargs = {field_kwarg: "nope"}

        with pytest.raises(GraphError, match="has no 'nope' field"):
            UniEdge.for_node(uuid4(), **kwargs)
        with pytest.raises(GraphError, match="has no 'nope' field"):
            await UniEdge.delete_for_node(uuid4(), **kwargs)

    async def test_delete_for_node_removes_matching_edges_only(self) -> None:
        a = await PlainNode.create(namespace="default", name="a")
        b = await PlainNode.create(namespace="default", name="b")
        c = await PlainNode.create(namespace="default", name="c")
        keep = await UniEdge.create(
            source_id=b.pk, target_id=c.pk, edge_type="cites", namespace="default"
        )
        _ = await UniEdge.create(
            source_id=a.pk, target_id=b.pk, edge_type="cites", namespace="default"
        )
        _ = await UniEdge.create(
            source_id=c.pk, target_id=a.pk, edge_type="mentions", namespace="default"
        )

        removed = await UniEdge.delete_for_node(a.pk)

        assert removed == 2
        assert [edge.pk for edge in await UniEdge.all()] == [keep.pk]

    async def test_for_node_accepts_custom_endpoint_field_names(self) -> None:
        a, b, c = uuid4(), uuid4(), uuid4()
        matching = await CustomEndpointEdge.create(
            source_id=a, target_id=b, edge_type="rel", src=a, dst=b
        )
        _ = await CustomEndpointEdge.create(
            source_id=a, target_id=b, edge_type="rel", src=b, dst=c
        )

        found = await CustomEndpointEdge.for_node(
            a, source_field="src", target_field="dst"
        )

        assert [edge.pk for edge in found] == [matching.pk]

    async def test_delete_for_node_accepts_custom_endpoint_field_names(self) -> None:
        a, b, c = uuid4(), uuid4(), uuid4()
        matching = await CustomEndpointEdge.create(
            source_id=a, target_id=b, edge_type="rel", src=a, dst=b
        )
        keep = await CustomEndpointEdge.create(
            source_id=a, target_id=b, edge_type="rel", src=b, dst=c
        )

        removed = await CustomEndpointEdge.delete_for_node(
            a, source_field="src", target_field="dst"
        )

        assert removed == 1
        assert await CustomEndpointEdge.filter(pk=matching.pk).exists() is False
        assert await CustomEndpointEdge.filter(pk=keep.pk).exists() is True

    async def test_delete_for_node_respects_optional_filters(self) -> None:
        a = await PlainNode.create(namespace="default", name="a")
        b = await PlainNode.create(namespace="default", name="b")
        c = await PlainNode.create(namespace="default", name="c")
        keep = await UniEdge.create(
            source_id=a.pk, target_id=b.pk, edge_type="cites", namespace="default"
        )
        _ = await UniEdge.create(
            source_id=c.pk, target_id=a.pk, edge_type="mentions", namespace="default"
        )
        other_ns = await UniEdge.create(
            source_id=a.pk, target_id=c.pk, edge_type="cites", namespace="other"
        )

        removed = await UniEdge.delete_for_node(
            a.pk, edge_type="mentions", namespace="default"
        )

        assert removed == 1
        assert {edge.pk for edge in await UniEdge.all()} == {keep.pk, other_ns.pk}


class TestNodeMixinDeleteEdges:
    """NodeMixin.delete_edges defaults, validates and cleans dangling edges."""

    async def test_delete_edges_defaults_to_configured_edge_model(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")
        _ = await a.connect(b, edge_type="cites")
        _ = await b.connect(a, edge_type="mentions")

        assert await a.delete_edges() == 2
        assert await UniEdge.all().count() == 0

    async def test_delete_edges_accepts_explicit_edge_model_and_filters(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")
        c = await UniNode.create(namespace="default", is_root=True, name="c")
        _ = await a.connect(b, edge_type="cites")
        _ = await a.connect(c, edge_type="mentions")

        removed = await a.delete_edges(edge_model=UniEdge, edge_type="cites")

        assert removed == 1
        assert await UniEdge.all().count() == 1

    async def test_delete_edges_is_scoped_to_the_node_namespace(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="other", is_root=True, name="b")
        own = await UniEdge.create(
            source_id=a.uid, target_id=b.uid, edge_type="cites", namespace="default"
        )
        foreign = await UniEdge.create(
            source_id=a.uid, target_id=b.uid, edge_type="cites", namespace="other"
        )

        assert await a.delete_edges() == 1
        assert await UniEdge.filter(pk=own.pk).exists() is False
        assert await UniEdge.filter(pk=foreign.pk).exists() is True

    async def test_delete_edges_requires_configured_edge_model(self) -> None:
        node = await LonelyNode.create(namespace="default", depth=0, is_root=True)

        with pytest.raises(GraphError, match="no edge_model configured"):
            await node.delete_edges()

    async def test_delete_edges_rejects_missing_endpoint_field(self) -> None:
        node = await PlainNode.create(namespace="default", name="n")

        with pytest.raises(GraphError, match="missing the 'source_id' field"):
            await node.delete_edges(edge_model=BadEdge)

    async def test_delete_edges_rejects_missing_edge_type_field(self) -> None:
        node = await PlainNode.create(namespace="default", name="n")

        with pytest.raises(GraphError, match="has no 'edge_type' field"):
            await node.delete_edges(edge_model=NoTypeEdge, edge_type="cites")

    async def test_deleting_node_leaves_edges_intact_by_default(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")
        edge = await a.connect(b, edge_type="cites")

        await a.delete()

        assert await UniEdge.filter(pk=edge.pk).exists()

    async def test_delete_edges_after_delete_cleans_uid_endpoint_edges(self) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")
        _ = await a.connect(b, edge_type="cites")
        await a.delete()

        assert await a.delete_edges() == 1
        assert await UniEdge.all().count() == 0

    async def test_delete_for_node_after_delete_cleans_uid_endpoint_edges(
        self,
    ) -> None:
        a = await UniNode.create(namespace="default", is_root=True, name="a")
        b = await UniNode.create(namespace="default", is_root=True, name="b")
        _ = await a.connect(b, edge_type="cites")
        await a.delete()

        assert await UniEdge.delete_for_node(a.uid) == 1
        assert await UniEdge.all().count() == 0


# ---------------------------------------------------------------------------
# Cross-domain FK matrix
# ---------------------------------------------------------------------------


class TestCrossDomainForeignKeyMatrix:
    """Ordinary Tortoise FKs across the extended bases (no regression)."""

    async def test_model_to_node_fk(self) -> None:
        node = await PlainNode.create(namespace="default", name="n")
        row = await FkToNode.create(node=node)

        stored = await FkToNode.get(pk=row.pk)
        assert stored.node_id == node.pk
        assert isinstance(stored.node_id, UUID)

        rows = await FkToNode.filter(pk=row.pk).prefetch_related("node")
        assert rows[0].node.pk == node.pk

    async def test_node_to_model_fk(self) -> None:
        target = await UniModel.create(title="t")
        node = await FkToModel.create(namespace="default", name="n", target=target)

        stored = await FkToModel.get(pk=node.pk)
        assert stored.target_id == target.pk
        assert isinstance(stored.target_id, int)

        rows = await FkToModel.filter(pk=node.pk).prefetch_related("target")
        assert rows[0].target.pk == target.pk

    async def test_model_fk_to_uid(self) -> None:
        target = await UniModel.create(title="t")
        row = await FkToUidOnModel.create(target=target)

        assert isinstance(
            FkToUidOnModel._meta.fields_map["target_id"], fields.UUIDField
        )
        stored = await FkToUidOnModel.get(pk=row.pk)
        assert stored.target_id == target.uid
        assert isinstance(stored.target_id, UUID)

        rows = await FkToUidOnModel.filter(pk=row.pk).prefetch_related("target")
        assert rows[0].target.uid == target.uid

    async def test_unified_model_fk_to_uid(self) -> None:
        target = await UniNode.create(namespace="default", is_root=True, name="unified")
        row = await FkToUidOnUnified.create(target=target)

        stored = await FkToUidOnUnified.get(pk=row.pk)
        assert stored.target_id == target.uid
        assert isinstance(stored.target_id, UUID)

        rows = await FkToUidOnUnified.filter(pk=row.pk).prefetch_related("target")
        assert rows[0].target.pk == target.pk

    async def test_node_fk_to_uid(self) -> None:
        target = await UniModel.create(title="t")
        node = await FkToUidOnNode.create(namespace="default", name="n", target=target)

        assert isinstance(FkToUidOnNode._meta.fields_map["target_id"], fields.UUIDField)
        stored = await FkToUidOnNode.get(pk=node.pk)
        assert stored.target_id == target.uid
        assert isinstance(stored.target_id, UUID)

        rows = await FkToUidOnNode.filter(pk=node.pk).prefetch_related("target")
        assert rows[0].target.uid == target.uid
