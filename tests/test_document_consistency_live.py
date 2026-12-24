"""Live PostgreSQL tests for the parent/chunk consistency helpers.

Covers :func:`reparent_chunks` and :func:`soft_delete_document` update
behaviour, the soft-delete column projection (including a renamed field mapped
onto ``deleted_at``), parameterized SQL, transaction ownership and the
never-hard-``DELETE`` guarantee.

The database-backed classes resolve their DSN through :mod:`tests._pg_env` and
skip when the dev container is unreachable.

Run with: uv run pytest tests/test_document_consistency_live.py -q
"""

import re
from collections.abc import AsyncGenerator
from datetime import UTC, datetime

import asyncpg
import pytest
from tortoise import Tortoise
from tortoise.backends.base.client import BaseDBAsyncClient
from tortoise.transactions import in_transaction

from tortoise_extended.models.document import (
    reparent_chunks,
    soft_delete_document,
)
from tests._document_consistency_cases import (
    RENAMED_CHUNK_TABLE,
    RENAMED_DOCID_CHUNK_TABLE,
    RENAMED_DOCUMENT_TABLE,
    SD_CHUNK_TABLE,
    _TABLES,
    CustomPkChunk,
    PlainChunk,
    PlainDocument,
    RenamedChunk,
    RenamedDocIdChunk,
    RenamedDocument,
    SoftChunk,
    SoftDocument,
    _as_client,
    _RecordingConn,
)
from tests._pg_env import database_url, pg_skip_reason

# --- Live PostgreSQL harness -----------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()

#: Skip the database-backed classes (not the pure validation checks) without PG.
_requires_pg = [
    pytest.mark.skipif(
        _PG_SKIP_REASON is not None,
        reason=_PG_SKIP_REASON or "",
    ),
    pytest.mark.usefixtures("_clean_rows"),
]


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise ORM for the module and own its schema."""
    await Tortoise.init(
        db_url=DB_URL,
        modules={"models": ["tests._document_consistency_cases"]},
    )
    conn = Tortoise.get_connection("default")
    # DROP before CREATE: generate_schemas() is IF NOT EXISTS, so a stale table
    # left behind by an aborted run would be silently reused.
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.generate_schemas()
    yield
    for table in _TABLES:
        await conn.execute_query(f"DROP TABLE IF EXISTS {table} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean_rows(_db: None) -> AsyncGenerator[None]:
    """Start every database test from empty tables with fresh identities."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {', '.join(_TABLES)} RESTART IDENTITY")
    yield


_FAILURE_FUNCTION = "document_consistency_fail_chunk_update"
_FAILURE_TRIGGER = "document_consistency_fail_chunk_update_trg"


async def _install_failing_trigger(conn: BaseDBAsyncClient) -> None:
    """Make every ``UPDATE`` on the soft-delete chunk table raise."""
    await conn.execute_query(
        f"CREATE OR REPLACE FUNCTION public.{_FAILURE_FUNCTION}() RETURNS trigger "
        "AS $$ BEGIN RAISE EXCEPTION 'forced chunk update failure'; END; $$ "
        "LANGUAGE plpgsql"
    )
    await conn.execute_query(
        f"CREATE TRIGGER {_FAILURE_TRIGGER} BEFORE UPDATE ON {SD_CHUNK_TABLE} "
        f"FOR EACH ROW EXECUTE FUNCTION public.{_FAILURE_FUNCTION}()"
    )


async def _remove_failing_trigger(conn: BaseDBAsyncClient) -> None:
    """Drop the failure trigger and its function."""
    await conn.execute_query(
        f"DROP TRIGGER IF EXISTS {_FAILURE_TRIGGER} ON {SD_CHUNK_TABLE}"
    )
    await conn.execute_query(f"DROP FUNCTION IF EXISTS public.{_FAILURE_FUNCTION}()")


# --- Live PostgreSQL: reparent_chunks --------------------------------------


