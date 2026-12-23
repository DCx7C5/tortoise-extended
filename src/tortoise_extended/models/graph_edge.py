"""Graph edge base model for typed relationships.

Provides Edge base class for edges between graph nodes with types and weights.
Requires: PostgreSQL + Tortoise ORM

Usage::

    from tortoise import models, fields
    from tortoise_extended.models.graph_edge import Edge

    class Relationship(Edge):
        properties = fields.JSONField(default=dict)

        class Meta:
            table = "relationships"
            # Tortoise does NOT inherit Meta.indexes from the abstract base —
            # redeclare them on every concrete subclass.
            indexes = (
                ("source_id", "edge_type"),
                ("target_id", "edge_type"),
                ("source_id", "target_id", "edge_type"),
            )
"""

from collections.abc import Callable
from typing import TYPE_CHECKING, Self, cast, override
from uuid import UUID, uuid4

from tortoise import fields
from tortoise.expressions import Q

from tortoise_extended.exceptions import GraphError
from tortoise_extended.fields import CharField

from .base import Model

if TYPE_CHECKING:
    from tortoise.backends.base.client import BaseDBAsyncClient
    from tortoise.queryset import QuerySet


class Edge(Model):
    """Base class for graph edges (relationships between nodes), UUID4 pk.

    Features:
    - source_id and target_id for directed edges
    - edge_type for categorization (e.g., "parent_of", "references")
    - weight for weighted edges
    - properties for arbitrary edge metadata
    - namespace for multi-tenancy
    - bidirectional flag for undirected edges

    Endpoint rule (D1):
    ``source_id`` / ``target_id`` are bare ``UUIDField`` columns with no
    foreign key and no ``ON DELETE`` cascade.  An endpoint stores a UUID
    identifier taken from the linked node model:

    * a :class:`~tortoise_extended.models.node.Node` subclass's UUID7 pk;
    * a ``SoftDeleteNode`` subclass **stacked with** :class:`Node` — a bare
      ``SoftDeleteNode`` has a ``BigInt`` pk and is not a UUID endpoint;
    * a :class:`~tortoise_extended.models.unified.UnifiedIdModel` /
      ``UnifiedNode``'s ``uid`` column.

    Mixed-type graphs add a discriminator explicitly (``edge_type`` or
    endpoint-type columns) — the edge table does not record the node type.
    ``NodeMixin`` edge sugar (``connect`` / ``disconnect`` / ``neighbours`` /
    ``delete_edges``) auto-selects ``uid`` when the node model declares it and
    the edge endpoints are UUID-typed, else the UUID pk; traversal,
    pathfinding, ``Graph`` and ``GraphVectorSearch`` do not — they require an
    explicit ``node_key="uid"`` for the same model.  Non-UUID edge models
    (for example integer-keyed duck-typed edge tables) keep the pk-type-agnostic
    ``pk`` contract.

    Orphan policy:
    ``source_id`` / ``target_id`` are bare columns with no ``ON DELETE``
    clause.  Deleting a node does not delete edges that reference it — the
    edges stay in place with a dangling endpoint.  This is deliberate for
    polymorphic graphs where node types may differ, so no automatic cascade
    is performed.  Use :meth:`for_node` / :meth:`between_any` /
    :meth:`outgoing` / :meth:`incoming` to find affected edges, then remove
    them explicitly with :meth:`delete_for_node` (or
    ``NodeMixin.delete_edges()``)::

        affected = await Relationship.for_node(node.pk)
        removed = await Relationship.delete_for_node(node.pk)

    Usage::

        class Relationship(Edge):
            properties = fields.JSONField(default=dict)

            class Meta:
                table = "relationships"
                indexes = (
                    ("source_id", "edge_type"),
                    ("target_id", "edge_type"),
                    ("source_id", "target_id", "edge_type"),
                )

        # Create relationship
        rel = await Relationship.create(
            source_id=node1.pk,
            target_id=node2.pk,
            edge_type="parent_of",
            weight=1.0,
        )
    """

    id = fields.UUIDField(
        primary_key=True,
        default=uuid4,
        description="Unique identifier for the edge",
    )
    source_id = fields.UUIDField(
        description="Source node ID (from)",
        db_index=True,
    )
    target_id = fields.UUIDField(
        description="Target node ID (to)",
        db_index=True,
    )
    edge_type = CharField(
        max_length=50,
        description="Type of relationship (e.g., parent_of, references)",
        db_index=True,
    )
    weight = fields.FloatField(
        default=1.0,
        description="Edge weight for weighted algorithms",
    )
    properties = fields.JSONField(
        default=dict,
        description="Arbitrary metadata for the edge",
    )
    namespace = CharField(
        max_length=100,
        default="default",
        description="Namespace for multi-tenancy",
        db_index=True,
    )
    is_bidirectional = fields.BooleanField(
        default=False,
        description="True if this edge is undirected (bidirectional)",
    )
    created_at = fields.DatetimeField(
        auto_now_add=True,
        description="Creation timestamp",
    )
    updated_at = fields.DatetimeField(
        auto_now=True,
        description="Last update timestamp",
    )

    class Meta:
        table = "graph_edges"
        verbose_name = "Graph Edge"
        verbose_name_plural = "Graph Edges"
        abstract = True
        indexes = (
            ("source_id", "edge_type"),
            ("target_id", "edge_type"),
            ("source_id", "target_id", "edge_type"),
        )

    def __init_subclass__(cls, **kwargs: str | int | float | bool | None) -> None:
        """Guard against silently losing the abstract base indexes.

        Tortoise does not propagate ``Meta.indexes`` from abstract bases to
        concrete subclasses — a subclass that forgets to redeclare them would
        run every edge query without its composite indexes.  Raise at
        class-creation time instead.

        Raise:
            NotImplementedError: When a concrete subclass (or one without an
                explicit ``Meta``) does not declare ``Meta.indexes``.  Opt
                out deliberately with ``Meta.indexes = ()``.
        """
        super().__init_subclass__(**kwargs)
        meta = cls.__dict__.get("Meta")
        if meta is None:
            raise NotImplementedError(
                f"{cls.__name__} must declare a Meta class with table and indexes. "
                "Tortoise does not propagate Meta.indexes from abstract bases; "
                "redeclare the edge indexes ((source_id, edge_type), "
                "(target_id, edge_type), (source_id, target_id, edge_type)) "
                "on every concrete subclass."
            )
        if getattr(meta, "abstract", False):
            return
        if "indexes" not in meta.__dict__:
            raise NotImplementedError(
                f"{cls.__name__}.Meta must redeclare indexes — Tortoise does not "
                "propagate Meta.indexes from abstract bases. Add the edge indexes "
                "((source_id, edge_type), (target_id, edge_type), "
                "(source_id, target_id, edge_type)) or opt out explicitly "
                "with indexes = ()."
            )

    @override
    def __str__(self) -> str:
        return f"{self.source_id} --[{self.edge_type}]--> {self.target_id}"

    @override
    def __repr__(self) -> str:
        return (
            f"<{self.__class__.__name__}("
            f"source={self.source_id}, "
            f"target={self.target_id}, "
            f"type={self.edge_type!r})>"
        )

    @classmethod
    def _require_endpoint_fields(cls, source_field: str, target_field: str) -> None:
        """Validate that both endpoint field names exist on this edge model.

        Raises:
            GraphError: If *source_field* or *target_field* is not declared in
                ``_meta.fields_map``.
        """
        fields_map = cls._meta.fields_map
        for name in (source_field, target_field):
            if name not in fields_map:
                raise GraphError(
                    f"{cls.__name__} has no {name!r} field; pass declared "
                    "endpoint field names as source_field / target_field."
                )

    @classmethod
    def for_node(
        cls,
        node_id: UUID,
        *,
        source_field: str = "source_id",
        target_field: str = "target_id",
        edge_type: str | None = None,
        namespace: str | None = None,
    ) -> QuerySet[Self]:
        """Get edges whose source or target endpoint equals *node_id*.

        Evaluates the D1 endpoint rule: *node_id* is whatever UUID identifier
        the edge columns store — a ``Node`` UUID7 pk, a ``SoftDeleteNode``
        subclass stacked with ``Node``, or a ``UnifiedIdModel`` /
        ``UnifiedNode`` ``uid``.  No foreign key or cascade exists, so this is
        the query half of orphan cleanup::

            edges = await Relationship.for_node(node.pk)

        Args:
            node_id: Endpoint identifier to match against either endpoint.
            source_field: Edge field holding the source endpoint
                (default ``"source_id"``).
            target_field: Edge field holding the target endpoint
                (default ``"target_id"``).
            edge_type: Optional edge-type filter — applied only when given.
            namespace: Optional namespace filter — applied only when given.

        Returns:
            QuerySet of edges where either configured endpoint matches
            *node_id*.

        Raises:
            GraphError: If *source_field* or *target_field* is not declared on
                this edge model.
        """
        cls._require_endpoint_fields(source_field, target_field)
        # ``Q`` types ``join_type`` as a named keyword, so a dynamic mapping
        # splat is rejected statically; cast the constructor to the same
        # ``Callable[..., ...]`` boundary used for ``cls.filter`` below.
        make_q = cast(Callable[..., Q], Q)
        filters = make_q(**{source_field: node_id}) | make_q(**{target_field: node_id})
        if edge_type is not None:
            filters &= Q(edge_type=edge_type)
        if namespace is not None:
            filters &= Q(namespace=namespace)
        return cls.filter(filters)

    @classmethod
    async def delete_for_node(
        cls,
        node_id: UUID,
        *,
        source_field: str = "source_id",
        target_field: str = "target_id",
        edge_type: str | None = None,
        namespace: str | None = None,
        using_db: BaseDBAsyncClient | None = None,
    ) -> int:
        """Delete every edge whose source or target endpoint is *node_id*.

        The explicit cleanup counterpart to the orphan-by-default policy (no
        FK, no ``ON DELETE`` cascade): deleting a node leaves dangling edges,
        so a caller that wants them gone runs this (or
        ``NodeMixin.delete_edges()``) after deleting the node::

            removed = await Relationship.delete_for_node(node.pk)

        Args:
            node_id: Endpoint identifier to match against either endpoint
                (the node's UUID pk, or its ``uid`` per the D1 endpoint rule).
            source_field: Edge field holding the source endpoint
                (default ``"source_id"``).
            target_field: Edge field holding the target endpoint
                (default ``"target_id"``).
            edge_type: Optional edge-type filter — applied only when given.
            namespace: Optional namespace filter — applied only when given.
            using_db: Connection to run the delete on; ``None`` uses the
                default connection.

        Returns:
            Number of edge rows deleted.

        Raises:
            GraphError: If *source_field* or *target_field* is not declared on
                this edge model.
        """
        queryset = cls.for_node(
            node_id,
            source_field=source_field,
            target_field=target_field,
            edge_type=edge_type,
            namespace=namespace,
        )
        deleted = await queryset.using_db(using_db).delete()
        return int(deleted)

    @classmethod
    def between(
        cls,
        source_id: UUID,
        target_id: UUID,
        edge_type: str | None = None,
        namespace: str = "default",
    ) -> QuerySet[Self]:
        """Get edges between two nodes.

        Args:
            source_id: Source node ID
            target_id: Target node ID
            edge_type: Optional edge type filter
            namespace: Namespace filter

        Returns:
            QuerySet of edges matching the criteria
        """
        filters: dict[str, str | UUID] = {
            "source_id": source_id,
            "target_id": target_id,
            "namespace": namespace,
        }
        if edge_type is not None:
            filters["edge_type"] = edge_type
        filter_method = cast(Callable[..., "QuerySet[Self]"], cls.filter)
        return filter_method(**filters)

    @classmethod
    def between_any(
        cls,
        node_id: UUID,
        edge_type: str | None = None,
        namespace: str = "default",
    ) -> QuerySet[Self]:
        """Get edges where node is source OR target (undirected).

        Args:
            node_id: Node ID to search from
            edge_type: Optional edge type filter
            namespace: Namespace filter

        Returns:
            QuerySet of edges involving the node
        """
        q_source = Q(source_id=node_id, namespace=namespace)
        q_target = Q(target_id=node_id, namespace=namespace)
        filters = q_source | q_target
        if edge_type is not None:
            filters &= Q(edge_type=edge_type)
        return cls.filter(filters)

    @classmethod
    def outgoing(
        cls,
        source_id: UUID,
        edge_type: str | None = None,
        namespace: str = "default",
    ) -> QuerySet[Self]:
        """Get outgoing edges from a node.

        Args:
            source_id: Source node ID
            edge_type: Optional edge type filter
            namespace: Namespace filter

        Returns:
            QuerySet of outgoing edges
        """
        filters: dict[str, str | UUID] = {
            "source_id": source_id,
            "namespace": namespace,
        }
        if edge_type is not None:
            filters["edge_type"] = edge_type
        filter_method = cast(Callable[..., "QuerySet[Self]"], cls.filter)
        return filter_method(**filters).order_by("created_at")

    @classmethod
    def incoming(
        cls,
        target_id: UUID,
        edge_type: str | None = None,
        namespace: str = "default",
    ) -> QuerySet[Self]:
        """Get incoming edges to a node.

        Args:
            target_id: Target node ID
            edge_type: Optional edge type filter
            namespace: Namespace filter

        Returns:
            QuerySet of incoming edges
        """
        filters: dict[str, str | UUID] = {
            "target_id": target_id,
            "namespace": namespace,
        }
        if edge_type is not None:
            filters["edge_type"] = edge_type
        filter_method = cast(Callable[..., "QuerySet[Self]"], cls.filter)
        return filter_method(**filters).order_by("created_at")

    @property
    def is_self_loop(self) -> bool:
        """Check if this edge is a self-loop."""
        return self.source_id == self.target_id
