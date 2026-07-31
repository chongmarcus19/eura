"""Static collector — who WRITES and who READS every column and function.

WHY THIS EXISTS
A driven run shows what one run happened to exercise. It can never prove a field
is NEVER read, and "written but never read" is the cell that produced every
doc-rot finding this repo has had. Only a static pass can produce it.

THE HARD PART IS PRECISION, NOT COVERAGE
Grepping for a column name is worse than useless here, because Eura's codebase
reuses column names as dict keys. `taste_signals` is a real column on
`distilled_sessions` AND the key of an LLM extraction payload in
`controller/taste_context.py` and `methods/rejection_extractor.py`. A name-match
collector sees the dict key, concludes "read", and misses a genuinely dead
column. So a read only counts when the value being subscripted actually came out
of a database cursor.

HOW THAT WORKS
1. SQL literals give the ground truth for writes (`INSERT`/`UPDATE`/`RETURNING`)
   and for explicit reads (`SELECT col`).
2. `SELECT *` puts a whole row in scope without naming anything. We track it as
   `select_star` — reachable, but NOT a read on its own. This distinction is the
   whole ballgame for `distilled_sessions.taste_signals`, which is SELECT *-ed
   into the Tier-1 snapshot and then never keyed.
3. A field-sensitive taint pass follows cursor results through assignments,
   `dict()`, indexing, comprehensions, dict literals and function returns. A
   subscript with a constant key on a tainted value IS a column read; the same
   subscript on an LLM payload is not tainted and is correctly ignored.

LAYERS
Every reference is tagged prod / sim / test / script. Verdicts are computed from
the PROD layer only. A column read exclusively by the sim harness is still
write-only in production — that is the convergence-gap cell, and collapsing the
layers would hide it.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from services.sysmodel.schema_catalog import Table, build_catalog, unregistered_migrations

# --------------------------------------------------------------------------
# Layers
# --------------------------------------------------------------------------

_LAYER_RULES = [
    ("test", ("tests/", "conftest.py")),
    # Every `*_mcp/` package is developer tooling, not the path the phone takes.
    # An earlier version named only eura_mcp/, so brand_mcp, board_mcp,
    # closet_mcp and sandbox_mcp fell through to "other" — which happened not to
    # change any verdict (only the `prod` layer decides those) but did mislabel
    # their refs. Matching the suffix covers MCP servers added later too.
    ("sim", ("eura_mcp/", "services/sim/", "services/sandbox/", "_mcp/")),
    ("script", ("scripts/", "evals/", "tools/", "services/sysmodel/")),
    (
        "prod",
        (
            "api/",
            "controller/",
            "services/",
            "methods/",
            "prompts/",
            "utils/",
            "hume/",
            "models/",
        ),
    ),
]


def layer_of(relpath: str) -> str:
    # Any top-level `*_mcp/` package is developer tooling. Named packages were
    # listed individually until brand_mcp / board_mcp / closet_mcp / sandbox_mcp
    # were found falling through to "other" — harmless for verdicts (only the
    # `prod` layer decides those) but a mislabel, and one that would have grown
    # with every new MCP server.
    head = relpath.split("/", 1)[0]
    if head.endswith("_mcp"):
        return "sim"
    for layer, prefixes in _LAYER_RULES:
        for p in prefixes:
            if relpath.startswith(p) or f"/{p}" in relpath or relpath.endswith(p):
                return layer
    return "other"


# --------------------------------------------------------------------------
# Subsystems
# --------------------------------------------------------------------------
# A global live/dead verdict is too blunt for the question this model is asked.
# `distilled_sessions.taste_signals` is a live read for Mart's feed profile and a
# dead one for coaching — and "memory writes it, Mart reads it, coaching never
# does" is a far more useful sentence than "live". Ordered most-specific first.

_SUBSYSTEM_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("knowledge", ("services/fashion/", "prompts/fashion_reasoning.py", "services/research/")),
    (
        "mart",
        (
            "services/mart/",
            "services/mart_cache/",
            "services/closet/profile.py",
            "services/product_library/",
            "api/routes/mart",
        ),
    ),
    (
        "memory",
        (
            "services/memory/",
            "services/taste/",
            "controller/taste_context.py",
            "services/onboarding/",
            "services/pinterest/",
            "services/styling_profile/",
        ),
    ),
    (
        "camera_cv",
        (
            "services/computer_vision/",
            "services/closet/",
            "controller/camera_transport.py",
            "controller/closet_ingest.py",
            "controller/image_processing.py",
            "controller/local_segmenter.py",
            "services/photo_grading/",
            "services/color_analysis/",
        ),
    ),
    (
        "coaching",
        (
            "prompts/",
            "controller/",
            "services/llm/",
            "services/agent/",
            "services/hume/",
            "api/routes/hume.py",
            "hume/",
        ),
    ),
    ("storage", ("services/storage/",)),
    ("api", ("api/",)),
]


def subsystem_of(relpath: str) -> str:
    for name, prefixes in _SUBSYSTEM_RULES:
        if any(relpath.startswith(p) for p in prefixes):
            return name
    return "other"


# --------------------------------------------------------------------------
# SQL statement parsing (over string literals found in Python)
# --------------------------------------------------------------------------

_SQL_HINT = re.compile(r"\b(SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b", re.IGNORECASE)
_INSERT_RE = re.compile(r"INSERT\s+INTO\s+([A-Za-z_]\w*)\s*\(([^)]*)\)", re.IGNORECASE | re.DOTALL)
_UPDATE_RE = re.compile(
    r"UPDATE\s+([A-Za-z_]\w*)\s+SET\s+(.*?)(?:\bWHERE\b|\bRETURNING\b|$)", re.IGNORECASE | re.DOTALL
)
_SELECT_RE = re.compile(r"\bSELECT\b(.*?)\bFROM\b\s+([A-Za-z_]\w*)", re.IGNORECASE | re.DOTALL)
_FROM_JOIN_RE = re.compile(r"\b(?:FROM|JOIN)\s+([A-Za-z_]\w*)", re.IGNORECASE)
_RETURNING_RE = re.compile(r"\bRETURNING\b(.*?)(?:;|$)", re.IGNORECASE | re.DOTALL)
_SET_ASSIGN_RE = re.compile(r"([A-Za-z_]\w*)\s*=", re.IGNORECASE)
_CONFLICT_UPDATE_RE = re.compile(
    r"ON\s+CONFLICT.*?DO\s+UPDATE\s+SET\s+(.*?)(?:\bWHERE\b|;|$)", re.IGNORECASE | re.DOTALL
)
_IDENT_RE = re.compile(r"[A-Za-z_]\w*")

# What `_string_of` substitutes for an interpolated f-string expression.
_OPAQUE = " ? "

# CREATE TABLE inside a Python string — tables built by application code rather
# than by a migration file.
_INLINE_CREATE_RE = re.compile(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?([A-Za-z_]\w*)", re.IGNORECASE)

_SQL_NOISE = {
    "coalesce",
    "nullif",
    "trim",
    "cast",
    "as",
    "distinct",
    "count",
    "sum",
    "avg",
    "min",
    "max",
    "now",
    "case",
    "when",
    "then",
    "else",
    "end",
    "null",
    "true",
    "false",
    "and",
    "or",
    "not",
    "on",
    "conflict",
    "do",
    "nothing",
    "excluded",
    "jsonb",
    "text",
    "int",
    "integer",
    "vector",
    "array",
    "to_jsonb",
    "lower",
    "upper",
    "greatest",
    "least",
    "extract",
    "interval",
    "desc",
    "asc",
    "limit",
}


@dataclass
class SqlFacts:
    """What one SQL string says about columns, before we know the schema."""

    tables: set[str] = field(default_factory=set)
    writes: set[tuple[str, str]] = field(default_factory=set)  # (table, column)
    reads: set[tuple[str | None, str]] = field(default_factory=set)  # (table|None, column)
    select_star_tables: set[str] = field(default_factory=set)
    # Tables whose column list is built at runtime (f-string interpolation).
    # We cannot see which columns those statements touch, so every verdict on
    # such a table is unsound. Declaring the blind spot beats guessing: an
    # unverifiable claim rendered as derived truth is the exact failure this
    # model exists to end.
    opaque_write_tables: set[str] = field(default_factory=set)


def _cols_from_list(chunk: str) -> list[str]:
    out = []
    for part in chunk.split(","):
        part = part.strip()
        if not part or part == "*":
            continue
        # `a.b AS c` -> b ; `col` -> col
        idents = _IDENT_RE.findall(part)
        for ident in idents:
            if ident.lower() not in _SQL_NOISE:
                out.append(ident.lower())
    return out


def parse_sql(sql: str) -> SqlFacts:
    facts = SqlFacts()
    facts.tables = {t.lower() for t in _FROM_JOIN_RE.findall(sql)}

    for m in _INSERT_RE.finditer(sql):
        table = m.group(1).lower()
        facts.tables.add(table)
        if _OPAQUE in m.group(2):
            facts.opaque_write_tables.add(table)
        for col in _cols_from_list(m.group(2)):
            facts.writes.add((table, col))

    # `INSERT INTO t (<f-string>)` never matches _INSERT_RE at all, because the
    # rendered placeholder swallows the closing paren. Catch it separately.
    for m in re.finditer(r"INSERT\s+INTO\s+([A-Za-z_]\w*)\s*\(?[^)]*\?", sql, re.IGNORECASE):
        facts.opaque_write_tables.add(m.group(1).lower())

    for m in _UPDATE_RE.finditer(sql):
        table = m.group(1).lower()
        facts.tables.add(table)
        if _OPAQUE in m.group(2):
            facts.opaque_write_tables.add(table)
        for col in _SET_ASSIGN_RE.findall(m.group(2)):
            if col.lower() not in _SQL_NOISE:
                facts.writes.add((table, col.lower()))

    # `ON CONFLICT (col)` reads the column to resolve the conflict.
    for m in re.finditer(r"ON\s+CONFLICT\s*\(([^)]*)\)", sql, re.IGNORECASE):
        for col in _cols_from_list(m.group(1)):
            facts.reads.add((None, col))

    for m in _CONFLICT_UPDATE_RE.finditer(sql):
        for table in facts.tables:
            for col in _SET_ASSIGN_RE.findall(m.group(1)):
                if col.lower() not in _SQL_NOISE:
                    facts.writes.add((table, col.lower()))

    for m in _SELECT_RE.finditer(sql):
        projection, table = m.group(1), m.group(2).lower()
        facts.tables.add(table)
        if "*" in projection and not _IDENT_RE.search(projection.replace("*", "")):
            facts.select_star_tables.add(table)
        else:
            if "*" in projection:
                facts.select_star_tables.add(table)
            for col in _cols_from_list(projection):
                facts.reads.add((None, col))

    # WHERE / ORDER BY / GROUP BY predicates are reads too — a column used only
    # as a filter is genuinely read, and calling it dead would be wrong.
    tail = re.split(r"\bWHERE\b|\bORDER\s+BY\b|\bGROUP\s+BY\b", sql, flags=re.IGNORECASE)[1:]
    for chunk in tail:
        for ident in _IDENT_RE.findall(chunk):
            if ident.lower() not in _SQL_NOISE:
                facts.reads.add((None, ident.lower()))

    for m in _RETURNING_RE.finditer(sql):
        for col in _cols_from_list(m.group(1)):
            facts.reads.add((None, col))

    return facts


# --------------------------------------------------------------------------
# Taint
# --------------------------------------------------------------------------


class Taint:
    """A value that came (directly or indirectly) out of a DB cursor.

    `tables` is the set of tables the row could have come from. `fields` makes it
    field-sensitive: a dict literal built around tainted values remembers which
    key holds the taint, so `load_tier1(...)["recent_sessions"][0]["taste_signals"]`
    resolves all the way down to a real column read three hops from the cursor.
    """

    __slots__ = ("fields", "tables")

    def __init__(self, tables: set[str] | None = None, fields: dict[str, Taint] | None = None):
        self.tables: set[str] = set(tables or ())
        self.fields: dict[str, Taint] = dict(fields or {})

    def __bool__(self) -> bool:
        return bool(self.tables or self.fields)

    def merge(self, other: Taint) -> Taint:
        out = Taint(self.tables | other.tables, dict(self.fields))
        for k, v in other.fields.items():
            out.fields[k] = out.fields[k].merge(v) if k in out.fields else v
        return out

    def key(self) -> tuple:
        return (
            tuple(sorted(self.tables)),
            tuple(sorted((k, v.key()) for k, v in self.fields.items())),
        )


@dataclass
class Ref:
    file: str
    line: int
    layer: str
    kind: str  # sql_insert | sql_update | sql_select | select_star | keyed_read
    context: str = ""
    subsystem: str = ""


# --------------------------------------------------------------------------
# Per-file visitor
# --------------------------------------------------------------------------


class _FileWalker(ast.NodeVisitor):
    def __init__(
        self,
        relpath: str,
        catalog: dict[str, Table],
        returns_taint: dict[str, Taint],
        fresh_db_tables: frozenset[str] = frozenset(),
    ):
        self.rel = relpath
        self.layer = layer_of(relpath)
        self.subsystem = subsystem_of(relpath)
        self.catalog = catalog
        self.returns_taint = returns_taint  # function name -> Taint of its return
        # What a deploy actually creates, as opposed to what our databases happen
        # to contain. Anything queried but absent from this set is unreachable on
        # a clean build.
        self.fresh_db_tables = fresh_db_tables

        self.col_writes: list[tuple[str, str, Ref]] = []
        self.col_reads: list[tuple[str, str, Ref]] = []
        self.col_star: list[tuple[str, Ref]] = []
        self.opaque_writes: dict[str, Ref] = {}
        self.unreachable_tables: dict[str, Ref] = {}
        # Dict-key accesses on values we could NOT prove came from a cursor. Not
        # reads — but the place a real read HIDES when it arrives through a
        # function argument, which is the collector's known blind spot.
        self.keyed_reads_untainted: dict[str, list[str]] = {}
        self.func_defs: list[tuple[str, int, list[str]]] = []
        # Every name MENTIONED anywhere, not just called. `Depends(get_current_user)`
        # and `sorted(key=_rank)` are real uses; a call-only counter reported 199
        # orphans, nearly all of them wrong, which would have made the whole
        # orphan column untrustworthy.
        self.referenced_names: set[str] = set()
        self.my_returns: dict[str, Taint] = {}

        self._env: list[dict[str, Taint]] = [{}]
        self._last_query_tables: list[set[str]] = [set()]
        self._scope: list[str] = []
        self._pending_returns: list[list[Taint]] = [[]]
        # `sql = f"INSERT INTO t ({cols}) ..."` then `cursor.execute(sql, vals)`.
        # Without this, the whole statement is invisible and every column on
        # that table looks like a phantom. product_library is written exactly
        # this way, so skipping it would have shipped seven false findings.
        self._sql_vars: dict[str, str] = {}

    # -- scope helpers ------------------------------------------------------
    def _push(self):
        self._env.append({})
        self._last_query_tables.append(set())
        self._pending_returns.append([])

    def _pop(self) -> Taint:
        self._env.pop()
        self._last_query_tables.pop()
        rets = self._pending_returns.pop()
        out = Taint()
        for r in rets:
            out = out.merge(r)
        return out

    def _lookup(self, name: str) -> Taint:
        for scope in reversed(self._env):
            if name in scope:
                return scope[name]
        return Taint()

    def _bind(self, name: str, taint: Taint):
        if taint:
            self._env[-1][name] = taint

    def _ref(self, node: ast.AST, kind: str) -> Ref:
        return Ref(
            file=self.rel,
            line=getattr(node, "lineno", 0),
            layer=self.layer,
            kind=kind,
            context=self._scope[-1] if self._scope else "<module>",
            subsystem=self.subsystem,
        )

    # -- functions ----------------------------------------------------------
    def _visit_func(self, node):
        self._scope.append(node.name)
        self._push()
        # Parameters start untainted: taint that arrives through an argument is
        # out of scope, so the collector under-reports reads rather than
        # inventing them. A missed read shows as write-only and gets checked;
        # an invented one would quietly hide a dead column.
        for stmt in node.body:
            self.visit(stmt)
        ret = self._pop()
        self._scope.pop()
        self.func_defs.append((node.name, node.lineno, [self._decorator_name(d) for d in node.decorator_list]))
        if ret:
            prev = self.my_returns.get(node.name)
            self.my_returns[node.name] = prev.merge(ret) if prev else ret

    visit_FunctionDef = _visit_func
    visit_AsyncFunctionDef = _visit_func

    @staticmethod
    def _decorator_name(dec: ast.AST) -> str:
        try:
            return ast.unparse(dec)
        except Exception:  # pragma: no cover - unparse is total in 3.9+
            return ""

    def visit_Return(self, node: ast.Return):
        if node.value is not None:
            t = self._taint_of(node.value)
            if t:
                self._pending_returns[-1].append(t)
            self.visit(node.value)

    # -- statements ---------------------------------------------------------
    def visit_Assign(self, node: ast.Assign):
        self.generic_visit(node)

        sql = _string_of(node.value)
        if sql and _SQL_HINT.search(sql):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self._sql_vars[target.id] = sql

        t = self._taint_of(node.value)
        if not t:
            return
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._bind(target.id, t)
            elif isinstance(target, ast.Tuple):
                for elt in target.elts:
                    if isinstance(elt, ast.Name):
                        self._bind(elt.id, t)

    def visit_For(self, node: ast.For):
        t = self._taint_of(node.iter)
        if t and isinstance(node.target, ast.Name):
            self._bind(node.target.id, t)
        self.generic_visit(node)

    def visit_With(self, node: ast.With):
        for item in node.items:
            t = self._taint_of(item.context_expr)
            if t and isinstance(item.optional_vars, ast.Name):
                self._bind(item.optional_vars.id, t)
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name):
        self.referenced_names.add(node.id)

    def visit_ImportFrom(self, node: ast.ImportFrom):
        # Being imported counts as a reference. An import with no use is a lint
        # finding (ruff already has it), not a system-model finding, and
        # treating it as an orphan would add noise to a column that only works
        # if every row in it is worth reading.
        for alias in node.names:
            self.referenced_names.add(alias.asname or alias.name.split(".")[-1])

    def visit_Attribute(self, node: ast.Attribute):
        self.referenced_names.add(node.attr)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call):
        name = _call_name(node)
        if name:
            self.referenced_names.add(name.split(".")[-1])
            self.referenced_names.add(name)

        # cursor.execute(<sql literal>) — seeds the taint for the next fetch,
        # and is where every write and explicit read is recorded.
        if name and name.split(".")[-1] in ("execute", "executemany"):
            for arg in node.args[:1]:
                sql = _string_of(arg)
                if sql is None and isinstance(arg, ast.Name):
                    sql = self._sql_vars.get(arg.id)
                if sql and _SQL_HINT.search(sql):
                    self._record_sql(sql, node)
        self.generic_visit(node)

    def _record_sql(self, sql: str, node: ast.AST):
        facts = parse_sql(sql)
        real_tables = {t for t in facts.tables if t in self.catalog}
        self._last_query_tables[-1] = real_tables or facts.tables

        for table, col in facts.writes:
            if table in self.catalog and col in self.catalog[table].columns:
                kind = "sql_insert" if "INSERT" in sql.upper() else "sql_update"
                self.col_writes.append((table, col, self._ref(node, kind)))

        for _, col in facts.reads:
            for table in real_tables:
                if col in self.catalog[table].columns:
                    self.col_reads.append((table, col, self._ref(node, "sql_select")))

        for table in facts.select_star_tables:
            if table in self.catalog:
                self.col_star.append((table, self._ref(node, "select_star")))

        for table in facts.opaque_write_tables:
            if table in self.catalog:
                self.opaque_writes.setdefault(table, self._ref(node, "dynamic_write"))

        # Tables this code queries that a FRESHLY BUILT database would not have.
        # This is the Pinterest bug expressed as a static check: api/routes/
        # pinterest.py queried three tables whose only CREATE lived in an
        # unregistered migration, so the code was correct, the database was
        # correct on every machine anyone had touched, and a clean deploy would
        # have failed on "relation does not exist". Catching it needs no database
        # — just the set of tables a deploy actually creates, versus the set the
        # code actually reads.
        for table in facts.tables:
            if table not in self.fresh_db_tables and table not in _SQL_NOISE:
                self.unreachable_tables.setdefault(table, self._ref(node, "unreachable_table"))

    # -- taint evaluation ---------------------------------------------------
    def _taint_of(self, node: ast.AST) -> Taint:
        if isinstance(node, ast.Name):
            return self._lookup(node.id)

        if isinstance(node, ast.Call):
            name = _call_name(node) or ""
            leaf = name.split(".")[-1]
            if leaf in ("fetchone", "fetchall", "fetchmany"):
                return Taint(tables=set(self._last_query_tables[-1]))
            if leaf in ("dict", "list", "tuple") and node.args:
                return self._taint_of(node.args[0])
            if leaf in ("get", "pop") and isinstance(node.func, ast.Attribute):
                base = self._taint_of(node.func.value)
                key = _string_of(node.args[0]) if node.args else None
                if not base and key:
                    self._note_untainted_key(key, node)
                return self._resolve_key(base, key, node)
            # A call to a repo function whose return value we know is tainted.
            known = self.returns_taint.get(leaf) or self.my_returns.get(leaf)
            if known:
                return known
            return Taint()

        if isinstance(node, ast.Subscript):
            base = self._taint_of(node.value)
            if not base:
                k = _string_of(node.slice)
                if k:
                    self._note_untainted_key(k, node)
                return Taint()
            key = _string_of(node.slice)
            if key is None:
                return base  # numeric/slice index — same row shape
            return self._resolve_key(base, key, node)

        if isinstance(node, ast.Attribute):
            base = self._taint_of(node.value)
            if base:
                return self._resolve_key(base, node.attr, node)
            return Taint()

        if isinstance(node, ast.BoolOp):  # `row or {}`
            out = Taint()
            for v in node.values:
                out = out.merge(self._taint_of(v))
            return out

        if isinstance(node, ast.IfExp):
            return self._taint_of(node.body).merge(self._taint_of(node.orelse))

        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            saved = dict(self._env[-1])
            for gen in node.generators:
                t = self._taint_of(gen.iter)
                if t and isinstance(gen.target, ast.Name):
                    self._bind(gen.target.id, t)
            inner = self._taint_of(node.elt)
            self._env[-1] = saved
            return inner

        if isinstance(node, ast.Dict):
            fields: dict[str, Taint] = {}
            spread = Taint()
            for k, v in zip(node.keys, node.values):
                tv = self._taint_of(v)
                if not tv:
                    continue
                ks = _string_of(k) if k is not None else None
                if ks is None:
                    spread = spread.merge(tv)
                else:
                    fields[ks] = tv
            return Taint(spread.tables, fields).merge(Taint(fields=spread.fields))

        if isinstance(node, (ast.List, ast.Tuple)):
            out = Taint()
            for elt in node.elts:
                out = out.merge(self._taint_of(elt))
            return out

        return Taint()

    def _note_untainted_key(self, key: str, node: ast.AST) -> None:
        if self.layer != "prod" or not key or key.startswith("_"):
            return
        site = f"{self.rel}:{getattr(node, 'lineno', 0)}"
        sites = self.keyed_reads_untainted.setdefault(key, [])
        if site not in sites and len(sites) < 8:
            sites.append(site)

    def _resolve_key(self, base: Taint, key: str | None, node: ast.AST) -> Taint:
        if key is None:
            return base
        if key in base.fields:
            return base.fields[key]
        owners = {t for t in base.tables if key in self.catalog.get(t, Table("")).columns}
        if owners:
            for table in owners:
                self.col_reads.append((table, key, self._ref(node, "keyed_read")))
            # The value of a column can itself be a JSONB blob; keep the row
            # tables so a nested access doesn't silently lose provenance.
            return Taint()
        if not base:
            self._note_untainted_key(key, node)
        return Taint()


def _call_name(node: ast.Call) -> str | None:
    f = node.func
    if isinstance(f, ast.Name):
        return f.id
    if isinstance(f, ast.Attribute):
        try:
            return ast.unparse(f)
        except Exception:  # pragma: no cover
            return f.attr
    return None


def _string_of(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant) and isinstance(v.value, str):
                parts.append(v.value)
            else:
                parts.append(" ? ")
        return "".join(parts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _string_of(node.left), _string_of(node.right)
        if left is not None and right is not None:
            return left + right
    return None


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------

_SKIP_DIRS = {"venv", "__pycache__", ".git", "node_modules", ".pytest_cache", "site-packages"}


def _python_files(backend: Path):
    for path in sorted(backend.rglob("*.py")):
        if any(part in _SKIP_DIRS for part in path.parts):
            continue
        yield path


def collect(backend: Path) -> dict:
    catalog = build_catalog(backend)
    # What a clean deploy builds — registered migrations only. The gap between
    # this and `catalog` is where the Pinterest outage was hiding.
    fresh_db_tables = set(build_catalog(backend, registered_only=True))

    sources: list[tuple[str, ast.Module]] = []
    inline_creates: set[str] = set()
    for path in _python_files(backend):
        rel = path.relative_to(backend).as_posix()  # posix separators so the model is platform-agnostic
        text = path.read_text(encoding="utf-8", errors="replace")
        # Not every table is created by a migration. `schema_migrations` is
        # created by the migration runner itself, in main.py, before any
        # migration runs — so a fresh database does have it, and calling it
        # unreachable would be wrong.
        inline_creates.update(t.lower() for t in _INLINE_CREATE_RE.findall(text))
        try:
            tree = ast.parse(text, filename=rel)
        except SyntaxError:
            continue
        sources.append((rel, tree))
    fresh_db_tables |= inline_creates
    fresh_db_tables = frozenset(fresh_db_tables)

    # Two passes: the first learns which functions return cursor-derived values,
    # the second uses that to follow taint across module boundaries. Two
    # iterations is enough for the shapes that exist here (load_tier1 -> caller);
    # a deeper chain would just under-report, never over-report.
    returns_taint: dict[str, Taint] = {}
    walkers: list[_FileWalker] = []
    for _ in range(2):
        walkers = []
        new_returns: dict[str, Taint] = {}
        for rel, tree in sources:
            w = _FileWalker(rel, catalog, returns_taint, fresh_db_tables)
            w.visit(tree)
            walkers.append(w)
            for name, t in w.my_returns.items():
                new_returns[name] = new_returns[name].merge(t) if name in new_returns else t
        if {k: v.key() for k, v in new_returns.items()} == {k: v.key() for k, v in returns_taint.items()}:
            break
        returns_taint = new_returns

    columns: dict[str, dict] = {}
    for table, tbl in catalog.items():
        for col in sorted(tbl.columns):
            columns[f"{table}.{col}"] = {
                "table": table,
                "column": col,
                "defined_in": tbl.columns[col],
                "writers": [],
                "readers": [],
                "select_star": [],
            }

    opaque: dict[str, dict] = {}
    unreachable: dict[str, dict] = {}
    keyed_untainted: dict[str, list[str]] = {}
    for w in walkers:
        for table, ref in w.opaque_writes.items():
            opaque.setdefault(table, asdict(ref))
        # Only production code matters here. The sim and the tests run against
        # databases someone has already set up by hand; it is the deploy path
        # that breaks.
        if w.layer == "prod":
            for table, ref in w.unreachable_tables.items():
                unreachable.setdefault(table, asdict(ref))
            for key, sites in w.keyed_reads_untainted.items():
                acc = keyed_untainted.setdefault(key, [])
                for site in sites:
                    if site not in acc and len(acc) < 8:
                        acc.append(site)

    for w in walkers:
        for table, col, ref in w.col_writes:
            key = f"{table}.{col}"
            if key in columns:
                columns[key]["writers"].append(asdict(ref))
        for table, col, ref in w.col_reads:
            key = f"{table}.{col}"
            if key in columns:
                columns[key]["readers"].append(asdict(ref))
        for table, ref in w.col_star:
            for col in catalog[table].columns:
                key = f"{table}.{col}"
                if key in columns:
                    columns[key]["select_star"].append(asdict(ref))

    for info in columns.values():
        info["writers"] = _dedupe(info["writers"])
        info["readers"] = _dedupe(info["readers"])
        info["select_star"] = _dedupe(info["select_star"])
        info["db_managed"] = info["column"] in catalog[info["table"]].db_managed
        info["opaque_writes"] = info["table"] in opaque
        info["verdict"] = _verdict(info)
        info["written_by"] = sorted({r["subsystem"] for r in _prod(info["writers"])})
        info["read_by"] = sorted({r["subsystem"] for r in _prod(info["readers"])})
        # Reachable-but-unread: pulled into scope by a SELECT * and then never
        # keyed. Not a read. This is the cell that hides dead columns in plain
        # sight, so it gets its own field rather than being folded into either.
        info["star_only_in"] = sorted({r["subsystem"] for r in _prod(info["select_star"])} - set(info["read_by"]))

    functions = _collect_functions(walkers)

    return {
        "schema": {t: {"columns": sorted(tbl.columns), "defined_in": tbl.defined_in} for t, tbl in catalog.items()},
        "columns": columns,
        "functions": functions,
        "unregistered_migrations": unregistered_migrations(backend),
        "opaque_write_tables": opaque,
        "unreachable_tables": unreachable,
        "keyed_reads_untainted": keyed_untainted,
        "fresh_db_tables": sorted(fresh_db_tables),
        "counts": {
            "tables": len(catalog),
            "columns": len(columns),
            "files_parsed": len(sources),
        },
    }


def _dedupe(refs: list[dict]) -> list[dict]:
    seen, out = set(), []
    for r in refs:
        k = (r["file"], r["line"], r["kind"])
        if k not in seen:
            seen.add(k)
            out.append(r)
    return sorted(out, key=lambda r: (r["file"], r["line"]))


def _prod(refs: list[dict]) -> list[dict]:
    return [r for r in refs if r["layer"] == "prod"]


def _verdict(info: dict) -> str:
    """Liveness as judged on the PRODUCTION path only.

    A column the sim harness reads but production never does is still write-only
    in production; that is the convergence-gap cell, and merging the layers here
    would erase exactly the finding the model exists to surface.
    """
    w, r = _prod(info["writers"]), _prod(info["readers"])
    if w and r:
        return "live"
    if w and not r:
        return "write_only"
    if r and not w:
        # The DB fills these in (DEFAULT / PK / SERIAL), so no application
        # writer is expected and "phantom" would be a lie.
        if info.get("db_managed"):
            return "live"
        # We could not see this table's writes at all (runtime-built column
        # list), so we have no basis to call anything phantom.
        if info.get("opaque_writes"):
            return "opaque"
        return "phantom"
    if info["writers"] or info["readers"]:
        return "sim_only"
    if info.get("opaque_writes"):
        return "opaque"
    return "dead"


_ENTRYPOINT_DECORATORS = (
    "router.",
    "app.",
    "mcp.tool",
    "pytest.",
    "property",
    "staticmethod",
    "classmethod",
    "abstractmethod",
    "asynccontextmanager",
    "contextmanager",
    "field_validator",
    "validator",
    "lru_cache",
    "cache",
    "overload",
)


def _collect_functions(walkers: list[_FileWalker]) -> dict:
    # Where each name is referenced, by layer — so "only tests reach this" is a
    # different (and more interesting) verdict than "nothing reaches this".
    refs_by_layer: dict[str, set[str]] = {}
    for w in walkers:
        refs_by_layer.setdefault(w.layer, set()).update(w.referenced_names)
    prod_refs = refs_by_layer.get("prod", set())
    nonprod_refs = set().union(*(v for k, v in refs_by_layer.items() if k != "prod")) if refs_by_layer else set()

    out: dict[str, dict] = {}
    for w in walkers:
        for name, line, decorators in w.func_defs:
            if name.startswith("__") and name.endswith("__"):
                continue
            if name.startswith("test_") or w.layer == "test":
                continue
            decorated_entry = any(any(d.startswith(p) or p in d for p in _ENTRYPOINT_DECORATORS) for d in decorators)
            out[f"{w.rel}::{name}"] = {
                "file": w.rel,
                "line": line,
                "name": name,
                "layer": w.layer,
                "subsystem": w.subsystem,
                "decorators": decorators,
                "entrypoint": decorated_entry,
                "verdict": _function_verdict(name, decorated_entry, prod_refs, nonprod_refs),
            }
    return out


def _function_verdict(name: str, entrypoint: bool, prod_refs: set[str], nonprod_refs: set[str]) -> str:
    if entrypoint:
        return "live"
    if name in prod_refs:
        return "live"
    if name in nonprod_refs:
        # Reachable only from tests / the sim harness / scripts. Not dead, but
        # not on the path the phone takes either.
        return "nonprod_only"
    return "orphan"


def main(backend: Path | None = None, out: Path | None = None) -> dict:
    backend = backend or Path(__file__).resolve().parents[2]
    model = collect(backend)
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(model, indent=2), encoding="utf-8")
    return model


if __name__ == "__main__":  # pragma: no cover
    import sys

    m = main(out=Path(sys.argv[1]) if len(sys.argv) > 1 else None)
    print(json.dumps(m["counts"], indent=2))
