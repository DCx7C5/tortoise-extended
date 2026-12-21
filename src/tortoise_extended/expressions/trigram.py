"""pg_trgm similarity annotate builders for tortoise-orm.

``pg_trgm``'s numeric functions let a query rank or threshold rows by trigram
similarity directly:

    similarity('word', 'two words')          -- 0.8   trigram similarity
    word_similarity('word', 'two words')     -- 0.8   whole arg 1 vs best extent of arg 2
    strict_word_similarity('word', 'two words') -- 0.571  same, whole-word extents
    show_trgm('word')                        -- text[]  trigram set

The builders below wrap each function as a Tortoise ``Function`` expression
returning a pypika term usable in ``QuerySet.annotate()`` and ``filter()``
(the same contract as :mod:`tortoise_extended.expressions.pgcrypto` and
:mod:`tortoise_extended.expressions.windows` — never a bare string)::

    from tortoise_extended import similarity

    rows = (
        await Document.annotate(score=similarity("title", "postgres trigram"))
        .filter(score__gte=0.3)
        .order_by("-score")
        .limit(10)
    )

Argument contract:

- the **first** argument is the value expression — a plain ``str`` is a column
  name resolved by Tortoise, and a pypika term / ``F()`` / ``ValueWrapper`` is
  used verbatim (wrap a literal in ``ValueWrapper`` to call the function on a
  constant);
- the **second** argument of ``similarity`` / ``word_similarity`` /
  ``strict_word_similarity`` is the pattern — a plain ``str`` becomes a quoted
  SQL string literal, and any term / ``F()`` passes through (so column-vs-column
  comparison works);
- ``show_trgm`` takes one value argument under the first-argument rule.

The string forms are asymmetric: ``word_similarity(a, b)`` / ``strict_word_similarity(a, b)``
measure the whole of ``a`` against the most similar continuous extent of ``b``
(``word_similarity('word', 'two words')`` is 0.8, the reverse is 0.4). The
symmetric whole-string measure is ``similarity``.

For the boolean threshold operators (``%``, ``<%``, ``%>``, ``<<%``) and the
distance operators (``<->`` …) with ``<=`` thresholds, use the QuerySet filters
in :mod:`tortoise_extended.expressions.trigram_filters`.
"""

from typing import TypeAlias

from pypika_tortoise.terms import Term, ValueWrapper
from pypika_tortoise.terms import Function as PypikaFunction
from tortoise.expressions import CombinedExpression, Expression, F, Function

# A value argument to a pg_trgm function: a field name, an ``F()`` reference,
# a combined/plain expression, or a raw pypika term.
TrigramArg: TypeAlias = str | F | CombinedExpression | Function | Term


def _pattern_term(pattern: TrigramArg) -> Term | Expression:
    """Render a pattern argument: a plain ``str`` becomes a quoted literal.

    Any term or expression passes through unchanged (a ``str`` passed as a
    Tortoise default value would otherwise render as a bare identifier).
    """
    return ValueWrapper(pattern) if isinstance(pattern, str) else pattern


class _SimilarityFunction(PypikaFunction):
    """pypika term emitting ``similarity(<text>, <text>)``."""

    def __init__(self, value: Term, pattern: Term) -> None:
        super().__init__("SIMILARITY", value, pattern)


class _WordSimilarityFunction(PypikaFunction):
    """pypika term emitting ``word_similarity(<text>, <text>)``."""

    def __init__(self, value: Term, pattern: Term) -> None:
        super().__init__("WORD_SIMILARITY", value, pattern)


class _StrictWordSimilarityFunction(PypikaFunction):
    """pypika term emitting ``strict_word_similarity(<text>, <text>)``."""

    def __init__(self, value: Term, pattern: Term) -> None:
        super().__init__("STRICT_WORD_SIMILARITY", value, pattern)


class _ShowTrgmFunction(PypikaFunction):
    """pypika term emitting ``show_trgm(<text>)``."""

    def __init__(self, value: Term) -> None:
        super().__init__("SHOW_TRGM", value)


