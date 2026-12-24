"""Pure validation tests for the parent/chunk consistency helpers.

Covers argument and metadata validation of :func:`reparent_chunks` and
:func:`soft_delete_document` (no database connection). Live PostgreSQL
behaviour lives in :mod:`tests.test_document_consistency_live`.

The pure validation checks always run.

Run with: uv run pytest tests/test_document_consistency.py -q
"""

from collections.abc import Sequence
from typing import cast

import pytest

from tortoise_extended.exceptions import FieldDefinitionError
from tortoise_extended.models import Model
from tortoise_extended.models.document import (
    reparent_chunks,
    soft_delete_document,
)
from tests._document_consistency_cases import (
    NoDocIdChunk,
    PlainChunk,
    PlainDocument,
    SoftChunk,
    SoftDocument,
    _forbidden_client,
)

# --- Pure reparent validation (no database) -------------------------------


class TestReparentChunksValidation:
    """Argument validation — no database connection is opened or touched."""

    @pytest.mark.parametrize(
        ("chunk_model", "expected_label"),
        [
            pytest.param(PlainDocument, "PlainDocument", id="model-not-chunkmixin"),
            pytest.param(object, "object", id="plain-class"),
            pytest.param(None, "None", id="none"),
            pytest.param("Chunk", "'Chunk'", id="string"),
        ],
    )
    @pytest.mark.asyncio
    async def test_non_chunk_model_rejected_with_model_name(
        self, chunk_model: object, expected_label: str
    ) -> None:
        """A non-ChunkMixin value raises FieldDefinitionError naming it."""
        with pytest.raises(FieldDefinitionError) as excinfo:
            await reparent_chunks(
                cast(type[Model], chunk_model),
                document_id=1,
                chunk_ids=[1],
                using_db=_forbidden_client(),
            )
        message = str(excinfo.value)
        assert "reparent_chunks() chunk_model must be a ChunkMixin subclass" in message
        assert expected_label in message

    @pytest.mark.parametrize(
        "document_id",
        [
            pytest.param(True, id="bool-true"),
            pytest.param(False, id="bool-false"),
            pytest.param("1", id="string"),
            pytest.param(1.0, id="float"),
            pytest.param(None, id="none"),
        ],
    )
    @pytest.mark.asyncio
    async def test_invalid_document_id_rejected(self, document_id: object) -> None:
        """Non-int (and bool) document_id values are rejected before SQL."""
        with pytest.raises(FieldDefinitionError, match="document_id must be an int"):
            await reparent_chunks(
                PlainChunk,
                document_id=cast(int, document_id),
                chunk_ids=[1],
                using_db=_forbidden_client(),
            )

    @pytest.mark.asyncio
    async def test_invalid_document_id_rejected_for_empty_chunk_ids(self) -> None:
        """document_id is validated even when chunk_ids is empty."""
        with pytest.raises(FieldDefinitionError, match="document_id must be an int"):
            await reparent_chunks(
                PlainChunk,
                document_id=cast(int, True),
                chunk_ids=[],
                using_db=_forbidden_client(),
            )

    @pytest.mark.parametrize(
        "chunk_ids",
        [
            pytest.param(None, id="none"),
            pytest.param(7, id="int"),
            pytest.param(3.5, id="float"),
        ],
    )
    @pytest.mark.asyncio
    async def test_non_sequence_chunk_ids_rejected(self, chunk_ids: object) -> None:
        """A non-iterable chunk_ids raises FieldDefinitionError naming it."""
        with pytest.raises(
            FieldDefinitionError, match="chunk_ids must be a sequence of ints"
        ):
            await reparent_chunks(
                PlainChunk,
                document_id=1,
                chunk_ids=cast(Sequence[int], chunk_ids),
                using_db=_forbidden_client(),
            )

    @pytest.mark.parametrize(
        "chunk_ids",
        [
            pytest.param(["1"], id="string-element"),
            pytest.param([1, True], id="bool-element"),
            pytest.param([None], id="none-element"),
            pytest.param([1.0], id="float-element"),
            pytest.param("12", id="string-iterable"),
        ],
    )
    @pytest.mark.asyncio
    async def test_invalid_chunk_id_elements_rejected(self, chunk_ids: object) -> None:
        """Every chunk_ids element must be a non-bool int."""
        with pytest.raises(
            FieldDefinitionError, match="chunk_ids must contain only ints"
        ):
            await reparent_chunks(
                PlainChunk,
                document_id=1,
                chunk_ids=cast(Sequence[int], chunk_ids),
                using_db=_forbidden_client(),
            )

    @pytest.mark.asyncio
    async def test_oversized_chunk_ids_rejected_without_query(self) -> None:
        """10 001 ids exceed the per-call bound and never touch the database."""
        oversized = list(range(10_001))
        with pytest.raises(FieldDefinitionError) as excinfo:
            await reparent_chunks(
                PlainChunk,
                document_id=1,
                chunk_ids=oversized,
                using_db=_forbidden_client(),
            )
        message = str(excinfo.value)
        assert "10001" in message
        assert "10000" in message
        assert "Batch" in message


