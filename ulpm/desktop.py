"""Native, English-only Qt interface for the ULPM power-saving switches.

Inspection is read-only. Writes require a clear confirmation for every action.
Groups with no safely adjustable binary controls are not displayed.
"""
from __future__ import annotations

import sys
import json
from pathlib import Path

from .controls import (GROUPS, Control, apply_changes, categorize,
                       discover_controls, visible_groups, physical_device_bundles)
from .inventory import collect_inventory
from .power_profiles import profile_label
from .native_persistence import read_saved, legacy_present
from .native_migration import migrate_old_preferences
from . import __version__
from .explanations import CATEGORY_SUMMARIES, explanation, change_effect

try:
    from PySide6.QtCore import Qt, QThread, QTimer, Signal
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import (
        QApplication, QDialog, QDialogButtonBox, QFrame, QHBoxLayout,
        QFileDialog, QLabel, QMainWindow, QMessageBox, QPlainTextEdit, QPushButton, QComboBox,
        QScrollArea, QSizePolicy, QSplitter, QVBoxLayout, QGridLayout, QWidget,
    )
except ImportError:
    sys.stderr.write(
        "ULPM requires PySide6 for its native Linux desktop window.\n"
        "First run ./install-deps.sh and then ./start.sh.\n"
    )
    raise SystemExit(2)

PALETTE = """
QWidget { background: #101823; color: #e6edf7; font-family: 'DejaVu Sans', sans-serif; font-size: 13px; }
QMainWindow { background: #101823; }
QLabel { background: transparent; }
QLabel#heading { font-size: 25px; font-weight: 750; color: #f5f9ff; }
QLabel#subheading { font-size: 14px; color: #a8bad1; }
QLabel#section { font-size: 18px; font-weight: 700; color: #f5f9ff; }
QLabel#category { font-size: 15px; font-weight: 700; }
QLabel#muted { color: #b1bfd3; font-size: 12px; }
QLabel#success { color: #76ddba; font-weight: 650; }
QLabel#warning { color: #f6c37c; }
QLabel#credit { color: #a8bad1; font-size: 12px; }
QFrame#item { background: #192738; border: 1px solid #2b3d55; border-radius: 10px; }
QPushButton { background: #263953; border: 1px solid #35506f; border-radius: 8px;
  padding: 10px 12px; font-weight: 650; color: #dce9f9; }
QPushButton:hover { background: #315073; }
QPushButton:disabled { background: #1a2532; color: #677992; border-color: #2d3b4b; }
QPushButton#selected { background: #2464b8; border: 1px solid #4d94ef; color: white; }
QPushButton#primary { background: #286dcc; border-color: #5198f5; color: white; }
QPushButton#secondary { background: #1c2b3c; }
QComboBox { background: #263953; border: 1px solid #4a6b92; border-radius: 7px;
  padding: 9px 12px; min-width: 175px; font-weight: 650; color: #eaf2ff; }
/* In category rows, the selector occupies the same space as the On/Off pair,
   not the full reserved action column. The more-specific rule overrides the
   default min-width of 175 px that would otherwise widen the selector. */
QComboBox#categoryProfile { min-width: 0px; }
QComboBox:hover { background: #315073; }
QComboBox QAbstractItemView { background: #1c2b3c; color: #eaf2ff;
  selection-background-color: #2464b8; }
QScrollArea { border: none; background: #101823; }
QScrollBar:vertical { width: 10px; background: #152131; }
QScrollBar::handle:vertical { background: #415a79; border-radius: 5px; }
QSplitter::handle { background: #26384d; width: 2px; }
"""

# Reserve the same right-side column for all category actions. This keeps
# the category titles aligned even when a profile dropdown replaces On / Off.
CATEGORY_ACTION_WIDTH = 216
CATEGORY_SWITCH_WIDTH = 64
CATEGORY_SWITCH_GAP = 8
CATEGORY_ROW_CONTROL_HEIGHT = 42
CATEGORY_PROFILE_WIDTH = CATEGORY_SWITCH_WIDTH * 2 + CATEGORY_SWITCH_GAP

ICONS = {
    "Audio": "♫", "Controllers": "◈", "Mice": "↖", "Keyboards": "⌨",
    "Displays": "▣", "USB": "♧", "Wi-Fi": "◉", "Bluetooth": "ᛒ",
    "System Settings": "⚙", "GPU": "◇", "Storage": "▤", "Battery": "⚡",
    "Cooling": "❄", "System": "⚙", "Other Input": "◌", "Other Devices": "▫",
}


