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
    """Structural checks on every hand-written Pine file.

    They cannot replace the TradingView compiler, but each one corresponds to a
    mistake that was actually made in this repository.
    """

    @classmethod
    def setUpClass(cls):
        folder = Path(__file__).resolve().parent.parent / "tradingview"
        cls.sources = {p.name: p.read_text() for p in sorted(folder.glob("*.pine"))}
        assert cls.sources, "no pine files found"

    def each(self):
        for name, text in self.sources.items():
            yield name, text, text.splitlines()

    @staticmethod
    def _enclosing_blocks(lines, index):
        line = lines[index]
        indent = len(line) - len(line.lstrip())
        blocks = []
        for prev in reversed(lines[:index]):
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

    @staticmethod
    def _functions(lines):
        """name -> (start index, body lines) for every `name(...) =>` block.

        Signatures may wrap over several lines, so the header is joined until
        one of them ends with `=>`.
        """
        out = {}
        index = 0
        while index < len(lines):
            line = lines[index]
            match = re.match(r"(\w+)\s*\(", line)
            if line.startswith(" ") or not match:
                index += 1
                continue
            header_end = index
            while header_end < len(lines) and not lines[header_end].rstrip().endswith("=>"):
                nxt = header_end + 1
                if nxt >= len(lines) or (lines[nxt].strip() and not lines[nxt].startswith(" ")):
                    header_end = -1
                    break
                header_end = nxt
            if header_end < 0:
                index += 1
                continue
            body = []
            for follow in lines[header_end + 1:]:
                if follow.strip() and not follow.startswith(" "):
                    break
                body.append(follow)
            out[match.group(1)] = (index, body)
            index = header_end + 1
        return out

    def test_has_version_and_indicator(self):
        for name, text, lines in self.each():
            self.assertEqual(lines[0], "//@version=5", name)
            self.assertIn("indicator(", text, name)

    def test_series_functions_are_not_inside_conditionals(self):
        """ta.* keeps internal state, so it must run on every bar."""
        for name, _text, lines in self.each():
            for index, line in enumerate(lines):
                if line.strip().startswith("//"):
                    continue
                if not re.search(r"\bta\.(pivot|lowest|highest|atr|sma|ema|rma)", line):
                    continue
                for block in self._enclosing_blocks(lines, index):
                    self.assertFalse(
                        block.startswith(("if ", "else", "for ", "while ")),
                        f"{name}: ta.* on line {index + 1} sits inside `{block}`",
                    )

    def test_does_not_shadow_pine_namespaces(self):
        reserved = {"size", "color", "line", "box", "label", "table", "math", "str",
                    "array", "shape", "location", "extend", "format", "position", "alert",
                    "session", "text", "display", "xloc", "yloc", "barmerge", "scale",
                    "currency", "strategy", "order", "plot", "input", "timeframe"}
        for name, _text, lines in self.each():
            for index, line in enumerate(lines):
                match = re.match(r"\s*(?:var\s+)?(?:float|int|bool|string)\s+(\w+)\s*=", line)
                if match:
                    self.assertNotIn(match.group(1), reserved,
                                     f"{name} line {index + 1} shadows a Pine namespace")

    def test_continuation_lines_use_a_non_multiple_of_four_indent(self):
        """Pine reads a wrapped line as a new statement unless its indent is odd."""
        checked = 0
        for name, _text, lines in self.each():
            code = [(i, l) for i, l in enumerate(lines)
                    if l.strip() and not l.strip().startswith("//")]
            for position, (index, line) in enumerate(code):
                if position == 0:
                    continue
                previous = code[position - 1][1].rstrip()
                stripped = line.strip()
                # " and" / " or" need the space: "anchor" ends with "or"
                trails = previous.endswith((",", "+", "?", "(", ":", " and", " or"))
                leads = stripped.startswith((":", "+ ", "? ", "and ", "or "))
                if not (trails or leads):
                    continue
                checked += 1
                indent = len(line) - len(line.lstrip())
                self.assertNotEqual(
                    indent % 4, 0,
                    f"{name} line {index + 1} continues the line before it but is "
                    f"indented {indent}, so Pine reads it as a new statement",
                )
        self.assertGreater(checked, 10, "the continuation check matched nothing")

    def test_every_array_loop_is_guarded_against_an_empty_array(self):
        """An empty array makes both loop shapes read index -1 and crash."""
        patterns = (r"for .*= 0 to array\.size\((\w+)\) - 1",
                    r"for .*= array\.size\((\w+)\) - 1 to 0")
        found = 0
        for name, _text, lines in self.each():
            for index, line in enumerate(lines):
                match = None
                for pattern in patterns:
                    match = match or re.search(pattern, line)
                if not match:
                    continue
                found += 1
                guarded = any(
                    re.search(rf"(array\.size\({match.group(1)}\)|\b\w+)\s*>\s*0", block)
                    for block in self._enclosing_blocks(lines, index)
                )
                self.assertTrue(guarded, f"{name}: array loop at line {index + 1} is unguarded")
        self.assertGreater(found, 3, "the loop check matched nothing - pattern rotted")

    def test_no_function_assigns_to_a_global(self):
        """Pine forbids it: "Cannot modify global variable in function"."""
        for name, _text, lines in self.each():
            declared = set()
            for line in lines:
                if line.startswith(" ") or line.startswith("//") or not line.strip():
                    continue
                match = re.match(r"(?:var\s+)?(?:float|int|bool|string|line|label|box|table|"
                                 r"color)?\s*(\w+)\s*(?::=|=)\s", line)
                if match and "=>" not in line:
                    declared.add(match.group(1))
            for function, (index, body) in self._functions(lines).items():
                for offset, line in enumerate(body):
                    assigned = re.match(r"\s*(\w+)\s*:=", line)
                    if assigned and assigned.group(1) in declared:
                        self.fail(f"{name}: {function}() assigns to the global "
                                  f"{assigned.group(1)!r} on line {index + offset + 2}")

    def test_tuple_returning_functions_are_destructured(self):
        """A bare call to a function whose last line is a tuple does not compile."""
        for name, _text, lines in self.each():
            tuple_funcs = {
                fn for fn, (_i, body) in self._functions(lines).items()
                if any(re.match(r"\s*\[[\w, ]+\]\s*$", b) for b in body[-3:] if b.strip())
            }
            for index, line in enumerate(lines):
                stripped = line.strip()
                for fn in tuple_funcs:
                    if re.match(rf"^{fn}\(", stripped) and not stripped.endswith("=>"):
                        self.fail(f"{name} line {index + 1}: {fn}() returns a tuple but the "
                                  f"call is not destructured")

    def test_var_state_is_not_shared_between_call_sites(self):
        """`var` inside a function is per call site.

        Calling such a function from inside another function gives every caller
        of the outer one the SAME state, which is almost never intended.
        """
        for name, _text, lines in self.each():
            functions = self._functions(lines)
            stateful = {fn for fn, (_i, body) in functions.items()
                        if any(re.match(r"\s+var\s", b) for b in body)}
            for outer, (_i, body) in functions.items():
                if outer in stateful:
                    continue
                for line in body:
                    for fn in stateful:
                        if re.search(rf"\b{fn}\(", line):
                            self.fail(
                                f"{name}: {outer}() calls {fn}(), which keeps `var` state - "
                                f"every caller of {outer}() would share one copy"
                            )

    def test_functions_do_not_use_undeclared_locals(self):
        """A leftover `x += 1` after a refactor does not compile.

        Anything assigned inside a function body must be declared there, be a
        parameter, or be a global the function only reads.
        """
        for name, _text, lines in self.each():
            globals_seen = set()
            for line in lines:
                if line.startswith(" ") or not line.strip() or line.strip().startswith("//"):
                    continue
                match = re.match(r"(?:var\s+)?(?:\w+\s+)?(\w+)\s*(?::=|=)\s", line)
                if match and "=>" not in line:
                    globals_seen.add(match.group(1))
            for function, (index, body) in self._functions(lines).items():
                header = " ".join(
                    lines[i] for i in range(index, min(index + 4, len(lines)))
                    if i == index or lines[i].startswith(" ")
                )
                params = set(re.findall(r"\b(\w+)\s*[,)]", header.split("(", 1)[-1]))
                declared = set(params)
                for offset, line in enumerate(body):
                    stripped = line.strip()
                    decl = re.match(r"(?:var\s+)?(?:float|int|bool|string|line|label|box|"
                                    r"color|table)\s+(\w+)\s*=", stripped)
                    if decl:
                        declared.add(decl.group(1))
                    for target in re.findall(r"^(\w+)\s*(?:\+=|-=|:=)", stripped):
                        if target not in declared and target not in globals_seen:
                            self.fail(
                                f"{name}: {function}() assigns to {target!r} on line "
                                f"{index + offset + 2} but never declares it"
                            )
                    for tup in re.findall(r"^\[([\w, ]+)\]\s*=", stripped):
                        declared.update(x.strip() for x in tup.split(","))

    def test_is_plain_ascii(self):
        for name, _text, lines in self.each():
            for index, line in enumerate(lines):
                for char in line:
                    self.assertLess(ord(char), 128, f"{name} line {index + 1}: non-ascii {char!r}")

    def test_brackets_balance(self):
        for name, text, _lines in self.each():
            body = re.sub(r'"(\\.|[^"\\])*"', '""', text)
            self.assertEqual(body.count("("), body.count(")"), name)
            self.assertEqual(body.count("["), body.count("]"), name)

    def test_state_changes_happen_on_closed_bars(self):
        for name, text, _lines in self.each():
            self.assertIn("if barstate.isconfirmed", text, name)
            self.assertIn("alert.freq_once_per_bar_close", text, name)
            self.assertIn("lookahead = barmerge.lookahead_off", text, name)
            self.assertNotIn("lookahead_on", text, name)


if __name__ == "__main__":
    unittest.main()
