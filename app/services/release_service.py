import logging
import os
import shutil
import tarfile
import threading
import uuid
import zlib
from datetime import datetime, timezone
from typing import BinaryIO, List, Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.sites_models import Build, BuildLog, Site
from app.services.build_queue import BuildQueue

logger = logging.getLogger("uvicorn.error")

# HOST_PROJECT_PATH/storage on the Docker host, the web root of nginx-sites.
STORAGE_PATH = "/app/storage"
RELEASES_DIR = ".releases"
KEEP_RELEASES = 3
MAX_UNPACKED_SIZE = 2 * 1024 ** 3

# Releases are changed only by this process, so an in-process lock is enough.
_lock = threading.Lock()


class InvalidArchive(Exception):
    pass


class ReleaseService:
    """Publishes prebuilt sites.

    A release is unpacked to storage/.releases/<site>/<release>. storage/<site>, which nginx serves,
    is a relative symlink to the live release, so publishing and rollback are a symlink switch.
    """

    def __init__(self, db: Session, storage_path: str = STORAGE_PATH):
        self.db = db
        self.storage_path = storage_path

    def publish(
            self, site: Site, archive: BinaryIO, commit: Optional[str], log: str, build: Optional[Build] = None
    ) -> dict:
        header = f"Published by synapse-builder, commit {commit or 'unknown'}\n"
        try:
            with _lock:
                release = self._unpack(site, archive, commit)
                try:
                    self._switch(site, release)
                except Exception:
                    shutil.rmtree(os.path.join(self._releases_path(site), release), ignore_errors=True)
                    raise
                self._prune(site)
        except InvalidArchive as e:
            self._record(site, False, f"{header}{log}\nPUBLISH FAILED: {e}", build)
            raise HTTPException(status_code=422, detail=f"Invalid archive: {e}")
        except Exception as e:
            logger.exception(f"Could not publish {site.slug}")
            self._record(site, False, f"{header}{log}\nPUBLISH FAILED: {e}", build)
            raise HTTPException(status_code=500, detail=f"Could not publish the release: {e}")

        build_log = self._record(site, True, f"{header}{log}\nRelease: {release}", build)
        return {"status": "success", "release": release, "log_id": build_log.id}

    def report_failure(self, site: Site, commit: Optional[str], log: str, build: Optional[Build] = None) -> dict:
        build_log = self._record(
            site, False, f"Built by synapse-builder, commit {commit or 'unknown'}\n{log}\nBUILD FAILED", build
        )
        return {"status": "failed", "log_id": build_log.id}

    def list_releases(self, site: Site) -> List[dict]:
        live = self.live_release(site)
        return [{"name": name, "live": name == live} for name in reversed(self._release_names(site))]

    def activate(self, site: Site, release: str) -> dict:
        with _lock:
            # Checking against the listing also rules out path tricks in the name.
            if release not in self._release_names(site):
                raise HTTPException(status_code=404, detail="Release not found")
            self._switch(site, release)
        return {"status": "success", "release": release}

    def _record(self, site: Site, success: bool, log: str, build: Optional[Build]) -> BuildLog:
        build_log = BuildLog(site_id=site.id, success=success, log_output=log)
        self.db.add(build_log)
        self.db.flush()
        BuildQueue(self.db).finish(site, build_log, build)
        self.db.commit()
        return build_log

    def _folder(self, site: Site) -> str:
        # nginx derives its root from the same value, see NginxSiteConfig.full_root_path.
        folder = os.path.basename((site.output_path or "").rstrip("/"))
        if not folder or folder.startswith("."):
            raise RuntimeError(f"Site {site.slug} has an unusable output_path")
        return folder

    def _live_path(self, site: Site) -> str:
        return os.path.join(self.storage_path, self._folder(site))

    def _releases_path(self, site: Site) -> str:
        return os.path.join(self.storage_path, RELEASES_DIR, self._folder(site))

    def _release_names(self, site: Site) -> List[str]:
        """Release names, oldest first: they start with a timestamp."""
        path = self._releases_path(site)
        if not os.path.isdir(path):
            return []
        return sorted(name for name in os.listdir(path) if not name.startswith("."))

    def live_release(self, site: Site) -> Optional[str]:
        path = self._live_path(site)
        return os.path.basename(os.readlink(path)) if os.path.islink(path) else None

    @staticmethod
    def _new_name(suffix: str) -> str:
        now = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        return f"{now}-{suffix}"

    def _unpack(self, site: Site, archive: BinaryIO, commit: Optional[str]) -> str:
        if not os.path.isdir(self.storage_path):
            raise RuntimeError(f"{self.storage_path} is not mounted")

        releases = self._releases_path(site)
        os.makedirs(releases, exist_ok=True)
        tmp = os.path.join(releases, f".tmp-{uuid.uuid4().hex}")
        os.mkdir(tmp)
        try:
            try:
                with tarfile.open(fileobj=archive, mode="r:gz") as tar:
                    size = 0
                    for member in tar:
                        if not (member.isfile() or member.isdir()):
                            raise InvalidArchive(f"{member.name} is not a regular file or directory")
                        size += member.size
                        if size > MAX_UNPACKED_SIZE:
                            raise InvalidArchive("unpacked size is over the limit")
                        # The "data" filter rejects absolute paths and paths outside tmp.
                        tar.extract(member, tmp, filter="data")
            except (tarfile.TarError, EOFError, zlib.error, shutil.ReadError) as e:
                raise InvalidArchive(str(e))
            except OSError as e:
                # gzip.BadGzipFile has no errno; real disk errors do.
                if e.errno is None:
                    raise InvalidArchive(str(e))
                raise

            if not os.path.isfile(os.path.join(tmp, "index.html")):
                raise InvalidArchive("index.html is missing")

            release = self._new_name((commit or "unknown")[:7])
            os.rename(tmp, os.path.join(releases, release))
            return release
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _switch(self, site: Site, release: str) -> None:
        live = self._live_path(site)
        releases = self._releases_path(site)
        new_link = os.path.join(releases, f".link-{uuid.uuid4().hex}")
        # Relative to storage/, because nginx mounts it at another path.
        os.symlink(os.path.join(RELEASES_DIR, self._folder(site), release), new_link)

        legacy = None
        try:
            if os.path.isdir(live) and not os.path.islink(live):
                # First publish: a directory cannot be atomically replaced by a symlink,
                # so keep the old build as a release and accept a very short gap.
                legacy = os.path.join(releases, self._new_name("legacy"))
                os.rename(live, legacy)
            os.replace(new_link, live)
        except Exception:
            if legacy and os.path.isdir(legacy) and not os.path.lexists(live):
                os.rename(legacy, live)
            raise
        finally:
            if os.path.lexists(new_link):
                os.unlink(new_link)

    def _prune(self, site: Site) -> None:
        """Remove old releases. The new one is already live, so a failure here is only logged."""
        try:
            live = self.live_release(site)
            old = [name for name in self._release_names(site) if name != live]
            for name in old[:max(0, len(old) - (KEEP_RELEASES - 1))]:
                shutil.rmtree(os.path.join(self._releases_path(site), name))
        except Exception as e:
            logger.error(f"Could not remove old releases of {site.slug}: {e}")
