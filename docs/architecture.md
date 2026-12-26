# Synapse architecture

This document separates what exists today from the intended design.

- **Current state**: implemented and serving the owner's live sites. See `CLAUDE.md` for details.
- **Target design**: agreed direction, **not implemented yet**. Names and schemas are a draft.

## Vision

Synapse is a shared backend that offers a set of functions (services) to many consumers:

- static Astro sites, which use the functions they need;
- the owner's other services.

Functions include sending email, Slack, Telegram and Calendly integrations, storing submissions, and building and publishing static sites. Site building is one function among others, not the purpose of the project.

All clients are currently the owner's own projects. Third-party companies may be added later, so client data must be separable from the start.

## Current state

| Area | Today |
| --- | --- |
| Forms | `POST /api/v1/synapse/signal`, validated against a per-client JSON config |
| Actions | `db_save`, `email_send`, `auth_check` |
| Flow config | JSON files in `data/`, edited by the owner |
| Submissions | JSON files in `data/storage/` |
| Sites and builds | SQLite; builds run in Node containers started by the API process |
| Email credentials | One SMTP account from `.env`, shared by all clients |

**Constraint:** live sites depend on this behavior. Migration steps must keep the existing form endpoints, and the responses the sites use, working until those sites are updated.

## Target design

### Layers

1. **Consumers** call Synapse.
2. **Flows** decide what happens in response to an event.
3. **Actions** perform one function each.
4. **Integrations** hold a client's connection to an external service.

### Consumers and trust

| | Static sites | Owner's services |
| --- | --- | --- |
| Request origin | Visitor's browser | Server |
| Trust | Low: cannot keep a secret | High: authenticated with an API key |
| Allowed to | Trigger preconfigured flows | Call functions directly, within the key's permissions |

A site only reports an event, such as a submitted form. It never chooses recipients or actions; otherwise Synapse could be abused to send spam.

### Flows

A flow is a trigger plus a linear list of steps:

```json
{
  "name": "careers_lead",
  "trigger": { "type": "form", "form": "careers_form" },
  "steps": [
    { "action": "db_save", "on_error": "stop" },
    {
      "action": "email_send",
      "integration": "main_smtp",
      "params": {
        "to": "hr@example.com",
        "subject": "New application: {{ data.vacancy_title }}",
        "template": "careers_email.html"
      }
    },
    {
      "action": "telegram_send",
      "integration": "hr_bot",
      "params": { "text": "{{ data.name }}, {{ data.email }}" }
    }
  ]
}
```

