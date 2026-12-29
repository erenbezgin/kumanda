"""Command line entry point: ``python -m kumanda_bridge``."""

from __future__ import annotations

import argparse
import dataclasses
import ipaddress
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
LOG_FILE_MAX_BYTES = 5 * 1024 * 1024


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
    parser.add_argument("--json", action="store_true", help="doctor çıktısını JSON olarak yaz")
    parser.add_argument("--version", action="version", version=f"kumanda-bridge {__version__}")
    parser.add_argument(
        "command", nargs="?", choices=[INSTALL_AUTOSTART, UNINSTALL_AUTOSTART, ROTATE_TOKEN, DOCTOR],
        help="install-autostart / uninstall-autostart: Windows oturumu açılınca köprüyü pencere açmadan "
             "başlatan görevi kur ya da kaldır (verilen --config/--tailscale/--host/--port seçenekleriyle). "
             "rotate-token: yeni token üret; eski token geçersiz olur, çalışan köprü bağlı cihazları keser. "
             "doctor: köprü, Tailscale, görev ve güç ayarlarını değiştirmeden kontrol et (--json ile JSON çıktı).",
    )
    return parser.parse_args(argv)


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


def _rotate_token(args: argparse.Namespace) -> int:
    from .config import ConfigError, load_config
    from .security import load_or_create_token, pairing_url

    try:
        config = load_config(args.config)
    except ConfigError as e:
        log.error("%s", e)
        return 2
    if args.host or args.port:
        config = dataclasses.replace(config, host=args.host or config.host, port=args.port or config.port)
    token, _ = load_or_create_token(config.data_dir, rotate=True)
    print("Yeni token üretildi; eski token artık geçersiz. Çalışan bir köprü birkaç saniye içinde yeni token'a "
          "geçer ve bağlı cihazları keser. Telefonu yeniden eşleştirin.", flush=True)
    tailscale_url = _tailscale_url(config) if args.tailscale else None
    show_pairing(pairing_url(config.host, config.port, token, tailscale_url=tailscale_url),
                 to_console=args.log_file is None, qr=True, show_url=args.show_url)
    return 0


def server_config(app: object, host: str, port: int, log_level: str):  # type: ignore[no-untyped-def]
    """uvicorn settings. proxy_headers is off: by default uvicorn believes
    X-Forwarded-For from 127.0.0.1 and replaces the client address with it,
    and tailscale serve sends that header. The Tailscale check needs the real
    TCP peer to find the process behind the connection."""
    import uvicorn

    return uvicorn.Config(app, host=host, port=port, log_level=log_level, ws_max_size=4 * 1024 * 1024,
                          proxy_headers=False)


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

    token, created = load_or_create_token(config.data_dir, rotate=args.rotate_token)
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
