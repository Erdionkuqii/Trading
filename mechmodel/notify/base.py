"""Notifier protocol and message formatting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from ..core.candles import format_timeframe
from ..models import Signal


def format_signal(signal: Signal, style: str = "text") -> str:
    """Render a signal for a human.  ``style`` is ``text`` or ``markdown``."""
    ctx = signal.context
    arrow = "LONG" if signal.direction == "long" else "SHORT"
    head = f"{signal.instrument} {arrow} | {signal.model} model"
    rows = [
        ("time", signal.ts.strftime("%Y-%m-%d %H:%M UTC")),
        ("entry", f"{signal.entry:g} ({format_timeframe(signal.entry_tf)} IFVG)"),
        ("stop", f"{signal.stop:g}  (risk {signal.risk:g} pts)"),
        ("target", f"{signal.target:g}  (RR {signal.rr:.2f})"),
    ]
    level = ctx.get("external_level") or ctx.get("target_level")
    if level:
        label = "external" if ctx.get("external_level") else "target level"
        rows.append((label, f"{level.get('label')} @ {level.get('price')}"))
    sweep = ctx.get("sweep") or {}
    swing = sweep.get("swing")
    if swing:
        rows.append(("sweep", f"{swing['timeframe']} swing {swing['kind']} @ {swing['price']:g}"))
    elif sweep:
        rows.append(("sweep", f"{sweep.get('source', 'level tag')}"))
    if ctx.get("smt"):
        rows.append(("SMT", str(ctx["smt"].get("direction")) + " divergence"))
    if ctx.get("target_source"):
        rows.append(("target from", str(ctx["target_source"])))
    if ctx.get("sessions"):
        rows.append(("session", ", ".join(ctx["sessions"]) or "-"))

    if style == "markdown":
        body = "\n".join(f"**{key}**: {value}" for key, value in rows)
        return f"**{head}**\n{body}"
    body = "\n".join(f"  {key:<12} {value}" for key, value in rows)
    return f"{head}\n{body}"


class Notifier:
    """Base class - implement :meth:`send`."""

    name = "notifier"

    def send(self, signal: Signal) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def __call__(self, signal: Signal) -> None:
        self.send(signal)

    def close(self) -> None:
        return None


@dataclass
class MultiNotifier(Notifier):
    """Fan a signal out to several sinks; one failing sink never blocks the rest."""

    sinks: list[Notifier] = field(default_factory=list)
    errors: list[tuple[str, Exception]] = field(default_factory=list, init=False)
    name = "multi"

    def send(self, signal: Signal) -> None:
        for sink in self.sinks:
            try:
                sink.send(signal)
            except Exception as exc:  # noqa: BLE001 - alerting must not crash the engine
                self.errors.append((sink.name, exc))

    def close(self) -> None:
        for sink in self.sinks:
            sink.close()


def build_notifier(specs: Sequence[str]) -> Notifier:
    """Build a notifier from CLI-style specs.

    ``console``, ``desktop``, ``file:/path/to/signals.log``,
    ``discord:<webhook-url>``, ``telegram:<bot-token>:<chat-id>``.
    """
    from .console import ConsoleNotifier, DesktopNotifier, FileNotifier
    from .webhooks import DiscordNotifier, TelegramNotifier

    sinks: list[Notifier] = []
    for spec in specs:
        spec = spec.strip()
        if not spec:
            continue
        kind, _, rest = spec.partition(":")
        kind = kind.lower()
        if kind == "console":
            sinks.append(ConsoleNotifier())
        elif kind == "desktop":
            sinks.append(DesktopNotifier())
        elif kind == "file":
            sinks.append(FileNotifier(rest))
        elif kind == "discord":
            sinks.append(DiscordNotifier(rest))
        elif kind == "telegram":
            token, _, chat_id = rest.rpartition(":")
            if not token or not chat_id:
                raise ValueError("telegram spec must be telegram:<token>:<chat_id>")
            sinks.append(TelegramNotifier(token, chat_id))
        else:
            raise ValueError(f"unknown notifier {spec!r}")
    if len(sinks) == 1:
        return sinks[0]
    return MultiNotifier(sinks or [ConsoleNotifier()])
