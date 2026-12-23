# Optional Engine & Model Adapters

`tortoise_extended.adapters` defines **optional structural protocols** for
integrations that deliberately live outside core. They are typing contracts
only: no implementation, no registry and no runtime dispatch ship in
`tortoise-extended`.

## The Protocols

| Protocol | Purpose | Contract |
|----------|---------|----------|
| `BaseGraphEngineAdapter` | Specialized graph engine (e.g. Apache AGE / pgGraph) | `async traverse(*, seed_id, max_hops=2, direction="both", edge_type=None, max_results=20) -> list[tuple[int \| str, int]]` (`(node_key, hops)` pairs) |
| `BaseBM25RankerAdapter` | Stronger BM25 / keyword ranker (e.g. `pg_search` / ParadeDB) | `async search(query, *, limit=20) -> list[tuple[int \| str, float]]` (`(document_key, score)` pairs, highest first) |
| `BaseRerankerAdapter[HitT]` | External re-ranker | `__call__(hits: list[HitT]) -> Sequence[HitT]` |
| `BaseEmbeddingAdapter` | In-database / external embedding calls (P3/niche, opt-in) | `async embed(texts: Sequence[str]) -> list[list[float]]` |
| `BaseLLMAdapter` | In-database / external LLM calls (P3/niche, opt-in) | `async complete(prompt, *, max_tokens=256) -> str` |

All five are exported from the package root:

```python
from tortoise_extended import (
    BaseBM25RankerAdapter,
    BaseEmbeddingAdapter,
    BaseGraphEngineAdapter,
    BaseLLMAdapter,
    BaseRerankerAdapter,
)
```

## When (and Why) to Use Them

Use an adapter protocol when your application needs a capability the core
package deliberately does not provide:

- a dedicated graph engine because recursive-CTE traversal is a measured
  bottleneck (`BaseGraphEngineAdapter`),
- BM25 ranking because PostgreSQL `ts_rank_cd` is not enough
  (`BaseBM25RankerAdapter`),
- a cross-encoder or hosted re-ranking service after fusion
  (`BaseRerankerAdapter`),
- database-side or external embeddings / generation
  (`BaseEmbeddingAdapter`, `BaseLLMAdapter` — P3/niche, opt-in).

Do **not** use them for capabilities core already ships: `HybridSearch`,
`GraphVectorSearch`, `GraphTraversal`, `Graph`, `HybridRetriever`, and the
fusion helpers (`reciprocal_rank_fusion`, `weighted_score_fusion`,
`diversity_rerank`). Those remain the default PostgreSQL-only path.

The protocols are **ordinary structural `typing.Protocol` classes** — no
inheritance, no import, no registration. Implement the matching methods on
your own class (or use a callable for `BaseRerankerAdapter`) and core accepts
it wherever the shape matches. They are plain protocols, not
`@runtime_checkable`: conformance is checked statically, never at runtime.

## Structural Example

```python
from collections.abc import Sequence

from tortoise_extended import BaseRerankerAdapter, HybridRetriever, RetrieverHit


class CrossEncoderReranker:  # no base class, no import from your adapter package
    """Re-rank hydrated fused hits with an external model."""

    def __call__(
        self, hits: list[RetrieverHit[Entity]]
    ) -> Sequence[RetrieverHit[Entity]]:
        return sorted(hits, key=lambda hit: hit.score, reverse=True)


retriever = HybridRetriever(
    Entity,
    edge_model=Relationship,
    reranker=CrossEncoderReranker(),
)
```

The same works for an async engine:

```python
from collections.abc import Sequence


class PgSearchRanker:  # structurally a BaseBM25RankerAdapter
    async def search(
        self, query: str, *, limit: int = 20
    ) -> list[tuple[int | str, float]]:
        rows = await my_bm25_client.query(query, limit=limit)
        return [(row.doc_id, row.score) for row in rows]
```

## Composing with the `HybridRetriever` Reranker Hook

`HybridRetriever(reranker=...)` accepts a callable
`RerankerFn[ModelT] = Callable[[list[RetrieverHit[ModelT]]], Sequence[RetrieverHit[ModelT]]]`.
A `BaseRerankerAdapter[RetrieverHit[ModelT]]` implementation has exactly that
shape, so it can be passed directly to the hook:

1. The hook runs on the hydrated fused hits (after hydration, before
   truncation to `max_results`).
2. The returned sequence is coerced to a list and every item is validated as a
   `RetrieverHit`; anything else raises `HybridSearchError`.
3. The reranker is invoked synchronously. A hosted/async reranker must resolve
   its async client inside `__call__` (the hook signature is not async).

See [Hybrid Retriever](../api/hybrid-retriever.md) for the full search and
fusion contract.

## Guarantees

- **No hard dependencies.** `adapters` imports only the standard library
  (`collections.abc`, `typing`); supplying no adapter keeps the package
  PostgreSQL-only.
- **Never in startup DDL.** No adapter is part of `lifecycle.EXTENSIONS`, and
  none is installed by the Docker init scripts. `ensure_extensions()` /
  `setup()` create only the seven core extensions.
- **Implementations stay outside core.** Put them in an optional extra, an
  application module, or a separate package — never add them to the core
  import graph.
- **Composition over inheritance.** Structural conformance is enough; nothing
  needs to inherit from a protocol or register itself.

## What Stays Out of Core

| Candidate | Status |
|-----------|--------|
| `pg_search` / ParadeDB (BM25) | Optional integration only — **not integrated**; must never join `lifecycle.EXTENSIONS` or Docker init; the digest-pinned PG 18 image is incompatible as shipped. Use `BaseBM25RankerAdapter` if you supply it yourself. |
| Apache AGE / pgGraph (specialized graph engine) | Not integrated — recorded ruling: plain tables + recursive CTEs are the deliberate design ([Why No Apache AGE?](../architecture/design-decisions.md#why-no-apache-age), [From Apache AGE](migration.md#from-apache-age)). Use `BaseGraphEngineAdapter` as an escape hatch only. |
| In-database embeddings / LLM calls | P3 / niche — opt-in protocol only (`BaseEmbeddingAdapter`, `BaseLLMAdapter`), never a hard dependency. |
| `pg_stat_statements` | Docs-only — not installed; setup and query recipe in [Performance Tuning](performance.md#statement-statistics-with-pg_stat_statements-opt-in-not-installed). |
