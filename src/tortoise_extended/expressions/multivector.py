"""Multi-vector late-interaction (max-sim) scoring for retrieval over pgvector.

Pure, deterministic, synchronous helper that computes the ColBERT-style
late-interaction score between two collections of per-token vectors.  It
performs no database access and depends on nothing beyond the standard
library, so it composes with any retrieval or re-ranking pipeline without
adding ``numpy`` or a new field type — ``VectorField`` stays single-vector.

Companion-table recipe (docs)
-----------------------------

Store one row per token vector in a companion table keyed back to the chunk,
and index the token column with pgvector's HNSW operator class.  Tortoise does
not model a multi-vector column, so the table is created with raw DDL
(PostgreSQL-only; ``CREATE EXTENSION vector`` first)::

    CREATE TABLE chunk_token_embedding (
        chunk_id bigint NOT NULL,
        token_index smallint NOT NULL,
        embedding vector(128) NOT NULL,
        PRIMARY KEY (chunk_id, token_index)
    );

    CREATE INDEX chunk_token_embedding_hnsw
        ON chunk_token_embedding
        USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64);

``chunk_id`` references the owning chunk's primary key and ``token_index`` is
the zero-based position of the token inside that chunk.  Query the table for
candidate chunks with the shipped pgvector distance filters / ``VectorField``
SQL, fetch each candidate's token rows, and score the shortlist here — the
max-sim is an application-side pass, not a SQL aggregate.  The full recipe
(fetching candidates per query token, then re-ranking with :func:`max_sim`)
lives in ``docs/api/vector-field.md``; the design rationale is recorded in
``docs/architecture/design-decisions.md`` (OD-16).

Scoring
-------

``max_sim(query_vectors, doc_vectors)`` compares every query token vector
``q`` against every document token vector ``d`` using cosine similarity
(``dot(q, d) / (||q|| ||d||)``), keeps the maximum over the document tokens
for that ``q``, and sums those maxima over the query tokens::

    score = sum(max(cosine(q, d) for d in doc_vectors) for q in query_vectors)

- **Empty collection** — if either ``query_vectors`` or ``doc_vectors`` is
  empty the score is ``0.0`` (no query token has a document token to match;
  an empty document is never rewarded).
- **Zero norm** — if either vector of a pair has zero norm (including a
  zero-dimensional vector) its cosine similarity is defined as ``0.0`` rather
  than raising ``ZeroDivisionError``.
- **Dimension mismatch** — every query vector must have the same length as
  every document vector; any mismatch raises ``ValueError``.  This helper is
  a pure scoring function (like :mod:`tortoise_extended.expressions.fusion`
  and :mod:`tortoise_extended.expressions.decay`), so it follows their
  ``ValueError`` convention for invalid arguments; ``VectorFieldError`` is
  reserved for ``VectorField`` column values and its SQL filter encoders.
- **Range** — each cosine is in ``[-1, 1]`` up to floating-point rounding, so
  the score is in ``[-len(query_vectors), len(query_vectors)]`` (roughly;
  ``[0, len(query_vectors)]`` for typical non-negative embeddings).

Usage::

    from tortoise_extended.expressions.multivector import max_sim

    max_sim([[1.0, 0.0]], [[1.0, 0.0], [0.0, 1.0]])  # 1.0
    max_sim([[1.0, 0.0], [0.0, 1.0]], [[1.0, 0.0]])  # 1.0
    max_sim([[1.0, 0.0]], [])                        # 0.0
    max_sim([[1.0, 0.0]], [[0.0, 1.0]])              # 0.0
    max_sim([[1.0, 0.0]], [[1.0, 0.0, 0.0]])         # raises ValueError
"""

import math
from collections.abc import Sequence

__all__ = ["max_sim"]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Return the cosine similarity of two equal-length vectors.

    Args:
        a: First vector.
        b: Second vector; must have the same length as *a*.

    Returns:
        ``dot(a, b) / (||a|| * ||b||)``, or ``0.0`` when either vector has
        zero norm.  The value is in ``[-1, 1]`` up to floating-point rounding.

    Raises:
        ValueError: If *a* and *b* have different lengths.
    """
    if len(a) != len(b):
        raise ValueError(f"vector dimension mismatch: {len(a)} != {len(b)}")
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for x, y in zip(a, b, strict=True):
        dot += x * y
        norm_a += x * x
        norm_b += y * y
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def max_sim(
    query_vectors: Sequence[Sequence[float]],
    doc_vectors: Sequence[Sequence[float]],
) -> float:
    """Return the late-interaction max-sim score between two token-vector sets.

    For each query token vector, take the maximum cosine similarity over all
    document token vectors and sum those maxima::

        sum(max(cosine(q, d) for d in doc_vectors) for q in query_vectors)

    Args:
        query_vectors: Per-token query vectors.
        doc_vectors: Per-token document vectors.

    Returns:
        The summed score in ``[-len(query_vectors), len(query_vectors)]`` up
        to floating-point rounding.  ``0.0`` when either collection is empty.
        A pair where either vector has zero norm scores ``0.0`` instead of
        raising.

    Raises:
        ValueError: If a query vector and a document vector have different
            lengths.  Pure scoring helpers follow the ``ValueError``
            convention of :mod:`tortoise_extended.expressions.fusion` and
            :mod:`tortoise_extended.expressions.decay`; ``VectorFieldError``
            belongs to ``VectorField`` column validation and SQL filters.
    """
    if not query_vectors or not doc_vectors:
        return 0.0
    total = 0.0
    for query_vector in query_vectors:
        best = -math.inf
        for doc_vector in doc_vectors:
            similarity = _cosine(query_vector, doc_vector)
            if similarity > best:
                best = similarity
        total += best
    return total
