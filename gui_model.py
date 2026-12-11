"""Tk-free model for the GUI results table: rows, search, filter, sort and summary text."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

# Default table order: blockers first, then additions, then items already in Master.
STATUS_ORDER = ("ERROR", "CONFLICT", "UNSUPPORTED", "WARNING", "ADD", "EXISTS")
# Statuses the user can toggle. Anything else (errors, warnings, unknown actions) is always shown.
TOGGLE_STATUSES = ("CONFLICT", "UNSUPPORTED", "ADD", "EXISTS")
STATUS_LABELS = {
    "CONFLICT": "Conflict",
    "UNSUPPORTED": "Unsupported",
    "ADD": "Add",
    "EXISTS": "Already present",
}
DEFAULT_STATUSES = frozenset({"CONFLICT", "UNSUPPORTED", "ADD"})
ALL_TYPES = "All types"
COLUMNS = ("Type", "Object", "Status", "Reason")

# (summary key, singular, plural) of additions, in display order.
ADDITION_KINDS = (
    ("DataType", "new type", "new types"),
    ("Interface", "interface", "interfaces"),
    ("Port", "port", "ports"),
    ("Connector", "connector", "connectors"),
    ("DataElement", "data element", "data elements"),
    ("ComSpec", "ComSpec", "ComSpecs"),
    ("RunnableAccess", "access point", "access points"),
    ("DataTypeMapping", "type mapping", "type mappings"),
    ("Dependency", "dependency", "dependencies"),
    ("Package", "package", "packages"),
)


@dataclass(frozen=True)
class Row:
    category: str
    object_path: str
    status: str
    reason: str
    source_file: str = ""
    target_file: str = ""
    dependencies: tuple[str, ...] = ()
    message: bool = field(default=False, compare=False)
    # Position in the plan (errors, warnings, then records); the default-order tie-break.
    index: int = field(default=0, compare=False)

    @property
    def display_object(self) -> str:
        return short_path(self.object_path)

    @property
    def values(self) -> tuple[str, str, str, str]:
        return (self.category, self.display_object, self.status, self.reason)

    @property
    def detail(self) -> str:
        if self.message:
            return self.reason
        dependencies = (
            "Dependencies:\n" + "\n".join(f"  {d}" for d in self.dependencies)
            if self.dependencies
            else "Dependencies: none"
        )
        return (
            f"{self.object_path}\n{self.reason}\nSource: {self.source_file}\n"
            f"Target: {self.target_file}\n{dependencies}"
        )

    @property
    def haystack(self) -> str:
        return " ".join(
            [
                self.category,
                self.object_path,
                self.status,
                self.reason,
                # File names only: folder names would match (or exclude) every record.
                _file_name(self.source_file),
                _file_name(self.target_file),
            ]
        ).lower()


def _file_name(path: str) -> str:
    return re.split(r"[\\/]", path)[-1]


NO_MATCH = Row("", "", "INFO", "No items match the current filter", message=True)


def short_path(path: str) -> str:
    """Return the last two segments of an AUTOSAR path, prefixed with an ellipsis if cut."""
    parts = [p for p in path.split("/") if p]
    if len(parts) <= 2:
        return path
    return "…/" + "/".join(parts[-2:])


def _rank(status: str) -> int:
    # Unknown statuses sort just before additions so they are never buried.
    return STATUS_ORDER.index(status) if status in STATUS_ORDER else STATUS_ORDER.index("ADD")


def rows_for(plan) -> list[Row]:
    """All plan records, errors and warnings as rows, in the default order."""
    rows = [Row("Input", "", "ERROR", error, message=True) for error in plan.errors]
    rows += [Row("Connectivity", "", "WARNING", warning, message=True) for warning in plan.warnings]
    rows += [
        Row(
            r.Category,
            r.ObjectPath,
            r.Action,
            r.Reason,
            str(r.SourceFile),
            str(r.TargetFile),
            tuple(r.Dependencies),
        )
        for r in plan.records
    ]
    rows = [replace(row, index=index) for index, row in enumerate(rows)]
    return sort_rows(rows, None, False)


def parse_search(text: str) -> tuple[list[str], list[str]]:
    """Split a query into lower-case include and exclude terms.

    Words are AND-ed; ``-word`` excludes; ``"exact phrase"`` keeps spaces (an unterminated quote
    runs to the end of the text). A lone ``-`` is ignored.
    """
    include: list[str] = []
    exclude: list[str] = []
    index, length = 0, len(text)
    while index < length:
        if text[index].isspace():
            index += 1
            continue
        negate = text[index] == "-"
        if negate:
            index += 1
        if index < length and text[index] == '"':
            end = text.find('"', index + 1)
            end = length if end == -1 else end
            term = text[index + 1 : end]
            index = end + 1
        else:
            end = index
            while end < length and not text[end].isspace():
                end += 1
            term = text[index:end]
            index = end
        term = term.strip().lower()
        if term:
            (exclude if negate else include).append(term)
    return include, exclude


def filter_rows(rows, text: str, statuses, category) -> list[Row]:
    """Rows matching the status set, type and search text.

    Errors and warnings ignore the status set (they have no toggle); the type and the search
    text, which the user sets explicitly, apply to every row.
    """
    include, exclude = parse_search(text)
    result = []
    for row in rows:
        if row.status in TOGGLE_STATUSES and row.status not in statuses:
            continue
        if category not in (None, "", ALL_TYPES) and row.category != category:
            continue
        hay = row.haystack
        if any(term not in hay for term in include) or any(term in hay for term in exclude):
            continue
        result.append(row)
    return result


_SORT_KEYS = {
    "Type": lambda r: r.category.lower(),
    "Object": lambda r: r.object_path.lower(),
    "Status": lambda r: r.status.lower(),
    "Reason": lambda r: r.reason.lower(),
}


def sort_rows(rows, column, descending: bool) -> list[Row]:
    """Stable sort by a column; ``column=None`` restores the default order.

    Ties keep the default order (status rank, then plan order) in both directions.
    """
    ordered = sorted(rows, key=lambda r: (_rank(r.status), r.index))
    if column is None:
        return ordered
    return sorted(ordered, key=_SORT_KEYS[column], reverse=descending)


def visible_rows(all_rows, filtered) -> list[Row]:
    """The filtered rows, or one info row when the filter hides every row."""
    if all_rows and not filtered:
        return [NO_MATCH]
    return list(filtered)


def count_label(shown: int, total: int) -> str:
    return f"Showing {shown} of {total}" if total else ""


def status_counts(rows) -> dict[str, int]:
    return {status: sum(r.status == status for r in rows) for status in TOGGLE_STATUSES}


def categories(rows) -> list[str]:
    return [ALL_TYPES] + sorted({r.category for r in rows}, key=str.lower)


def _count(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


def summary_line(summary: dict, warnings) -> str:
    """Only the non-zero counts, most important first."""
    parts = []
    for n, singular, plural in [
        (summary.get("Errors", 0), "error", "errors"),
        (summary.get("CONFLICT", 0), "conflict", "conflicts"),
        (summary.get("UNSUPPORTED", 0), "unsupported", "unsupported"),
        (len(warnings), "warning", "warnings"),
    ]:
        if n:
            parts.append(_count(n, singular, plural))
    listed = 0
    for key, singular, plural in ADDITION_KINDS:
        n = summary.get(key, 0)
        listed += n
        if n:
            parts.append(_count(n, singular, plural))
    other = summary.get("ADD", 0) - listed
    if other > 0:
        parts.append(_count(other, "other addition", "other additions"))
    if summary.get("EXISTS", 0):
        parts.append(f"{summary['EXISTS']} already present")
    return " · ".join(parts) if parts else "Nothing to add and nothing already present."


def counter_table(summary: dict, warnings) -> str:
    """Every counter, including zeros, one per line."""
    lines = [
        ("Errors", summary.get("Errors", 0)),
        ("Conflicts", summary.get("CONFLICT", 0)),
        ("Unsupported", summary.get("UNSUPPORTED", 0)),
        ("Warnings", len(warnings)),
        ("Additions (total)", summary.get("ADD", 0)),
    ]
    lines += [
        (f"  {plural[0].upper()}{plural[1:]}", summary.get(key, 0))
        for key, _, plural in ADDITION_KINDS
    ]
    lines.append(("Already present", summary.get("EXISTS", 0)))
    width = max(len(label) for label, _ in lines)
    return "\n".join(f"{label.ljust(width)}  {value}" for label, value in lines)