class Similarity(Function):
    """pg_trgm ``similarity(<text>, <text>)`` — trigram similarity in 0..1.

    Symmetric whole-string trigram similarity. Higher is more similar; compare
    with ``__gte`` on an annotation, or let the ``%`` filter
    (``__trigram_similarity``) apply the session threshold in an indexable
    form.

    Args:
        value: The value expression (a field name, ``F()``, or term).
        pattern: The pattern — a plain ``str`` is rendered as a SQL string
            literal; a term or ``F()`` passes through.

    Returns:
        ``real`` in 0..1.
    """

    database_func = _SimilarityFunction

    def __init__(self, value: TrigramArg, pattern: TrigramArg) -> None:
        super().__init__(value, _pattern_term(pattern))


class WordSimilarity(Function):
    """pg_trgm ``word_similarity(<text>, <text>)`` — best-extent similarity.

    Measures the whole of *value* against the most similar continuous extent
    of *pattern* (so ``word_similarity("title", "postgres")`` scores a title
    containing "postgresql" highly). Asymmetric: swap the arguments for the
    other direction.

    Args:
        value: The value expression (a field name, ``F()``, or term).
        pattern: The pattern — a plain ``str`` is rendered as a SQL string
            literal; a term or ``F()`` passes through.

    Returns:
        ``real`` in 0..1.
    """

    database_func = _WordSimilarityFunction

    def __init__(self, value: TrigramArg, pattern: TrigramArg) -> None:
        super().__init__(value, _pattern_term(pattern))


class StrictWordSimilarity(Function):
    """pg_trgm ``strict_word_similarity(<text>, <text>)`` — whole-word extent.

    As :class:`WordSimilarity`, but the matched extent of *pattern* must span
    whole words.

    Args:
        value: The value expression (a field name, ``F()``, or term).
        pattern: The pattern — a plain ``str`` is rendered as a SQL string
            literal; a term or ``F()`` passes through.

    Returns:
        ``real`` in 0..1.
    """

    database_func = _StrictWordSimilarityFunction

    def __init__(self, value: TrigramArg, pattern: TrigramArg) -> None:
        super().__init__(value, _pattern_term(pattern))


class ShowTrgm(Function):
    """pg_trgm ``show_trgm(<text>)`` — the trigram set of a text value.

    Returns a ``text[]`` of the padded trigrams pg_trgm derives from the text;
    mainly useful to inspect why two strings score the way they do.

    Args:
        value: The value expression (a field name, ``F()``, or term). Wrap a
            literal string in ``ValueWrapper``.

    Returns:
        ``text[]``.
    """

    database_func = _ShowTrgmFunction

    def __init__(self, value: TrigramArg) -> None:
        super().__init__(value)


def similarity(value: TrigramArg, pattern: TrigramArg) -> Similarity:
    """``similarity(value, pattern)`` — pg_trgm whole-string similarity term.

    :param value: Value expression (field name, ``F()``, or term).
    :param pattern: Pattern — plain ``str`` literal, or a term.
    :returns: A :class:`Similarity` term for ``annotate()`` / ``filter()``.
    """
    return Similarity(value, pattern)


def word_similarity(value: TrigramArg, pattern: TrigramArg) -> WordSimilarity:
    """``word_similarity(value, pattern)`` — best-extent similarity term.

    :param value: Value expression (field name, ``F()``, or term).
    :param pattern: Pattern — plain ``str`` literal, or a term.
    :returns: A :class:`WordSimilarity` term for ``annotate()`` / ``filter()``.
    """
    return WordSimilarity(value, pattern)


def strict_word_similarity(
    value: TrigramArg, pattern: TrigramArg
) -> StrictWordSimilarity:
    """``strict_word_similarity(value, pattern)`` — whole-word extent term.

    :param value: Value expression (field name, ``F()``, or term).
    :param pattern: Pattern — plain ``str`` literal, or a term.
    :returns: A :class:`StrictWordSimilarity` term for ``annotate()`` / ``filter()``.
    """
    return StrictWordSimilarity(value, pattern)


def show_trgm(value: TrigramArg) -> ShowTrgm:
    """``show_trgm(value)`` — the trigram set of a text value.

    :param value: Value expression (field name, ``F()``, or term).
    :returns: A :class:`ShowTrgm` term for ``annotate()``.
    """
    return ShowTrgm(value)


__all__ = [
    "ShowTrgm",
    "Similarity",
    "StrictWordSimilarity",
    "WordSimilarity",
    "show_trgm",
    "similarity",
    "strict_word_similarity",
    "word_similarity",
]