def label(text: str, name: str = "") -> QLabel:
    result = QLabel(text)
    result.setWordWrap(True)
    if name:
        result.setObjectName(name)
    return result


def frame() -> QFrame:
    result = QFrame()
    result.setObjectName("item")
    return result


def clear_layout(layout) -> None:
    while layout.count():
        child = layout.takeAt(0)
        if child.widget():
            child.widget().deleteLater()
        elif child.layout():
            clear_layout(child.layout())


def make_scroll() -> tuple[QScrollArea, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    inner = QWidget()
    outer = QVBoxLayout(inner)
    outer.setContentsMargins(4, 4, 10, 14)
    outer.setSpacing(10)
    scroll.setWidget(inner)
    return scroll, outer



class Scanner(QThread):
    completed = Signal(dict)

    def run(self) -> None:
        self.completed.emit(collect_inventory())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Universal Linux Power Manager")
        self.resize(1160, 790)
        self.snapshot: dict = {}
        self.controls: list[Control] = []
        self.selected_group: str | None = None
        self.baseline: dict[tuple[str, str], str] = {}
        self.history: dict[tuple[str, str], tuple[str, str]] = {}
        self.worker: Scanner | None = None
        self.pending_scan = False
        self.migration_prompted = False
        self.busy = False
        self.build_ui()
        self.scan()

    def build_ui(self):
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)
        heading = QHBoxLayout()
        brand = QVBoxLayout()
        brand.addWidget(label("⚡  Universal Linux Power Manager", "heading"))
        brand.addWidget(label("Manage supported power-saving options for your hardware and desktop.", "subheading"))
        heading.addLayout(brand, 1)
        self.reset = QPushButton("Undo my changes")
        self.reset.setObjectName("secondary")
        self.reset.clicked.connect(self.reset_changes)
        heading.addWidget(self.reset)
        self.reload = QPushButton("↻  Refresh")
        self.reload.setObjectName("primary")
        self.reload.clicked.connect(self.scan)
        heading.addWidget(self.reload)
        root.addLayout(heading)

        legend = frame()
        legend_layout = QHBoxLayout(legend)
        legend_layout.setContentsMargins(12, 10, 12, 10)
        legend_layout.addWidget(label("Hardware: ON enables power saving  •  OFF disables it  •  CPU: choose a profile", "success"), 1)
        legend_layout.addWidget(label("Only supported options are shown", "muted"))
        root.addWidget(legend)

        splitter = QSplitter(Qt.Horizontal)
        self.left_scroll, self.left_layout = make_scroll()
        self.right_scroll, self.right_layout = make_scroll()
        splitter.addWidget(self.left_scroll)
        splitter.addWidget(self.right_scroll)
        splitter.setSizes([490, 670])
        root.addWidget(splitter, 1)
        # Dynamic hardware status belongs above the permanent author credit.
        # Keep the credit in a separate widget so Refresh and scan results can
        # never overwrite it.
        self.footer = label("Scanning is read-only. Confirmed changes are saved automatically.", "muted")
        root.addWidget(self.footer)

        credit = QLabel(
            'Made by <a href="https://github.com/LionheartTim" '
            'style="color:#83baff; text-decoration:underline;">'
            'LionheartTim</a>  ·  V' + __version__
        )
        credit.setObjectName("credit")
        credit.setTextFormat(Qt.RichText)
        credit.setTextInteractionFlags(Qt.TextBrowserInteraction)
        credit.setOpenExternalLinks(True)
        credit.setAlignment(Qt.AlignCenter)
        credit.setToolTip("Open LionheartTim on GitHub")
        root.addWidget(credit)
        self.credit = credit
        self.setCentralWidget(central)

    def scan(self):
        if self.worker is not None:
            self.pending_scan = True
            return
        if self.busy:
            return
        self.busy = True
        self.reload.setEnabled(False)
        self.footer.setText("Reading power-saving settings. Nothing is being changed.")
        self.worker = Scanner()
        self.worker.completed.connect(self.scan_done)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()

    def worker_finished(self):
        self.worker = None
        if self.pending_scan:
            self.pending_scan = False
            QTimer.singleShot(0, self.scan)

    def scan_done(self, snapshot: dict):
        self.snapshot = snapshot
        self.controls = discover_controls(snapshot)
        current_by_key = {(control.kind, control.path): control for control in self.controls}
        for control in self.controls:
            key = (control.kind, control.path)
            self.baseline.setdefault(key, control.current)
        for key, (original, _) in list(self.history.items()):
            if key in current_by_key and current_by_key[key].current == original:
                self.history.pop(key, None)
        available = self.available_groups()
        if self.selected_group not in available:
            self.selected_group = available[0] if available else None
        self.busy = False
        self.reload.setEnabled(True)
        self.saved_policies = read_saved()
        saved_count = len(self.saved_policies)
        saved_values = {(r.get("kind"), r.get("path")): r.get("value")
                        for r in self.saved_policies}
        mismatches = sum(1 for c in self.controls
                         if (c.kind, c.path) in saved_values
                         and saved_values[(c.kind, c.path)] != c.current)
        note = (f"  ·  {mismatches} configured choices do not match current values"
                if mismatches else "")
        self.footer.setText(
            f"{len(self.controls)} adjustable settings in {len(available)} categories"
            f"  ·  {saved_count} native Linux preferences" + note +
            "  ·  Changes use native Linux settings."
        )
        self.render()
        if legacy_present() and not self.migration_prompted:
            self.migration_prompted = True
            QTimer.singleShot(0, self.review_migration)

    def review_migration(self):
        """Never remove legacy boot agents without explicit user approval."""
        question = QMessageBox.question(
            self, "One-time update of saved settings",
            "An older ULPM version installed a startup service to reapply power settings.\n\n"
            "ULPM can now move compatible choices to Linux's native configuration "
            "and remove that old startup service and timer.\n\n"
            "Some old choices may not have a safe permanent equivalent. These "
            "will be preserved in a private archive, but will no longer be enforced. "
            "You can review the current settings afterwards.\n\n"
            "Other programs' configuration files will not be overwritten.\n\n"
            "Migrate the existing ULPM preferences?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if question != QMessageBox.Yes:
            self.footer.setText("Old ULPM startup settings remain active. Native migration was declined.")
            return
        self.busy = True
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            success, explanation = migrate_old_preferences()
        finally:
            QApplication.restoreOverrideCursor()
            self.busy = False
        if success:
            QMessageBox.information(self, "Migration completed", explanation)
        else:
            QMessageBox.warning(self, "Migration not completed",
                explanation + "\n\nOld startup settings have not been intentionally removed. "
                "Check the current settings before making new changes.")
        self.scan()

    def available_groups(self) -> list[str]:
        # System Settings remains discoverable even if this Linux installation
        # has no usable CPU profile service; all other empty categories stay hidden.
        return [name for name, _, _ in GROUPS
                if name == "System Settings" or name in visible_groups(self.controls)]

    def group_controls(self, group: str) -> list[Control]:
        return [c for c in self.controls if c.group == group]

    def is_remembered(self, control: Control, target: str) -> bool:
        """UI hint only; privileged worker still validates every device."""
        if control.kind == "session":
            return control.current == target
        return any((r.get("kind"), r.get("path"), r.get("value")) ==
                   (control.kind, control.path, target)
                   for r in getattr(self, "saved_policies", []))

    def render(self):
        self.reset.setEnabled(bool(self.history) and not self.busy)
        clear_layout(self.left_layout)
        self.left_layout.addWidget(label("POWER SAVING", "section"))
        self.left_layout.addWidget(label("Only supported controls are shown; System Settings also explains unavailable CPU profiles.", "muted"))
        visible = self.available_groups()
        if not visible:
            self.left_layout.addWidget(label(
                "No adjustable power-saving options were detected on this system.", "muted"))
        for group, title, _ in GROUPS:
            if group not in visible:
                continue
            controls = self.group_controls(group)
            selected = self.selected_group == group
            panel = frame()
            row = QGridLayout(panel)
            row.setContentsMargins(10, 10, 10, 10)
            row.setHorizontalSpacing(10)
            # Two grid rows: controls must align with the category BUTTON,
            # not with the vertical centre of the button + description.
            # Previously the right column was centred against both elements,
            # which shifted On/Off and the profile dropdown a little downward.
            row.setVerticalSpacing(6)
            row.setColumnStretch(0, 1)
            row.setColumnMinimumWidth(1, CATEGORY_ACTION_WIDTH)
            choose = QPushButton(f"{ICONS.get(group, '•')}  {title}  ›")
            choose.setObjectName("selected" if selected else "secondary")
            choose.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            choose.setFixedHeight(CATEGORY_ROW_CONTROL_HEIGHT)
            choose.clicked.connect(lambda _=False, group_id=group: self.select_group(group_id))
            row.addWidget(choose, 0, 0)
            count = len(physical_device_bundles(controls))
            if group == "System Settings":
                n_profiles = sum(c.kind in ("profile", "tuned") for c in controls)
                subtitle = ("CPU profile available" if n_profiles else "CPU profile not detected")
            else:
                subtitle = ("1 power profile" if controls and all(c.kind in ("profile", "tuned") for c in controls)
                            else f"{count} device{'s' if count != 1 else ''}")
            row.addWidget(label(subtitle, "muted"), 1, 0)

            # The action controls share grid row 0 with the category button.
            # Equal fixed heights ensure identical top/bottom edges on every
            # category, independent of the subtitle or font metrics.
            actions = QHBoxLayout()
            actions.setContentsMargins(0, 0, 0, 0)
            actions.setSpacing(CATEGORY_SWITCH_GAP)
            actions.addStretch(1)
            row.addLayout(actions, 0, 1, Qt.AlignVCenter | Qt.AlignRight)
            if group == "System Settings":
                # Sleep/dimming controls can coexist with a CPU profile on
                # GNOME/Xfce. Keep the CPU dropdown visible in that case,
                # without turning the whole group into an incorrect On/Off.
                profiles = [c for c in controls if c.kind in ("profile", "tuned")]
                if len(profiles) == 1:
                    self.add_choices(actions, profiles, title, category_row=True)
            else:
                self.add_choices(actions, controls, title, category_row=True)
            self.left_layout.addWidget(panel)
        self.left_layout.addStretch()
        self.render_detail()

    def add_choices(self, layout: QHBoxLayout, controls: list[Control], name: str,
                    category_row: bool = False):
        if not controls:
            return
        if any(c.kind in ("profile", "tuned") for c in controls) and len(controls) != 1:
            return  # A mixed profile+sleep group is never a binary On/Off action.
        if len(controls) == 1 and controls[0].kind in ("profile", "tuned"):
            control = controls[0]
            choose = QComboBox()
            choose.setToolTip("Choose the active system power profile")
            if category_row:
                choose.setObjectName("categoryProfile")
                choose.setFixedWidth(CATEGORY_PROFILE_WIDTH)
                choose.setFixedHeight(CATEGORY_ROW_CONTROL_HEIGHT)
            for option in control.options:
                choose.addItem(profile_label(control.kind, option), option)
            idx = choose.findData(control.current)
            if idx >= 0:
                choose.setCurrentIndex(idx)
            choose.setEnabled(not self.busy)
            choose.activated.connect(
                lambda idx, ctrl=control, box=choose:
                    self.request_profile_change(ctrl, box.itemData(idx)))
            layout.addWidget(choose)
            return
        is_on = all(c.enabled for c in controls)
        is_off = all(c.current == c.off_value for c in controls)
        for on, text, active in ((True, "On", is_on), (False, "Off", is_off)):
            button = QPushButton(text)
            button.setObjectName("selected" if active else "secondary")
            if category_row:
                button.setFixedWidth(CATEGORY_SWITCH_WIDTH)
                button.setFixedHeight(CATEGORY_ROW_CONTROL_HEIGHT)
            button.setToolTip("Allow this hardware to save energy when idle" if on else "Prevent automatic power saving; keep the connection awake")
            # A selected Off option may not have been saved by older builds.
            # Keep that action available until every device is remembered.
            remembered = all(self.is_remembered(c, c.target(on)) for c in controls)
            button.setEnabled(not self.busy and (not active or not remembered))
            if active and not remembered:
                button.setToolTip("Already selected, but no matching permanent Linux configuration has been saved yet.")
            button.clicked.connect(lambda _=False, values=controls, selected=on, title=name:
                                   self.request_change(values, selected, title))
            layout.addWidget(button)

    def select_group(self, group: str):
        self.selected_group = group
        self.render()

    def render_detail(self):
        clear_layout(self.right_layout)
        group = self.selected_group
        if group is None:
            self.right_layout.addWidget(label("No available switches", "section"))
            self.right_layout.addWidget(label(
                "ULPM only displays power-saving modes that Linux exposes and this test build can change safely.", "muted"))
            self.right_layout.addStretch()
            return
        title = next((title for code, title, _ in GROUPS if code == group), group)
        subtitle = next((desc for code, _, desc in GROUPS if code == group), "")
        self.right_layout.addWidget(label(f"{ICONS.get(group, '•')}  {title}", "heading"))
        self.right_layout.addWidget(label(CATEGORY_SUMMARIES.get(group, subtitle), "subheading"))
        bundles = physical_device_bundles(self.group_controls(group))
        if group == "System Settings":
            if not any(c.kind in ("profile", "tuned") for c in self.group_controls(group)):
                notice = frame()
                box = QVBoxLayout(notice)
                box.addWidget(label("CPU power profile unavailable", "category"))
                box.addWidget(label(
                    "ULPM could not detect a supported power profile service. "
                    "This does not mean your CPU lacks power management. "
                    "No CPU settings have been changed.", "muted"))
                box.addWidget(label(
                    "Technical information can show whether Linux provides "
                    "Power Saver, Balanced or Performance profiles.", "muted"))
                self.right_layout.addWidget(notice)
        if bundles:
            self.right_layout.addWidget(label("SYSTEM OPTIONS" if group == "System Settings" else "POWER SAVING BY DEVICE", "section"))
        for name, controls in bundles:
            panel = frame()
            column = QVBoxLayout(panel)
            column.setContentsMargins(13, 12, 13, 12)
            header = QHBoxLayout()
            details = QVBoxLayout()
            details.addWidget(label(name, "category"))
            if all(c.kind in ("profile", "tuned") for c in controls):
                status = "Current profile: " + profile_label(controls[0].kind, controls[0].current)
                style = "success"
            elif all(c.kind in ("wifi_profile", "wifi_global") and c.current in {"default", "ignore"}
                     for c in controls):
                status = "Using NetworkManager's default setting"
                style = "warning"
            elif all(c.enabled for c in controls):
                status = "Power saving is ON"
                style = "success"
            elif all(c.current == c.off_value for c in controls):
                status = "Power saving is OFF"
                style = "warning"
            else:
                status = "Mixed settings or a different power mode is active"
                style = "warning"
            details.addWidget(label(status, style))
            saved_values = {(r.get("kind"), r.get("path")): r.get("value")
                            for r in getattr(self, "saved_policies", [])}
            if any((c.kind, c.path) in saved_values and
                   saved_values[(c.kind, c.path)] != c.current for c in controls):
                details.addWidget(label(
                    "Saved choice differs from current setting. Linux may have changed it during startup.",
                    "warning"))
            header.addLayout(details, 1)
            self.add_choices(header, controls, name)
            column.addLayout(header)
            shared = any(c.scope.startswith("Parent/shared") or c.kind == "audio" for c in controls)
            # If one physical product has several runtime controls, one clear
            # explanation is enough. Different kinds receive separate text.
            explained = set()
            for control in controls:
                if control.kind in explained:
                    continue
                explained.add(control.kind)
                description = (control.note if control.kind in ("session", "profile", "tuned", "sata", "wifi_profile", "wifi_global")
                               else explanation(control.kind, control.group, shared))
                column.addWidget(label(description, "muted"))
            if len(controls) > 1 and not any(c.kind in ("profile", "tuned") for c in controls):
                column.addWidget(label(
                    f"This device has {len(controls)} related power-saving settings. "
                    "The On/Off buttons change them together.", "muted"))
            self.right_layout.addWidget(panel)
        tech = QPushButton("View technical information ▾")
        tech.setObjectName("secondary")
        tech.clicked.connect(lambda: self.toggle_tech(group))
        self.right_layout.addWidget(tech)
        self.right_layout.addStretch()

    def toggle_tech(self, group: str):
        ids = {c.device_key for c in self.group_controls(group) if c.device_key}
        items = [item for item in self.snapshot.get("items", []) if
                 categorize(item) == group or (group == "System Settings" and item.get("category") == "System")
                or (item.get("physical_id") and item["physical_id"] in ids)]
        dialog = QDialog(self)
        title = next((title for code, title, _ in GROUPS if code == group), group)
        dialog.setWindowTitle(f"Technical information · {title}")
        dialog.resize(800, 610)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Read-only technical details reported by Linux", "section"))
        content = QPlainTextEdit()
        content.setReadOnly(True)
        lines = []
        for item in items:
            lines.append(f"{item.get('physical_name') or item.get('name', 'Unknown')} ({item.get('kind', '')})")
            if item.get('details'):
                lines.append(f"  Hardware details: {item['details']}")
            lines.append(f"  Source: {item.get('source', '')}")
            for prop in item.get("properties", []):
                lines.append(f"  {prop.get('label', prop.get('key', ''))}: {prop.get('value', '')}")
                lines.append(f"    {prop.get('source', '')} [{prop.get('scope', '')}]")
            lines.append("")
        if group == "System Settings":
            # Include safe diagnostic data so missing CPU profiles can be
            # investigated without terminal commands or administrative rights.
            from .inventory import run_readonly
            lines.append("Power profile discovery (read-only):")
            from .power_profiles import DBUS_BASE
            for cmd in ((*DBUS_BASE, 'ActiveProfile'), (*DBUS_BASE, 'Profiles'),
                        ("powerprofilesctl", "get"), ("powerprofilesctl", "list"),
                        ("tuned-adm", "active"), ("tuned-adm", "list")):
                result = run_readonly(list(cmd))
                lines.append("  " + " ".join(cmd) + ": " + (result or "Not available / no response"))
        content.setPlainText("\n".join(lines) if lines else "No hardware details found.")
        layout.addWidget(content)
        export = QPushButton("Export hardware test report (JSON)")
        export.setObjectName("secondary")
        export.clicked.connect(lambda: self.export_report(dialog))
        layout.addWidget(export)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def export_report(self, parent):
        """Explicit local export; no network, no automatic uploads."""
        target, _ = QFileDialog.getSaveFileName(
            parent, "Export ULPM hardware test report", "ULPM-hardware-report.json",
            "JSON files (*.json)")
        if not target:
            return
        report = {
            "application": "Universal Linux Power Manager",
            "version": __version__,
            "inventory": self.snapshot,
            "switches": [
                {"category": c.group, "name": c.name, "kind": c.kind,
                 "source": c.path, "current": c.current,
                 "on_value": c.on_value, "off_value": c.off_value, "options": list(c.options)}
                for c in self.controls],
            "note": "Local report. Review hardware identifiers before sharing."
        }
        try:
            Path(target).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(parent, "Export failed", str(exc))
            return
        QMessageBox.information(parent, "Report exported",
            "Hardware report saved locally. Review device IDs before sharing it.")

    def request_profile_change(self, control: Control, target: str):
        """A dropdown for the global profile, with the same auto-save contract."""
        if self.busy or control.kind not in ("profile", "tuned") or target not in control.options:
            return
        if control.current == target and self.is_remembered(control, target):
            return
        name = profile_label(control.kind, target)
        implications = {
            "Power Saver": "Uses less electricity where supported; performance may decrease.",
            "Balanced": "Balances speed and energy use for everyday tasks.",
            "Performance": "Prioritizes speed and responsiveness; may use more electricity, produce more heat, and increase fan noise.",
        }
        action = ("Remember current system power profile" if control.current == target
                  else "Change system power profile")
        message = (f"{action}: {name}?\n\n"
                   f"{implications[name]}\n\n"
                   "This profile may affect the CPU and other hardware, including graphics.\n"
                   "This is not the CPU Turbo Boost setting.\n\n"
                   "ULPM will use the existing Linux power-profile service to keep this preference.\n"
                   "Linux may request administrator approval once for this action.")
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Confirm system power profile")
        dialog.setIcon(QMessageBox.Question)
        dialog.setText(message)
        accept = dialog.addButton("Apply", QMessageBox.AcceptRole)
        dialog.addButton("Cancel", QMessageBox.RejectRole)
        dialog.exec()
        if dialog.clickedButton() != accept:
            self.render()  # Reset dropdown to the last confirmed value.
            return
        self.busy = True
        self.reload.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            success, info, applied = apply_changes([(control, target)], persist=True)
        finally:
            QApplication.restoreOverrideCursor()
            self.busy = False
            self.reload.setEnabled(True)
        from .controls import current_value
        for item, before in applied:
            key = (item.kind, item.path)
            original = self.baseline.get(key, before)
            after = current_value(item)
            if after == original:
                self.history.pop(key, None)
            elif after is not None:
                self.history[key] = (original, after)
        if not success:
            QMessageBox.warning(self, "Profile change unsuccessful", info + "\n\nRefresh to see the current profile.")
        self.scan()

    def request_change(self, controls: list[Control], enabled: bool, title: str):
        if self.busy:
            return
        unique: dict[tuple[str, str], tuple[Control, str]] = {}
        for control in controls:
            unique[(control.kind, control.path)] = (control, control.target(enabled))
        # Include already-matching settings if they were never saved, rather
        # than only the settings that need a live kernel write.
        changes = [(c, target) for c, target in unique.values()
                   if c.current != target or not self.is_remembered(c, target)]
        if not changes:
            return
        state = "ON" if enabled else "OFF"
        shared = any(c.scope.startswith("Parent/shared") or c.kind == "audio" for c, _ in changes)
        # Describe the requested setting, not every possible Linux power issue.
        effects = []
        for control, _ in changes:
            effect = change_effect(control.kind, control.group, enabled)
            if effect not in effects:
                effects.append(effect)
        effect_text = "\n".join(f"• {effect}" for effect in effects[:3])
        details = "\n".join(f"• {c.name}" for c, _ in changes[:5])
        if len(changes) > 5:
            details += f"\n• ... and {len(changes) - 5} more settings"
        warning = ("\nSome settings are shared with other parts of the hardware.\n"
                   if shared else "")
        message = (
            f"Turn power saving {state} for {title}?\n\n"
            f"What this does:\n{effect_text}\n\n"
            f"Settings to change or remember ({len(changes)}):\n{details}\n"
            f"{warning}\n"
            "ULPM updates the permanent Linux or desktop setting, not an ULPM startup task.\n\n"
            + ("Desktop settings do not need your administrator password."
               if all(c.kind == "session" for c, _ in changes) else
               "Linux may request administrator approval once for this action.")
        )
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Confirm power-saving change")
        dialog.setIcon(QMessageBox.Question)
        dialog.setText(message)
        accept = dialog.addButton("Apply", QMessageBox.AcceptRole)
        dialog.addButton("Cancel", QMessageBox.RejectRole)
        dialog.exec()
        if dialog.clickedButton() != accept:
            return
        self.busy = True
        self.reload.setEnabled(False)
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            success, info, applied = apply_changes(changes, persist=True)
        finally:
            QApplication.restoreOverrideCursor()
            self.busy = False
            self.reload.setEnabled(True)
        for control, before in applied:
            key = (control.kind, control.path)
            original = self.baseline.get(key, before)
            # Record the verified result, even if a driver rejected a value.
            # This keeps Restore useful after an incomplete transaction.
            from .controls import current_value
            after = current_value(control)
            if after == original:
                self.history.pop(key, None)
            elif after is not None:
                self.history[key] = (original, after)
        if not success:
            QMessageBox.warning(self, "Change unsuccessful", info + "\n\nRefresh to see the current values.")
        self.scan()

    def reset_changes(self):
        if self.busy or not self.history:
            return
        current = {(c.kind, c.path): c for c in self.controls}
        changes: list[tuple[Control, str]] = []
        for key, (original, last) in self.history.items():
            control = current.get(key)
            if control and control.current == last and original != last:
                changes.append((control, original))
        if not changes:
            QMessageBox.information(self, "Undo", "The settings changed elsewhere or are unavailable. Refresh the list.")
            return
        result = QMessageBox.question(
            self, "Undo my changes",
            f"Revert {len(changes)} setting(s) to the values they had when ULPM opened?\n\n"
            "The devices themselves will remain enabled.\n"
            "The selected values will also become the new persistent Linux preferences.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if result != QMessageBox.Yes:
            return
        self.busy = True
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            success, info, applied = apply_changes(changes, persist=True)
        finally:
            QApplication.restoreOverrideCursor()
            self.busy = False
        if success:
            for control, _ in applied:
                self.history.pop((control.kind, control.path), None)
            QMessageBox.information(self, "Undo", info)
        else:
            QMessageBox.warning(self, "Undo incomplete", info)
        self.scan()


def main() -> int:
    if not sys.platform.startswith("linux"):
        sys.stderr.write("ULPM is only supported on Linux.\n")
        return 1
    app = QApplication(sys.argv)
    app.setStyleSheet(PALETTE)
    app.setApplicationName("Universal Linux Power Manager")
    app.setDesktopFileName("io.github.LionheartTim.UniversalLinuxPowerManager")
    icon_path = Path(__file__).resolve().parent / "assets" / "ulpm.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    window = MainWindow()
    if icon_path.is_file():
        window.setWindowIcon(QIcon(str(icon_path)))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
