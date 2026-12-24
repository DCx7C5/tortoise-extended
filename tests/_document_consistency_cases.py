"""Shared test models and connection doubles for document consistency tests.

Used by :mod:`tests.test_document_consistency` (pure validation) and
:mod:`tests.test_document_consistency_live` (live PostgreSQL behaviour).
"""

from typing import cast

from tortoise import fields
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.models import Model as TortoiseModel

from tortoise_extended.models import (
    BaseChunk,
    BaseDocument,
    ChunkMixin,
    DocumentMixin,
    Model,
    SoftDeleteModel,
)

# --- Test models -----------------------------------------------------------

DOCUMENT_TABLE = "document_consistency_documents"
CHUNK_TABLE = "document_consistency_chunks"
SD_DOCUMENT_TABLE = "document_consistency_sd_documents"
SD_CHUNK_TABLE = "document_consistency_sd_chunks"
RENAMED_DOCUMENT_TABLE = "document_consistency_renamed_documents"
RENAMED_CHUNK_TABLE = "document_consistency_renamed_chunks"
NODOC_CHUNK_TABLE = "document_consistency_nodoc_chunks"
RENAMED_DOCID_CHUNK_TABLE = "document_consistency_renamed_docid_chunks"
NONID_CHUNK_TABLE = "document_consistency_nonid_chunks"

_TABLES = (
    DOCUMENT_TABLE,
    CHUNK_TABLE,
    SD_DOCUMENT_TABLE,
    SD_CHUNK_TABLE,
    RENAMED_DOCUMENT_TABLE,
    RENAMED_CHUNK_TABLE,
    NODOC_CHUNK_TABLE,
    RENAMED_DOCID_CHUNK_TABLE,
    NONID_CHUNK_TABLE,
)


class PlainDocument(BaseDocument):
    """Document model with no soft-delete column."""

    class Meta:
        table = DOCUMENT_TABLE


class PlainChunk(BaseChunk):
    """Chunk model with no soft-delete column."""

    class Meta:
        table = CHUNK_TABLE


class SoftDocument(SoftDeleteModel, DocumentMixin):
    """Document model carrying the ``SoftDeleteModel`` ``deleted_at`` field."""

    class Meta:
        table = SD_DOCUMENT_TABLE


class SoftChunk(SoftDeleteModel, ChunkMixin):
    """Chunk model carrying the ``SoftDeleteModel`` ``deleted_at`` field."""

    class Meta:
        table = SD_CHUNK_TABLE


class RenamedDocument(Model, DocumentMixin):
    """Document whose soft-delete field ``removed_at`` maps to ``deleted_at``."""

    removed_at = fields.DatetimeField(source_field="deleted_at", null=True)

    class Meta:
        table = RENAMED_DOCUMENT_TABLE


class RenamedChunk(Model, ChunkMixin):
    """Chunk whose soft-delete field ``removed_at`` maps to ``deleted_at``."""

    removed_at = fields.DatetimeField(source_field="deleted_at", null=True)

    class Meta:
        table = RENAMED_CHUNK_TABLE


class NoDocIdChunk(SoftDeleteModel):
    """Soft-deletable model projecting no ``document_id`` column."""

    class Meta:
        table = NODOC_CHUNK_TABLE


class RenamedDocIdChunk(Model):
    """Chunk-like model whose ``document_id`` column is projected by ``doc``."""

    doc = fields.BigIntField(source_field="document_id")
    content = fields.TextField()
    deleted_at = fields.DatetimeField(null=True)

    class Meta:
        table = RENAMED_DOCID_CHUNK_TABLE


class CustomPkChunk(TortoiseModel, ChunkMixin):
    """Chunk model whose primary-key attribute is ``chunk_pk``, not ``id``."""

    chunk_pk = fields.BigIntField(primary_key=True)

    class Meta:
        table = NONID_CHUNK_TABLE


# --- Recording connection doubles ------------------------------------------


class _RecordingConn:
    """Delegating connection wrapper that records ``execute_query`` calls."""

    def __init__(self, inner: BaseDBAsyncClient) -> None:
        self._inner = inner
        self.calls: list[tuple[str, list[object]]] = []

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)

    async def execute_query(
        self, sql: str, params: list[object] | None = None
    ) -> tuple[int, object]:
        self.calls.append((sql, list(params or [])))
        return await self._inner.execute_query(sql, params)


class _ForbiddenConn:
    """Connection stand-in that fails if the code touches it at all."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(
            f"pure validation touched the database connection ({name!r})"
        )


def _as_client(conn: object) -> BaseDBAsyncClient:
    """Cast a connection double to the typed client parameter."""
    return cast(BaseDBAsyncClient, conn)


def _forbidden_client() -> BaseDBAsyncClient:
    """Return a connection double that raises on any attribute access."""
    return _as_client(_ForbiddenConn())
