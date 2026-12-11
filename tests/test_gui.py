import json
import os
import sys
import time
import tkinter as tk

import pytest
from conftest import component, comspec, element

import file_transaction
import gui
from arxml_parser import Dataset
from diff_engine import scan


@pytest.fixture(scope="module")
def tk_root():
    # Tk applications use one interpreter; avoid repeated Tcl teardown during the suite.
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        if sys.platform == "win32":
            raise
        pytest.skip(f"Tk display unavailable: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def app(monkeypatch, tk_root):
    messages = []
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *args: messages.append(args))
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda *args, **kwargs: messages.append(args))
    root = tk_root
    application = gui.Application(root)
    yield application, messages
    for callback in root.tk.call("after", "info"):
        root.after_cancel(callback)
    application.destroy()


def settle(app):
    deadline = time.monotonic() + 10
    while app.busy and time.monotonic() < deadline:
        app.root.update()
        time.sleep(0.01)
    assert not app.busy


def test_gui_scan_apply_and_stale_input(inputs, app, monkeypatch):
    existing = element("Old")
    master, source, output = inputs(master_elements=existing, source_elements=existing + element())
    application, messages = app
    target = master / "interfaces.arxml"
    os.utime(target, ns=(1_650_000_000_123_456_700, 1_650_000_000_123_456_700))
    before = (target.read_bytes(), target.stat().st_mtime_ns)
    assert str(application.apply_button["state"]) == "disabled"
    assert str(application.revert_button["state"]) == "disabled"
    for name, path in [("Master", master), ("Source", source)]:
        application.paths[name].set(str(path))
    application.scan_button.invoke()
    settle(application)
    assert application.plan.valid
    assert not messages
    assert str(application.apply_button["state"]) == "normal"
    (row,) = application.tree.get_children()
    assert application.tree.set(row, "Status") == "ADD"
    assert application.summary.get() == "1 data element · 1 already present"
    application.tree.selection_set(row)
    application.show_detail()
    assert "Dependencies:\n  /Pkg/Value" in application.detail.get("1.0", "end")
    assert not output.exists()
    application.apply_button.invoke()
    settle(application)
    assert "Output" not in application.paths
    assert scan(master, source).summary["ADD"] == 0
    assert str(application.apply_button["state"]) == "disabled"
    assert not (master.parent / ".arxml-patcher-backups").exists()
    assert str(application.revert_button["state"]) == "normal"
    assert str(application.report_button["state"]) == "normal"
    assert messages[-1][0] == "Master updated"
    assert "XSD validation was not run" in messages[-1][1]
    assert "Closing this app clears undo data" in messages[-1][1]
    assert not application.tree.get_children()
    assert application.status_toggles["ADD"]["text"] == "Add (0)"
    application.scan_button.invoke()
    settle(application)
    # Both items already exist and Already present is hidden by default: one info row remains.
    assert statuses(application) == ["INFO"]
    assert application.count.get() == "Showing 0 of 2"
    assert application.summary.get() == "2 already present"
    assert messages[-1] == (
        "No changes needed",
        "No issues were found by the scan checks.\n"
        "No supported S/R items need to be added to Master.\n\n"
        "Already present: 2 item(s).\n"
        "XSD validation was not run; it runs only when updating Master with a schema selected.",
    )
    assert str(application.apply_button["state"]) == "disabled"
    application.paths["Source"].set(str(source / "changed"))
    assert str(application.apply_button["state"]) == "disabled"
    assert str(application.revert_button["state"]) == "normal"
    application.paths["Master"].set(str(master.parent / "other"))
    assert str(application.revert_button["state"]) == "disabled"
    application.paths["Master"].set(str(master))
    assert str(application.revert_button["state"]) == "normal"
    application.revert_button.invoke()
    settle(application)
    assert (target.read_bytes(), target.stat().st_mtime_ns) == before
    assert str(application.revert_button["state"]) == "disabled"
    assert messages[-1][0] == "Undo complete"
    report = master.parent / "revert-report"
    monkeypatch.setattr(gui.filedialog, "askdirectory", lambda **kw: str(report))
    application.report_button.invoke()
    settle(application)
    data = json.loads((report / "patch_report.json").read_text(encoding="utf-8"))
    assert data["outcome"] == "reverted"
    assert not data["revert_available"]
    assert data["post_revert_validation"]["original_mtime"]


