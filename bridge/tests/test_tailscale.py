"""tailscale serve setup against a fake tailscale CLI (no Tailscale needed)."""

import json

import pytest

from kumanda_bridge.tailscale import (
    CommandResult,
    ServeHandle,
    TailscaleCli,
    TailscaleError,
    TailscaleNotRunning,
    check_ready,
    find_tailscale,
    parse_status,
    serve_slot,
    setup_serve,
)

DNS = "masaustu.tail1234.ts.net"
TARGET = "http://127.0.0.1:8766"


def status_json(state="Running", *, version="1.76.1-t1234abcd", magic=True, certs=(DNS,), user="ben@gmail.com",
                auth_url=""):
    """Shaped like `tailscale status --json` from Tailscale 1.76 on Windows (peers trimmed)."""
    return {
        "Version": version,
        "TUN": True,
        "BackendState": state,
        "HaveNodeKey": True,
        "AuthURL": auth_url,
        "TailscaleIPs": ["100.101.102.103", "fd7a:115c:a1e0::1"],
        "Self": {
            "ID": "nXXXX", "HostName": "MASAUSTU", "DNSName": DNS.upper() + ".", "OS": "windows",
            "UserID": 4242, "TailscaleIPs": ["100.101.102.103", "fd7a:115c:a1e0::1"], "Online": True,
        },
        "Health": [],
        "MagicDNSSuffix": "tail1234.ts.net",
        "CurrentTailnet": {"Name": user, "MagicDNSSuffix": "tail1234.ts.net", "MagicDNSEnabled": magic},
        "CertDomains": list(certs),
        "Peer": {},
        "User": {"4242": {"ID": 4242, "LoginName": user, "DisplayName": "Ben", "ProfilePicURL": ""}},
    }


def web(port=443, proxy=TARGET, path="/"):
    return {"TCP": {str(port): {"HTTPS": True}},
            "Web": {f"{DNS}:{port}": {"Handlers": {path: {"Proxy": proxy}}}}}


class FakeTailscale:
    """Answers the CLI calls the bridge makes and remembers the serve config."""

    def __init__(self, status=None, serve=None):
        self.status = status_json() if status is None else status
        self.serve = {} if serve is None else serve
        self.calls = []
        self.fail = {}  # first argument after the exe → CommandResult

    def __call__(self, args, timeout):
        assert args[0] == "tailscale.exe"
        rest = args[1:]
        self.calls.append(rest)
        key = " ".join(rest)
        for prefix, result in self.fail.items():
            if key.startswith(prefix):
                return result
        if rest == ["status", "--json"]:
            if isinstance(self.status, CommandResult):
                return self.status
            return CommandResult(0, json.dumps(self.status))
        if rest == ["serve", "status", "--json"]:
            return CommandResult(0, json.dumps(self.serve) if self.serve else "{}\n")
        if rest[:2] == ["serve", "--bg"]:
            port = int(rest[2].split("=")[1])
            self.serve = web(port, rest[3])
            return CommandResult(0, f"Available within your tailnet:\n\nhttps://{DNS}/\n|-- proxy {rest[3]}\n")
        if rest[0] == "serve" and rest[-1] == "off":
            self.serve = {}
            return CommandResult(0, "")
        raise AssertionError(f"unexpected call {rest}")


@pytest.fixture
def fake():
    return FakeTailscale()


def cli(fake):
    return TailscaleCli("tailscale.exe", run=fake)


# ------------------------------------------------------------------ discovery


def test_find_prefers_config_then_path_then_program_files(tmp_path):
    exe = tmp_path / "Tailscale" / "tailscale.exe"
    exe.parent.mkdir()
    exe.write_text("")
    assert find_tailscale(str(exe), which=lambda _: None) == str(exe)
    assert find_tailscale(None, which=lambda _: "C:/bin/tailscale.exe") == "C:/bin/tailscale.exe"
    assert find_tailscale(None, env={"ProgramFiles": str(tmp_path)}, which=lambda _: None) == str(exe)


