# Troubleshooting

## Common Issues

### Import Order Error

**Error:**
```
ImportError: cannot import name 'VectorField' from 'tortoise.fields'
```

**Cause:** `tortoise_extended` not imported before `tortoise`.

**Fix:**
```python
# Wrong
from tortoise import Tortoise
import tortoise_extended  # Too late!

# Right
import tortoise_extended  # First!

tortoise_extended.patch()  # Explicitly apply the monkey-patches
from tortoise import Tortoise
```

---

### Missing Extension Error

**Error:**
```
asyncpg.exceptions.UndefinedObjectError: type "vector" does not exist
```

**Cause:** pgvector extension not installed.

**Fix:**
```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

Or use the dev database, which includes pgvector:
```bash
docker compose -f docker-compose.dev.yml up -d
```

---

### Port Conflict

**Error:**
```
ConnectionRefusedError: [Errno 111] Connection refused
```

**Cause:** PostgreSQL not running on port 5434 (the dev database port).

**Fix:**
```python
# The dev database listens on 127.0.0.1:5434
db_url = "postgres://postgres:postgres@127.0.0.1:5434/tortoise_test"

# Start it with
# docker compose -f docker-compose.dev.yml up -d
```

---

### Dimension Mismatch

**Error:**
```
asyncpg.exceptions.DataError: expected 3 dimensions, not 2
```

**Cause:** Embedding dimensions don't match VectorField specification.

**Fix:**
```python
# Wrong: expects 1536 dimensions
class Chunk(models.Model):
    embedding = VectorField(dimensions=1536)


await Chunk.create(embedding=[0.1, 0.2, 0.3])  # Only 3 dimensions

# Right: match dimensions
await Chunk.create(embedding=[0.1] * 1536)  # 1536 dimensions
```

---

### IVFFlat Index Created With Little Data

**Notice:**
```
NOTICE:  ivfflat index created with little data
DETAIL:  This will cause low recall.
HINT:  Drop the index until the table has more data.
```

**Cause:** an `IVFFlatIndex` was created before the table had rows. IVFFlat trains its lists with
k-means, so an empty table produces lists that do not represent the data. The statement
**succeeds** — this is a notice, not an error — but queries against the index return poor results.

**Fix:** load data first, then create the index:

```python
# Insert data first
await Entity.bulk_create([...])

# Then create index
await connections.get("default").execute_query("""
    CREATE INDEX ivfflat_entities_embedding
    ON entities USING ivfflat (embedding vector_l2_ops)
    WITH (lists = 100);
""")
```

If the index already exists, drop it first (`DROP INDEX IF EXISTS ivfflat_entities_embedding`),
load the data, then re-create it.

`vector_l2_ops` or `vector_ip_ops` — `IVFFlatIndex` deliberately rejects `vector_cosine_ops`; use
`HNSWIndex` for cosine. Given the row count, pick `lists` per
[Indexes](../api/indexes.md#lists-and-probes).

**Search-time note:** IVFFlat recall improves by raising `ivfflat.probes`
(analogous to `hnsw.ef_search`):

```sql
SET ivfflat.probes = 10;
```

### IVFFlat Access Method Missing

**Error:**
```
ERROR:  access method "ivfflat" does not exist
```

**Cause:** the `vector` extension is not installed in that database. With a `vector`-typed column
you see `type "vector" does not exist` instead.

**Fix:** `CREATE EXTENSION IF NOT EXISTS vector;` in the database, or run
`await ensure_extensions()` (or `setup()`) from
[API index](../api/index.md); the repository's docker image creates it on first start.

---

### Connection Pool Exhaustion

**Symptom:**
```
TimeoutError
```
An empty-message `asyncio.TimeoutError` if you passed your own timeout to `acquire()`; with
Tortoise's default the call simply **hangs** instead. There is no `ConnectionPoolTimeoutError` in `asyncpg.exceptions` — that name does not
exist.

**Cause:** every pooled connection is checked out. Tortoise's asyncpg backend defaults to
`minsize=1`, `maxsize=5`.

**Fix:** raise the pool size with the URL query parameters Tortoise actually reads — `minsize` /
`maxsize` (no underscore; `min_size` / `max_size` are silently ignored):

```python
# Increase pool size
await Tortoise.init(
    db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test?minsize=10&maxsize=50",
    modules={"models": ["myapp.models"]},
)