@pytest.mark.parametrize("addition", ["", element()])
def test_gui_blocks_invalid_preflight_and_can_save_report(inputs, app, monkeypatch, addition):
    master, source, output = inputs(
        source_elements=element("Blocked", dtype="/Pkg/Missing") + addition
    )
    application, messages = app
    application.paths["Master"].set(str(master))
    application.paths["Source"].set(str(source))
    application.start_scan()
    settle(application)
    assert not application.plan.valid
    assert not messages
    assert str(application.apply_button["state"]) == "disabled"
    rows = application.tree.get_children()
    expected = ["UNSUPPORTED", "ADD"] if addition else ["UNSUPPORTED"]
    assert [application.tree.set(row, "Status") for row in rows] == expected
    assert "Missing dependency in Master" in application.tree.set(rows[0], "Reason")
    report = output.parent / "report"
    monkeypatch.setattr(gui.filedialog, "askdirectory", lambda **kw: str(report))
    application.report_button.invoke()
    settle(application)
    assert (report / "patch_report.json").exists()
    assert not output.exists()


def test_gui_prevents_normal_close_during_write(app):
    application, _ = app
    application.busy = True
    application.close()
    assert application.root.winfo_exists()
    assert "wait" in application.status.get()
    application.busy = False


def test_gui_uuid_reassignment_preview_matches_apply(inputs, app):
    identifier = "11111111-1111-4111-8111-111111111111"
    old = element("Old").replace(
        "<VARIABLE-DATA-PROTOTYPE>", f'<VARIABLE-DATA-PROTOTYPE UUID="{identifier}">'
    )
    new = element().replace(
        "<VARIABLE-DATA-PROTOTYPE>", f'<VARIABLE-DATA-PROTOTYPE UUID="{identifier}">'
    )
    master, source, _ = inputs(master_elements=old, source_elements=old + new)
    application, _ = app
    application.paths["Master"].set(str(master))
    application.paths["Source"].set(str(source))
    application.scan_button.invoke()
    settle(application)
    assert application.plan.valid
    (change,) = application.plan.uuid_changes
    (row,) = application.tree.get_children()
    assert "reassigned 1 UUID(s)" in application.tree.set(row, "Reason")
    assert str(application.apply_button["state"]) == "normal"
    application.apply_button.invoke()
    settle(application)
    patched = Dataset.load(master)
    assert patched.objects["/Pkg/If/Old"].node.get("UUID") == identifier
    assert patched.objects["/Pkg/If/New"].node.get("UUID") == change.NewUUID


def test_gui_retains_partial_apply_for_recovery(inputs, app, monkeypatch):
    master, source, _ = inputs(
        source_elements=element(),
        master_component=component(),
        source_component=component(rcom=comspec()),
    )
    before = Dataset.load(master).manifest()
    application, messages = app
    application.paths["Master"].set(str(master))
    application.paths["Source"].set(str(source))
    application.scan_button.invoke()
    settle(application)
    replace = file_transaction.replace_file
    writes = 0

    def fail(path, data):
        nonlocal writes
        writes += 1
        if writes >= 2:
            raise OSError("File locked")
        replace(path, data)

    monkeypatch.setattr(file_transaction, "replace_file", fail)
    application.apply_button.invoke()
    settle(application)
    assert application.undo_result.state == "recovery_required"
    assert str(application.revert_button["state"]) == "normal"
    assert str(application.apply_button["state"]) == "disabled"
    assert messages[-1][0] == "Master update failed"
    assert "Some Master files may still be changed" in messages[-1][1]
    assert "Keep this app open" in messages[-1][1]
    application.close()
    assert "Recovery is incomplete" in application.status.get()
    monkeypatch.setattr(file_transaction, "replace_file", replace)
    application.revert_button.invoke()
    settle(application)
    assert Dataset.load(master).manifest() == before
    assert messages[-1][0] == "Undo complete"


