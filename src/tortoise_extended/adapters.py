"""Optional adapter protocols for external / advanced engines.

These ``typing.Protocol`` definitions are a purely **optional** structural
contract layer. They name the shapes an application-supplied adapter needs so
it can plug into retrieval code without adding a dependency to
``tortoise-extended`` itself:

* specialized graph engines (:class:`BaseGraphEngineAdapter`),
* stronger BM25 / keyword rankers (:class:`BaseBM25RankerAdapter`),
* external re-rankers (:class:`BaseRerankerAdapter`),
* in-database / external embedding and LLM calls
  (:class:`BaseEmbeddingAdapter`, :class:`BaseLLMAdapter` — P3/niche, opt-in).

Nothing in core imports or depends on an implementation. No adapter is
registered in :data:`tortoise_extended.lifecycle.EXTENSIONS` or the Docker init
scripts, so the package keeps working with PostgreSQL alone when none is
supplied. Reference implementations stay outside core (an optional extra, an
application module, or a separate package). Prefer composition over
inheritance: an adapter is accepted where its shape matches, never because it
subclasses a base.

The protocols are deliberately **plain** (not ``@runtime_checkable``): they are
for static structural checking only, so ``isinstance`` checks are not provided
and conformance is never validated at runtime. Parameterized generic protocols
could not support ``isinstance`` checks anyway.

Non-integrated by design: ``pg_search`` / ParadeDB (BM25), Apache AGE /
pgGraph (specialized graph engines) and ``pg_stat_statements`` remain optional
and outside core — see ``docs/architecture/design-decisions.md`` and
:doc:`docs/guides/adapters` (``docs/guides/adapters.md``).

Usage::

    from collections.abc import Sequence

    from tortoise_extended import BaseRerankerAdapter, RetrieverHit

    class CrossEncoderReranker:  # no inheritance needed
        def __call__(
            self, hits: list[RetrieverHit[Entity]]
        ) -> Sequence[RetrieverHit[Entity]]:
            return sorted(hits, key=lambda hit: hit.score, reverse=True)

    adapter: BaseRerankerAdapter[RetrieverHit[Entity]] = CrossEncoderReranker()
"""

from collections.abc import Sequence
from typing import Protocol

__all__ = [
    "BaseBM25RankerAdapter",
    "BaseEmbeddingAdapter",
    "BaseGraphEngineAdapter",
    "BaseLLMAdapter",
    "BaseRerankerAdapter",
]


class BaseGraphEngineAdapter(Protocol):
    """Optional structural contract for a specialized graph engine backend.

    Implement when the plain recursive-CTE builders (``GraphTraversal`` /
    ``GraphVectorSearch``) are a measured bottleneck and your application
    supplies a dedicated graph engine (for example Apache AGE / pgGraph,
    which stays non-integrated). Core never imports an implementation and this
    protocol is never part of ``lifecycle.EXTENSIONS`` or Docker init.

    Keys are the node-key values (integer primary keys or string/UUID keys).
    """

    async def traverse(
        self,
        *,
        seed_id: int | str,
        max_hops: int = 2,
        direction: str = "both",
        edge_type: str | None = None,
        max_results: int = 20,
    ) -> list[tuple[int | str, int]]:
        """Return reachable nodes as ordered ``(node_key, hops)`` pairs.

        :param seed_id: Starting node key value.
        :param max_hops: Maximum traversal depth from the seed.
        :param direction: ``"outgoing"``, ``"incoming"``, or ``"both"``.
        :param edge_type: Optional edge type filter (``None`` = all types).
        :param max_results: Maximum number of nodes to return.
        :returns: ``(node_key, hops)`` pairs, best (smallest hop count) first.
        """
        ...


class BaseBM25RankerAdapter(Protocol):
    """Optional structural contract for a stronger BM25 / keyword ranker.

    Implement when PostgreSQL FTS ranking is not enough and your application
    supplies a BM25 engine (for example ``pg_search`` / ParadeDB, which stays
    non-integrated and must never become a hard dependency or join
    ``lifecycle.EXTENSIONS``). Scores are higher-is-better so they can be fused
    with the existing fusion helpers.
    """

    async def search(
        self,
        query: str,
        *,
        limit: int = 20,
    ) -> list[tuple[int | str, float]]:
        """Rank documents for *query*.

        :param query: Keyword query text.
        :param limit: Maximum number of documents to return.
        :returns: ``(document_key, score)`` pairs, highest score first.
        """
        ...


class BaseRerankerAdapter[HitT](Protocol):
    """Optional callable contract for an external re-ranker.

    Composes directly with the :class:`~tortoise_extended.HybridRetriever`
    ``reranker`` hook: parameterize it with ``RetrieverHit[ModelT]`` and an
    implementation with
    ``__call__(list[RetrieverHit[ModelT]]) -> Sequence[RetrieverHit[ModelT]]``
    is assignable to the hook's ``RerankerFn[ModelT]``. The hook is invoked
    synchronously on the hydrated fused hit list before truncation to
    ``max_results``, so an async client must be resolved inside the callable.
    """

    def __call__(self, hits: list[HitT]) -> Sequence[HitT]:
        """Reorder *hits* and return the re-ranked sequence.

        :param hits: Hydrated fused hits in fused order.
        :returns: Hits in the new order (the same items, reordered).
        """
        ...


class BaseEmbeddingAdapter(Protocol):
    """Optional structural contract for in-database / external embeddings.

    P3/niche and opt-in: implement when embeddings come from a database-side
    or external service instead of application code. Never a hard dependency.
    """

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed *texts* in one batch.

        :param texts: Input strings in order.
        :returns: One embedding vector per input string, in input order.
        """
        ...


class BaseLLMAdapter(Protocol):
    """Optional structural contract for in-database / external LLM calls.

    P3/niche and opt-in: implement when a database-side or external language
    model is used for query rewriting or generation. Never a hard dependency.
    """

    async def complete(self, prompt: str, *, max_tokens: int = 256) -> str:
        """Return a completion for *prompt*.

        :param prompt: Prompt text.
        :param max_tokens: Upper bound on generated tokens.
        :returns: The completion text.
        """
        ...
