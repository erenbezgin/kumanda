"""Read-only diagnostics for the kumanda bridge: ``python -m kumanda_bridge doctor``.

Checks every link in the chain (config, allowed_roots, token, local bridge
port, Tailscale installation/service/HTTPS/serve/Android peer, Windows logon
task, sleep timers) without ever modifying files, services or settings.
All outside access goes through injectable functions so tests use fakes.
"""

from __future__ import annotations

import dataclasses
import http.client
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

if sys.version_info >= (3, 11):
    import tomllib
else:  # Python 3.10
    import tomli as tomllib

from .autostart import TASK_NAME, AutostartError, TaskInfo, query_task
from .config import (
    BRIDGE_DIR,
    DEFAULT_CONFIG_PATH,
    Config,
    ConfigError,
    _expand,
    is_path_allowed,
    normalize_path,
    parse_config,
)
from .security import TOKEN_FILE_NAME, read_token
from .tailscale import (
    ADMIN_DNS_URL,
    DOWNLOAD_URL,
    MIN_VERSION,
    Runner,
    TailscaleCli,
    TailscaleError,
    TailscaleStatus,
    find_tailscale,
    run_command,
    serve_slot,
)

OK = "ok"
WARN = "warn"
ERROR = "error"
SKIP = "skip"
STATUS_LABELS = {
    OK: "tamam",
    WARN: "uyarı",
    ERROR: "hata",
    SKIP: "atlandı",
}

