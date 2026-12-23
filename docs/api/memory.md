# Memory Primitives — temporal validity and provenance

Bi-temporal agent-memory columns, a supersession helper, and provenance columns
with a metadata contract, imported from `tortoise_extended.models` only (model
primitives are never re-exported at the package root).

## Import

```python
from tortoise_extended.models import (
    ExtractionMetadata,
    ProvenanceMixin,
    TemporalMemoryMixin,
    supersede,
)
```

---

## TemporalMemoryMixin

Plain, **field-only** mixin declaring three timezone-aware (`use_tz=True`)
columns for versioned memory rows. It overrides no `save()` / `delete()` and
inherits no identity base, so it may **follow** the identity base — the
base-order rule for field-only mixins:

```python
class Fact(Model, TemporalMemoryMixin):
    ...
```

> **Base order:** method-overriding mixins (`NodeMixin`, `SampleMixin`,
> `CachedFieldsMixin`, `VersionMixin`) go **first**, before the identity base;
> field-only mixins (`TimestampMixin`, `TimestampEndMixin`,
> `PolymorphicRefMixin`, `TemporalMemoryMixin`, `ProvenanceMixin`) may go
> **after** the base. Never list root `Model` alongside a base that already
> inherits it.

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `valid_from` | `DatetimeField(auto_now_add=True, use_tz=True)` | Start of the row's validity window (business time); set on first insert |
| `valid_to` | `DatetimeField(null=True, default=None, use_tz=True)` | End of the validity window; `NULL` while the row is the current version |
| `recorded_at` | `DatetimeField(auto_now_add=True, use_tz=True)` | When this version was recorded (system time); set on insert, restamped by `supersede` |

A row's validity window is `[valid_from, valid_to)`; an active row has
`valid_to IS NULL`. On a partial/deferred instance (`.only()` / `.defer()`)
these plain-mixin fields are not loaded — include them in the load or call
`refresh_from_db()` before reading them.

---

## supersede

```python
await supersede(
    instance,
    *,
    at: datetime | None = None,
    using_db: BaseDBAsyncClient | None = None,
) -> datetime
```

Retires a temporal-memory row by timestamp: sets `valid_to` and `recorded_at`
to `at` and saves with `save(update_fields=["valid_to", "recorded_at"])`. It
never hard-deletes (`DELETE`) the row and never touches `deleted_at`, so it
composes with `SoftDeleteModel` — including an instance loaded through
`with_deleted()`.

### Behaviour

| Situation | Result |
|-----------|--------|
| Active row (`valid_to is None`) | Both fields stamped with `at` (default `datetime.now(UTC)`), saved via `update_fields`, applied timestamp returned |
| Already retired (`valid_to` already set) | No-op — nothing is written, the existing `valid_to` is returned |
| `at=None` | Defaults to `datetime.now(UTC)` |
| `at` is naive | Raises `ValueError` (the columns are `use_tz=True`; no `RuntimeWarning`-producing save) |
| Partial instance with `valid_to` not loaded | Raises `ValueError` (load the field or call `refresh_from_db()`) |
| Model lacks `valid_to` / `recorded_at` | Raises `TypeError` (the instance does not mix in `TemporalMemoryMixin`) |

`using_db` is forwarded to `save()`, so a retirement can join an ambient
transaction or target a specific connection.

### Usage

```python
from datetime import UTC, datetime

from tortoise import fields
from tortoise_extended.models import (
    Model,
    TemporalMemoryMixin,
    supersede,
)


class Fact(Model, TemporalMemoryMixin):
    body = fields.TextField()

    class Meta:
        table = "facts"


old = await Fact.create(body="Paris is the capital of France")

# Retire the old version at an explicit instant (default is now UTC).
retired_at = await supersede(old, at=datetime.now(UTC))
assert old.valid_to == retired_at
assert old.recorded_at == retired_at

# Idempotent: an already-retired row is left untouched.
assert await supersede(old) == retired_at

# The row still exists — supersession is a timestamp, not a delete.
still_there = await Fact.get(pk=old.pk)
```

### Notes

