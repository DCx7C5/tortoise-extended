# Decay & Recency Scoring


Pure, deterministic, synchronous helpers that turn an elapsed age into a
`(0, 1]` relevance weight with exponential half-life decay — for aging memory
facts, recency boosts or re-ranking windows. No database access, no SQL, no
embedding or LLM dependency.

## Import

```python
from tortoise_extended import decay_score, recency_score
```

Both names are also re-exported from `tortoise_extended.expressions`.

## Curve

Both helpers share one curve:

```text
weight = 0.5 ** (age_seconds / half_life_seconds)
```

| Age | Weight |
|-----|--------|
| `0` | `1.0` |
| `0.5 × half_life` | `≈ 0.7071` |
| `1 × half_life` | `0.5` |
| `2 × half_life` | `0.25` |
| very large | underflows to `0.0` |

## decay_score

```python
decay_score(age_seconds: float, *, half_life_seconds: float) -> float
```

Maps an age in seconds to the half-life weight.

- `half_life_seconds` must be finite and positive; otherwise `ValueError`.
- `age_seconds` must be finite and non-negative; otherwise `ValueError`.
- `half_life_seconds` is keyword-only — no implicit default.

```python
from tortoise_extended import decay_score

decay_score(0.0, half_life_seconds=3600.0)    # 1.0
decay_score(3600.0, half_life_seconds=3600.0) # 0.5
decay_score(7200.0, half_life_seconds=3600.0) # 0.25
```

## recency_score

```python
recency_score(
    observed_at: datetime,
    *,
    now: datetime | None = None,
    half_life_seconds: float = 86400.0,
) -> float
```

Maps an observation timestamp to the same curve using the age
`now - observed_at`.

- `observed_at` and `now` must be timezone-aware; naive datetimes raise
  `ValueError` (the library's temporal columns are `use_tz=True`).
- `now` defaults to the current UTC time (`datetime.now(UTC)`).
- A timestamp **in the future** relative to `now` is clamped to age zero and
  scores `1.0` — the helper never rewards a future observation.
- `half_life_seconds` defaults to one day (`86400.0`); it must be finite and
  positive.

```python
from datetime import UTC, datetime, timedelta

from tortoise_extended import recency_score

now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
observed = now - timedelta(hours=3)
recency_score(observed, now=now, half_life_seconds=3600.0)  # 0.125
```

Timestamps in different time zones are compared by instant; the offset does
not matter.

## Semantics and scope

- **Pure function of age.** `recency_score` knows nothing about
  `valid_to` / soft-delete state. Whether a retired row should be excluded is
  the caller's query's job — filter `valid_to IS NULL` (see
  [Memory Primitives](memory.md)) before scoring.
- **Bounded and deterministic.** Same inputs always produce the same float;
  there is no randomness and no clock read unless `now` is omitted.
- **Combinable with fusion.** Scale or add the weight to retrieval scores
  before [fusion](fusion.md) — e.g. multiply a `HybridSearch` score by
  `recency_score(...)`, or pass it as an extra score list to
  `weighted_score_fusion`.
- **No server-side equivalent.** The helpers run in Python; use them for
  post-retrieval re-ranking or application-side memory decay, not as SQL
  predicates.

## See also

- [Memory Primitives](memory.md) — `TemporalMemoryMixin`, `supersede`,
  `ProvenanceMixin`
- [Fusion](fusion.md) — RRF, weighted score fusion and MMR re-ranking
- [Hybrid Retriever](hybrid-retriever.md) — one-call retrieval with a reranker
  hook
