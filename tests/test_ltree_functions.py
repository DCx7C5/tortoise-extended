"""ltree function builders and strict/ltxtquery filters against live PostgreSQL.

Covers the Q.4.4 ltree completion slice against the docker stack
(``postgres-ext``, ``127.0.0.1:5434``):

* the six builders — ``nlevel``, ``subltree``, ``subpath``, ``lca``,
  ``ltree2text``, ``text2ltree`` — return pypika/Tortoise ``Function`` terms
  usable in ``annotate()`` and filterable through their annotations;
* live evaluation of every builder against seeded paths, including null
  propagation and the ``lca`` 2–8 arity contract;
* live evaluation of the strict ``^`` filter family (``__strict_ancestor_of``,
  ``__strict_descendant_of``, ``__strict_match``) and
  ``__ltxtquery_match`` — the non-indexed ``^@>`` / ``^<@`` / ``^~`` and the
  ltxtquery ``@`` operator — including value parameterization.

The module follows the PostgreSQL-only test pattern: the DSN is resolved
through ``tests/_pg_env.py`` and the module skips when ``postgres-ext`` is
unreachable.

Run with: uv run pytest tests/test_ltree_functions.py -v
"""

from collections.abc import AsyncGenerator, Callable

import pytest
import tortoise_extended  # noqa: F401 — apply patches
from pypika_tortoise.terms import ValueWrapper
from tortoise import Tortoise, fields
from tortoise.exceptions import OperationalError
from tortoise.expressions import F, Function
from tortoise.models import Model

from tortoise_extended import (
    LTreeField,
    lca,
    ltree2text,
    nlevel,
    subltree,
    subpath,
    text2ltree,
)
from tests._pg_env import database_url, pg_skip_reason

# ---------------------------------------------------------------------------
# Config — skip the whole module when PostgreSQL is unreachable
# ---------------------------------------------------------------------------

DB_URL = database_url()

_PG_SKIP_REASON = pg_skip_reason()
pytestmark = pytest.mark.skipif(
    _PG_SKIP_REASON is not None,
    reason=_PG_SKIP_REASON or "",
)

TABLE = "test_ltree_functions"

#: The strict ``^`` family and the ltxtquery operator added in Q.4.4.
NEW_FILTER_SUFFIXES: tuple[str, ...] = (
    "strict_ancestor_of",
    "strict_descendant_of",
    "strict_match",
    "ltxtquery_match",
)

#: ``(strict suffix, indexable partner suffix, value, expected ids)``.
#: The ``^`` operators perform the same comparison as their partners without
#: using a GiST index, so both must return identical rows.
STRICT_PARTNER_CASES: tuple[tuple[str, str, str, list[int]], ...] = (
    ("strict_ancestor_of", "ancestor_of", "root.electronics.laptops", [1, 2, 3]),
    ("strict_descendant_of", "descendant_of", "root.electronics", [2, 3, 4]),
    ("strict_match", "match", "root.*.macbook", [4]),
)

STRICT_PARTNER_PARAMS = [
    pytest.param(
        strict_suffix,
        partner_suffix,
        value,
        expected_ids,
        id=f"{strict_suffix}-matches-{partner_suffix}",
    )
    for strict_suffix, partner_suffix, value, expected_ids in STRICT_PARTNER_CASES
]

# ---------------------------------------------------------------------------
# Test model and fixture rows
# ---------------------------------------------------------------------------


class LTreeNode(Model):
    """Row with ltree paths plus a text column and a second ltree column."""

    id = fields.IntField(primary_key=True)
    path = LTreeField(max_length=256)
    alt_path = LTreeField(max_length=256, null=True)
    name = fields.CharField(max_length=255, null=True)

    class Meta:
        table = TABLE