_FIX_SPLIT = re.compile(r"\n\s*Düzeltme:\s*", re.IGNORECASE)
_COMMENTED_ALLOWED_ROOTS = re.compile(r"^\s*#+\s*allowed_roots\s*=(.*)$")
_STANDBYIDLE_GUID = "29f6c1db-86da-48c5-9fdb-f2b67b1f44da"
_HEX_SETTING_LINE = re.compile(r"^(\s*)[^:：\r\n]+[:：]\s*0x([0-9a-fA-F]+)\s*$")
_GUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_POWERCFG_ARGS = ["powercfg", "/q", "SCHEME_CURRENT", "SUB_SLEEP", "STANDBYIDLE"]


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a single diagnostic link."""

    id: str
    status: str  # OK | WARN | ERROR | SKIP
    title: str
    detail: str
    fix: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "status": self.status,
            "title": self.title,
            "detail": self.detail,
            "fix": self.fix,
        }


@dataclass(frozen=True)
class HealthResult:
    """Result of probing ``GET /healthz`` on the local bridge port."""

    reachable: bool
    status_code: int | None = None
    body: dict[str, Any] | None = None
    error: str = ""


HealthProbe = Callable[[str, int], HealthResult]
PathPredicate = Callable[[str | Path], bool]
TaskQuery = Callable[[str], TaskInfo | None]


def _split_fix(message: str, default_fix: str = "") -> tuple[str, str]:
    parts = _FIX_SPLIT.split(message.strip(), maxsplit=1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return message.strip(), default_fix


def _probe_host(host: str) -> str:
    if host in ("0.0.0.0", ""):
        return "127.0.0.1"
    if host == "::":
        return "::1"
    return host


def probe_local_health(host: str, port: int, timeout: float = 3.0) -> HealthResult:
    """GET /healthz on the local bridge port directly (no system proxy)."""
    conn = http.client.HTTPConnection(_probe_host(host), port, timeout=timeout)
    try:
        conn.request("GET", "/healthz")
        resp = conn.getresponse()
        raw = resp.read(4096)
        status_code = resp.status
    except (ConnectionRefusedError, TimeoutError) as e:
        return HealthResult(reachable=False, error=str(e))
    except http.client.HTTPException as e:
        return HealthResult(reachable=True, status_code=None, body=None, error=str(e))
    except OSError as e:
        return HealthResult(reachable=False, error=str(e))
    finally:
        conn.close()
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:
        body = None
    return HealthResult(
        reachable=True,
        status_code=status_code,
        body=body if isinstance(body, dict) else None,
    )


def find_commented_allowed_roots(text: str) -> list[int]:
    """1-based line numbers where a non-empty ``allowed_roots = ...`` sits inside a comment."""
    lines: list[int] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        match = _COMMENTED_ALLOWED_ROOTS.match(line)
        if not match:
            continue
        rhs = match.group(1).split("#", 1)[0].strip()
        if rhs and rhs != "[]":
            lines.append(lineno)
    return lines


def parse_powercfg_sleep(output: str) -> tuple[int, int] | None:
    """Extract ``(ac_seconds, dc_seconds)`` from ``powercfg /q ... STANDBYIDLE`` output.

    Locale-independent: relies only on the STANDBYIDLE GUID, line indentation
    and the hexadecimal ``0x...`` indices rather than localized labels.
    """
    all_lines = output.splitlines()
    start = 0
    for idx, line in enumerate(all_lines):
        if _STANDBYIDLE_GUID in line.lower():
            start = idx + 1
            break
    matches: list[tuple[int, int]] = []
    for line in all_lines[start:]:
        if start > 0 and _GUID_RE.search(line):
            break
        m = _HEX_SETTING_LINE.match(line)
        if m:
            matches.append((len(m.group(1)), int(m.group(2), 16)))
    if len(matches) < 2:
        return None
    min_indent = min(indent for indent, _ in matches)
    at_min = [val for indent, val in matches if indent == min_indent]
    if len(at_min) == 2:
        return at_min[0], at_min[1]
    if len(matches) == 5:
        # Unindented dump: Minimum, Maximum, Increment, Current AC, Current DC.
        return matches[-2][1], matches[-1][1]
    return None


def _format_duration(seconds: int) -> str:
    if seconds <= 0:
        return "kapalı (hiçbir zaman)"
    if seconds < 60:
        return f"{seconds} sn"
    if seconds % 3600 == 0:
        return f"{seconds // 3600} saat"
    if seconds % 60 == 0:
        return f"{seconds // 60} dk"
    return f"{seconds // 60} dk {seconds % 60} sn"


def _format_age(seen: datetime | None, now: datetime) -> str:
    if seen is None:
        return "son görülme bilinmiyor"
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    delta = max(0, int((now - seen).total_seconds()))
    if delta < 60:
        return f"{delta} sn önce"
    if delta < 3600:
        return f"{delta // 60} dk önce"
    if delta < 86400:
        return f"{delta // 3600} saat önce"
    return f"{delta // 86400} gün önce"


# ------------------------------------------------------------------ checks


def _check_config(
    config_path: Path,
    *,
    host_override: str | None,
    port_override: int | None,
) -> tuple[CheckResult, Config | None, Mapping[str, Any] | None, str]:
    title = "Ayar dosyası"
    if not config_path.is_file():
        return (
            CheckResult(
                id="config",
                status=ERROR,
                title=title,
                detail=f"Ayar dosyası bulunamadı: {config_path}",
                fix=f"config.example.toml dosyasını {config_path.name} olarak kopyalayıp allowed_roots ekleyin "
                    "(ya da köprüyü bir kez başlatın).",
            ),
            None,
            None,
            "",
        )
    try:
        raw_text = config_path.read_bytes().decode("utf-8-sig")
    except OSError as e:
        return (
            CheckResult("config", ERROR, title, f"Ayar dosyası okunamadı ({config_path}): {e}",
                        "Dosya izinlerini kontrol edin."),
            None,
            None,
            "",
        )
    except UnicodeDecodeError as e:
        return (
            CheckResult("config", ERROR, title, f"{config_path}: UTF-8 olarak okunamadı: {e}",
                        f"{config_path} dosyasını UTF-8 olarak kaydedin."),
            None,
            None,
            "",
        )
    try:
        raw = tomllib.loads(raw_text)
    except tomllib.TOMLDecodeError as e:
        return (
            CheckResult("config", ERROR, title, f"{config_path}: TOML sözdizimi hatası: {e}",
                        f"{config_path} dosyasındaki yazım hatasını düzeltin "
                        "(Windows yollarında / ya da tek tırnak kullanın)."),
            None,
            None,
            raw_text,
        )
    parse_raw: dict[str, Any] = dict(raw)
    raw_roots = raw.get("allowed_roots")
    if isinstance(raw_roots, list) and all(isinstance(v, str) for v in raw_roots):
        # Omit missing dirs here so parse_config stays quiet; _check_allowed_roots reports them.
        parse_raw["allowed_roots"] = [
            entry for entry in raw_roots
            if not os.path.isabs(_expand(entry)) or os.path.isdir(_expand(entry))
        ]
    try:
        config = parse_config(parse_raw, base_dir=config_path.parent, source_path=config_path)
    except ConfigError as e:
        return (
            CheckResult("config", ERROR, title, str(e), f"{config_path} dosyasındaki geçersiz ayarı düzeltin."),
            None,
            raw,
            raw_text,
        )
    if host_override or port_override:
        config = dataclasses.replace(
            config,
            host=host_override or config.host,
            port=port_override or config.port,
        )
    return (
        CheckResult("config", OK, title, f"Okundu: {config_path}"),
        config,
        raw,
        raw_text,
    )


def _check_allowed_roots(
    config_path: Path,
    config: Config | None,
    raw: Mapping[str, Any] | None,
    raw_text: str,
    *,
    is_dir: PathPredicate,
) -> CheckResult:
    title = "İzinli klasörler"
    if config is None or raw is None:
        return CheckResult("allowed_roots", SKIP, title, "Ayar dosyası okunamadığı için atlandı.")
    entries = list(raw.get("allowed_roots", []))
    if not entries:
        commented = find_commented_allowed_roots(raw_text)
        if commented:
            lines = ", ".join(str(n) for n in commented)
            return CheckResult(
                id="allowed_roots",
                status=ERROR,
                title=title,
                detail=f"allowed_roots boş (hiçbir oturum açılamaz); {lines}. satırda yorum (#) içinde bırakılmış "
                       "bir allowed_roots ataması var.",
                fix=f"{config_path} dosyasında allowed_roots satırının başındaki '#' işaretini kaldırıp "
                    "geçerli klasörlerinizi yazın (alttaki boş allowed_roots = [] satırını silin).",
            )
        nested = [k for k, v in raw.items() if isinstance(v, Mapping) and "allowed_roots" in v]
        if nested:
            return CheckResult(
                id="allowed_roots",
                status=ERROR,
                title=title,
                detail=f"allowed_roots dosya başında boş; [{nested[0]}] bölümünün içinde tanımlanmış görünüyor.",
                fix=f"{config_path} dosyasında allowed_roots satırını en üste ([server] bölümünden önceye) taşıyın.",
            )
        return CheckResult(
            id="allowed_roots",
            status=ERROR,
            title=title,
            detail="allowed_roots boş; hiçbir oturum açılamaz.",
            fix=f"{config_path} dosyasına en az bir proje klasörü ekleyin, örn: allowed_roots = [\"C:/projeler\"].",
        )
    existing: list[str] = []
    missing: list[str] = []
    for entry in entries:
        expanded = _expand(entry)
        if is_dir(expanded):
            existing.append(entry)
        else:
            missing.append(entry)
    if missing:
        extra = " (kullanılabilir klasör kalmadı)." if not existing else f" ({len(existing)} klasör mevcut)."
        return CheckResult(
            id="allowed_roots",
            status=ERROR,
            title=title,
            detail=f"allowed_roots içindeki klasör bulunamadı: {', '.join(missing)}{extra}",
            fix=f"{config_path} dosyasındaki eksik yolları düzeltin ya da kaldırın.",
        )
    return CheckResult(
        id="allowed_roots",
        status=OK,
        title=title,
        detail=f"{len(existing)} izinli klasör mevcut: {', '.join(existing)}.",
    )


def _check_token(
    config: Config | None,
    *,
    is_file: PathPredicate,
    read_token_fn: Callable[[Path], str | None],
) -> CheckResult:
    title = "Erişim token'ı"
    if config is None:
        return CheckResult("token", SKIP, title, "Ayar dosyası okunamadığı için atlandı.")
    token_path = config.data_dir / TOKEN_FILE_NAME
    if not is_file(token_path):
        return CheckResult(
            id="token",
            status=ERROR,
            title=title,
            detail=f"Token dosyası bulunamadı: {token_path}",
            fix="Köprüyü en az bir kez başlatın (python -m kumanda_bridge) ya da "
                "'python -m kumanda_bridge rotate-token' çalıştırın.",
        )
    # Never print or store the token value itself.
    if read_token_fn(config.data_dir) is None:
        return CheckResult(
            id="token",
            status=ERROR,
            title=title,
            detail=f"Token dosyası geçersiz veya okunamadı: {token_path}",
            fix="Yeni token üretmek için 'python -m kumanda_bridge rotate-token' çalıştırın ve telefonu yeniden eşleştirin.",
        )
    return CheckResult("token", OK, title, f"Token dosyası mevcut ve geçerli: {token_path}")


def _check_local_port(config: Config | None, *, probe_health: HealthProbe) -> CheckResult:
    title = "Yerel köprü portu"
    if config is None:
        return CheckResult("local_port", SKIP, title, "Ayar dosyası okunamadığı için atlandı.")
    health = probe_health(config.host, config.port)
    if not health.reachable:
        reason = f" ({health.error})" if health.error else ""
        return CheckResult(
            id="local_port",
            status=ERROR,
            title=title,
            detail=f"{config.host}:{config.port} yanıt vermiyor; köprü çalışmıyor olabilir{reason}.",
            fix="Köprüyü başlatın (python -m kumanda_bridge --tailscale) ya da otomatik başlatma kuruluysa: "
                f"schtasks /Run /TN {TASK_NAME}",
        )
    body = health.body
    if (
        health.status_code == 200
        and isinstance(body, Mapping)
        and body.get("ok") is True
        and body.get("name") == "kumanda-bridge"
    ):
        version = body.get("version") or "?"
        return CheckResult("local_port", OK, title, f"Köprü çalışıyor ({config.host}:{config.port}, sürüm {version}).")
    code_info = f"HTTP {health.status_code}" if health.status_code is not None else (health.error or "geçersiz HTTP")
    return CheckResult(
        id="local_port",
        status=ERROR,
        title=title,
        detail=f"{config.host}:{config.port} yanıt verdi ama kumanda köprüsü değil ({code_info}).",
        fix="Bu portu başka bir program kullanıyor olabilir. config.toml'da [server] port değerini değiştirin.",
    )


def _check_tailscale_cli(
    config: Config | None,
    *,
    find_ts: Callable[[str | None], str],
) -> tuple[CheckResult, str | None]:
    title = "Tailscale kurulumu"
    configured = config.tailscale_cli_path if config is not None else None
    try:
        exe = find_ts(configured)
    except TailscaleError as e:
        detail, fix = _split_fix(str(e), f"Tailscale'i kurun ({DOWNLOAD_URL}).")
        return CheckResult("tailscale_cli", ERROR, title, detail, fix), None
    return CheckResult("tailscale_cli", OK, title, f"Bulundu: {exe}"), exe


def _check_tailscale_status(
    cli: TailscaleCli | None,
    config: Config | None,
) -> tuple[CheckResult, TailscaleStatus | None]:
    title = "Tailscale bağlantısı"
    if cli is None:
        return CheckResult("tailscale_status", SKIP, title, "Tailscale kurulu olmadığı için atlandı."), None
    try:
        status = cli.status()
    except TailscaleError as e:
        detail, fix = _split_fix(str(e), "Tailscale uygulamasının çalışır durumda olduğundan emin olun.")
        return CheckResult("tailscale_status", ERROR, title, detail, fix), None
    state = status.backend_state
    if state in ("NeedsLogin", "NeedsMachineAuth"):
        extra = f" Giriş adresi: {status.auth_url}" if status.auth_url else ""
        what = "giriş yapılmamış" if state == "NeedsLogin" else "cihaz yönetici onayı bekliyor"
        return (
            CheckResult(
                id="tailscale_status",
                status=ERROR,
                title=title,
                detail=f"Tailscale'de {what}.{extra}",
                fix="Görev çubuğundaki Tailscale simgesinden 'Log in' ile giriş yapın "
                    "(ya da 'tailscale up'), telefonla aynı hesabı kullanın.",
            ),
            None,
        )
    if state == "Stopped":
        return (
            CheckResult(
                id="tailscale_status",
                status=ERROR,
                title=title,
                detail="Tailscale kapalı (Stopped).",
                fix="Görev çubuğundaki Tailscale simgesinden 'Connect' deyin ya da 'tailscale up' çalıştırın.",
            ),
            None,
        )
    if state != "Running":
        return (
            CheckResult(
                id="tailscale_status",
                status=ERROR,
                title=title,
                detail=f"Tailscale hazır değil (durum: {state or 'bilinmiyor'}).",
                fix="Tailscale uygulamasının açık ve bağlı olduğundan emin olun.",
            ),
            None,
        )
    if status.version_tuple and status.version_tuple < MIN_VERSION:
        return (
            CheckResult(
                id="tailscale_status",
                status=ERROR,
                title=title,
                detail=f"Tailscale sürümü çok eski ({status.version}); 'tailscale serve --bg' için en az "
                       f"{MIN_VERSION[0]}.{MIN_VERSION[1]} gerekli.",
                fix=f"Tailscale'i güncelleyin ({DOWNLOAD_URL}).",
            ),
            status,
        )
    if status.login is None and config is not None and not config.tailscale_allowed_logins:
        return (
            CheckResult(
                id="tailscale_status",
                status=ERROR,
                title=title,
                detail="Bu bilgisayar etiketli (tagged) bir Tailscale cihazı; hangi hesabın bağlanabileceği bilinmiyor.",
                fix='config.toml\'da [tailscale] allowed_logins = ["ben@gmail.com"] gibi hesabınızı yazın.',
            ),
            status,
        )
    who = status.login or (
        ", ".join(config.tailscale_allowed_logins) if config and config.tailscale_allowed_logins else "etiketli cihaz"
    )
    ver = f", sürüm {status.version}" if status.version else ""
    return CheckResult("tailscale_status", OK, title, f"Çalışıyor (Running{ver}, hesap: {who})."), status


def _check_tailscale_https(status: TailscaleStatus | None) -> CheckResult:
    title = "Tailscale MagicDNS ve HTTPS"
    if status is None:
        return CheckResult("tailscale_https", SKIP, title, "Tailscale çalışır (Running) durumda olmadığı için atlandı.")
    if not status.magic_dns or not status.dns_name:
        return CheckResult(
            id="tailscale_https",
            status=ERROR,
            title=title,
            detail="Tailscale'de MagicDNS kapalı; bu bilgisayarın <makine>.<tailnet>.ts.net adı yok.",
            fix=f"{ADMIN_DNS_URL} sayfasında MagicDNS'i açın.",
        )
    if status.dns_name not in status.cert_domains:
        return CheckResult(
            id="tailscale_https",
            status=ERROR,
            title=title,
            detail="Tailscale'de HTTPS sertifikaları kapalı; tailscale serve https adresi veremez.",
            fix=f"{ADMIN_DNS_URL} sayfasının altındaki 'HTTPS Certificates' bölümünde 'Enable HTTPS' deyin.",
        )
    return CheckResult("tailscale_https", OK, title, f"MagicDNS ve HTTPS sertifikaları açık ({status.dns_name}).")


def _check_tailscale_serve(
    cli: TailscaleCli | None,
    config: Config | None,
    status_check: CheckResult,
    https_check: CheckResult,
) -> CheckResult:
    title = "Tailscale serve yönlendirmesi"
    if config is None:
        return CheckResult("tailscale_serve", SKIP, title, "Ayar dosyası okunamadığı için atlandı.")
    if cli is None or status_check.status != OK:
        return CheckResult("tailscale_serve", SKIP, title, "Tailscale bağlantısı hazır olmadığı için atlandı.")
    if https_check.status != OK:
        return CheckResult("tailscale_serve", SKIP, title, "MagicDNS veya HTTPS sertifikaları kapalı olduğu için atlandı.")
    try:
        serve_cfg = cli.serve_config()
    except TailscaleError as e:
        detail, fix = _split_fix(str(e), "'tailscale serve status' çıktısını kontrol edin.")
        return CheckResult("tailscale_serve", ERROR, title, detail, fix)
    target = f"http://127.0.0.1:{config.tailscale_local_port}"
    slot = serve_slot(serve_cfg, config.tailscale_https_port, target)
    if slot.state == "ours":
        return CheckResult(
            id="tailscale_serve",
            status=OK,
            title=title,
            detail=f"https:{config.tailscale_https_port} → 127.0.0.1:{config.tailscale_local_port} yönlendirmesi aktif.",
        )
    if slot.state == "taken":
        other = next(p for p in (443, 8443, 10000) if p != config.tailscale_https_port)
        return CheckResult(
            id="tailscale_serve",
            status=ERROR,
            title=title,
            detail=f"https:{config.tailscale_https_port} portu başka bir serve ayarına ait: {slot.detail}",
            fix=f"'tailscale serve status' ile bakın; gereksizse 'tailscale serve --https={config.tailscale_https_port} off' "
                f"ile kaldırın ya da config.toml'da [tailscale] https_port = {other} yapın.",
        )
    return CheckResult(
        id="tailscale_serve",
        status=ERROR,
        title=title,
        detail=f"https:{config.tailscale_https_port} için tailscale serve yönlendirmesi yok "
               f"(beklenen: 127.0.0.1:{config.tailscale_local_port}).",
        fix="Köprüyü --tailscale ile başlatın (python -m kumanda_bridge --tailscale) ya da otomatik başlatma "
            "görevini çalıştırın.",
    )


def _check_android_peer(status: TailscaleStatus | None, *, now: Callable[[], datetime]) -> CheckResult:
    title = "Tailnet'te Android telefon"
    if status is None:
        return CheckResult("android_peer", SKIP, title, "Tailscale çalışır (Running) durumda olmadığı için atlandı.")
    android = [peer for peer in status.peers if peer.os == "android"]
    if not android:
        return CheckResult(
            id="android_peer",
            status=ERROR,
            title=title,
            detail="Tailnet'te kayıtlı Android cihaz görünmüyor.",
            fix="Telefona Tailscale uygulamasını kurun ve bilgisayarla aynı hesapla giriş yapın.",
        )
    online = [peer for peer in android if peer.online]
    if online:
        names = ", ".join(peer.display_name for peer in online)
        offline_count = len(android) - len(online)
        extra = f" ({offline_count} diğer Android çevrimdışı)" if offline_count else ""
        return CheckResult("android_peer", OK, title, f"Çevrimiçi Android cihaz: {names}{extra}.")
    current = now()
    epoch_min = datetime.min.replace(tzinfo=timezone.utc)
    ordered = sorted(android, key=lambda p: p.last_seen or epoch_min, reverse=True)
    seen_parts = [f"{peer.display_name} ({_format_age(peer.last_seen, current)})" for peer in ordered]
    return CheckResult(
        id="android_peer",
        status=WARN,
        title=title,
        detail=f"Tailnet'te Android cihaz var ama şu an çevrimdışı: {', '.join(seen_parts)}.",
        fix="Telefonda Tailscale uygulamasını açıp bağlanın.",
    )


def _check_autostart(
    *,
    is_windows: bool,
    install_dir: Path,
    python_exe: str,
    task_name: str,
    query_task_fn: TaskQuery,
    is_file: PathPredicate,
    is_dir: PathPredicate,
) -> CheckResult:
    title = "Otomatik başlatma görevi"
    if not is_windows:
        return CheckResult("autostart", SKIP, title, "Otomatik başlatma görevi yalnızca Windows'ta desteklenir.")
    try:
        task = query_task_fn(task_name)
    except AutostartError as e:
        detail, fix = _split_fix(str(e), "Görev Zamanlayıcı erişimini kontrol edin.")
        return CheckResult("autostart", ERROR, title, detail, fix)
    if task is None:
        return CheckResult(
            id="autostart",
            status=ERROR,
            title=title,
            detail=f"Otomatik başlatma görevi ({task_name}) kurulu değil.",
            fix="Kurmak için: python -m kumanda_bridge --tailscale install-autostart",
        )
    problems: list[str] = []
    if not task.enabled:
        problems.append("görev devre dışı bırakılmış")
    cmd = task.command.strip().strip('"')
    wd = task.workdir.strip().strip('"')
    expected_pyw = Path(python_exe).with_name("pythonw.exe")
    if not cmd:
        problems.append("görevde çalıştırılacak komut boş")
    elif not is_file(cmd):
        problems.append(f"görev komutu diskte bulunamadı ({cmd})")
    else:
        cmd_ours = (
            is_path_allowed(cmd, [str(install_dir)])
            or normalize_path(cmd) == normalize_path(expected_pyw)
        )
        if not cmd_ours:
            problems.append(f"görev komutu başka bir kuruluma ait ({cmd})")
    if not wd:
        problems.append("görev çalışma klasörü boş")
    elif not is_dir(wd):
        problems.append(f"görev çalışma klasörü diskte bulunamadı ({wd})")
    elif normalize_path(wd) != normalize_path(install_dir):
        problems.append(f"görev çalışma klasörü bu kuruluma ait değil ({wd}; beklenen: {install_dir})")
    if problems:
        return CheckResult(
            id="autostart",
            status=ERROR,
            title=title,
            detail=f"Görev ({task_name}) geçersiz: {'; '.join(problems)}.",
            fix="Görevi bu kurulum için yenileyin: python -m kumanda_bridge --tailscale install-autostart",
        )
    return CheckResult("autostart", OK, title, f"Görev ({task_name}) kurulu ve bu kuruluma işaret ediyor ({wd}).")


def read_desktop_autostart() -> str | None:
    """The tray app's HKCU Run command, or None."""
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            value, _ = winreg.QueryValueEx(key, "kumanda-desktop")
    except OSError:
        return None
    return value if isinstance(value, str) and value.strip() else None


