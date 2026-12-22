"""Estimate the bytes a SELECT will scan, before it runs, from Iceberg metadata only (ADR 0005).

Iceberg manifests record, for every data file, the bytes each column takes on disk
(`column_sizes`, field 108 of the spec) and its min/max values. So the estimate is:

1. Parse the SQL; refuse anything that is not a single read-only query.
2. For each table, find the columns it uses (all of them for SELECT *).
3. Turn the simple filters (=, <, <=, >, >=, BETWEEN, IN, joined by AND) into an Iceberg row
   filter and let the library drop the files that cannot match (partitions and min/max).
4. Add up the bytes of the used columns in the files that are left, once for every time the
   query reads the table.

A filter only drops files in a simple one-table SELECT, and one it cannot translate is ignored, so
pruning errs on the high side. It does not know about Parquet row groups inside a file, which Athena can also skip.
How far off it is gets measured against what AWS bills (layer 4).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import Scope, build_scope

from cost.prices import athena_billed_bytes, athena_usd, duckdb_remote_usd


class NotAllowed(ValueError):
    """The statement is not a single read-only query."""


@dataclass
class TableScan:
    table: str
    columns: list[str]
    files_total: int
    files_kept: int
    bytes: int
    filter: str


@dataclass
class Preview:
    """A few rows of one table, answered by reading one data file instead of running an engine."""

    table: str
    columns: list[tuple[str, str]]  # (column, name in the answer)
    rows: int
    path: str
    bytes: int


PREVIEW_MAX_ROWS = 1000


@dataclass
class Estimate:
    scanned_bytes: int
    athena_billed_bytes: int
    athena_usd: float
    duckdb_remote_usd: float
    tables: list[TableScan] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    preview: Preview | None = None


WRITE_NODES = (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter)


def parse_read_only(sql: str, dialect: str = "athena") -> exp.Expression:
    statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    if len(statements) != 1:
        raise NotAllowed("exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, exp.Query):
        raise NotAllowed(f"only SELECT is allowed, got {tree.key.upper()}")
    if any(isinstance(node, WRITE_NODES) for node in tree.walk()):
        raise NotAllowed("the query contains a write")
    if any(t.catalog for t in tree.find_all(exp.Table)):
        # The estimate reads one catalog; a query naming another would be priced on the wrong table.
        raise NotAllowed("name tables as namespace.table, without a catalog")
    return tree


def table_reads(tree: exp.Expression) -> list[exp.Table]:
    """Every read of a physical table, one entry per time the engine will scan it.

    A CTE used twice, a UNION of the same table or a self-join scan it twice, and Athena bills
    both. Names are resolved by scope, so a CTE called like a table does not hide the table.
    """

    def walk(scope: Scope) -> list[exp.Table]:
        reads: list[exp.Table] = []
        for _, source in scope.selected_sources.values():
            reads += [source] if isinstance(source, exp.Table) else walk(source)
        for child in [*scope.subquery_scopes, *scope.set_operation_scopes]:
            reads += walk(child)
        return reads

    root = build_scope(tree)
    reads = walk(root) if root else []
    seen = {id(t) for t in reads}
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    for t in tree.find_all(exp.Table):
        if id(t) not in seen and (t.db or t.name.lower() not in ctes):
            raise NotAllowed(f"cannot tell how often {t.name} would be read")
    return reads


def _table_name(t: exp.Table, default_namespace: str) -> str:
    return f"{t.db or default_namespace}.{t.name}"


def _columns_by_table(
    tree: exp.Expression, tables: list[exp.Table], default_namespace: str
) -> dict[str, set[str] | None]:
    """Columns used per physical table; None means every column (SELECT * or unresolved)."""
    alias_to_table = {}
    for t in tables:
        name = _table_name(t, default_namespace)
        alias_to_table[(t.alias_or_name or t.name).lower()] = name
        alias_to_table[t.name.lower()] = name
    used: dict[str, set[str] | None] = {_table_name(t, default_namespace): set() for t in tables}
    if any(isinstance(s, exp.Star) for s in tree.find_all(exp.Star)):
        stars = list(tree.find_all(exp.Star))
        for s in stars:
            parent = s.parent
            qualifier = (
                parent.table.lower() if isinstance(parent, exp.Column) and parent.table else None
            )
            if isinstance(s.parent, (exp.Count, exp.AggFunc)):
                continue  # COUNT(*) reads no column
            if qualifier and qualifier in alias_to_table:
                used[alias_to_table[qualifier]] = None
            else:
                for name in used:
                    used[name] = None
    for join in tree.find_all(exp.Join):
        for ident in join.args.get("using") or []:
            for cols in used.values():
                if cols is not None:
                    cols.add(ident.name.lower())
    for col in tree.find_all(exp.Column):
        if isinstance(col.this, exp.Star):
            continue
        name = col.name.lower()
        if not col.table and name in alias_to_table:  # the whole row used as a value
            used[alias_to_table[name]] = None
        if col.table and col.table.lower() in alias_to_table:
            targets = [alias_to_table[col.table.lower()]]
        else:
            targets = list(used)  # unqualified: charge every table that may hold it
        for tbl in targets:
            if used[tbl] is not None:
                used[tbl].add(name)
    return used


def _literal(node: exp.Expression):
    if isinstance(node, exp.Literal):
        return (
            node.this
            if node.is_string
            else float(node.this)
            if "." in node.this
            else int(node.this)
        )
    if isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal):
        return node.this.this
    if isinstance(node, (exp.Date, exp.TsOrDsToDate)) and isinstance(node.this, exp.Literal):
        return node.this.this
    raise ValueError("not a literal")


def _row_filter(where: exp.Expression | None, columns: set[str]):
    """Translate the AND-joined simple predicates on this table's columns; skip the rest."""
    from pyiceberg import expressions as ie

    if where is None:
        return ie.AlwaysTrue(), "none"
    parts, text = [], []
    conjuncts = list(where.flatten()) if isinstance(where, exp.And) else [where]
    ops = {
        exp.EQ: ie.EqualTo,
        exp.GT: ie.GreaterThan,
        exp.GTE: ie.GreaterThanOrEqual,
        exp.LT: ie.LessThan,
        exp.LTE: ie.LessThanOrEqual,
    }
    for c in conjuncts:
        try:
            if type(c) in ops and isinstance(c.this, exp.Column) and c.this.name.lower() in columns:
                parts.append(ops[type(c)](c.this.name.lower(), _literal(c.expression)))
            elif isinstance(c, exp.Between) and isinstance(c.this, exp.Column):
                n = c.this.name.lower()
                if n in columns:
                    parts += [
                        ie.GreaterThanOrEqual(n, _literal(c.args["low"])),
                        ie.LessThanOrEqual(n, _literal(c.args["high"])),
                    ]
            elif isinstance(c, exp.In) and isinstance(c.this, exp.Column):
                n = c.this.name.lower()
                if n in columns:
                    parts.append(ie.In(n, {_literal(v) for v in c.expressions}))
            else:
                continue
            text.append(c.sql())
        except ValueError:
            continue
    if not parts:
        return ie.AlwaysTrue(), "none usable"
    expr = parts[0]
    for p in parts[1:]:
        expr = ie.And(expr, p)
    return expr, " AND ".join(text)


