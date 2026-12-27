# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Language

Converse with the user in Russian. Write all files (documentation, comments, docstrings) in English.

## What this is

Synapse is a FastAPI service that acts as the backend for a set of static Astro sites. It has two largely independent parts:

1. **Form engine** (`/api/v1/synapse`): accepts form submissions and runs a per-client flow of actions defined in JSON.
2. **Site build engine** (`/api/v1/sites`): registers sites, builds them in throwaway Node containers, generates their nginx configs and reloads nginx.

This describes the current code, which serves the owner's live sites. The intended direction is a shared backend of functions (email, Slack, Telegram, Calendly, site builds) for sites and the owner's other services. Read `docs/architecture.md` before designing new features; its target design is mostly not implemented yet. Planned work is listed in `docs/tasks.md`. Do not break the form endpoints that live sites use.

## Admin panel

The admin panel is an external service, DynamicUI Bridge, that will connect directly to the database once it moves to PostgreSQL. Do not build admin pages, staff CRUD screens or admin-only endpoints here, and do not add admin libraries. If a task looks like admin work, ask whether DynamicUI covers it.

DynamicUI writes bypass this application's code, so enforce integrity in the database schema. After a schema change, remind the user to rescan the connection in DynamicUI. Schema rules are in `docs/architecture.md`.

## Commands

```bash
docker compose up -d --build        # start synapse_core (:8000) and nginx-sites (:8091-8101)
docker compose logs -f synapse      # application logs
docker compose exec synapse python -m app.gen_hash   # prompts for a password, prints secret_hash for auth_check
```

- Run the app through Docker: `/app/data`, `/app/data/storage` and `/app/templates` are hardcoded container paths.
- `app/` is bind-mounted and uvicorn runs with `--reload`, so Python changes apply without a rebuild. Rebuild after changing `requirements.txt`, `Dockerfile` or `entrypoint.sh`.
- There are no tests, linter or migrations. Interactive API docs are at `http://localhost:8000/docs`.

## Environment (`.env`, not tracked)

`.env` lives in the repository root, next to `docker-compose.yml`. Copy `.env.example` to create it, and keep the two in sync when adding a variable.

| Variable | Purpose |
| --- | --- |
| `HOST_PROJECT_PATH` | Absolute path **on the Docker host** to the checkout of the Astro sites monorepo (`product-landing-stub`), not to this repository; mounted into build containers, and its `storage/` is the nginx web root |
| `NGINX_CONFIG_PATH` | Directory, as seen inside the `synapse` container, where `<slug>.conf` files are written (`./nginx` is mounted at `/app/nginx`) |
| `TOKEN_SECRET_KEY` | JWT signing key **and** password hash salt; changing it invalidates every `secret_hash` |
| `ADMIN_API_KEY` | Key required in the `X-API-Key` header for `/api/v1/sites`; when unset, those endpoints return 503 |
| `BUILDER_API_KEY` | Key `synapse-builder` sends in `X-API-Key` for `/api/v1/builder`; when unset, those endpoints return 503 |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `EMAIL_FROM` | Outgoing mail |

## Form engine

Request path for `POST /api/v1/synapse/signal?form_name=<name>`:

1. `ConfigProvider` (`app/core/dependencies.py`) reads `data/<X-Client-ID>.json` and picks the entry matching `form_name` (default `contact_form`). Configs are read on every request, so edits apply immediately.
2. `SchemaFactory` (`app/schemas/dynamic.py`) builds a Pydantic model from the config's `fields`.
3. `SynapseEngine.run_flow` (`app/core/engine.py`) runs the `flow` steps in order. Each action receives the validated data and the step's `params` merged with `client_id`.

`GET /api/v1/synapse/schema` returns the form's fields for frontend rendering.

Things to know:

- For built sites, nginx sets `X-Client-ID` to the site slug, so the **config filename must equal the slug**. The `client_id` inside the JSON is overwritten and has no effect.
- Every form must define a `confirm_email` field: it is the honeypot, and the validator is attached unconditionally. A non-empty value is rejected as spam.
- Only `type` and `required` are enforced server-side. `min_length`, `max_length` and `pattern` are only passed to the frontend. Unknown types (including `password`) fall back to `str`.
- A step's exception aborts the flow only when the step has `"critical": true`. **`auth_check` must be critical**, otherwise a wrong password still yields HTTP 200.
- `email_send` and `db_save` catch their own errors and return `{"status": "error"}`, so the engine reports the step as `success` and `critical` does not apply to those failures.
- `db_save` appends to `data/storage/storage_<client_id>.json`, not to SQLite.

