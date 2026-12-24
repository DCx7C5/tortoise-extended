"""Shared test models and helpers for score-diffusion tests.

Used by :mod:`tests.test_diffusion` (pure validation) and
:mod:`tests.test_diffusion_live` (live PostgreSQL recurrence/scope behaviour).
"""

import uuid
from uuid import UUID

from tortoise import fields
from tortoise.models import Model

# ---------------------------------------------------------------------------
# Test models
# ---------------------------------------------------------------------------


class DiffNode(Model):
    """UUID-keyed node with no soft-delete, weight or namespace columns."""

    id = fields.UUIDField(primary_key=True)

    class Meta:
        table = "diffuse_nodes"


class DiffEdge(Model):
    """Unweighted directed edge."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()

    class Meta:
        table = "diffuse_edges"


class WeightEdge(Model):
    """Directed edge declaring a ``weight`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    weight = fields.FloatField(default=1.0)

    class Meta:
        table = "diffuse_weight_edges"


class SoftNode(Model):
    """Node carrying the ordinary ``deleted_at`` soft-delete column."""

    id = fields.UUIDField(primary_key=True)
    deleted_at = fields.DatetimeField(null=True)

    class Meta:
        table = "diffuse_soft_nodes"


class SoftEdge(Model):
    """Edge carrying the ordinary ``deleted_at`` soft-delete column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    deleted_at = fields.DatetimeField(null=True)

    class Meta:
        table = "diffuse_soft_edges"


class RenamedSoftNode(Model):
    """Node whose ``removed_at`` field maps onto the ``deleted_at`` column."""

    id = fields.UUIDField(primary_key=True)
    removed_at = fields.DatetimeField(source_field="deleted_at", null=True)

    class Meta:
        table = "diffuse_renamed_soft_nodes"


class RenamedSoftEdge(Model):
    """Edge whose ``removed_at`` field maps onto the ``deleted_at`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    removed_at = fields.DatetimeField(source_field="deleted_at", null=True)

    class Meta:
        table = "diffuse_renamed_soft_edges"


class NsNode(Model):
    """Node projecting a ``namespace`` column."""

    id = fields.UUIDField(primary_key=True)
    namespace = fields.CharField(max_length=50, default="default")

    class Meta:
        table = "diffuse_ns_nodes"


class NsEdge(Model):
    """Edge projecting a ``namespace`` column."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()
    target_id = fields.UUIDField()
    namespace = fields.CharField(max_length=50, default="default")

    class Meta:
        table = "diffuse_ns_edges"


class NoSourceEdge(Model):
    """Edge model lacking the required ``source_id`` endpoint field."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    target_id = fields.UUIDField()

    class Meta:
        table = "diffuse_no_source_edges"


class NoTargetEdge(Model):
    """Edge model lacking the required ``target_id`` endpoint field."""

    id = fields.UUIDField(primary_key=True, default=uuid.uuid4)
    source_id = fields.UUIDField()

    class Meta:
        table = "diffuse_no_target_edges"


_TABLES = (
    "diffuse_nodes",
    "diffuse_edges",
    "diffuse_weight_edges",
    "diffuse_soft_nodes",
    "diffuse_soft_edges",
    "diffuse_renamed_soft_nodes",
    "diffuse_renamed_soft_edges",
    "diffuse_ns_nodes",
    "diffuse_ns_edges",
    "diffuse_no_source_edges",
    "diffuse_no_target_edges",
)


def _node_key(n: int) -> UUID:
    """Return the deterministic UUID used for node *n*."""
    return UUID(int=n)
