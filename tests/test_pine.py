"""The exported TradingView overlay."""

import re
import tempfile
import unittest
from pathlib import Path

from mechmodel.cli import main
from mechmodel.engine import Engine
from mechmodel.pine import MAX_SIGNALS, render_signal_overlay

from tests.scenarios import mech_candles, mech_config


class PineExportTests(unittest.TestCase):
    def setUp(self):
        self.signals = Engine(mech_config()).run(mech_candles())
        self.assertEqual(len(self.signals), 1)
        self.source = render_signal_overlay(self.signals, instrument="ES")

    def test_header_and_version(self):
        self.assertTrue(self.source.startswith("//@version=5"))
        self.assertIn("indicator(", self.source)
        self.assertIn("1 signal(s) for ES", self.source)

    def test_payload_encodes_the_signal(self):
        payload = re.search(r'^data = "(.*)"$', self.source, re.MULTILINE).group(1)
        fields = payload.split(",")
        self.assertEqual(len(fields), 7)
        signal = self.signals[0]
        self.assertEqual(int(fields[0]), int(signal.ts.timestamp() * 1000))
        self.assertEqual(fields[1], "-1")                    # short
        self.assertEqual(float(fields[2]), signal.entry)
        self.assertEqual(float(fields[3]), signal.stop)
        self.assertEqual(float(fields[4]), signal.target)
        self.assertEqual(fields[5], "mech")
        self.assertEqual(fields[6], "1m")

    def test_balanced_quotes_and_no_stray_semicolon(self):
        payload = re.search(r'^data = "(.*)"$', self.source, re.MULTILINE).group(1)
        self.assertNotIn('"', payload)
        self.assertFalse(payload.endswith(";"))
        # the newline escapes must survive into Pine as \n, not a real newline
        self.assertIn("\\nE  ", self.source)

    def test_empty_signal_list_still_renders(self):
        source = render_signal_overlay([])
        self.assertIn('data = ""', source)
        self.assertIn("0 signal(s)", source)

    def test_signals_are_sorted_and_capped(self):
        class Fake:
            def __init__(self, i):
                from datetime import datetime, timedelta, timezone

                self.ts = datetime(2024, 1, 2, tzinfo=timezone.utc) + timedelta(minutes=i)
                self.direction = "long"
                self.entry, self.stop, self.target = 1.0, 0.5, 2.0
                self.model, self.entry_tf = "mech", 1

        source = render_signal_overlay([Fake(i) for i in range(MAX_SIGNALS + 50)])
        payload = re.search(r'^data = "(.*)"$', source, re.MULTILINE).group(1)
        self.assertEqual(len(payload.split(";")), MAX_SIGNALS)
        self.assertIn("newest", source)

    def test_cli_writes_the_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "signals.pine"
            import contextlib, io

            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["export-pine", "--days", "2", "--out", str(out)])
            self.assertEqual(code, 0)
            text = out.read_text()
            self.assertTrue(text.startswith("//@version=5"))
            self.assertIn("plotshape(", text)


