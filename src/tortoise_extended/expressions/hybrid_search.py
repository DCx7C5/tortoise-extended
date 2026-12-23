"""Hybrid search combining vector similarity and full-text search.

Provides weighted scoring that blends pgvector distance operators
with PostgreSQL full-text search ranking.

Soft-delete aware: when the model projects a ``deleted_at`` column — as a
field of that name, or as another field mapped onto it
(``removed_at = fields.DatetimeField(source_field="deleted_at")``) — both
search branches additionally require ``t.<column> IS NULL``, so soft-deleted
rows are never returned: the same visibility rule ``SoftDeleteQuerySet``
applies to ordinary queries. Models without the column generate unchanged SQL.

Namespace aware: pass ``namespace=...`` to scope both search branches to a
tenant. When the model projects a ``namespace`` column (a field of that name,
or another field mapped onto it via ``source_field="namespace"``), both
branches add a parameterized ``t.<column> = $N`` predicate; a model without
the column keeps the exact SQL it generated before. A blank namespace raises
``HybridSearchError``.

General filters: pass ``filters={...}`` to :meth:`HybridSearch.search` to add
parameterized equality / ``__in`` predicates on model fields. Keys are model
field names (validated against ``model._meta.fields_map``, resolved to their
projected column); a scalar value emits ``t."<column>" = $N`` (``IS NULL`` for
``None`` so NULL comparisons stay NULL-safe), a tuple/list (or an explicit
``"<field>__in"`` key) emits ``t."<column>" IN ($N, ...)``. No raw SQL
fragments are accepted, ``None`` inside an ``__in`` sequence is rejected, and
any other ``__`` operator or unknown field raises ``HybridSearchError``. When
``filters`` is omitted or empty the emitted SQL is byte-identical to before.

Usage (illustrative; needs async context + configured DB)::

    from tortoise_extended.expressions.hybrid_search import HybridSearch

    search = HybridSearch(
        model=Entity,
        vector_field="embedding",
        text_field="description",
    )

    results = await search.search(
        query_vector=[0.1, 0.2, ...],
        query_text="machine learning",
    )
"""

from collections.abc import Mapping
from datetime import date, datetime, time
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple, cast
from uuid import UUID

from tortoise import connections

from tortoise_extended._quote import quote_ident, quote_literal
from tortoise_extended._types import RowMapping
from tortoise_extended.exceptions import HybridSearchError
from tortoise_extended.expressions._edge_filter import live_predicate as _live_predicate
from tortoise_extended.expressions._edge_filter import (
    namespace_column as _namespace_column,
)
from tortoise_extended.expressions._edge_filter import (
    namespace_predicate as _namespace_predicate,
)
from tortoise_extended.expressions._soft_delete import (
    soft_delete_column as _soft_delete_column,
)

if TYPE_CHECKING:
    from tortoise.models import Model

from tortoise_extended.expressions.graph_filters import vector_encoder

type HybridFilterScalar = (
    str | int | float | bool | bytes | None | datetime | date | time | Decimal | UUID
)
"""A scalar accepted as a general filter value (PostgreSQL wire-compatible)."""

type HybridFilterSequence = list[HybridFilterScalar] | tuple[HybridFilterScalar, ...]
"""A non-empty membership list; ``None`` items are rejected."""

type HybridFilters = Mapping[str, HybridFilterScalar | HybridFilterSequence]
"""General filter mapping: model field name -> equality or ``__in`` operand.

Keys are model field names (not column names, not SQL fragments). A scalar value
is an equality predicate; a tuple/list value (or a ``"<field>__in"`` key) is an
``__in`` membership predicate. No other operator suffix is accepted.
"""

_FILTER_SCALAR_TYPES: tuple[
    type[str | int | float | bool | bytes | datetime | date | time | Decimal | UUID],
    ...,
] = (
    str,
    int,
    float,
    bool,
    bytes,
    datetime,
    date,
    time,
    Decimal,
    UUID,
)


def _validate_filter_scalar(
    value: HybridFilterScalar, *, raw_key: str, allow_none: bool
) -> None:
    """Reject a filter value that cannot be bound as a SQL scalar parameter."""
    if value is None:
        if allow_none:
            return
        raise HybridSearchError(
            f"Filter {raw_key!r} does not accept None inside an __in sequence; "
            "use a separate equality filter with None for IS NULL."
        )
    if not isinstance(value, _FILTER_SCALAR_TYPES):
        raise HybridSearchError(
            f"Unsupported filter value for {raw_key!r}: "
            f"{type(value).__name__}; pass a scalar or a list/tuple of scalars."
        )


