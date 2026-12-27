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
- **Operations with side effects are not plain field edits.** They need an endpoint, a command or a job table processed in the background.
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

Builds move off the server to `synapse-builder`, which runs in Docker on the owner's local machine. The server has 2 GB of RAM shared with other services, which is too little for Node builds next to PostgreSQL.

`synapse-builder` lives in `builder/` in this repository, because it shares a protocol with Synapse, but it is a separate application: its own container and settings, and no imports from `app/`.

- **The builder initiates every connection**, over the VPN. The local machine opens no ports.
- **It holds only an API key limited to publishing builds**, with no SSH or database access to the server.
- **It uses its own checkout**, updated from GitHub, so uncommitted local work is never published and `git pull` on the server is no longer needed.
- **If the local machine is off**, builds wait and live sites keep working.

Publishing a site:

1. The builder updates the sources, syncs content kept outside git, and builds the site.
2. It uploads the result as an archive, with the commit hash and log.
3. Synapse unpacks it to `storage/.releases/<site>/<release>`, then switches the `storage/<site>` symlink to it.
4. On failure the live version is untouched, and a failed build is recorded with its log.

A few releases are kept, so a rollback is a switch to an earlier one.

Delivery is staged:

- **Stage 1 (in use):** the owner runs `publish <site>` by hand.
- **Stage 2 (implemented for the API):** the builder runs as a service and polls Synapse for queued builds. A site has at most one queued build, builds run one at a time, and a build abandoned by the builder becomes `failed` after a timeout. Requests from the admin panel and a GitHub webhook are still to come.
- **Stage 3:** server-side builds are removed. Synapse then needs the Docker socket only to reload nginx, which should be replaced so that the socket can be removed as well.

With the webhook, a push determines what is built:

| Change | Sites to build |
| --- | --- |
| `projects/<site>/` | That site |
| `package.json`, lock file, `projects/base-astro.config.mjs` | All sites |
| Careers content on Google Drive | `uptarget-co` |

#### Content outside git

Site content that the owner edits stays on Google Drive. Before each build, the builder copies it into its checkout with `rclone`. Each content folder lives either on Drive or in git, never in both, because the sync deletes files that are not on Drive.

- **Today:** `builder/config/content_sync.json` on the build machine maps a site to one Drive folder and a destination in the project.
- **Planned:** DynamicUI Bridge returns this mapping through its API, and the builder reads it from there instead of the local file. It covers every site and lists all of its content folders, so a site may have several.
- **Stays on the build machine:** `rclone.conf`. It grants access to Google Drive and must not be part of the mapping.

To decide: where the mapping is stored.

Prerequisites and limits:

- The sites repository has no lock file, and the current build command deletes any that exists, so dependency versions can change between builds. Remove the unused `@astrojs/node`, which conflicts with Astro 6, then commit `package-lock.json` and install from it.
- The 11 current sites use every published port (8091-8101). Before adding another, either widen the range or serve sites by domain on one port (preferred).

## Deployment

| Machine | Role |
| --- | --- |
| AWS 1 | VPN server and shared files |
| AWS 2 | nginx for all domains, Synapse, `nginx-sites`; proposed host for PostgreSQL |
| Local machine (64 GB RAM) | `synapse-builder`, development, real-time translation service |

All machines are connected by the VPN.

If PostgreSQL runs on AWS 2, port 5432 must be reachable only inside Docker and over the VPN, and daily backups must be stored outside that machine.

## Roadmap

1. Publishing sites from `synapse-builder` (stage 1)
2. PostgreSQL, Alembic and `clients`
3. Submissions and `action_runs` in the database
4. Telegram and Slack actions, with integrations and secrets
5. Forms and flows moved from JSON files to the database
6. API keys and direct calls for the owner's services
7. Build queue and removal of server-side builds (stages 2 and 3)
8. Incoming webhooks and Calendly

Until step 5, flows are still configured in JSON files.

## Open questions

- Will PostgreSQL run in a container on AWS 2 (proposed)? Memory there is tight while Redmine runs on it.
- Which of the owner's services will connect first, and which functions does it need?
- Is editing JSON columns in DynamicUI convenient enough for `flow_steps.params`?
- Is reacting to Calendly bookings enough, or must Synapse also create links and cancel meetings?
