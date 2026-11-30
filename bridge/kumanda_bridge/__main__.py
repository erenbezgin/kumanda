"""Command line entry point: ``python -m kumanda_bridge``."""

from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from . import __version__

log = logging.getLogger("kumanda_bridge")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m kumanda_bridge",
        description="kumanda köprüsü: bu bilgisayardaki AI kodlama agent'larını telefondan kontrol edin.",
    )
    parser.add_argument("--config", type=Path, help="config dosyası (varsayılan: bridge/config.toml)")
    parser.add_argument("--host", help="server.host ayarını geçersiz kılar")
    parser.add_argument("--port", type=int, help="server.port ayarını geçersiz kılar")
    parser.add_argument("--qr", action="store_true", help="eşleştirme QR kodunu tekrar göster")
    parser.add_argument("--rotate-token", action="store_true", help="yeni token üret (eşleşmiş cihazlar yeniden eşleşmeli)")
    parser.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    parser.add_argument("--version", action="version", version=f"kumanda-bridge {__version__}")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except (AttributeError, ValueError):
            pass
    logging.basicConfig(
        level=args.log_level.upper(),
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    # Imported late so --help and --version work without the heavy dependencies.
    import uvicorn

    from .agents import AgentRegistry
    from .catalog import CLI_LOADERS, ModelCatalog
    from .config import ConfigError, find_cli_path, load_config
    from .hub import Hub
    from .ides import find_ides
    from .security import TOKEN_FILE_NAME, is_loopback_host, load_or_create_token, pairing_url, print_pairing
    from .server import Bridge, create_app
    from .sessions import SessionManager
    from .store import Store

    try:
        config = load_config(args.config)
        if args.host or args.port:
            config = dataclasses.replace(config, host=args.host or config.host, port=args.port or config.port)
        cli_path, _ = find_cli_path(config.cli_path)
    except ConfigError as e:
        log.error("%s", e)
        return 2

    token, created = load_or_create_token(config.data_dir, rotate=args.rotate_token)
    if created or args.qr:
        print(
            "\nTelefonu eşleştirmek için QR kodu okutun. Kod erişim token'ını içerir; paylaşmayın.\n",
            flush=True,
        )
        print_pairing(pairing_url(config.host, config.port, token))
    else:
        log.info("Token: %s (QR kodu tekrar görmek için --qr)", config.data_dir / TOKEN_FILE_NAME)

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
                            ides=ides))
    log.info("Test sayfası: http://%s:%s/", config.host, config.port)
    try:
        # No reload/workers: on Windows those switch uvicorn to a selector loop,
        # which cannot start the agent subprocesses.
        uvicorn.run(app, host=config.host, port=config.port, log_level=args.log_level, ws_max_size=4 * 1024 * 1024)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
