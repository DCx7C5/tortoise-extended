# Hybrid Search

Combined vector similarity + full-text search with weighted scoring.

## Import

```python
from tortoise_extended import HybridSearch
```

## Constructor

```python
HybridSearch(
    model: type,
    vector_field: str = "embedding",
    text_field: str = "description",
    tsvector_field: str | None = None,
    distance_metric: str = "cosine",
    vector_weight: float = 0.7,
    text_weight: float = 0.3,
    fts_language: str = "english",
    namespace: str | None = None,
)
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `model` | `type` | Required | Tortoise ORM model |
| `vector_field` | `str` | `"embedding"` | VectorField column name |
| `text_field` | `str` | `"description"` | TextField for FTS |
| `tsvector_field` | `str \| None` | `None` | tsvector column (auto: `{text_field}_tsv`) |
| `distance_metric` | `str` | `"cosine"` | `"cosine"`, `"l2"`, or `"inner_product"` |
| `vector_weight` | `float` | `0.7` | Weight for vector similarity |
| `text_weight` | `float` | `0.3` | Weight for text ranking |
| `fts_language` | `str` | `"english"` | Text-search configuration; must be in the built-in regconfig allowlist (subclass to extend it — the constructor refuses unknown values to prevent regconfig injection) |
| `namespace` | `str \| None` | `None` | Optional tenant namespace; when set and the model projects a `namespace` column, both branches add a parameterized `t.<column> = $N` predicate. A blank value raises `HybridSearchError` |

## Methods

### search

```python
await search.search(
    query_vector: list[float] | str,
    query_text: str | None = None,
    max_results: int = 20,
    min_distance: float | None = None,
    *,
    filters: Mapping[str, Any] | None = None,
) -> list[RowMapping]
```

Execute hybrid search. Returns list of row dicts with model fields + score metadata.

### General filters

`filters` is a mapping of **model field names** to filter operands. Keys are validated
against `model._meta.fields_map` and resolved to their projected column; values are
never interpolated into SQL:

| Form | SQL |
|------|-----|
| scalar (`{"name": "alice"}`) | `t."name" = $N` |
| `None` (`{"name": None}`) | `t."name" IS NULL` |
| tuple/list (`{"name": ["a", "b"]}`) | `t."name" IN ($N, $N+1)` |
| explicit operator key (`{"name__in": ["a"]}`) | `t."name" IN ($N)` |

- Only equality and `__in` are supported; any other `__` operator (`name__gte`,
  `name__contains`, ...) and any unknown field raise `HybridSearchError`.
- An empty `__in` sequence, a `None` inside a sequence, and non-scalar values raise
  `HybridSearchError`; pass a separate `None` equality filter for `IS NULL`.
- `None` in an `__in` list is rejected because `x IN (..., NULL)` is never TRUE in SQL —
  use two filters or an explicit null check instead.
- Predicates are ANDed to both branches (combined and vector-only) after the
  namespace predicate, so placeholder numbering stays sequential (`$N` follows
  `min_distance` and `namespace` when present).
- Omitting `filters` (or passing `{}`) leaves the emitted SQL byte-identical to a call
  without it.
- A mapped field (`source_field=...`) filters on its projected column, e.g. a `tenant`
  field with `source_field="namespace"` emits `t."namespace" = $N`.

**Return fields:** All model columns + `distance`, `text_score`, `combined_score`.

## Usage

```python
from myapp.models import Entity
from tortoise_extended import HybridSearch

search = HybridSearch(
    model=Entity,
    vector_field="embedding",
    text_field="description",
    vector_weight=0.7,
    text_weight=0.3,
)

# Hybrid search
results = await search.search(
    query_vector=[0.1, 0.2, ...],
    query_text="machine learning framework",
    max_results=20,
)

for r in results:
    print(f"{r['name']}: score={r['combined_score']:.3f}")

# Vector-only search (no text)
results = await search.search(
    query_vector=[0.1, 0.2, ...],
    max_results=10,
)
```

## Requirements

- `vector` extension (pgvector)
- `pg_trgm` extension (optional, for fuzzy text search)
- tsvector column on the model (e.g., `description_tsv`)
- Text column must have a GIN index on the tsvector for performance

## Notes

- Scoring formula: `combined = vector_weight * similarity + text_weight * ts_rank_cd`, where
  `similarity = 1 / (1 + distance)` for `l2` and `cosine`, and `similarity = x / (1 + |x|)` for
  `inner_product` with `x` the positive inner product (a monotone transform, so it preserves the
  ordering)
- Distance metrics: cosine (0=identical, 2=opposite), l2 (0=identical), inner_product (higher=more similar)
- Raw SQL via `connections.get("default")` — requires initialized Tortoise ORM
- The `tsvector_field` must exist on the table (add via trigger or computed column)
- Soft-delete aware: when the model projects a `deleted_at` column, both the combined
  vector + FTS branch and the vector-only branch add `AND t.<column> IS NULL`, excluding
  soft-deleted rows the same way `SoftDeleteQuerySet` does. Both model shapes are covered —
  an ordinary `deleted_at` field (e.g. `SoftDeleteModel`) and a renamed field mapped onto the
  column (`removed_at = fields.DatetimeField(source_field="deleted_at")`). Models without a
  soft-delete column are unaffected and generate unchanged SQL.
- Namespace aware: pass `namespace=...` and, when the model projects a `namespace` column
  (field name or `source_field="namespace"`), both branches add a parameterized
  `AND t.<column> = $N` predicate. Models without the column keep their SQL byte-identical,
  and a blank namespace raises `HybridSearchError`.
- General filters: pass `filters={...}` (model field name -> scalar, tuple/list or
  `"<field>__in"` key) for parameterized equality / `__in` predicates on both branches.
  Unknown fields, other operators and invalid values raise `HybridSearchError`; omitting
  `filters` keeps the SQL byte-identical.

## Relationship to upstream full-text search

The `tsvector` column this class reads is the one `tortoise.contrib.postgres` builds for you:
`TSVectorField(source_fields=[...], config="english")` generates it with
`GENERATED ALWAYS AS (TO_TSVECTOR('english', COALESCE(...)) || ...) STORED`, and `GinIndex` indexes
it. `HybridSearch` keeps its own raw `ts_rank_cd` because it has to combine a text score and a
vector distance in one statement — but the column, the query builders and the ranking expressions
are all upstream, and a plain keyword-only search needs none of this class. See
[Full-Text Search](full-text-search.md) for those pieces and the four traps that make them look
broken.

## See also

- [Hybrid Retriever](hybrid-retriever.md) — composes this builder with the graph branches,
  fuses the scores and hydrates the fused keys in one call
- [Fusion](fusion.md) — RRF / weighted score fusion and reranking helpers over the returned rows
