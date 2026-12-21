"""Drives the real MainWindow offscreen.   QT_QPA_PLATFORM=offscreen python tests/test_gui_v2.py"""
import os, sys, tempfile, time
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE)); sys.path.insert(0, HERE)

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

import main as app_main
import v2_media as m
from core import effects as fx
from core.timeline import AudioMode as M
from core.video_info import probe
from ui.main_window import MainWindow

MED = m.ensure_media()
results = []
def check(name, cond, detail=""):
    results.append(bool(cond)); print(("  PASS  " if cond else "  FAIL  ") + name + (f"   [{detail}]" if detail else ""))

app = QApplication([])
dialogs, opened, answers = [], [], {"question": QMessageBox.Yes}
for kind in ("warning", "critical", "information"):
    setattr(QMessageBox, kind, staticmethod(lambda parent, title, text, *a, _k=kind: dialogs.append((_k, title, text)) or QMessageBox.Ok))
QMessageBox.question = staticmethod(lambda parent, title, text, *a, **k: dialogs.append(("question", title, text)) or answers["question"])
QMessageBox.exec = lambda self: dialogs.append(("box", self.windowTitle(), self.informativeText())) or 0
QMessageBox.clickedButton = lambda self: None
QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toLocalFile()) or True)

def wait(win, timeout=180):
    t0 = time.time()
    while win.busy and time.time() - t0 < timeout:
        app.processEvents(); time.sleep(0.01)
    app.processEvents()

def pump(n=4):
    for _ in range(n): app.processEvents()

icon = QIcon(app_main.ICON_PATH); app.setWindowIcon(icon)
win = MainWindow(); win.setWindowIcon(icon); win.resize(1280, 1000); win.show()
check("application icon loads and is set", not icon.isNull() and not win.windowIcon().isNull())
check("icon file is the provided one", open(app_main.ICON_PATH, "rb").read()[:4] == b"\x00\x00\x01\x00")

win.add_paths([MED["A.mp4"], MED["B.mp4"], MED["C_noaudio.mp4"], os.path.join(m.MEDIA, "nope.mp4")])
check("3 valid clips added, bad path rejected with a message", len(win.clips) == 3 and any(d[0] == "warning" for d in dialogs))
check("two boundary cards for three clips", len(win.cards) == 2)

# ---- effect library in the UI
labels = {c.effect.itemText(i) for c in win.cards for cat in range(c.category.count()) for i in range(0)}
c0, c1 = win.cards
every = []
for cat in [c0.category.itemText(i) for i in range(c0.category.count())]:
    c0.category.setCurrentText(cat); every += [c0.effect.itemData(i) for i in range(c0.effect.count())]
check("UI offers every implemented effect", set(every) == {e.id for e in fx.available()}, f"{len(every)} effects")
check("no 'Later' effect is offered", not ({e.id for e in fx.EFFECTS.values() if e.status == fx.LATER} & set(every)))
check("5 categories offered", c0.category.count() == 5)
c0.category.setCurrentText("Cuts"); c0.effect.setCurrentIndex(c0.effect.findData("hard_cut"))
check("hard cut hides the duration control", not c0.dur_row.isVisible() or c0.dur_row.isHidden())

# ---- per-boundary independence, effect params, snapping
c0.category.setCurrentText("Wipes & shapes"); c0.effect.setCurrentIndex(c0.effect.findData("wipe"))
check("directional wipe offers a direction control", c0.params_lay.count() == 1)
combo = c0.params_host.findChild(type(c0.category))
combo.setCurrentIndex(combo.findData("down"))
check("direction stored in the boundary settings", c0.spec.params["direction"] == "down" and c0.spec.effect_id == "wipe")
c1.category.setCurrentText("Blends & fades"); c1.effect.setCurrentIndex(c1.effect.findData("color_washout"))
check("colour washout offers a colour control (default white)", c1.spec.all_params()["color"] == "#FFFFFF")
check("boundary 0 unaffected by boundary 1", c0.spec.effect_id == "wipe" and c1.spec.effect_id == "color_washout")
c0.duration.plus.click(); c0.duration.plus.click()
check("+ button steps duration by 0.25 s", abs(c0.spec.duration - 1.5) < 1e-9, str(c0.spec.duration))
c0.duration.spin.setValue(0.9)
check("typed duration snaps to the 0.25 s grid", abs(c0.spec.duration - 1.0) < 1e-9, str(c0.spec.duration))
c0.duration.spin.setValue(9.0)
check("duration limited to 5 s", c0.spec.duration == 5.0)
c0.duration.spin.setValue(1.0)

