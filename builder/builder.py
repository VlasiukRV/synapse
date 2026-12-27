"""synapse-builder: builds Astro sites and publishes them to Synapse.

Usage: builder.py publish <site> [<site> ...]
       builder.py publish --all
       builder.py serve          (build what Synapse has queued, until stopped)
"""
import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

import requests

WORK_DIR = Path(os.getenv("WORK_DIR", "/work"))
CONFIG_DIR = Path(os.getenv("CONFIG_DIR", "/config"))
SOURCES = WORK_DIR / "sites"
MAX_LOG_CHARS = 200_000
POLL_SECONDS = 10
# Must stay below STALE_AFTER in app/services/build_queue.py, which is 30 minutes.
BUILD_TIMEOUT = 20 * 60
SITE_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")

# Build scripts and npm packages are third-party code: do not hand them the Synapse key.
CHILD_ENV = {k: v for k, v in os.environ.items() if k != "BUILDER_API_KEY"}


class BuildError(Exception):
    pass


class Log:
    """Prints output and keeps it for the build log in Synapse. Also carries the deadline of the build."""

    def __init__(self, text: str = ""):
        self.text = text
        self.deadline = time.monotonic() + BUILD_TIMEOUT

    def write(self, text: str):
        print(text, end="", flush=True)
        self.text += text

    def tail(self) -> str:
        return self.text[-MAX_LOG_CHARS:]


def run(log: Log, *command: str, cwd: Path = None, env: dict = None):
    log.write(f"$ {' '.join(command)}\n")
    process = subprocess.Popen(
        command, cwd=cwd, env={**CHILD_ENV, **(env or {})},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        start_new_session=True
    )
    timed_out = threading.Event()

    def kill():
        timed_out.set()
        # The whole group: npm leaves its children running when it is killed alone.
        os.killpg(process.pid, signal.SIGKILL)

    timer = threading.Timer(max(0, log.deadline - time.monotonic()), kill)
    timer.start()
    try:
        for line in process.stdout:
            log.write(line)
        process.wait()
    finally:
        timer.cancel()
    if timed_out.is_set():
        raise BuildError(f"the build took longer than {BUILD_TIMEOUT // 60} minutes")
    if process.returncode != 0:
        raise BuildError(f"{command[0]} exited with code {process.returncode}")


def git_output(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=SOURCES, env=CHILD_ENV, check=True, capture_output=True, text=True
    ).stdout.strip()


def update_sources(log: Log) -> str:
    """Bring the private checkout to the latest pushed commit and return its hash."""
    if not (SOURCES / ".git").is_dir():
        shutil.rmtree(SOURCES, ignore_errors=True)
        run(log, "git", "clone", os.environ["SITES_REPO_URL"], str(SOURCES))
    run(log, "git", "fetch", "origin", os.getenv("SITES_BRANCH") or "HEAD", cwd=SOURCES)
    run(log, "git", "reset", "--hard", "FETCH_HEAD", cwd=SOURCES)
    run(log, "git", "clean", "-fd", cwd=SOURCES)
    return git_output("rev-parse", "HEAD")


def install_dependencies(log: Log):
    """Install packages only when the package files or Node.js changed since the last successful install."""
    lock = SOURCES / "package-lock.json"
    digest = hashlib.sha256(subprocess.check_output(["node", "--version"]))
    for path in (SOURCES / "package.json", lock, SOURCES / ".npmrc"):
        digest.update(path.read_bytes() if path.exists() else b"-")
    marker = SOURCES / "node_modules" / ".synapse-builder"
    if marker.exists() and marker.read_text() == digest.hexdigest():
        return

    # --legacy-peer-deps: the unused @astrojs/node conflicts with Astro 6.
    if lock.exists():
        run(log, "npm", "ci", "--legacy-peer-deps", cwd=SOURCES)
    else:
        run(log, "npm", "install", "--legacy-peer-deps", "--no-package-lock", cwd=SOURCES)
    marker.write_text(digest.hexdigest())


def sync_content(site: str, log: Log):
    """Fetch content that is kept outside git, as configured in content_sync.json."""
    config_path = CONFIG_DIR / "content_sync.json"
    config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.exists() else {}

    if site not in config:
        # Without this check the site would be published with the content silently missing.
        ignored = (SOURCES / ".gitignore").read_text(encoding="utf-8") if (SOURCES / ".gitignore").exists() else ""
        if any(line.strip().lstrip("/").startswith(f"projects/{site}/src/content/") for line in ignored.splitlines()):
            raise BuildError(f"{site} has content outside git, but content_sync.json has no entry for it")
        return

    project = (SOURCES / "projects" / site).resolve()
    dest = (project / config[site]["dest"]).resolve()
    if project not in dest.parents:
        raise BuildError(f"content_sync.json: dest of {site} is outside the project")
    run(log, "rclone", "sync", config[site]["source"], str(dest), "--exclude", ".DS_Store", "--exclude", "._*",
        env={"RCLONE_CONFIG": str(CONFIG_DIR / "rclone.conf")})
    if not dest.is_dir() or not any(dest.iterdir()):
        raise BuildError(f"content sync of {site} returned no files")


def build(site: str, log: Log) -> Path:
    output = SOURCES / "storage" / site
    shutil.rmtree(output, ignore_errors=True)
    run(log, "npm", "run", "build", cwd=SOURCES,
        env={"SITE_NAME": site, "ASTRO_TELEMETRY_DISABLED": "1"})
    if not (output / "index.html").is_file():
        raise BuildError(f"the build did not create storage/{site}/index.html")
    return output


