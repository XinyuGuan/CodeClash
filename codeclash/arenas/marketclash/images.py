"""Build the multi-v2 agent image from a minimal context with no references or experiment data."""

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from codeclash.arenas.marketclash.runtime.multi_asset_spec import MULTI_IMAGE

ARENA = Path(__file__).resolve().parent


def prepare_context(target: Path):
    runtime = target / "codeclash/arenas/marketclash/runtime"
    shutil.copytree(ARENA / "runtime", runtime, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    shutil.copyfile(ARENA / "MarketClash.Dockerfile", target / "Dockerfile")
    if any("multi_asset_strategy" in p.name for p in runtime.rglob("*")):
        raise ValueError("Reference strategy found in agent runtime")


def build_multi_image(*, rebuild=False):
    if not rebuild and subprocess.run(["docker", "image", "inspect", MULTI_IMAGE], capture_output=True).returncode == 0:
        return
    with tempfile.TemporaryDirectory(prefix="marketclash-multi-image-") as tmp:
        context = Path(tmp)
        prepare_context(context)
        subprocess.run(["docker", "build", "-t", MULTI_IMAGE, str(context)], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rebuild", action="store_true")
    build_multi_image(rebuild=parser.parse_args().rebuild)
