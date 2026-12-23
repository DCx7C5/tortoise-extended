"""Shared edge-endpoint predicates for the cross-relations layer.

The graph helpers decide two things from the same edge-model surface: whether
a node's endpoint identifiers are UUIDs (``NodeMixin`` edge sugar, D1) and
whether the traversal join key must also be a UUID field (``node_key``, D2).
Both call sites therefore share one predicate.

Imports only ``tortoise.fields`` (plus a ``TYPE_CHECKING`` ``Model``), so the
module stays cycle-free like :mod:`tortoise_extended._quote` and can be
imported from both ``models/node.py`` and ``expressions/_node_key.py``.
"""

from typing import TYPE_CHECKING

from tortoise.fields import UUIDField, Field

if TYPE_CHECKING:
    from tortoise.models import Model


def is_uuid_field(field: Field[object] | None) -> bool:
    """Return True when *field* derives from ``tortoise.fields.UUIDField``.

    Subclasses such as ``tortoise_extended.fields.UUID4Field`` /
    ``UUID7Field`` are included. ``None`` — the placeholder a duck-typed test
    double puts in ``fields_map`` — is not a UUID field.

    :param field: A Tortoise field instance (or ``None`` from a model double).
    :returns: Whether the field is a UUID field.
    """
    return isinstance(field, UUIDField)


def has_uuid_endpoints(
    edge_model: type[Model],
    source_field: str = "source_id",
    target_field: str = "target_id",
) -> bool:
    """Return True when **both** configured endpoint fields are UUID fields.

    Both endpoints must be present in the edge model's ``fields_map`` and
    derive from :class:`tortoise.fields.UUIDField`. A mixed-endpoint model —
    one UUID endpoint and one integer endpoint — is non-UUID, matching the
    pk-type-agnostic contract of integer/duck-typed edge models.

    :param edge_model: The Tortoise ORM model for graph edges.
    :param source_field: Edge field holding the source node identifier.
    :param target_field: Edge field holding the target node identifier.
    :returns: Whether both endpoint fields are UUID fields.
    """
    fields_map = edge_model._meta.fields_map
    return is_uuid_field(fields_map.get(source_field)) and is_uuid_field(
        fields_map.get(target_field)
    )