class TestReparentChunksLive:
    """reparent_chunks moves only live rows in one parameterized UPDATE."""

    pytestmark = _requires_pg

    @pytest.mark.asyncio
    async def test_moves_chunks_to_target_document(self) -> None:
        """Listed chunks move, missing ids are ignored, other chunks stay."""
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        moved_one = await PlainChunk.create(document_id=source.pk, content="one")
        moved_two = await PlainChunk.create(document_id=source.pk, content="two")
        untouched = await PlainChunk.create(document_id=source.pk, content="three")

        updated = await reparent_chunks(
            PlainChunk,
            document_id=target.pk,
            chunk_ids=[moved_one.pk, moved_two.pk, 9_999_999],
        )

        assert updated == 2
        reloaded = {chunk.pk: chunk for chunk in await PlainChunk.all()}
        assert reloaded[moved_one.pk].document_id == target.pk
        assert reloaded[moved_two.pk].document_id == target.pk
        assert reloaded[untouched.pk].document_id == source.pk
        assert await PlainChunk.filter(document_id=target.pk).count() == 2

    @pytest.mark.asyncio
    async def test_tuple_chunk_ids_accepted(self) -> None:
        """Any Sequence of ints is accepted as chunk_ids."""
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        first = await PlainChunk.create(document_id=source.pk, content="one")
        second = await PlainChunk.create(document_id=source.pk, content="two")

        updated = await reparent_chunks(
            PlainChunk, document_id=target.pk, chunk_ids=(first.pk, second.pk)
        )

        assert updated == 2
        assert await PlainChunk.filter(document_id=target.pk).count() == 2

    @pytest.mark.asyncio
    async def test_moves_chunks_on_model_with_non_id_primary_key(self) -> None:
        """A ChunkMixin model whose pk is ``chunk_pk`` moves by its pk attribute."""
        assert CustomPkChunk._meta.pk_attr == "chunk_pk"
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        moved = await CustomPkChunk.create(document_id=source.pk, content="moved")
        untouched = await CustomPkChunk.create(document_id=source.pk, content="kept")

        updated = await reparent_chunks(
            CustomPkChunk,
            document_id=target.pk,
            chunk_ids=[moved.chunk_pk],
        )

        assert updated == 1
        reloaded = await CustomPkChunk.get(pk=moved.chunk_pk)
        assert reloaded.document_id == target.pk
        kept = await CustomPkChunk.get(pk=untouched.chunk_pk)
        assert kept.document_id == source.pk

    @pytest.mark.asyncio
    async def test_empty_chunk_ids_returns_zero_and_issues_no_query(self) -> None:
        """Empty chunk_ids returns 0 without touching the connection."""
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        chunk = await PlainChunk.create(document_id=source.pk, content="stays")
        recording = _RecordingConn(Tortoise.get_connection("default"))

        updated = await reparent_chunks(
            PlainChunk,
            document_id=target.pk,
            chunk_ids=[],
            using_db=_as_client(recording),
        )

        assert updated == 0
        assert recording.calls == []
        reloaded = await PlainChunk.get(pk=chunk.pk)
        assert reloaded.document_id == source.pk

    @pytest.mark.asyncio
    async def test_update_sql_is_parameterized(self) -> None:
        """The UPDATE binds ids as parameters, never interpolating them."""
        source = await PlainDocument.create(id=111_111, title="source")
        target_id = 333_333
        chunk = await PlainChunk.create(
            id=222_222, document_id=source.pk, content="parameterized"
        )
        recording = _RecordingConn(Tortoise.get_connection("default"))

        updated = await reparent_chunks(
            PlainChunk,
            document_id=target_id,
            chunk_ids=[chunk.pk],
            using_db=_as_client(recording),
        )

        assert updated == 1
        assert len(recording.calls) == 1
        sql, params = recording.calls[0]
        assert sql.lstrip().upper().startswith("UPDATE")
        assert re.search(r"\bDELETE\b", sql.upper()) is None
        assert "333333" not in sql
        assert "222222" not in sql
        assert 333_333 in params
        assert 222_222 in params
        reloaded = await PlainChunk.get(pk=chunk.pk)
        assert reloaded.document_id == target_id

    @pytest.mark.asyncio
    async def test_soft_deleted_chunks_excluded(self) -> None:
        """A SoftDeleteModel chunk with deleted_at set is not moved or counted."""
        source = await SoftDocument.create(title="source")
        target = await SoftDocument.create(title="target")
        live_one = await SoftChunk.create(document_id=source.pk, content="live one")
        gone = await SoftChunk.create(document_id=source.pk, content="gone")
        live_two = await SoftChunk.create(document_id=source.pk, content="live two")
        earlier = datetime(2020, 1, 1, tzinfo=UTC)
        await SoftChunk.filter(pk=gone.pk).update(deleted_at=earlier)

        updated = await reparent_chunks(
            SoftChunk,
            document_id=target.pk,
            chunk_ids=[live_one.pk, gone.pk, live_two.pk],
        )

        assert updated == 2
        assert (await SoftChunk.get(pk=live_one.pk)).document_id == target.pk
        assert (await SoftChunk.get(pk=live_two.pk)).document_id == target.pk
        stored_gone = await SoftChunk.with_deleted().get(pk=gone.pk)
        assert stored_gone.document_id == source.pk
        assert stored_gone.deleted_at == earlier

    @pytest.mark.asyncio
    async def test_bound_of_ten_thousand_chunk_ids_accepted(self) -> None:
        """Exactly 10 000 ids are sent in one statement without truncation."""
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        chunk = await PlainChunk.create(id=555_555, document_id=source.pk, content="x")
        recording = _RecordingConn(Tortoise.get_connection("default"))
        chunk_ids = [
            chunk.pk,
            *(range(1_100_000, 1_100_000 + 9_999)),
        ]
        assert len(chunk_ids) == 10_000

        updated = await reparent_chunks(
            PlainChunk,
            document_id=target.pk,
            chunk_ids=chunk_ids,
            using_db=_as_client(recording),
        )

        assert updated == 1
        assert len(recording.calls) == 1
        _, params = recording.calls[0]
        assert len(params) == 10_001
        reloaded = await PlainChunk.get(pk=chunk.pk)
        assert reloaded.document_id == target.pk

    @pytest.mark.asyncio
    async def test_using_db_inside_transaction_commits(self) -> None:
        """A transaction handle passed via using_db persists the update."""
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        chunk = await PlainChunk.create(document_id=source.pk, content="tx")
        async with in_transaction() as conn:
            updated = await reparent_chunks(
                PlainChunk,
                document_id=target.pk,
                chunk_ids=[chunk.pk],
                using_db=conn,
            )
        assert updated == 1
        reloaded = await PlainChunk.get(pk=chunk.pk)
        assert reloaded.document_id == target.pk

    @pytest.mark.asyncio
    async def test_using_db_rolls_back_with_caller_transaction(self) -> None:
        """A caller rollback discards the reparenting."""
        source = await PlainDocument.create(title="source")
        target = await PlainDocument.create(title="target")
        chunk = await PlainChunk.create(document_id=source.pk, content="tx")
        with pytest.raises(RuntimeError, match="rollback"):
            async with in_transaction() as conn:
                await reparent_chunks(
                    PlainChunk,
                    document_id=target.pk,
                    chunk_ids=[chunk.pk],
                    using_db=conn,
                )
                raise RuntimeError("rollback")
        reloaded = await PlainChunk.get(pk=chunk.pk)
        assert reloaded.document_id == source.pk


