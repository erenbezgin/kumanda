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
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .identity import TailscaleGuard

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


class TailscaleTaggedError(TailscaleError):
    """This machine is a tagged Tailscale device and no allowed_logins are configured."""


DEFAULT_RETRY_INTERVAL = 15.0
DEFAULT_WATCH_INTERVAL = 60.0
SHUTDOWN_JOIN_SECONDS = 30.0
_FRAC_OVER_6 = re.compile(r"(\.\d{6})\d+")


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
class TailscalePeer:
    """One other device in ``tailscale status --json`` (the ``Peer`` map)."""

    host_name: str
    dns_name: str = ""
    os: str = ""
    online: bool = False
    last_seen: datetime | None = None
    login: str | None = None

    @property
    def display_name(self) -> str:
        if self.host_name:
            return self.host_name
        if self.dns_name:
            return self.dns_name.split(".", 1)[0]
        return "bilinmeyen cihaz"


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
    peers: tuple[TailscalePeer, ...] = ()

    @property
    def version_tuple(self) -> tuple[int, ...]:
        match = re.match(r"(\d+)\.(\d+)", self.version)
        return (int(match.group(1)), int(match.group(2))) if match else ()


def _parse_iso_timestamp(value: Any) -> datetime | None:
    """Parse a Tailscale RFC 3339 timestamp (may include nanoseconds); None for empty/zero times."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    text = _FRAC_OVER_6.sub(r"\1", text)
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.year <= 1:  # Go's zero time.Time ("0001-01-01T00:00:00Z")
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _user_login(users: Mapping[str, Any], user_id: Any) -> str | None:
    user = users.get(str(user_id)) if user_id is not None else None
    if isinstance(user, Mapping) and isinstance(user.get("LoginName"), str):
        # Tagged machines belong to "tagged-devices", not to a person.
        return user["LoginName"] if "@" in user["LoginName"] else None
    return None


def parse_status(data: Mapping[str, Any]) -> TailscaleStatus:
    """The parts of ``tailscale status --json`` the bridge needs."""
    self_node = data.get("Self") if isinstance(data.get("Self"), Mapping) else {}
    dns_name = str(self_node.get("DNSName") or "").rstrip(".").lower()
    users = data.get("User") if isinstance(data.get("User"), Mapping) else {}
    login = _user_login(users, self_node.get("UserID"))
    tailnet = data.get("CurrentTailnet") if isinstance(data.get("CurrentTailnet"), Mapping) else {}
    magic_dns = bool(tailnet.get("MagicDNSEnabled")) if tailnet else bool(data.get("MagicDNSSuffix"))
    certs = data.get("CertDomains") if isinstance(data.get("CertDomains"), list) else []
    ips = self_node.get("TailscaleIPs") or data.get("TailscaleIPs") or []
    raw_peers = data.get("Peer") if isinstance(data.get("Peer"), Mapping) else {}
    peers: list[TailscalePeer] = []
    for entry in raw_peers.values():
        if not isinstance(entry, Mapping):
            continue
        peers.append(
            TailscalePeer(
                host_name=str(entry.get("HostName") or "").strip(),
                dns_name=str(entry.get("DNSName") or "").rstrip(".").lower(),
                os=str(entry.get("OS") or "").strip().lower(),
                online=bool(entry.get("Online")),
                last_seen=_parse_iso_timestamp(entry.get("LastSeen")),
                login=_user_login(users, entry.get("UserID")),
            )
        )
    return TailscaleStatus(
        backend_state=str(data.get("BackendState") or ""),
        version=str(data.get("Version") or ""),
        dns_name=dns_name,
        login=login,
        cert_domains=tuple(str(c).rstrip(".").lower() for c in certs if c),
        magic_dns=magic_dns,
        tailscale_ips=tuple(str(ip) for ip in ips if ip),
        auth_url=str(data.get("AuthURL") or ""),
        peers=tuple(peers),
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
    require_login: bool = False,
) -> ServeHandle:
    """Check Tailscale and publish ``http://127.0.0.1:<local_port>`` on ``https_port``."""
    status = wait_until_running(cli, wait_seconds, sleep=sleep)
    check_ready(status)
    if require_login and not status.login:
        resolve_allowed_logins(None, ())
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


def resolve_allowed_logins(handle_login: str | None, configured: Sequence[str]) -> tuple[str, ...]:
    """Allowed Tailscale accounts for this bridge; raises :class:`TailscaleTaggedError` if none known."""
    logins = tuple(configured) or ((handle_login,) if handle_login else ())
    if not logins:
        raise TailscaleTaggedError(
            "Bu bilgisayar bir kişiye değil, etiketli (tagged) bir Tailscale cihazına ait; kimin "
            "bağlanabileceği bilinmiyor.\n"
            'Düzeltme: config.toml\'da [tailscale] allowed_logins = ["ben@gmail.com"] gibi hesabınızı yazın.'
        )
    return logins


