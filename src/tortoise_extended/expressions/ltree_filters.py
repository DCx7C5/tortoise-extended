"""ltree filter operators for tortoise-orm.

Custom Criterion subclasses for the scalar PostgreSQL ``ltree`` operators.
The operator set was measured against ``pg_operator`` on PostgreSQL 18 with
ltree 1.3 (``postgres-ext``):

==============================  ======  ==========================================
Filter suffix                   SQL     Matches
==============================  ======  ==========================================
``__ancestor_of``               ``@>``  field is an ancestor of the value
``__descendant_of``             ``<@``  field is a descendant of the value
``__match``                     ``~``   field matches the lquery pattern
``__strict_ancestor_of``        ``^@>`` same test as ``@>``, non-indexed
``__strict_descendant_of``      ``^<@`` same test as ``<@``, non-indexed
``__strict_match``              ``^~``  same test as ``~``, non-indexed
``__ltxtquery_match``           ``@``   field matches the ltxtquery expression
==============================  ======  ==========================================

The ``ltree`` extension defines the ``^`` operators (``^@>``, ``^<@``, ``^@``,
``^~``) as the same comparisons as ``@>``, ``<@``, ``@``, ``~`` that do **not**
use indexes — they are excluded from the ``gist_ltree_ops`` operator class —
and PostgreSQL documents them as useful only for testing.  The
``__strict_*`` names are this project's settled naming (QD5); the semantics
are the non-indexed variants, not a strict-ancestor comparison (``^@>`` is
true for equal paths, just as ``@>`` is).

The ``?@>``, ``?<@``, ``?~`` and ``?@`` operators exist only with an
``ltree[]`` left operand (they return the first matching array entry as
``ltree``, not ``boolean``): on a scalar ``ltree`` column they fail with
``operator does not exist``, so they are not wrapped here.

Value encoders are kept separate per syntax:

- ltree paths (``__ancestor_of``, ``__descendant_of``, ``__strict_ancestor_of``,
  ``__strict_descendant_of``): :func:`ltree_encoder` — a ``list`` / ``tuple`` of
  labels is joined with dots, a string passes through;
- lquery patterns (``__match``, ``__strict_match``): :func:`_lquery_encoder` —
  dot-separated label patterns, e.g. ``"electronics.*.macbook"``;
- ltxtquery expressions (``__ltxtquery_match``): :func:`_ltxtquery_encoder` —
  Boolean expressions over labels, e.g. ``"electronics & laptop"``
  (``&`` / ``|`` / ``!`` and the ``@`` / ``*`` / ``%`` modifiers; labels are
  not dotted paths).
"""

from typing import TYPE_CHECKING

from pypika_tortoise.enums import Comparator
from pypika_tortoise.terms import BasicCriterion, Field, Term, ValueWrapper
from tortoise.fields import Field as TortoiseField
from tortoise.filters import FilterInfoDict
from tortoise.filters import is_null as _is_null
from tortoise.filters import not_null as _not_null
from tortoise_extended._types import RowValue

if TYPE_CHECKING:
    from tortoise.models import Model


# ltree operator comparators


class LTreeAncestorOfOp(Comparator):
    ancestor_of = " @> "


class LTreeDescendantOfOp(Comparator):
    descendant_of = " <@ "


class LTreeMatchOp(Comparator):
    match = " ~ "


class LTreeStrictAncestorOfOp(Comparator):
    strict_ancestor_of = " ^@> "


class LTreeStrictDescendantOfOp(Comparator):
    strict_descendant_of = " ^<@ "


class LTreeStrictMatchOp(Comparator):
    strict_match = " ^~ "


class LTreeLtxtqueryMatchOp(Comparator):
    ltxtquery_match = " @ "


# Criterion wrappers


class LTreeAncestorOf(BasicCriterion):
    """@> operator: is ancestor of (left is ancestor of right)."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(LTreeAncestorOfOp.ancestor_of, left, right, alias=alias)


class LTreeDescendantOf(BasicCriterion):
    """<@ operator: is descendant of (left is descendant of right)."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(LTreeDescendantOfOp.descendant_of, left, right, alias=alias)


