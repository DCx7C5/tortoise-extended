# LTreeField

PostgreSQL ltree column for hierarchical data with materialized paths, plus the ltree filter
operators and function builders.

## Import

```python
from tortoise_extended import LTreeField
```

## Constructor

```python
LTreeField(
    max_length: int = 256,
    separator: str = ".",
    null: bool = False,
    default: Any = None,
    description: str | None = None,
)
```

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `max_length` | `int` | `256` | Max path length in characters |
| `separator` | `str` | `"."` | Path separator |
| `null` | `bool` | `False` | Allow NULL values |

## Python Type

```python
list[str] | None  # ["root", "parent", "child"]
```

## Usage

### Model Definition

```python
from tortoise import fields, models
from tortoise_extended import LTreeField


class Category(models.Model):
    name = fields.CharField(max_length=100)
    path = LTreeField(max_length=1024)

    class Meta:
        table = "categories"
```

### Query with ltree Operators

```python
# Descendants: paths that live under a given path (path <@ given path)
descendants = await Category.filter(path__descendant_of="electronics.laptops")
# => rows whose path is a descendant of electronics.laptops, e.g. electronics.laptops.macbook

# Ancestors: paths that contain a given path (path @> given path)
ancestors = await Category.filter(path__ancestor_of="electronics.laptops.macbook")
# => rows whose path is an ancestor of electronics.laptops.macbook, e.g. electronics

# Pattern match (path ~ lquery): "*" matches any number of labels
matches = await Category.filter(path__match="electronics.*.macbook")

# ltxtquery match (path @ ltxtquery): labels combined with & | ! (no dots in the pattern)
tagged = await Category.filter(path__ltxtquery_match="electronics & laptop")
```

Filters accept a path as a string or as a `list[str]` / `tuple` of labels (joined with dots).

### Function Builders

PostgreSQL's `ltree` functions are wrapped as pypika `Function` terms for `annotate()` and
`filter()` — never bare strings. The first argument is the value expression (a plain `str` is
a column name, an `F()` / term passes through):

```python
from pypika_tortoise.terms import ValueWrapper
from tortoise.expressions import F
from tortoise_extended import lca, ltree2text, nlevel, subpath, subltree, text2ltree

# Number of labels (nlevel(ltree) -> int)
rows = await Category.annotate(depth=nlevel("path")).filter(depth__gte=2)

# First label only: labels [start, end) with 0-based positions (subltree(ltree, int, int))
tops = await Category.annotate(top=subltree("path", 0, 1))

# Drop the root label (subpath(ltree, int[, int])); optional maximum label count
rest = await Category.annotate(rest=subpath("path", 1))
rest_two = await Category.annotate(rest=subpath("path", 1, 2))

# Longest common ancestor of 2-8 paths (lca(ltree, ltree[, ...]))
common = await Category.annotate(common=lca("path", F("other_path")))     # two columns
fixed = await Category.annotate(common=lca("path", "electronics.laptops"))  # column + literal

# text <-> ltree conversion
as_text = await Category.annotate(text=ltree2text("path"))
as_path = await Category.annotate(parsed=text2ltree("name"))
```

| Builder | SQL function | Returns |
|---------|--------------|---------|
| `nlevel(value)` | `nlevel(ltree)` | `int` — number of labels |
| `subltree(value, start, end)` | `subltree(ltree, int, int)` | `ltree` — labels `[start, end)` (0-based) |
| `subpath(value, offset[, length])` | `subpath(ltree, int[, int])` | `ltree` — path from offset, optional max labels |
| `lca(first, ...)` | `lca(ltree, ltree[, ...])` | `ltree` — longest common ancestor, 2–8 scalar paths |
| `ltree2text(value)` | `ltree2text(ltree)` | `text` — the dot-separated path |
| `text2ltree(value)` | `text2ltree(text)` | `ltree` — parsed path |

For `lca`, every argument after the first is a literal path by default — wrap a column reference
in `F()`. A constant path for a single-value builder goes through `ValueWrapper` from
`pypika_tortoise.terms`. Outside 2–8 paths `lca` raises `ValueError`; the `lca(ltree[])` array
overload is not wrapped (Tortoise models expose no `ltree[]` column).

## Filter Operators

| Filter | SQL | Description |
|--------|-----|-------------|
| `path__ancestor_of` | `path @> value` | Is ancestor of (or equal) |
| `path__descendant_of` | `path <@ value` | Is descendant of (or equal) |
| `path__match` | `path ~ value` | Matches lquery pattern |
| `path__strict_ancestor_of` | `path ^@> value` | Same as `__ancestor_of`, non-indexed |
| `path__strict_descendant_of` | `path ^<@ value` | Same as `__descendant_of`, non-indexed |
| `path__strict_match` | `path ^~ value` | Same as `__match`, non-indexed |
| `path__ltxtquery_match` | `path @ value` | Matches ltxtquery expression |

The `^` operators are the non-indexed analogues PostgreSQL defines for `@>` / `<@` / `~`: the
comparison is the same (`^@>` is true for an equal path too), but the operator is not in the
GiST operator class, so a `GiSTIndex` is not used for it. The `__strict_*` filter names follow
the project's settled naming.

The `?@>` / `?<@` / `?~` / `?@` operators exist only for an `ltree[]` left operand (they
return the first matching array entry) and are not exposed on `LTreeField`.

## Requirements

```sql
CREATE EXTENSION IF NOT EXISTS ltree;
```

## Notes

- Input accepts `list[str]` or `str` — stored as dot-separated string
- Path components must be ≤256 bytes each
- Use with `BaseHierarchyModel` for tree operations (ancestors, descendants, move_to)
- A `GiSTIndex` accelerates `@>`, `<@`, `~` and `@` queries (not the `^` variants)
