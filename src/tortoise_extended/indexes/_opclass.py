"""Cross-check pgvector operator classes against model field classes.

``HNSWIndex`` / ``IVFFlatIndex`` accept every pgvector opclass in one
``dist_metric`` value, but each opclass is only defined for one column type:
``vector_*`` on a ``VectorField`` (``vector_type="vector"``, a ``vector``
column), ``halfvec_*`` on a ``VectorField(vector_type="halfvec")`` (a
``halfvec`` column), ``sparsevec_*`` on ``SparseVectorField`` and ``bit_*`` on
``BitVectorField``. A mismatched pair is accepted by the constructor and emits
DDL PostgreSQL rejects at ``CREATE INDEX`` time (or an index that no query
operator uses). This module is the single mapping used by the index
``get_sql`` hooks to check the real model fields participating in an index.

Usage::

    from tortoise_extended.indexes._opclass import validate_opclass_for_fields

    validate_opclass_for_fields(
        model=model,
        field_names=self.fields,
        dist_metric=self.dist_metric,
        valid_metrics=_VALID_HNSW_METRICS,
        index_type="HNSWIndex",
    )
"""

from collections.abc import Sequence

from tortoise.models import Model

from tortoise_extended.exceptions import IndexDefinitionError
from tortoise_extended.fields.bit_vector import BitVectorField
from tortoise_extended.fields.sparse_vector import SparseVectorField
from tortoise_extended.fields.vector import VectorField

_OPCLASS_PREFIXES: dict[str, str] = {
    "vector_": "vector",
    "sparsevec_": "sparsevec",
    "bit_": "bit",
    "halfvec_": "halfvec",
}
"""Metric prefix → pgvector field family.

``VectorField`` covers two families: ``vector`` (``vector_type="vector"``,
the default) and ``halfvec`` (``vector_type="halfvec"``).
"""


def _opclass_family(metric: str) -> str | None:
    """Return the field family an opclass metric belongs to, if any.

    :param metric: A pgvector operator-class name (e.g. ``vector_cosine_ops``).
    :returns: ``"vector"``, ``"halfvec"``, ``"sparsevec"`` or ``"bit"``, or
        ``None`` for an unrecognised prefix.
    """
    for prefix, family in _OPCLASS_PREFIXES.items():
        if metric.startswith(prefix):
            return family
    return None


def _field_family(field_obj: object) -> str | None:
    """Return the pgvector family a model field object can be indexed with.

    :param field_obj: A resolved model field object.
    :returns: ``"vector"`` or ``"halfvec"`` for a ``VectorField`` (from its
        ``vector_type``), ``"sparsevec"`` for ``SparseVectorField``, ``"bit"``
        for ``BitVectorField``, or ``None`` for any other field class.
    """
    if isinstance(field_obj, VectorField):
        return "halfvec" if field_obj.vector_type == "halfvec" else "vector"
    if isinstance(field_obj, SparseVectorField):
        return "sparsevec"
    if isinstance(field_obj, BitVectorField):
        return "bit"
    return None


def validate_opclass_for_fields(
    model: type[Model],
    field_names: Sequence[str],
    dist_metric: str,
    valid_metrics: frozenset[str],
    index_type: str,
) -> None:
    """Raise when a field cannot use the index's operator class.

    Only real model fields are validated: a model without ``_meta.fields_map``
    (raw DDL-only path) or a field name absent from the map is skipped, and
    expression indexes carry no field names in ``fields`` so they are skipped
    by the caller. Each field in a mixed-type index is checked against its own
    field class.

    :param model: The model the index belongs to.
    :param field_names: Names of the model fields participating in the index.
    :param dist_metric: The validated opclass name the index will emit.
    :param valid_metrics: The opclasses the index type accepts; the allowed
        metrics reported for a field are the intersection with its family.
    :param index_type: Index class name used in the error message.
    :raises IndexDefinitionError: When a field's class (or a
        ``VectorField``'s ``vector_type``) cannot use ``dist_metric``.
    """
    try:
        fields_map = model._meta.fields_map
    except AttributeError:
        # Schema-generator doubles and raw-DDL paths may expose no field map;
        # keep the existing get_sql behaviour and validate only what is present.
        return
    metric_family = _opclass_family(dist_metric)
    for field_name in field_names:
        field_obj = fields_map.get(field_name)
        if field_obj is None:
            continue
        family = _field_family(field_obj)
        if family is not None and family == metric_family:
            continue
        allowed = sorted(
            metric
            for metric in valid_metrics
            if family is not None and _opclass_family(metric) == family
        )
        allowed_text = ", ".join(allowed) if allowed else "none"
        field_class = type(field_obj).__name__
        raise IndexDefinitionError(
            f"{index_type} field {field_name!r} on {model.__name__} is a "
            f"{field_class}, which cannot use dist_metric {dist_metric!r}; "
            f"allowed metrics for {field_class}: {allowed_text}"
        )
