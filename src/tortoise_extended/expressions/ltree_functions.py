"""ltree function builders for tortoise-orm.

PostgreSQL's ``ltree`` extension provides functions that inspect and reshape
materialized label paths:

    nlevel('a.b.c'::ltree)                   -- 3        number of labels
    subltree('a.b.c.d'::ltree, 1, 3)         -- 'b.c'    labels [start, end)
    subpath('a.b.c.d'::ltree, 1)             -- 'b.c.d'  labels from the offset
    subpath('a.b.c.d'::ltree, 1, 2)          -- 'b.c'    offset, then length
    lca('a.b.c'::ltree, 'a.b.d'::ltree)      -- 'a.b'    longest common ancestor
    ltree2text('a.b'::ltree)                 -- 'a.b'    ltree -> text
    text2ltree('a.b')                        -- 'a.b'    text -> ltree

The builders below wrap each function as a Tortoise ``Function`` expression
returning a pypika term usable in ``QuerySet.annotate()`` and ``filter()``
(the same contract as :mod:`tortoise_extended.expressions.trigram` and
:mod:`tortoise_extended.expressions.windows` — never a bare string)::

    from tortoise_extended import lca, nlevel, subpath

    rows = (
        await Node.annotate(depth=nlevel("path"))
        .filter(depth__gte=3)
        .order_by("-depth")
    )

    # 2nd..8th lca arguments are literal paths; wrap a column in F() instead.
    shared = await Node.annotate(common=lca("path", "root.legacy")).first()
    columns = await Node.annotate(common=lca("path", F("alt_path"))).first()

Argument contract:

- the **first** argument is the value expression — a plain ``str`` is a column
  name resolved by Tortoise, and a pypika term / ``F()`` / ``ValueWrapper`` is
  used verbatim (wrap a literal path in ``ValueWrapper`` to call the function
  on a constant);
- the **remaining** ltree arguments of ``lca`` are literal paths — a plain
  ``str`` becomes a quoted SQL string literal, and any term / ``F()`` passes
  through, so column-vs-column and column-vs-literal both work;
- integer arguments (``subltree`` start/end, ``subpath`` offset/length) render
  as numeric literals, never as identifiers.

``lca`` accepts 2 to 8 paths — the scalar overloads PostgreSQL defines
(``lca(ltree, ltree)`` through ``lca(ltree × 8)``); outside that range it
raises :class:`ValueError`.  The ``lca(ltree[])`` array overload is not
wrapped: Tortoise models expose no ``ltree[]`` column to bind it against.

For path predicates (``@>``, ``<@``, ``~``, ``^@>``, ``^<@``, ``^~``, ``@``)
use the QuerySet filters in :mod:`tortoise_extended.expressions.ltree_filters`.
"""

from pypika_tortoise.terms import Term, ValueWrapper
from pypika_tortoise.terms import Function as PypikaFunction
from tortoise.expressions import CombinedExpression, Expression, F, Function

type LTreeArg = str | F | CombinedExpression | Function | Term
"""A value argument to an ltree function: a field name, an ``F()`` reference,
a combined/plain expression, or a raw pypika term."""

_LCA_MIN_PATHS = 2
_LCA_MAX_PATHS = 8
"""Scalar ``lca`` overload arity, as measured in the ``pg_proc`` catalog."""


def _literal_term(value: LTreeArg) -> Term | Expression:
    """Render an ltree argument that is not the leading value expression.

    Tortoise resolves only a ``Function``'s first argument as a column name;
    every later plain ``str`` would otherwise be emitted as a bare identifier.
    Wrapping it in :class:`~pypika_tortoise.terms.ValueWrapper` makes it a
    quoted SQL string literal, while terms and expressions pass through.
    """
    return ValueWrapper(value) if isinstance(value, str) else value


class _NLevelFunction(PypikaFunction):
    """pypika term emitting ``nlevel(<ltree>)``."""

    def __init__(self, value: Term) -> None:
        super().__init__("NLEVEL", value)


class _SubLTreeFunction(PypikaFunction):
    """pypika term emitting ``subltree(<ltree>, <start>, <end>)``."""

    def __init__(self, value: Term, start: Term, end: Term) -> None:
        super().__init__("SUBLTREE", value, start, end)