def test_gui_architecture_preview_and_undo(tmp_path, app):
    from conftest import DATATYPE, interface
    from test_architecture import datasets

    from architecture import ADDITIONS_FILE
    from patch_engine import apply_patch, revert_patch

    master, source = datasets(
        tmp_path,
        component(ports=False),
        DATATYPE + interface(element()) + component(),
        split=True,
    )
    application, _ = app
    application.paths["Master"].set(str(master))
    application.paths["Source"].set(str(source))
    application.plan = scan(master, source)
    application.display_plan()
    rows = [application.tree.item(r, "values") for r in application.tree.get_children()]
    assert {r[0] for r in rows} >= {"Interface", "Port", "DataType", "Connectivity"}
    assert any(r[2] == "WARNING" for r in rows)
    result = apply_patch(application.plan)
    application.undo_result = result
    application._buttons()
    assert str(application.revert_button["state"]) == "normal"
    revert_patch(result)
    assert not (master / ADDITIONS_FILE).exists()


def scanned(application, master, source):
    application.paths["Master"].set(str(master))
    application.paths["Source"].set(str(source))
    application.scan_button.invoke()
    settle(application)


def statuses(application):
    return [application.tree.set(row, "Status") for row in application.tree.get_children()]


def test_gui_filter_bar_toggles_search_and_counts(inputs, app):
    existing = element("Old")
    master, source, _ = inputs(
        master_elements=existing, source_elements=existing + element() + element("Other")
    )
    application, _ = app
    scanned(application, master, source)
    toggles = application.status_toggles
    assert toggles["ADD"]["text"] == "Add (2)"
    assert toggles["EXISTS"]["text"] == "Already present (1)"
    assert toggles["CONFLICT"]["text"] == "Conflict (0)"
    assert statuses(application) == ["ADD", "ADD"]
    assert application.count.get() == "Showing 2 of 3"
    toggles["ADD"].invoke()
    assert statuses(application) == ["INFO"]
    assert "No items match" in application.tree.set(application.tree.get_children()[0], "Reason")
    assert application.count.get() == "Showing 0 of 3"
    toggles["EXISTS"].invoke()
    assert statuses(application) == ["EXISTS"]
    toggles["ADD"].invoke()
    assert statuses(application) == ["ADD", "ADD", "EXISTS"]
    application.search.set("other")
    assert len(application.tree.get_children()) == 3  # debounced
    application.apply_filters()
    (row,) = application.tree.get_children()
    assert application.tree.set(row, "Object").endswith("/If/Other")
    assert application.count.get() == "Showing 1 of 3"
    assert application.search_entry.bind("<Escape>")
    application.clear_search()
    assert application.search.get() == ""
    assert len(application.tree.get_children()) == 3
    assert "DataElement" in application.type_combo["values"]
    application.type_var.set("DataElement")
    application.apply_filters()
    assert statuses(application) == ["ADD", "ADD", "EXISTS"]
    application.type_var.set("Input")
    application.apply_filters()
    assert statuses(application) == ["INFO"]
    application.paths["Source"].set(str(source / "x"))
    assert not application.tree.get_children()
    assert toggles["ADD"]["text"] == "Add (0)"
    assert application.count.get() == ""
    assert application.type_var.get() == "All types"
    scanned(application, master, source)
    # A new scan restores the default filters so blockers are never hidden by a stale filter.
    assert statuses(application) == ["ADD", "ADD"]
    assert application.search.get() == ""


def test_gui_errors_listed_first_and_never_toggled(inputs, app):
    master, source, _ = inputs(source_elements=element("Blocked", dtype="/Pkg/Missing") + element())
    application, _ = app
    scanned(application, master, source)
    application.plan.errors.append("Synthetic input error")
    application.display_plan()
    assert statuses(application) == ["ERROR", "UNSUPPORTED", "ADD"]
    for status in ["CONFLICT", "UNSUPPORTED", "ADD"]:
        application.status_toggles[status].invoke()
    assert statuses(application) == ["ERROR"]


