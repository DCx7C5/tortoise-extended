# pg_trgm

PostgreSQL `pg_trgm` trigram similarity: QuerySet filters, `annotate()` builders and the
`TrigramIndex` index type for text-backed columns.

Requires `CREATE EXTENSION IF NOT EXISTS pg_trgm;` — `ensure_extensions()` creates it.

## Filter operators

The trigram filters are merged over the standard Tortoise filter map (never replacing it) for
text-backed columns only: tortoise `TextField` / `CharField`, `tortoise_extended.fields.char.CharField`,
`CitextField` and `URLField`. `CharEnumFieldInstance` inherits tortoise `CharField` so it matches too
(its column is text-backed; the filter value encoder is an identity passthrough so a pattern is
never coerced into an enum member). `PathField`, `LTreeField` and the vector fields are excluded.

The boolean operators compare against the session GUC thresholds (`pg_trgm.similarity_threshold`
default `0.3`, `pg_trgm.word_similarity_threshold` default `0.6`,
`pg_trgm.strict_word_similarity_threshold` default `0.5`):

```python
from tortoise_extended import CitextField  # any text-backed column works

# Similarity above the session threshold
docs = await Document.filter(title__trigram_similarity="postgres")

# Word similarity: the whole of the field vs the best extent of the pattern
docs = await Document.filter(title__word_similarity="trigram search")

# Commutator (pattern contained in the column): pattern <% column
docs = await Document.filter(title__word_similarity_commutator="trigram")

# Strict word similarity: the matched extent must span whole words
docs = await Document.filter(title__strict_word_similarity="trigram search")
```

The five distance operators return `1 - similarity` in the range 0–1 (smaller is more similar) and
are compared with `<=`. A plain pattern string uses the default threshold `1.0` (every non-null
row); pass `[pattern, threshold]` for an explicit cutoff:

```python
docs = await Document.filter(title__similarity_distance=["postgres", 0.7])
docs = await Document.filter(title__word_similarity_distance=["postgres", 0.8])
docs = await Document.filter(title__word_similarity_distance_commutator=["postgres", 0.8])
docs = await Document.filter(title__strict_word_similarity_distance=["postgres", 0.8])
docs = await Document.filter(
    title__strict_word_similarity_distance_commutator=["postgres", 0.8]
)
```

| Filter suffix | SQL operator | pg_trgm function | Value |
|---------------|--------------|------------------|-------|
| `__trigram_similarity` | `%` | `similarity_op` | pattern string |
| `__word_similarity` | `<%` | `word_similarity_op` | pattern string |
| `__word_similarity_commutator` | `%>` | `word_similarity_commutator_op` | pattern string |
| `__strict_word_similarity` | `<<%` | `strict_word_similarity_op` | pattern string |
| `__similarity_distance` | `<->` | `similarity_dist` | pattern or `[pattern, threshold]` |
| `__word_similarity_distance` | `<<->` | `word_similarity_dist_op` | pattern or `[pattern, threshold]` |
| `__word_similarity_distance_commutator` | `<->>` | `word_similarity_dist_commutator_op` | pattern or `[pattern, threshold]` |
| `__strict_word_similarity_distance` | `<<<->` | `strict_word_similarity_dist_op` | pattern or `[pattern, threshold]` |
| `__strict_word_similarity_distance_commutator` | `<->>>` | `strict_word_similarity_dist_commutator_op` | pattern or `[pattern, threshold]` |

A compound `[pattern, threshold]` value on one of the four boolean filters raises `ValueError`
naming the distance filter (or `similarity()` annotation) that carries an explicit threshold.

## Annotate builders

The numeric builders wrap pg_trgm's functions as pypika terms usable in `QuerySet.annotate()`
and `filter()` — never bare strings. The first argument is a value expression (a plain `str` is
a column name, a term / `F()` / `ValueWrapper` passes through); the pattern argument of
`similarity` / `word_similarity` / `strict_word_similarity` is a plain `str` literal or a term:

```python
from tortoise_extended import show_trgm, similarity, strict_word_similarity, word_similarity

rows = (
    await Document.annotate(score=similarity("title", "postgres trigram"))
    .filter(score__gte=0.3)
    .order_by("-score")
    .limit(10)
)

rows = await Document.annotate(grams=show_trgm("title")).values("title", "grams")
```

| Builder | SQL function | Result |
|---------|--------------|--------|
| `similarity(value, pattern)` | `similarity()` | `real` 0–1, symmetric |
| `word_similarity(value, pattern)` | `word_similarity()` | `real` 0–1, whole value vs best extent of pattern |
| `strict_word_similarity(value, pattern)` | `strict_word_similarity()` | `real` 0–1, whole-word extents |
| `show_trgm(value)` | `show_trgm()` | `text[]` trigram set |

`word_similarity` / `strict_word_similarity` are asymmetric: `word_similarity('word', 'two words')`
is `0.8`, the reverse is `0.4`. `similarity` is the symmetric whole-string measure.

## TrigramIndex

GIN or GiST trigram index for PostgreSQL text columns, registered on `tortoise.indexes` at import
time (`from tortoise_extended import TrigramIndex`).

```python
from tortoise import fields, models
from tortoise_extended import TrigramIndex


class Document(models.Model):
    title = fields.CharField(max_length=255)
    body = fields.TextField()

    class Meta:
        table = "documents"
        indexes = [
            TrigramIndex(fields=("title",), method="gin"),
            TrigramIndex(fields=("body",), method="gist", name="docs_body_trgm"),
        ]
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `fields` | `tuple[str, ...]` / `list[str]` | — | Columns to index; the operator class is appended to each |
| `name` | `str \| None` | auto | Custom index name |
| `method` | `"gin"` \| `"gist"` | `"gin"` | Access method → operator class (`gin_trgm_ops` / `gist_trgm_ops`) |

Generated DDL:

```sql
CREATE INDEX "gin_documents_title_…" ON "documents" USING gin ("title" gin_trgm_ops);
```

`method="gin"` serves the `%` / `<%` / `%>` / `<<%` similarity filters (builds slower and larger,
queries faster); `method="gist"` is smaller and cheaper to build and supports KNN distance
ordering (`<->`), at the cost of slower similarity scans. An invalid `method` raises
`IndexDefinitionError`, as does a non-PostgreSQL dialect.

## See also

- [Indexes](indexes.md) — `HNSWIndex`, `IVFFlatIndex`, `GiSTIndex`, `TrigramIndex`
- [Graph Filters](graph-filters.md) — the pgvector/bit distance filters (the same filter +
  comparator split)
- [Full-Text Search](full-text-search.md) — the upstream `TSVectorField` path for ranked search
