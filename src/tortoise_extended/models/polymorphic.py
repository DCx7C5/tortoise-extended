"""Polymorphic cross-table references: plain mixin, label and resolver helpers.

A **polymorphic reference** points at one row of *any* model through a pair of
nullable columns: an app-qualified model label (``"app.Model"``) and a UUID
identifier.  The identifier is the target model's ``uid`` when it declares one
(:class:`~tortoise_extended.models.unified.UnifiedIdModel`,
:class:`~tortoise_extended.models.unified_node.UnifiedNode`), otherwise its
UUID primary key (:class:`~tortoise_extended.models.node.Node` or a
``SoftDeleteNode`` subclass stacked with ``Node``).  BigInt-keyed models are
not valid targets — a polymorphic reference requires a UUID identifier per the
§Z cross-relations rule (D1/D3).

:class:`PolymorphicRefMixin` is a plain (non-model) mixin adding two columns:

* ``ref_type`` — ``TEXT`` (``tortoise_extended.fields.CharField``), nullable;
* ``ref_uid`` — ``tortoise.fields.UUIDField``, nullable and indexed.  The base
  ``UUIDField`` is deliberate (not ``UUID7Field``) so rows without a ref never
  get an auto-generated value.

A model holds **one** polymorphic reference (the pair describes one target).
Concrete subclasses must redeclare the compound ``("ref_type", "ref_uid")``
index in ``Meta.indexes`` — Tortoise does not propagate ``Meta.indexes`` from
abstract bases.

Requires: PostgreSQL + Tortoise ORM (``import tortoise_extended`` and
``Tortoise.init()`` before resolving labels).

Usage::

    from tortoise_extended.models import Model, PolymorphicRefMixin

    class AuditEvent(PolymorphicRefMixin, Model):
        action = CharField(max_length=64)

        class Meta:
            table = "audit_events"
            indexes = (("ref_type", "ref_uid"),)

    event = AuditEvent(action="updated")
    event.set_ref(document)  # document saved; has ``uid`` or a UUID pk
    await event.save()
    target = await event.get_ref()  # resolves via type(event).ref_type
"""

from typing import TYPE_CHECKING, cast
from uuid import UUID

from tortoise import Tortoise, fields
from tortoise.models import Model as TortoiseModel

from tortoise_extended.exceptions import PolymorphicRefError
from tortoise_extended.fields import CharField

if TYPE_CHECKING:
    from tortoise.models import Model as _MixinBase
else:
    _MixinBase = object


def ref_label(model: type[TortoiseModel]) -> str:
    """Build the app-qualified label stored in ``ref_type`` for *model*.

    Returns ``f"{model._meta.app}.{model.__name__}"`` — the same
    ``"app.Model"`` key Tortoise uses in ``Tortoise.apps``.

    Args:
        model: Concrete Tortoise model class registered under an app.

    Returns:
        The app-qualified ``"app.Model"`` label.

    Raises:
        PolymorphicRefError: When ``model._meta.app`` is ``None`` or empty
            (the class was never registered under a Tortoise app).
    """
    app = model._meta.app
    if not app:
        raise PolymorphicRefError(
            f"Cannot build a polymorphic ref label for {model.__name__}: "
            "model._meta.app is unset; register the model through "
            "Tortoise.init() first."
        )
    return f"{app}.{model.__name__}"


def resolve_ref_model(ref_type: str) -> type[TortoiseModel]:
    """Resolve an ``"app.Model"`` label to the registered model class.

    The label must contain exactly one ``"."`` separating two non-empty parts:
    the Tortoise app label and the model class name.  The lookup goes through
    ``Tortoise.apps[app][Model]``.

    Args:
        ref_type: App-qualified model label as produced by :func:`ref_label`.

    Returns:
        The registered concrete Tortoise model class.

    Raises:
        PolymorphicRefError: When the label is malformed (missing/extra dot
            or an empty part), ``Tortoise.apps`` is ``None`` (Tortoise not
            initialized), the app label is unknown, or the model name is not
            registered in that app.
    """
    app_name, separator, model_name = ref_type.partition(".")
    if not separator or not app_name or not model_name or "." in model_name:
        raise PolymorphicRefError(
            f"Invalid polymorphic ref label {ref_type!r}: expected one "
            "non-empty 'app.Model' pair (app label, dot, model name)."
        )
    apps = Tortoise.apps
    if apps is None:
        raise PolymorphicRefError(
            f"Cannot resolve polymorphic ref label {ref_type!r}: Tortoise is "
            "not initialized; call Tortoise.init() before resolving refs."
        )
    try:
        app_models = apps[app_name]
    except KeyError as exc:
        raise PolymorphicRefError(
            f"Unknown app {app_name!r} in polymorphic ref label {ref_type!r}."
        ) from exc
    model = app_models.get(model_name)
    if model is None:
        raise PolymorphicRefError(
            f"Unknown model {model_name!r} in app {app_name!r} for polymorphic "
            f"ref label {ref_type!r}."
        )
    return model