SEED_ROWS: tuple[dict[str, object], ...] = (
    {
        "id": 1,
        "path": "root",
        "alt_path": "root.alt",
        "name": "root",
    },
    {
        "id": 2,
        "path": "root.electronics",
        "alt_path": "root.electronics.alt",
        "name": "root.electronics",
    },
    {
        "id": 3,
        "path": "root.electronics.laptops",
        "alt_path": "root.electronics.laptops.alt",
        "name": "root.electronics.laptops",
    },
    {
        "id": 4,
        "path": "root.electronics.laptops.macbook",
        "alt_path": "root.other",
        "name": "root.electronics.laptops.macbook",
    },
    {
        "id": 5,
        "path": "root.books",
        "alt_path": None,
        "name": "root.books",
    },
    {
        "id": 6,
        "path": "other",
        "alt_path": None,
        "name": None,
    },
)

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
async def _db() -> AsyncGenerator[None]:
    """Initialize Tortoise, create the ltree extension and own the table."""
    await Tortoise.init(
        db_url=DB_URL, modules={"models": ["tests.test_ltree_functions"]}
    )
    conn = Tortoise.get_connection("default")
    await conn.execute_query("CREATE EXTENSION IF NOT EXISTS ltree")
    await conn.execute_query(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    await Tortoise.generate_schemas()
    yield
    await conn.execute_query(f"DROP TABLE IF EXISTS {TABLE} CASCADE")
    await Tortoise.close_connections()


@pytest.fixture
async def _clean(_db: None) -> AsyncGenerator[None]:
    """Start every test from an empty table."""
    conn = Tortoise.get_connection("default")
    await conn.execute_query(f"TRUNCATE {TABLE} RESTART IDENTITY")
    yield


@pytest.fixture
async def _seeded(_clean: None) -> None:
    """Insert the fixed fixture rows."""
    for row in SEED_ROWS:
        await LTreeNode.create(**row)


async def _matching_ids(field_name: str, suffix: str, value: object) -> list[int]:
    """Return the matching row ids in id order for one ltree filter."""
    rows = await LTreeNode.filter(**{f"{field_name}__{suffix}": value}).order_by("id")
    return [row.id for row in rows]


async def _annotation_values(
    annotation: Callable[[], object], attribute: str
) -> list[object]:
    """Return one annotation's value for every row in id order."""
    rows = await LTreeNode.annotate(**{attribute: annotation()}).order_by("id")
    return [getattr(row, attribute) for row in rows]


# ---------------------------------------------------------------------------
# Builder contract — Function terms, exact SQL fragments
# ---------------------------------------------------------------------------


BUILDER_FACTORIES: tuple[Callable[[], Function], ...] = (
    pytest.param(lambda: nlevel("path"), id="nlevel"),
    pytest.param(lambda: subltree("path", 1, 3), id="subltree"),
    pytest.param(lambda: subpath("path", 1), id="subpath-no-length"),
    pytest.param(lambda: subpath("path", 1, 2), id="subpath-with-length"),
    pytest.param(lambda: lca("path", "root.electronics"), id="lca-literal"),
    pytest.param(lambda: lca("path", F("alt_path")), id="lca-column"),
    pytest.param(lambda: ltree2text("path"), id="ltree2text"),
    pytest.param(lambda: text2ltree("name"), id="text2ltree"),
)


class TestBuilderContract:
    """Builders return Function terms (never raw strings) that render in SQL."""

    @pytest.mark.parametrize("factory", BUILDER_FACTORIES)
    def test_builder_returns_a_function_term(
        self, factory: Callable[[], Function]
    ) -> None:
        """The builder result is a Tortoise Function expression, not a str."""
        term = factory()
        assert isinstance(term, Function)
        assert not isinstance(term, str)

    @pytest.mark.usefixtures("_db")
    @pytest.mark.parametrize(
        ("factory", "expected_fragment"),
        [
            pytest.param(
                lambda: nlevel("path"),
                'NLEVEL("path")',
                id="nlevel",
            ),
            pytest.param(
                lambda: subltree("path", 1, 3),
                'SUBLTREE("path"',
                id="subltree",
            ),
            pytest.param(
                lambda: subpath("path", 1),
                'SUBPATH("path"',
                id="subpath-no-length",
            ),
            pytest.param(
                lambda: subpath("path", 1, 2),
                'SUBPATH("path"',
                id="subpath-with-length",
            ),
            pytest.param(
                lambda: lca("path", "root.electronics"),
                'LCA("path"',
                id="lca-literal",
            ),
            pytest.param(
                lambda: lca("path", F("alt_path")),
                'LCA("path","alt_path")',
                id="lca-column",
            ),
            pytest.param(
                lambda: ltree2text("path"),
                'LTREE2TEXT("path")',
                id="ltree2text",
            ),
            pytest.param(
                lambda: text2ltree("name"),
                'TEXT2LTREE("name")',
                id="text2ltree",
            ),
        ],
    )
    def test_annotation_sql_uses_the_expected_function(
        self, factory: Callable[[], Function], expected_fragment: str
    ) -> None:
        """Annotating with the builder emits the matching SQL function call."""
        sql = LTreeNode.annotate(value=factory()).sql()
        assert expected_fragment in sql

    @pytest.mark.usefixtures("_db")
    def test_lca_literal_argument_is_not_an_identifier(self) -> None:
        """A plain string after the first argument is a literal, not a column."""
        sql = LTreeNode.annotate(common=lca("path", "root.electronics")).sql()
        assert '"root.electronics"' not in sql

    @pytest.mark.usefixtures("_db")
    def test_constant_path_uses_value_wrapper(self) -> None:
        """A constant path goes through ValueWrapper for builders on constants."""
        sql = LTreeNode.annotate(
            const=text2ltree(ValueWrapper("root.electronics"))
        ).sql()
        assert "TEXT2LTREE(" in sql


class TestLcaArity:
    """``lca`` accepts the 2–8 scalar overloads and rejects anything else."""

    @pytest.mark.parametrize("count", [2, 3, 8])
    def test_accepts_two_to_eight_paths(self, count: int) -> None:
        term = lca("path", *["root"] * (count - 1))
        assert isinstance(term, Function)

    @pytest.mark.parametrize(
        ("args", "count_text"),
        [
            pytest.param(("path",), "got 1", id="one-path"),
            pytest.param(("path", *["root"] * 8), "got 9", id="nine-paths"),
        ],
    )
    def test_rejects_out_of_range_arity(
        self, args: tuple[str, ...], count_text: str
    ) -> None:
        with pytest.raises(ValueError, match=count_text) as excinfo:
            lca(*args)
        assert "2 to 8" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Live PostgreSQL — function evaluation
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db", "_seeded")
class TestNLevelLive:
    """``nlevel`` returns label counts and is filterable."""

    async def test_nlevel_counts_labels(self) -> None:
        values = await _annotation_values(lambda: nlevel("path"), "depth")
        assert values == [1, 2, 3, 4, 2, 1]

    async def test_filter_nlevel_gte(self) -> None:
        rows = await (
            LTreeNode.annotate(depth=nlevel("path")).filter(depth__gte=3).order_by("id")
        )
        assert [row.id for row in rows] == [3, 4]

    async def test_filter_nlevel_eq(self) -> None:
        rows = await (
            LTreeNode.annotate(depth=nlevel("path")).filter(depth=1).order_by("id")
        )
        assert [row.id for row in rows] == [1, 6]


@pytest.mark.usefixtures("_db", "_seeded")
class TestSubLTreeLive:
    """``subltree`` slices labels ``[start, end)`` (0-based)."""

    async def test_first_label_via_annotate_and_filter(self) -> None:
        rows = await (
            LTreeNode.annotate(top=subltree("path", 0, 1))
            .filter(top="other")
            .order_by("id")
        )
        assert [row.id for row in rows] == [6]

    async def test_middle_labels(self) -> None:
        rows = await LTreeNode.filter(id=4).annotate(middle=subltree("path", 1, 3))
        assert rows[0].middle == "electronics.laptops"

    async def test_end_boundary_includes_last_label(self) -> None:
        rows = await LTreeNode.filter(id=4).annotate(full=subltree("path", 0, 4))
        assert rows[0].full == "root.electronics.laptops.macbook"

    async def test_inverted_bounds_raise(self) -> None:
        """``start > end`` is rejected by PostgreSQL, not silently empty."""
        with pytest.raises(OperationalError, match="invalid positions"):
            await LTreeNode.filter(id=3).annotate(bad=subltree("path", 2, 1))


@pytest.mark.usefixtures("_db", "_seeded")
class TestSubpathLive:
    """``subpath`` returns a path from an offset, with optional length."""

    async def test_offset_to_end(self) -> None:
        rows = await LTreeNode.filter(id=4).annotate(tail=subpath("path", 1))
        assert rows[0].tail == "electronics.laptops.macbook"

    async def test_offset_and_length(self) -> None:
        rows = await LTreeNode.filter(id=4).annotate(middle=subpath("path", 1, 2))
        assert rows[0].middle == "electronics.laptops"

    async def test_negative_offset_counts_from_the_end(self) -> None:
        rows = await LTreeNode.filter(id=4).annotate(leaf=subpath("path", -1))
        assert rows[0].leaf == "macbook"

    async def test_subpath_annotation_is_filterable(self) -> None:
        """A negative offset is valid for every non-empty path, so it can filter."""
        rows = await (
            LTreeNode.annotate(leaf=subpath("path", -1))
            .filter(leaf="macbook")
            .order_by("id")
        )
        assert [row.id for row in rows] == [4]

    async def test_offset_past_path_end_raises(self) -> None:
        """A positive offset at/after ``nlevel`` is rejected by PostgreSQL."""
        with pytest.raises(OperationalError, match="invalid positions"):
            await LTreeNode.filter(id=1).annotate(tail=subpath("path", 1))


@pytest.mark.usefixtures("_db", "_seeded")
class TestLcaLive:
    """``lca`` computes longest common ancestors across columns and literals.

    Measured on PostgreSQL 18 / ltree 1.3: ``lca`` returns the longest common
    **proper** ancestor — equal paths yield their parent, and paths with no
    common proper ancestor (including a single-label path such as ``root``)
    yield the empty ltree ``""``.  A SQL ``NULL`` argument still propagates to
    ``NULL`` (strict function).
    """

    async def test_lca_with_literal_path(self) -> None:
        values = await _annotation_values(
            lambda: lca("path", "root.electronics"), "common"
        )
        assert values == ["", "root", "root", "root", "root", ""]

    async def test_lca_annotation_is_filterable(self) -> None:
        rows = await (
            LTreeNode.annotate(common=lca("path", "root.electronics"))
            .filter(common="root")
            .order_by("id")
        )
        assert [row.id for row in rows] == [2, 3, 4, 5]

    async def test_lca_with_column_reference(self) -> None:
        values = await _annotation_values(lambda: lca("path", F("alt_path")), "shared")
        assert values == ["", "root", "root.electronics", "root", None, None]

    async def test_lca_with_three_paths(self) -> None:
        values = await _annotation_values(
            lambda: lca("path", "root.electronics", "root.electronics.laptops"),
            "common",
        )
        assert values == ["", "root", "root", "root", "root", ""]

    async def test_lca_eight_paths_live(self) -> None:
        values = await _annotation_values(lambda: lca("path", *["root"] * 7), "common")
        assert values == ["", "", "", "", "", ""]


@pytest.mark.usefixtures("_db", "_seeded")
class TestLTree2TextLive:
    """``ltree2text`` converts an ltree path to plain text."""

    async def test_ltree2text_returns_dotted_strings(self) -> None:
        values = await _annotation_values(lambda: ltree2text("path"), "path_text")
        assert values == [
            "root",
            "root.electronics",
            "root.electronics.laptops",
            "root.electronics.laptops.macbook",
            "root.books",
            "other",
        ]

    async def test_ltree2text_annotation_is_filterable_as_text(self) -> None:
        rows = await (
            LTreeNode.annotate(path_text=ltree2text("path"))
            .filter(path_text__startswith="root.electronics")
            .order_by("id")
        )
        assert [row.id for row in rows] == [2, 3, 4]

    async def test_ltree2text_exact_text_match(self) -> None:
        rows = await (
            LTreeNode.annotate(path_text=ltree2text("path"))
            .filter(path_text="root.books")
            .order_by("id")
        )
        assert [row.id for row in rows] == [5]


@pytest.mark.usefixtures("_db", "_seeded")
class TestText2LTreeLive:
    """``text2ltree`` parses a text column into an ltree path."""

    async def test_text2ltree_matches_seeded_paths(self) -> None:
        values = await _annotation_values(lambda: text2ltree("name"), "parsed")
        assert values == [
            "root",
            "root.electronics",
            "root.electronics.laptops",
            "root.electronics.laptops.macbook",
            "root.books",
            None,
        ]

    async def test_text2ltree_round_trips_through_ltree2text(self) -> None:
        rows = await (
            LTreeNode.filter(id__lte=5)
            .annotate(
                path_text=ltree2text("path"),
                parsed_text=ltree2text(text2ltree("name")),
            )
            .order_by("id")
        )
        assert [row.parsed_text for row in rows] == [row.path_text for row in rows]

    async def test_text2ltree_null_text_is_null(self) -> None:
        rows = await LTreeNode.filter(id=6).annotate(
            path_text=ltree2text("path"),
            parsed_text=ltree2text(text2ltree("name")),
        )
        assert rows[0].parsed_text is None
        assert rows[0].path_text == "other"

    async def test_text2ltree_rejects_invalid_path(self) -> None:
        with pytest.raises(OperationalError, match="ltree syntax error"):
            await LTreeNode.annotate(bad=text2ltree(ValueWrapper("bad path")))

    async def test_text2ltree_constant_via_value_wrapper(self) -> None:
        rows = await LTreeNode.filter(id=1).annotate(
            const=text2ltree(ValueWrapper("root.electronics"))
        )
        assert rows[0].const == "root.electronics"


# ---------------------------------------------------------------------------
# Live PostgreSQL — strict `^` family and ltxtquery `@` filter
# ---------------------------------------------------------------------------


@pytest.mark.usefixtures("_db", "_seeded")
class TestStrictFiltersLive:
    """The strict ``^`` operators match the same rows as their partners."""

    @pytest.mark.parametrize(
        ("strict_suffix", "partner_suffix", "value", "expected_ids"),
        STRICT_PARTNER_PARAMS,
    )
    async def test_strict_filter_matches_its_indexable_partner(
        self,
        strict_suffix: str,
        partner_suffix: str,
        value: str,
        expected_ids: list[int],
    ) -> None:
        assert await _matching_ids("path", strict_suffix, value) == expected_ids
        assert await _matching_ids("path", partner_suffix, value) == expected_ids

    async def test_strict_ancestor_of_includes_equal_path(self) -> None:
        """``^@>`` is true for equal paths, like ``@>`` (not a strict test)."""
        ids = await _matching_ids("path", "strict_ancestor_of", "root.electronics")
        assert ids == [1, 2]

    async def test_strict_descendant_of_includes_equal_path(self) -> None:
        ids = await _matching_ids(
            "path", "strict_descendant_of", "root.electronics.laptops.macbook"
        )
        assert ids == [4]

    async def test_strict_path_filters_accept_label_lists(self) -> None:
        """The ltree encoder joins a list/tuple of labels for path filters."""
        labels = ["root", "electronics"]
        ids = await _matching_ids("path", "strict_ancestor_of", labels)
        assert ids == [1, 2]


@pytest.mark.usefixtures("_db", "_seeded")
class TestLtxtqueryFilterLive:
    """The ltxtquery ``@`` filter matches boolean label expressions."""

    @pytest.mark.parametrize(
        ("expression", "expected_ids"),
        [
            pytest.param("electronics & macbook", [4], id="and"),
            pytest.param("electronics & !laptops", [2], id="and-not"),
            pytest.param("root | other", [1, 2, 3, 4, 5, 6], id="or"),
        ],
    )
    async def test_ltxtquery_expressions(
        self, expression: str, expected_ids: list[int]
    ) -> None:
        assert (
            await _matching_ids("path", "ltxtquery_match", expression) == expected_ids
        )

    async def test_ltxtquery_rejects_lquery_dotted_pattern(self) -> None:
        """A dotted lquery path is not an ltxtquery expression."""
        with pytest.raises(OperationalError, match="syntax error"):
            await _matching_ids("path", "ltxtquery_match", "root.*.macbook")


@pytest.mark.usefixtures("_db", "_seeded")
class TestNewFilterParameterization:
    """Filter values are bound as parameters, never interpolated into SQL."""

    @pytest.mark.parametrize("suffix", NEW_FILTER_SUFFIXES)
    def test_hostile_value_is_parameterized(self, suffix: str) -> None:
        payload = "root'); DROP TABLE test_ltree_functions; --"
        sql = LTreeNode.filter(**{f"path__{suffix}": payload}).sql()
        assert payload not in sql
        assert "DROP TABLE" not in sql
        assert "$1" in sql

    @pytest.mark.parametrize("suffix", NEW_FILTER_SUFFIXES)
    async def test_hostile_value_is_rejected_and_leaves_table_intact(
        self, suffix: str
    ) -> None:
        payload = "root'); DROP TABLE test_ltree_functions; --"
        with pytest.raises(OperationalError):
            await LTreeNode.filter(**{f"path__{suffix}": payload}).all()
        assert await LTreeNode.all().count() == len(SEED_ROWS)
