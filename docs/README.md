# tortoise-extended Documentation

## Table of Contents

- **[Getting Started](getting-started/)**
  - [Installation](getting-started/installation.md)
  - [Quickstart](getting-started/quickstart.md)
  - [Configuration](getting-started/configuration.md)

- **[Architecture](architecture/)**
  - [Overview](architecture/overview.md)
  - [Schema](architecture/schema.md)
  - [Graph Traversal](architecture/graph-traversal.md)
  - [Vector Search](architecture/vector-search.md)
  - [Design Decisions](architecture/design-decisions.md)
  - [Future-Proofing Guide](../TORTOISE_EXTENDED_FUTURE.md)

- **[API Reference](api/)**
  - [Overview](api/index.md)
  - [VectorField](api/vector-field.md)
  - [LTreeField](api/ltree-field.md)
  - [Fields (CharField, CharEnumField, IPv4Field, InetField, MacAddrField, MacAddr8Field, CitextField, PathField, URLField, UUID4Field, UUID7Field, PGPEncryptedField, CachedField, RedisPrimaryField, SparseVectorField, BitVectorField)](api/fields.md)
  - [Indexes](api/indexes.md)
  - [Graph Filters](api/graph-filters.md)
  - [Recursive CTE](api/recursive-cte.md)
  - [Graph Traversal](api/graph-traversal.md)
  - [Graph Vector Search](api/graph-vector-search.md)
  - [Pathfinding](api/pathfinding.md)
  - [Hybrid Search](api/hybrid-search.md)
  - [Hybrid Retriever](api/hybrid-retriever.md)
  - [Full-Text Search](api/full-text-search.md)
  - [Fusion](api/fusion.md)
  - [Decay & Recency Scoring](api/decay.md)
  - [Window Functions](api/windows.md)
  - [Pagination](api/pagination.md)
  - [QuerySet Helpers](api/queryset.md)
  - [pgcrypto](api/pgcrypto.md)
  - [Graph (Node/Edge/Hierarchy)](api/graph.md)
  - [Model Bases](api/models.md)
  - [Memory Primitives](api/memory.md)
  - [Time-Series Models](api/time-series.md)
  - [TimescaleDB](api/timescale.md)
  - [Cache (Redis)](api/cache.md)
  - [Migrations](api/migrations.md)
  - [Exceptions](api/exceptions.md)

- **[Guides](guides/)**
  - [Caching — CachedField / RedisPrimaryField](guides/caching.md)
  - [Development & Testing](guides/development.md)
  - [LLM Reference — When to Use What (use / not-use matrix for every export)](guides/llm-reference.md)
  - [Migration Guide](guides/migration.md)
  - [Optional Engine & Model Adapters](guides/adapters.md)
  - [Project-to-File-Tree Wiring](guides/project-file-tree.md)
  - [Performance Tuning](guides/performance.md)
  - [Tenant Security & Row Level Security](guides/tenant-security.md)
  - [Troubleshooting](guides/troubleshooting.md)

- **[Docker](docker/)**
  - [Setup](docker/setup.md)
  - [Configuration](docker/configuration.md)