def _check_desktop_autostart(
    *, python_exe: str, task_name: str, query_task_fn: TaskQuery, read_run: Callable[[], str | None],
) -> CheckResult:
    """Installed app: the tray app starts from HKCU Run and nobody types Python commands."""
    title = "Otomatik başlatma"
    toggle = "Sistem tepsisindeki kumanda menüsünden \"Windows açılınca başlat\" seçeneğini"
    command = read_run()
    if command is None:
        return CheckResult("autostart", WARN, title, "kumanda, Windows açılınca kendiliğinden başlamıyor.",
                           f"{toggle} açın.")
    if normalize_path(python_exe) not in normalize_path(command.strip().strip('"')):
        return CheckResult("autostart", ERROR, title, "Başlangıç kaydı başka bir kuruluma ait.",
                           f"{toggle} kapatıp yeniden açın.")
    try:
        old_task = query_task_fn(task_name)
    except AutostartError:
        old_task = None
    if old_task is not None and old_task.enabled:
        return CheckResult("autostart", WARN, title,
                           f"Eski '{task_name}' görevi de açık; Windows açılınca iki köprü başlamaya çalışır.",
                           "kumanda uygulaması eski görevi kaldırmayı önerdiğinde Evet deyin.")
    return CheckResult("autostart", OK, title, "kumanda, Windows açılınca kendiliğinden başlar.")