class _FilterTerm(NamedTuple):
    """One validated filter term: model field, projected column, operands."""

    field_name: str
    column: str
    membership: bool
    values: tuple[HybridFilterScalar, ...]


def _parse_filter_terms(
    model: type[Model], filters: HybridFilters | None
) -> list[_FilterTerm]:
    """Validate *filters* against *model* and return normalized terms."""
    if not filters:
        return []
    fields_map = model._meta.fields_map
    projection = model._meta.fields_db_projection
    terms: list[_FilterTerm] = []
    for raw_key, raw_value in filters.items():
        if not raw_key:
            raise HybridSearchError(
                f"Filter keys must be non-empty model field names; got {raw_key!r}."
            )
        membership = False
        field_name = raw_key
        if "__" in raw_key:
            field_name, _, operator = raw_key.rpartition("__")
            if not field_name:
                raise HybridSearchError(
                    f"Filter key {raw_key!r} is missing a field name."
                )
            if operator != "in":
                raise HybridSearchError(
                    f"Unsupported filter operator {operator!r} in {raw_key!r}; "
                    "only equality and '__in' are supported."
                )
            membership = True
        if field_name not in fields_map:
            raise HybridSearchError(
                f"Unknown filter field {field_name!r} on {model.__name__}; "
                f"expected one of {', '.join(sorted(fields_map))}."
            )
        if field_name not in projection:
            raise HybridSearchError(
                f"Filter field {field_name!r} on {model.__name__} projects no column."
            )
        column = projection[field_name]
        value = raw_value
        if membership or isinstance(value, (list, tuple)):
            if not isinstance(value, (list, tuple)):
                raise HybridSearchError(
                    f"Filter {raw_key!r} needs a list/tuple of values for __in; "
                    f"got {type(value).__name__}."
                )
            if not value:
                raise HybridSearchError(
                    f"Filter {raw_key!r} needs at least one value for __in."
                )
            for item in value:
                _validate_filter_scalar(item, raw_key=raw_key, allow_none=False)
            terms.append(_FilterTerm(field_name, column, True, tuple(value)))
            continue
        _validate_filter_scalar(value, raw_key=raw_key, allow_none=True)
        terms.append(_FilterTerm(field_name, column, False, (value,)))
    return terms


def build_hybrid_filter_predicates(
    model: type[Model],
    filters: HybridFilters | None,
    *,
    start_index: int,
) -> tuple[str, list[HybridFilterScalar]]:
    """Compile general *filters* into parameterized ``AND`` predicates.

    Args:
        model: The model the statement selects from; keys must name one of its
            fields (``model._meta.fields_map``) and resolve through
            ``model._meta.fields_db_projection``.
        filters: Mapping of model field name to an equality scalar, or a
            tuple/list (or ``"<field>__in"`` key) for an ``__in`` predicate.
            ``None`` or an empty mapping returns no predicates and no params.
        start_index: First positional ``$N`` placeholder number to use.

    Returns:
        ``(predicate_sql, params)`` where *predicate_sql* is the clauses joined
        with ``AND`` (no leading ``AND``; empty string when nothing applies) and
        *params* are bound in placeholder order. Values are never interpolated
        into SQL text.

    Raises:
        HybridSearchError: If a field is unknown, an operator other than
            ``__in`` is used, a membership list is empty or contains ``None``,
            or a value is not a supported scalar.
    """
    terms = _parse_filter_terms(model, filters)
    clauses: list[str] = []
    params: list[HybridFilterScalar] = []
    index = start_index
    for term in terms:
        column = quote_ident(term.column)
        if term.membership:
            placeholders: list[str] = []
            for item in term.values:
                placeholders.append(f"${index}")
                params.append(item)
                index += 1
            clauses.append(f"t.{column} IN ({', '.join(placeholders)})")
            continue
        single = term.values[0]
        if single is None:
            clauses.append(f"t.{column} IS NULL")
            continue
        clauses.append(f"t.{column} = ${index}")
        params.append(single)
        index += 1
    return " AND ".join(clauses), params


