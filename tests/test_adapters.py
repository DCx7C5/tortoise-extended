"""Structural tests for the optional adapter protocols in ``tortoise_extended.adapters``.

Pure, no database: the protocols are plain ``typing.Protocol`` declarations
(not ``@runtime_checkable``) that name the shape of an application-supplied
adapter. These tests prove simple fake classes conform structurally, that the
module imports only the standard library, that the names are root-exported in
sorted ``__all__``, and that a reranker adapter composes with the
``HybridRetriever`` reranker hook callable contract.
"""

import ast
import asyncio
import inspect
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

import tortoise_extended
from tortoise_extended import (
    BaseBM25RankerAdapter,
    BaseEmbeddingAdapter,
    BaseGraphEngineAdapter,
    BaseLLMAdapter,
    BaseRerankerAdapter,
    RetrieverHit,
)
from tortoise_extended.adapters import __all__ as ADAPTERS_ALL
from tortoise_extended.expressions.hybrid_retriever import RerankerFn


# ---------------------------------------------------------------------------
# Fakes — no inheritance, no registration, just the matching methods
# ---------------------------------------------------------------------------


class FakeGraphEngine:
    """Structurally a ``BaseGraphEngineAdapter``."""

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def traverse(
        self,
        *,
        seed_id: int | str,
        max_hops: int = 2,
        direction: str = "both",
        edge_type: str | None = None,
        max_results: int = 20,
    ) -> list[tuple[int | str, int]]:
        self.calls.append(
            {
                "seed_id": seed_id,
                "max_hops": max_hops,
                "direction": direction,
                "edge_type": edge_type,
                "max_results": max_results,
            }
        )
        return [(seed_id, 0)][:max_results]


class FakeBM25Ranker:
    """Structurally a ``BaseBM25RankerAdapter``."""

    async def search(
        self, query: str, *, limit: int = 20
    ) -> list[tuple[int | str, float]]:
        return [(query, 1.0)][:limit]


class FakeReranker:
    """Structurally a ``BaseRerankerAdapter``."""

    def __init__(self, reverse: bool = True) -> None:
        self.reverse = reverse
        self.seen: list[int] = []

    def __call__(
        self, hits: list[RetrieverHit[object]]
    ) -> Sequence[RetrieverHit[object]]:
        self.seen.append(len(hits))
        ordered = sorted(hits, key=lambda hit: hit.score, reverse=not self.reverse)
        return ordered