# --- Live PostgreSQL: soft_delete_document ---------------------------------


class TestSoftDeleteDocumentLive:
    """soft_delete_document stamps document + chunks, never hard-deletes."""

    pytestmark = _requires_pg

    @pytest.mark.asyncio
    async def test_stamps_document_and_chunks_without_deleting(self) -> None:
        """Returns (1, n), stamps document and its chunks, leaves others live."""
        document = await SoftDocument.create(title="doc")
        first = await SoftChunk.create(document_id=document.pk, content="one")
        second = await SoftChunk.create(document_id=document.pk, content="two")
        other_document = await SoftDocument.create(title="other")
        other_chunk = await SoftChunk.create(
            document_id=other_document.pk, content="other"
        )

        document_rows, chunk_rows = await soft_delete_document(
            document, chunk_model=SoftChunk
        )

        assert (document_rows, chunk_rows) == (1, 2)
        stored_document = await SoftDocument.with_deleted().get(pk=document.pk)
        assert stored_document.deleted_at is not None
        assert stored_document.deleted_at.tzinfo is not None
        assert document.deleted_at == stored_document.deleted_at
        for chunk_pk in (first.pk, second.pk):
            stored_chunk = await SoftChunk.with_deleted().get(pk=chunk_pk)
            assert stored_chunk.deleted_at is not None
            assert stored_chunk.deleted_at == stored_document.deleted_at
        stored_other = await SoftChunk.get(pk=other_chunk.pk)
        assert stored_other.deleted_at is None
        assert await SoftDocument.with_deleted().count() == 2
        assert await SoftChunk.with_deleted().count() == 3

    @pytest.mark.asyncio
    async def test_sql_is_two_parameterized_updates_and_no_delete(self) -> None:
        """Both statements are parameterized UPDATEs; rows remain in the table."""
        document = await SoftDocument.create(id=111_111, title="doc")
        chunk = await SoftChunk.create(
            id=222_222, document_id=document.pk, content="one"
        )
        async with in_transaction() as conn:
            recording = _RecordingConn(conn)
            result = await soft_delete_document(
                document,
                chunk_model=SoftChunk,
                using_db=_as_client(recording),
            )

        assert result == (1, 1)
        assert len(recording.calls) == 2
        statements = [sql for sql, _ in recording.calls]
        assert all(sql.lstrip().upper().startswith("UPDATE") for sql in statements)
        assert all(re.search(r"\bDELETE\b", sql.upper()) is None for sql in statements)
        joined_sql = "\n".join(statements)
        assert "111111" not in joined_sql
        assert "222222" not in joined_sql
        all_params = [param for _, params in recording.calls for param in params]
        assert all_params.count(111_111) == 2
        assert 222_222 not in all_params
        assert await SoftDocument.with_deleted().filter(pk=document.pk).exists()
        assert await SoftChunk.with_deleted().filter(pk=chunk.pk).exists()

    @pytest.mark.asyncio
    async def test_renamed_deleted_at_column_supported(self) -> None:
        """A field mapped onto deleted_at is stamped via its own field name."""
        document = await RenamedDocument.create(title="renamed")
        chunk = await RenamedChunk.create(
            document_id=document.pk, content="renamed chunk"
        )
        other_document = await RenamedDocument.create(title="other")
        other_chunk = await RenamedChunk.create(
            document_id=other_document.pk, content="other chunk"
        )

        result = await soft_delete_document(document, chunk_model=RenamedChunk)

        assert result == (1, 1)
        assert document.removed_at is not None
        conn = Tortoise.get_connection("default")
        document_rows = await conn.execute_query_dict(
            f"SELECT deleted_at FROM {RENAMED_DOCUMENT_TABLE} WHERE id = $1",
            [document.pk],
        )
        assert len(document_rows) == 1
        assert document_rows[0]["deleted_at"] is not None
        assert document_rows[0]["deleted_at"] == document.removed_at
        chunk_rows = await conn.execute_query_dict(
            f"SELECT deleted_at FROM {RENAMED_CHUNK_TABLE} WHERE id = $1",
            [chunk.pk],
        )
        assert len(chunk_rows) == 1
        assert chunk_rows[0]["deleted_at"] is not None
        stored_chunk = await RenamedChunk.get(pk=chunk.pk)
        assert stored_chunk.removed_at is not None
        stored_other = await RenamedChunk.get(pk=other_chunk.pk)
        assert stored_other.removed_at is None

    @pytest.mark.asyncio
    async def test_renamed_document_id_column_supported(self) -> None:
        """Chunks whose document_id column is projected by another field match."""
        document = await SoftDocument.create(title="doc")
        chunk = await RenamedDocIdChunk.create(doc=document.pk, content="renamed docid")
        other_document = await SoftDocument.create(title="other")
        other_chunk = await RenamedDocIdChunk.create(
            doc=other_document.pk, content="other"
        )

        result = await soft_delete_document(document, chunk_model=RenamedDocIdChunk)

        assert result == (1, 1)
        stored_chunk = await RenamedDocIdChunk.get(pk=chunk.pk)
        assert stored_chunk.deleted_at is not None
        assert stored_chunk.deleted_at == document.deleted_at
        stored_other = await RenamedDocIdChunk.get(pk=other_chunk.pk)
        assert stored_other.deleted_at is None
        conn = Tortoise.get_connection("default")
        rows = await conn.execute_query_dict(
            f"SELECT document_id FROM {RENAMED_DOCID_CHUNK_TABLE} WHERE id = $1",
            [chunk.pk],
        )
        assert rows[0]["document_id"] == document.pk

    @pytest.mark.asyncio
    async def test_using_db_open_transaction_commits_stamps(self) -> None:
        """Passing a transaction handle commits both stamps on exit."""
        document = await SoftDocument.create(title="tx")
        chunk = await SoftChunk.create(document_id=document.pk, content="tx chunk")
        async with in_transaction() as conn:
            result = await soft_delete_document(
                document, chunk_model=SoftChunk, using_db=conn
            )
        assert result == (1, 1)
        stored_document = await SoftDocument.with_deleted().get(pk=document.pk)
        stored_chunk = await SoftChunk.with_deleted().get(pk=chunk.pk)
        assert stored_document.deleted_at is not None
        assert stored_chunk.deleted_at is not None

    @pytest.mark.asyncio
    async def test_using_db_rolls_back_with_caller_transaction(self) -> None:
        """A caller rollback discards both stamps."""
        document = await SoftDocument.create(title="rollback")
        chunk = await SoftChunk.create(
            document_id=document.pk, content="rollback chunk"
        )
        with pytest.raises(RuntimeError, match="rollback"):
            async with in_transaction() as conn:
                await soft_delete_document(
                    document, chunk_model=SoftChunk, using_db=conn
                )
                raise RuntimeError("rollback")
        stored_document = await SoftDocument.get(pk=document.pk)
        stored_chunk = await SoftChunk.get(pk=chunk.pk)
        assert stored_document.deleted_at is None
        assert stored_chunk.deleted_at is None

    @pytest.mark.asyncio
    async def test_default_transaction_rolls_back_when_chunk_update_fails(
        self,
    ) -> None:
        """A failure on the chunk UPDATE rolls back the document stamp too."""
        document = await SoftDocument.create(title="atomic")
        chunk = await SoftChunk.create(document_id=document.pk, content="atomic chunk")
        conn = Tortoise.get_connection("default")
        await _install_failing_trigger(conn)
        try:
            with pytest.raises(
                asyncpg.PostgresError, match="forced chunk update failure"
            ):
                await soft_delete_document(document, chunk_model=SoftChunk)
        finally:
            await _remove_failing_trigger(conn)
        stored_document = await SoftDocument.get(pk=document.pk)
        stored_chunk = await SoftChunk.get(pk=chunk.pk)
        assert stored_document.deleted_at is None
        assert stored_chunk.deleted_at is None
        assert document.deleted_at is None

    @pytest.mark.asyncio
    async def test_already_soft_deleted_chunk_not_restamped(self) -> None:
        """A pre-deleted chunk keeps its stamp and is not counted."""
        document = await SoftDocument.create(title="doc")
        live_chunk = await SoftChunk.create(document_id=document.pk, content="live")
        gone_chunk = await SoftChunk.create(document_id=document.pk, content="gone")
        earlier = datetime(2020, 1, 1, tzinfo=UTC)
        await SoftChunk.filter(pk=gone_chunk.pk).update(deleted_at=earlier)

        result = await soft_delete_document(document, chunk_model=SoftChunk)

        assert result == (1, 1)
        stored_gone = await SoftChunk.with_deleted().get(pk=gone_chunk.pk)
        assert stored_gone.deleted_at == earlier
        stored_live = await SoftChunk.with_deleted().get(pk=live_chunk.pk)
        assert stored_live.deleted_at is not None
        assert stored_live.deleted_at != earlier

    @pytest.mark.asyncio
    async def test_already_soft_deleted_document_not_restamped(self) -> None:
        """A pre-deleted document returns 0 and is not restamped in memory."""
        document = await SoftDocument.create(title="gone doc")
        earlier = datetime(2020, 1, 1, tzinfo=UTC)
        await (
            SoftDocument.with_deleted()
            .filter(pk=document.pk)
            .update(deleted_at=earlier)
        )

        result = await soft_delete_document(document, chunk_model=SoftChunk)

        assert result == (0, 0)
        stored_document = await SoftDocument.with_deleted().get(pk=document.pk)
        assert stored_document.deleted_at == earlier
        assert document.deleted_at is None
