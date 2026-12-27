# Tasks

The working list of planned changes. The target design is in `architecture.md`. Remove a task when it is finished; git keeps the history.

## Site builds

- [ ] Get the content folder mapping of all sites from the DynamicUI Bridge API instead of `builder/config/content_sync.json`. Where it is stored is still to be decided. See "Content outside git" in `architecture.md`.
- [ ] In `product-landing-stub`: remove the unused `@astrojs/node`, then commit `package-lock.json`.
- [ ] Queue builds automatically on push (GitHub webhook) and choose the affected sites.
- [ ] Remove server-side builds, since all sites are now published by `synapse-builder`, and the Docker socket from Synapse. Nginx reload needs another mechanism first.

## Synapse

- [ ] PostgreSQL, Alembic, the `clients` table and off-site backups.
- [ ] Submissions and `action_runs` in the database; connect DynamicUI.
- [ ] Telegram and Slack actions, with integrations and secrets.
- [ ] Forms and flows moved from JSON files to the database.
- [ ] API keys and direct calls for the owner's services.
- [ ] Incoming webhooks and Calendly.

## Fixes

- [ ] An unknown `form_name` returns 500 instead of 404.
- [ ] `email_send` and `db_save` failures are reported as success.
- [ ] Replace salted SHA-256 with a password hashing algorithm such as bcrypt.
- [ ] Check that port 8000 on the server is closed to the internet.
- [ ] Ports 8091-8101 are all in use: serve sites by domain on one port, or widen the range.
- [ ] Remove the outdated `package.json` from this repository.

## Decisions to make

- [ ] Whether the GitHub repositories should stay public.
