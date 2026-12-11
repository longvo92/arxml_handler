"""Small Tk desktop interface; XML work runs off the UI thread."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
import traceback
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from diff_engine import Plan, scan
from file_transaction import PatchResult, TransactionError
from gui_model import (
    ALL_TYPES,
    COLUMNS,
    DEFAULT_STATUSES,
    STATUS_LABELS,
    TOGGLE_STATUSES,
    Row,
    categories,
    count_label,
    counter_table,
    filter_rows,
    rows_for,
    sort_rows,
    status_counts,
    summary_line,
    visible_rows,
)
from patch_engine import apply_patch, revert_patch, save_report

HELP_TEXT = (
    "Add missing S/R items from Source to Master. Source files are never changed.\n\n"
    "Preview Changes compares the folders. Update Master writes the proposed additions "
    "after the built-in ARXML structure and reference checks.\n\n"
    "Undo is available for the latest update only, while this app stays open.\n\n"
    "XSD is an optional AUTOSAR schema file for checking XML structure. It is checked during "
    "Update Master. Without it, only the built-in checks run.\n\n"
    "Results: errors and warnings are always listed. Use the status boxes to show or hide "
    "conflicts, unsupported items, additions and items already present. Search matches every "
    'word; -word excludes a word and "exact phrase" keeps spaces. Ctrl+F focuses the search, '
    "Esc clears it. Click a column heading to sort; click it again to reverse, a third time "
    "for the default order."
)


class Application(ttk.Frame):
    def __init__(self, root: tk.Tk):
        super().__init__(root, padding=16)
        self.root = root
        self.plan: Plan | None = None
        self.undo_result: PatchResult | None = None
        self.report_target: Plan | PatchResult | None = None
        self.last_error = ""
        self.busy = False
        self.messages: queue.Queue = queue.Queue()
        self.paths = {name: tk.StringVar() for name in ["Master", "Source", "XSD"]}
        self.controls = []
        self.rows: dict[str, Row] = {}
        self.all_rows: list[Row] = []
        self._filter_job = None
        self.sort_column: str | None = None
        self.sort_descending = False
        self.pack(fill="both", expand=True)
        root.title("AUTOSAR S/R Incremental Patcher")
        root.geometry("1150x760")
        root.minsize(850, 600)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(8, weight=1)
        header = ttk.Frame(self)
        header.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        ttk.Label(
            header, text="AUTOSAR S/R Incremental Patcher", font=("Segoe UI", 17, "bold")
        ).pack(side="left")
        self.help_button = ttk.Button(header, text="?", width=3, command=self.show_help)
        self.help_button.pack(side="left", padx=(10, 0))
        ttk.Label(
            self,
            text="Add missing S/R items from Source to Master. Source files are never changed.",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 10))
        for row, name in enumerate(self.paths, start=2):
            label = {
                "Master": "Master folder (to update)",
                "Source": "Source folder (generated ARXML)",
                "XSD": "Validation schema (.xsd, optional)",
            }[name]
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            entry = ttk.Entry(self, textvariable=self.paths[name])
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            button = ttk.Button(self, text="Browse…", command=lambda n=name: self.browse(n))
            button.grid(row=row, column=2, padx=(8, 0), pady=4)
            self.controls.extend([entry, button])
        actions = ttk.Frame(self)
        actions.grid(row=5, column=0, columnspan=3, sticky="ew", pady=12)
        self.scan_button = ttk.Button(actions, text="Preview Changes", command=self.start_scan)
        self.apply_button = ttk.Button(actions, text="Update Master", command=self.start_apply)
        self.revert_button = ttk.Button(actions, text="Undo Last Update", command=self.start_revert)
        self.report_button = ttk.Button(actions, text="Save Report…", command=self.start_report)
        for button in [self.scan_button, self.apply_button, self.revert_button, self.report_button]:
            button.pack(side="left", padx=(0, 8))
        self.progress = ttk.Progressbar(actions, mode="indeterminate", length=180)
        self.progress.pack(side="right")
        self.summary = tk.StringVar(
            value="Select Master and Source folders, then click Preview Changes."
        )
        ttk.Label(self, textvariable=self.summary, wraplength=1050).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(0, 6)
        )
        self._filter_bar(row=7)
        self.paned = ttk.PanedWindow(self, orient="vertical")
        self.paned.grid(row=8, column=0, columnspan=3, sticky="nsew")
        table = ttk.Frame(self.paned)
        self.paned.add(table, weight=4)
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(
            table,
            columns=COLUMNS,
            show="headings",
            selectmode="browse",
        )
        # Widths fit the default window; Object and Reason stretch and shrink to their minimum.
        for name, width, minimum in [
            ("Type", 110, 80),
            ("Object", 360, 160),
            ("Status", 110, 80),
            ("Reason", 450, 200),
        ]:
            self.tree.heading(name, text=name, command=lambda n=name: self.sort_by(n))
            self.tree.column(
                name, width=width, minwidth=minimum, stretch=name in {"Object", "Reason"}
            )
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.horizontal = horizontal
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=self._set_horizontal)
        for status, color in [
            ("ADD", "#15633d"),
            ("CONFLICT", "#b42318"),
            ("UNSUPPORTED", "#8f4b00"),
            ("ERROR", "#b42318"),
            ("EXISTS", "#5f6b7a"),
            ("INFO", "#5f6b7a"),
        ]:
            self.tree.tag_configure(status, foreground=color)
        self.tree.bind("<<TreeviewSelect>>", self.show_detail)
        self.tree.bind("<Control-c>", self.copy_detail)
        details = ttk.Frame(self.paned)
        self.paned.add(details, weight=1)
        details.columnconfigure(0, weight=1)
        details.rowconfigure(0, weight=1)
        self.detail = tk.Text(
            details, height=8, wrap="word", state="disabled", font=("Consolas", 10)
        )
        self.detail.grid(row=0, column=0, sticky="nsew", pady=(6, 0))
        detail_scroll = ttk.Scrollbar(details, orient="vertical", command=self.detail.yview)
        detail_scroll.grid(row=0, column=1, sticky="ns", pady=(6, 0))
        self.detail.configure(yscrollcommand=detail_scroll.set)
        self.copy_button = ttk.Button(details, text="Copy", command=self.copy_detail)
        self.copy_button.grid(row=0, column=2, sticky="n", padx=(8, 0), pady=(6, 0))
        self.status = tk.StringVar(value="Ready — supported ARXML version: AUTOSAR_00047")
        ttk.Label(self, textvariable=self.status, wraplength=1050).grid(
            row=9, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )
        for name in ["Master", "Source"]:
            self.paths[name].trace_add("write", self.invalidate)
        self._buttons()
        self.root.after(100, self.poll)
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _filter_bar(self, row):
        bar = ttk.Frame(self)
        bar.grid(row=row, column=0, columnspan=3, sticky="ew", pady=(0, 6))
        bar.columnconfigure(1, weight=1)
        ttk.Label(bar, text="Search").grid(row=0, column=0, padx=(0, 6))
        self.search = tk.StringVar()
        self.search_entry = ttk.Entry(bar, textvariable=self.search, width=28)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        self.search_entry.bind("<Escape>", lambda _e: self.clear_search())
        self.search.trace_add("write", self.schedule_filter)
        self.root.bind("<Control-f>", self.focus_search)
        ttk.Label(
            bar,
            text="Search type, object, reason…",
            foreground="#5f6b7a",
        ).grid(row=1, column=1, sticky="w")
        self.toggle_frame = toggles = ttk.Frame(bar)
        toggles.grid(row=0, column=2, padx=(12, 0))
        self.status_vars = {
            status: tk.BooleanVar(value=status in DEFAULT_STATUSES) for status in TOGGLE_STATUSES
        }
        self.status_toggles = {}
        for status in TOGGLE_STATUSES:
            toggle = ttk.Checkbutton(
                toggles, variable=self.status_vars[status], command=self.apply_filters
            )
            toggle.pack(side="left", padx=(0, 8))
            self.status_toggles[status] = toggle
        self.type_var = tk.StringVar(value=ALL_TYPES)
        self.type_combo = ttk.Combobox(
            bar, textvariable=self.type_var, state="readonly", width=16, values=[ALL_TYPES]
        )
        self.type_combo.grid(row=0, column=3, padx=(4, 12))
        self.type_combo.bind("<<ComboboxSelected>>", lambda _e: self.apply_filters())
        self.count = tk.StringVar()
        ttk.Label(bar, textvariable=self.count, foreground="#5f6b7a").grid(row=0, column=4)
        self._update_counts()
        bar.bind("<Configure>", self._wrap_filter_bar)

    def _wrap_filter_bar(self, event):
        """Move the status boxes to their own line when the window is too narrow for one row."""
        others = sum(
            child.winfo_reqwidth()
            for child in event.widget.grid_slaves(row=0)
            if child not in (self.search_entry, self.toggle_frame)
        )
        wrap = event.widget.winfo_width() < others + self.toggle_frame.winfo_reqwidth() + 300
        if wrap:
            self.toggle_frame.grid(row=2, column=0, columnspan=5, sticky="w", padx=0, pady=(4, 0))
        else:
            self.toggle_frame.grid(row=0, column=2, columnspan=1, padx=(12, 0), pady=0)

    def _set_horizontal(self, first, last):
        # Show the horizontal scrollbar only when the columns do not fit.
        self.horizontal.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.horizontal.grid_remove()
        else:
            self.horizontal.grid()

    def _update_counts(self):
        counts = status_counts(self.all_rows)
        for status, toggle in self.status_toggles.items():
            toggle.configure(text=f"{STATUS_LABELS[status]} ({counts[status]})")

    def focus_search(self, _event=None):
        self.search_entry.focus_set()
        self.search_entry.select_range(0, "end")
        return "break"

    def clear_search(self):
        self.search.set("")
        self.apply_filters()
        return "break"

    def schedule_filter(self, *_):
        if self._filter_job is not None:
            self.after_cancel(self._filter_job)
        self._filter_job = self.after(150, self.apply_filters)

    def reset_filters(self):
        for status, var in self.status_vars.items():
            var.set(status in DEFAULT_STATUSES)
        self.type_var.set(ALL_TYPES)
        self.search.set("")

    def set_rows(self, rows):
        """Replace the table content; an empty list clears it and its counts."""
        self.all_rows = list(rows)
        self._update_counts()
        types = categories(self.all_rows)
        self.type_combo.configure(values=types)
        if self.type_var.get() not in types:
            self.type_var.set(ALL_TYPES)
        self.apply_filters()

    def apply_filters(self):
        if self._filter_job is not None:
            self.after_cancel(self._filter_job)
            self._filter_job = None
        statuses = {s for s, var in self.status_vars.items() if var.get()}
        filtered = filter_rows(self.all_rows, self.search.get(), statuses, self.type_var.get())
        filtered = sort_rows(filtered, self.sort_column, self.sort_descending)
        self.tree.delete(*self.tree.get_children())
        self.rows.clear()
        for row in visible_rows(self.all_rows, filtered):
            self.rows[self.tree.insert("", "end", values=row.values, tags=(row.status,))] = row
        self.count.set(count_label(len(filtered), len(self.all_rows)))

    def sort_by(self, column):
        """Cycle a heading: ascending, descending, then back to the default order."""
        if column != self.sort_column:
            self.sort_column, self.sort_descending = column, False
        elif not self.sort_descending:
            self.sort_descending = True
        else:
            self.sort_column, self.sort_descending = None, False
        for name in COLUMNS:
            arrow = ""
            if name == self.sort_column:
                arrow = " ▼" if self.sort_descending else " ▲"
            self.tree.heading(name, text=name + arrow)
        self.apply_filters()

    def close(self):
        if self.busy:
            self.status.set("Please wait for the current operation to finish before closing.")
        elif self.undo_result and self.undo_result.state == "recovery_required":
            self.status.set(
                "Recovery is incomplete. Keep this app open and use "
                "Undo Last Update to restore Master."
            )
        else:
            self.root.destroy()

    def _buttons(self):
        self.scan_button.configure(state="disabled" if self.busy else "normal")
        ready = self.plan is not None and self.plan.valid and bool(self.plan.operations)
        recovery = self.undo_result is not None and self.undo_result.state == "recovery_required"
        ready = ready and not recovery
        self.apply_button.configure(state="normal" if ready and not self.busy else "disabled")
        can_revert = (
            self.undo_result is not None
            and self.undo_result.can_revert
            and self.selected_master_matches_undo()
        )
        self.revert_button.configure(state="normal" if can_revert and not self.busy else "disabled")
        self.report_button.configure(
            state="normal" if self.report_target and not self.busy else "disabled"
        )
        for control in self.controls:
            control.configure(state="disabled" if self.busy else "normal")

    def selected_master_matches_undo(self):
        try:
            return (
                self.undo_result is not None
                and Path(self.paths["Master"].get()).expanduser().resolve()
                == self.undo_result.master_folder
            )
        except (OSError, ValueError, RuntimeError):
            return False

    def invalidate(self, *_):
        self.plan = None
        self.report_target = None
        self.last_error = ""
        self.set_rows([])
        self.summary.set("Preview Changes to compare the selected folders.")
        self.set_detail("")
        self.status.set("Folders changed — click Preview Changes to refresh the results.")
        self._buttons()

    def browse(self, name):
        selected = (
            filedialog.askopenfilename(title="Select AUTOSAR XSD", filetypes=[("XSD", "*.xsd")])
            if name == "XSD"
            else filedialog.askdirectory(title=f"Select {name} folder", mustexist=True)
        )
        if selected:
            self.paths[name].set(selected)

    def run_worker(self, action, work):
        self.busy = True
        self._buttons()
        self.progress.start(12)
        self.status.set(
            {
                "scan": "Comparing Master and Source…",
                "apply": "Validating changes and updating Master…",
                "revert": "Restoring Master files and their original Date modified…",
                "report": "Saving report…",
            }[action]
        )

        def worker():
            try:
                self.messages.put((action, work(), None))
            except TransactionError as exc:
                self.messages.put((action, exc.result, traceback.format_exc()))
            except Exception:
                self.messages.put((action, None, traceback.format_exc()))

        threading.Thread(target=worker, daemon=False).start()

    def start_scan(self):
        master, source = (self.paths[n].get().strip() for n in ["Master", "Source"])
        if not master or not source:
            messagebox.showerror(
                "Folders required",
                "Select the Master folder to update and the Source folder "
                "containing generated ARXML.",
            )
            return
        self.plan = None
        self.report_target = None
        self.last_error = ""
        self.run_worker("scan", lambda: scan(master, source))

    def start_apply(self):
        plan = self.plan
        if self.busy or not plan or not plan.valid or not plan.operations:
            return
        if self.undo_result and self.undo_result.state == "recovery_required":
            return
        xsd = self.paths["XSD"].get().strip() or None
        self.run_worker("apply", lambda: apply_patch(plan, xsd))

    def start_revert(self):
        result = self.undo_result
        if not result or not result.can_revert or self.busy:
            return
        if not self.selected_master_matches_undo():
            return
        self.report_target = result
        self.run_worker("revert", lambda: revert_patch(result))

    def start_report(self):
        if self.report_target is None or self.busy:
            return
        folder = filedialog.askdirectory(
            title="Select a new or empty report folder", mustexist=False
        )
        if folder:
            plan, error = self.report_target, self.last_error
            self.run_worker(
                "report", lambda: save_report(plan, folder, "failed" if error else "scanned", error)
            )

    def poll(self):
        try:
            action, result, error = self.messages.get_nowait()
        except queue.Empty:
            self.root.after(100, self.poll)
            return
        self.busy = False
        self.progress.stop()
        if error:
            if isinstance(result, PatchResult):
                self.report_target = result
                if result.can_revert:
                    self.undo_result = result
            if action in {"apply", "revert"}:
                self.plan = None
            if action in {"scan", "apply", "revert"}:
                # The previous plan's rows and counts no longer describe Master.
                self.set_rows([])
                self.summary.set("Preview Changes to compare the selected folders.")
            self.last_error = error
            title = {
                "scan": "Could not preview changes",
                "apply": "Master update failed",
                "revert": "Could not undo the update",
                "report": "Could not save the report",
            }[action]
            guidance = "See the details below for the full error."
            if isinstance(result, PatchResult) and result.state == "recovery_required":
                guidance = (
                    "Some Master files may still be changed. Keep this app open. "
                    "Resolve the error, then click Undo Last Update to restore the original files."
                )
            elif action == "revert":
                guidance = "Resolve the error, then try Undo Last Update again. Keep this app open."
            self.status.set(f"{title}. {guidance}")
            self.set_detail(error)
            messagebox.showerror(title, f"{error.strip().splitlines()[-1]}\n\n{guidance}")
        elif action == "scan":
            self.plan = result
            self.report_target = result
            self.display_plan()
            if result.valid and not result.operations:
                messagebox.showinfo(
                    "No changes needed",
                    "No issues were found by the scan checks.\n"
                    "No supported S/R items need to be added to Master.\n\n"
                    f"Already present: {result.summary['EXISTS']} item(s).\n"
                    "XSD validation was not run; it runs only when updating Master "
                    "with a schema selected.",
                    parent=self.root,
                )
        elif action == "apply":
            self.plan = None
            self.set_rows([])
            self.last_error = ""
            self.undo_result = result
            self.report_target = result
            self.status.set(
                f"Master updated: {result.master_folder}. Preview Changes to compare again."
            )
            self.summary.set(f"Updated {len(result.changed_files)} Master file(s).")
            self.set_detail(
                f"Master: {result.master_folder}\n"
                "ARXML structure and reference checks passed.\n"
                f"{self.validation_summary(result)}\n"
                "Undo Last Update is available while this app stays open."
            )
            messagebox.showinfo(
                "Master updated",
                f"Updated {len(result.changed_files)} Master file(s).\n"
                f"{self.validation_summary(result)}\n\n"
                "Undo Last Update restores the previous contents and Date modified.\n"
                "Only the latest update can be undone. Closing this app clears undo data.",
            )
        elif action == "revert":
            self.plan = None
            self.last_error = ""
            self.report_target = result
            self.set_rows([])
            self.summary.set(f"Restored {len(result.changed_files)} Master file(s).")
            self.status.set("Undo complete. Click Preview Changes to compare again.")
            self.set_detail(
                f"Master: {result.master_folder}\n"
                "Original file contents and Date modified restored."
            )
            messagebox.showinfo(
                "Undo complete", "Master files and their original Date modified have been restored."
            )
        else:
            self.status.set(f"Reports saved: {result}")
        self._buttons()
        self.root.after(100, self.poll)

    @staticmethod
    def validation_summary(result):
        return (
            "XSD validation passed."
            if result.report.get("xsd_validated")
            else "XSD validation was not run (no schema selected)."
        )

    def display_plan(self):
        self.reset_filters()
        self.set_rows(rows_for(self.plan))
        self.summary.set(summary_line(self.plan.summary, self.plan.warnings))
        self.status.set(
            "Checks passed — review the proposed additions, then click Update Master."
            if self.plan.valid and self.plan.operations
            else "No supported additions needed. Master has not been changed."
            if self.plan.valid
            else "Update unavailable — review the errors, conflicts or unsupported items above."
        )
        self.show_detail()

    def set_detail(self, text):
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        self.detail.insert("1.0", text)
        self.detail.configure(state="disabled")

    def plan_detail(self):
        return "Select an item to see its full path, files and dependencies.\n\n" + counter_table(
            self.plan.summary, self.plan.warnings
        )

    def show_detail(self, _event=None):
        selected = self.tree.selection()
        if selected:
            row = self.rows.get(selected[0])
            self.set_detail(row.detail if row else "")
        elif self.plan is not None:
            # Without a plan the pane keeps apply, revert or error details.
            self.set_detail(self.plan_detail())

    def copy_detail(self, _event=None):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.detail.get("1.0", "end-1c"))
        return "break"

    def show_help(self):
        messagebox.showinfo("About AUTOSAR S/R Incremental Patcher", HELP_TEXT, parent=self.root)


def launch():
    root = tk.Tk()
    try:
        ttk.Style(root).theme_use("vista")
    except tk.TclError:
        pass
    Application(root)
    root.mainloop()
