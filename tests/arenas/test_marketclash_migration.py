"""Full-day regression against results produced by the frozen pre-migration engine."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/marketclash"


def test_migrated_runtime_and_reference_policies_match_source_bytes():
    manifest = json.loads((FIXTURES / "migration-source.json").read_text())
    for name, expected in manifest["byte_identical_files"].items():
        assert hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == expected, name
    derived = manifest["derived_market"]
    assert json.loads((ROOT / derived["file"]).read_text()) == derived["params"]


def test_full_day_logs_match_frozen_source(tmp_path):
    output = tmp_path / "replayed.json"
    subprocess.run(
        [sys.executable, str(FIXTURES / "replay.py"),
         str(ROOT / "codeclash/arenas/marketclash"),
         str(FIXTURES / "scenarios.json"), str(output)],
        check=True, capture_output=True, text=True, timeout=120,
    )
    actual = json.loads(output.read_text())
    expected = json.loads((FIXTURES / "expected.json").read_text())
    assert set(actual) == set(expected)
    for case in actual:
        assert actual[case] == expected[case], case
