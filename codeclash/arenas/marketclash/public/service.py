"""One local market execution service; no new development loop or external network."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path, PurePosixPath

from codeclash import REPO_DIR
from codeclash.arenas.marketclash.public.feedback import write_feedback

HERE = Path(__file__).resolve().parent
ARENA = HERE.parent


def image_tag():
    files = [HERE / n for n in ("Public.Dockerfile", "worker.py", "market_test.py")]
    files.append(ARENA / "runtime/market/sandbox.py")
    digest = hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest()[:16]
    return f"codeclash/marketclash:public-{digest}"


def build_image():
    tag = image_tag()
    if subprocess.run(["docker", "image", "inspect", tag], capture_output=True).returncode:
        with tempfile.TemporaryDirectory(prefix="marketclash-public-image-") as tmp:
            context = Path(tmp)
            for name in ("worker.py", "market_test.py"):
                shutil.copyfile(HERE / name, context / name)
            shutil.copyfile(HERE / "Public.Dockerfile", context / "Dockerfile")
            shutil.copyfile(ARENA / "runtime/market/sandbox.py", context / "sandbox.py")
            subprocess.run(["docker", "build", "-t", tag, str(context)], check=True)
    return tag


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], check=True, capture_output=True, **kwargs)


def execute(config, submissions, output: Path, *, seed, sims, image):
    """Freeze submitted workspaces into trading containers; keep developers alive."""
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    containers, programs = {}, {}
    try:
        for name, (source_container, source_dir, program) in submissions.items():
            if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
                raise ValueError("Invalid player name")
            target = docker(
                "run", "-d", "--rm", "--network", "none", image, "sleep", "infinity", text=True
            ).stdout.strip()
            containers[name] = target
            # Docker's own copy streams preserve helpers and files, as in native CodeClash.
            reader = subprocess.Popen(
                ["docker", "cp", f"{source_container}:{source_dir}/.", "-"], stdout=subprocess.PIPE
            )
            try:
                docker("cp", "-", f"{target}:/workspace", stdin=reader.stdout)
                reader.stdout.close()
                if reader.wait() != 0:
                    raise RuntimeError("Could not copy submitted workspace")
            finally:
                if reader.poll() is None:
                    reader.kill()
                    reader.wait()
            docker("exec", target, "chown", "-R", "65534:65534", "/workspace")
            programs[name] = "/workspace/" + program
        job = {
            **config,
            "seed": seed,
            "sims": sims,
            "containers": containers,
            "programs": programs,
            "output": str(output / "market_results.json"),
        }
        jobfile = output / "execution.json"
        jobfile.write_text(json.dumps(job))
        env = {**os.environ, "PYTHONPATH": str(REPO_DIR)}
        with (output / "execution.log").open("w") as log:
            subprocess.run(
                [sys.executable, "-m", "codeclash.arenas.marketclash.public.driver", str(jobfile)],
                cwd=REPO_DIR,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
                timeout=config["timeout"],
            )
    finally:
        for target in containers.values():
            subprocess.run(["docker", "rm", "-f", target], capture_output=True)


class TestService:
    """Per-developer request directories work with native CodeClash's network disabled."""

    __test__ = False

    def __init__(self, config, rules, root, image):
        self.config, self.rules, self.root, self.image = config, rules, Path(root), image
        self.stop = threading.Event()
        self.threads = []

    def register(self, exchange: Path, environment, player):
        thread = threading.Thread(target=self._serve, args=(exchange, environment, player), daemon=True)
        self.threads.append(thread)
        thread.start()

    def close(self):
        self.stop.set()
        for thread in self.threads:
            thread.join(timeout=self.config["timeout"] + 10)

    def _serve(self, exchange, environment, player):
        seen = set()
        # Anchor access with directory descriptors: submitted symlinks cannot address host files.
        root_fd = os.open(exchange, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            while not self.stop.wait(0.2):
                for name in os.listdir(root_fd):
                    if name in seen or not re.fullmatch(r"test-[0-9]+-[0-9]+", name):
                        continue
                    job_fd = None
                    try:
                        job_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
                        # A restarted service must not execute a request whose response already exists.
                        if "response.json" in os.listdir(job_fd):
                            seen.add(name)
                            continue
                        request_fd = os.open("request.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=job_fd)
                        with os.fdopen(request_fd) as file:
                            request = json.loads(file.read(4096))
                        seen.add(name)
                        response = self._handle(request, environment, player, name)
                        payload = json.dumps(response).encode()
                        fd = os.open(
                            "response.tmp", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=job_fd
                        )
                        with os.fdopen(fd, "wb") as file:
                            file.write(payload)
                        os.replace("response.tmp", "response.json", src_dir_fd=job_fd, dst_dir_fd=job_fd)
                    except (OSError, ValueError):
                        continue
                    finally:
                        if job_fd is not None:
                            os.close(job_fd)
        finally:
            os.close(root_fd)

    def _handle(self, request, environment, player, name):
        try:
            program, sims = request["program"], request["sims"]
            path = PurePosixPath(program)
            if (
                not isinstance(program, str)
                or path.is_absolute()
                or ".." in path.parts
                or type(sims) is not int
                or sims < 1
                or set(request) != {"program", "sims"}
            ):
                return {"error": "Expected a relative program path and a positive number of days."}
            raw = self.root / player / name
            # Development seeds use a separate large-integer namespace from native competition seeds.
            seed = (1 << 64) + int.from_bytes(os.urandom(8), "big")
            execute(
                self.config,
                {player: (environment.container_id, "/workspace", program)},
                raw,
                seed=seed,
                sims=sims,
                image=self.image,
            )
            public = write_feedback(raw, raw / "public", player, self.rules)
            return {
                "files": {
                    str(p.relative_to(public)): p.read_text(errors="replace") for p in public.rglob("*") if p.is_file()
                }
            }
        except Exception:
            # Backend trace/config stays with operator logs, never in an agent response.
            import traceback

            self.root.mkdir(parents=True, exist_ok=True)
            with (self.root / "service-errors.log").open("a") as file:
                traceback.print_exc(file=file)
            return {"error": "Market test could not complete; operator details are in the service log."}