class TailscaleManager:
    """Publishes ``tailscale serve`` without blocking startup and keeps the mapping alive.

    ``start()`` makes one non-blocking attempt. A tagged machine with no known
    login raises :class:`TailscaleTaggedError` right away. Any other
    :class:`TailscaleError` is logged once and retried in a background thread
    while the local port serves immediately and the Tailscale port stays fail
    closed until setup succeeds and allowed logins are known. Once published,
    the thread checks periodically that the serve slot still points at us and
    restores it if free, never touching another mapping.
    """

    def __init__(
        self,
        *,
        guard: TailscaleGuard,
        https_port: int,
        local_port: int,
        allowed_logins: Sequence[str] = (),
        cli_path: str | None = None,
        cli_factory: Callable[[], TailscaleCli] | None = None,
        setup_fn: Callable[..., ServeHandle] = setup_serve,
        retry_interval: float = DEFAULT_RETRY_INTERVAL,
        watch_interval: float = DEFAULT_WATCH_INTERVAL,
        shutdown_timeout: float = SHUTDOWN_JOIN_SECONDS,
    ):
        self.guard = guard
        self.https_port = https_port
        self.local_port = local_port
        self.allowed_logins = tuple(allowed_logins)
        self._cli_factory = cli_factory or (lambda: TailscaleCli(find_tailscale(cli_path)))
        self._setup_fn = setup_fn
        self.retry_interval = retry_interval
        self.watch_interval = watch_interval
        self.shutdown_timeout = shutdown_timeout
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._handle: ServeHandle | None = None
        self._closed = False
        self._thread: threading.Thread | None = None
        self._last_error: str | None = None

    @property
    def https_url(self) -> str | None:
        with self._lock:
            return self._handle.https_url if self._handle is not None else None

    def _log_problem(self, message: str, *, initial: bool = False) -> None:
        if message == self._last_error:
            return
        self._last_error = message
        if initial:
            log.warning(
                "Tailscale henüz hazır değil, yerel porttan devam ediliyor "
                "(her %.0f sn'de bir tekrar denenecek):\n%s",
                self.retry_interval,
                message,
            )
        else:
            log.warning("Tailscale sorunu:\n%s", message)

    def _try_publish(self) -> bool:
        cli = self._cli_factory()
        if self._setup_fn is setup_serve:
            handle = setup_serve(
                cli,
                https_port=self.https_port,
                local_port=self.local_port,
                wait_seconds=0.0,
                require_login=not self.allowed_logins,
            )
        else:
            handle = self._setup_fn(cli, https_port=self.https_port, local_port=self.local_port, wait_seconds=0.0)
        try:
            logins = resolve_allowed_logins(handle.login, self.allowed_logins)
        except TailscaleTaggedError:
            handle.close()
            raise
        with self._lock:
            if self._closed or self._stop.is_set():
                abandoned: ServeHandle | None = handle
            else:
                self._handle = handle
                self.guard.allow(logins)
                abandoned = None
        if abandoned is not None:
            abandoned.close()
            return True
        self._last_error = None
        host = handle.https_url.split("://", 1)[1].rstrip("/")
        log.info("Tailscale: %s (wss://%s/ws) → 127.0.0.1:%s; izinli hesaplar: %s",
                 handle.https_url, host, self.local_port, ", ".join(logins))
        return True

    def _check_serve(self) -> None:
        with self._lock:
            handle = self._handle
        if handle is None or self._stop.is_set():
            return
        try:
            slot = serve_slot(handle.cli.serve_config(), handle.https_port, handle.target)
            if slot.state == "ours":
                self._last_error = None
                return
            if slot.state == "taken":
                self._log_problem(
                    f"Tailscale'de https {handle.https_port} portu artık başka bir serve ayarına ait "
                    f"({slot.detail}); dokunulmadı."
                )
                return
            if self._stop.is_set():
                return
            handle.cli.serve_add(handle.https_port, handle.target)
            if self._stop.is_set():
                # Shutdown began while serve_add was running; undo if close() already ran.
                if handle.closed and serve_slot(handle.cli.serve_config(), handle.https_port, handle.target).state == "ours":
                    handle.cli.serve_remove(handle.https_port)
                return
            if serve_slot(handle.cli.serve_config(), handle.https_port, handle.target).state != "ours":
                self._log_problem(
                    f"tailscale serve ayarı yenilendi ama 'tailscale serve status' onu göstermiyor "
                    f"(https {handle.https_port})."
                )
                return
            self._last_error = None
            log.info("tailscale serve ayarı yeniden eklendi (https %s → %s)", handle.https_port, handle.target)
        except TailscaleError as e:
            self._log_problem(str(e))

    def start(self) -> None:
        """Make one non-blocking attempt, then start the retry/watchdog thread."""
        try:
            self._try_publish()
        except TailscaleTaggedError:
            raise
        except TailscaleError as e:
            self._log_problem(str(e), initial=True)
        with self._lock:
            if self._closed or self._stop.is_set():
                return
            self._thread = threading.Thread(target=self._run, name="tailscale-serve", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                published = self._handle is not None
            delay = self.watch_interval if published else self.retry_interval
            if self._stop.wait(delay):
                return
            if published:
                self._check_serve()
            else:
                try:
                    self._try_publish()
                except TailscaleTaggedError as e:
                    log.error("Tailscale kullanılamıyor:\n%s", e)
                    return
                except TailscaleError as e:
                    self._log_problem(str(e))

    def close(self) -> None:
        """Stop the background thread, fail the guard closed and remove the serve mapping."""
        self._stop.set()
        with self._lock:
            self._closed = True
            self.guard.close()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=self.shutdown_timeout)
        with self._lock:
            handle, self._handle = self._handle, None
        if handle is not None:
            handle.close()
