"""Cache decorators for functions and methods.

Provides:
- @cached: Function-level caching
- @cached_method: Method-level caching
- @invalidate: Cache invalidation on call
"""

import contextlib
import functools
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Concatenate, TypeVar, cast

from tortoise_extended._types import CacheValue, P, R
from tortoise_extended.cache.base import CacheBackend, CacheKey, SingleFlight
from tortoise_extended.exceptions import CacheError

logger = logging.getLogger(__name__)

T = TypeVar("T")
"""Type of the bound ``self`` on a :func:`cached_method` wrapper."""

# Process-local deduplication of concurrent cache misses per cache key.
# Uses threading.Lock (not asyncio.Lock) because the shared futures dict can
# be touched from sync paths and must be safe across OS threads under
# free-threaded (nogil) Python 3.14.
_single_flight = SingleFlight()


def _stable_signature(
    args: tuple[CacheValue, ...], kwargs: dict[str, CacheValue]
) -> str:
    """Deterministic JSON signature of call arguments.

    ``str(args)``/``str(kwargs)`` are order- and repr-dependent (sets render
    in arbitrary order, kwargs in insertion order), so two calls with the
    same logical arguments could miss each other's cache entry. Sets are
    sorted, kwargs are sorted by key, and nested containers are canonicalized
    before JSON encoding.
    """

    def normalize(
        value: CacheValue | set[CacheValue] | frozenset[CacheValue],
    ) -> CacheValue:
        if isinstance(value, (set, frozenset)):
            items = sorted((normalize(v) for v in value), key=str)
            return cast(CacheValue, items)
        if isinstance(value, dict):
            items = sorted(value.items(), key=lambda kv: str(kv[0]))
            return cast(CacheValue, {str(k): normalize(v) for k, v in items})
        if isinstance(value, list):
            return cast(CacheValue, [normalize(v) for v in value])
        return cast(CacheValue, value)

    return json.dumps(
        {
            "args": [normalize(a) for a in args],
            "kwargs": {
                str(k): normalize(v)
                for k, v in sorted(kwargs.items(), key=lambda kv: str(kv[0]))
            },
        },
        default=str,
        sort_keys=True,
    )


def _build_cache_key(
    func: Callable[..., object],
    args: tuple[CacheValue, ...],
    kwargs: dict[str, CacheValue],
    prefix: str | None = None,
    key_builder: Callable[..., str] | None = None,
) -> str:
    """Build cache key from function signature."""
    if key_builder:
        return key_builder(*args, **kwargs)

    func_name = (
        f"{getattr(func, '__module__', '<unknown>')}."
        f"{getattr(func, '__qualname__', '<unknown>')}"
    )
    key = CacheKey(prefix or func_name)
    _ = key.add(CacheKey.hash(_stable_signature(args, kwargs)))
    return key.build()


def _build_method_cache_key(
    func: Callable[..., object],
    args: tuple[CacheValue, ...],
    kwargs: dict[str, CacheValue],
    prefix: str | None = None,
) -> str:
    """Build cache key for a method, excluding the bound instance.

    The module-qualified ``__qualname__`` (``module.Class.method``) keeps
    methods of same-named classes in different modules from colliding, and
    stays stable when called from a subclass instance.
    """
    func_name = (
        f"{getattr(func, '__module__', '<unknown>')}."
        f"{getattr(func, '__qualname__', '<unknown>')}"
    )
    key = CacheKey(prefix or func_name)
    _ = key.add(CacheKey.hash(_stable_signature(args, kwargs)))
    return key.build()


