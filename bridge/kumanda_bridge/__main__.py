"""Command line entry point: ``python -m kumanda_bridge``."""

from __future__ import annotations

import argparse
import dataclasses
import ipaddress
import json
import logging
import os
import signal
import socket
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__

log = logging.getLogger("kumanda_bridge")

INSTALL_AUTOSTART = "install-autostart"
UNINSTALL_AUTOSTART = "uninstall-autostart"
ROTATE_TOKEN = "rotate-token"
DOCTOR = "doctor"
SWITCH = "switch"
AUDIT = "audit"
CHECK = "check"
LOG_FILE_MAX_BYTES = 5 * 1024 * 1024
AUDIT_DEFAULT_LIMIT = 50


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m kumanda_bridge",
        description="kumanda köprüsü: bu bilgisayardaki AI kodlama agent'larını telefondan kontrol edin.",
    )
    parser.add_argument("--config", type=Path, help="config dosyası (varsayılan: bridge/config.toml)")
    parser.add_argument("--host", help="server.host ayarını geçersiz kılar")
    parser.add_argument("--port", type=int, help="server.port ayarını geçersiz kılar")
    parser.add_argument("--tailscale", action="store_true",
                        help="tailscale serve ile tailnet içinde https/wss olarak yayınla (README → Tailscale)")
    parser.add_argument("--qr", action="store_true", help="eşleştirme QR kodunu tekrar göster")
    parser.add_argument("--show-url", action="store_true",
                        help="eşleştirme adresini token'ıyla tam yaz (varsayılan: token maskeli)")
    parser.add_argument("--rotate-token", action="store_true", help="yeni token üret (eşleşmiş cihazlar yeniden eşleşmeli)")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    parser.add_argument("--log-file", type=Path, help="logları bu dosyaya yaz (pencere yokken kullanılır)")
    parser.add_argument("--json", action="store_true", help="doctor veya audit çıktısını JSON olarak yaz")
    parser.add_argument("--new-key", action="store_true",
                        help="yeni terminal anahtarı üret (switch terminal on ile kullanılır)")
    parser.add_argument("--limit", type=int, default=AUDIT_DEFAULT_LIMIT,
                        help="audit çıktısındaki en fazla kayıt sayısı (varsayılan: 50)")
    parser.add_argument("--action", help="audit kayıtlarını eyleme göre filtrele")
    parser.add_argument("--timeout", type=int,
                        help="kontrol komutu zaman aşımı (saniye, 10-3600; varsayılan: 600)")
    parser.add_argument("--version", action="version", version=f"kumanda-bridge {__version__}")
    parser.add_argument(
        "command", nargs="?", choices=[INSTALL_AUTOSTART, UNINSTALL_AUTOSTART, ROTATE_TOKEN, DOCTOR, SWITCH, AUDIT, CHECK],
        help="install-autostart / uninstall-autostart: Windows oturumu açılınca köprüyü pencere açmadan "
             "başlatan görevi kur ya da kaldır (verilen --config/--tailscale/--host/--port seçenekleriyle). "
             "rotate-token: yeni token üret ve terminal anahtarını sil; eski token geçersiz olur. "
             "switch [files-write|terminal on|off [--new-key]]: PC anahtarlarını görüntüle veya değiştir. "
             "check [set <klasör> <komut> [--timeout N] | remove <klasör>]: turn sonu kontrol komutlarını yönet. "
             "audit [--limit N] [--action ACT] [--json]: denetim kayıtlarını göster. "
             "doctor: köprü, Tailscale, görev ve güç ayarlarını değiştirmeden kontrol et (--json ile JSON çıktı).",
    )
    parser.add_argument("command_args", nargs="*", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.command not in (SWITCH, CHECK) and args.command_args:
        parser.error(f"beklenmeyen argümanlar: {' '.join(args.command_args)}")
    if args.new_key and args.command != SWITCH:
        parser.error("--new-key yalnızca 'switch terminal on' ile kullanılır.")
    if args.timeout is not None and args.command != CHECK:
        parser.error("--timeout yalnızca 'check set' ile kullanılır.")
    return args


def _redirect_output(log_file: Path | None) -> None:
    """Send stdout/stderr to ``log_file``; under pythonw they do not exist at all."""
    if log_file is None:
        if sys.stdout is not None and sys.stderr is not None:
            return
        sink = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 - lives as long as the process
    else:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            if log_file.stat().st_size > LOG_FILE_MAX_BYTES:
                os.replace(log_file, log_file.with_name(log_file.name + ".1"))
        except OSError:
            pass
        sink = open(log_file, "a", encoding="utf-8", errors="replace", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stderr = sink


def bind(host: str, port: int) -> socket.socket:
    """A listening socket. Unlike uvicorn's own bind there is no SO_REUSEADDR,
    which on Windows would let a second bridge bind the same port."""
    try:
        family = socket.AF_INET6 if ipaddress.ip_address(host).version == 6 else socket.AF_INET
    except ValueError:
        family = socket.AF_INET
    try:
        return socket.create_server((host, port), family=family, backlog=2048)
    except OSError as e:
        raise OSError(
            f"{host}:{port} dinlenemiyor ({e.strerror or e}). Köprü zaten çalışıyor olabilir "
            "(otomatik başlatma görevi?) ya da port başka bir programda; portu config.toml'da değiştirin."
        ) from e


def show_pairing(url: str, *, to_console: bool, qr: bool, show_url: bool) -> None:
    """The pairing QR and address. The token never goes into a log file: there
    only the masked address is written, whatever the options say."""
    from .security import mask_token, print_pairing

    if not to_console:
        log.info("Eşleştirme adresi: %s (log dosyasına QR ve token yazılmaz; terminalde --qr / --show-url)",
                 mask_token(url))
        return
    if qr:
        print("\nTelefonu eşleştirmek için QR kodu okutun. Kod erişim token'ını içerir; paylaşmayın.\n", flush=True)
    print_pairing(url, qr=qr, show_url=show_url)


def _tailscale_url(config) -> str | None:  # type: ignore[no-untyped-def]
    """This machine's tailscale serve address, without changing any serve setting."""
    from .tailscale import TailscaleCli, TailscaleError, check_ready, find_tailscale

    try:
        status = TailscaleCli(find_tailscale(config.tailscale_cli_path)).status()
        check_ready(status)
    except TailscaleError as e:
        log.warning("Tailscale adresi alınamadı, eşleştirmede yalnızca yerel adres var:\n%s", e)
        return None
    port = "" if config.tailscale_https_port == 443 else f":{config.tailscale_https_port}"
    return f"https://{status.dns_name}{port}/"


def show_terminal_pairing(key: str, *, to_console: bool) -> None:
    """Show the terminal pairing QR on the console only; never write the key to logs or plain text."""
    from .switches import terminal_qr_payload

    if not to_console:
        log.info("Terminal anahtarı hazır (log dosyasına QR ve anahtar yazılmaz; konsolda 'switch terminal on').")
        return
    print("\nTerminal anahtarını eşleştirmek için telefonda QR kodu okutun. Anahtarı paylaşmayın.\n", flush=True)
    payload = terminal_qr_payload(key)
    try:
        import qrcode

        code = qrcode.QRCode(border=1)
        code.add_data(payload)
        code.make(fit=True)
        code.print_ascii(out=sys.stdout, invert=True)
    except Exception as e:
        log.warning("Terminal QR kodu basılamadı (%s).", e)
    print("Terminal anahtarı: kumanda-terminal:1:••••", flush=True)


def _switch(args: argparse.Namespace) -> int:
    from . import switch_admin, switches
    from .config import ConfigError, load_config

    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    cmd_args = list(args.command_args)
    if not cmd_args:
        if args.new_key:
            print("Hata: --new-key yalnızca 'switch terminal on' ile kullanılır.", file=sys.stderr, flush=True)
            return 2
        current = switches.load(config.data_dir)
        has_key = switches.read_terminal_key(config.data_dir) is not None
        print(f"files-write: {'açık' if current.files_write else 'kapalı'}", flush=True)
        print(f"terminal:    {'açık' if current.terminal else 'kapalı'} (anahtar: {'var' if has_key else 'yok'})",
              flush=True)
        return 0

    if len(cmd_args) != 2 or cmd_args[0] not in ("files-write", "terminal") or cmd_args[1] not in ("on", "off"):
        print(
            "Kullanım: python -m kumanda_bridge switch [files-write on|off | terminal on|off [--new-key]]",
            file=sys.stderr,
            flush=True,
        )
        return 2

    target, state = cmd_args
    if args.new_key and not (target == "terminal" and state == "on"):
        print("Hata: --new-key yalnızca 'switch terminal on' ile kullanılır.", file=sys.stderr, flush=True)
        return 2

    if state == "off":
        switch_admin.turn_off(config.data_dir, target, by="cli")
        print(f"{target}: kapalı", flush=True)
        return 0

    # Turning a switch on requires an interactive console and explicit "evet".
    try:
        interactive = sys.stdin is not None and bool(sys.stdin.isatty())
    except (OSError, ValueError):
        interactive = False
    if not interactive:
        print(
            "Hata: anahtar açmak için etkileşimli bir konsol gerekir (stdin TTY değil).",
            file=sys.stderr,
            flush=True,
        )
        return 2

    print(f"UYARI: {switch_admin.WARNINGS[target]}", flush=True)
    try:
        answer = input("Devam etmek için 'evet' yazın: ")
    except (EOFError, KeyboardInterrupt):
        print("\nİptal edildi; anahtar değiştirilmedi.", file=sys.stderr, flush=True)
        return 2
    if answer.strip() != "evet":
        print("İptal edildi; anahtar değiştirilmedi.", file=sys.stderr, flush=True)
        return 2

    key, created = switch_admin.turn_on(config.data_dir, target, by="cli", new_key=args.new_key)
    print(f"{target}: açık", flush=True)
    if key is None:
        return 0
    if created:
        print("Yeni terminal anahtarı oluşturuldu." if args.new_key else "Terminal anahtarı oluşturuldu.", flush=True)
    show_terminal_pairing(key, to_console=args.log_file is None)
    return 0


def _check(args: argparse.Namespace) -> int:
    from . import check_admin, checks
    from .config import ConfigError, PathNotAllowed, load_config, resolve_session_cwd

    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    cmd_args = list(args.command_args)
    if not cmd_args:
        if args.timeout is not None:
            print("Hata: --timeout yalnızca 'check set' ile kullanılır.", file=sys.stderr, flush=True)
            return 2
        defined = checks.load(config.data_dir)
        if not defined:
            print("Tanımlı kontrol komutu yok.", flush=True)
            return 0
        for root, entry in defined.items():
            print(f"{root} ({entry.timeout_seconds} sn): {entry.command}", flush=True)
        return 0

    sub = cmd_args[0]
    if sub == "remove" and len(cmd_args) == 2:
        if args.timeout is not None:
            print("Hata: --timeout yalnızca 'check set' ile kullanılır.", file=sys.stderr, flush=True)
            return 2
        removed = check_admin.remove_check(config.data_dir, cmd_args[1], by="cli")
        if removed is None:
            print(f"Hata: bu klasör için kontrol komutu bulunamadı: {cmd_args[1]}", file=sys.stderr, flush=True)
            return 2
        print(f"Kontrol komutu kaldırıldı: {removed}", flush=True)
        return 0

    if sub != "set" or len(cmd_args) != 3:
        print(
            "Kullanım: python -m kumanda_bridge check [set <klasör> <komut> [--timeout N] | remove <klasör>]",
            file=sys.stderr,
            flush=True,
        )
        return 2

    folder, command = cmd_args[1], cmd_args[2]
    timeout = checks.DEFAULT_TIMEOUT_SECONDS if args.timeout is None else args.timeout
    try:
        real_root = resolve_session_cwd(folder, config.allowed_roots)
        validated_command = checks.validate_command(command)
        validated_timeout = checks.validate_timeout(timeout)
    except (PathNotAllowed, ValueError) as e:
        print(f"Hata: {e}", file=sys.stderr, flush=True)
        return 2

    try:
        interactive = sys.stdin is not None and bool(sys.stdin.isatty())
    except (OSError, ValueError):
        interactive = False
    if not interactive:
        print(
            "Hata: kontrol komutu tanımlamak için etkileşimli bir konsol gerekir (stdin TTY değil).",
            file=sys.stderr,
            flush=True,
        )
        return 2

    print(f"UYARI: {check_admin.warning_text(real_root, validated_command, validated_timeout)}", flush=True)
    try:
        answer = input("Devam etmek için 'evet' yazın: ")
    except (EOFError, KeyboardInterrupt):
        print("\nİptal edildi; kontrol komutu değiştirilmedi.", file=sys.stderr, flush=True)
        return 2
    if answer.strip() != "evet":
        print("İptal edildi; kontrol komutu değiştirilmedi.", file=sys.stderr, flush=True)
        return 2

    check_admin.set_check(
        config.data_dir,
        real_root,
        validated_command,
        allowed_roots=config.allowed_roots,
        timeout_seconds=validated_timeout,
        by="cli",
    )
    print(f"Kontrol komutu kaydedildi: {real_root} ({validated_timeout} sn)", flush=True)
    return 0


def _audit(args: argparse.Namespace) -> int:
    from .config import ConfigError, load_config
    from .store import Store

    if args.limit <= 0:
        print("Hata: --limit pozitif bir tam sayı olmalı.", file=sys.stderr, flush=True)
        return 2
    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    db_path = config.data_dir / "kumanda.db"
    if not db_path.is_file():
        print("[]" if args.json else "Henüz denetim kaydı yok.", flush=True)
        return 0

    store = Store(db_path)
    try:
        rows = store.list_audit(args.limit, action=args.action)
    finally:
        store.close()

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2), flush=True)
        return 0
    if not rows:
        print("Denetim kaydı bulunamadı.", flush=True)
        return 0
    for row in reversed(rows):
        parts = [row["ts"], row["result"], row["action"]]
        if row["connection"]:
            parts.append(f"conn={row['connection']}")
        if row["path"]:
            parts.append(row["path"])
        if row["detail"]:
            parts.append(json.dumps(row["detail"], ensure_ascii=False, separators=(",", ":")))
        print("  ".join(parts), flush=True)
    return 0


