from __future__ import annotations

import io
import os
import subprocess
import sys

from platybus.cli._output import tolerate_unencodable_output


def test_unencodable_characters_are_replaced() -> None:
    # regression: `platybus logs` crashed with UnicodeEncodeError in a cp1251 console
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1251", newline="\n")
    tolerate_unencodable_output(stream)
    stream.write("ok ✓ → привет\n")
    stream.flush()
    assert raw.getvalue().decode("cp1251") == "ok ? ? привет\n"


def test_console_script_survives_a_legacy_encoding() -> None:
    code = "from platybus.cli import _output as o; o.tolerate_unencodable_output(); print('✓ →')"
    out = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONIOENCODING": "cp1251"},
        capture_output=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == b"? ?"