def hybrid_filter_matches(
    model: type[Model], instance: Model, filters: HybridFilters | None
) -> bool:
    """Return whether a hydrated *instance* satisfies general *filters*.

    Evaluates the same contract as :func:`build_hybrid_filter_predicates` in
    Python against model field attributes — used by
    :class:`~tortoise_extended.expressions.hybrid_retriever.HybridRetriever`
    so graph-branch results respect filters the composed graph builders cannot
    push into SQL. *filters* is validated against *model* (same errors as the
    SQL compiler).

    A field missing from ``instance.__dict__`` (partial/deferred instance that
    never loaded the column) does not satisfy any filter term — the hit is
    excluded instead of reading the class-level ``Field`` or treating the
    missing value as SQL ``NULL``.
    """
    for term in _parse_filter_terms(model, filters):
        if term.field_name not in instance.__dict__:
            return False
        attribute = cast(HybridFilterScalar, getattr(instance, term.field_name))
        if term.membership:
            if attribute not in term.values:
                return False
        elif attribute != term.values[0]:
            return False
    return True


class HybridSearch:
    """Combined vector similarity + full-text search with weighted scoring.

    Blends pgvector distance operators with PostgreSQL ``ts_rank_cd``
    to produce a single relevance score. Useful for RAG pipelines where
    both semantic similarity and keyword matching matter.

    Soft-delete aware: a model that projects a ``deleted_at`` column — as a
    field of that name, or as another field mapped onto it
    (``removed_at = fields.DatetimeField(source_field="deleted_at")``) —
    has soft-deleted rows excluded from both the combined and the
    vector-only branch (``t.<column> IS NULL``), matching
    ``SoftDeleteQuerySet``. Models without the column generate unchanged
    SQL.

    :param model: The Tortoise ORM model to search.
    :param vector_field: Name of the VectorField column.
    :param text_field: Name of the TextField for FTS (stored as tsvector).
    :param tsvector_field: Name of the tsvector column (default: ``{text_field}_tsv``).
    :param distance_metric: ``"cosine"``, ``"l2"``, or ``"inner_product"``.
    :param vector_weight: Weight for vector similarity (default: 0.7).
    :param text_weight: Weight for text ranking (default: 0.3).
    :param fts_language: PostgreSQL text-search configuration name for FTS
        ranking (default: ``"english"``).  Must be a valid PostgreSQL
        ``regconfig`` value (e.g. ``"simple"``, ``"english"``,
        ``"spanish"``).
    :param namespace: Optional tenant namespace. When given and the model
        projects a ``namespace`` column, both search branches add a
        parameterized ``t.<column> = $N`` predicate; models without the
        column keep the exact SQL they generated before. A blank namespace
        raises ``HybridSearchError``.
    :raises HybridSearchError: If ``distance_metric`` is unsupported,
        ``vector_field``/``text_field`` is not declared on the model, or
        ``namespace`` is blank.

    Usage (illustrative; needs async context + configured DB)::

        search = HybridSearch(
            model=Entity,
            vector_field="embedding",
            text_field="description",
            vector_weight=0.7,
            text_weight=0.3,
        )

        results = await search.search(
            query_vector=[0.1, 0.2, ...],
            query_text="machine learning framework",
            max_results=20,
        )

        for r in results:
            print(f"{r['name']}: score={r['combined_score']:.3f}")
    """

    _METRICS: tuple[str, ...] = ("cosine", "l2", "inner_product")

    _FTS_LANGUAGES: frozenset[str] = frozenset(
        {
            "arabic",
            "armenian",
            "basque",
            "catalan",
            "danish",
            "dutch",
            "english",
            "finnish",
            "french",
            "german",
            "greek",
            "hindi",
            "hungarian",
            "indonesian",
            "irish",
            "italian",
            "lithuanian",
            "nepali",
            "norwegian",
            "portuguese",
            "romanian",
            "russian",
            "serbian",
            "simple",
            "spanish",
            "swedish",
            "turkish",
            "yiddish",
        }
    )
    """Built-in PostgreSQL ``regconfig`` names.

    Users who register custom text-search configurations via
    ``CREATE TEXT SEARCH CONFIGURATION`` must extend this set in a
    subclass or contribute an upstream PR — the constructor rejects
    any value not in this allowlist to prevent regressconfig injection.
    """

    def __init__(
        self,
        model: type[Model],
        vector_field: str = "embedding",
        text_field: str = "description",
        tsvector_field: str | None = None,
        distance_metric: str = "cosine",
        vector_weight: float = 0.7,
        text_weight: float = 0.3,
        fts_language: str = "english",
        namespace: str | None = None,
    ) -> None:
        if distance_metric not in self._METRICS:
            raise HybridSearchError(
                f"Unsupported distance_metric {distance_metric!r}; "
                f"expected one of {', '.join(self._METRICS)}"
            )
        if fts_language not in self._FTS_LANGUAGES:
            raise HybridSearchError(
                f"Unsupported fts_language {fts_language!r}; "
                f"expected one of {', '.join(sorted(self._FTS_LANGUAGES))}"
            )
        if namespace is not None and not namespace.strip():
            raise HybridSearchError(
                f"namespace must be a non-empty string; got {namespace!r}"
            )
        fields_map = model._meta.fields_map
        for name in (vector_field, text_field):
            if name not in fields_map:
                raise HybridSearchError(
                    f"Unknown search field {name!r} on {model.__name__}; "
                    f"expected one of {', '.join(sorted(fields_map))}"
                )
        resolved_tsvector = tsvector_field or f"{text_field}_tsv"
        self.model = model
        self.vector_field = vector_field
        self.text_field = text_field
        self.tsvector_field = resolved_tsvector
        self.distance_metric = distance_metric
        self.vector_weight = vector_weight
        self.text_weight = text_weight
        self.fts_language = fts_language
        # Quoted once at construction so every SQL block interpolates only
        # quote_ident()-wrapped identifiers (never raw caller input).
        self._table = quote_ident(model._meta.db_table)
        self._vector_field = quote_ident(vector_field)
        self._tsvector_field = quote_ident(resolved_tsvector)
        self._fts_lang = quote_literal(fts_language)
        # Soft-delete awareness: the projected column decides, so a renamed
        # field mapped onto ``deleted_at`` is filtered like the ordinary field
        # and a model that projects no such column keeps the exact SQL it
        # generated before this check existed.
        delete_column = _soft_delete_column(model)
        self._live_predicate = (
            _live_predicate("t", delete_column) if delete_column is not None else None
        )
        # Namespace scoping keys on the projected column: a model that
        # declares no ``namespace`` column keeps the exact SQL emitted before.
        self.namespace = namespace
        self._namespace_column = _namespace_column(model)

    def _distance_sql(self, field: str, param_index: int) -> str:
        """Generate a distance SQL expression for the selected metric.

        The query vector is referenced as ``${param_index}::vector`` so it is
        bound as a query parameter rather than interpolated into the SQL text.
        The *field* identifier is double-quoted before interpolation.
        """
        field = quote_ident(field)
        if self.distance_metric == "cosine":
            return f"({field} <=> ${param_index}::vector)"
        if self.distance_metric == "l2":
            return f"({field} <-> ${param_index}::vector)"
        return f"((-1) * ({field} <#> ${param_index}::vector))"

    def _threshold_op(self) -> str:
        """Return the min-distance comparison operator for the metric.

        ``l2``/``cosine`` distances are smaller-is-better, so the threshold
        caps the distance (``<=``). For ``inner_product`` the distance
        expression is the positive inner product, which is larger-is-better,
        so the threshold is a floor (``>=``).
        """
        return ">=" if self.distance_metric == "inner_product" else "<="

    def _similarity_sql(self, distance_expr: str) -> str:
        """Generate a normalized similarity expression (higher = more similar).

        ``1 / (1 + dist)`` bounds the vector component to ``(0, 1]`` for
        ``l2``/``cosine`` distances instead of assuming ``distance ∈ [0, 1]``
        (cosine distance reaches 2 and l2 is unbounded). For
        ``inner_product`` the distance expression is already the positive
        inner product (larger = more similar), so a monotone increasing
        logistic-like transform is used instead.
        """
        if self.distance_metric == "inner_product":
            return f"({distance_expr}) / (1.0 + abs({distance_expr}))"
        return f"1.0 / (1.0 + ({distance_expr}))"

    @staticmethod
    async def _execute(sql: str, params: list[HybridFilterScalar]) -> list[RowMapping]:
        """Run a parameterized query on the default connection.

        :param sql: SQL statement.
        :param params: Query parameters.
        :returns: Result rows as dicts.
        """
        conn = connections.get("default")
        _, results = await conn.execute_query(sql, params)
        return [cast(RowMapping, dict(r)) for r in results]

    async def search(
        self,
        query_vector: list[float] | str,
        query_text: str | None = None,
        max_results: int = 20,
        min_distance: float | None = None,
        *,
        filters: HybridFilters | None = None,
    ) -> list[RowMapping]:
        """Execute hybrid search with weighted scoring.

        :param query_vector: Query embedding (list of floats or pgvector string).
            A string is passed as a pgvector literal (``"[0.1,0.2]"``), without
            surrounding SQL quotes.
        :param query_text: Text query for FTS (None = vector-only search).
        :param max_results: Maximum results to return.
        :param min_distance: Minimum distance threshold (None = no filter).
        :param filters: Optional general filters applied to both branches as
            parameterized predicates. Keys are model field names (validated
            against ``model._meta.fields_map``); a scalar is an equality
            predicate (``None`` becomes ``IS NULL``), a tuple/list (or a
            ``"<field>__in"`` key) is an ``__in`` predicate with ``None``
            members rejected. Other ``__`` operators and unknown fields raise
            ``HybridSearchError``. Omitted/empty leaves the SQL unchanged.
        :returns: List of dicts with model fields + score metadata.
        :raises HybridSearchError: If a filter key names an unknown field,
            uses an unsupported operator, or carries an invalid value.
        """
        table = self._table
        vf = self._vector_field
        tsv = self._tsvector_field
        live_filter = (
            f"\n                AND {self._live_predicate}"
            if self._live_predicate is not None
            else ""
        )
        if isinstance(query_vector, str):
            vector_literal = query_vector.strip().strip("'\"")
        else:
            vector_literal = vector_encoder(query_vector)

        namespace_column = (
            self._namespace_column if self.namespace is not None else None
        )
        params: list[HybridFilterScalar]
        if query_text and self.text_weight > 0:
            # Combined score: weighted vector + text ranking.
            # $1 = vector literal, $2 = query_text, $3 = max_results,
            # $4 = vector_weight, $5 = text_weight,
            # $6 = min_distance (only when a threshold is set),
            # then the namespace value when scoping applies, then any filters.
            params = [
                vector_literal,
                query_text,
                max_results,
                self.vector_weight,
                self.text_weight,
            ]
            next_index = 6
            distance_expr = self._distance_sql(self.vector_field, 1)
            threshold_op = self._threshold_op()
            if min_distance is not None:
                distance_filter = f"AND ({distance_expr}) {threshold_op} ${next_index}"
                params.append(min_distance)
                next_index += 1
            else:
                distance_filter = ""
            if namespace_column is not None:
                namespace_filter = f"\n                AND {_namespace_predicate('t', namespace_column, next_index)}"
                params.append(self.namespace)
                next_index += 1
            else:
                namespace_filter = ""
            filter_predicate, filter_params = build_hybrid_filter_predicates(
                self.model, filters, start_index=next_index
            )
            filter_clause = (
                f"\n                AND {filter_predicate}" if filter_predicate else ""
            )
            params.extend(filter_params)
            similarity = self._similarity_sql(distance_expr)
            sql = f"""
                SELECT
                    t.*,
                    {distance_expr} AS distance,
                    ts_rank_cd(t.{tsv}, plainto_tsquery({self._fts_lang}, $2)) AS text_score,
                    (
                        $4 * {similarity} +
                        $5 * ts_rank_cd(t.{tsv}, plainto_tsquery({self._fts_lang}, $2))
                    ) AS combined_score
                FROM {table} t
                WHERE t.{vf} IS NOT NULL{live_filter}{namespace_filter}{filter_clause}
                AND t.{tsv} IS NOT NULL
                {distance_filter}
                ORDER BY combined_score DESC
                LIMIT $3
            """
        else:
            # Vector-only search.
            # $1 = vector literal, $2 = max_results, $3 = min_distance,
            # then the namespace value when scoping applies, then any filters.
            params = [vector_literal, max_results]
            next_index = 3
            distance_expr = self._distance_sql(self.vector_field, 1)
            threshold_op = self._threshold_op()
            if min_distance is not None:
                distance_filter = f"AND ({distance_expr}) {threshold_op} ${next_index}"
                params.append(min_distance)
                next_index += 1
            else:
                distance_filter = ""
            if namespace_column is not None:
                namespace_filter = f"\n                AND {_namespace_predicate('t', namespace_column, next_index)}"
                params.append(self.namespace)
                next_index += 1
            else:
                namespace_filter = ""
            filter_predicate, filter_params = build_hybrid_filter_predicates(
                self.model, filters, start_index=next_index
            )
            filter_clause = (
                f"\n                AND {filter_predicate}" if filter_predicate else ""
            )
            params.extend(filter_params)
            similarity = self._similarity_sql(distance_expr)
            sql = f"""
                SELECT
                    t.*,
                    {distance_expr} AS distance,
                    0.0 AS text_score,
                    {similarity} AS combined_score
                FROM {table} t
                WHERE t.{vf} IS NOT NULL{live_filter}{namespace_filter}{filter_clause}
                {distance_filter}
                ORDER BY combined_score DESC
                LIMIT $2
            """

        return await self._execute(sql, params)