def _rotate_token(args: argparse.Namespace) -> int:
    from .config import ConfigError, load_config
    from .security import load_or_create_token, pairing_url
    from .switches import delete_terminal_key

    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2
    if args.host or args.port:
        config = dataclasses.replace(config, host=args.host or config.host, port=args.port or config.port)
    token, _ = load_or_create_token(config.data_dir, rotate=True)
    key_deleted = delete_terminal_key(config.data_dir)
    print("Yeni token üretildi; eski token artık geçersiz. Çalışan bir köprü birkaç saniye içinde yeni token'a "
          "geçer ve bağlı cihazları keser. Telefonu yeniden eşleştirin.", flush=True)
    if key_deleted:
        print("Terminal anahtarı da silindi; terminali kullanmak için yeniden eşleştirin.", flush=True)
    tailscale_url = _tailscale_url(config) if args.tailscale else None
    show_pairing(pairing_url(config.host, config.port, token, tailscale_url=tailscale_url),
                 to_console=args.log_file is None, qr=True, show_url=args.show_url)
    return 0


def _not_a_frame(record: logging.LogRecord) -> bool:
    """With --log-level debug the WebSocket library logs every frame: the token, file
    text, terminal input and output. Those records are dropped."""
    return not (record.levelno <= logging.DEBUG and str(record.msg).startswith(("< ", "> ")))


