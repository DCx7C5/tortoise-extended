# Development & Testing

Local development workflow for working on `tortoise-extended` itself.

## Setup

```bash
uv sync --all-extras
docker compose -f docker-compose.dev.yml up -d   # postgres-ext (5434) + redis-ext (6381)
```

The stack needs a local `.env` (copy `.env.example`): `POSTGRES_USER`,
`POSTGRES_PASSWORD`, `POSTGRES_DB` and `REDIS_PASSWORD` are mandatory — compose
interpolates them with `${…:?}` and fails fast when one is empty. See
[Docker setup](../docker/setup.md) and [configuration](../docker/configuration.md).

## Quality gate

Run all four before considering any change done:

```bash
uv run ruff format --check src tests
uv run ruff check src tests
uv run basedpyright
uv run pytest tests/ -v
```

- **Formatter** — ruff defaults (`target-version = "py314"`); never add a `[tool.ruff.format]`
  block. Under the 3.14 defaults `except (A, B):` is formatted to the bracketless PEP 758 form
  `except A, B:`.
- **Types** — `basedpyright` strict mode over `src/` (`include = ["src"]`); the gate is **0
  errors**. `Any` is banned in runtime code — annotate with concrete unions or `TypedDict`s.
  `tests/` is intentionally outside the strict gate.
- **Lint** — `ruff check src tests` clean; `RUF002` (ambiguous unicode in docstrings) is the only
  ignored rule.
- The `[tool.basedpyright]` block in `pyproject.toml` is the single type-check config — never add
  a root `pyrightconfig.json` (it would take precedence and is not merged).

## Test suite

- The suite is configured to fail on any warning (`filterwarnings = ["error"]`) — do not add
  tests that emit deprecation or async warnings.
- **PostgreSQL-only.** Tests talking to a database resolve their DSN through `tests/_pg_env.py`
  (`TORTOISE_TEST_DB`, default
  `postgres://postgres:postgres@localhost:5434/tortoise_test`), drop their tables at module
  boundary and `TRUNCATE` between tests. Guard them with the module-level
  `_PG_SKIP_REASON = pg_skip_reason()` and
  `pytest.mark.skipif(_PG_SKIP_REASON is not None, reason=...)` so pure unit tests still run
  without Docker — the skip reason names the address actually tried.
- **Live Redis tests are AUTH-gated** — `test_cache_live.py`, `test_cacheable_live.py`,
  `test_cached_field_live.py` and the G24 smoke test skip when `REDIS_PASSWORD` is absent. Run
  them with:

  ```bash
  uv run --env-file .env --extra redis pytest
  ```

- `tests/_redis_env.py` probes by authenticating and pinging (not just opening a socket) and
  honours `REDIS_HOST` / `REDIS_PORT` for a throwaway container.

## Dependencies

Never edit `pyproject.toml` dependency lists by hand — use `uv add <pkg>` so `pyproject.toml`
and `uv.lock` stay in sync, and commit `uv.lock` with the change. `uv.lock` is not git-ignored.

## Docker

```bash
docker compose -f docker-compose.dev.yml up -d       # start postgres-ext + redis-ext
docker compose -f docker-compose.dev.yml logs -f postgres-ext
docker compose -f docker-compose.dev.yml down        # stop
```

| Service | Image / build | Host port | Purpose |
|---------|---------------|-----------|---------|
| `postgres-ext` | `docker/postgres-ext/Dockerfile` (PG 18, pgvector 0.8.6, TimescaleDB) | `127.0.0.1:5434` | Graph/vector DB |
| `redis-ext` | `docker/redis-ext/Dockerfile` (Redis 7-alpine, digest-pinned, mandatory AUTH) | `127.0.0.1:6381` | Cache backend |

Init scripts under `docker/postgres-ext/scripts/` run on first start; `00-extensions.sql`
creates `pgcrypto`, `vector`, `ltree`, `timescaledb`, `pg_trgm`, `citext` and `uuid-ossp`.
The base image is digest-pinned and pgvector/TimescaleDB are commit-pinned via ARG — bump
version and pin together, deliberately. Exact pins live in
[Docker configuration](../docker/configuration.md).
