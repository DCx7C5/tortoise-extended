# Vector Search

## Overview

`tortoise-extended` provides pgvector integration for approximate nearest-neighbor (ANN) search directly within Tortoise ORM. No external vector database required.

## VectorField

### How It Works

The `VectorField` stores vectors in PostgreSQL using the pgvector extension. The registered
asyncpg codec is **text** — `set_type_codec` is called without `format=`, so values round-trip as
`"[0.1,0.2,0.3]"`. `to_python_value` accepts:

1. **`list[float]`** — Python list (direct pass-through, e.g. from `QuerySet.values()`)
2. **`str`** — The live text form (`"[0.1,0.2,0.3]"`)
3. **`bytes` / `memoryview`** — pgvector's binary layout, accepted defensively because
   `_decode_binary` is a tested field-level helper; it is only produced by a binary codec, and
   none is registered

### Binary Format

```
Bytes 0-1:   Dimension count (uint16 big-endian)
Bytes 2-3:   Unused (uint16, zero)
Bytes 4-7:   Element 0 — float32 (`vector`) or float16 (`halfvec`)
Bytes 8-11:  Element 1
...
Last element ends at byte 4 + (dimensions × element size) - 1
```

Total size: 4 + (dimensions × 4) bytes for `vector`, 4 + (dimensions × 2) for `halfvec`.
This is the layout `_encode_binary` / `_decode_binary` implement and test; the live codec is
text, so a query never sees these bytes

### Memory Considerations

- **1536 dimensions** (OpenAI embeddings): ~6 KB per vector
- **768 dimensions** (MiniLM): ~3 KB per vector
- **384 dimensions** (small models): ~1.5 KB per vector

At 1M entities with 1536-dim embeddings:
- Storage: ~6 GB
- HNSW index: ~12 GB
- IVFFlat index: ~6 GB

## Index Types

### HNSW (Hierarchical Navigable Small World)

Best for: Read-heavy workloads, high query throughput.

```python
from tortoise_extended import HNSWIndex


class Entity(models.Model):
    embedding = VectorField(dimensions=1536)

    class Meta:
        indexes = [HNSWIndex(fields=("embedding",), m=32, ef_construction=400)]
```

**Parameters:**

| Parameter | Default | Description |
|-----------|---------|-------------|
| `m` | 16 | Max connections per layer |
| `ef_construction` | 200 | Candidate list size during build |
| `ef` (query) | 64 | Candidate list size during search |

**Trade-offs:**
- Higher `m` → better recall, more memory
- Higher `ef_construction` → better index quality, slower build
- Higher `ef` → better recall, slower queries

**Recommended settings:**

| Use Case | m | ef_construction | ef |
|----------|---|-----------------|-----|
| General | 16 | 200 | 64 |
| High recall | 32 | 400 | 128 |
| Low memory | 8 | 100 | 32 |

### IVFFlat (Inverted File with Flat quantization)

Best for: Write-heavy workloads, large datasets.

```python
from tortoise_extended import IVFFlatIndex


class Entity(models.Model):
    embedding = VectorField(dimensions=1536)

    class Meta:
        indexes = [IVFFlatIndex(fields=("embedding",), lists=100)]
```

**Parameters:**

| Parameter | Default | Description |
|-----------|---------|-------------|
| `lists` | 100 | Number of lists (clusters) |

**Rule of thumb:** `lists = sqrt(rows)` for < 1M rows, `lists = rows / 1000` for > 1M rows.

**Trade-offs:**
- More lists → better recall, slower queries
- Fewer lists → faster queries, lower recall
- Requires data to exist before index creation

## Distance Operators

### L2 Distance (Euclidean)

```python
from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance, InnerProduct, L2Distance

# Query — annotate the distance, then order by the annotation
entities = (
    await Entity.annotate(
        distance=L2Distance("embedding", ValueWrapper(query_vec))
    )
    .filter(distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)
```

**SQL:** `<->` operator
**Range:** 0 to √(2 × dimensions) (0 to ~55 for 1536-dim)
**Use case:** General similarity, when magnitude matters

### Cosine Distance

```python
# Query
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(distance__lte=0.3)
    .order_by("distance")
    .limit(10)
)
```

**SQL:** `<=>` operator
**Range:** 0 to 2 (0 = identical, 2 = opposite)
**Use case:** Semantic similarity, normalized vectors

### Inner Product

```python
# Query — ``InnerProduct`` renders the raw ``<#>`` (negated) operator, so the
# annotation is ``<=`` the negated threshold; ascending order is most similar first.
entities = (
    await Entity.annotate(
        distance=InnerProduct("embedding", ValueWrapper(query_vec))
    )
    .filter(distance__lte=-0.8)
    .order_by("distance")
    .limit(10)
)
```

**SQL:** `<#>` operator (negated)
**Range:** `-1` (identical direction) through `0` (orthogonal) to `+1` (opposite) for
unit-normalised vectors; unbounded for arbitrary vectors. **Lower = more similar**, so order
ascending — negate the value when you need the positive inner product.
**Use case:** When vectors are normalized, faster than cosine