def _check_sleep(*, is_windows: bool, run_powercfg: Runner) -> CheckResult:
    title = "Bilgisayar uyku ayarı"
    if not is_windows:
        return CheckResult("sleep", SKIP, title, "Güç ayarları yalnızca Windows'ta okunur.")
    result = run_powercfg(_POWERCFG_ARGS, 15.0)
    if result.returncode != 0 or result.timed_out:
        return CheckResult(
            id="sleep",
            status=WARN,
            title=title,
            detail="Uyku ayarları powercfg ile okunamadı.",
            fix="Windows Ayarları → Sistem → Güç ve pil ekranından uyku sürelerini kontrol edin.",
        )
    parsed = parse_powercfg_sleep(result.stdout)
    if parsed is None:
        return CheckResult(
            id="sleep",
            status=WARN,
            title=title,
            detail="powercfg çıktısından priz/pil uyku süreleri okunamadı.",
            fix="Windows Ayarları → Sistem → Güç ve pil ekranından uyku sürelerini kontrol edin.",
        )
    ac_sec, dc_sec = parsed
    ac_text, dc_text = _format_duration(ac_sec), _format_duration(dc_sec)
    if ac_sec == 0 and dc_sec == 0:
        return CheckResult("sleep", OK, title, f"Prizde (AC): {ac_text}, pilde (DC): {dc_text}.")
    return CheckResult(
        id="sleep",
        status=WARN,
        title=title,
        detail=f"Prizde (AC): {ac_text}, pilde (DC): {dc_text}. Bilgisayar uykuya geçince köprüye bağlanılamaz.",
        fix="Uzaktan erişim için uyku süresini uzatın ya da kapatın "
            "(Windows Ayarları → Sistem → Güç ve pil; prizde kapatmak için: powercfg /change standby-timeout-ac 0).",
    )