class _SubpathFunction(PypikaFunction):
    """pypika term emitting ``subpath(<ltree>, <offset>[, <length>])``."""

    def __init__(self, value: Term, offset: Term, length: Term | None = None) -> None:
        args: list[Term] = [value, offset]
        if length is not None:
            args.append(length)
        super().__init__("SUBPATH", *args)


class _LcaFunction(PypikaFunction):
    """pypika term emitting ``lca(<ltree>, <ltree>, ...)``."""

    def __init__(self, first: Term, *rest: Term) -> None:
        super().__init__("LCA", first, *rest)


class _LTree2TextFunction(PypikaFunction):
    """pypika term emitting ``ltree2text(<ltree>)``."""

    def __init__(self, value: Term) -> None:
        super().__init__("LTREE2TEXT", value)


class _Text2LTreeFunction(PypikaFunction):
    """pypika term emitting ``text2ltree(<text>)``."""

    def __init__(self, value: Term) -> None:
        super().__init__("TEXT2LTREE", value)


class NLevel(Function):
    """ltree ``nlevel(<ltree>)`` — number of labels in a path.

    Args:
        value: The ltree expression (a field name, ``F()``, or term).

    Returns:
        ``integer`` — the label count (``nlevel('a.b.c')`` is 3).
    """

    database_func = _NLevelFunction

    def __init__(self, value: LTreeArg) -> None:
        super().__init__(value)


class SubLTree(Function):
    """ltree ``subltree(<ltree>, <start>, <end>)`` — labels ``[start, end)``.

    Positions are 0-based; ``end`` is exclusive (``subltree('a.b.c.d', 1, 3)``
    is ``'b.c'``).  PostgreSQL raises when ``end`` is not greater than
    ``start``, when ``start`` is negative, or when ``end`` is past the path.

    Args:
        value: The ltree expression (a field name, ``F()``, or term).
        start: Position of the first label to keep (0-based).
        end: Position after the last label to keep (exclusive).

    Returns:
        ``ltree``.
    """

    database_func = _SubLTreeFunction

    def __init__(self, value: LTreeArg, start: int, end: int) -> None:
        super().__init__(value, ValueWrapper(start), ValueWrapper(end))


class Subpath(Function):
    """ltree ``subpath(<ltree>, <offset>[, <length>])`` — path from an offset.

    With no *length* the remainder of the path is returned
    (``subpath('a.b.c.d', 1)`` is ``'b.c.d'``); with *length* at most that
    many labels are kept (``subpath('a.b.c.d', 1, 2)`` is ``'b.c'``).  A
    negative *offset* counts from the end of the path.

    Args:
        value: The ltree expression (a field name, ``F()``, or term).
        offset: First label position (0-based, or negative from the end).
        length: Optional maximum number of labels to keep.

    Returns:
        ``ltree``.
    """

    database_func = _SubpathFunction

    def __init__(self, value: LTreeArg, offset: int, length: int | None = None) -> None:
        if length is None:
            super().__init__(value, ValueWrapper(offset))
        else:
            super().__init__(value, ValueWrapper(offset), ValueWrapper(length))


class Lca(Function):
    """ltree ``lca(<ltree>, <ltree>[, ...])`` — longest common ancestor.

    Returns the longest label path that is a prefix of every argument
    (``lca('a.b.c', 'a.b.d')`` is ``'a.b'``).  PostgreSQL defines scalar
    overloads for 2 through 8 paths.

    Args:
        first: The first ltree expression (a field name, ``F()``, or term).
        rest: Further ltree paths; 1 to 7 of them (2–8 paths in total).  Each
            plain ``str`` is a literal path; wrap a column reference in ``F()``.

    Raises:
        ValueError: When fewer than 2 or more than 8 paths are given.

    Returns:
        ``ltree``.
    """

    database_func = _LcaFunction

    def __init__(self, first: LTreeArg, *rest: LTreeArg) -> None:
        count = 1 + len(rest)
        if count < _LCA_MIN_PATHS or count > _LCA_MAX_PATHS:
            raise ValueError(
                f"lca takes {_LCA_MIN_PATHS} to {_LCA_MAX_PATHS} ltree paths, "
                f"got {count}: PostgreSQL defines lca(ltree, ltree) through "
                f"lca(ltree × {_LCA_MAX_PATHS}); the lca(ltree[]) array overload "
                f"is not wrapped"
            )
        super().__init__(first, *(_literal_term(arg) for arg in rest))


