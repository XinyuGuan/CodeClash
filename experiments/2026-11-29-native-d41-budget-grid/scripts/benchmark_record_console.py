import importlib.util
import json
import logging
import resource
import sys
import time

from rich.console import Console

spec = importlib.util.spec_from_file_location("benchlog", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
text = open(sys.argv[2], encoding="utf-8", errors="replace").read() if len(sys.argv) > 2 else "diff --git a/day.json b/day.json\n+" + "x" * (1024 * 1024)
record = logging.LogRecord("bookkeeping", logging.ERROR, "probe", 1, text, (), None)
start = time.monotonic()
rendered = module.RichFormatter(Console(width=100, color_system=None)).format(record)
rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
rss_bytes = rss if sys.platform == "darwin" else rss * 1024
print(json.dumps({"payload_bytes": len(text), "elapsed_seconds": round(time.monotonic()-start, 3),
                  "peak_rss_mib": round(rss_bytes/2**20, 2), "console_characters": len(rendered)}))