def _prunable_where(tree: exp.Expression, reads: list[exp.Table]) -> exp.Expression | None:
    """A WHERE may drop files only when it can mean nothing else: one SELECT over one table."""
    where = tree.args.get("where")
    source = tree.args.get("from_") or tree.args.get("from")
    simple = (
        isinstance(tree, exp.Select)
        and len(reads) == 1
        and source is not None
        and source.this is reads[0]
        and len(list(tree.find_all(exp.Select))) == 1
        and not tree.args.get("joins")
    )
    return where.this if simple and where else None


def _preview_shape(tree: exp.Expression, reads: list[exp.Table]):
    """(columns or None for all, rows) when any n rows of one table answer the query."""
    if not isinstance(tree, exp.Select) or len(reads) != 1 or tree.find(exp.CTE):
        return None
    if len(list(tree.find_all(exp.Select))) != 1:
        return None
    other = ("joins", "where", "group", "order", "having", "distinct", "offset", "qualify")
    if any(tree.args.get(k) for k in other):
        return None
    limit = tree.args.get("limit")
    n = limit.expression if limit else None
    if not (isinstance(n, exp.Literal) and not n.is_string and n.this.isdigit()):
        return None
    if not 0 < int(n.this) <= PREVIEW_MAX_ROWS:
        return None
    if len(tree.expressions) == 1 and isinstance(tree.expressions[0], exp.Star):
        return None, int(n.this)
    columns = []
    for e in tree.expressions:
        inner = e.this if isinstance(e, exp.Alias) else e
        if not isinstance(inner, exp.Column) or isinstance(inner.this, exp.Star):
            return None
        columns.append((inner.name.lower(), e.alias_or_name))
    return columns, int(n.this)