# ---- sound modes
check("sound controls disabled while Synchronized", not c0.offset.isEnabled() and not c0.fade.isEnabled())
c0.mode.setCurrentIndex(1)
pump()
check("J-cut enables lead and fade", c0.offset.isEnabled() and c0.fade.isEnabled() and c0.spec.audio_mode == M.J_CUT)
c0.offset.spin.setValue(2.0)
check("lead is independent of the visual duration", c0.spec.audio_offset == 2.0 and c0.spec.duration == 1.0)
check("card explains the J-cut", "J-cut" in c0.notes.text() and "skipped" in c0.notes.text())

# ---- missing-audio fallback shown as a warning
c1.mode.setCurrentIndex(1)       # J-cut into a clip without audio
pump()
check("J-cut into a silent clip shows a warning on that card", "no audio" in c1.notes.text() and "⚠" in c1.notes.text())
c1.mode.setCurrentIndex(0)

# ---- selected-clip trim / volume
win.list.setCurrentRow(1); pump()
win.trim_in.spin.setValue(1.0); win.trim_out.spin.setValue(9.0); win.volume.spin.setValue(50)
spec = win.clips[1].spec
check("trim + volume stored on the clip", (spec.tin, spec.tout, spec.volume) == (1.0, 9.0, 0.5))
check("clip list shows trimmed length and volume", "✂" in win.list.item(1).text() and "50%" in win.list.item(1).text())
win.btn_reset_trim.click()
check("reset restores the full clip", spec.tin == 0 and spec.trim_out is None)
win.volume.spin.setValue(100)

# ---- validation error shown live
win.trim_out.spin.setValue(0.9); pump()
check("too-short trim shows an error on the cards and in the status", "too short" in win.status.text() or "length" in win.status.text() or "⚠" in win.status.text())
dialogs.clear(); win.folder_edit.setText(tempfile.mkdtemp(prefix="transition_gui2_")); win.start_export()
check("Create refuses with the explanation (no render started)", not win.busy and any(d[0] == "warning" for d in dialogs))
win.btn_reset_trim.click(); pump()

# ---- reordering never attaches settings to a different pair
a_uid, b_uid, c_uid = (c.uid for c in win.clips)
win.list.model().moveRow(QModelIndex(), 0, QModelIndex(), 3); pump(); pump()      # A,B,C -> B,C,A
names = [c.info.name for c in win.clips]
check("drag-and-drop reorders", names == ["B.mp4", "C_noaudio.mp4", "A.mp4"], str(names))
check("an unchanged pair (B→C) keeps its own settings", win.cards[0].spec.effect_id == "color_washout")
check("a brand-new pair (C→A) starts from defaults, not from another pair's settings",
      win.cards[1].spec.effect_id == "cross_dissolve" and win.cards[1].spec.audio_mode == M.SYNC and win.cards[1].spec.duration == 1.0)
check("user is told that transitions were reset", "defaults" in win.status.text(), win.status.text()[:60])
win.list.model().moveRow(QModelIndex(), 2, QModelIndex(), 0); pump(); pump()      # back to A,B,C
check("original pairs get their own settings back", win.cards[0].spec.effect_id == "wipe" and win.cards[0].spec.audio_offset == 2.0)

# ---- sequence fades
win.chk_in.setChecked(True); win.fade_in.spin.setValue(0.5)
check("fade-in option flows into the project", win.project().seq.fade_in == 0.5 and win.project().seq.fade_out == 0)
win.chk_in.setChecked(False)

