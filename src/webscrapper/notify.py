"""Windows notifications for failed and degraded runs (D-012).

A toast is shown through Windows PowerShell 5.1 (powershell.exe, part of Windows), so nothing
is installed. The title and message reach the script through environment variables and are
added as XML text nodes, so no text from a run is ever parsed as code or markup. The process
is started and not waited for; on other systems, or if it cannot start, nothing is shown.
"""

import base64
import os
import subprocess
import sys
from collections.abc import Callable

# Windows PowerShell's own app id: Windows shows toasts only for a registered app id.
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
TITLE_VAR = "WEBSCRAPPER_TOAST_TITLE"
TEXT_VAR = "WEBSCRAPPER_TOAST_TEXT"
MAX_TEXT = 250  # a toast shows about three lines

_WINRT = "Windows.UI.Notifications, ContentType = WindowsRuntime"
SCRIPT = f"""
$ErrorActionPreference = 'Stop'
$m = [Windows.UI.Notifications.ToastNotificationManager, {_WINRT}]
$t = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$xml = $m::GetTemplateContent($t)
$nodes = $xml.GetElementsByTagName('text')
[void]$nodes.Item(0).AppendChild($xml.CreateTextNode($env:{TITLE_VAR}))
[void]$nodes.Item(1).AppendChild($xml.CreateTextNode($env:{TEXT_VAR}))
$m::CreateToastNotifier('{APP_ID}').Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""

Spawn = Callable[[list[str], dict[str, str]], object]


def _spawn(args: list[str], env: dict[str, str]) -> object:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(
        args,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
    )


def command() -> list[str]:
    encoded = base64.b64encode(SCRIPT.encode("utf-16-le")).decode("ascii")
    return [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-EncodedCommand",
        encoded,
    ]


def windows_toast(
    title: str, text: str, *, spawn: Spawn = _spawn, platform: str = sys.platform
) -> bool:
    """Show a toast; True if the PowerShell process was started."""
    if platform != "win32":
        return False
    if len(text) > MAX_TEXT:
        text = text[: MAX_TEXT - 1] + "…"
    env = {**os.environ, TITLE_VAR: title, TEXT_VAR: text}
    try:
        spawn(command(), env)
    except OSError:
        return False
    return True
