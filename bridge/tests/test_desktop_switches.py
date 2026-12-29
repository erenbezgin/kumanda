"""Tray switches: confirmation, terminal QR and what the menu shows."""

import pytest

from kumanda_bridge import switches
from kumanda_bridge.store import Store
from kumanda_desktop import app as app_mod
from kumanda_desktop.paths import resolve_paths
from kumanda_desktop.state import BridgeState, StateSnapshot
from kumanda_desktop.tray import TrayController


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text('[storage]\ndata_dir = "data"\n', encoding="utf-8")
    (tmp_path / "data").mkdir()
    app = app_mod.DesktopApp(resolve_paths(config_path=config))
    asked = []

    def answer(value):
        def ask(title, text, **options):
            asked.append((title, text, options))
            return value
        monkeypatch.setattr(app_mod.messagebox, "askyesno", ask)

    app.asked, app.answer, app.data = asked, answer, tmp_path / "data"
    return app


@pytest.mark.parametrize("action, field, words", [
    ("toggle_files_write", "files_write", "kod çalıştırmaya çok yakındır"),
    ("toggle_terminal", "terminal", "Terminal klasör sınırı tanımaz"),
])
def test_switch_needs_a_yes_and_turns_off_without_asking(desktop, action, field, words):
    desktop.answer(False)
    desktop._handle_action(action)
    assert switches.load(desktop.data) == switches.Switches()
    assert switches.read_terminal_key(desktop.data) is None
    assert words in desktop.asked[0][1]
    assert desktop.asked[0][2]["default"] == "no"

    desktop.answer(True)
    desktop._handle_action(action)
    assert switches.load(desktop.data) == switches.Switches(**{field: True})

    desktop._handle_action(action)
    assert switches.load(desktop.data) == switches.Switches()
    assert len(desktop.asked) == 2
    store = Store(desktop.data / "kumanda.db")
    rows = store.list_audit()
    store.close()
    assert [(r["connection"], r["detail"]["enabled"]) for r in rows] == [("desktop", False), ("desktop", True)]


def test_terminal_qr_holds_the_key_but_shows_no_text(desktop):
    assert desktop._fetch_terminal_qr()[0] is None
    desktop.answer(True)
    desktop._handle_action("toggle_terminal")
    key = switches.read_terminal_key(desktop.data)
    assert desktop._fetch_terminal_qr() == (f"kumanda-terminal:1:{key}", None)


def test_tray_says_when_the_terminal_is_on():
    state = {"now": switches.Switches()}
    tray = TrayController(lambda _a: None, is_autostart_enabled=lambda: False, read_switches=lambda: state["now"])
    snap = StateSnapshot(state=BridgeState.RUNNING)
    assert "terminal" not in tray._title(snap)
    state["now"] = switches.Switches(terminal=True)
    assert "terminal AÇIK" in tray._title(snap)
    items = {i.text: i for i in tray._build_menu().items}
    assert items["Telefondan terminal"].checked and not items["Telefondan dosya yazma"].checked
