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

## Methods

### search

```python
await search.search(
    query_vector: list[float] | str,
    query_text: str | None = None,
    max_results: int = 20,
    min_distance: float | None = None,
) -> list[RowMapping]
```

Execute hybrid search. Returns list of row dicts with model fields + score metadata.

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

## Relationship to upstream full-text search

The `tsvector` column this class reads is the one `tortoise.contrib.postgres` builds for you:
`TSVectorField(source_fields=[...], config="english")` generates it with
`GENERATED ALWAYS AS (TO_TSVECTOR('english', COALESCE(...)) || ...) STORED`, and `GinIndex` indexes
it. `HybridSearch` keeps its own raw `ts_rank_cd` because it has to combine a text score and a
vector distance in one statement — but the column, the query builders and the ranking expressions
are all upstream, and a plain keyword-only search needs none of this class. See
[Full-Text Search](full-text-search.md) for those pieces and the four traps that make them look
broken.
