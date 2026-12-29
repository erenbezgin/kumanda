"""Start the bridge at Windows logon, without a window (Task Scheduler).

``install-autostart`` registers a task that runs ``pythonw.exe -m
kumanda_bridge ...`` with the same options when this Windows user logs on.
pythonw has no console, so the bridge writes its log to a file.
``uninstall-autostart`` removes the task. The task runs as the logged-on
user with normal rights, only while that user is logged on; a sleeping
computer is not reachable.
"""

from __future__ import annotations

import getpass
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from .tailscale import CommandResult, Runner, run_command

TASK_NAME = "kumanda-bridge"
LOGON_DELAY = "PT30S"  # let Tailscale and the network come up first
RESTART_INTERVAL = "PT1M"
RESTART_COUNT = 10
TASK_NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class AutostartError(RuntimeError):
    pass


def windowless_python(python: str | None = None) -> str:
    """pythonw.exe next to the running python.exe (same venv)."""
    exe = Path(python or sys.executable)
    candidate = exe.with_name("pythonw.exe")
    if candidate.is_file():
        return str(candidate)
    if exe.name.lower() == "pythonw.exe":
        return str(exe)
    raise AutostartError(
        f"{exe.parent} içinde pythonw.exe yok; pencere açmadan başlatılamaz.\n"
        "Düzeltme: köprüyü bridge\\.venv'deki python ile çalıştırın (README → Kurulum)."
    )


def current_user() -> str:
    domain = os.environ.get("USERDOMAIN")
    user = os.environ.get("USERNAME") or getpass.getuser()
    return f"{domain}\\{user}" if domain else user


def task_xml(*, user: str, command: str, arguments: str, workdir: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>kumanda köprüsü: oturum açılınca pencere açmadan başlar (kumanda_bridge install-autostart).</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
      <Delay>{LOGON_DELAY}</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>{RESTART_INTERVAL}</Interval>
      <Count>{RESTART_COUNT}</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _check(result: CommandResult, what: str) -> None:
    if result.returncode != 0:
        out = result.output or "-"
        hint = ""
        if "denied" in out.lower() or "erişim engellendi" in out.lower():
            hint = "\nDüzeltme: Görev Zamanlayıcı bu görevi oluşturmaya izin vermedi; komutu yönetici olarak deneyin."
        raise AutostartError(f"{what} başarısız oldu (schtasks kod {result.returncode}): {out}{hint}")


def install(
    bridge_args: Sequence[str],
    *,
    workdir: str,
    python: str | None = None,
    user: str | None = None,
    task_name: str = TASK_NAME,
    run: Runner = run_command,
) -> str:
    """Register (or replace) the logon task; returns the command it will run."""
    command = windowless_python(python)
    arguments = subprocess.list2cmdline(["-m", "kumanda_bridge", *bridge_args])
    xml = task_xml(user=user or current_user(), command=command, arguments=arguments, workdir=workdir)
    # schtasks reads the task definition reliably only as UTF-16 with a BOM.
    fd, path = tempfile.mkstemp(prefix="kumanda-task-", suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(xml)
        _check(run(["schtasks", "/Create", "/TN", task_name, "/XML", path, "/F"], 30), "Görev oluşturma")
    finally:
        os.unlink(path)
    return f"{command} {arguments}"


def is_installed(task_name: str = TASK_NAME, *, run: Runner = run_command) -> bool:
    return run(["schtasks", "/Query", "/TN", task_name], 30).returncode == 0


@dataclass(frozen=True)
class TaskInfo:
    """Exec action and key settings parsed from ``schtasks /Query /XML``."""

    name: str
    command: str
    arguments: str
    workdir: str
    enabled: bool = True
    restart_interval: str = ""
    restart_count: int | None = None


def parse_task_xml(xml_text: str, *, name: str = TASK_NAME) -> TaskInfo:
    """Extract command, arguments, working directory and settings from Task Scheduler XML."""
    cleaned = re.sub(r"^\s*<\?xml[^?]*\?>\s*", "", xml_text.lstrip("\ufeff"))
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError as e:
        raise AutostartError(f"Görev XML'i okunamadı: {e}") from e

    def find_text(path: str) -> str:
        node = root.find(path, TASK_NS)
        if node is None:
            node = root.find(path.replace("t:", ""))
        return (node.text or "").strip() if node is not None else ""

    command = find_text("t:Actions/t:Exec/t:Command")
    arguments = find_text("t:Actions/t:Exec/t:Arguments")
    workdir = find_text("t:Actions/t:Exec/t:WorkingDirectory")
    enabled = find_text("t:Settings/t:Enabled").lower() != "false"
    restart_interval = find_text("t:Settings/t:RestartOnFailure/t:Interval")
    count_text = find_text("t:Settings/t:RestartOnFailure/t:Count")
    restart_count = int(count_text) if count_text.isdigit() else None
    return TaskInfo(
        name=name,
        command=command,
        arguments=arguments,
        workdir=workdir,
        enabled=enabled,
        restart_interval=restart_interval,
        restart_count=restart_count,
    )


def query_task(task_name: str = TASK_NAME, *, run: Runner = run_command) -> TaskInfo | None:
    """Read the registered task's XML; None if no such task exists."""
    result = run(["schtasks", "/Query", "/TN", task_name, "/XML"], 30)
    if result.timed_out or result.returncode == -1:
        raise AutostartError(f"schtasks çalıştırılamadı: {result.output or 'zaman aşımı'}")
    if result.returncode != 0:
        out = result.output.lower()
        if "denied" in out or "erişim engellendi" in out:
            raise AutostartError(
                f"Görev sorgulanamadı (erişim engellendi): {result.output}\n"
                "Düzeltme: komutu görevi kuran Windows kullanıcısıyla (gerekirse yönetici olarak) çalıştırın."
            )
        return None
    if not result.stdout.strip():
        raise AutostartError("schtasks boş XML döndürdü.")
    return parse_task_xml(result.stdout, name=task_name)


def uninstall(task_name: str = TASK_NAME, *, run: Runner = run_command) -> bool:
    """Remove the logon task; False if there was none."""
    if not is_installed(task_name, run=run):
        return False
    _check(run(["schtasks", "/Delete", "/TN", task_name, "/F"], 30), "Görev silme")
    return True