def cached(
    ttl: int = 300,
    prefix: str | None = None,
    key_builder: Callable[..., str] | None = None,
    backend: CacheBackend | None = None,
    namespace: str = "decorators",
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Cache function results in Redis.

    Args:
        ttl: Time-to-live in seconds (0 = no expiry)
        prefix: Custom key prefix (default: function name)
        key_builder: Custom key builder function(*args, **kwargs) -> str
        backend: Cache backend (default: RedisCache)
        namespace: Cache namespace

    Usage:

        @cached(ttl=600)
        async def get_entity(entity_id: str):
            return await Entity.get(id=entity_id)

        # Cache is automatically used
        entity = await get_entity("uuid-here")
    """

    def decorator(
        func: Callable[P, Awaitable[R]],
    ) -> Callable[P, Awaitable[R]]:
        """Decorate an async function with cache read/write logic."""

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            """Call ``func``, serving cached results when available."""
            nonlocal backend
            if backend is None:
                from tortoise_extended.cache.redis import RedisCache

                backend = RedisCache.get_backend(namespace=namespace, default_ttl=ttl)

            cache_key = _build_cache_key(
                func,
                cast(tuple[CacheValue, ...], args),
                cast(dict[str, CacheValue], kwargs),
                prefix,
                key_builder,
            )

            # Try cache
            try:
                cached_value = await backend.get(cache_key)
                if cached_value is not None:
                    return cast(R, cached_value)
            except CacheError:
                logger.debug("Cache read error for key %s", cache_key, exc_info=True)

            # Cache stampede control: on concurrent misses for the same key
            # only one coroutine executes the function; the others await the
            # shared future.
            claimed, future = _single_flight.claim(cache_key)
            if not claimed:
                return cast(R, await future)

            try:
                # Execute function
                result = await func(*args, **kwargs)

                # Store in cache
                if result is not None:
                    with contextlib.suppress(CacheError):
                        await backend.set(cache_key, cast(CacheValue, result), ttl=ttl)
                if not future.done():
                    future.set_result(cast(CacheValue, result))
                return result
            except BaseException as exc:
                # Propagate the failure to awaiters instead of leaving them
                # hanging on an unresolved future.
                if not future.done():
                    future.set_exception(exc)
                # Retrieve the exception now so that, when only the claimant
                # observed the failure (no concurrent awaiter), asyncio never
                # emits a spurious "Future exception was never retrieved"
                # warning. If a concurrent waiter is awaiting the future, its
                # ``await`` still raises this same exception regardless.
                _ = future.exception()
                raise
            finally:
                _single_flight.release(cache_key, future)

        # Expose cache control methods
        def _invalidate(*_a: CacheValue, **_kw: CacheValue) -> Awaitable[None]:
            """Invalidate cache for this decorated function."""
            return _invalidate_cached(
                func,
                _a,
                _kw,
                prefix,
                key_builder,
                namespace,
                backend,
            )

        def _cache_key(*a: CacheValue, **kw: CacheValue) -> str:
            """Get cache key for given arguments."""
            return _build_cache_key(func, a, kw, prefix, key_builder)

        setattr(wrapper, "invalidate", _invalidate)
        setattr(wrapper, "cache_key", _cache_key)

        return wrapper

    return decorator


def cached_method(
    ttl: int = 300,
    prefix: str | None = None,
    namespace: str = "methods",
) -> Callable[
    [Callable[Concatenate[T, P], Awaitable[R]]],
    Callable[Concatenate[T, P], Awaitable[R]],
]:
    """Cache method results in Redis.

    The first argument (self/cls) is excluded from the cache key.

    Usage:

        class EntityService:
            @cached_method(ttl=300)
            async def get_entity(self, entity_id: str):
                return await Entity.get(id=entity_id)
    """

    def decorator(
        func: Callable[Concatenate[T, P], Awaitable[R]],
    ) -> Callable[Concatenate[T, P], Awaitable[R]]:
        """Decorate an async method with cache read/write logic."""

        @functools.wraps(func)
        async def wrapper(self: T, *args: P.args, **kwargs: P.kwargs) -> R:
            """Call ``func``, serving cached results when available."""
            from tortoise_extended.cache.redis import RedisCache

            backend = RedisCache.get_backend(namespace=namespace, default_ttl=ttl)

            # Build key without self
            cache_key = _build_method_cache_key(
                func,
                cast(tuple[CacheValue, ...], args),
                cast(dict[str, CacheValue], kwargs),
                prefix,
            )

            # Try cache
            try:
                cached_value = await backend.get(cache_key)
                if cached_value is not None:
                    return cast(R, cached_value)
            except CacheError:
                logger.debug("Cache read error for method %s", cache_key, exc_info=True)

            # Cache stampede control (same contract as @cached).
            claimed, future = _single_flight.claim(cache_key)
            if not claimed:
                return cast(R, await future)

            try:
                # Execute method
                result = await func(self, *args, **kwargs)

                # Store in cache
                if result is not None:
                    with contextlib.suppress(CacheError):
                        await backend.set(cache_key, cast(CacheValue, result), ttl=ttl)
                if not future.done():
                    future.set_result(cast(CacheValue, result))
                return result
            except BaseException as exc:
                if not future.done():
                    future.set_exception(exc)
                # Retrieve the exception so a lone claimant (no concurrent
                # awaiter) does not leak a "Future exception was never
                # retrieved" asyncio warning. Concurrent awaiters still
                # receive the exception via ``await future``.
                _ = future.exception()
                raise
            finally:
                _single_flight.release(cache_key, future)

        # Expose cache control methods, mirroring the @cached API.
        def _invalidate(*_a: CacheValue, **_kw: CacheValue) -> Awaitable[None]:
            """Invalidate cache for this decorated method."""
            return _invalidate_cached(
                func,
                _a,
                _kw,
                prefix,
                None,
                namespace,
                None,
            )

        def _cache_key(*a: CacheValue, **kw: CacheValue) -> str:
            """Get cache key for given arguments (self excluded)."""
            return _build_method_cache_key(func, a, kw, prefix)

        setattr(wrapper, "invalidate", _invalidate)
        setattr(wrapper, "cache_key", _cache_key)

        return wrapper

    return decorator


async def _invalidate_cached(
    func: Callable[..., object],
    args: tuple[CacheValue, ...],
    kwargs: dict[str, CacheValue],
    prefix: str | None,
    key_builder: Callable[..., str] | None,
    namespace: str,
    backend: CacheBackend | None = None,
) -> None:
    """Invalidate a cached function call.

    The *backend* parameter lets ``wrapper.invalidate()`` target the exact
    backend the decorated call wrote to. When None (e.g. ``@cached_method``
    helpers), fall back to the default Redis backend for *namespace*.
    """
    if backend is None:
        from tortoise_extended.cache.redis import RedisCache

        backend = RedisCache.get_backend(namespace=namespace)
    cache_key = _build_cache_key(func, args, kwargs, prefix, key_builder)
    _ = await backend.delete(cache_key)


def invalidate(
    *patterns: str,
    namespace: str = "decorators",
    key_func: Callable[..., str] | None = None,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    """Invalidate cache entries when decorated function is called.

    Args:
        patterns: Key patterns to invalidate (supports * wildcards)
        namespace: Cache namespace
        key_func: Custom function to generate invalidation keys

    Usage:

        @invalidate("*", namespace="entity")
        async def update_entity(entity_id: str, data: dict):
            await Entity.filter(id=entity_id).update(**data)

    Patterns are namespace-relative: the backend prefixes them with
    ``namespace:`` before scanning, so a pattern must not repeat the
    namespace (``"entity:*"`` under ``namespace="entity"`` scans
    ``entity:entity:*`` and matches nothing). Pass ``"*"`` to clear the
    namespace.
    """

    def decorator(
        func: Callable[P, Awaitable[R]],
    ) -> Callable[P, Awaitable[R]]:
        """Decorate an async function with post-call cache invalidation."""

        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            """Call ``func``, then invalidate matching cache entries."""
            from tortoise_extended.cache.redis import RedisCache

            backend = RedisCache.get_backend(namespace=namespace)

            # Execute function first
            result = await func(*args, **kwargs)

            # Invalidate cache
            try:
                if key_func:
                    key = key_func(*args, **kwargs)
                    _ = await backend.delete(key)
                else:
                    for pattern in patterns:
                        _ = await backend.delete_pattern(pattern)
            except CacheError:
                logger.debug(
                    "Cache invalidation error for patterns %s", patterns, exc_info=True
                )

            return result

        return wrapper

    return decorator