def server_config(app: object, host: str, port: int, log_level: str):  # type: ignore[no-untyped-def]
    """uvicorn settings. proxy_headers is off: by default uvicorn believes
    X-Forwarded-For from 127.0.0.1 and replaces the client address with it,
    and tailscale serve sends that header. The Tailscale check needs the real
    TCP peer to find the process behind the connection."""
    import uvicorn

    config = uvicorn.Config(app, host=host, port=port, log_level=log_level, ws_max_size=4 * 1024 * 1024,
                            proxy_headers=False)
    logging.getLogger("uvicorn.error").addFilter(_not_a_frame)  # after Config set up logging
    return config


def _autostart(args: argparse.Namespace) -> int:
    from . import autostart
    from .config import BRIDGE_DIR, ConfigError, load_config

    if os.name != "nt":
        log.error("Otomatik başlatma yalnızca Windows'ta (Görev Zamanlayıcı) destekleniyor.")
        return 2
    try:
        if args.command == UNINSTALL_AUTOSTART:
            if autostart.uninstall():
                print(f"Otomatik başlatma kaldırıldı (görev: {autostart.TASK_NAME}). Çalışan bir köprü varsa "
                      "kapanmadı; Görev Yöneticisi'nde pythonw.exe'yi sonlandırabilirsiniz.")
            else:
                print(f"Otomatik başlatma görevi ({autostart.TASK_NAME}) zaten yok.")
            return 0
        config = load_config(args.config)  # fail now, not silently at the next logon
        bridge_args: list[str] = []
        if args.config:
            bridge_args += ["--config", str(args.config.resolve())]
        if args.host:
            bridge_args += ["--host", args.host]
        if args.port:
            bridge_args += ["--port", str(args.port)]
        if args.tailscale:
            bridge_args.append("--tailscale")
        log_file = (args.log_file or config.data_dir / "bridge.log").resolve()
        bridge_args += ["--log-level", args.log_level, "--log-file", str(log_file)]
        command = autostart.install(bridge_args, workdir=str(BRIDGE_DIR))
    except (ConfigError, autostart.AutostartError) as e:
        log.error("%s", e)
        return 2
    print(
        "Otomatik başlatma kuruldu: Windows oturumu açılınca (30 sn sonra) pencere açmadan başlar.\n"
        f"  Görev:  {autostart.TASK_NAME}\n  Komut:  {command}\n  Log:    {log_file}\n"
        f"Şimdi başlatmak için: schtasks /Run /TN {autostart.TASK_NAME}\n"
        "Not: bilgisayar uyku modundayken köprüye bağlanılamaz."
    )
    return 0