# --------------------------------------------------------------- orchestration


def run_doctor(
    *,
    config_path: Path | None = None,
    host_override: str | None = None,
    port_override: int | None = None,
    install_dir: Path = BRIDGE_DIR,
    python_exe: str | None = None,
    task_name: str = TASK_NAME,
    is_windows: bool | None = None,
    is_file: PathPredicate = os.path.isfile,
    is_dir: PathPredicate = os.path.isdir,
    read_token_fn: Callable[[Path], str | None] = read_token,
    probe_health: HealthProbe = probe_local_health,
    find_tailscale_fn: Callable[[str | None], str] = find_tailscale,
    run_tailscale: Runner = run_command,
    run_schtasks: Runner = run_command,
    query_task_fn: TaskQuery | None = None,
    run_powercfg: Runner = run_command,
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    packaged: bool | None = None,
    read_desktop_run: Callable[[], str | None] = read_desktop_autostart,
) -> list[CheckResult]:
    """Run all diagnostic checks in order without modifying anything."""
    cfg_path = DEFAULT_CONFIG_PATH if config_path is None else config_path
    windows = os.name == "nt" if is_windows is None else is_windows
    py_exe = sys.executable if python_exe is None else python_exe
    task_query = query_task_fn or (lambda name: query_task(name, run=run_schtasks))

    results: list[CheckResult] = []

    cfg_check, config, raw, raw_text = _check_config(
        cfg_path, host_override=host_override, port_override=port_override,
    )
    results.append(cfg_check)
    results.append(_check_allowed_roots(cfg_path, config, raw, raw_text, is_dir=is_dir))
    results.append(_check_token(config, is_file=is_file, read_token_fn=read_token_fn))
    results.append(_check_local_port(config, probe_health=probe_health))

    ts_cli_check, ts_exe = _check_tailscale_cli(config, find_ts=find_tailscale_fn)
    results.append(ts_cli_check)
    ts_cli = TailscaleCli(ts_exe, run=run_tailscale) if ts_exe is not None else None

    ts_status_check, ts_status = _check_tailscale_status(ts_cli, config)
    results.append(ts_status_check)

    ts_https_check = _check_tailscale_https(ts_status)
    results.append(ts_https_check)

    results.append(_check_tailscale_serve(ts_cli, config, ts_status_check, ts_https_check))
    results.append(_check_android_peer(ts_status, now=now))
    if windows and (getattr(sys, "frozen", False) if packaged is None else packaged):
        results.append(_check_desktop_autostart(
            python_exe=py_exe, task_name=task_name, query_task_fn=task_query, read_run=read_desktop_run,
        ))
    else:
        results.append(_check_autostart(
            is_windows=windows,
            install_dir=install_dir,
            python_exe=py_exe,
            task_name=task_name,
            query_task_fn=task_query,
            is_file=is_file,
            is_dir=is_dir,
        ))
    results.append(_check_sleep(is_windows=windows, run_powercfg=run_powercfg))
    return results


def has_errors(checks: Sequence[CheckResult]) -> bool:
    return any(check.status == ERROR for check in checks)


def format_text(checks: Sequence[CheckResult]) -> str:
    lines: list[str] = []
    for check in checks:
        label = STATUS_LABELS.get(check.status, check.status)
        tag = f"[{label}]"
        lines.append(f"{tag:<9} {check.title}: {check.detail}")
        if check.fix:
            lines.append(f"{'':<9} Düzeltme: {check.fix}")
    counts = {s: sum(1 for c in checks if c.status == s) for s in (OK, WARN, ERROR, SKIP)}
    summary = ", ".join(f"{counts[s]} {STATUS_LABELS[s]}" for s in (OK, WARN, ERROR, SKIP) if counts[s])
    if summary:
        lines.append("")
        lines.append(f"Özet: {summary}.")
    return "\n".join(lines)


def format_json(checks: Sequence[CheckResult]) -> str:
    return json.dumps([check.to_dict() for check in checks], ensure_ascii=False, indent=2)
