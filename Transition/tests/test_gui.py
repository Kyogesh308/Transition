"""Drives the real MainWindow offscreen.  Run from the project root:  QT_QPA_PLATFORM=offscreen python tests/test_gui.py"""
import os, sys, tempfile, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

import main as app_main
from core import transition_engine as te
from core.video_info import probe
from ui.main_window import MainWindow, TransitionRow

M = os.path.join(os.path.dirname(os.path.abspath(__file__)), "media")
results = []
def check(name, cond, detail=""):
    results.append(bool(cond)); print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))

app = QApplication([])
# Replace blocking dialogs with recorders so the test can run unattended
dialogs = []
for kind in ("warning", "critical", "information"):
    setattr(QMessageBox, kind, staticmethod(lambda parent, title, text, *a, _k=kind: dialogs.append((_k, title, text)) or QMessageBox.Ok))
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.exec = lambda self: dialogs.append(("box", self.windowTitle(), self.informativeText())) or 0
QMessageBox.clickedButton = lambda self: None

icon = QIcon(app_main.ICON_PATH); app.setWindowIcon(icon)
win = MainWindow(); win.setWindowIcon(icon); win.show()
check("icon file loads (not null)", not icon.isNull())
check("window has the icon set", not win.windowIcon().isNull())
check("Create disabled with no clips", not win.btn_create.isEnabled())

paths = [os.path.join(M, f) for f in ("A_red.mp4", "B_blue.mp4", "C_green_noaudio.mov", "corrupt.mp4", "fake.mp4")]
win.add_paths(paths)
check("3 valid clips added, 2 invalid rejected", len(win.clips) == 3, f"{len(win.clips)} clips")
check("user was told about the invalid files", any(d[0] == "warning" and "corrupt.mp4" in d[2] and "fake.mp4" in d[2] for d in dialogs))
check("list shows name + duration + resolution", "A_red.mp4" in win.list.item(0).text() and "1280×720" in win.list.item(0).text())
rows = win.tr_host.findChildren(TransitionRow)
check("2 transition rows for 3 clips", len(rows) == 2)

# independent configuration
rows[0].combo.setCurrentText("Fade to Black"); rows[0].spin.setValue(1.5)
rows[1].combo.setCurrentText("Slide Left"); rows[1].spin.setValue(0.75)
b = win._boundaries()
check("boundaries are independent", (b[0].name, b[0].duration, b[1].name, b[1].duration) == ("Fade to Black", 1.5, "Slide Left", 0.75))

# reorder with the Up/Down buttons
win.list.setCurrentRow(2); win._move(-1)
order = [c.info.name for c in win.clips]
check("move up reorders the sequence", order == ["A_red.mp4", "C_green_noaudio.mov", "B_blue.mp4"], str(order))
win._move(1)
rows = win.tr_host.findChildren(TransitionRow)
check("settings follow clip pairs after restoring order", rows[0].combo.currentText() == "Fade to Black" and rows[1].combo.currentText() == "Slide Left")
rows[1].combo.setCurrentText(te.HARD_CUT)
check("hard cut disables the duration controls", not rows[1].spin.isEnabled() and not rows[1].plus.isEnabled())
rows[0].plus.click(); rows[0].minus.click(); rows[0].minus.click()
check("+/- buttons step the duration by 0.25s", abs(rows[0].spin.value() - 1.25) < 1e-9, str(rows[0].spin.value()))
rows[0].spin.setValue(1.5)
rows[1].combo.setCurrentText("Cross Dissolve")

# remove
win.list.setCurrentRow(1); win.remove_selected()
app.processEvents()
n_rows = len([r for r in win.tr_host.findChildren(TransitionRow) if r.isVisible()])
check("no ghost rows: exactly 1 visible transition row for 2 clips", len([r for r in win.tr_host.findChildren(TransitionRow) if r.isVisible()]) == 1, f"{n_rows} visible rows")
check("remove deletes the clip", [c.info.name for c in win.clips] == ["A_red.mp4", "C_green_noaudio.mov"])
win.add_paths([paths[1]])
check("create enabled with >=2 clips", win.btn_create.isEnabled())

# screenshot
out_dir = tempfile.mkdtemp(prefix="transition_gui_")
win.list.setCurrentRow(0); app.processEvents()
win.grab().save(os.path.join(out_dir, "screenshot_ready.png"))

# validation error from the UI (clip too short)
win.add_paths([os.path.join(M, "E_short.mp4")])
dialogs.clear()
win.folder_edit.setText(out_dir); win.name_edit.setText("ui_out.mp4")
win.start_export()
check("too-short clip blocks export with a clear dialog", any("too short" in d[2] for d in dialogs) and not win.busy, str(dialogs[-1][2])[:70] if dialogs else "")
win.list.setCurrentRow(3); win.remove_selected()

# bad output folder
dialogs.clear(); win.folder_edit.setText("/no/such/folder"); win.start_export()
check("invalid output folder rejected", any("folder" in d[2].lower() for d in dialogs))
win.folder_edit.setText(out_dir)

# real export through the UI, on a worker thread, with the event loop alive
dialogs.clear(); seen_progress = []
win.progress.valueChanged.connect(seen_progress.append)
win.start_export()
check("export runs on a worker thread (UI not blocked)", win.busy and win.thread.isRunning())
check("status shows Processing", "Processing" in win.status.text())
win.grab().save(os.path.join(out_dir, "screenshot_processing.png"))
t0 = time.time()
while win.busy and time.time() - t0 < 120: app.processEvents(); time.sleep(0.01)
out = os.path.join(out_dir, "ui_out.mp4")
check("export finished and file exists", os.path.isfile(out) and not os.path.exists(out + ".part"))
i = probe(out)
exp = 6 + 4 + 5 - 1.0 - 1.0   # pairs (A,C) and (C,B) are new, so both use the 1.0s Cross Dissolve default
check(f"output duration ~{exp}s matches the UI settings", abs(i.duration - exp) < 0.3, f"{i.duration:.2f}")
check("progress reported and reached 100%", len(seen_progress) > 1 and win.progress.value() == 1000, f"{len(seen_progress)} updates")
check("completion dialog shown with the output path", any(d[0] == "box" and out in d[2] for d in dialogs))
check("status says Export completed", "Export completed" in win.status.text())
win.grab().save(os.path.join(out_dir, "screenshot_done.png"))

# existing file confirmation + cancel via UI
asked = []
QMessageBox.question = staticmethod(lambda *a, **k: asked.append(1) or QMessageBox.No)
win.start_export()
check("existing file asks for confirmation; 'No' aborts", asked and not win.busy and "Ready" in win.status.text())
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)

# cancel mid-export: use a long-ish job
win.name_edit.setText("cancel_me.mp4"); win.start_export()
QTimer.singleShot(0, win.cancel_export); t0 = time.time()
win.cancel_export()
while win.busy and time.time() - t0 < 60: app.processEvents(); time.sleep(0.01)
check("cancel works: status 'cancelled', no partial files", "cancelled" in win.status.text().lower() and
      not os.path.exists(os.path.join(out_dir, "cancel_me.mp4")) and not os.path.exists(os.path.join(out_dir, "cancel_me.mp4.part")))

print(f"\n{sum(results)}/{len(results)} GUI checks passed  (screenshots in {out_dir})")
sys.exit(0 if all(results) else 1)