def _doctor(args: argparse.Namespace) -> int:
    from .doctor import format_json, format_text, has_errors, run_doctor

    checks = run_doctor(
        config_path=args.config,
        host_override=args.host,
        port_override=args.port,
    )
    print(format_json(checks) if args.json else format_text(checks), flush=True)
    return 1 if has_errors(checks) else 0


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if hasattr(signal, "SIGBREAK"):
        # uvicorn re-raises the signal that stopped it once it has shut down. The
        # default SIGBREAK action (Ctrl+Break, closing the console window) ends
        # the process on the spot, skipping the tailscale serve cleanup below.
        signal.signal(signal.SIGBREAK, _interrupt)
    if args.command is None:
        _redirect_output(args.log_file)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    if args.command == DOCTOR:
        return _doctor(args)
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    if args.command == ROTATE_TOKEN:
        return _rotate_token(args)
    if args.command == SWITCH:
        return _switch(args)
    if args.command == CHECK:
        return _check(args)
    if args.command == AUDIT:
        return _audit(args)
    if args.command is not None:
        return _autostart(args)

    # Imported late so --help and --version work without the heavy dependencies.
    from .config import ConfigError, find_cli_path, load_config
    from .identity import TailscaleGuard
    from .peer import service_peer_check
    from .tailscale import TailscaleError, TailscaleManager

    try:
        config = load_config(args.config)
        if args.host or args.port:
            config = dataclasses.replace(config, host=args.host or config.host, port=args.port or config.port)
        cli_path, _ = find_cli_path(config.cli_path)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    sockets: list[socket.socket] = []
    ts_manager: TailscaleManager | None = None
    guard: TailscaleGuard | None = None
    try:
        sockets.append(bind(config.host, config.port))
        if args.tailscale:
            # Bound before tailscale serve points at it, so a busy port fails first.
            # The guard starts fail-closed and opens only once setup_serve succeeds
            # and allowed logins are known.
            sockets.append(bind("127.0.0.1", config.tailscale_local_port))
            peer_check = service_peer_check() if config.tailscale_verify_peer and os.name == "nt" else None
            if peer_check is None:
                log.warning("tailscale.verify_peer kapalı: Tailscale portuna bu bilgisayardaki her program bağlanabilir.")
            guard = TailscaleGuard.pending(config.tailscale_local_port, peer_check)
            ts_manager = TailscaleManager(
                guard=guard,
                https_port=config.tailscale_https_port,
                local_port=config.tailscale_local_port,
                allowed_logins=config.tailscale_allowed_logins,
                cli_path=config.tailscale_cli_path,
            )
            ts_manager.start()
        return _serve(args, config, cli_path, sockets, guard, ts_manager)
    except KeyboardInterrupt:
        return 0
    except TailscaleError as e:
        log.error("Tailscale kullanılamıyor:\n%s", e)
        return 3
    except OSError as e:
        log.error("%s", e)
        return 2
    finally:
        if ts_manager is not None:
            ts_manager.close()
        for sock in sockets:
            sock.close()


