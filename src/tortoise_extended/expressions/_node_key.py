"""Shared ``node_key`` resolution for the graph CTE builders.

``GraphTraversal`` and the pathfinding helpers join edges to nodes on a node
column. Historically that column was hardcoded to ``id``; the cross-relations
layer makes it explicit through a ``node_key`` keyword (defaulting to the
model's primary-key attribute) and validates it here so every builder enforces
the same contract.

Validation is two-part:

* the field name must be a projectable field on the node model
  (``_meta.fields_db_projection``) — relation field names such as ``parent``
  are absent from the projection (only their backing column is present), so
  the membership check rejects them with :class:`GraphTraversalError` listing
  the projectable fields;
* when the edge model is supplied and **both** its configured endpoints are
  UUID fields (see :func:`tortoise_extended._endpoint.has_uuid_endpoints`),
  the resolved node field must also derive from
  ``tortoise.fields.UUIDField`` — otherwise the join compares a UUID column to
  a non-UUID key (for example ``UnifiedNode``'s BigInt ``id`` default), so the
  caller must pass ``node_key="uid"`` (or another UUID field). Integer and
  duck-typed edge models keep the unrestricted pk-attribute default; a model
  double with ``None`` field entries skips the type check.
"""

from tortoise.models import Model

from tortoise_extended._endpoint import has_uuid_endpoints, is_uuid_field
from tortoise_extended._quote import quote_ident
from tortoise_extended.exceptions import GraphTraversalError


def node_key_column(
    node_model: type[Model],
    node_key: str | None = None,
    *,
    edge_model: type[Model] | None = None,
    source_field: str = "source_id",
    target_field: str = "target_id",
) -> tuple[str, str]:
    """Resolve the node join-key field name and its quoted database column.

    :param node_model: The Tortoise ORM model for graph nodes.
    :param node_key: Node field to join on; ``None`` selects the model's
        primary-key attribute (``getattr(_meta, "pk_attr", "id")``, the
        fallback keeping lightweight model doubles that omit ``pk_attr``
        working).
    :param edge_model: Optional edge model; when given and both configured
        endpoints are UUID fields, the resolved node field must be a UUID
        field too.
    :param source_field: Edge field holding the source node identifier.
    :param target_field: Edge field holding the target node identifier.
    :returns: ``(field_name, quoted_column)`` where ``quoted_column`` is
        :func:`tortoise_extended._quote.quote_ident`-wrapped and safe to
        interpolate into SQL.
    :raises GraphTraversalError: If the field is unknown or not projectable,
        or if a UUID-endpoint edge model is paired with a non-UUID node key
        field.
    """
    meta = node_model._meta
    field_name = node_key if node_key is not None else getattr(meta, "pk_attr", "id")
    projection = meta.fields_db_projection
    if field_name not in projection:
        raise GraphTraversalError(
            f"Unknown node key field {field_name!r} on {node_model.__name__}; "
            f"expected one of {', '.join(sorted(projection))}"
        )
    if edge_model is not None and has_uuid_endpoints(
        edge_model, source_field, target_field
    ):
        field = meta.fields_map.get(field_name)
        # ``None`` entries belong to duck-typed model doubles — skip the type
        # check there and keep the unrestricted-key contract.
        if field is not None and not is_uuid_field(field):
            raise GraphTraversalError(
                f"node_key {field_name!r} on {node_model.__name__} is not a "
                f"UUID field, but {edge_model.__name__} has UUID endpoints; "
                "pass node_key='uid' (or another UUID field)."
            )
    return field_name, quote_ident(projection[field_name])