def pack(site: str, output: Path) -> Path:
    def normalize(member: tarfile.TarInfo):
        member.mode = 0o755 if member.isdir() else 0o644
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        return member

    archive = WORK_DIR / f"{site}.tar.gz"
    with tarfile.open(archive, "w:gz", compresslevel=6) as tar:
        for entry in sorted(output.iterdir()):
            tar.add(entry, arcname=entry.name, filter=normalize)
    return archive


def post(path: str, **kwargs) -> dict:
    """Send a request to the builder API. Returns None for an empty answer."""
    url = f"{os.environ['SYNAPSE_URL'].rstrip('/')}/api/v1/builder/{path}"
    # Unpacking a large site on the server takes time, hence the long read timeout.
    response = requests.post(
        url, headers={"X-API-Key": os.environ["BUILDER_API_KEY"]}, timeout=(10, 600), **kwargs
    )
    if not response.ok:
        raise BuildError(f"Synapse answered {response.status_code}: {response.text[:500]}")
    return response.json() if response.content else None


def upload(site: str, archive: Path, data: dict) -> dict:
    """Upload a release. Retries when the connection fails, since the VPN may drop for a moment."""
    for attempt in range(3):
        try:
            with archive.open("rb") as f:
                return post(f"sites/{site}/releases", data=data, files={"archive": (archive.name, f, "application/gzip")})
        except requests.RequestException as e:
            if attempt == 2:
                raise
            print(f"Upload failed, retrying in 10 seconds: {e}", flush=True)
            time.sleep(10)


def report_failure(site: str, data: dict):
    try:
        post(f"sites/{quote(site, safe='')}/failures", data=data)
    except Exception as e:
        print(f"Could not report the failure to Synapse: {e}", flush=True)


def publish(site: str, commit: str, source_log: str, build_id: str = None) -> bool:
    log = Log(source_log)
    # requests leaves out fields that are None.
    result_data = {"commit": commit, "build_id": build_id}
    print(f"\n=== {site} ===", flush=True)
    try:
        if not SITE_NAME.match(site) or not (SOURCES / "projects" / site).is_dir():
            raise BuildError(f"there is no site projects/{site}")
        install_dependencies(log)
        sync_content(site, log)
        output = build(site, log)
    except Exception as e:
        log.write(f"ERROR: {e}\n")
        report_failure(site, {**result_data, "log": log.tail()})
        return False

    archive = None
    try:
        archive = pack(site, output)
        print(f"Uploading {archive.stat().st_size / 1024 ** 2:.1f} MB", flush=True)
        result = upload(site, archive, {**result_data, "log": log.tail()})
    except Exception as e:
        print(f"ERROR: {site} was built but not published: {e}", flush=True)
        return False
    finally:
        if archive:
            archive.unlink(missing_ok=True)

    print(f"Published {site}: {result['release']}", flush=True)
    return True


@contextmanager
def build_lock():
    """One build at a time: builds share the checkout and node_modules."""
    with (WORK_DIR / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Waiting for another build to finish", flush=True)
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def build_next() -> bool:
    """Build the next queued site. Returns False when the queue is empty."""
    with build_lock():
        job = post("builds/claim")
        if not job:
            return False

        source_log = Log()
        try:
            commit = update_sources(source_log)
        except Exception as e:
            source_log.write(f"ERROR: could not update the sources: {e}\n")
            report_failure(job["site"], {"build_id": job["build_id"], "log": source_log.tail()})
            return True
        publish(job["site"], commit, source_log.text, job["build_id"])
        return True


def serve() -> int:
    stop = threading.Event()
    # A running build is finished first, see stop_grace_period in docker-compose.yml.
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    print("Waiting for builds", flush=True)

    last_error = None
    while not stop.is_set():
        try:
            idle = not build_next()
            if last_error:
                print("Connected to Synapse again", flush=True)
            last_error = None
        except Exception as e:
            idle = True
            # Print an error once, not on every poll while the server is unreachable.
            if type(e) is not type(last_error):
                print(f"ERROR: {e}", flush=True)
            last_error = e
        if idle:
            stop.wait(POLL_SECONDS)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="builder")
    commands = parser.add_subparsers(dest="command", required=True)
    publish_parser = commands.add_parser("publish", help="build sites and publish them to Synapse")
    publish_parser.add_argument("sites", nargs="*", metavar="site")
    publish_parser.add_argument("--all", action="store_true", help="publish every site in projects/")
    commands.add_parser("serve", help="keep running and build what Synapse has queued")
    args = parser.parse_args()
    if args.command == "publish" and bool(args.sites) == args.all:
        parser.error("give either site names or --all")

    missing = [name for name in ("SYNAPSE_URL", "BUILDER_API_KEY", "SITES_REPO_URL") if not os.getenv(name)]
    if missing:
        parser.error(f"missing settings in .env: {', '.join(missing)}")

    WORK_DIR.mkdir(parents=True, exist_ok=True)
    if args.command == "serve":
        return serve()

    with build_lock():
        source_log = Log()
        try:
            commit = update_sources(source_log)
        except Exception as e:
            print(f"ERROR: could not update the sources: {e}", flush=True)
            return 1

        sites = args.sites
        if args.all:
            sites = sorted(p.name for p in (SOURCES / "projects").iterdir() if p.is_dir())
        failed = [site for site in sites if not publish(site, commit, source_log.text)]

    print(f"\nPublished: {len(sites) - len(failed)}, failed: {len(failed)} {' '.join(failed)}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