def _serve(args: argparse.Namespace, config, cli_path, sockets, guard, ts_manager) -> int:  # type: ignore[no-untyped-def]
    import uvicorn

    from .agents import AgentRegistry
    from .catalog import CLI_LOADERS, ModelCatalog
    from .hub import Hub
    from .ides import find_ides
    from .security import TOKEN_FILE_NAME, is_loopback_host, load_or_create_token, pairing_url
    from .server import Bridge, create_app
    from .sessions import SessionManager
    from .store import Store
    from .switches import delete_terminal_key

    token, created = load_or_create_token(config.data_dir, rotate=args.rotate_token)
    if args.rotate_token:
        delete_terminal_key(config.data_dir)
    tailscale_url = ts_manager.https_url if ts_manager is not None else None
    if created or args.qr or args.show_url:
        show_pairing(pairing_url(config.host, config.port, token, tailscale_url=tailscale_url),
                     to_console=args.log_file is None, qr=created or args.qr, show_url=args.show_url)
    else:
        log.info("Token: %s (QR kodu tekrar görmek için --qr)", config.data_dir / TOKEN_FILE_NAME)
        if tailscale_url:
            log.info("Telefon Tailscale adresini henüz bilmiyorsa QR'ı yeniden okutun: --tailscale --qr")

    registry = AgentRegistry(config)
    for _agent, backend in registry.backends():
        where = f" ({backend.command[-1]})" if backend.command else ""
        if backend.available:
            log.info("%s: hazır%s", backend.title, where)
        else:
            log.warning("%s: %s%s", backend.title, backend.message, where)
    if config.allowed_roots:
        for root in config.allowed_roots:
            log.info("İzinli kök: %s", root)
    else:
        log.warning("allowed_roots boş: hiçbir oturum açılamaz. Düzenleyin: %s", config.source_path)
    if not is_loopback_host(config.host):
        log.warning(
            "Köprü %s adresinde dinliyor; bu ağdaki herkes bağlanmayı deneyebilir. "
            "Tek koruma token'dır, yalnızca güvendiğiniz ağlarda kullanın.",
            config.host,
        )

    store = Store(config.data_dir / "kumanda.db")
    hub = Hub()
    manager = SessionManager(config=config, store=store, hub=hub, cli_path=cli_path, registry=registry)
    catalog = ModelCatalog(loaders=CLI_LOADERS)
    ides = find_ides()
    for ide in ides:
        log.info("IDE: %s (%s)", ide.title, ide.exe)
    app = create_app(Bridge(config=config, token=token, store=store, hub=hub, manager=manager, catalog=catalog,
                            ides=ides, token_dir=config.data_dir), guard)
    log.info("Test sayfası: http://%s:%s/", config.host, config.port)
    # No reload/workers: on Windows those switch uvicorn to a selector loop,
    # which cannot start the agent subprocesses. One server and one lifespan
    # over one or two sockets; the second one is only for tailscale serve.
    server = uvicorn.Server(server_config(app, config.host, config.port, args.log_level))
    try:
        server.run(sockets=sockets)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