# --- Pure soft_delete_document validation (no database) --------------------


class TestSoftDeleteDocumentValidation:
    """Document/chunk metadata validation before any transaction opens."""

    @pytest.mark.asyncio
    async def test_unsaved_document_rejected(self) -> None:
        """pk is None raises FieldDefinitionError naming the model."""
        document = SoftDocument(title="unsaved")
        assert document.pk is None
        with pytest.raises(FieldDefinitionError) as excinfo:
            await soft_delete_document(
                document, chunk_model=SoftChunk, using_db=_forbidden_client()
            )
        message = str(excinfo.value)
        assert "SoftDocument" in message
        assert "pk is None" in message

    @pytest.mark.parametrize(
        "pk_value",
        [
            pytest.param(True, id="bool-true"),
            pytest.param(False, id="bool-false"),
            pytest.param("1", id="string"),
            pytest.param(1.5, id="float"),
        ],
    )
    @pytest.mark.asyncio
    async def test_non_int_pk_rejected(self, pk_value: object) -> None:
        """A non-int (or bool) document.pk raises FieldDefinitionError."""
        document = SoftDocument(title="weird pk")
        setattr(document, "id", pk_value)
        with pytest.raises(FieldDefinitionError, match="document.pk to be an int"):
            await soft_delete_document(
                document, chunk_model=SoftChunk, using_db=_forbidden_client()
            )

    @pytest.mark.asyncio
    async def test_document_model_without_deleted_at_rejected(self) -> None:
        """A document model without a deleted_at column names the model."""
        document = PlainDocument(id=1, title="no soft delete")
        with pytest.raises(FieldDefinitionError) as excinfo:
            await soft_delete_document(
                document, chunk_model=SoftChunk, using_db=_forbidden_client()
            )
        message = str(excinfo.value)
        assert "PlainDocument" in message
        assert "deleted_at" in message

    @pytest.mark.parametrize(
        ("chunk_model", "expected_label"),
        [
            pytest.param(None, "None", id="none"),
            pytest.param("SoftChunk", "'SoftChunk'", id="string"),
            pytest.param(int, "int", id="class-without-meta"),
        ],
    )
    @pytest.mark.asyncio
    async def test_chunk_model_must_be_model_class(
        self, chunk_model: object, expected_label: str
    ) -> None:
        """A chunk_model that is not a Tortoise model class is rejected."""
        document = SoftDocument(id=1, title="valid")
        with pytest.raises(
            FieldDefinitionError, match="chunk_model must be a Tortoise model class"
        ) as excinfo:
            await soft_delete_document(
                document,
                chunk_model=cast(type[Model], chunk_model),
                using_db=_forbidden_client(),
            )
        assert expected_label in str(excinfo.value)

    @pytest.mark.asyncio
    async def test_chunk_model_without_deleted_at_rejected(self) -> None:
        """A chunk model without a deleted_at column names the model."""
        document = SoftDocument(id=1, title="valid")
        with pytest.raises(FieldDefinitionError) as excinfo:
            await soft_delete_document(
                document, chunk_model=PlainChunk, using_db=_forbidden_client()
            )
        message = str(excinfo.value)
        assert "PlainChunk" in message
        assert "deleted_at" in message

    @pytest.mark.asyncio
    async def test_chunk_model_without_document_id_rejected(self) -> None:
        """A chunk model projecting no document_id column names the model."""
        document = SoftDocument(id=1, title="valid")
        with pytest.raises(FieldDefinitionError) as excinfo:
            await soft_delete_document(
                document, chunk_model=NoDocIdChunk, using_db=_forbidden_client()
            )
        message = str(excinfo.value)
        assert "NoDocIdChunk" in message
        assert "document_id" in message
