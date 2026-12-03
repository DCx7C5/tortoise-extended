# Configuration

## Tortoise ORM Initialization

### Basic Configuration

```python
import tortoise_extended  # Must be first import

tortoise_extended.patch()  # Explicitly apply monkey-patches (idempotent)
from tortoise import Tortoise

await Tortoise.init(
    db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test",
    modules={"models": ["myapp.models"]},
)
```

### Configuration Options

```python
await Tortoise.init(
    db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test",
    modules={"models": ["myapp.models"]},
    # Optional: generate schemas (creates tables if they don't exist)
    # generate_schemas=True,
)
```

## Database URL Format

The `db_url` parameter follows this format:

```
postgres://username:password@host:port/database_name
```

### Examples

```python
# Local development (Docker)
db_url = "postgres://postgres:postgres@127.0.0.1:5434/tortoise_test"

# Remote PostgreSQL
db_url = "postgres://myuser:mypass@db.example.com:5432/mydb"

# With SSL
db_url = "postgres://user:pass@host:5432/mydb?ssl=require"

# With connection pool
db_url = "postgres://user:pass@host:5432/mydb?minsize=5&maxsize=20"
```

## Environment Variables

The library reads **no** connection environment variables — pass the DSN to
`Tortoise.init()` and the URL to `RedisCache.init()` explicitly. Only the test
harness reads the environment: `TORTOISE_TEST_DB` for the PostgreSQL DSN, and
`REDIS_PASSWORD` / `REDIS_HOST` / `REDIS_PORT` for the live cache tests (the
last two default to `localhost:6381`). The variables below belong to the dev
stack's `env_file`, not to the library:

```bash
# docker-compose.dev.yml — read from .env
POSTGRES_USER="postgres"
POSTGRES_PASSWORD="CHANGEME"   # required; compose refuses to configure without it
POSTGRES_DB="tortoise_test"
REDIS_PASSWORD="..."           # mandatory; redis-ext refuses to start without it
```

## Schema Generation

```python
# Auto-create all tables
await Tortoise.generate_schemas()
```

## Connection Pool Settings

```python
await Tortoise.init(
    db_url="postgres://postgres:postgres@127.0.0.1:5434/tortoise_test?minsize=5&maxsize=20",
    modules={"models": ["myapp.models"]},
)
```

The query parameters are `minsize` / `maxsize` (no underscore) — Tortoise reads these from the
DSN and passes them to `asyncpg.create_pool`; `min_size` / `max_size` are silently ignored.

### Recommended Pool Settings

| Environment | `minsize` | `maxsize` |
|-------------|-----------|-----------|
| Development | 1 | 5 |
| Production | 5 | 20 |
| High Traffic | 10 | 50 |

## Logging

```python
import logging

logging.basicConfig(level=logging.INFO)
logging.getLogger("tortoise").setLevel(logging.DEBUG)
```
