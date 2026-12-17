"""The CLI's full-screen interface (Textual): `pukumahi` with no subcommand."""

from __future__ import annotations

from pukumahi.tui.app import PukumahiApp


def run(url: str) -> int:
    PukumahiApp(url).run()
    return 0


__all__ = ["PukumahiApp", "run"]