# Or reduce concurrent queries
import asyncio

semaphore = asyncio.Semaphore(10)


async def limited_query():
    async with semaphore:
        return await Entity.all()
```

---

### Query Timeout

**Error:**
```
asyncpg.exceptions.QueryCanceledError: canceling statement due to statement timeout
```
(a manual `pg_cancel_backend` instead reports `canceling statement due to user request`)

**Cause:** the statement exceeded `statement_timeout` (or another timeout/cancel fired).

**Fix:**
```python
from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance

# Add LIMIT. A filter name is not an orderable field: annotate the distance first.
entities = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)

# Add index
await connections.get("default").execute_query("""
    CREATE INDEX hnsw_entities_embedding
    ON entities USING hnsw (embedding vector_cosine_ops)
    WITH (m = 32, ef_construction = 400);
""")

# Tune search-time parameters (per session)
await connections.get("default").execute_query("SET hnsw.ef_search = 100")

# Opt-in: cap the statement for one transaction instead of globally
from tortoise_extended.guards import apply_statement_timeout
async with in_transaction() as conn:
    await apply_statement_timeout(conn, 500)  # SET LOCAL statement_timeout = '500ms'
```

---

### Memory Error

**Error:**
```
MemoryError: Unable to allocate array
```

**Cause:** Too many vectors in memory.

**Fix:**
```python
# Use pagination
async def paginated_search(query_vec, page: int = 1, page_size: int = 10):
    offset = (page - 1) * page_size
    return (
        await Entity.annotate(
            distance=CosineDistance("embedding", ValueWrapper(query_vec))
        )
        .filter(distance__lte=0.5)
        .order_by("distance")
        .offset(offset)
        .limit(page_size)
    )


# Or use streaming
async def streaming_search(query_vec):
    async for entity in (
        Entity.annotate(
            distance=CosineDistance("embedding", ValueWrapper(query_vec))
        )
        .filter(distance__lte=0.5)
        .order_by("distance")
    ):
        yield entity
```

---

### JSONB Error

**Error:**
```
TypeError: Object of type UUID is not JSON serializable
```

**Cause:** UUID objects in metadata.

**Fix:**
```python
import json
from uuid import UUID


class UUIDEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, UUID):
            return str(obj)
        return super().default(obj)


# Use custom encoder
metadata = json.dumps({"id": uuid_obj}, cls=UUIDEncoder)
```

---

### Library Import Errors

**Error:**
```
ModuleNotFoundError: No module named 'tortoise_extended.backends.client'
ModuleNotFoundError: No module named 'tortoise_extended.expressions.graph_functions'
```

**Cause:** Those module paths come from earlier drafts and do not exist in
the current code (the public surface is `tortoise_extended` top-level
re-exports plus the real submodules below). Importing the old paths raises
`ModuleNotFoundError`. The current layout is:

- `tortoise_extended.fields` — `VectorField`, `LTreeField`
- `tortoise_extended.indexes` — `HNSWIndex`, `IVFFlatIndex`, `GiSTIndex`
- `tortoise_extended.expressions` — `RecursiveCTE`, `GraphTraversal`,
  `HybridSearch`, `shortest_path`, `all_paths`, `find_cycles`
- `tortoise_extended.models` — `Model`, `Node`, `Edge`, `HierarchyModel`, `SampleModel`, `CacheableModel`
- `tortoise_extended.timescale` — `HypertableManager`, ...
- `tortoise_extended.cache` — `RedisCache`, `CachedQuerySet`, `cached`, `cached_method`, `invalidate`
- `tortoise_extended.migrations.operations` — `CreateHypertable`, ...

**Fix:** import from the actual modules, or use the top-level re-exports:

```python
from tortoise_extended import VectorField, HNSWIndex, HybridSearch, shortest_path
```

---

### Migration Error

**Error:**
```
tortoise.exceptions.OperationalError: relation "entities" already exists
```

**Cause:** a migration or a raw `CREATE TABLE` ran against a database that already has the table.
`Tortoise.generate_schemas()` is idempotent — its `safe=True` default emits
`CREATE TABLE IF NOT EXISTS` (Tortoise 1.1.9, measured) — so this comes from a migration step, not
from startup.

**Fix:** apply only the migrations the database is missing, or drop the stale table when it really
is disposable:

```python
# Drop and recreate
await connections.get("default").execute_query("DROP TABLE IF EXISTS entities CASCADE")
await Tortoise.generate_schemas()
```

## Debugging

### Enable Logging

```python
import logging

