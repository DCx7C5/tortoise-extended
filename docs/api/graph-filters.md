# Graph Filters

pgvector distance operators for Tortoise ORM query filters.

## Overview

The graph filters module provides six distance operators as `Comparator` subclasses that
integrate with pypika-tortoise's query builder: L1, L2, cosine and negated inner product for
`VectorField` / `SparseVectorField` columns, and Hamming / Jaccard for `BitVectorField`
(`bit`) columns. Operators are registered per column type — Hamming and Jaccard are not
available on `VectorField`.

## Operators

### L2Distance

Euclidean distance between vectors.

```python
from tortoise_extended import L2Distance
from pypika_tortoise import Table, ValueWrapper

t = Table("entities")
query = (
    PostgreSQLQuery.from_(t)
    .select(t.id, t.title)
    .where(L2Distance(t.embedding, ValueWrapper("[0.1,0.2,0.3]")).le(0.5))
)
```

**SQL:** `<->` operator

**Range:** 0 to √(2 × dimensions)

**Use case:** General similarity, when magnitude matters

**Example:**
```python
# Find entities within L2 distance 0.5
entities = await Entity.filter(embedding__l2_distance=[query_vec, 0.5])
```

---

### L1Distance

L1 (Manhattan) distance between vectors.

```python
from tortoise_extended import L1Distance
from pypika_tortoise import Table, ValueWrapper

t = Table("entities")
query = (
    PostgreSQLQuery.from_(t)
    .select(t.id, t.title)
    .where(L1Distance(t.embedding, ValueWrapper("[0.1,0.2,0.3]")).le(0.8))
)
```

**SQL:** `<+>` operator

**Range:** 0 to ∞ (0 = identical, monotonically larger as coordinates diverge)

**Use case:** Magnitude-aware similarity, sparse vectors (`<+>` is defined on `vector`,
`halfvec` and `sparsevec`)

**Example:**
```python
# Find entities within L1 distance 0.8
entities = await Entity.filter(embedding__l1_distance=[query_vec, 0.8])
```

---

### CosineDistance

Cosine distance between vectors.

```python
from tortoise_extended import CosineDistance
from pypika_tortoise import Table, ValueWrapper

t = Table("entities")
query = (
    PostgreSQLQuery.from_(t)
    .select(t.id, t.title)
    .where(CosineDistance(t.embedding, ValueWrapper("[0.1,0.2,0.3]")).le(0.3))
)
```

**SQL:** `<=>` operator

**Range:** 0 to 2 (0 = identical, 2 = opposite)

**Use case:** Semantic similarity, normalized vectors

**Example:**
```python
# Find entities within cosine distance 0.3
entities = await Entity.filter(embedding__cosine_distance=[query_vec, 0.3])
```

---

### InnerProduct

Inner product (negated) between vectors.

```python
from tortoise_extended import InnerProduct
from pypika_tortoise import Table, ValueWrapper

t = Table("entities")
query = (
    PostgreSQLQuery.from_(t)
    .select(t.id, t.title)
    .where(InnerProduct(t.embedding, ValueWrapper("[0.1,0.2,0.3]")).lte(-0.8))
)
```

**SQL:** `<#>` operator (negated)

**Range:** `<#>` is the **negated** inner product. For unit-normalised vectors the raw
operator runs from `-1` (identical direction) through `0` (orthogonal) to `+1` (opposite);
for arbitrary vectors it is unbounded. **Lower = more similar**, so order ascending. When you
need the positive inner product, negate once: `InnerProduct(...).lte(-threshold)` keeps rows
whose inner product is `>= threshold`, and the `__inner_product` QuerySet filter applies exactly
that negation for you.

**Use case:** When vectors are normalized, faster than cosine

**Example:**
```python
# Find entities with inner product >= 0.8
entities = await Entity.filter(embedding__inner_product=[query_vec, 0.8])
```

---

### HammingDistance

Hamming distance for binary vectors.

```python
from tortoise_extended import HammingDistance
from pypika_tortoise import Table, ValueWrapper

t = Table("fingerprints")
query = (
    PostgreSQLQuery.from_(t)
    .select(t.id, t.title)
    .where(HammingDistance(t.bits, ValueWrapper("10101")).le(2))
)
```

**SQL:** `<~>` operator (`bit <~> bit` — bit-only)

**Use case:** Binary vectors (`BitVectorField`), exact matching

