"""Pick the tables a question needs, so the prompt does not carry the whole schema.

With 13 tables the full schema fits in the prompt; with hundreds it would not, and a
small model would also pick the wrong tables more often. This module matches the
question against every table the caller's role can read, keeps the few that cover
what the question talks about, then adds the tables needed to join them, found on
the foreign-key graph.

Everything comes from the database: table and column COMMENTs (which carry the
Vietnamese terms users type), the text values of small lookup tables (subject and
class names...), and foreign keys. Adding a table needs no code or
prompt change, only good comments. Deterministic, no LLM call, so it is fast and
testable; it can only choose among tables the role is already allowed to read.
"""

from __future__ import annotations

import itertools
import math
import re
import unicodedata
from collections import deque
from dataclasses import dataclass, field

# Words common in questions that say nothing about which table to use.
_STOP = {
    "có", "bao", "nhiêu", "của", "tôi", "mình", "là", "gì", "nào", "các", "những",
    "cho", "xem", "và", "với", "trong", "thì", "sao", "còn", "đã", "chưa", "này", "nay",
    "được", "không", "nhất", "theo", "từng", "mỗi", "hãy", "liệt", "kê", "ai", "top",
    "e", "g", "the", "of", "a", "an", "is", "in", "to", "per", "for", "one", "by", "id",
}

# Foreign key as rendered by pg_get_constraintdef.
_FOREIGN_KEY = re.compile(
    r"FOREIGN KEY \(([^)]+)\) REFERENCES (\w+)\s*\(([^)]+)\)", re.IGNORECASE
)
_WORD = re.compile(r"[0-9a-zà-ỹđ]+", re.IGNORECASE)
_TABLE_REF = re.compile(r"\b(?:from|join)\s+([a-z_][a-z0-9_]*)", re.IGNORECASE)

# Terms in a table's own name or comment weigh more than those in its columns.
_TABLE_LEVEL = 1.5

# The first parenthesis of a table comment lists what users call the table
# ("Subjects graded by score (môn, môn học): ..."). Such a name always counts for its
# table, even when another table already matched the same words.
_ALIASES = re.compile(r"\(([^)]*)\)")
_ALIAS_WEIGHT = 2.0

# Short SQL words a generated table alias must not be.
# ("at" is left out: PostgreSQL accepts it as an alias.)
_SQL_WORDS = {"as", "by", "do", "if", "in", "is", "no", "of", "on", "or", "to", "all",
              "and", "any", "asc", "end", "for", "not", "set", "top", "use"}


def table_aliases(tables: list[str]) -> dict[str, str]:
    """Stable short alias per table: initials of its words ("teaching_assignments" ->
    "ta"), or its first two letters ("scores" -> "sc"); longer when taken."""
    aliases: dict[str, str] = {}
    for table in tables:
        parts = table.split("_")
        candidates = ["".join(p[0] for p in parts if p)] if len(parts) > 1 else []
        candidates += [table[:2], table[:3], table[:4]]
        alias = next(
            (c for c in candidates if c not in _SQL_WORDS and c not in aliases.values()), None
        )
        if alias is None:
            alias = f"{table[:2]}{len(aliases)}"
        aliases[table] = alias
    return aliases

# Weight of a matched term by its number of syllables: Vietnamese words are mostly
# two syllables ("học sinh", "điểm danh"), so single syllables are weak evidence.
_LENGTH_WEIGHT = {1: 0.5, 2: 2.0, 3: 2.5}


# Phrases never span punctuation: "Hóa học, Sinh học" must not give "học sinh".
_PUNCTUATION = re.compile(r"[,.;:()\[\]/=+*\"'!?–-]+")


def _terms(text: str) -> set[str]:
    """Syllables, two- and three-syllable phrases of a text, lower case."""
    terms: set[str] = set()
    for chunk in _PUNCTUATION.split(unicodedata.normalize("NFC", text).lower()):
        words = _WORD.findall(chunk)
        terms |= {w for w in words if w not in _STOP and len(w) > 1 and not w.isdigit()}
        for size in (2, 3):
            for gram in zip(*(words[i:] for i in range(size)), strict=False):
                if not (gram[0] in _STOP or gram[-1] in _STOP):
                    terms.add(" ".join(gram))
    return terms