## Query Patterns

### Basic Similarity Search

```python
from myapp.models import Entity  # define in your project

# Find similar entities
query_embedding = await get_embedding("machine learning")
similar = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_embedding))
    )
    .filter(distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)
```

### Filtered Search

```python
# Search within entity type
similar = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_embedding))
    )
    .filter(type="TECHNOLOGY", distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)

# Search with multiple filters
similar = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_embedding))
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

### Hybrid Search (Vector + Full-Text)

Use the `HybridSearch` class (vector + full-text scoring):

```python
from tortoise_extended import HybridSearch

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
```

### Batch Search

```python
# Find similar for multiple queries
async def batch_search(query_embeddings: list[list[float]], limit: int = 10):
    results = []
    for embedding in query_embeddings:
        similar = (
            await Entity.annotate(
                distance=CosineDistance("embedding", ValueWrapper(embedding))
            )
            .filter(distance__lte=0.5)
            .order_by("distance")
            .limit(limit)
        )
        results.append(similar)
    return results
```

## Performance Tuning

### Index Creation

```python
# Create index after data insertion for IVFFlat
await connections.get("default").execute_query("""
    CREATE INDEX ivfflat_entities_embedding 
    ON entities USING ivfflat (embedding vector_cosine_ops) 
    WITH (lists = 100);
""")
```

### Query Optimization

1. **Use `LIMIT` early** — Always limit results to reduce memory
2. **Filter carefully** — A `WHERE` clause is applied **after** the approximate index scan, so
   it narrows the returned rows but not the scan; see
   [Filtered searches and iterative scans](#filtered-searches-and-iterative-scans)
3. **Tune `hnsw.ef_search` / `ivfflat.probes`** — the recall/speed trade-off is a per-query
   setting, not a constructor argument (`ef_search` default 40, `probes` default 1)
4. **Batch inserts** — Use `bulk_create` for large datasets

### Filtered searches and iterative scans

With approximate indexes, filtering is applied after the index scan: HNSW with the default
`hnsw.ef_search` of 40 and a filter matching 10% of rows returns only ~4 rows on average.
pgvector 0.8.0+ adds **iterative index scans** (the repo pins pgvector 0.8.6):

```sql
SET LOCAL hnsw.iterative_scan = relaxed_order;    -- off (default) | relaxed_order | strict_order
-- or: SET LOCAL ivfflat.iterative_scan = relaxed_order;  (IVFFlat has no strict_order)

SET LOCAL hnsw.max_scan_tuples = 20000;           -- default 20000; initial scan unaffected
SET LOCAL hnsw.scan_mem_multiplier = 2;           -- multiple of work_mem (default 1)
-- or: SET LOCAL ivfflat.max_probes = 100;         (capped by lists; probes wins if larger)
```

- `SET LOCAL` (or `set_config(..., true)`) scopes the GUC to the transaction; nothing in
  tortoise-extended sets these settings — the `HybridSearch` / `GraphVectorSearch` queries
  you issue inherit whatever the session/transaction has.
- `relaxed_order` may return rows slightly out of distance order with better recall; sort in a
  materialized CTE (`SELECT * FROM (… ORDER BY distance LIMIT n) s ORDER BY distance + 0`) for
  strict order, and place distance filters outside that CTE.
- Over-fetch (e.g. `LIMIT 100`) and re-rank app-side; widen `ef_search`/`probes` first; a
  selective filter can also be served exactly by a btree index on the filter column (or a
  sequential scan + sort — the planner may prefer it).
- Soft-deleted rows stay in the ANN index and are filtered after the scan — partial HNSW
  indexes on `deleted_at IS NULL` plus iterative scans are the documented recipe (decision
  OD-7, `plan.md` §AF).
- Full GUC table, caps and caveats: [Indexes → Filtered vector search (iterative scans)](../api/indexes.md#filtered-vector-search-iterative-scans).
  Tenant-scoped index and partitioning guidance:
  [Tenant Security & RLS](../guides/tenant-security.md#tenant-scoped-indexes-and-partitioning).

### Memory Management

```python
# Estimate memory usage
dimensions = 1536
rows = 1_000_000
bytes_per_vector = 4 + (dimensions * 4)  # 6148 bytes
total_storage = rows * bytes_per_vector / (1024**3)  # ~5.7 GB

# HNSW index uses ~2x storage
hnsw_storage = total_storage * 2  # ~11.4 GB
```

## Comparison with Other Solutions

| Feature | pgvector | Pinecone | Weaviate |
|---------|----------|----------|----------|
| HNSW | ✅ | ✅ | ✅ |
| IVFFlat | ✅ | ❌ | ❌ |
| SQL filters | ✅ | ❌ | Limited |
| Full-text search | ✅ | ❌ | ✅ |
| ACID transactions | ✅ | ❌ | ❌ |
| Cost | Free | $70/mo+ | $25/mo+ |
| Latency (top-10) | <5ms | <10ms | <10ms |
