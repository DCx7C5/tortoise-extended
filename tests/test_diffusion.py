"""Pure validation tests for bounded fixed-iteration score diffusion.

``diffuse_scores`` propagates seed scores along live, in-namespace edges in a
single recursive CTE whose iteration counter bounds propagation to exactly
``iterations`` hops (row 4934 / OD-18, plan.md §AF.2).  The recurrence is
exact and deterministic: seed nodes start at their seed score, each iteration
pushes ``damping * score / out-degree`` (or the edge-weighted equivalent)
along outgoing edges, and the result is the unrounded sum over iterations
``0 .. iterations``.

The validation tests here run without a database.  The propagation tests live
in :mod:`tests.test_diffusion_live` and require the PostgreSQL dev container
(``docker-compose.dev.yml``: PostgreSQL 18 with pgvector on ``127.0.0.1:5434``,
database ``tortoise_test``); they are skipped when it is unreachable and the
DSN honours ``TORTOISE_TEST_DB``.
"""

import re

import pytest
from tortoise.models import Model

from tortoise_extended.exceptions import GraphTraversalError
from tortoise_extended.expressions.diffusion import diffuse_scores
from tests._diffusion_cases import (
    DiffEdge,
    DiffNode,
    NoSourceEdge,
    NoTargetEdge,
    _node_key,
)

# ---------------------------------------------------------------------------
# Validation - no database required
# ---------------------------------------------------------------------------


class TestDiffuseValidation:
    """Bad arguments fail fast with ``GraphTraversalError``, not a DB error."""

    @pytest.mark.parametrize("iterations", [0, -1, -7])
    async def test_iterations_must_be_positive(self, iterations: int) -> None:
        message = f"iterations must be a positive integer; got {iterations!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(
                DiffNode, DiffEdge, seeds={_node_key(1): 1.0}, iterations=iterations
            )

    @pytest.mark.parametrize(
        "iterations",
        [
            pytest.param(True, id="true"),
            pytest.param(False, id="false"),
            pytest.param(1.0, id="float"),
            pytest.param("2", id="str"),
            pytest.param(None, id="none"),
        ],
    )
    async def test_iterations_must_be_a_plain_int(
        self, iterations: int | float | str | bool | None
    ) -> None:
        message = f"iterations must be a positive integer; got {iterations!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(
                DiffNode, DiffEdge, seeds={_node_key(1): 1.0}, iterations=iterations
            )

    @pytest.mark.parametrize(
        "damping",
        [
            pytest.param("0.5", id="str"),
            pytest.param(None, id="none"),
            pytest.param(True, id="bool"),
        ],
    )
    async def test_damping_must_be_numeric(self, damping: str | None | bool) -> None:
        message = f"damping must be a number in [0, 1]; got {damping!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(
                DiffNode, DiffEdge, seeds={_node_key(1): 1.0}, damping=damping
            )

    @pytest.mark.parametrize(
        "damping",
        [
            pytest.param(-0.1, id="negative"),
            pytest.param(1.1, id="above-one"),
            pytest.param(float("nan"), id="nan"),
            pytest.param(float("inf"), id="inf"),
            pytest.param(float("-inf"), id="neg-inf"),
        ],
    )
    async def test_damping_must_be_finite_in_unit_interval(
        self, damping: float
    ) -> None:
        message = f"damping must be a finite number in [0, 1]; got {damping!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(
                DiffNode, DiffEdge, seeds={_node_key(1): 1.0}, damping=damping
            )

    @pytest.mark.parametrize(
        "namespace",
        [
            pytest.param("", id="empty"),
            pytest.param(" ", id="space"),
            pytest.param("\t\n", id="whitespace"),
        ],
    )
    async def test_blank_namespace_is_refused(self, namespace: str) -> None:
        message = f"namespace must be a non-empty string; got {namespace!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(
                DiffNode, DiffEdge, seeds={_node_key(1): 1.0}, namespace=namespace
            )

    @pytest.mark.parametrize(
        ("edge_model", "message"),
        [
            pytest.param(
                NoSourceEdge,
                "Unknown edge field 'source_id' on NoSourceEdge; "
                "expected one of id, target_id",
                id="missing-source",
            ),
            pytest.param(
                NoTargetEdge,
                "Unknown edge field 'target_id' on NoTargetEdge; "
                "expected one of id, source_id",
                id="missing-target",
            ),
        ],
    )
    async def test_edge_model_must_declare_endpoints(
        self, edge_model: type[Model], message: str
    ) -> None:
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(DiffNode, edge_model, seeds={_node_key(1): 1.0})

    async def test_empty_seeds_are_refused(self) -> None:
        message = "seeds must be a non-empty mapping of UUID to score; got {}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(DiffNode, DiffEdge, seeds={})

    @pytest.mark.parametrize(
        "key",
        [
            pytest.param("not-a-uuid", id="str-key"),
            pytest.param(123, id="int-key"),
        ],
    )
    async def test_seed_keys_must_be_uuid_instances(self, key: str | int) -> None:
        message = f"seeds keys must be UUID instances; got {key!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(DiffNode, DiffEdge, seeds={key: 1.0})

    @pytest.mark.parametrize(
        "score",
        [
            pytest.param(float("nan"), id="nan"),
            pytest.param(float("inf"), id="inf"),
            pytest.param(float("-inf"), id="neg-inf"),
            pytest.param("1.0", id="str"),
            pytest.param(None, id="none"),
            pytest.param(True, id="bool"),
        ],
    )
    async def test_seed_scores_must_be_finite(
        self, score: float | str | None | bool
    ) -> None:
        key = _node_key(1)
        message = f"seed score for {key!r} must be a finite number; got {score!r}"
        with pytest.raises(GraphTraversalError, match=re.escape(message)):
            await diffuse_scores(DiffNode, DiffEdge, seeds={key: score})
