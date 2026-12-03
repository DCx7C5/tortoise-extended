# Quickstart

This guide walks you through setting up tortoise-extended and performing your first vector and graph queries.

## 1. Start the Database

```bash
cp .env.example .env   # set POSTGRES_USER / POSTGRES_PASSWORD / POSTGRES_DB
                       # and REDIS_PASSWORD — compose fails without it
docker compose -f docker-compose.dev.yml up -d
```

Or connect to an existing PostgreSQL instance with pgvector + ltree + TimescaleDB enabled.

## 2. Initialize Tortoise ORM

```python
import asyncio
import tortoise_extended  # Must be first import — applies monkey-patches

tortoise_extended.patch()  # Explicit: apply all monkey-patches (idempotent)
from tortoise import Tortoise
from tortoise_extended import setup

# Define your models (see docs/architecture/schema.md for the GraphRAG schema)
from myapp.models import Entity, Relationship, TextUnit


async def main():
    await Tortoise.init(
        db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test",
        modules={"models": ["myapp.models"]},
    )
    report = await setup(generate_schemas=True)


asyncio.run(main())
```

> **Note:** `setup()` runs the bootstrap in dependency order — the PostgreSQL extensions
> (`vector`, `ltree`, `timescaledb`, ...), then the model schemas when `generate_schemas=True`,
> then the TimescaleDB hypertable DDL for every registered `SampleMixin` stream model. The
> order is load-bearing: a hypertable is converted from a table that must already exist. The
> call is idempotent, so run it on every application start; pass
> `models={"models": ["myapp.models"]}` to restrict the stream scan to those app labels.
> `report.extensions`, `report.streams` and `report.schemas_generated` record what ran.

## 3. Insert Data

```python
async def insert_entity():
    entity = await Entity.create(
        title="Python",
        type="TECHNOLOGY",
        description="A high-level programming language",
        embedding=[0.1, 0.2, 0.3, ...],  # 1536-dimensional vector
    )
    return entity
```

## 4. Vector Search

```python
from pypika_tortoise import ValueWrapper
from tortoise_extended import CosineDistance, L2Distance


async def vector_search():
    query_embedding = [0.1, 0.2, 0.3, ...]

    # Cosine similarity. Annotate the distance to sort by it — the
    # ``embedding__cosine_distance`` filter name is not an orderable field.
    entities = (
        await Entity.annotate(
            distance=CosineDistance("embedding", ValueWrapper(query_embedding))
        )
        .filter(distance__lte=0.5)
        .order_by("distance")
        .limit(10)
    )

    # L2 distance
    entities = (
        await Entity.annotate(
            distance=L2Distance("embedding", ValueWrapper(query_embedding))
        )
        .filter(distance__lte=0.3)
        .order_by("distance")
        .limit(10)
    )

    return entities
```

## 5. Graph Traversal

```python
from tortoise_extended import BaseGraphEdgeModel


async def graph_traversal():
    entity = await Entity.get(title="Python")

    # Outgoing / incoming relationships via the BaseGraphEdgeModel base-class helpers.
    # These return QuerySets, so `.all()` is optional:
    outgoing = await Relationship.outgoing(source_id=entity.id).all()
    incoming = await Relationship.incoming(target_id=entity.id).all()

    # Filter by edge type
    parent_of = await Relationship.outgoing(
        source_id=entity.id,
        edge_type="parent_of",
    ).all()

    return outgoing, incoming
```

> **Note:** `BaseGraphEdgeModel` stores `source_id` / `target_id` as plain UUID columns (no
> database FK constraint), and `BaseNode` (the primary graph-node base; the older
> `BaseGraphNodeModel` is its deprecated alias) keeps `parent_id` the same way — this
> lets one edge table link nodes of different types. Traverse edges with the
> `BaseGraphEdgeModel.outgoing(...)` / `BaseGraphEdgeModel.incoming(...)` classmethods above, or use
> `GraphTraversal` for multi-hop traversal. If you instead declare real
> `ForeignKeyField` relations on your own models (as in
> `../architecture/schema.md`), Tortoise's `related_name` back-references work
> as usual.

## 6. Graph Queries (Python API)

Neighborhood, path, and hybrid search are implemented in Python by the
library — no SQL functions are needed in the database:

```python
from tortoise_extended import GraphTraversal, HybridSearch, shortest_path


async def graph_queries():
    # Local neighborhood search (1-2 hops)
    traversal = GraphTraversal(Entity, Relationship)
    neighbors = await traversal.neighbors(
        node_id=entity.id,
        direction="both",
        max_depth=2,
    )

    # Shortest path between two entities
    path = await shortest_path(
        Entity,
        Relationship,
        from_id=entity.id,
        to_id=other_entity.id,
        max_hops=5,
    )

    # Hybrid search (vector + text)
    search = HybridSearch(
        model=Entity,
        vector_field="embedding",
        text_field="description",
    )
    results = await search.search(
        query_vector=[0.1, 0.2, ...],
        query_text="machine learning",
        max_results=20,
    )

    return neighbors, path, results
```

## 7. Recursive CTEs

```python
from pypika_tortoise import PostgreSQLQuery, Table
from tortoise.expressions import RawSQL
from tortoise_extended import RecursiveCTE


async def find_ancestors():
    entities = Table("entities")
    relationships = Table("relationships")

    cte = (
        RecursiveCTE("ancestors")
        .anchor(
            PostgreSQLQuery.from_(entities)
            .select(entities.id, entities.title, RawSQL("0").as_("depth"))
            .where(entities.id == 42)
        )
        .union(
            PostgreSQLQuery.from_(entities)
            .join(relationships)
            .on(entities.id == relationships.source_entity_id)
            .select(
                entities.id,
                entities.title,
                (RawSQL("ancestors.depth") + 1).as_("depth"),
            )
        )
        .build()
    )

    conn = connections.get("default")
    results = await conn.execute_query(str(cte), [])
    return results
```

## 8. GraphTraversal (CTE-based)

```python
from tortoise_extended import GraphTraversal


async def traverse():
    from myapp.models import Entity, Relationship

    traversal = GraphTraversal(Entity, Relationship)

    # Get all ancestors of a node
    ancestors = await traversal.ancestors(node_id=42, max_depth=5)

    # Get neighbors (outgoing only)
    neighbors = await traversal.neighbors(node_id=42, direction="outgoing")

    return ancestors, neighbors
```

## Next Steps

- Read the [Architecture Guide](../architecture/overview.md) for design details
- See the [API Reference](../api/index.md) for complete documentation
- Check [Performance Tuning](../guides/performance.md) for optimization tips