class LTree2Text(Function):
    """ltree ``ltree2text(<ltree>)`` — the path as ``text``.

    The inverse of :class:`Text2LTree`; useful to compare or concatenate a
    path with ordinary text columns.

    Args:
        value: The ltree expression (a field name, ``F()``, or term).

    Returns:
        ``text`` — the dot-separated path.
    """

    database_func = _LTree2TextFunction

    def __init__(self, value: LTreeArg) -> None:
        super().__init__(value)


class Text2LTree(Function):
    """ltree ``text2ltree(<text>)`` — parse text into an ``ltree`` path.

    The first-argument rule applies: a plain ``str`` is a column name, so pass
    a text column or ``F()``; for a constant path wrap it in
    ``ValueWrapper`` (``text2ltree(ValueWrapper("root.child"))``).  PostgreSQL
    raises ``ltree syntax error`` when the text is not a valid path.

    Args:
        value: The text expression (a field name, ``F()``, or term).

    Returns:
        ``ltree``.
    """

    database_func = _Text2LTreeFunction

    def __init__(self, value: LTreeArg) -> None:
        super().__init__(value)


def nlevel(value: LTreeArg) -> NLevel:
    """``nlevel(value)`` — number of labels in an ltree path.

    :param value: ltree expression (field name, ``F()``, or term).
    :returns: An :class:`NLevel` term for ``annotate()`` / ``filter()``.
    """
    return NLevel(value)


def subltree(value: LTreeArg, start: int, end: int) -> SubLTree:
    """``subltree(value, start, end)`` — labels ``[start, end)`` (0-based).

    :param value: ltree expression (field name, ``F()``, or term).
    :param start: First label position to keep.
    :param end: Position after the last label to keep (exclusive).
    :returns: A :class:`SubLTree` term for ``annotate()`` / ``filter()``.
    """
    return SubLTree(value, start, end)


def subpath(value: LTreeArg, offset: int, length: int | None = None) -> Subpath:
    """``subpath(value, offset[, length])`` — path starting at an offset.

    :param value: ltree expression (field name, ``F()``, or term).
    :param offset: First label position (0-based, or negative from the end).
    :param length: Optional maximum number of labels to keep.
    :returns: A :class:`Subpath` term for ``annotate()`` / ``filter()``.
    """
    return Subpath(value, offset, length)


def lca(first: LTreeArg, *rest: LTreeArg) -> Lca:
    """``lca(first, ...)`` — longest common ancestor of 2–8 ltree paths.

    :param first: First ltree expression (field name, ``F()``, or term).
    :param rest: Further ltree paths; plain ``str`` values are literal paths,
        column references go through ``F()``.
    :returns: An :class:`Lca` term for ``annotate()`` / ``filter()``.
    :raises ValueError: When the total number of paths is not 2–8.
    """
    return Lca(first, *rest)


def ltree2text(value: LTreeArg) -> LTree2Text:
    """``ltree2text(value)`` — the ltree path as text.

    :param value: ltree expression (field name, ``F()``, or term).
    :returns: A :class:`LTree2Text` term for ``annotate()`` / ``filter()``.
    """
    return LTree2Text(value)


def text2ltree(value: LTreeArg) -> Text2LTree:
    """``text2ltree(value)`` — parse a text value as an ltree path.

    :param value: text expression (field name, ``F()``, or term; a constant
        goes through ``ValueWrapper``).
    :returns: A :class:`Text2LTree` term for ``annotate()`` / ``filter()``.
    """
    return Text2LTree(value)


__all__ = [
    "LTree2Text",
    "Lca",
    "NLevel",
    "SubLTree",
    "Subpath",
    "Text2LTree",
    "lca",
    "ltree2text",
    "nlevel",
    "subltree",
    "subpath",
    "text2ltree",
]