class LTreeMatch(BasicCriterion):
    """~ operator: ltree match (left matches lquery pattern)."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(LTreeMatchOp.match, left, right, alias=alias)


class LTreeStrictAncestorOf(BasicCriterion):
    """^@> operator: non-indexed form of ``@>`` (left is ancestor of right).

    PostgreSQL's ltree extension defines ``^@>`` as the same comparison as
    ``@>`` (``ltree_isparent``) without using a GiST index — it is true for
    equal paths too, so it is not a strict-ancestor test despite the settled
    ``__strict_ancestor_of`` filter name.
    """

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            LTreeStrictAncestorOfOp.strict_ancestor_of, left, right, alias=alias
        )


class LTreeStrictDescendantOf(BasicCriterion):
    """^<@ operator: non-indexed form of ``<@`` (left is descendant of right).

    Same comparison as ``<@`` (``ltree_risparent``) without using a GiST
    index; equal paths match too.
    """

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            LTreeStrictDescendantOfOp.strict_descendant_of, left, right, alias=alias
        )


class LTreeStrictMatch(BasicCriterion):
    """^~ operator: non-indexed form of ``~`` (left matches lquery pattern).

    Same comparison as ``~`` (``ltq_regex``) without using a GiST index.
    """

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(LTreeStrictMatchOp.strict_match, left, right, alias=alias)


class LTreeLtxtqueryMatch(BasicCriterion):
    """@ operator: ltree match against an ltxtquery expression."""

    def __init__(self, left: Term | str, right: Term, alias: str | None = None) -> None:
        if isinstance(left, str):
            left = Field(left)
        super().__init__(
            LTreeLtxtqueryMatchOp.ltxtquery_match, left, right, alias=alias
        )


# ltree-specific encoders


def ltree_encoder(
    value: RowValue | list[str | int | float] | tuple[str | int | float, ...],
    _instance: Model | None = None,
    _field: TortoiseField[RowValue] | None = None,
) -> str | None:
    """Encode a list/tuple of strings into ltree path.

    Args:
        value: List of path components or string
        _instance: Model instance (unused, Tortoise encoder signature)
        _field: Field instance (unused, Tortoise encoder signature)

    Returns:
        ltree string, or None if value is None
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return ".".join(str(v) for v in value)
    return str(value)


def _lquery_encoder(
    value: RowValue,
    _instance: Model | None = None,
    _field: TortoiseField[RowValue] | None = None,
) -> str | None:
    """Encode lquery pattern for ltree match operations.

    An lquery is a dot-separated label pattern (``*`` matches any number of
    labels, ``a@`` case-insensitive, ``foo*`` prefix, ``%`` initial words,
    ``!`` negates, ``|`` alternates).  The pattern is a plain string; anything
    else is stringified.

    Args:
        value: lquery pattern string
        _instance: Model instance (unused, Tortoise encoder signature)
        _field: Field instance (unused, Tortoise encoder signature)

    Returns:
        lquery string, or None if value is None
    """
    if value is None:
        return None
    return str(value)


def _ltxtquery_encoder(
    value: RowValue,
    _instance: Model | None = None,
    _field: TortoiseField[RowValue] | None = None,
) -> str | None:
    """Encode ltxtquery pattern for ltree ltxtquery-match operations.

    ltxtquery has its own syntax — labels combined with ``&`` (AND), ``|``
    (OR), ``!`` (NOT) and parentheses, with the ``@`` / ``*`` / ``%``
    modifiers, and no dotted paths (``"electronics & laptop"`` matches an
    ``electronics.laptop`` path).  It is deliberately kept apart from
    :func:`_lquery_encoder`: an lquery pattern is not an ltxtquery expression.

    Args:
        value: ltxtquery expression string
        _instance: Model instance (unused, Tortoise encoder signature)
        _field: Field instance (unused, Tortoise encoder signature)

    Returns:
        ltxtquery string, or None if value is None
    """
    if value is None:
        return None
    return str(value)


# Filter definitions for LTreeField


