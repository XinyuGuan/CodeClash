#!/usr/bin/env python3
"""Submit a local workspace to MarketClash's host-side testing service."""

import argparse
import json
import os
import shutil
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("program", nargs="?", default="trader.py", help="program relative to /workspace")
    parser.add_argument("--sims", type=int, default=2, help="number of development trading days")
    parser.add_argument("--output", default="market-test-results", help="directory for public feedback")
    args = parser.parse_args()
    program = Path(args.program).resolve()
    if not program.is_file() or not program.is_relative_to(Path("/workspace")):
        parser.error("program must be a file within /workspace")
    if args.sims < 1:
        parser.error("--sims must be positive")
    exchange = Path("/market-service")
    job = exchange / f"test-{time.time_ns()}-{os.getpid()}"
    job.mkdir()
    request = {"program": str(program.relative_to("/workspace")), "sims": args.sims}
    pending = job / "request.tmp"
    pending.write_text(json.dumps(request))
    pending.rename(job / "request.json")
    print("Running development market test...", flush=True)
    while not (job / "response.json").exists():
        time.sleep(0.1)
    response = json.loads((job / "response.json").read_text())
    if "error" in response:
        raise SystemExit(response["error"])
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    for name, content in response["files"].items():
        path = output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    shutil.rmtree(job)  # The host keeps the complete test record; this exchange is temporary.
    result = json.loads((output / "market_results.json").read_text())
    print(json.dumps(result, indent=2))
    print(f"Feedback saved to {output}")


if __name__ == "__main__":
    main()