| Field | Meaning |
| --- | --- |
| `trigger` | What starts the flow: `form`, `api` (an owner's service) or `webhook` (e.g. Calendly) |
| `action` | The function to run |
| `integration` | Name of the client's integration to use. Flows never contain credentials |
| `params` | Action settings. May reference `{{ data.* }}` and earlier results, e.g. `{{ steps.db_save.id }}` |
| `on_error` | `continue` (default) or `stop`. Replaces `critical` |

Rules:

- **No branching or loops.** Complex logic belongs in a dedicated Python action.
- **Each action declares a schema for its `params`.** Synapse validates a flow before running it, because config may be edited outside the application.
- **Failures are never reported as success.** Every step records its real outcome in `action_runs`.
- **Slow steps run in the background.** The submission is stored, the visitor gets a response, then notifications are sent with retries.
- **Submitted values are untrusted.** Template rendering must be sandboxed, and values must be escaped for the target format.
- **Password checks are not a flow step.** `auth_check` moves to its own endpoint, since it is a login that needs an immediate answer.

Deferred: conditional steps (`when`). The format allows adding them without breaking existing flows. No current scenario needs delays or human input, so they are out of scope.

### Admin panel: DynamicUI

The admin panel is the external DynamicUI Bridge service, used by the owner only. This repository does not implement admin pages, staff CRUD screens or endpoints that exist only for an admin panel.

DynamicUI connects directly to the database, which drives several decisions:

- **PostgreSQL replaces SQLite**, which DynamicUI does not support. Alembic manages migrations.
- **Writes bypass application code.** Integrity rules live in the database: `NOT NULL`, `UNIQUE`, `CHECK`, `FOREIGN KEY`, `DEFAULT`. Timestamps use defaults or triggers.
- **There are no change notifications.** Synapse must not assume it is told about an edit; this affects caching and background work.
- **Every table has a primary key, and relations are real single-column foreign keys.** Fixed value sets use `ENUM`.
- **There are no row-level or column-level permissions.** Secrets go in separate tables that admin roles cannot access, and third-party clients must not be given access to this panel.
- **Operations with side effects are not plain field edits.** They need an endpoint, a command or a job table processed by a worker.
- **After a schema change**, rescan the connection in DynamicUI, link renamed tables and columns before applying, and grant roles access to new tables.

### Draft data model

| Table | Purpose |
| --- | --- |
| `clients` | A project or company; the root of all client data |
| `api_keys` | Hashed keys of consuming services and their permissions; not accessible to admin roles |
| `integrations` | A client's connections: type, name, enabled |
| `integration_secrets` | Encrypted credentials; not accessible to admin roles, set through a command or endpoint |
| `forms`, `form_fields` | Forms and their fields |
| `flows` | Client, name, trigger, enabled |
| `flow_steps` | One row per step: position, action, integration, `on_error`, `params` (JSON) |
| `submissions` | Received form data |
| `action_runs` | Execution log of every step |
| `sites`, `builds` | Sites and the build queue |

All client data must be traceable to a `client_id`.

### Site builds

Site sources live in a separate monorepo, `product-landing-stub`, checked out on the Docker host at `HOST_PROJECT_PATH`. Each site is a folder in `projects/`; all sites share one `package.json`.

Builds move to a separate worker container in this repository. The worker is the only component with Docker socket access, which is close to full control of the host. The public API process loses it.

A build is requested by inserting a `builds` row with status `queued`, from the admin panel or through the API with an API key. The worker polls the queue and, for each build:

1. marks it `running` and records the commit hash of the sources;
2. builds the site in a Node container into a new release folder;
3. checks the container's exit code;
4. on success, atomically switches `storage/<site>` to the new release and marks the build `success`;
5. on failure, leaves the live version untouched and marks the build `failed`, with the log.

Rules:

- Builds run one at a time, because they share `node_modules`.
- A site has at most one `queued` build, enforced in the database.
- Builds that exceed a timeout, or are left `running` after a worker restart, become `failed`.
- The last few releases are kept, so a rollback is a switch to an earlier one.
- Nginx configs are regenerated when a site's settings change, not on every build, and are checked with `nginx -t` before a reload.

Source updates are automated in two stages:

- **Stage 1:** the owner keeps running `git pull` by hand, then requests a build. The worker needs no GitHub access.
- **Stage 2:** the worker runs `git pull --ff-only` itself, using a read-only deploy key. If the pull fails, for example because of local edits, the build fails and the edits are kept. A GitHub webhook can then queue builds on push.

In stage 2, the change determines what is built:

| Change | Sites to build |
| --- | --- |
| `projects/<site>/` | That site |
| `package.json`, lock file, `projects/base-astro.config.mjs` | All sites |
| Careers content on Google Drive | `uptarget-co` |

The careers content of `uptarget-co` is not in git. `sync_gdrive_content.sh` in the sites repository syncs it, so a content change needs its own build request.

Prerequisites and limits:

- The sites repository has no lock file, and the current build command deletes any that exists, so dependency versions can change between builds. Remove the unused `@astrojs/node`, which conflicts with Astro 6, then commit `package-lock.json` and install from it.
- The 11 current sites use every published port (8091-8101). Before adding another, either widen the range or serve sites by domain on one port (preferred).

## Roadmap

1. PostgreSQL, Alembic and `clients`
2. Submissions and `action_runs` in the database
3. Telegram and Slack actions, with integrations and secrets
4. Forms and flows moved from JSON files to the database
5. API keys and direct calls for the owner's services
6. Separate build worker with a queue (stage 1, then stage 2)
7. Incoming webhooks and Calendly

Until step 4, flows are still configured in JSON files.

## Open questions

- Will PostgreSQL run as a container in `docker-compose.yml` (proposed) or on an existing server?
- Which of the owner's services will connect first, and which functions does it need?
- Is editing JSON columns in DynamicUI convenient enough for `flow_steps.params`?
- Does `nginx-sites` from this repository serve the sites in production? `product-landing-stub` defines its own `nginx-prod` on the same ports, which proxies all of `/api/`. To be checked on the server.
- Is reacting to Calendly bookings enough, or must Synapse also create links and cancel meetings?
