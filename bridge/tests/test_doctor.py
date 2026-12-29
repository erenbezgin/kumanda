"""Tests for `python -m kumanda_bridge doctor [--json]` (fakes only, fast)."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from kumanda_bridge import __main__ as cli_mod
from kumanda_bridge import autostart, doctor
from kumanda_bridge.doctor import (
    ERROR,
    OK,
    SKIP,
    WARN,
    CheckResult,
    HealthResult,
    find_commented_allowed_roots,
    format_json,
    format_text,
    has_errors,
    parse_powercfg_sleep,
    probe_local_health,
    run_doctor,
)
from kumanda_bridge.security import TOKEN_FILE_NAME, load_or_create_token
from kumanda_bridge.tailscale import CommandResult, TailscaleError

DNS = "pc.tail1234.ts.net"
NOW = datetime(2026, 12, 29, 20, 0, 0, tzinfo=timezone.utc)

POWERCFG_EN_ZERO = """\
Power Scheme GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Balanced)
  Subgroup GUID: 238c9fa8-0aad-41ed-83f4-97be242c8f20  (Sleep)
    Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (Sleep after)
      Minimum Possible Setting: 0x00000000
      Maximum Possible Setting: 0xffffffff
      Possible Settings increment: 0x00000001
      Possible Settings units: Seconds
    Current AC Power Setting Index: 0x00000000
    Current DC Power Setting Index: 0x00000000
"""

POWERCFG_TR_NONZERO = """\
G\ufffd\ufffd D\ufffdzeni GUID'si: 381b4222-f694-41f0-9685-ff5bb260df2e  (Dengeli)
  Alt Grup GUID'si: 238c9fa8-0aad-41ed-83f4-97be242c8f20  (Uyku)
    G\ufffd\ufffd Ayar\ufffd GUID'si: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (\ufffdu kadar sonra uykuya ge\ufffd)
      En Az Olas\ufffd Ayar: 0x00000000
      En \ufffdok Olas\ufffd Ayar: 0xffffffff
      Olas\ufffd Ayar art\ufffd\ufffd\ufffd: 0x00000001
      Olas\ufffd Ayar birimleri: Saniye
    Ge\ufffderli AC G\ufffd\ufffd Ayar\ufffd Dizini: 0x00000708
    Ge\ufffderli DC G\ufffd\ufffd Ayar\ufffd Dizini: 0x00000258
"""

POWERCFG_DE = """\
Energieschema-GUID: 381b4222-f694-41f0-9685-ff5bb260df2e  (Ausbalanciert)
  Untergruppen-GUID: 238c9fa8-0aad-41ed-83f4-97be242c8f20  (Energie sparen)
    Energieeinstellungs-GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da  (Deaktivierung nach)
      Minimale Einstellung: 0x00000000
      Maximale Einstellung: 0xffffffff
      Schrittweite: 0x00000001
      Einheit: Sekunden
    Aktueller Index f\u00fcr Netzbetrieb: 0x00000e10
    Aktueller Index f\u00fcr Gleichstrombetrieb: 0x0000012c