To add an action: subclass `BaseAction` in `app/services/actions/`, register it in `SynapseEngine._actions`, and add its name to the `action` enum in `synapse-form-schema.json`. New field types go in both `TYPE_MAP` and that schema.

Email templates are Jinja2 files in `templates/`, selected with the step's `template` param. They receive `data`, `form_name` (the subject) and `year`.

## Site build engine

Layers: `app/api/v1/sites_api.py` → `app/services/site_service.py` → `app/core/site_build_manager.py` (builds) and `app/core/ngin.py` (nginx configs). Models are in `app/models/sites_models.py`, stored in SQLite at `data/synapse.db`.

- All `/api/v1/sites` endpoints require the `X-API-Key` header (`require_admin_api_key` in `app/core/auth.py`, attached in `app/main.py`). Site nginx configs proxy only `/api/v1/synapse/` and return 404 for the rest of `/api/`; the admin API is reached directly on port 8000. New public endpoints must be added to `nginx/site_api_template.inc`.
- `POST /{site_id}/build` depends on the site. If it is already served from a release, the build is queued for `synapse-builder`. Otherwise background tasks build it on the server, then write the nginx config and reload nginx.
- The build runs `node:22-slim` through the mounted Docker socket, with `HOST_PROJECT_PATH` mounted at `/app`. It runs the `build` script from **that repository's** `package.json`, `astro build --root projects/$SITE_NAME`, where `SITE_NAME` is the slug and must match the folder name in `projects/`. The `package.json` in this repository is an outdated copy that builds do not use.
- The sources are updated by hand: the owner runs `git pull` in `HOST_PROJECT_PATH` on the server, then triggers a build.
- `Site.status` is `queued` while a build waits for the builder, `building` during a build, then `active` on success or `build_failed` on failure. The reason is at the end of the build log's `log_output`. `last_build_at` is the last successful build.
- Volume paths passed to the Docker API are resolved **on the host**, not inside the `synapse` container; hence `HOST_PROJECT_PATH`.
- nginx serves `${HOST_PROJECT_PATH}/storage/<basename of output_path>`. `output_path` is not passed to the build; each site's Astro config sets `outDir` to `storage/<site>`.
- Each site needs its own port within 8091-8101, the range published by `docker-compose.yml`. The 11 existing sites use all of it.
- `nginx/*.conf` files are generated and git-ignored. Edit the shared `nginx/*.inc` files or a site's `extra_config` instead.
- Tables come from `Base.metadata.create_all`, which does not alter existing tables. Changing a model's columns requires updating the existing database manually.

### Publishing from synapse-builder

`builder/` is a separate application that runs on the owner's local machine: it builds sites and uploads them to `/api/v1/builder`. It must not import from `app/`; the two communicate over HTTP only. See `builder/README.md`.

- `ReleaseService` (`app/services/release_service.py`) unpacks an upload to `storage/.releases/<site>/<release>` and switches the `storage/<site>` symlink to it. The live site and two other releases are kept.
- `GET /api/v1/sites/{site_id}/releases` lists releases; `POST /api/v1/sites/{site_id}/releases/{release}/activate` rolls back.
- `BuildQueue` (`app/services/build_queue.py`) keeps requested builds in the `builds` table. The builder polls `POST /api/v1/builder/builds/claim` and sends `build_id` back with the result. A database index allows one queued build per site, and a build with no result for 30 minutes becomes `failed`.
- `GET /api/v1/sites/{site_id}/builds` lists queued and finished builds; their output is in `/logs`.
- Once a site is served from a release, the server-side build refuses to run for it, because Astro would overwrite the live release through the symlink.
- The server-side build above remains for sites not yet moved to the builder.

## Known issues

Current behavior, not intended design:

- If the `synapse` process stops during a server-side build, the site stays in `building` until its next build.
- In `ConfigProvider`, the broad `except Exception` also catches the "form not found" 404 and then references an undefined `e`, so an unknown `form_name` returns 500.

## Git workflow

There is one developer, so pull requests are not used for now. Use a rebase workflow and keep the history linear:

- Do work in a branch created from an up-to-date `main`.
- Bring in changes from `main` with `git rebase origin/main`, never by merging `main` into the branch.
- Update local branches with `git pull --rebase`.
- To finish a branch, rebase it on `origin/main`, then run `git switch main && git merge --ff-only <branch>` and push `main`.
- After rebasing a pushed branch, push with `--force-with-lease`, never plain `--force`. Never rebase or force-push `main`.

## Conventions

- `data/` holds client configs, real form submissions and the database. It is git-ignored; never commit it or copy its contents into tracked files.
- CORS origins are hardcoded in `app/main.py`; add new site domains there.
- Shell scripts must have LF line endings to run in the Linux containers; `.gitattributes` enforces it.