def _selected_identifier(target: TortoiseModel) -> UUID:
    """Return the UUID a polymorphic ref to *target* must store.

    Uses the model's ``uid`` column when declared, else its primary key; both
    must be a persisted, non-``None`` :class:`~uuid.UUID`.
    """
    model = type(target)
    if "uid" in model._meta.fields_map:
        identifier = cast(UUID | int | None, getattr(target, "uid", None))
    else:
        identifier = cast(UUID | int | None, target.pk)
    if identifier is None:
        raise PolymorphicRefError(
            f"Cannot set a polymorphic ref to {model.__name__}: the selected "
            "identifier is None; save the target first."
        )
    if not isinstance(identifier, UUID):
        raise PolymorphicRefError(
            f"Cannot set a polymorphic ref to {ref_label(model)}: requires a "
            "UUID identifier (a declared uid column or a UUID primary key), "
            f"got {type(identifier).__name__}."
        )
    return identifier


class PolymorphicRefMixin(_MixinBase):
    """Plain mixin adding one polymorphic cross-table reference pair.

    Fields (declared on the mixin, inherited by every concrete model):

    * ``ref_type`` — nullable ``TEXT`` storing the target's ``"app.Model"``
      label (:func:`ref_label`);
    * ``ref_uid`` — nullable, indexed ``UUIDField`` storing the target's
      declared ``uid`` or UUID primary key.

    Concrete models must redeclare the compound ``("ref_type", "ref_uid")``
    index in ``Meta.indexes``.  Combine mixin-first with an identity base:
    ``class AuditEvent(PolymorphicRefMixin, Model)`` or on a node
    ``class Document(PolymorphicRefMixin, Node)``.

    Attributes:
        ref_type: App-qualified target model label, or ``None`` when unset.
        ref_uid: UUID identifier of the target, or ``None`` when unset.
    """

    if TYPE_CHECKING:
        # Basedpyright sees the value types; the runtime ``Field`` objects
        # live in the ``else`` branch so Tortoise registers the columns (same
        # pattern as Node / UnifiedNode).
        ref_type: str | None
        ref_uid: UUID | None
    else:
        ref_type = CharField(
            max_length=64,
            null=True,
            description="App-qualified target model label ('app.Model')",
        )
        ref_uid = fields.UUIDField(
            null=True,
            db_index=True,
            description="Target UUID identifier (declared uid or UUID pk)",
        )

    def set_ref(self, target: TortoiseModel | None) -> None:
        """Point this row's polymorphic ref at *target*, or clear it.

        Writes ``ref_type`` from :func:`ref_label` and ``ref_uid`` from the
        target's ``uid`` column when declared, otherwise its UUID primary key.
        Passing ``None`` clears both columns.

        Args:
            target: A persisted target model instance, or ``None`` to clear
                the reference.

        Raises:
            PolymorphicRefError: When *target* is not persisted
                (``_saved_in_db is not True`` — an unsaved ``Node`` /
                ``UnifiedNode`` already carries a non-``None`` auto-UUID7
                identity), its selected identifier is ``None`` or not a
                :class:`~uuid.UUID` (a BigInt primary key is not a valid
                polymorphic target), or the model has no app label.
        """
        if target is None:
            self.ref_type = None
            self.ref_uid = None
            return
        if target._saved_in_db is not True:
            raise PolymorphicRefError(
                f"Cannot set a polymorphic ref to unsaved {type(target).__name__}: "
                "save the target first (an unsaved auto-UUID7 Node/UnifiedNode "
                "already carries a non-None identity, so check persistence, "
                "not just pk)."
            )
        identifier = _selected_identifier(target)
        label = ref_label(type(target))
        self.ref_type = label
        self.ref_uid = identifier

    async def get_ref(self) -> TortoiseModel | None:
        """Load the model row this polymorphic ref points at.

        Returns ``None`` when either ``ref_type`` or ``ref_uid`` is ``NULL``
        (no reference set) or when the referenced row no longer exists.  The
        fetch uses ``uid`` when the resolved model declares that column, else
        its primary key.

        Returns:
            The hydrated target model instance, or ``None``.

        Raises:
            PolymorphicRefError: When ``ref_type`` is malformed, Tortoise is
                not initialized, or the app/model label cannot be resolved.
        """
        ref_type = self.ref_type
        ref_uid = self.ref_uid
        if ref_type is None or ref_uid is None:
            return None
        model = resolve_ref_model(ref_type)
        if "uid" in model._meta.fields_map:
            return await model.get_or_none(uid=ref_uid)
        return await model.get_or_none(pk=ref_uid)
