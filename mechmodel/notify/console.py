"""Local notifiers: stdout, a log file, and desktop notifications."""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from ..models import Signal
from .base import Notifier, format_signal


@dataclass
class ConsoleNotifier(Notifier):
    stream: object = sys.stdout
    name: str = "console"

    def send(self, signal: Signal) -> None:
        print("\n" + "=" * 60, file=self.stream)
        print(format_signal(signal), file=self.stream)
        print("=" * 60, file=self.stream, flush=True)


@dataclass
class FileNotifier(Notifier):
    """Append one JSON line per signal - easy to tail or post-process."""

    path: str | Path
    name: str = "file"

    def send(self, signal: Signal) -> None:
        import json

        with Path(self.path).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(signal.to_dict(), default=str) + "\n")


@dataclass
class DesktopNotifier(Notifier):
    """``notify-send`` (Linux), ``osascript`` (macOS); silently degrades."""

    name: str = "desktop"

    def send(self, signal: Signal) -> None:
        title = f"{signal.instrument} {signal.direction.upper()} - {signal.model}"
        body = (
            f"entry {signal.entry:g} / stop {signal.stop:g} / "
            f"target {signal.target:g} (RR {signal.rr:.2f})"
        )
        if shutil.which("notify-send"):
            subprocess.run(["notify-send", title, body], check=False)
        elif shutil.which("osascript"):
            script = f'display notification "{body}" with title "{title}"'
            subprocess.run(["osascript", "-e", script], check=False)
        else:  # pragma: no cover - depends on the host
            print(f"[desktop] {title}: {body}", flush=True)