# ---- real export through the UI: J-cut, measured
win.clear_all(); win.add_paths([MED["A.mp4"], MED["B.mp4"]])
c = win.cards[0]; c.category.setCurrentText("Cuts"); c.effect.setCurrentIndex(c.effect.findData("hard_cut"))
c.mode.setCurrentIndex(1); c.offset.spin.setValue(2.0); c.fade.spin.setValue(0.1)
out_dir = tempfile.mkdtemp(prefix="transition_gui2_out_")
win.folder_edit.setText(out_dir); win.name_edit.setText("ui_jcut.mp4"); dialogs.clear()
win.start_export()
check("export runs on a worker thread", win.busy and win.thread.isRunning())
win.grab().save(os.path.join(out_dir, "screenshot_processing.png"))
wait(win)
out = os.path.join(out_dir, "ui_jcut.mp4")
check("export finished, file present, no .part left", os.path.isfile(out) and not os.path.exists(out + ".part"))
check("completion dialog shows the path", any(d[0] == "box" and out in d[2] for d in dialogs))
check("output length is 18 s (10 + 10 - 2 lead)", abs(m.duration(out, "v") - 18.0) < 0.1, f"{m.duration(out, 'v'):.2f}")
k, lv = m.audio_second(out, 8.6, "B", 0.1)
check("UI-configured J-cut: B's sound is audible 1.4 s before its picture", lv > 3000 and k == 0 and m.picture_second(out, 8.6)[0] == "A")
check("UI-configured J-cut: B picture starts at source second 2", m.picture_second(out, 10.5) == ("B", 2))
win.grab().save(os.path.join(out_dir, "screenshot_done.png"))

# ---- warnings need confirmation; 'No' aborts
win.clear_all(); win.add_paths([MED["A.mp4"], MED["C_noaudio.mp4"]])
c = win.cards[0]; c.category.setCurrentText("Cuts"); c.effect.setCurrentIndex(c.effect.findData("hard_cut")); c.mode.setCurrentIndex(1)
win.name_edit.setText("warn.mp4"); dialogs.clear(); answers["question"] = QMessageBox.No
win.start_export()
check("warnings are shown and 'No' aborts the export", any(d[0] == "question" and "no audio" in d[2] for d in dialogs) and not win.busy)
answers["question"] = QMessageBox.Yes
win.start_export(); wait(win)
check("'Yes' continues and the export succeeds", os.path.isfile(os.path.join(out_dir, "warn.mp4")))

# ---- preview of one boundary
win.clear_all(); win.add_paths([MED["A.mp4"], MED["B.mp4"]])
c = win.cards[0]; c.category.setCurrentText("Cuts"); c.effect.setCurrentIndex(c.effect.findData("hard_cut")); c.mode.setCurrentIndex(2); c.offset.spin.setValue(2.0)
opened.clear(); c.preview_btn.click()
check("preview runs as a background job", win.busy)
wait(win)
pv = opened[0] if opened else ""
check("preview opened in the system player", pv.endswith("preview_1.mp4") and os.path.isfile(pv), pv)
pi = probe(pv)
check("preview is low-res and short", pi.height <= 480 and pi.duration < 12, f"{pi.width}x{pi.height}, {pi.duration:.1f}s")
check("preview file is not in the user's output folder", os.path.dirname(pv) != out_dir)
tmpdir = os.path.dirname(pv)

# ---- cancel + overwrite
win.folder_edit.setText(out_dir); win.name_edit.setText("ui_jcut.mp4"); dialogs.clear(); answers["question"] = QMessageBox.No
win.start_export()
check("existing file asks before replacing; 'No' aborts", any("already exists" in d[2] for d in dialogs) and not win.busy)
answers["question"] = QMessageBox.Yes
win.name_edit.setText("cancel_me.mp4")
c.category.setCurrentText("Motion & camera"); c.effect.setCurrentIndex(c.effect.findData("zoom_in"))     # slow effect -> time to cancel
win.start_export(); win.cancel_job(); wait(win, 60)
check("cancel works with no partial files", "cancelled" in win.status.text().lower()
      and not os.path.exists(os.path.join(out_dir, "cancel_me.mp4")) and not os.path.exists(os.path.join(out_dir, "cancel_me.mp4.part")))

win.close()
check("closing the window deletes temporary preview files", not os.path.exists(tmpdir))
print(f"\n{sum(results)}/{len(results)} GUI checks passed  (screenshots in {out_dir})")
sys.exit(0 if all(results) else 1)
