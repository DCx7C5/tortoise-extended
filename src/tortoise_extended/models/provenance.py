"""Agent-memory provenance primitives: field-only mixin and metadata contract.

:class:`ProvenanceMixin` is a plain, **field-only** mixin declaring the
provenance columns of a fact/claim row, all nullable so a row may be created
before its origin is known and filled in incrementally:

* ``source`` — where the fact came from (URL, document id, ...);
* ``confidence`` — a confidence score in the ``0.0``–``1.0`` range (caller
  contract only: no database check constraint is emitted);
* ``extraction_metadata`` — JSON mapping describing how the fact was
  extracted; :class:`ExtractionMetadata` documents the expected keys.

The mixin overrides no ``save()``/``delete()`` and inherits no identity base,
so it is field-only and may follow the identity base per the §Y base-order
rule: ``class Fact(Model, ProvenanceMixin)``.

Requires: PostgreSQL + Tortoise ORM

Usage::

    from tortoise import fields
    from tortoise_extended.models import Model, ProvenanceMixin

    class Fact(Model, ProvenanceMixin):
        body = fields.TextField()

        class Meta:
            table = "facts"

    fact = await Fact.create(
        body="Paris is the capital of France",
        source="https://example.org/paris",
        confidence=0.92,
        extraction_metadata={
            "extractor": "web-ingest",
            "model": "llama-3.1-8b",
            "extracted_at": "2026-12-22T10:00:00Z",
        },
    )
    assert fact.source == "https://example.org/paris"
"""

from typing import TYPE_CHECKING, TypedDict

from tortoise import fields

__all__ = ["ExtractionMetadata", "ProvenanceMixin"]


class ExtractionMetadata(TypedDict, total=False):
    """Contract for the ``extraction_metadata`` JSON mapping.

    Every key is optional (``total=False``); ``JSONField`` stores the mapping
    as opaque JSON and performs no runtime validation.  The keys below are the
    conventional shape — all JSON scalars, so the mapping round-trips through
    PostgreSQL ``jsonb`` without a custom encoder.  Extra application-specific
    keys are allowed and round-trip unchanged.

    Attributes:
        extractor: Name of the extractor that produced the fact.
        extractor_version: Version/commit of the extractor.
        model: Model identifier used for extraction (e.g. an LLM name).
        schema_version: Version of the extraction output schema.
        extracted_at: ISO 8601 timestamp (UTC) of extraction.
        language: BCP 47 language tag of the source text.
        chunk_id: Chunk/segment identifier within the source document.
        page: 1-based page number, when applicable.
        start_offset: Character offset where the fact starts in the source.
        end_offset: Character offset where the fact ends in the source.
    """

    extractor: str
    extractor_version: str
    model: str
    schema_version: str
    extracted_at: str
    language: str
    chunk_id: str
    page: int
    start_offset: int
    end_offset: int


class ProvenanceMixin:
    """Plain mixin adding provenance columns to a memory row.

    Field-only: it overrides no ``save()``/``delete()`` and inherits no
    identity base, so it may follow the identity base — ``class Fact(Model,
    ProvenanceMixin)``.

    Attributes:
        source: Where the fact came from (URL, document id, ...); ``NULL``
            when unknown.
        confidence: Confidence score in the ``0.0``–``1.0`` range; ``NULL``
            when unknown.  The range is a caller contract — no database check
            constraint is emitted, so callers must keep it in range.
        extraction_metadata: Mapping describing how the fact was extracted
            (see :class:`ExtractionMetadata`); Python-side default ``{}``
            (a fresh dict per instance), stored as nullable JSON.

    Note:
        On a partial/deferred instance (``.only()`` / ``.defer()``) these
        plain-mixin fields are not loaded: include them in the load or call
        ``refresh_from_db()`` before reading them.
    """

    if TYPE_CHECKING:
        source: str | None
        confidence: float | None
        extraction_metadata: ExtractionMetadata | None
    else:
        source = fields.CharField(
            max_length=255,
            null=True,
            default=None,
            description="Where the fact came from (URL, document id, ...)",
        )
        confidence = fields.FloatField(
            null=True,
            default=None,
            description="Confidence in [0.0, 1.0] (caller-kept; no DB check)",
        )
        extraction_metadata = fields.JSONField(
            default=dict,
            null=True,
            description="Extraction metadata mapping (see ExtractionMetadata)",
        )
