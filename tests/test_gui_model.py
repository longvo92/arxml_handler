from types import SimpleNamespace

import pytest

import gui_model
from diff_engine import Record
from gui_model import (
    ALL_TYPES,
    DEFAULT_STATUSES,
    NO_MATCH,
    Row,
    count_label,
    counter_table,
    filter_rows,
    parse_search,
    rows_for,
    short_path,
    sort_rows,
    summary_line,
    visible_rows,
)


def record(category, path, action, reason="", deps=()):
    return Record(category, path, action, "src.arxml", "dst.arxml", reason, list(deps))


@pytest.fixture
def plan():
    return SimpleNamespace(
        records=[
            record("DataElement", "/Pkg/If/A", "ADD", "missing", ["/Pkg/Value"]),
            record("DataType", "/Pkg/Value", "EXISTS", "equivalent"),
            record("Port", "/Pkg/Swc/RPort", "CONFLICT", "different interface"),
            record("ComSpec", "/Pkg/Swc/RPort/B", "UNSUPPORTED", "missing dependency"),
            record("DataElement", "/Pkg/If/C", "ADD", "missing"),
        ],
        errors=["Duplicate path /Pkg/X"],
        warnings=["Unconnected port /Pkg/Swc/PPort"],
    )


def test_model_has_no_tk_import():
    with open(gui_model.__file__, encoding="utf-8") as handle:
        assert "tkinter" not in handle.read()


def test_rows_include_exists_and_put_errors_first(plan):
    rows = rows_for(plan)
    assert [r.status for r in rows] == [
        "ERROR",
        "CONFLICT",
        "UNSUPPORTED",
        "WARNING",
        "ADD",
        "ADD",
        "EXISTS",
    ]
    assert [r.object_path for r in rows if r.status == "ADD"] == ["/Pkg/If/A", "/Pkg/If/C"]
    assert rows[0].category == "Input"
    assert rows[3].category == "Connectivity"
    add = rows[4]
    assert add.detail == (
        "/Pkg/If/A\nmissing\nSource: src.arxml\nTarget: dst.arxml\nDependencies:\n  /Pkg/Value"
    )
    assert rows[0].detail == "Duplicate path /Pkg/X"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("", ([], [])),
        ("   \t ", ([], [])),
        ("Port  Swc", (["port", "swc"], [])),
        ("port -conflict", (["port"], ["conflict"])),
        ('"different interface" -', (["different interface"], [])),
        ('-"equivalent item" Pkg', (["pkg"], ["equivalent item"])),
        ('"unterminated phrase', (["unterminated phrase"], [])),
    ],
)
def test_parse_search(text, expected):
    assert parse_search(text) == expected


def test_filter_by_status_category_and_search(plan):
    rows = rows_for(plan)
    default = filter_rows(rows, "", DEFAULT_STATUSES, ALL_TYPES)
    assert "EXISTS" not in {r.status for r in default}
    assert {"ERROR", "WARNING", "CONFLICT", "UNSUPPORTED", "ADD"} == {r.status for r in default}
    only_exists = filter_rows(rows, "", {"EXISTS"}, None)
    assert [r.status for r in only_exists] == ["ERROR", "WARNING", "EXISTS"]
    assert [r.status for r in filter_rows(rows, "", set(), ALL_TYPES)] == ["ERROR", "WARNING"]
    by_type = filter_rows(rows, "", DEFAULT_STATUSES | {"EXISTS"}, "DataElement")
    assert [r.object_path for r in by_type] == ["/Pkg/If/A", "/Pkg/If/C"]
    assert [r.object_path for r in filter_rows(rows, "/if/ -/c", DEFAULT_STATUSES, None)] == [
        "/Pkg/If/A"
    ]
    assert [
        r.status for r in filter_rows(rows, '"different interface"', DEFAULT_STATUSES, None)
    ] == ["CONFLICT"]
    assert [r.status for r in filter_rows(rows, "DST.ARXML exists", {"EXISTS"}, None)] == ["EXISTS"]


def test_sort_is_stable_and_resets(plan):
    rows = rows_for(plan)
    by_type = sort_rows(rows, "Type", False)
    assert [r.category for r in by_type] == sorted(r.category for r in rows)
    elements = [r.object_path for r in by_type if r.category == "DataElement"]
    assert elements == ["/Pkg/If/A", "/Pkg/If/C"]
    desc = sort_rows(rows, "Type", True)
    assert [r.category for r in desc] == sorted((r.category for r in rows), reverse=True)
    assert [r.object_path for r in desc if r.category == "DataElement"] == elements
    assert sort_rows(list(reversed(rows)), None, False) == rows
    assert sort_rows(rows, "Status", False)[0].status == "ADD"


def test_summary_line_lists_non_zero_counts_in_fixed_order():
    summary = dict.fromkeys(
        [
            "ADD",
            "EXISTS",
            "CONFLICT",
            "UNSUPPORTED",
            "DataElement",
            "ComSpec",
            "RunnableAccess",
            "DataType",
            "Dependency",
            "DataTypeMapping",
            "Interface",
            "Port",
            "Connector",
            "Package",
            "Errors",
        ],
        0,
    )
    summary.update(ADD=18, EXISTS=120, CONFLICT=2, DataType=14, Port=3, Interface=1)
    assert summary_line(summary, []) == (
        "2 conflicts · 14 new types · 1 interface · 3 ports · 120 already present"
    )
    summary.update(Errors=1, UNSUPPORTED=1)
    assert summary_line(summary, ["w"]) == (
        "1 error · 2 conflicts · 1 unsupported · 1 warning · 14 new types · 1 interface"
        " · 3 ports · 120 already present"
    )
    zero = dict.fromkeys(summary, 0)
    assert summary_line(zero, []) == "Nothing to add and nothing already present."
    zero.update(ADD=2, Port=1)
    assert summary_line(zero, []) == "1 port · 1 other addition"
    table = counter_table(summary, ["w"])
    assert "Errors" in table and "Already present" in table and "Connectors" in table
    assert "0" in table


def test_no_match_row_and_count_label(plan):
    rows = rows_for(plan)
    assert visible_rows(rows, []) == [NO_MATCH]
    assert visible_rows([], []) == []
    assert visible_rows(rows, rows[:2]) == rows[:2]
    assert NO_MATCH.status == "INFO"
    assert count_label(0, 7) == "Showing 0 of 7"
    assert count_label(0, 0) == ""


def test_short_path():
    assert short_path("/Pkg/If/New") == "…/If/New"
    assert short_path("/Pkg/Value") == "/Pkg/Value"
    assert short_path("") == ""
    assert Row("T", "/A/B/C/D", "ADD", "").display_object == "…/C/D"


def test_search_ignores_folder_part_of_file_paths():
    row = Row(
        "Port", "/Pkg/Swc/P", "ADD", "r", r"C:\Workspace\old\src.arxml", "/home/old/dst.arxml"
    )
    rows = [row, Row("Input", "", "ERROR", "boom", message=True)]
    assert filter_rows(rows, "workspace", DEFAULT_STATUSES, None) == []
    assert filter_rows(rows, "-old", DEFAULT_STATUSES, None) == rows
    assert filter_rows(rows, "src.arxml", DEFAULT_STATUSES, None) == [row]
    assert filter_rows(rows, "dst.arxml", DEFAULT_STATUSES, None) == [row]