**QuerySet filter:** `fingerprints__hamming_distance=["10101", 2]` — registered on
`BitVectorField` only; `<~>` is defined on `bit` and no `vector`/`sparsevec` type has it.

---

### JaccardDistance

Jaccard distance for binary vectors.

```python
from tortoise_extended import JaccardDistance
from pypika_tortoise import Table, ValueWrapper

t = Table("fingerprints")
query = (
    PostgreSQLQuery.from_(t)
    .select(t.id, t.title)
    .where(JaccardDistance(t.bits, ValueWrapper("10101")).le(0.3))
)
```

**SQL:** `<%>` operator (`bit <%> bit` — bit-only)

**QuerySet filter:** `fingerprints__jaccard_distance=["10101", 0.3]` — registered on
`BitVectorField` only. It is not a sparse-vector operator.

**Use case:** Binary vectors, set similarity

## Tortoise ORM Integration

The operators are auto-registered as query filters via monkey-patching.

### Filter Syntax

```python
# Format: field__operator_name=[vector, threshold]
entities = await Entity.filter(embedding__l2_distance=[query_vec, 0.5])

entities = await Entity.filter(embedding__cosine_distance=[query_vec, 0.3])

entities = await Entity.filter(embedding__inner_product=[query_vec, 0.8])
```

### Sparse vectors

`SparseVectorField` registers the same four distance filter names as `VectorField`
(`__l1_distance`, `__l2_distance`, `__cosine_distance`, `__inner_product`). The query
vector may be a 1-based `dict[int, float]` or a pgvector literal `"{index:value,...}/N"`;
the compound `[query, threshold]` shape works the same way.

```python
hits = await Document.filter(sparse__l1_distance=[{1: 1.0}, 0.5])
```

---

### Ordering

A distance term must be **annotated** before it can be ordered: the filter name
(`embedding__cosine_distance`) is not a model field, so `order_by` raises
`FieldError: Unknown field embedding__cosine_distance for model …`.

```python
from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance, InnerProduct

# Cosine distance: ascending = closest first
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .order_by("distance")
    .limit(10)
)

# Inner product: ``InnerProduct`` renders the raw ``<#>`` (negated) operator,
# so ascending is still most similar first
entities = (
    await Entity.annotate(
        distance=InnerProduct("embedding", ValueWrapper(query_vec))
    )
    .order_by("distance")
    .limit(10)
)
```

To apply a threshold and an order together, filter the annotation rather than the
field: `.filter(distance__lte=0.5)`. For `inner_product`, `distance__lte=-0.8`
means "inner product `>= 0.8`" because the annotated term is already negated.

### Combined Filters

```python
# Filter by type + vector distance
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(type="TECHNOLOGY", distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)

# Filter by multiple conditions
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(
        type__in=["TECHNOLOGY", "CONCEPT"],
        metadata__contains={"source": "arxiv"},
        distance__lte=0.5,
    )
    .order_by("distance")
    .limit(10)
)
```

## Operator Selection Guide

| Use Case | Operator | Threshold | Notes |
|----------|----------|-----------|-------|
| General similarity | L2Distance | 0.5 | Good default |
| Semantic search | CosineDistance | 0.3 | Best for embeddings |
| Fast similarity | InnerProduct | 0.8 | Fastest |
| Binary matching | HammingDistance | 2 | For binary vectors |
| Set similarity | JaccardDistance | 0.3 | For binary vectors |

## Performance

| Operator | Index Support | Query Time |
|----------|---------------|------------|
| L2Distance | HNSW, IVFFlat | <5ms |
| CosineDistance | HNSW, IVFFlat | <5ms |
| InnerProduct | HNSW, IVFFlat | <5ms |
| HammingDistance | Brute force | <10ms |
| JaccardDistance | Brute force | <10ms |

## Notes

- For text similarity use the `pg_trgm` filters (`__trigram_similarity`, `__word_similarity`, …)
  and annotate builders — see [pg_trgm](trigram.md)
- Threshold is inclusive (`le` for distance, `ge` for inner product)
- Empty vectors (`[]`) are rejected by pgvector and cannot be stored, so they never reach a
  distance operator; a **zero** vector is storable but pgvector does not index it for cosine
  distance, so it never appears in an index-backed cosine scan
- NULL vectors are excluded from results
- Distance metrics must match index type (cosine query → cosine index)
