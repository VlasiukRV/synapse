# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Language

Converse with the user in Russian. Write all files (documentation, comments, docstrings) in English.

## What this is

Synapse is a FastAPI service that acts as the backend for a set of static Astro sites. It has two largely independent parts:

1. **Form engine** (`/api/v1/synapse`): accepts form submissions and runs a per-client flow of actions defined in JSON.
2. **Site publishing** (`/api/v1/sites`, `/api/v1/builder`): registers sites, queues their builds for `synapse-builder`, publishes the results, generates nginx configs and reloads nginx.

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
| `HOST_PROJECT_PATH` | Absolute path **on the Docker host** to the checkout of the Astro sites monorepo (`product-landing-stub`), not to this repository; its `storage/` holds the published sites and is the nginx web root |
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
- `action_runs` records the outcome of every step except `auth_check`. A failed step does not stop the flow unless it is `db_save` or has `"critical": true`. The visitor gets an error if the flow stops or if every step failed.
- Actions report failure by raising. An `HTTPException` is an answer for the visitor (a wrong password in `auth_check`) and always ends the flow.
- The browser gets only each step's name and status. An action's result is returned only with `public_result = True`, as for the `auth_check` token that sites read.
- `submissions` and `action_runs` belong to a site (`site_id`). `/signal` finds the site by slug and answers 404 if it is not registered, so a form needs both a config file and a row in `sites`.
- `db_save` stores submissions in the `submissions` table. `GET /api/v1/submissions` (`failed=true` for problems) and `GET /api/v1/action-runs` read them with the admin key. `python -m app.import_submissions <old client id>=<site slug>` imports the old `data/storage/*.json` files.

To add an action: subclass `BaseAction` in `app/services/actions/`, register it in `SynapseEngine._actions`, and add its name to the `action` enum in `synapse-form-schema.json`. New field types go in both `TYPE_MAP` and that schema.

Email templates are Jinja2 files in `templates/`, selected with the step's `template` param. They receive `data`, `form_name` (the subject) and `year`.

## Site publishing

Layers: `app/api/v1/sites_api.py` → `app/services/site_service.py` → `app/services/build_queue.py` (build requests) and `app/core/ngin.py` (nginx configs). Models are in `app/models/sites_models.py`, stored in SQLite at `data/synapse.db`.

- All `/api/v1/sites` endpoints require the `X-API-Key` header (`require_admin_api_key` in `app/core/auth.py`, attached in `app/main.py`). Site nginx configs proxy only `/api/v1/synapse/` and return 404 for the rest of `/api/`; the admin API is reached directly on port 8000. New public endpoints must be added to `nginx/site_api_template.inc`.
- `POST /{site_id}/build` only queues a build. Nothing is built on the server.
- The slug must match the site's folder name in `projects/` of `product-landing-stub`.
- Synapse uses the mounted Docker socket only to reload nginx, after `POST /nginx` changes a site's config.
- The `package.json` in this repository is an outdated leftover that nothing uses.
- `Site.status` is `queued` while a build waits for the builder, `building` during a build, then `active` on success or `build_failed` on failure. The reason is at the end of the build log's `log_output`. `last_build_at` is the last successful build.
- nginx serves `${HOST_PROJECT_PATH}/storage/<basename of output_path>`. The last part of `output_path` therefore names the published folder.
- Each site needs its own port within 8091-8101, the range published by `docker-compose.yml`. The 11 existing sites use all of it.
- `nginx/*.conf` files are generated and git-ignored. Edit the shared `nginx/*.inc` files or a site's `extra_config` instead.
- Tables come from `Base.metadata.create_all`, which does not alter existing tables. Changing a model's columns requires updating the existing database manually.

### synapse-builder

`builder/` is a separate application that runs on the owner's local machine: it builds sites and uploads them to `/api/v1/builder`. It must not import from `app/`; the two communicate over HTTP only. See `builder/README.md`.

- `ReleaseService` (`app/services/release_service.py`) unpacks an upload to `storage/.releases/<site>/<release>` and switches the `storage/<site>` symlink to it. The live site and two other releases are kept.
- `GET /api/v1/sites/{site_id}/releases` lists releases; `POST /api/v1/sites/{site_id}/releases/{release}/activate` rolls back.
- `BuildQueue` (`app/services/build_queue.py`) keeps requested builds in the `builds` table. The builder polls `POST /api/v1/builder/builds/claim` and sends `build_id` back with the result. A database index allows one queued build per site, and a build with no result for 30 minutes becomes `failed`.
- `GET /api/v1/sites/{site_id}/builds` lists queued and finished builds; their output is in `/logs`.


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