@dataclass(frozen=True)
class ForeignKey:
    table: str
    columns: tuple[str, ...]
    ref_table: str
    ref_columns: tuple[str, ...]

    def join_condition(self, aliases: dict[str, str]) -> str:
        a, b = aliases.get(self.table, self.table), aliases.get(self.ref_table, self.ref_table)
        pairs = zip(self.columns, self.ref_columns, strict=True)
        on = " AND ".join(f"{b}.{r} = {a}.{c}" for c, r in pairs)
        return f"{self.table} {a} JOIN {self.ref_table} {b} ON {on}"


@dataclass
class Selection:
    tables: list[str]  # in catalog order
    matched: dict[str, list[str]]  # table chosen for the question -> terms it covered
    referenced: list[str]  # tables named in the comment of a matched table
    added_for_joins: list[str]  # tables added only to connect the others
    joins: list[str]  # join conditions between the selected tables
    fallback: bool = False  # nothing matched: every table was kept


@dataclass
class SchemaIndex:
    """Searchable view of the tables one role can read."""

    documents: dict[str, str]  # table -> name, comment, columns and their comments
    foreign_keys: list[ForeignKey]
    headlines: dict[str, str] = field(default_factory=dict)  # table -> name and comment
    _terms: dict[str, set[str]] = field(default_factory=dict, init=False)
    _headline_terms: dict[str, set[str]] = field(default_factory=dict, init=False)
    _aliases: dict[str, set[str]] = field(default_factory=dict, init=False)
    sql_aliases: dict[str, str] = field(default_factory=dict, init=False)
    _weight: dict[str, float] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        self._terms = {table: _terms(doc) for table, doc in self.documents.items()}
        self._headline_terms = {t: _terms(text) for t, text in self.headlines.items()}
        self.sql_aliases = table_aliases(list(self.documents))
        for table, text in self.headlines.items():
            first = _ALIASES.search(text)
            names = [n.strip() for n in re.split(r"[,;]", first.group(1))] if first else []
            # Only whole names count ("môn học"), not their syllables ("học").
            self._aliases[table] = {
                n.lower() for n in names if n and " " in n or (n and n.lower() not in _STOP)
            }
        count = len(self._terms) or 1
        df: dict[str, int] = {}
        for terms in self._terms.values():
            for term in terms:
                df[term] = df.get(term, 0) + 1
        # Rare terms decide; a term found in many tables counts for little.
        self._weight = {
            t: math.log(1 + count / n) * _LENGTH_WEIGHT[min(t.count(" ") + 1, 3)]
            for t, n in df.items()
        }

    @classmethod
    def build(
        cls,
        tables: dict[str, str],
        columns: dict[str, list[list]],
        constraints: dict[str, list[str]],
        values: dict[str, list[str]] | None = None,
    ) -> SchemaIndex:
        """From SchemaCatalog data: comments per table, columns, constraint definitions,
        and the text values of small lookup tables."""
        documents, headlines = {}, {}
        for table, comment in tables.items():
            headlines[table] = f"{table.replace('_', ' ')} {comment}"
            parts = [headlines[table]]
            for column, _type, _nullable, column_comment in columns.get(table, []):
                parts += [column.replace("_", " "), column_comment or ""]
            parts += (values or {}).get(table, [])
            documents[table] = " ".join(parts)
        keys = []
        for table, definitions in constraints.items():
            for definition in definitions:
                match = _FOREIGN_KEY.search(definition)
                if match and match.group(2) in tables:
                    keys.append(
                        ForeignKey(
                            table,
                            tuple(c.strip() for c in match.group(1).split(",")),
                            match.group(2),
                            tuple(c.strip() for c in match.group(3).split(",")),
                        )
                    )
        return cls(documents, keys, headlines)

    # -- matching -------------------------------------------------------------------------

    def cover(self, text: str, top_k: int = 5, min_gain: float = 0.6) -> dict[str, list[str]]:
        """Tables that together cover the terms of the text, greedily.

        Each step takes the table covering the most weight not yet covered, so a question
        about "điểm trung bình môn Toán khối 11" gets scores, subjects and classes rather
        than three tables that all match "điểm". Stops when no table adds `min_gain`.
        """
        query = {t for t in _terms(text) if t in self._weight}
        uncovered = set(query)
        chosen: dict[str, list[str]] = {}
        while query and len(chosen) < top_k:
            gains = {
                table: self._gain(table, uncovered, query)
                for table in self._terms
                if table not in chosen
            }
            table, gain = max(gains.items(), key=lambda kv: kv[1], default=("", 0.0))
            if gain < min_gain:
                break
            covered = (uncovered | (query & self._aliases[table])) & self._terms[table]
            chosen[table] = sorted(covered, key=lambda t: -self._weight[t])
            uncovered -= covered
        return chosen

    def _gain(self, table: str, uncovered: set[str], query: set[str]) -> float:
        headline = self._headline_terms.get(table, set())
        gain = sum(
            self._weight[t] * (_TABLE_LEVEL if t in headline else 1)
            for t in uncovered & self._terms[table]
        )
        # Names of the table count even when another table covered them first.
        named = (query & self._aliases.get(table, set())) - uncovered
        return gain + sum(self._weight[t] * _ALIAS_WEIGHT for t in named)

    def _mentions(self, table: str, other: str) -> bool:
        """Whether the comment of `table` names `other` (its own name is skipped)."""
        comment = self.headlines.get(table, "")[len(table) :]
        return re.search(rf"\b{re.escape(other)}\b", comment) is not None

    # -- joins ------------------------------------------------------------------------

    def _graph(self) -> dict[str, set[str]]:
        graph: dict[str, set[str]] = {t: set() for t in self.documents}
        for key in self.foreign_keys:
            graph[key.table].add(key.ref_table)
            graph[key.ref_table].add(key.table)
        return graph

    @staticmethod
    def _path(start: str, goal: str, graph: dict[str, set[str]]) -> list[str]:
        previous: dict[str, str | None] = {start: None}
        queue = deque([start])
        while queue:
            node = queue.popleft()
            if node == goal:
                path = []
                current: str | None = node
                while current is not None:
                    path.append(current)
                    current = previous[current]
                return path[::-1]
            for nxt in sorted(graph[node]):
                if nxt not in previous:
                    previous[nxt] = node
                    queue.append(nxt)
        return []

    def connect(self, tables: list[str], max_hops: int = 3) -> list[str]:
        """The tables plus the fewest tables needed to join them.

        A minimum spanning tree over shortest foreign-key paths (an approximation of the
        Steiner tree): each table is linked by the shortest path to the group, earlier
        tables (better matched) first, so unrelated pairs add no tables.
        """
        graph = self._graph()
        order = {t: i for i, t in enumerate(tables)}
        edges = []
        for a, b in itertools.combinations(tables, 2):
            path = self._path(a, b, graph)
            if path and len(path) - 1 <= max_hops:
                edges.append((len(path), order[a] + order[b], path))
        group = {t: t for t in tables}

        def root(t: str) -> str:
            while group[t] != t:
                t = group[t]
            return t

        connected = list(tables)
        for _, _, path in sorted(edges, key=lambda e: (e[0], e[1])):
            a, b = root(path[0]), root(path[-1])
            if a != b:
                group[a] = b
                connected += [node for node in path if node not in connected]
        return connected

    def joins(self, tables: list[str]) -> list[str]:
        chosen = set(tables)
        return [
            key.join_condition(self.sql_aliases)
            for key in self.foreign_keys
            if key.table in chosen and key.ref_table in chosen
        ]

    # -- selection ----------------------------------------------------------------------

    def select(
        self,
        question: str,
        previous_question: str = "",
        previous_sql: str | None = None,
        top_k: int = 5,
    ) -> Selection:
        """Tables for a question; a follow-up keeps the tables of the previous query."""
        matched = self.cover(question, top_k)
        carried = [
            t
            for t in dict.fromkeys(m.lower() for m in _TABLE_REF.findall(previous_sql or ""))
            if t in self.documents
        ]
        # The previous question counts too: its SQL may have failed or missed a table.
        if previous_question:
            for table, terms in self.cover(previous_question, top_k).items():
                matched.setdefault(table, terms)
        if not matched and not carried:
            every = list(self.documents)
            return Selection(every, {}, [], [], self.joins(every), fallback=True)
        # A comment that names another table ("... LEFT JOIN payments") documents a
        # table that is needed with it.
        referenced = [
            other
            for table in matched
            for other in self.documents
            if other not in matched and self._mentions(table, other)
        ]
        wanted = list(dict.fromkeys([*matched, *carried, *referenced]))
        connected = self.connect(wanted)
        ordered = [t for t in self.documents if t in connected]
        return Selection(
            tables=ordered,
            matched=matched,
            referenced=[t for t in dict.fromkeys(referenced) if t not in carried],
            added_for_joins=[t for t in ordered if t not in wanted],
            joins=self.joins(ordered),
        )
