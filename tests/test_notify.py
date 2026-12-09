"""D-012: the Windows notification is built safely and never breaks the worker."""

import base64

from webscrapper import notify


def decoded(args: list[str]) -> str:
    return base64.b64decode(args[args.index("-EncodedCommand") + 1]).decode("utf-16-le")


def test_toast_passes_text_through_the_environment_not_the_script() -> None:
    calls: list[tuple[list[str], dict[str, str]]] = []
    title, text = "x'; Remove-Item C:\\ #", "<b>run</b> $(whoami)"
    shown = notify.windows_toast(
        title, text, spawn=lambda a, e: calls.append((a, e)), platform="win32"
    )
    assert shown is True
    [(args, env)] = calls
    assert args[0] == "powershell.exe" and "-NoProfile" in args
    script = decoded(args)
    assert "CreateTextNode($env:WEBSCRAPPER_TOAST_TITLE)" in script
    assert title not in script and text not in script
    assert env[notify.TITLE_VAR] == title and env[notify.TEXT_VAR] == text


def test_long_text_is_shortened() -> None:
    calls: list[dict[str, str]] = []
    notify.windows_toast("t", "x" * 1000, spawn=lambda a, e: calls.append(e), platform="win32")
    assert len(calls[0][notify.TEXT_VAR]) == notify.MAX_TEXT


def test_no_toast_off_windows_or_when_powershell_is_missing() -> None:
    calls: list[object] = []
    assert not notify.windows_toast("t", "m", spawn=lambda a, e: calls.append(a), platform="linux")
    assert calls == []

    def missing(args: list[str], env: dict[str, str]) -> object:
        raise FileNotFoundError("powershell.exe")

    assert not notify.windows_toast("t", "m", spawn=missing, platform="win32")
