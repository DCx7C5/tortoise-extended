"""Reusable Tortoise ORM model primitives.

Everything lives under the single import path ``tortoise_extended.models``.
The naming follows two families:

* **Storage models** — the root :class:`~tortoise_extended.models.base.Model`
  carries a ``BigIntField`` primary key; every persistence-oriented base is
  named ``*Model`` and inherits it: :class:`UserModel` (Django-style
  email/password auth, argon2id hashing), :class:`UnifiedIdModel` (BigInt
  ``id`` + UUID7 ``uid``), :class:`SoftDeleteModel` (+
  :class:`SoftDeleteQuerySet`), :class:`SoftDeleteNode` +
  :class:`SoftDeleteNodeQuerySet` (subtree-aware soft delete over the
  adjacency list), :class:`CacheableModel` (model-level Redis caching),
  :class:`HierarchyModel` (ltree materialized paths), :class:`SampleModel`
  (TimescaleDB multi-stream) and :class:`TimeSeriesModel` (time-series base
  subclassing ``SampleModel``).
* **Graph classes** — bare names with no ``Model`` suffix: :class:`Node`
  (UUID7 pk, adjacency-list graph node), :class:`Edge` (typed/weighted
  relationships, UUID4 pk) and :class:`UnifiedNode` (BigInt ``id`` + UUID7
  ``uid`` with the adjacency list).  :class:`NodeTree` is a lean slotted
  generic class pairing a node with its nested children, returned by
  ``NodeMixin.to_tree``.

Mixins are plain classes (no Tortoise ``Model`` parent): :class:`NodeMixin`,
:class:`SampleMixin`, :class:`CachedFieldsMixin`, :class:`VersionMixin` and
:class:`PolymorphicRefMixin` (one optional cross-table ``ref_type``/``ref_uid``
reference pair with :func:`ref_label` / :func:`resolve_ref_model` helpers)
add fields and override ``save()``/``delete()``/queryset methods;
:class:`TimestampMixin`, :class:`TimestampEndMixin` and
:class:`TemporalMemoryMixin` add timestamp or bi-temporal validity columns
only; :class:`ProvenanceMixin` adds provenance columns (``source``,
``confidence``, ``extraction_metadata``, typed by :class:`ExtractionMetadata`)
and overrides no methods; :func:`supersede` retires a temporal-memory row by stamping
``valid_to``/``recorded_at``.  A method-overriding mixin must be listed
**before** the identity base — ``class Document(VersionMixin, Model,
TimestampMixin)``, ``class Entity(CachedFieldsMixin, CacheableModel)`` —
while field-only mixins may follow the base.  Never list the root ``Model``
alongside a base that already inherits it.

All primitives are opt-in abstract bases — nothing is forced on any model.

Usage::

    from tortoise_extended.models import Model, TimestampMixin

    class Account(Model, TimestampMixin):
        name = fields.CharField(max_length=64)

        class Meta:
            table = "accounts"
"""

from .base import Model
from .cacheable_model import CacheableModel
from .cached_mixin import CachedFieldsMixin
from .graph_edge import Edge
from .hierarchy_model import HierarchyModel
from .mixins import TimestampEndMixin, TimestampMixin
from .node import Node, NodeMixin, NodeTree
from .polymorphic import (
    PolymorphicRefMixin,
    ref_label,
    resolve_ref_model,
)
from .provenance import ExtractionMetadata, ProvenanceMixin
from .sample import SampleMixin, SampleModel
from .soft_delete import SoftDeleteModel, SoftDeleteQuerySet
from .soft_delete_node import SoftDeleteNode, SoftDeleteNodeQuerySet
from .temporal import TemporalMemoryMixin, supersede
from .time_series import TimeSeriesModel
from .unified import UnifiedIdModel
from .unified_node import UnifiedNode
from .user import UserModel
from .versioned import VersionMixin

__all__ = [
    "CacheableModel",
    "CachedFieldsMixin",
    "Edge",
    "ExtractionMetadata",
    "HierarchyModel",
    "Model",
    "Node",
    "NodeMixin",
    "NodeTree",
    "PolymorphicRefMixin",
    "ProvenanceMixin",
    "SampleMixin",
    "SampleModel",
    "SoftDeleteModel",
    "SoftDeleteNode",
    "SoftDeleteNodeQuerySet",
    "SoftDeleteQuerySet",
    "TemporalMemoryMixin",
    "TimeSeriesModel",
    "TimestampEndMixin",
    "TimestampMixin",
    "UnifiedIdModel",
    "UnifiedNode",
    "UserModel",
    "VersionMixin",
    "ref_label",
    "resolve_ref_model",
    "supersede",
]