class FakeEmbedder:
    """Structurally a ``BaseEmbeddingAdapter``."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text)), 1.0] for text in texts]


class FakeLLM:
    """Structurally a ``BaseLLMAdapter``."""

    async def complete(self, prompt: str, *, max_tokens: int = 256) -> str:
        return prompt[:max_tokens]


# ---------------------------------------------------------------------------
# Export surface
# ---------------------------------------------------------------------------


class TestAdapterExports:
    """Protocol names live in ``tortoise_extended.adapters`` and the root."""

    EXPECTED = {
        "BaseBM25RankerAdapter",
        "BaseEmbeddingAdapter",
        "BaseGraphEngineAdapter",
        "BaseLLMAdapter",
        "BaseRerankerAdapter",
    }

    def test_all_matches_protocol_names(self) -> None:
        assert set(ADAPTERS_ALL) == self.EXPECTED

    def test_all_is_sorted(self) -> None:
        assert list(ADAPTERS_ALL) == sorted(ADAPTERS_ALL)

    def test_root_exports_are_the_same_objects(self) -> None:
        for name in self.EXPECTED:
            assert getattr(tortoise_extended, name) is getattr(
                tortoise_extended.adapters, name
            )

    def test_root_all_contains_every_protocol(self) -> None:
        for name in self.EXPECTED:
            assert name in tortoise_extended.__all__


# ---------------------------------------------------------------------------
# Module hygiene
# ---------------------------------------------------------------------------


class TestAdapterModuleIsDependencyFree:
    """``adapters.py`` imports only the standard library (typing surface)."""

    def test_imports_are_stdlib_only(self) -> None:
        source = Path(tortoise_extended.adapters.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        assert imported <= {"collections.abc", "typing"}, imported

    def test_no_optional_engine_module_imported(self) -> None:
        for module in ("age", "paradedb", "pg_search", "psycopg", "tortoise"):
            assert not hasattr(tortoise_extended.adapters, module)

    def test_protocols_are_not_runtime_checkable(self) -> None:
        for protocol in (
            BaseGraphEngineAdapter,
            BaseBM25RankerAdapter,
            BaseRerankerAdapter,
            BaseEmbeddingAdapter,
            BaseLLMAdapter,
        ):
            with pytest.raises(TypeError):
                isinstance(object(), protocol)


# ---------------------------------------------------------------------------
# Structural conformance
# ---------------------------------------------------------------------------


class TestGraphEngineAdapterConformance:
    """A plain class with ``async traverse`` satisfies the protocol."""

    def test_assignment_is_structural(self) -> None:
        adapter: BaseGraphEngineAdapter = FakeGraphEngine()
        result = asyncio.run(adapter.traverse(seed_id=7, max_hops=3))
        assert result == [(7, 0)]

    def test_signature_names_match_protocol(self) -> None:
        protocol_sig = inspect.signature(BaseGraphEngineAdapter.traverse)
        fake_sig = inspect.signature(FakeGraphEngine.traverse)
        assert list(protocol_sig.parameters) == list(fake_sig.parameters)
        assert fake_sig.parameters["seed_id"].kind is inspect.Parameter.KEYWORD_ONLY

    def test_defaults_match_protocol(self) -> None:
        protocol_sig = inspect.signature(BaseGraphEngineAdapter.traverse)
        fake_sig = inspect.signature(FakeGraphEngine.traverse)
        for name, parameter in protocol_sig.parameters.items():
            assert fake_sig.parameters[name].default == parameter.default


class TestBM25RankerAdapterConformance:
    """A plain class with ``async search`` satisfies the protocol."""

    def test_assignment_is_structural(self) -> None:
        adapter: BaseBM25RankerAdapter = FakeBM25Ranker()
        result = asyncio.run(adapter.search("graph", limit=3))
        assert result == [("graph", 1.0)]

    def test_signature_names_match_protocol(self) -> None:
        protocol_sig = inspect.signature(BaseBM25RankerAdapter.search)
        fake_sig = inspect.signature(FakeBM25Ranker.search)
        assert list(protocol_sig.parameters) == list(fake_sig.parameters)


class TestRerankerAdapterConformance:
    """A callable class satisfies the re-ranker protocol."""

    def test_assignment_is_structural(self) -> None:
        adapter: BaseRerankerAdapter[RetrieverHit[object]] = FakeReranker()
        assert callable(adapter)

    def test_call_signature_matches_protocol(self) -> None:
        protocol_sig = inspect.signature(BaseRerankerAdapter.__call__)
        fake_sig = inspect.signature(FakeReranker.__call__)
        assert list(protocol_sig.parameters) == list(fake_sig.parameters)

    def test_composes_with_retriever_reranker_hook(self) -> None:
        """A ``BaseRerankerAdapter`` is assignable to ``RerankerFn`` and works."""
        adapter: BaseRerankerAdapter[RetrieverHit[object]] = FakeReranker(reverse=False)
        hook: RerankerFn[object] = adapter
        hits = [
            RetrieverHit(node=SimpleNamespace(name="low"), score=0.1),
            RetrieverHit(node=SimpleNamespace(name="high"), score=0.9),
        ]

        reordered = list(hook(hits))

        assert [hit.score for hit in reordered] == [0.9, 0.1]
        assert isinstance(adapter, FakeReranker)
        assert adapter.seen == [2]


class TestEmbeddingAdapterConformance:
    """A plain class with ``async embed`` satisfies the protocol."""

    def test_assignment_is_structural(self) -> None:
        adapter: BaseEmbeddingAdapter = FakeEmbedder()
        result = asyncio.run(adapter.embed(["ab", "abc"]))
        assert result == [[2.0, 1.0], [3.0, 1.0]]

    def test_signature_names_match_protocol(self) -> None:
        protocol_sig = inspect.signature(BaseEmbeddingAdapter.embed)
        fake_sig = inspect.signature(FakeEmbedder.embed)
        assert list(protocol_sig.parameters) == list(fake_sig.parameters)


class TestLLMAdapterConformance:
    """A plain class with ``async complete`` satisfies the protocol."""

    def test_assignment_is_structural(self) -> None:
        adapter: BaseLLMAdapter = FakeLLM()
        result = asyncio.run(adapter.complete("rewrite this", max_tokens=4))
        assert result == "rewr"

    def test_signature_names_match_protocol(self) -> None:
        protocol_sig = inspect.signature(BaseLLMAdapter.complete)
        fake_sig = inspect.signature(FakeLLM.complete)
        assert list(protocol_sig.parameters) == list(fake_sig.parameters)