def test_missing_cli_explains_how_to_install(tmp_path):
    with pytest.raises(TailscaleError, match="Tailscale'i kurun"):
        find_tailscale(None, env={"ProgramFiles": str(tmp_path)}, which=lambda _: None)
    with pytest.raises(TailscaleError, match="cli_path bulunamadı"):
        find_tailscale(str(tmp_path / "nope.exe"))


# --------------------------------------------------------------------- status


def test_status_is_parsed():
    status = parse_status(status_json())
    assert status.backend_state == "Running"
    assert status.dns_name == DNS  # lower case, no trailing dot
    assert status.login == "ben@gmail.com"
    assert status.cert_domains == (DNS,)
    assert status.magic_dns
    assert status.version_tuple == (1, 76)
    check_ready(status)


def test_tagged_machine_has_no_login():
    assert parse_status(status_json(user="tagged-devices")).login is None


@pytest.mark.parametrize("status, match", [
    (status_json("NeedsLogin", auth_url="https://login.tailscale.com/a/abc"), "giriş yapılmamış.*login.tailscale.com/a/abc"),
    (status_json("NeedsMachineAuth"), "onayı bekliyor"),
    (status_json("Stopped"), "Connect"),
    (status_json("Starting"), "hazır değil"),
    (status_json(version="1.50.1"), "çok eski"),
    (status_json(magic=False), "MagicDNS"),
    (status_json(certs=()), "Enable HTTPS"),
])
def test_unready_tailscale_says_how_to_fix_it(status, match):
    with pytest.raises(TailscaleError, match=match):
        check_ready(parse_status(status))


def test_daemon_not_running_is_its_own_error(fake):
    fake.status = CommandResult(1, "", "failed to connect to local Tailscale service; is Tailscale running?")
    with pytest.raises(TailscaleNotRunning, match="Tailscale uygulamasını başlatın"):
        cli(fake).status()


def test_access_denied_names_the_windows_user(fake):
    fake.status = CommandResult(1, "", "Access denied: watch access denied")
    with pytest.raises(TailscaleError, match="Windows kullanıcısı"):
        cli(fake).status()


def test_garbage_output_is_an_error(fake):
    fake.status = CommandResult(0, "not json")
    with pytest.raises(TailscaleError, match="okunamadı"):
        cli(fake).status()


# ---------------------------------------------------------------- serve config


def test_serve_slot_states():
    assert serve_slot({}, 443, TARGET).state == "free"
    assert serve_slot(web(), 443, TARGET).state == "ours"
    assert serve_slot(web(proxy="http://localhost:8766/"), 443, TARGET).state == "ours"
    assert serve_slot(web(8443), 443, TARGET).state == "free"
    taken = serve_slot(web(proxy="http://127.0.0.1:3000"), 443, TARGET)
    assert taken.state == "taken" and "3000" in taken.detail
    assert serve_slot(web(path="/api"), 443, TARGET).state == "taken"
    assert serve_slot({"TCP": {"443": {"TCPForward": "127.0.0.1:22"}}}, 443, TARGET).state == "taken"


def test_setup_adds_the_mapping_and_close_removes_it(fake):
    handle = setup_serve(cli(fake), https_port=443, local_port=8766)
    assert ["serve", "--bg", "--https=443", TARGET] in fake.calls
    assert handle.added and handle.https_url == f"https://{DNS}/"
    assert handle.login == "ben@gmail.com"
    handle.close()
    assert fake.calls[-1] == ["serve", "--https=443", "off"]
    assert fake.serve == {}
    calls = len(fake.calls)
    handle.close()  # twice is harmless
    assert len(fake.calls) == calls


def test_other_https_port_shows_up_in_the_url(fake):
    handle = setup_serve(cli(fake), https_port=8443, local_port=8766)
    assert handle.https_url == f"https://{DNS}:8443/"