class PineSourceTests(unittest.TestCase):
    """Structural checks on the hand-written live indicator."""

    def setUp(self):
        self.path = Path(__file__).resolve().parent.parent / "tradingview" / "mech_model.pine"
        self.text = self.path.read_text()
        self.lines = self.text.splitlines()

    def test_has_version_and_indicator(self):
        self.assertEqual(self.lines[0], "//@version=5")
        self.assertIn('indicator("Mech & Continuation Model"', self.text)

    def _enclosing_blocks(self, index):
        """Block headers (if/for/while) that contain the line at ``index``."""
        line = self.lines[index]
        indent = len(line) - len(line.lstrip())
        blocks = []
        for prev in reversed(self.lines[:index]):
            stripped = prev.strip()
            if not stripped or stripped.startswith("//"):
                continue
            prev_indent = len(prev) - len(prev.lstrip())
            if prev_indent < indent:
                blocks.append(stripped)
                indent = prev_indent
                if indent == 0:
                    break
        return blocks

    def test_series_functions_are_not_inside_conditionals(self):
        """ta.* keeps internal state, so it must run on every bar.

        Inside a function body is fine - the function itself is called
        unconditionally - but inside an if/for block it is not.
        """
        for index, line in enumerate(self.lines):
            if line.strip().startswith("//"):
                continue
            if not re.search(r"\bta\.(pivot|lowest|highest|atr|sma|ema|rma)", line):
                continue
            for block in self._enclosing_blocks(index):
                self.assertFalse(
                    block.startswith(("if ", "else", "for ", "while ")),
                    f"ta.* on line {index + 1} sits inside `{block}`",
                )

    def test_does_not_shadow_pine_namespaces(self):
        reserved = {"size", "color", "line", "box", "label", "table", "math", "str",
                    "array", "shape", "location", "extend", "format", "position", "alert",
                    "session", "text", "display", "xloc", "yloc", "barmerge", "scale",
                    "currency", "strategy", "order", "plot", "input", "timeframe"}
        for number, line in enumerate(self.lines, 1):
            match = re.match(r"\s*(?:var\s+)?(?:float|int|bool|string)\s+(\w+)\s*=", line)
            if match:
                self.assertNotIn(match.group(1), reserved,
                                 f"line {number} shadows a Pine namespace")

    def _code_lines(self):
        """(index, line) for lines that carry code."""
        for index, line in enumerate(self.lines):
            stripped = line.strip()
            if stripped and not stripped.startswith("//"):
                yield index, line

    def test_continuation_lines_use_a_non_multiple_of_four_indent(self):
        """Pine reads a wrapped line as a new statement unless its indent is odd.

        A line continues the one before it when that line ends on an operator or
        an open bracket. Those are the lines whose indent must not be a
        multiple of four.
        """
        code = list(self._code_lines())
        checked = 0
        for position, (index, line) in enumerate(code):
            if position == 0:
                continue
            previous = code[position - 1][1].rstrip()
            stripped = line.strip()
            trails = previous.endswith((",", "+", "?", "(", ":", "and", "or"))
            leads = stripped.startswith((":", "+ ", "? ", "and ", "or "))
            if not (trails or leads):
                continue
            checked += 1
            indent = len(line) - len(line.lstrip())
            self.assertNotEqual(
                indent % 4, 0,
                f"line {index + 1} continues line {code[position - 1][0] + 1} "
                f"but is indented {indent}, so Pine reads it as a new statement",
            )
        self.assertGreater(checked, 10, "the continuation check matched nothing")

    def test_every_array_loop_is_guarded_against_an_empty_array(self):
        """An empty array makes both loop shapes read index -1 and crash.

        Pine picks the step direction itself, so `for i = 0 to size - 1` on an
        empty array runs i = 0 then i = -1 - an out-of-bounds read at runtime,
        not a compile error. The guard may sit several blocks up, so walk the
        enclosing blocks rather than a fixed window.
        """
        patterns = (
            r"for .*= 0 to array\.size\((\w+)\) - 1",
            r"for .*= array\.size\((\w+)\) - 1 to 0",
        )
        found = 0
        for index, line in enumerate(self.lines):
            match = None
            for pattern in patterns:
                match = match or re.search(pattern, line)
            if not match:
                continue
            found += 1
            name = match.group(1)
            blocks = self._enclosing_blocks(index)
            guarded = any(
                re.search(rf"(array\.size\({name}\)|\b\w+)\s*>\s*0", block)
                for block in blocks
            )
            self.assertTrue(
                guarded,
                f"array loop over {name} at line {index + 1} has no emptiness guard "
                f"in its enclosing blocks: {blocks}",
            )
        self.assertGreater(found, 3, "the loop check matched nothing - pattern rotted")

    def test_no_function_assigns_to_a_global(self):
        """Pine forbids it: "Cannot modify global variable in function".

        Reading a global inside a function is fine; `:=` on one is a compile
        error, and it is an easy mistake to make when refactoring a helper out
        of the main block.
        """
        globals_declared = set()
        for line in self.lines:
            if line.startswith(" ") or line.startswith("//") or not line.strip():
                continue
            match = re.match(r"(?:var\s+)?(?:float|int|bool|string|line|label|box|table|color)?\s*"
                             r"(\w+)\s*(?::=|=)\s", line)
            if match and "=>" not in line:
                globals_declared.add(match.group(1))

        in_function = False
        for index, line in enumerate(self.lines):
            stripped = line.strip()
            if not stripped or stripped.startswith("//"):
                continue
            indent = len(line) - len(line.lstrip())
            if indent == 0:
                in_function = stripped.endswith("=>")
                continue
            if not in_function:
                continue
            assigned = re.match(r"(\w+)\s*:=", stripped)
            if assigned and assigned.group(1) in globals_declared:
                self.fail(
                    f"line {index + 1} assigns to the global "
                    f"{assigned.group(1)!r} inside a function: {stripped}"
                )

    def test_is_plain_ascii(self):
        """Smart quotes and dashes pasted into the Pine editor break parsing."""
        for number, line in enumerate(self.lines, 1):
            for char in line:
                self.assertLess(ord(char), 128,
                                f"non-ascii {char!r} on line {number}")

    def test_brackets_balance(self):
        body = re.sub(r'"(\\.|[^"\\])*"', '""', self.text)
        self.assertEqual(body.count("("), body.count(")"))
        self.assertEqual(body.count("["), body.count("]"))

    def test_state_changes_happen_on_closed_bars(self):
        self.assertIn("if barstate.isconfirmed", self.text)
        self.assertIn("alert.freq_once_per_bar_close", self.text)
        self.assertIn("lookahead = barmerge.lookahead_off", self.text)
        self.assertNotIn("lookahead_on", self.text)


if __name__ == "__main__":
    unittest.main()
