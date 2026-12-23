"""Root abstract model with a ``BigInt`` primary key and stable field order.

Tortoise auto-creates ``id = IntField(primary_key=True)`` when a model
declares no primary key; this root exists for models that want a 64-bit
primary key instead (JOIN-fast ints, large tables).  It is deliberately
minimal — combine it with :class:`~tortoise_extended.models.mixins.TimestampMixin`
when timestamps are needed too.

Field order
-----------

Every subclass of this :class:`Model` (abstract or concrete) gets a
deterministic field order, applied by the private ``_ModelMeta`` metaclass
(the plain ``tortoise.models.Model`` stays untouched):

1. the primary key (``_meta.pk_attr``) first, when present;
2. the class's own declared fields in class-body order;
3. each base's fields in declared base order — a model base contributes its
   ``_meta.fields_map`` order (already normalised when it is one of ours),
   and a plain mixin contributes Tortoise's collection order (reverse-MRO
   ancestor classes first, then the mixin's own fields).

Duplicate names keep their first position, and any remaining fields are
appended at the end.  Only metadata order is rewritten in place
(``fields_map`` / ``fields_db_projection`` and the derived tuples); field
objects, filters, indexes and SQL behaviour are unchanged.

Examples::

    class Account(Model, TimestampMixin):
        name = fields.CharField(max_length=64)
        age = fields.IntField(default=0)

    # list(Account._meta.fields_map)
    # ["id", "name", "age", "created_at", "updated_at"]

    class Reverse(TimestampMixin, Model):
        name = fields.CharField(max_length=64)

    # list(Reverse._meta.fields_map)
    # ["id", "name", "created_at", "updated_at"]

    class Multi(Model, TimestampMixin, TimestampEndMixin):
        name = fields.CharField(max_length=64)

    # list(Multi._meta.fields_map)
    # ["id", "name", "created_at", "updated_at", "ended_at"]

Usage::

    from tortoise import fields
    from tortoise_extended.models import Model

    class Account(Model):
        name = fields.CharField(max_length=64)

        class Meta:
            table = "accounts"
"""

from typing import cast

from tortoise import fields
from tortoise.fields.base import Field
from tortoise.models import MetaInfo
from tortoise.models import Model as _TortoiseModel
from tortoise.models import ModelMeta as _TortoiseModelMeta


def _fields_map_of(meta: MetaInfo) -> dict[str, Field[object]]:
    """Return a ``MetaInfo``'s field map with the field value type narrowed.

    The stub types ``MetaInfo.fields_map`` with a generic ``Field[Any]`` (an
    upstream-``Any`` boundary); the cast narrows it to the concrete
    ``Field[object]`` map this module only reads.
    """
    return cast(dict[str, Field[object]], meta.fields_map)


def _ordered_field_names(
    meta: MetaInfo,
    bases: tuple[type, ...],
    own_fields: list[str],
) -> list[str]:
    """Compute the pinned field-name order for a model's ``_meta``.

    Order: primary key, own declared fields, inherited fields per declared
    base (model base ``fields_map`` order or plain mixin reverse-MRO field
    order), then any remaining ``fields_map`` names.  Duplicate names keep
    their first occurrence.

    Args:
        meta: The class's ``MetaInfo`` after Tortoise built it.
        bases: The class's declared bases, in declaration order.
        own_fields: Field names declared in the class body, in body order.

    Returns:
        Field names in their pinned order (every ``meta.fields_map`` key).
    """
    fields_map = _fields_map_of(meta)
    ordered: list[str] = []
    seen: set[str] = set()

    def add(name: str) -> None:
        if name in fields_map and name not in seen:
            seen.add(name)
            ordered.append(name)

    add(meta.pk_attr)
    for name in own_fields:
        add(name)
    for base in bases:
        base_meta = getattr(base, "_meta", None)
        if isinstance(base_meta, MetaInfo):
            for name in _fields_map_of(base_meta):
                add(name)
        else:
            for ancestor in reversed(base.__mro__):
                if ancestor is object:
                    continue
                for key, value in ancestor.__dict__.items():
                    if isinstance(value, Field):
                        add(key)
    for name in fields_map:
        add(name)
    return ordered


def _reorder_meta_fields(
    meta: MetaInfo,
    bases: tuple[type, ...],
    own_fields: list[str],
) -> None:
    """Rewrite a model's field maps in the pinned order, in place.

    Preserves dict identity for ``fields_map`` and
    ``fields_db_projection``; reorders projection keys to match, rebuilds
    ``fields_db_projection_reverse`` and recomputes the derived
    ``generated_db_fields`` / ``db_default_db_columns`` tuples using
    Tortoise's ``finalise_fields()`` formulas.

    Args:
        meta: The class's ``MetaInfo`` to rewrite.
        bases: The class's declared bases, in declaration order.
        own_fields: Field names declared in the class body, in body order.
    """
    fields_map = _fields_map_of(meta)
    ordered = _ordered_field_names(meta, bases, own_fields)

    reordered_fields = {name: fields_map[name] for name in ordered}
    fields_map.clear()
    fields_map.update(reordered_fields)

    projection = meta.fields_db_projection
    reordered_projection = {
        name: projection[name] for name in ordered if name in projection
    }
    for name, column in projection.items():
        if name not in reordered_projection:
            reordered_projection[name] = column
    projection.clear()
    projection.update(reordered_projection)
    meta.fields_db_projection_reverse = {
        column: name for name, column in projection.items()
    }

    meta.generated_db_fields = tuple(
        field.source_field or field.model_field_name
        for field in fields_map.values()
        if field.generated
    )
    db_default_columns = tuple(
        field.source_field or field.model_field_name
        for field in fields_map.values()
        if field.has_db_default() and not field.generated
    )
    setattr(meta, "db_default_db_columns", db_default_columns)


class _ModelMeta(_TortoiseModelMeta):
    """Metaclass for :class:`Model` subclasses — pins the field order.

    Only classes descending from :class:`Model` use it; plain
    ``tortoise.models.Model`` subclasses keep Tortoise's default metaclass
    and field order.
    """

    def __new__(
        mcls,
        name: str,
        bases: tuple[type, ...],
        attrs: dict[str, object],
    ) -> type[_TortoiseModel]:
        own_fields = [key for key, value in attrs.items() if isinstance(value, Field)]
        cls = cast(type[_TortoiseModel], super().__new__(mcls, name, bases, attrs))
        meta = getattr(cls, "_meta", None)
        if isinstance(meta, MetaInfo):
            _reorder_meta_fields(meta, bases, own_fields)
        return cls


class Model(_TortoiseModel, metaclass=_ModelMeta):
    """Abstract root model with a ``BigIntField`` primary key.

    Subclasses (abstract and concrete) get their fields pinned in order:
    primary key first, then their own declared fields, then inherited fields
    per declared base order (see the module docstring for the full rule and
    examples).

    Attributes:
        id: 64-bit auto-increment primary key.
    """

    id = fields.BigIntField(
        primary_key=True,
        description="64-bit auto-increment primary key",
    )

    class Meta:
        abstract = True
