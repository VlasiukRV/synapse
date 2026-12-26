import os
from dotenv import load_dotenv
from docker.errors import NotFound

from datetime import datetime
from sqlalchemy.orm import Session
from app.models.sites_models import Site, BuildLog
from app.services.release_service import ReleaseService

load_dotenv()

BUILD_IMAGE = "node:22-slim"
BUILD_COMMAND = (
    'sh -c "rm -rf .astro package-lock.json node_modules/* node_modules/.* 2>/dev/null; '
    'npm install --legacy-peer-deps && npm run build; code=$?; '
    # The container runs as root; Synapse must own the output to replace it with a release later.
    'chown -R $OUTPUT_OWNER storage/$SITE_NAME; exit $code"'
)


class BuildManager:
    def __init__(self, db: Session, docker):
        self.db = db
        self.docker = docker
        self.host_project_path = os.getenv("HOST_PROJECT_PATH")
        if not self.host_project_path:
            print("WARNING: HOST_PROJECT_PATH is not set in .env")

    def run_build(self, site_id: str):
        site = self.db.query(Site).filter(Site.id == site_id).first()
        if not site:
            return {"error": "Site not found"}

        build_log = BuildLog(site_id=site.id)
        self.db.add(build_log)
        self.db.commit()

        output = bytearray()
        error = None

        try:
            if ReleaseService(self.db).live_release(site):
                # Astro would write through the symlink into the live release.
                raise RuntimeError("This site is published by synapse-builder, build it there")
            exit_code = self._run_container(site.slug, output)
            if exit_code != 0:
                error = f"build container exited with code {exit_code}"
        except Exception as e:
            error = str(e)

        log_output = output.decode("utf-8", errors="replace")
        if error:
            log_output += f"\nBUILD FAILED: {error}"

        build_log.success = error is None
        build_log.log_output = log_output
        site.status = "build_failed" if error else "active"
        if not error:
            site.last_build_at = datetime.utcnow()
        self.db.commit()

        return {"status": "failed" if error else "success", "log_id": build_log.id}

    def _run_container(self, slug: str, output: bytearray) -> int:
        """Run the build container, append its logs to output and return its exit code."""
        if not self.host_project_path:
            raise RuntimeError("HOST_PROJECT_PATH is missing in .env or not loaded")
        if self.docker is None:
            raise RuntimeError("Docker is not available")

        name = f"debug-{slug}"
        self._remove_finished_container(name)

        # Auto-remove is not used: the container must outlive the build so its exit code can be read.
        container = self.docker.containers.run(
            image=BUILD_IMAGE,
            command=BUILD_COMMAND,
            working_dir="/app",
            environment={
                "SITE_NAME": slug,
                "OUTPUT_OWNER": f"{os.getuid()}:{os.getgid()}"
            },
            volumes={
                self.host_project_path: {'bind': '/app', 'mode': 'rw'},
                'synapse_node_modules': {'bind': '/app/node_modules', 'mode': 'rw'}
            },
            detach=True,
            name=name
        )

        try:
            for chunk in container.logs(stream=True):
                output.extend(chunk)
            return container.wait()["StatusCode"]
        finally:
            try:
                container.remove(force=True)
            except Exception as e:
                print(f"Could not remove build container {name}: {e}")

    def _remove_finished_container(self, name: str):
        """Remove a container left over from an interrupted build. A running one is another build in progress."""
        try:
            container = self.docker.containers.get(name)
        except NotFound:
            return

        if container.status == "running":
            raise RuntimeError("Another build of this site is already running")
        container.remove()