logging.basicConfig(level=logging.DEBUG)
logging.getLogger("tortoise").setLevel(logging.DEBUG)
logging.getLogger("asyncpg").setLevel(logging.DEBUG)
```

### Check Query Plan

```python
sql = "EXPLAIN ANALYZE SELECT ..."
result = await connections.get("default").execute_query(sql, [])
print(result[1])
```

### Profile Code

```python
import cProfile
import pstats

profiler = cProfile.Profile()
profiler.enable()

# Your code here
results = (
    await Entity.annotate(
        distance=CosineDistance("embedding", ValueWrapper(query_vec))
    )
    .filter(distance__lte=0.5)
    .order_by("distance")
    .limit(10)
)

profiler.disable()
stats = pstats.Stats(profiler)
stats.sort_stats("cumulative")
stats.print_stats(20)
```

### Check Connection Pool

```python
pool = connections.get("default").pool
print(f"Pool size: {pool.get_size()}")
print(f"Free connections: {pool.get_idle_size()}")
```

## Performance Issues

### Slow Queries

1. **Check indexes:**
   ```sql
   SELECT indexname, indexdef 
   FROM pg_indexes 
   WHERE tablename = 'entities';
   ```

2. **Analyze query:**
   ```sql
   EXPLAIN ANALYZE 
   SELECT * FROM entities 
   WHERE embedding <=> $1::vector < 0.5;
   ```

3. **Add missing index:**
   ```sql
   CREATE INDEX hnsw_entities_embedding 
   ON entities USING hnsw (embedding vector_cosine_ops);
   ```

### High Memory Usage

1. **Check table sizes:**
   ```sql
   SELECT pg_size_pretty(pg_total_relation_size('entities'));
   ```

2. **Check index sizes:**
   ```sql
   SELECT pg_size_pretty(pg_relation_size('hnsw_entities_embedding'));
   ```

3. **Reduce HNSW parameters:**
   ```python
   class Chunk(models.Model):
       embedding = VectorField(dimensions=1536)

       class Meta:
           indexes = [HNSWIndex(fields=("embedding",), m=8, ef_construction=100)]
   ```

### Connection Pool Issues

1. **Check pool status** (the pool is private on Tortoise's asyncpg client — there is no `.pool`):
   ```python
   pool = connections.get("default")._pool
   print(f"Size: {pool.get_size()}")
   print(f"Idle: {pool.get_idle_size()}")
   ```

2. **Increase pool size** (`minsize` / `maxsize`, not `min_size` / `max_size`):
   ```python
   await Tortoise.init(
       db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test?minsize=10&maxsize=50",
       modules={"models": ["myapp.models"]},
   )
   ```

3. **Add connection timeout:**
   ```python
   await Tortoise.init(
       db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test?timeout=30",
       modules={"models": ["myapp.models"]},
   )
   ```

## Getting Help

### Check Logs

```bash
# PostgreSQL logs
tail -f /var/log/postgresql/postgresql-18-main.log

# Application logs
python -c "import logging; logging.basicConfig(level=logging.DEBUG)"
```

### Community Resources

- [Tortoise ORM Documentation](https://tortoise-orm.readthedocs.io/)
- [pgvector Documentation](https://github.com/pgvector/pgvector)
- [asyncpg Documentation](https://magicstack.github.io/asyncpg/)
- [TimescaleDB Documentation](https://docs.timescale.com/)

### Report Issues

If you encounter a bug:

1. Check the [GitHub Issues](https://github.com/your-repo/tortoise-extended/issues)
2. Create a minimal reproduction case
3. Include:
   - Python version
   - Package versions (`pip freeze`)
   - PostgreSQL version
   - Error message and traceback
   - Steps to reproduce
