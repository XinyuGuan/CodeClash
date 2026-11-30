import json
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from codeclash.agents import change_record as records

with tempfile.TemporaryDirectory(prefix="native-stream-benchmark-") as tmp:
    root = Path(tmp)
    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    git("init", "-q")
    git("config", "user.name", "Offline benchmark")
    git("config", "user.email", "offline@example.invalid")
    (root/"trader.py").write_text("pass\n")
    git("add", ".")
    git("commit", "-qm", "initial")
    git("tag", "round-0")
    with (root/"market.json").open("wb") as file:
        file.write(b'{"data":"')
        for i in range(128):
            file.write(b"x" * 1024 * 1024)
        file.write(b'"}\n')
    (root/"trader.py").write_text("def on_step(obs): return []\n")
    git("add", ".")
    git("commit", "-qm", "one")
    git("tag", "round-1")
    def local(_env, command, output):
        with output.open("wb") as file:
            return subprocess.run(["bash", "-c", command], cwd=root, stdout=file,
                                  stderr=subprocess.STDOUT, timeout=300).returncode
    records.stream_command = local
    start = time.monotonic()
    result = root/"records/changes_r1.json"
    records.write_round_changes(None, round=1, initial_tag="round-0", previous_tag="round-0",
                                current_tag="round-1", destination=result)
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    rss_bytes = rss if sys.platform == "darwin" else rss * 1024
    # Measure writer RSS before separately decoding the completed artifact for correctness.
    measured = {"input_json_mib":128,"record_mib":round(result.stat().st_size/2**20,2),
                "writer_peak_rss_mib":round(rss_bytes/2**20,2),"elapsed_seconds":round(time.monotonic()-start,3)}
    actual = json.loads(result.read_text())
    assert actual["full_diff"] == actual["incremental_diff"]
    assert actual["full_diff"].count("x") >= 128*1024*1024
    assert actual["modified_files"] == {"trader.py":"def on_step(obs): return []\n"}
    measured["complete_json_verified"] = True
    print(json.dumps(measured))
