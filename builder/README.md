# synapse-builder

Builds the Astro sites from `product-landing-stub` on a local machine and publishes them to Synapse. It keeps heavy Node builds off the server. The builder always initiates the connection, so the build machine needs no open ports.

## Setup

1. Create the shared key with `openssl rand -hex 32`. Set it as `BUILDER_API_KEY` both in the server's `.env` and in `builder/.env`.
2. Copy `.env.example` to `.env` and set `SYNAPSE_URL` to the server's VPN address, port 8000.
3. For sites with content outside git (currently `uptarget-co`), create the git-ignored `config/` folder with:
   - `rclone.conf`: an rclone configuration with access to the source;
   - `content_sync.json`: see `content_sync.example.json`. `dest` is relative to the site's folder.
4. Run `docker compose up -d --build`. The service starts again with Docker; enable Docker Desktop's start at sign-in to have it always running.

## Usage

The service builds whatever is queued in Synapse with `POST /api/v1/sites/{site_id}/build`. While this machine is off, builds wait in the queue. Follow it with `docker compose logs -f`.

A site's first publish must be done by hand, because Synapse queues builds only for sites already published by the builder. The same commands work at any time, also while the service is running. Run them from this folder:

```bash
docker compose run --rm builder publish quick-test
docker compose run --rm builder publish uptarget-co vlasiuk-me
docker compose run --rm builder publish --all
```

Each site must already be registered in Synapse, with a slug equal to its folder name in `projects/`.

## How it works

1. Updates its own checkout, in a Docker volume, to the latest commit **pushed** to GitHub. Local and unpushed changes in other checkouts are never published.
2. Installs packages if the package files or Node.js changed.
3. Syncs content kept outside git. If the site has such content but no `content_sync.json` entry, the build fails instead of publishing the site without it.
4. Builds the site and uploads it as an archive. Synapse unpacks it next to the live version and then switches to it.

If any step fails, the live site is not changed. Build failures are sent to the site's build log in Synapse. If the result cannot be delivered, a queued build becomes `failed` after 30 minutes. A build is stopped after 20 minutes.

After updating this repository, run `docker compose up -d --build` again. Stopping the service lets a running build finish.

To start over with a clean checkout and packages, run `docker compose down -v`.
