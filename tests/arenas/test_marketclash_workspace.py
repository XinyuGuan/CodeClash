"""Verify market code is available locally while reference solutions stay outside the image."""

from pathlib import Path

import pytest

ARENA = Path(__file__).resolve().parents[2] / "codeclash/arenas/marketclash"

def test_runtime_and_docker_context_do_not_ship_reference_solutions():
    runtime = ARENA / "runtime"
    assert not (runtime / "multi_asset_strategy.py").exists()
    for path in runtime.rglob("*.py"):
        source = path.read_text()
        assert "from multi_asset_strategy" not in source
        assert "class Arbitrage" not in source
        assert "def opportunities(" not in source
    docker = (ARENA / "MarketClash.Dockerfile").read_text()
    assert "multi_baselines" not in docker and "/runtime/ /workspace/" in docker
    assert "**/__pycache__/" in (ARENA / "MarketClash.Dockerfile.dockerignore").read_text()


def test_minimal_image_context_excludes_results_references_and_bytecode(tmp_path):
    from codeclash.arenas.marketclash.images import prepare_context

    prepare_context(tmp_path)
    paths = [str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*")]
    assert "codeclash/arenas/marketclash/runtime/run_market.py" in paths
    assert not any("multi_baselines" in p or "multi_asset_strategy" in p or "__pycache__" in p for p in paths)
    assert not (tmp_path / "experiments").exists()


def test_missing_historical_image_is_not_rebuilt_from_new_code(monkeypatch):
    from tests.arenas.test_marketclash import make_arena

    arena = make_arena({"market": "multi-pair-v1"})
    calls = []

    def missing(cmd, **kwargs):
        calls.append(cmd)
        return type("Result", (), {"returncode": 1})()

    monkeypatch.setattr("codeclash.arenas.marketclash.marketclash.subprocess.run", missing)
    with pytest.raises(RuntimeError, match="Restore the frozen"):
        arena.build_image()
    assert calls == [["docker", "image", "inspect", "codeclash/marketclash:multi-v1"]]