- Signals `pre_save` / `post_save` fire because the write goes through
  `instance.save(update_fields=...)`.
- `recorded_at` is `auto_now_add`, so the explicitly assigned retirement stamp
  is preserved by the field's own `to_db_value` check (the attribute is
  already non-`None`).
- Soft delete is untouched: call `instance.delete()` separately to hide the
  row from default querysets, or leave it retrievable through `with_deleted()`.

---

## ProvenanceMixin

Plain, **field-only** mixin declaring three nullable provenance columns for a
fact/claim row. It overrides no `save()` / `delete()` and inherits no identity
base, so it may **follow** the identity base — the base-order rule for
field-only mixins:

```python
class Fact(Model, ProvenanceMixin):
    ...
```

### Fields

| Field | Type | Description |
|-------|------|-------------|
| `source` | `CharField(max_length=255, null=True, default=None)` | Where the fact came from (URL, document id, ...); `NULL` when unknown |
| `confidence` | `FloatField(null=True, default=None)` | Confidence score in the `0.0`–`1.0` range; `NULL` when unknown. The range is a caller contract — no database check constraint is emitted |
| `extraction_metadata` | `JSONField(default=dict, null=True)` | Mapping describing how the fact was extracted (see `ExtractionMetadata`); Python-side default `{}` (a fresh dict per instance), stored nullable |

All three columns are nullable (`null=True`). `extraction_metadata` carries a
Python-side `default=dict`, so an omitted value becomes a fresh `{}` while an
explicit `None` stores SQL `NULL`. On a partial/deferred instance (`.only()` /
`.defer()`) these plain-mixin fields are not loaded — include them in the load
or call `refresh_from_db()` before reading them.

### ExtractionMetadata

`ExtractionMetadata` is a `TypedDict` (`total=False`) documenting the
conventional keys of the `extraction_metadata` mapping. `JSONField` stores
opaque JSON and performs no runtime validation: every key is optional, extra
application-specific keys are allowed and round-trip unchanged.

| Key | Type | Description |
|-----|------|-------------|
| `extractor` | `str` | Name of the extractor that produced the fact |
| `extractor_version` | `str` | Version/commit of the extractor |
| `model` | `str` | Model identifier used for extraction (e.g. an LLM name) |
| `schema_version` | `str` | Version of the extraction output schema |
| `extracted_at` | `str` | ISO 8601 timestamp (UTC) of extraction |
| `language` | `str` | BCP 47 language tag of the source text |
| `chunk_id` | `str` | Chunk/segment identifier within the source document |
| `page` | `int` | 1-based page number, when applicable |
| `start_offset` | `int` | Character offset where the fact starts in the source |
| `end_offset` | `int` | Character offset where the fact ends in the source |

### Usage

```python
from tortoise import fields
from tortoise_extended.models import (
    ExtractionMetadata,
    Model,
    ProvenanceMixin,
)


class Fact(Model, ProvenanceMixin):
    body = fields.TextField()

    class Meta:
        table = "facts"


metadata: ExtractionMetadata = {
    "extractor": "web-ingest",
    "model": "llama-3.1-8b",
    "extracted_at": "2026-12-22T10:00:00Z",
}
fact = await Fact.create(
    body="Paris is the capital of France",
    source="https://example.org/paris",
    confidence=0.92,
    extraction_metadata=metadata,
)
assert fact.source == "https://example.org/paris"

# Partial-tolerant: origin fields may stay unknown (NULL).
bare = await Fact.create(body="Untraced claim")
assert bare.source is None and bare.confidence is None
```

### Notes

- Field-only: no `save()` / `delete()` override and no identity base, so it
  composes with `TemporalMemoryMixin` — `class Fact(Model, TemporalMemoryMixin,
  ProvenanceMixin)` — and with every other identity base.
- `confidence` is not range-checked in the database; callers must keep it
  within `0.0`–`1.0`.
- `ProvenanceMixin` and `ExtractionMetadata` are exported from
  `tortoise_extended.models` only, never from the package root.

## See also

- [Decay & Recency Scoring](decay.md) — pure `decay_score` / `recency_score`
  half-life helpers for aging memory rows (no DB access)

