"""`tailscale serve` setup for --tailscale (PLAN.md, AŞAMA 6).

The bridge stays on 127.0.0.1. ``tailscale serve`` publishes a second,
loopback-only listener (``[tailscale] local_port``) inside the tailnet as
``https://<machine>.<tailnet>.ts.net`` with a Tailscale certificate, so no
port is opened to the network. The bridge adds the serve mapping when it
starts and removes it again when it stops.

Every problem is a :class:`TailscaleError` whose message says, in Turkish,
what is wrong and how to fix it.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# `tailscale serve --bg --https=<port> <target>` exists since 1.52.
MIN_VERSION = (1, 52)
ADMIN_DNS_URL = "https://login.tailscale.com/admin/dns"
DOWNLOAD_URL = "https://tailscale.com/download/windows"
COMMAND_TIMEOUT_SECONDS = 20.0
# BackendStates that settle by themselves (tailscaled still starting up).
_TRANSIENT_STATES = frozenset({"", "NoState", "Starting"})
_NOT_RUNNING_HINTS = ("failed to connect", "is tailscale running", "tailscaled", "connection refused",
                      "the system cannot find the file")
_ACCESS_DENIED_HINTS = ("access denied", "access is denied", "permission denied", "operator")
_AUTH_URL = re.compile(r"https://login\.tailscale\.com/\S+")


class TailscaleError(RuntimeError):
    """Tailscale cannot be used; the message explains how to fix it."""


class TailscaleNotRunning(TailscaleError):
    """The CLI cannot reach tailscaled (not started yet, or not installed as a service)."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str = ""
    timed_out: bool = False

    @property
    def output(self) -> str:
        return (self.stdout + "\n" + self.stderr).strip()


Runner = Callable[[list[str], float], CommandResult]