def get_ltree_filters(field_name: str, source_field: str) -> dict[str, FilterInfoDict]:
    """Return filter definitions for an LTreeField.

    Provides the standard filters that make sense for ltree paths
    (exact, not, in, not_in, isnull, not_isnull) plus the scalar ltree
    operators measured in the ``pg_operator`` catalog (PostgreSQL 18,
    ltree 1.3):

    - ``__ancestor_of``: left @> right (is ancestor of)
    - ``__descendant_of``: left <@ right (is descendant of)
    - ``__match``: left ~ right (matches lquery pattern)
    - ``__strict_ancestor_of``: left ^@> right (non-indexed ``@>``)
    - ``__strict_descendant_of``: left ^<@ right (non-indexed ``<@``)
    - ``__strict_match``: left ^~ right (non-indexed ``~``)
    - ``__ltxtquery_match``: left @ right (matches ltxtquery expression)

    The ``?@>`` / ``?<@`` / ``?~`` / ``?@`` operators are ``ltree[]``-only and
    are not registered: on a scalar ``ltree`` column they produce invalid SQL.
    """
    from tortoise.filters import bool_encoder
    from tortoise.filters import list_encoder
    from tortoise.filters import not_equal, not_in, is_in
    from tortoise.filters import operator

    return {
        field_name: {
            "field": field_name,
            "source_field": source_field,
            "operator": operator.eq,
            "value_encoder": ltree_encoder,
        },
        f"{field_name}__not": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_equal,
            "value_encoder": ltree_encoder,
        },
        f"{field_name}__in": {
            "field": field_name,
            "source_field": source_field,
            "operator": is_in,
            "value_encoder": list_encoder,
        },
        f"{field_name}__not_in": {
            "field": field_name,
            "source_field": source_field,
            "operator": not_in,
            "value_encoder": list_encoder,
        },
        f"{field_name}__isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _is_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__not_isnull": {
            "field": field_name,
            "source_field": source_field,
            "operator": _not_null,
            "value_encoder": bool_encoder,
        },
        f"{field_name}__ancestor_of": {
            "field": field_name,
            "source_field": source_field,
            "operator": _ancestor_of_filter,
            "value_encoder": ltree_encoder,
        },
        f"{field_name}__descendant_of": {
            "field": field_name,
            "source_field": source_field,
            "operator": _descendant_of_filter,
            "value_encoder": ltree_encoder,
        },
        f"{field_name}__match": {
            "field": field_name,
            "source_field": source_field,
            "operator": _match_filter,
            "value_encoder": _lquery_encoder,
        },
        f"{field_name}__strict_ancestor_of": {
            "field": field_name,
            "source_field": source_field,
            "operator": _strict_ancestor_of_filter,
            "value_encoder": ltree_encoder,
        },
        f"{field_name}__strict_descendant_of": {
            "field": field_name,
            "source_field": source_field,
            "operator": _strict_descendant_of_filter,
            "value_encoder": ltree_encoder,
        },
        f"{field_name}__strict_match": {
            "field": field_name,
            "source_field": source_field,
            "operator": _strict_match_filter,
            "value_encoder": _lquery_encoder,
        },
        f"{field_name}__ltxtquery_match": {
            "field": field_name,
            "source_field": source_field,
            "operator": _ltxtquery_match_filter,
            "value_encoder": _ltxtquery_encoder,
        },
    }


# Filter operator functions


def _ancestor_of_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field @> value (is ancestor of)."""
    return LTreeAncestorOf(field, ValueWrapper(value))


def _descendant_of_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field <@ value (is descendant of)."""
    return LTreeDescendantOf(field, ValueWrapper(value))


def _match_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field ~ value (ltree match)."""
    return LTreeMatch(field, ValueWrapper(value))


def _strict_ancestor_of_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field ^@> value (non-indexed ancestor-of)."""
    return LTreeStrictAncestorOf(field, ValueWrapper(value))


def _strict_descendant_of_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field ^<@ value (non-indexed descendant-of)."""
    return LTreeStrictDescendantOf(field, ValueWrapper(value))


def _strict_match_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field ^~ value (non-indexed ltree match)."""
    return LTreeStrictMatch(field, ValueWrapper(value))


def _ltxtquery_match_filter(field: Term, value: RowValue) -> BasicCriterion:
    """Filter: field @ value (ltxtquery match)."""
    return LTreeLtxtqueryMatch(field, ValueWrapper(value))