"""


def _status_payload(
    *,
    state="Running",
    version="1.76.1",
    magic=True,
    certs=(DNS,),
    user="user@example.com",
    auth_url="",
    peers=None,
):
    if peers is None:
        peers = {
            "nodekey:android": {
                "HostName": "phone-1",
                "DNSName": "phone-1.tail1234.ts.net.",
                "OS": "android",
                "UserID": 1001,
                "Online": True,
                "LastSeen": "2026-12-29T19:59:00Z",
            }
        }
    return {
        "Version": version,
        "BackendState": state,
        "AuthURL": auth_url,
        "Self": {
            "HostName": "PC",
            "DNSName": DNS + ".",
            "OS": "windows",
            "UserID": 1001,
            "TailscaleIPs": ["100.64.0.1"],
            "Online": True,
        },
        "CurrentTailnet": {"Name": user, "MagicDNSSuffix": "tail1234.ts.net", "MagicDNSEnabled": magic},
        "CertDomains": list(certs),
        "Peer": peers,
        "User": {"1001": {"ID": 1001, "LoginName": user}},
    }


def _serve_payload(port=443, proxy="http://127.0.0.1:8766"):
    return {
        "TCP": {str(port): {"HTTPS": True}},
        "Web": {f"{DNS}:{port}": {"Handlers": {"/": {"Proxy": proxy}}}},
    }


class FakeEnv:
    """All injectable fakes for `run_doctor`, defaulting to a fully healthy system."""

    def __init__(self, tmp_path: Path):
        self.install_dir = tmp_path / "bridge"
        self.install_dir.mkdir()
        self.project_dir = tmp_path / "projects"
        self.project_dir.mkdir()
        scripts = self.install_dir / ".venv" / "Scripts"
        scripts.mkdir(parents=True)
        self.python_exe = scripts / "python.exe"
        self.pythonw_exe = scripts / "pythonw.exe"
        self.python_exe.write_text("", encoding="utf-8")
        self.pythonw_exe.write_text("", encoding="utf-8")

        self.config_path = self.install_dir / "config.toml"
        self.write_config(f"allowed_roots = ['{self.project_dir}']\n")
        self.token, _ = load_or_create_token(self.install_dir / ".data")

        self.health = HealthResult(True, 200, {"ok": True, "name": "kumanda-bridge", "version": "0.1.0"})
        self.ts_exe: str | Exception = r"C:\Program Files\Tailscale\tailscale.exe"
        self.ts_status: dict | CommandResult = _status_payload()
        self.ts_serve: dict | CommandResult = _serve_payload()
        self.ts_calls: list[list[str]] = []

        self.task_xml: str | None = autostart.task_xml(
            user=r"PC\User",
            command=str(self.pythonw_exe),
            arguments="-m kumanda_bridge --tailscale",
            workdir=str(self.install_dir),
        )
        self.schtasks_calls: list[list[str]] = []
        self.powercfg_result = CommandResult(0, POWERCFG_EN_ZERO)
        self.powercfg_calls: list[list[str]] = []
        self.is_windows = True
        self.now = NOW

    def write_config(self, text: str) -> None:
        self.config_path.write_text(text, encoding="utf-8")

    def find_ts(self, configured: str | None) -> str:
        if isinstance(self.ts_exe, Exception):
            raise self.ts_exe
        return self.ts_exe

    def run_ts(self, args: list[str], timeout: float) -> CommandResult:
        rest = args[1:]
        self.ts_calls.append(rest)
        if rest == ["status", "--json"]:
            if isinstance(self.ts_status, CommandResult):
                return self.ts_status
            return CommandResult(0, json.dumps(self.ts_status))
        if rest == ["serve", "status", "--json"]:
            if isinstance(self.ts_serve, CommandResult):
                return self.ts_serve
            return CommandResult(0, json.dumps(self.ts_serve))
        raise AssertionError(f"doctor must not run mutating tailscale command: {rest}")

    def run_schtasks(self, args: list[str], timeout: float) -> CommandResult:
        self.schtasks_calls.append(args)
        assert args[:2] == ["schtasks", "/Query"] and "/XML" in args
        if self.task_xml is None:
            return CommandResult(1, "", "ERROR: The system cannot find the file specified.")
        return CommandResult(0, self.task_xml)

    def run_powercfg(self, args: list[str], timeout: float) -> CommandResult:
        self.powercfg_calls.append(args)
        assert args[:2] == ["powercfg", "/q"]
        return self.powercfg_result

    def run(self, **overrides) -> list[CheckResult]:
        kwargs = dict(
            config_path=self.config_path,
            install_dir=self.install_dir,
            python_exe=str(self.python_exe),
            is_windows=self.is_windows,
            probe_health=lambda host, port: self.health,
            find_tailscale_fn=self.find_ts,
            run_tailscale=self.run_ts,
            run_schtasks=self.run_schtasks,
            run_powercfg=self.run_powercfg,
            now=lambda: self.now,
        )
        kwargs.update(overrides)
        return run_doctor(**kwargs)


def _by_id(checks: list[CheckResult]) -> dict[str, CheckResult]:
    return {c.id: c for c in checks}


# --------------------------------------------------------------- happy path


def test_all_healthy_checks_pass_and_json_matches_schema(tmp_path):
    env = FakeEnv(tmp_path)
    checks = env.run()
    assert [c.id for c in checks] == [
        "config",
        "allowed_roots",
        "token",
        "local_port",
        "tailscale_cli",
        "tailscale_status",
        "tailscale_https",
        "tailscale_serve",
        "android_peer",
        "autostart",
        "sleep",
    ]
    assert all(c.status == OK for c in checks)
    assert not has_errors(checks)

    data = json.loads(format_json(checks))
    assert len(data) == len(checks)
    for item in data:
        assert set(item.keys()) == {"id", "status", "title", "detail", "fix"}
        assert item["status"] == OK

    text = format_text(checks)
    assert "[tamam]" in text and "11 tamam" in text
    assert env.token not in text and env.token not in format_json(checks)
    # Read-only guarantee: only query commands ran.
    assert env.ts_calls == [["status", "--json"], ["serve", "status", "--json"]]


# --------------------------------------------------------------- config & roots


def test_missing_config_never_creates_file_and_keeps_independent_checks_running(tmp_path):
    env = FakeEnv(tmp_path)
    missing = tmp_path / "does-not-exist.toml"
    checks = env.run(config_path=missing)
    by_id = _by_id(checks)

    assert not missing.exists()  # doctor must never create config.toml
    assert has_errors(checks)
    assert by_id["config"].status == ERROR
    assert by_id["allowed_roots"].status == SKIP
    assert by_id["token"].status == SKIP
    assert by_id["local_port"].status == SKIP
    assert by_id["tailscale_serve"].status == SKIP
    # Independent links still ran and succeeded.
    for independent in ("tailscale_cli", "tailscale_status", "tailscale_https", "android_peer", "autostart", "sleep"):
        assert by_id[independent].status == OK
    assert "[atlandı]" in format_text(checks)


def test_invalid_toml_and_invalid_config_values(tmp_path):
    env = FakeEnv(tmp_path)
    env.write_config("allowed_roots = [unclosed\n")
    assert _by_id(env.run())["config"].status == ERROR

    env.write_config("[tailscale]\nhttps_port = 999\n")
    res = _by_id(env.run())["config"]
    assert res.status == ERROR and "https_port" in res.detail


def test_allowed_roots_detects_commented_assignment_empty_nested_and_missing(tmp_path):
    env = FakeEnv(tmp_path)

    # Commented-out allowed_roots (real fault #3) with empty active list.
    env.write_config('# allowed_roots = ["C:/projects"]\nallowed_roots = []\n')
    res = _by_id(env.run())["allowed_roots"]
    assert res.status == ERROR
    assert "yorum" in res.detail and "1." in res.detail
    assert "#" in res.fix

    # Plain empty list without a commented assignment.
    env.write_config("# normal comment mentioning allowed_roots\nallowed_roots = []\n")
    res = _by_id(env.run())["allowed_roots"]
    assert res.status == ERROR and "yorum" not in res.detail

    # Accidentally placed inside a [section].
    env.write_config(f"[server]\nport = 8765\nallowed_roots = ['{env.project_dir}']\n")
    res = _by_id(env.run())["allowed_roots"]
    assert res.status == ERROR and "[server]" in res.detail

    # Missing folder listed alongside an existing one.
    gone = tmp_path / "removed-folder"
    env.write_config(f"allowed_roots = ['{env.project_dir}', '{gone}']\n")
    res = _by_id(env.run())["allowed_roots"]
    assert res.status == ERROR and "removed-folder" in res.detail

    # Active valid roots + commented example line is OK.
    env.write_config(f"# allowed_roots = ['C:/example']\nallowed_roots = ['{env.project_dir}']\n")
    assert _by_id(env.run())["allowed_roots"].status == OK


def test_find_commented_allowed_roots_ignores_empty_and_prose():
    text = "# allowed_roots = []\n# about allowed_roots here\n## allowed_roots = ['D:\\code']\n"
    assert find_commented_allowed_roots(text) == [3]


# --------------------------------------------------------------- token & local port


def test_token_missing_or_corrupt_and_never_printed(tmp_path):
    env = FakeEnv(tmp_path)
    token_file = env.install_dir / ".data" / TOKEN_FILE_NAME
    token_file.write_text("too-short", encoding="utf-8")
    assert _by_id(env.run())["token"].status == ERROR

    token_file.unlink()
    res = _by_id(env.run())["token"]
    assert res.status == ERROR and "bulunamadı" in res.detail


def test_local_port_unreachable_and_wrong_service(tmp_path):
    env = FakeEnv(tmp_path)
    env.health = HealthResult(False, error="Connection refused")
    res = _by_id(env.run())["local_port"]
    assert res.status == ERROR and "yanıt vermiyor" in res.detail

    env.health = HealthResult(True, 200, {"ok": True, "name": "something-else"})
    res = _by_id(env.run())["local_port"]
    assert res.status == ERROR and "kumanda köprüsü değil" in res.detail

    env.health = HealthResult(True, 404, None)
    assert _by_id(env.run())["local_port"].status == ERROR


def test_probe_local_health_against_real_loopback_http():
    payload = {"ok": True, "name": "kumanda-bridge", "version": "0.1.0"}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200 if self.path == "/healthz" else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):  # noqa: A002
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        result = probe_local_health("127.0.0.1", port, timeout=2.0)
        assert result.reachable and result.status_code == 200 and result.body == payload
    finally:
        server.shutdown()
        server.server_close()

    dead = probe_local_health("127.0.0.1", port, timeout=1.0)
    assert not dead.reachable


# --------------------------------------------------------------- Tailscale chain


def test_tailscale_missing_skips_tailscale_chain_but_keeps_autostart_and_sleep(tmp_path):
    env = FakeEnv(tmp_path)
    env.ts_exe = TailscaleError("Tailscale bulunamadı.\nDüzeltme: Tailscale'i kurun.")
    by_id = _by_id(env.run())
    assert by_id["tailscale_cli"].status == ERROR
    assert by_id["tailscale_cli"].fix == "Tailscale'i kurun."
    for skipped in ("tailscale_status", "tailscale_https", "tailscale_serve", "android_peer"):
        assert by_id[skipped].status == SKIP
    assert by_id["autostart"].status == OK and by_id["sleep"].status == OK


@pytest.mark.parametrize("ts_status, match", [
    (CommandResult(1, "", "failed to connect to local Tailscale service"), "servis"),
    (_status_payload(state="NeedsLogin", auth_url="https://login.tailscale.com/a/1"), "giriş"),
    (_status_payload(state="Stopped"), "Stopped"),
    (_status_payload(state="NoState"), "NoState"),
])
def test_tailscale_not_running_skips_dependent_checks(tmp_path, ts_status, match):
    env = FakeEnv(tmp_path)
    env.ts_status = ts_status
    by_id = _by_id(env.run())
    assert by_id["tailscale_cli"].status == OK
    assert by_id["tailscale_status"].status == ERROR and match in by_id["tailscale_status"].detail
    for skipped in ("tailscale_https", "tailscale_serve", "android_peer"):
        assert by_id[skipped].status == SKIP
    assert by_id["autostart"].status == OK


def test_tailscale_old_version_and_tagged_machine_without_allowed_logins(tmp_path):
    env = FakeEnv(tmp_path)
    env.ts_status = _status_payload(version="1.50.0")
    by_id = _by_id(env.run())
    assert by_id["tailscale_status"].status == ERROR and "eski" in by_id["tailscale_status"].detail
    assert by_id["tailscale_https"].status == OK
    assert by_id["tailscale_serve"].status == SKIP
    assert by_id["android_peer"].status == OK

    env.ts_status = _status_payload(user="tagged-devices")
    by_id = _by_id(env.run())
    assert by_id["tailscale_status"].status == ERROR and "allowed_logins" in by_id["tailscale_status"].fix


def test_magicdns_or_https_off_skips_serve_but_still_checks_android_peer(tmp_path):
    env = FakeEnv(tmp_path)
    env.ts_status = _status_payload(magic=False)
    by_id = _by_id(env.run())
    assert by_id["tailscale_https"].status == ERROR and "MagicDNS" in by_id["tailscale_https"].detail
    assert by_id["tailscale_serve"].status == SKIP
    assert by_id["android_peer"].status == OK

    env.ts_status = _status_payload(certs=())
    by_id = _by_id(env.run())
    assert by_id["tailscale_https"].status == ERROR and "HTTPS" in by_id["tailscale_https"].detail
    assert by_id["tailscale_serve"].status == SKIP
    assert by_id["android_peer"].status == OK


def test_tailscale_serve_free_and_taken(tmp_path):
    env = FakeEnv(tmp_path)
    env.ts_serve = {}
    res = _by_id(env.run())["tailscale_serve"]
    assert res.status == ERROR and "yönlendirmesi yok" in res.detail

    env.ts_serve = _serve_payload(proxy="http://127.0.0.1:3000")
    res = _by_id(env.run())["tailscale_serve"]
    assert res.status == ERROR and "3000" in res.detail and "8443" in res.fix


# --------------------------------------------------------------- Android peer


def test_android_peer_missing_and_offline_warning_with_age(tmp_path):
    env = FakeEnv(tmp_path)
    env.ts_status = _status_payload(peers={
        "nodekey:linux": {"HostName": "srv", "OS": "linux", "Online": True},
    })
    assert _by_id(env.run())["android_peer"].status == ERROR

    two_hours_ago = (NOW - timedelta(hours=2, minutes=10)).isoformat().replace("+00:00", "Z")
    env.ts_status = _status_payload(peers={
        "nodekey:phone": {
            "HostName": "phone-1",
            "OS": "android",
            "Online": False,
            "LastSeen": two_hours_ago,
        },
    })
    checks = env.run()
    res = _by_id(checks)["android_peer"]
    assert res.status == WARN
    assert "phone-1" in res.detail and "2 saat önce" in res.detail
    assert "Tailscale" in res.fix
    assert not has_errors(checks)  # offline phone is a warning, not an error


# --------------------------------------------------------------- autostart


def test_autostart_missing_moved_other_install_disabled_and_non_windows(tmp_path):
    env = FakeEnv(tmp_path)

    # Task does not exist.
    env.task_xml = None
    res = _by_id(env.run())["autostart"]
    assert res.status == ERROR and "kurulu değil" in res.detail

    # Moved folder: pythonw.exe and workdir no longer exist on disk (real fault #1).
    moved = tmp_path / "old-location" / "bridge"
    env.task_xml = autostart.task_xml(
        user=r"PC\User",
        command=str(moved / ".venv" / "Scripts" / "pythonw.exe"),
        arguments="-m kumanda_bridge --tailscale",
        workdir=str(moved),
    )
    res = _by_id(env.run())["autostart"]
    assert res.status == ERROR and "komutu diskte bulunamadı" in res.detail and "klasörü diskte bulunamadı" in res.detail

    # Another installation still exists on disk, but is not THIS installation.
    other = tmp_path / "other-copy" / "bridge"
    other_pyw = other / ".venv" / "Scripts" / "pythonw.exe"
    other_pyw.parent.mkdir(parents=True)
    other_pyw.write_text("", encoding="utf-8")
    env.task_xml = autostart.task_xml(
        user=r"PC\User",
        command=str(other_pyw),
        arguments="-m kumanda_bridge --tailscale",
        workdir=str(other),
    )
    res = _by_id(env.run())["autostart"]
    assert res.status == ERROR and "başka bir kuruluma" in res.detail and "bu kuruluma ait değil" in res.detail

    # Disabled task.
    env.task_xml = autostart.task_xml(
        user=r"PC\User",
        command=str(env.pythonw_exe),
        arguments="-m kumanda_bridge --tailscale",
        workdir=str(env.install_dir),
    ).replace("<Enabled>true</Enabled>", "<Enabled>false</Enabled>")
    res = _by_id(env.run())["autostart"]
    assert res.status == ERROR and "devre dışı" in res.detail

    # Non-Windows skips both autostart and sleep.
    env.is_windows = False
    by_id = _by_id(env.run())
    assert by_id["autostart"].status == SKIP and by_id["sleep"].status == SKIP


# --------------------------------------------------------------- powercfg sleep


def test_parse_powercfg_sleep_is_locale_independent():
    assert parse_powercfg_sleep(POWERCFG_EN_ZERO) == (0, 0)
    assert parse_powercfg_sleep(POWERCFG_TR_NONZERO) == (1800, 600)
    assert parse_powercfg_sleep(POWERCFG_DE) == (3600, 300)

    # Full-width colon and trailing unrelated GUID block.
    ja = (
        "Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da\n"
        "      最小：0x00000000\n"
        "      最大：0xffffffff\n"
        "      増分：0x00000001\n"
        "    AC：0x00000384\n"
        "    DC：0x00000000\n"
        "    Power Setting GUID: 99999999-86da-48c5-9fdb-f2b67b1f44da\n"
        "    Other: 0x00009999\n"
    )
    assert parse_powercfg_sleep(ja) == (900, 0)

    # Truncated dump with only Min/Max/Inc must not misread Max/Inc as AC/DC.
    truncated = (
        "Power Setting GUID: 29f6c1db-86da-48c5-9fdb-f2b67b1f44da\n"
        "      Min: 0x00000000\n"
        "      Max: 0xffffffff\n"
        "      Inc: 0x00000001\n"
    )
    assert parse_powercfg_sleep(truncated) is None
    assert parse_powercfg_sleep("unparseable") is None


def test_sleep_is_warning_only_and_never_causes_error(tmp_path):
    env = FakeEnv(tmp_path)
    env.powercfg_result = CommandResult(0, POWERCFG_TR_NONZERO)
    checks = env.run()
    res = _by_id(checks)["sleep"]
    assert res.status == WARN and "30 dk" in res.detail and "10 dk" in res.detail
    assert not has_errors(checks)

    env.powercfg_result = CommandResult(1, "", "powercfg failed")
    checks = env.run()
    assert _by_id(checks)["sleep"].status == WARN
    assert not has_errors(checks)


# --------------------------------------------------------------- CLI integration


def test_cli_doctor_text_json_and_exit_codes(monkeypatch, capsys):
    ok_and_warn = [
        CheckResult("config", OK, "Ayar dosyası", "Okundu."),
        CheckResult("sleep", WARN, "Bilgisayar uyku ayarı", "30 dk", "Uykuyu kapatın."),
    ]
    monkeypatch.setattr(doctor, "run_doctor", lambda **kw: ok_and_warn)

    assert cli_mod.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "[tamam]" in out and "[uyarı]" in out and "Düzeltme: Uykuyu kapatın." in out

    assert cli_mod.main(["doctor", "--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed == [
        {"id": "config", "status": "ok", "title": "Ayar dosyası", "detail": "Okundu.", "fix": ""},
        {"id": "sleep", "status": "warn", "title": "Bilgisayar uyku ayarı", "detail": "30 dk", "fix": "Uykuyu kapatın."},
    ]

    with_err = [*ok_and_warn, CheckResult("token", ERROR, "Erişim token'ı", "Yok.", "Köprüyü başlatın.")]
    monkeypatch.setattr(doctor, "run_doctor", lambda **kw: with_err)
    assert cli_mod.main(["doctor"]) == 1
    assert "[hata]" in capsys.readouterr().out
    assert cli_mod.main(["doctor", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)[-1]["status"] == "error"


def test_installed_app_checks_its_own_startup_entry_without_python_commands(tmp_path):
    env = FakeEnv(tmp_path)
    exe = str(env.python_exe.with_name("kumanda.exe"))

    def check(run_value):
        return _by_id(env.run(packaged=True, python_exe=exe, read_desktop_run=lambda: run_value))["autostart"]

    env.task_xml = None
    assert check(f'"{exe}"').status == OK
    missing = check(None)
    assert missing.status == WARN and "Windows açılınca başlat" in missing.fix
    assert check(r'"C:\baska\kumanda.exe"').status == ERROR
    env.task_xml = FakeEnv(tmp_path / "other").task_xml if (tmp_path / "other").mkdir() is None else None
    both = check(f'"{exe}"')
    assert both.status == WARN and "iki köprü" in both.detail
    assert not any("python -m" in c.fix for c in (missing, both))