def test_leftover_mapping_from_a_crash_is_adopted(fake):
    fake.serve = web()
    handle = setup_serve(cli(fake), https_port=443, local_port=8766)
    assert not any(c[:2] == ["serve", "--bg"] for c in fake.calls)
    assert handle.added  # removed on exit like our own
    handle.close()
    assert fake.serve == {}


def test_someone_elses_mapping_is_never_touched(fake):
    fake.serve = web(proxy="http://127.0.0.1:3000")
    with pytest.raises(TailscaleError, match="https_port = 8443"):
        setup_serve(cli(fake), https_port=443, local_port=8766)
    assert not any(c[-1] == "off" or c[:2] == ["serve", "--bg"] for c in fake.calls)


def test_close_leaves_a_mapping_that_was_changed_meanwhile(fake):
    handle = setup_serve(cli(fake), https_port=443, local_port=8766)
    fake.serve = web(proxy="http://127.0.0.1:3000")
    handle.close()
    assert fake.calls[-1] == ["serve", "status", "--json"]


def test_close_does_nothing_when_we_did_not_add_it(fake):
    handle = ServeHandle(cli(fake), 443, TARGET, DNS, None, added=False)
    handle.close()
    assert fake.calls == []


def test_serve_needing_enablement_shows_the_link(fake):
    fake.fail["serve --bg"] = CommandResult(
        -1, "Serve is not enabled on your tailnet.\nTo enable, visit:\n\n https://login.tailscale.com/f/serve?node=n123\n",
        timed_out=True)
    with pytest.raises(TailscaleError, match=r"login\.tailscale\.com/f/serve\?node=n123"):
        setup_serve(cli(fake), https_port=443, local_port=8766)


def test_serve_failure_is_reported_with_output(fake):
    fake.fail["serve --bg"] = CommandResult(1, "", "error: something broke")
    with pytest.raises(TailscaleError, match="something broke"):
        setup_serve(cli(fake), https_port=443, local_port=8766)


def test_mapping_missing_after_add_is_an_error(fake):
    fake.fail["serve --bg"] = CommandResult(0, "ok")  # claims success, changes nothing
    with pytest.raises(TailscaleError, match="göstermiyor"):
        setup_serve(cli(fake), https_port=443, local_port=8766)


def test_unready_tailscale_stops_setup_before_serve(fake):
    fake.status = status_json(certs=())
    with pytest.raises(TailscaleError, match="HTTPS"):
        setup_serve(cli(fake), https_port=443, local_port=8766)
    assert fake.calls == [["status", "--json"]]


# ------------------------------------------------------------------ waiting at logon


def test_setup_waits_for_tailscale_to_start(fake):
    answers = [CommandResult(1, "", "failed to connect to local Tailscale service"),
               CommandResult(0, json.dumps(status_json("Starting"))),
               CommandResult(0, json.dumps(status_json()))]
    calls = {"n": 0}
    original = fake.__call__

    def run(args, timeout):
        if args[1:] == ["status", "--json"]:
            calls["n"] += 1
            return answers.pop(0)
        return original(args, timeout)

    slept = []
    handle = setup_serve(TailscaleCli("tailscale.exe", run=run), https_port=443, local_port=8766,
                         wait_seconds=60, sleep=slept.append)
    assert calls["n"] == 3 and len(slept) == 2
    assert handle.dns_name == DNS


def test_waiting_gives_up_with_the_last_problem(fake):
    fake.status = CommandResult(1, "", "failed to connect to local Tailscale service")
    with pytest.raises(TailscaleNotRunning):
        setup_serve(cli(fake), https_port=443, local_port=8766, wait_seconds=0, sleep=lambda _: None)


def test_logged_out_does_not_wait(fake):
    fake.status = status_json("NeedsLogin")
    slept = []
    with pytest.raises(TailscaleError, match="giriş"):
        setup_serve(cli(fake), https_port=443, local_port=8766, wait_seconds=60, sleep=slept.append)
    assert slept == []