def test_gui_sortable_headings_and_short_object_path(inputs, app):
    existing = element("Old")
    master, source, _ = inputs(
        master_elements=existing, source_elements=existing + element("Zeta") + element("Alpha")
    )
    application, _ = app
    scanned(application, master, source)
    application.status_toggles["EXISTS"].invoke()
    tree = application.tree

    def objects():
        return [tree.set(row, "Object") for row in tree.get_children()]

    default = objects()
    assert default == ["…/If/Zeta", "…/If/Alpha", "…/If/Old"]
    tree.tk.call(tree.heading("Object", "command"))
    assert objects() == ["…/If/Alpha", "…/If/Old", "…/If/Zeta"]
    assert tree.heading("Object", "text") == "Object ▲"
    tree.tk.call(tree.heading("Object", "command"))
    assert objects() == ["…/If/Zeta", "…/If/Old", "…/If/Alpha"]
    assert tree.heading("Object", "text") == "Object ▼"
    tree.tk.call(tree.heading("Status", "command"))
    assert tree.heading("Object", "text") == "Object"
    assert tree.heading("Status", "text") == "Status ▲"
    application.sort_by("Status")
    application.sort_by("Status")
    assert objects() == default
    assert tree.heading("Status", "text") == "Status"
    first = tree.get_children()[0]
    tree.selection_set(first)
    application.show_detail()
    assert application.detail.get("1.0", "end").startswith("/Pkg/If/Zeta\n")
    assert int(tree.column("Type", "width")) == 110
    assert int(tree.column("Status", "width")) == 110
    assert all(int(tree.column(c, "minwidth")) > 0 for c in ["Object", "Reason"])
    total = sum(int(tree.column(c, "width")) for c in ["Type", "Object", "Status", "Reason"])
    assert total <= 1060  # fits the default 1150 px window without a horizontal scrollbar


def test_gui_summary_detail_copy_and_help(inputs, app):
    existing = element("Old")
    master, source, _ = inputs(master_elements=existing, source_elements=existing + element())
    application, messages = app
    assert isinstance(application.paned, gui.ttk.PanedWindow)
    scanned(application, master, source)
    assert application.summary.get() == "1 data element · 1 already present"
    detail = application.detail.get("1.0", "end")
    assert "XSD" not in detail
    assert "Already present" in detail and "Connectors" in detail and "Errors" in detail
    (row,) = application.tree.get_children()
    application.tree.selection_set(row)
    application.show_detail()
    detail = application.detail.get("1.0", "end-1c")
    assert detail.startswith("/Pkg/If/New\n")
    application.copy_button.invoke()
    assert application.root.clipboard_get() == detail
    assert application.tree.bind("<Control-c>")
    application.tree.selection_remove(row)
    application.show_detail()
    assert "Already present" in application.detail.get("1.0", "end")
    application.help_button.invoke()
    title, text = messages[-1][:2]
    assert title == "About AUTOSAR S/R Incremental Patcher"
    assert "XSD" in text and "Undo" in text and "-word" in text


def test_gui_horizontal_scrollbar_only_when_needed(app):
    application, _ = app
    application._set_horizontal("0.0", "1.0")
    assert not application.horizontal.grid_info()
    application._set_horizontal("0.0", "0.5")
    assert application.horizontal.grid_info()


def test_gui_failed_scan_clears_previous_rows(inputs, app, monkeypatch):
    master, source, _ = inputs(source_elements=element())
    application, messages = app
    scanned(application, master, source)
    assert statuses(application) == ["ADD"]

    def fail(*_args):
        raise OSError("File changed during scan")

    monkeypatch.setattr(gui, "scan", fail)
    application.scan_button.invoke()
    settle(application)
    assert messages[-1][0] == "Could not preview changes"
    assert not application.tree.get_children()
    assert application.count.get() == ""
    assert application.status_toggles["ADD"]["text"] == "Add (0)"
    assert "1 data element" not in application.summary.get()
    assert "File changed during scan" in application.detail.get("1.0", "end")
