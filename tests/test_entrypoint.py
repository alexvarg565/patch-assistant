import os
import subprocess
import sys
from importlib.metadata import distribution

import pytest

from patch_assistant.app import main


def test_installed_console_entrypoint():
    entrypoint = next(
        entry
        for entry in distribution("patch-assistant").entry_points
        if entry.group == "console_scripts" and entry.name == "patch-assistant"
    )
    assert entrypoint.value == "patch_assistant.app:main"
    assert entrypoint.load() is main


# Run the real startup in a separate process so it gets its own QApplication.
# Close from inside the Qt event loop; the parent timeout also bounds startup hangs.
STARTUP_CHECK = r"""
import runpy
import sys
from importlib.metadata import distribution

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from patch_assistant.ui.window import PatchWindow

original_show = PatchWindow.show

def show_and_schedule_close(self):
    original_show(self)
    app = QApplication.instance()
    assert self.isVisible()
    assert self.windowTitle() == "Patch | Desktop Companion"
    assert not self.expanded
    assert "background-color: #19212d;" in app.styleSheet()
    assert "color: #e2e8f0;" in app.styleSheet()
    QTimer.singleShot(0, app.quit)
    print("PATCH_WINDOW_SHOWN", flush=True)

PatchWindow.show = show_and_schedule_close

if sys.argv[1] == "module":
    runpy.run_module("patch_assistant.app", run_name="__main__")
else:
    entrypoint = next(
        entry for entry in distribution("patch-assistant").entry_points
        if entry.group == "console_scripts" and entry.name == "patch-assistant"
    )
    entrypoint.load()()
"""


@pytest.mark.parametrize("mode", ["console", "module"])
def test_desktop_startup_and_shutdown(mode, tmp_path):
    result = subprocess.run(
        [sys.executable, "-c", STARTUP_CHECK, mode],
        cwd=tmp_path,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PATCH_WINDOW_SHOWN" in result.stdout
    assert "Hello from patch-assistant!" not in result.stdout