def run_command(args: list[str], timeout: float) -> CommandResult:
    """Run a command without a console window (the bridge may run under pythonw)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(
            args, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, stdin=subprocess.DEVNULL, creationflags=flags, check=False,
        )
    except subprocess.TimeoutExpired as e:
        def text(v: Any) -> str:
            return v.decode("utf-8", "replace") if isinstance(v, bytes) else (v or "")
        return CommandResult(-1, text(e.stdout), text(e.stderr), timed_out=True)
    except OSError as e:
        return CommandResult(-1, "", str(e))
    return CommandResult(done.returncode, done.stdout or "", done.stderr or "")


# ------------------------------------------------------------------ discovery


def candidate_paths(env: Mapping[str, str] | None = None) -> list[Path]:
    env = os.environ if env is None else env
    paths = []
    for var in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)"):
        if env.get(var):
            paths.append(Path(env[var]) / "Tailscale" / "tailscale.exe")
    return list(dict.fromkeys(paths))


def find_tailscale(
    configured: str | None,
    *,
    env: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> str:
    """Path of the tailscale CLI, or a TailscaleError telling how to install it."""
    if configured:
        path = Path(os.path.expandvars(os.path.expanduser(configured)))
        if not path.is_file():
            raise TailscaleError(
                f"tailscale.cli_path bulunamadı: {configured}\n"
                "Düzeltme: config.toml'daki [tailscale] cli_path'i tailscale.exe'nin gerçek yoluna "
                "ayarlayın ya da boş bırakın."
            )
        return str(path)
    found = which("tailscale")
    if found:
        return found
    for candidate in candidate_paths(env):
        if candidate.is_file():
            return str(candidate)
    raise TailscaleError(
        "Tailscale bu bilgisayarda bulunamadı (PATH'te ve C:\\Program Files\\Tailscale\\ içinde "
        "tailscale.exe yok).\n"
        f"Düzeltme: Tailscale'i kurun ({DOWNLOAD_URL}) ve giriş yapın. Başka bir yere kurduysanız "
        "config.toml'da [tailscale] cli_path ile yolunu verin."
    )


# --------------------------------------------------------------------- status


@dataclass(frozen=True)
class TailscaleStatus:
    backend_state: str
    version: str = ""
    dns_name: str = ""
    login: str | None = None
    cert_domains: tuple[str, ...] = ()
    magic_dns: bool = False
    tailscale_ips: tuple[str, ...] = ()
    auth_url: str = ""

    @property
    def version_tuple(self) -> tuple[int, ...]:
        match = re.match(r"(\d+)\.(\d+)", self.version)
        return (int(match.group(1)), int(match.group(2))) if match else ()


def parse_status(data: Mapping[str, Any]) -> TailscaleStatus:
    """The parts of ``tailscale status --json`` the bridge needs."""
    self_node = data.get("Self") if isinstance(data.get("Self"), Mapping) else {}
    dns_name = str(self_node.get("DNSName") or "").rstrip(".").lower()
    login = None
    users = data.get("User") if isinstance(data.get("User"), Mapping) else {}
    user_id = self_node.get("UserID")
    user = users.get(str(user_id)) if user_id is not None else None
    if isinstance(user, Mapping) and isinstance(user.get("LoginName"), str):
        # Tagged machines belong to "tagged-devices", not to a person.
        login = user["LoginName"] if "@" in user["LoginName"] else None
    tailnet = data.get("CurrentTailnet") if isinstance(data.get("CurrentTailnet"), Mapping) else {}
    magic_dns = bool(tailnet.get("MagicDNSEnabled")) if tailnet else bool(data.get("MagicDNSSuffix"))
    certs = data.get("CertDomains") if isinstance(data.get("CertDomains"), list) else []
    ips = self_node.get("TailscaleIPs") or data.get("TailscaleIPs") or []
    return TailscaleStatus(
        backend_state=str(data.get("BackendState") or ""),
        version=str(data.get("Version") or ""),
        dns_name=dns_name,
        login=login,
        cert_domains=tuple(str(c).rstrip(".").lower() for c in certs if c),
        magic_dns=magic_dns,
        tailscale_ips=tuple(str(ip) for ip in ips if ip),
        auth_url=str(data.get("AuthURL") or ""),
    )


def check_ready(status: TailscaleStatus) -> None:
    """Raise with a fix if this machine cannot publish an HTTPS address."""
    state = status.backend_state
    if state in ("NeedsLogin", "NeedsMachineAuth"):
        extra = f" Giriş adresi: {status.auth_url}" if status.auth_url else ""
        what = "giriş yapılmamış" if state == "NeedsLogin" else "cihaz yönetici onayı bekliyor"
        raise TailscaleError(
            f"Tailscale'de {what}.{extra}\n"
            "Düzeltme: görev çubuğundaki Tailscale simgesinden 'Log in' ile giriş yapın "
            "(ya da 'tailscale up'), telefonla aynı hesabı kullanın."
        )
    if state == "Stopped":
        raise TailscaleError(
            "Tailscale kapalı (Disconnected).\n"
            "Düzeltme: görev çubuğundaki Tailscale simgesinden 'Connect' deyin ya da 'tailscale up' çalıştırın."
        )
    if state != "Running":
        raise TailscaleError(
            f"Tailscale hazır değil (durum: {state or 'bilinmiyor'}).\n"
            "Düzeltme: Tailscale uygulamasının açık ve bağlı olduğundan emin olun, sonra köprüyü yeniden başlatın."
        )
    if status.version_tuple and status.version_tuple < MIN_VERSION:
        raise TailscaleError(
            f"Tailscale sürümü çok eski ({status.version}); 'tailscale serve --bg' için en az "
            f"{MIN_VERSION[0]}.{MIN_VERSION[1]} gerekli.\nDüzeltme: Tailscale'i güncelleyin ({DOWNLOAD_URL})."
        )
    if not status.magic_dns or not status.dns_name:
        raise TailscaleError(
            "Tailscale'de MagicDNS kapalı; bu bilgisayarın <makine>.<tailnet>.ts.net adı yok.\n"
            f"Düzeltme: {ADMIN_DNS_URL} sayfasında MagicDNS'i açın."
        )
    if status.dns_name not in status.cert_domains:
        raise TailscaleError(
            "Tailscale'de HTTPS sertifikaları kapalı; tailscale serve https adresi veremez.\n"
            f"Düzeltme: {ADMIN_DNS_URL} sayfasının altındaki 'HTTPS Certificates' bölümünde "
            "'Enable HTTPS' deyin."
        )


# ---------------------------------------------------------------- serve config


@dataclass(frozen=True)
class ServeSlot:
    """What ``tailscale serve`` already does with one HTTPS port."""

    state: str  # "free", "ours" or "taken"
    detail: str = ""


def _same_target(proxy: str, target: str) -> bool:
    def norm(url: str) -> str:
        url = url.strip().lower().rstrip("/")
        if "://" not in url:
            url = "http://" + url
        return url.replace("://localhost:", "://127.0.0.1:")
    return norm(proxy) == norm(target)


def serve_slot(config: Mapping[str, Any], https_port: int, target: str) -> ServeSlot:
    """Look at ``tailscale serve status --json`` for ``https_port``."""
    tcp = config.get("TCP") if isinstance(config.get("TCP"), Mapping) else {}
    web = config.get("Web") if isinstance(config.get("Web"), Mapping) else {}
    handler = tcp.get(str(https_port))
    hosts = {k: v for k, v in web.items() if isinstance(k, str) and k.rsplit(":", 1)[-1] == str(https_port)}
    if handler is None and not hosts:
        return ServeSlot("free")
    if isinstance(handler, Mapping) and (handler.get("TCPForward") or handler.get("TerminateTLS")):
        return ServeSlot("taken", f"TCP yönlendirmesi → {handler.get('TCPForward') or handler.get('TerminateTLS')}")
    proxies: list[str] = []
    for host_config in hosts.values():
        handlers = host_config.get("Handlers") if isinstance(host_config, Mapping) else None
        if not isinstance(handlers, Mapping):
            continue
        for path, h in handlers.items():
            if isinstance(h, Mapping):
                what = h.get("Proxy") or h.get("Path") or (h.get("Text") and "metin") or "?"
                proxies.append(f"{path} → {what}")
                if path != "/" or not h.get("Proxy") or not _same_target(str(h["Proxy"]), target):
                    return ServeSlot("taken", ", ".join(proxies))
    if proxies:
        return ServeSlot("ours", ", ".join(proxies))
    return ServeSlot("taken", "tanınmayan ayar")


# ---------------------------------------------------------------------- the CLI


@dataclass
class TailscaleCli:
    exe: str
    run: Runner = run_command
    timeout: float = COMMAND_TIMEOUT_SECONDS

    def _call(self, *args: str, timeout: float | None = None) -> CommandResult:
        return self.run([self.exe, *args], self.timeout if timeout is None else timeout)

    def _fail(self, what: str, result: CommandResult) -> TailscaleError:
        out = result.output
        low = out.lower()
        if any(hint in low for hint in _NOT_RUNNING_HINTS):
            return TailscaleNotRunning(
                "Tailscale servisine ulaşılamadı (tailscaled çalışmıyor).\n"
                "Düzeltme: Tailscale uygulamasını başlatın (Başlat menüsü → Tailscale) ve bağlanın; "
                "Hizmetler'de 'Tailscale' servisi 'Çalışıyor' olmalı."
            )
        if any(hint in low for hint in _ACCESS_DENIED_HINTS):
            return TailscaleError(
                f"Tailscale bu Windows kullanıcısına izin vermiyor ({what}): {out}\n"
                "Düzeltme: Tailscale'e görev çubuğundaki uygulamadan bu Windows kullanıcısıyla giriş "
                "yapın; köprüyü de aynı kullanıcıyla çalıştırın."
            )
        if result.timed_out:
            return TailscaleError(f"'tailscale {what}' {self.timeout:.0f} saniyede bitmedi. Çıktı: {out or '-'}")
        return TailscaleError(f"'tailscale {what}' başarısız oldu (kod {result.returncode}): {out or '-'}")

    def _json(self, what: str, *args: str) -> dict[str, Any]:
        result = self._call(*args)
        if result.returncode != 0 or result.timed_out:
            raise self._fail(what, result)
        text = result.stdout.strip()
        if not text:
            return {}
        try:
            data = json.loads(text)
        except ValueError as e:
            raise TailscaleError(f"'tailscale {what}' çıktısı okunamadı: {text[:200]}") from e
        if not isinstance(data, dict):
            raise TailscaleError(f"'tailscale {what}' beklenmeyen çıktı verdi: {text[:200]}")
        return data

    def status(self) -> TailscaleStatus:
        return parse_status(self._json("status", "status", "--json"))

    def serve_config(self) -> dict[str, Any]:
        return self._json("serve status", "serve", "status", "--json")

    def serve_add(self, https_port: int, target: str) -> None:
        result = self._call("serve", "--bg", f"--https={https_port}", target)
        url = _AUTH_URL.search(result.output)
        if url and (result.timed_out or result.returncode != 0 or "enable" in result.output.lower()):
            raise TailscaleError(
                "Tailscale bu tailnet'te 'serve' özelliğinin etkinleştirilmesini istiyor.\n"
                f"Düzeltme: {url.group(0)} adresini açıp onaylayın, sonra köprüyü yeniden başlatın."
            )
        if result.returncode != 0 or result.timed_out:
            raise self._fail(f"serve --bg --https={https_port} {target}", result)

    def serve_remove(self, https_port: int) -> None:
        result = self._call("serve", f"--https={https_port}", "off")
        if result.returncode != 0 or result.timed_out:
            raise self._fail(f"serve --https={https_port} off", result)


# ------------------------------------------------------------------ setup/teardown


@dataclass
class ServeHandle:
    """A published bridge; ``close()`` removes the mapping if this run added it."""

    cli: TailscaleCli
    https_port: int
    target: str
    dns_name: str
    login: str | None
    added: bool
    tailscale_ips: tuple[str, ...] = ()
    closed: bool = field(default=False, repr=False)

    @property
    def https_url(self) -> str:
        port = "" if self.https_port == 443 else f":{self.https_port}"
        return f"https://{self.dns_name}{port}/"

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if not self.added:
            return
        try:
            # Only if the slot still points at us: someone may have changed it meanwhile.
            if serve_slot(self.cli.serve_config(), self.https_port, self.target).state != "ours":
                log.info("tailscale serve ayarı değişmiş; dokunulmadı")
                return
            self.cli.serve_remove(self.https_port)
            log.info("tailscale serve ayarı kaldırıldı (https %s)", self.https_port)
        except TailscaleError as e:
            log.warning(
                "tailscale serve ayarı kaldırılamadı: %s\nElle kaldırmak için: tailscale serve --https=%s off",
                e, self.https_port,
            )


def wait_until_running(
    cli: TailscaleCli,
    wait_seconds: float,
    *,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    interval: float = 2.0,
) -> TailscaleStatus:
    """Status once Tailscale settles; at logon tailscaled may still be starting."""
    deadline = clock() + wait_seconds
    logged = False
    while True:
        try:
            status = cli.status()
            if status.backend_state not in _TRANSIENT_STATES:
                return status
            problem: TailscaleError | None = None
        except TailscaleNotRunning as e:
            status, problem = None, e
        if clock() >= deadline:
            if problem is not None:
                raise problem
            assert status is not None
            return status
        if not logged:
            log.info("Tailscale'in hazır olması bekleniyor (en fazla %.0f sn)...", wait_seconds)
            logged = True
        sleep(interval)


def setup_serve(
    cli: TailscaleCli,
    *,
    https_port: int,
    local_port: int,
    wait_seconds: float = 0.0,
    sleep: Callable[[float], None] = time.sleep,
) -> ServeHandle:
    """Check Tailscale and publish ``http://127.0.0.1:<local_port>`` on ``https_port``."""
    status = wait_until_running(cli, wait_seconds, sleep=sleep)
    check_ready(status)
    target = f"http://127.0.0.1:{local_port}"
    slot = serve_slot(cli.serve_config(), https_port, target)
    if slot.state == "taken":
        other = next(p for p in (443, 8443, 10000) if p != https_port)
        raise TailscaleError(
            f"Tailscale'de https {https_port} portu başka bir serve ayarına ait: {slot.detail}\n"
            f"Düzeltme: 'tailscale serve status' ile bakın. O ayar gerekmiyorsa "
            f"'tailscale serve --https={https_port} off' ile kaldırın; gerekiyorsa config.toml'da "
            f"[tailscale] https_port = {other} yapın."
        )
    added = False
    if slot.state == "free":
        cli.serve_add(https_port, target)
        added = True
        if serve_slot(cli.serve_config(), https_port, target).state != "ours":
            raise TailscaleError(
                f"'tailscale serve' ayarı yapıldı ama 'tailscale serve status' onu göstermiyor (https {https_port}).\n"
                "Düzeltme: 'tailscale serve status' çıktısına bakın; Tailscale'i güncelleyip yeniden deneyin."
            )
    else:
        # Left over from a run that did not exit cleanly; it points at us, so adopt it.
        added = True
        log.info("Önceki çalışmadan kalan tailscale serve ayarı kullanılıyor (https %s → %s)", https_port, target)
    return ServeHandle(cli, https_port, target, status.dns_name, status.login, added, status.tailscale_ips)
