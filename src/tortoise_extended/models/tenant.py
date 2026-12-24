"""Opt-in tenant scoping: a plain mixin with an explicit ``for_tenant()`` helper.

:class:`TenantMixin` enforces no tenancy on its own.  It declares **no**
fields, overrides no ``save()``/``delete()`` and installs no default queryset
filter.  The concrete model declares its own tenant key column (for example
``tenant_id`` or the shipped ``namespace``) and names it in the class
attribute :attr:`TenantMixin.tenant_key`::

    from tortoise import fields
    from tortoise_extended.models import Model, TenantMixin

    class Note(Model, TenantMixin):
        tenant_key = "tenant_id"
        tenant_id = fields.CharField(max_length=64)
        body = fields.TextField()

        class Meta:
            table = "notes"

    notes = await Note.for_tenant("acme").all()

:meth:`TenantMixin.for_tenant` returns the normal lazy Tortoise
``QuerySet`` produced by ``cls.filter(**{cls.tenant_key: tenant})`` — no
query runs, and the caller chains ``order_by()`` / ``limit()`` / ``all()`` as
usual.  Tenancy stays explicit: no GUC, RLS policy, partition DDL or default
filter is installed, and the traversal helpers gain no tenant keyword
(tenant-scoped walks stay ``namespace=`` on namespace-backed keys or explicit
filters).

Requires: PostgreSQL + Tortoise ORM (``import tortoise_extended`` before
``Tortoise.init()``).
"""

from typing import TYPE_CHECKING, ClassVar, Self

from tortoise_extended.exceptions import FieldDefinitionError

if TYPE_CHECKING:
    from tortoise.models import Model as _MixinBase
    from tortoise.queryset import QuerySet
else:
    _MixinBase = object

__all__ = ["TenantMixin"]


def _require_tenant_value(tenant: object, model_name: str, key: str) -> str:
    """Validate *tenant* and return it narrowed to a non-blank ``str``.

    The ``object`` parameter is deliberate: ``for_tenant`` types *tenant* as
    ``str``, so the runtime guard would otherwise be a static no-op
    (basedpyright ``reportUnnecessaryIsInstance``) and a non-string value
    would bypass the documented :class:`FieldDefinitionError`.

    Args:
        tenant: Value to validate.
        model_name: Model class name used in the error message.
        key: Concrete model's tenant key used in the error message.

    Returns:
        *tenant* unchanged.

    Raises:
        FieldDefinitionError: When *tenant* is not a ``str`` or contains only
            whitespace.
    """
    if not isinstance(tenant, str) or not tenant.strip():
        raise FieldDefinitionError(
            f"{model_name}.for_tenant() requires tenant to be a non-empty, "
            f"non-whitespace string for tenant_key={key!r}; got {tenant!r}."
        )
    return tenant


class TenantMixin(_MixinBase):
    """Plain mixin adding an explicit ``for_tenant()`` filter to a model.

    It declares **no** fields and overrides no ``save()``/``delete()`` or
    queryset method: the concrete model adds its own tenant key column and
    sets :attr:`tenant_key` to that column's name.  Because nothing is
    overridden, the mixin may follow the identity base
    (``class Note(Model, TenantMixin)``).

    Attributes:
        tenant_key: Name of the model's tenant column.  ``None`` (the default,
            meaning *not configured*) until the concrete model sets it;
            :meth:`for_tenant` raises :class:`FieldDefinitionError` while it is
            unset or names no declared field.
    """

    tenant_key: ClassVar[str | None] = None

    @classmethod
    def for_tenant(cls, tenant: str) -> QuerySet[Self]:
        """Return a lazy queryset filtered to the rows of one tenant.

        Reads are never scoped implicitly: this helper is the explicit call
        that applies ``cls.filter(**{cls.tenant_key: tenant})`` and returns
        the resulting ``QuerySet`` without executing anything.

        Args:
            tenant: Tenant value to match; must be a non-empty, non-whitespace
                string (it is compared for equality as given, not stripped).

        Returns:
            A lazy ``QuerySet[Self]`` holding the tenant filter.

        Raises:
            FieldDefinitionError: When ``tenant_key`` is unset (``None``),
                names no declared field of this model, or ``tenant`` is not a
                non-empty, non-whitespace string.
        """
        key = cls.tenant_key
        if key is None:
            raise FieldDefinitionError(
                f"{cls.__name__}.tenant_key is not set: set tenant_key on "
                f"{cls.__name__} to the name of its tenant column before "
                "calling for_tenant()."
            )
        fields_map = cls._meta.fields_map
        if key not in fields_map:
            available = ", ".join(sorted(fields_map)) or "<none>"
            raise FieldDefinitionError(
                f"{cls.__name__}.tenant_key={key!r} names no declared field "
                f"of {cls.__name__}; expected one of: {available}."
            )
        value = _require_tenant_value(tenant, cls.__name__, key)
        return cls.filter(**{key: value})