def _preview(tree, reads, catalog, default_namespace: str) -> Preview | None:
    """The cheapest single file that holds enough rows, priced from its column sizes."""
    shape = _preview_shape(tree, reads)
    if shape is None:
        return None
    columns, rows = shape
    name = _table_name(reads[0], default_namespace)
    table = catalog.load_table(name)
    fields = {f.name.lower(): f for f in table.schema().fields}
    if columns is None:
        columns = [(c, fields[c].name) for c in fields]
    if any(c not in fields for c, _ in columns):
        return None
    ids = {fields[c].field_id for c, _ in columns}
    best = None
    for task in table.scan().plan_files():
        if task.delete_files or task.file.record_count < rows:
            continue
        sizes = task.file.column_sizes or {}
        if sizes and all(i in sizes for i in ids):
            size = sum(sizes[i] for i in ids)
        else:
            size = task.file.file_size_in_bytes
        if best is None or size < best[0]:
            best = size, task.file.file_path
    if best is None:
        return None
    columns = [(fields[c].name, out) for c, out in columns]
    return Preview(name, columns, rows, best[1], best[0])


def estimate(sql: str, catalog, default_namespace: str, dialect: str = "athena") -> Estimate:
    tree = parse_read_only(sql, dialect)
    notes: list[str] = []
    scans: list[TableScan] = []
    reads = table_reads(tree)
    times = Counter(_table_name(t, default_namespace) for t in reads)
    where = _prunable_where(tree, reads)
    if where is None and tree.find(exp.Where):
        notes.append("not a simple one-table query: filters ignored, files not pruned")
    for name, cols in _columns_by_table(tree, reads, default_namespace).items():
        table = catalog.load_table(name)
        schema = table.schema()
        all_cols = {f.name.lower(): f.field_id for f in schema.fields}
        wanted = set(all_cols) if cols is None else {c for c in cols if c in all_cols}
        if not wanted:  # COUNT(*) and the like: Athena still opens the files, charge one column
            wanted = {min(all_cols, key=all_cols.get)}
            notes.append(f"{name}: no column read; charged the smallest field id")
        row_filter, filter_text = _row_filter(where, set(all_cols))
        ids = {all_cols[c] for c in wanted}
        total = sum(1 for _ in table.scan().plan_files())
        kept, size = 0, 0
        for task in table.scan(row_filter=row_filter).plan_files():
            kept += 1
            sizes = task.file.column_sizes or {}
            if sizes and all(i in sizes for i in ids):
                size += sum(sizes[i] for i in ids)
            else:  # no column metrics: charge the whole file, the safe side
                size += task.file.file_size_in_bytes
                notes.append(f"{name}: a file without column sizes, charged whole")
        if times[name] > 1:
            notes.append(f"{name}: read {times[name]} times, charged every time")
        scans.append(TableScan(name, sorted(wanted), total, kept, size * times[name], filter_text))
    scanned = sum(s.bytes for s in scans)
    return Estimate(
        scanned_bytes=scanned,
        athena_billed_bytes=athena_billed_bytes(scanned),
        athena_usd=athena_usd(scanned),
        duckdb_remote_usd=duckdb_remote_usd(scanned),
        tables=scans,
        notes=sorted(set(notes)),
        preview=_preview(tree, reads, catalog, default_namespace),
    )
