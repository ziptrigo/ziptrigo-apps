# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository shape

One Django 6 project (a modular monolith) serving a website made of independent products that share
an account, a credit balance and a layout. Django + HTMX. It started as two microservices
(`user-service/`, `qr_code/`) merged with `git subtree`; those were consolidated into this layout in
#47 — `README.md` explains why.

```
manage.py
config/               The Django project: settings, urls, api (one NinjaAPI), environment.py.
apps/core/            Site shell: base.html, landing page, the Privacy Policy and Terms of Use
                      pages (`apps.core.legal`, issue #96), ProductApp registry, admin site, email,
                      email verification, rate limiting (`apps.core.ratelimit`), client IP,
                      generic S3 storage (`apps.core.services.storage`), the 90-day IP retention of abuse reports
                      (`apps.core.services.ip_retention`), a QR image helper
                      (`apps.core.services.qr_image`), in-app notifications (the header bell, issue
                      #169), Markdown rendering / search text / checklist editing
                      (`apps.core.markdown`, issue #176), the OpenAI client factory and reply
                      unwrapping Receipts and To-do share (`apps.core.services.ai`, issue #183),
                      the inbound-email parser and sender-authentication code they share
                      (`apps.core.services.mail`, issue #186, see "Mail parsing"),
                      per-field form errors for the 422 partials
                      (`apps.core.field_errors`, issue #219, see "HTMX form views"),
                      Web Push notifications, the service worker and the web manifest
                      (`apps.core.services.push`, issue #239, see "Web Push"),
                      the request-channel context variable and its middleware
                      (`apps.core.request_channel`, issue #274: which entry point a change came
                      in through, read by To-do's activity log),
                      and the Alpine components every product
                      shares (`core/js/components.js`: `copyText`, `confirmModal`,
                      `notificationBell`; `core/js/fragment_modal.js`: `fragmentModal`),
                      and the export engine Receipts, To-do and W-9 Tracker share (issue #326:
                      `core/models/exports.py`, `core/services/exports.py`,
                      `export_names.py`, `export_errors.py`, `core/date_ranges.py`),
                      and renaming a stored file while keeping its extension
                      (`apps.core.services.filenames`, `{% load filenames %}`; see "Renaming files").
apps/accounts/        User model, auth pages + API, JWT auth classes, the memory of confirmed
                      addresses (`KnownEmail`, issue #160), sign-in by emailed code or link (#295).
apps/billing/         CreditAccount (balance) + CreditTransaction (ledger), credit services, the
                      shared storage price (BillingSettings), promo codes (issue #70, see "Promo
                      codes": PromoCode + PromoRedemption, the redeem form and link, the admin
                      section), the welcome credits of a new account (issue #160, see "Welcome
                      credits"), the Costs page listing every app's prices (see "Costs page").
apps/feedback/        Footer "Feedback" page: saves a user's message, emails a receipt and a notice
                      to superusers; admin triage by status.
apps/vendors/         Vendors shared by the apps that use them (issue #360: Receipts and W-9 Tracker). **Not a product** (no `ProductApp`, nothing in the menu): the `Vendor` and
                      `VendorAlias` models, matching, aliases, rename / vet / merge / delete, the shared
                      Vendors pages (`/vendors/`, `/vendors/<id>/`; its account menu item comes through `apps.core.account_menu`) and
                      the registry the using apps plug into (see "Vendors").
apps/qr_code/         QR codes: dashboard/editor pages, API, `/go/<code>` short links, share links with the
                      public `/q/<code>` pages, emailing a link, reports and takedown, and the share-link JWT endpoints
                      and `inv qrcode` commands (issue #5, see "QR code specifics" > "Sharing").
apps/file_transfer/   File transfer: logged-in + anonymous sending, dashboard/download pages,
                      S3 uploads, metering, "download all" zip, jobs, and file requests (issue
                      #306: a link for other people to upload files to you, see "File requests").
apps/receipts/        Receipts (issue #98): receipts and invoices in, extracted fields out. Models,
                      uploads, email intake, AI extraction, billing, jobs, admin, the web pages, the
                      JWT API (`/api/receipts/`) and the `admin/receipts.py` CLI (see "Receipts"),
                      and "Download files": zip files of everything, built in the background and
                      kept 30 days (issue #315, see "Receipts" > "Exports"), and Reports (issue #351,
                      by vendor or category, XLSX/CSV/PDF, see "Receipts" > "Reports").
apps/short_url/       Short URLs (issue #162): links with editable destinations, the public `/s/<code>`
                      redirect (root-mounted), click analytics, password and preview pages, abuse
                      tooling, one-off billing of its extras, dashboard/stats pages, the JWT API
                      (`/api/s/`) and the `admin/shorturl.py` CLI (see "Short URLs").
apps/todo/            To-do (issue #161, foundation #178): tasks and subtasks with per-user numbers
                      from 1000, labels, due dates in the user's time zone, task states and
                      resolutions (#272), Today / Upcoming / All / Closed / Trash pages, task billing (a monthly free allowance, then a price),
                      projects (#314: a task is in at most one, sections, a manual order, archive and delete),
                      tasks added by email, the JWT API (`/api/todo/`) and the `admin/todo.py` CLI
                      (see "To-do").
apps/notes/           Notes (issue #260, PRs 2 to 6 of 6): Markdown notes with tags, versions
                      and conflict handling, a live-preview editor, free slots, a creation price
                      and yearly renewals with the lock, archive, Trash, manual order, share links
                      with the public `/n/<code>` pages (read-only or editable), reports and admin
                      takedown, search and saved filters, the JWT API (`/api/notes/`) and the
                      `admin/notes.py` CLI (see "Notes").
apps/world_time/      World Time (issue #269): a world clock. Tabs of locations (cities from a GeoNames
                      extract seeded into the database, or bare time zones), the grid of the home
                      row's day in every location, picking a time range, sharing it as an event with a
                      public `/w/<code>` page, the JWT API (`/api/time/`) and the `admin/worldtime.py`
                      CLI. Free: no credits (see "World Time").
apps/w9/              W-9 Tracker (issue #360, phases 3a, 3b, 4, 5a, 5b and 5c): the W-9s vendors send you (uploaded, or
                      emailed to `w9+<code>@ziptrigo.com`), kept so they can
                      go to accounting, and sent to accounting as an emailed link opened with a code. Uploads to S3 (optional storage settings), read by the AI (1 credit a
                      reading, in the `receipts` queue) or typed in (only the last 4 digits of the taxpayer
                      ID), filed under a shared vendor, mark as sent, 1099 decisions per vendor and tax year,
                      the "Missing W-9" list fed by Receipts' activity through the vendors registry, the
                      Trash, storage billing, accounting contacts, the shared `/w9s/<code>` pages and the `/w9r/<code>` page a vendor opens to send a W-9, and exports (zip files of the W-9s with two CSVs, a free CSV; see "W-9 Tracker").
admin/                Typer CLIs for lint/test/server/pip/api/aws/email/users/qrcode/filetransfer/
                      receipts/shorturl/todo/notes/worldtime. Via `inv`.
docs/openapi.yml      The API spec (OpenAPI 3.1), generated by `inv api generate`; see "OpenAPI
                      document" under "API".
tests_e2e/            Playwright end-to-end tests (separate `pytest_e2e.ini`); `tests_e2e/ai/`: Markdown
                      test plans run by an AI agent driving a browser, one per area, against local
                      Postgres, Floci and a real SMTP/IMAP mailbox (see its README and "AI-agent
                      test plans" under Conventions).
conftest.py           Fixtures shared by every app's tests (`user`, `api_client`, ...).
pyproject.toml        Deps, ruff/ty/pytest/import-linter config, `inv` module registry.
.github/workflows/    CI (`ci.yml`): `inv lint all --check` on every push/PR, then `inv test unit` only
                      when the push or PR changes a file under `apps/`.
```

`AGENTS.md` just redirects here.

## Commands

Tooling is exposed through `typer-invoke`, which mounts each `admin/*.py` module as an `inv`
subcommand group. The module registry is `[tool.typer-invoke].modules` in `pyproject.toml`.

```bash
inv lint all                  # ruff check --fix + ruff format + ty + import-linter
inv lint all --check          # CI mode: report only, non-zero exit
inv lint ruff <path>
inv lint ty [target]          # target: an app under apps/ or `admin`; omit to check everything
inv lint imports              # import-linter: the dependency rules between apps
inv test unit                 # all apps
inv test unit qr_code billing # some apps (directory names under apps/)
inv test e2e [--no-headless]  # Playwright, uses pytest_e2e.ini
inv server run [local|prod]     # runserver on :8000
inv pip sync                  # uv sync --frozen, all groups
inv api generate [--bump patch|minor|major]   # docs/openapi.yml; bumps the version only if the spec changed
inv api generate --check      # exit 1 if docs/openapi.yml is out of date; writes nothing
inv qrcode links local <qr-id> | share local <qr-id> [--label ... --expires 2026-12-31 --to a@x --to b@y --message ...] | unshare local <qr-id> <link-id> [--yes]   # share links (issue #5)
inv qrcode login local <email>                  # JWT CLIs over /api/qr/, /api/ft/, /api/receipts/, /api/s/, /api/todo/, /api/notes/, /api/time/
inv filetransfer send local report.pdf --to a@example.com [--title "Q3 report"]
inv filetransfer request-create local ["Wedding photos"] [--message ... --anyone | --signed-in | --to a@x --to b@y --max-files N --max-gb N --expires 30|none|2026-12-31 --password]   # file requests (issue #306); the password via FILETRANSFER_LINK_PASSWORD or a hidden prompt
inv filetransfer requests local [--filter active|ended|all] | request-get local <id> | request-edit local <id> [--title ... --to a@x --clear-max-files ...]
inv filetransfer request-done local <id> | request-reopen local <id> | request-download local <id> --out ./photos [--force] | request-delete local <id> [--yes]
inv receipts login local <email>                # password: prompt, or RECEIPTS_PASSWORD
inv receipts upload local invoice.pdf ./scans   # files or folders; unsupported types are skipped
inv receipts list local --status needs_review --from 2026-10-01 --to 2026-10-31 [--vendor <id>]
inv receipts get local <receipt-id>              # also the vendor's vetted state and "read as" name
inv receipts export local --out receipts.csv [--status ... --vendor ... --q ... --from ... --to ...]
inv receipts export-files local --out ./zips [--layout year-vendor|vendor-year --status ... --vendor ... --q ... --from ... --to ... --duplicates --yes --force --wait 30]   # quotes, asks to confirm the cost, waits, downloads the zip files (issue #315)
inv receipts exports local | export-get local <id> | export-download local <id> --out ./zips [--force] | export-delete local <id> [--yes]
inv receipts vendors local [--to-vet] [--q acme] # id, name, vetted, receipt count
inv receipts vendor-rename local <id> "New name" [--not-vetted]  # a clash (409) names the other
inv receipts vendor-vet local <id>... [--unvet]
inv receipts vendor-merge local <keep-id> <id>... [--yes]
inv receipts inbox local                        # the address receipts can be emailed to
inv receipts regenerate local [--yes]           # retire the address and issue a new one
inv shorturl login local <email>                # password: prompt, or SHORTURL_PASSWORD
inv shorturl create local https://example.com/long [--alias spring-sale --tag promo --max-clicks 100 --yes]
inv shorturl quote local https://example.com --alias spring-sale   # what a create would cost
inv shorturl list local [--status active --tag promo --q sale --sort=-click_count]
inv shorturl get local <link-id>                 # also what its next paid actions would cost
inv shorturl update local <link-id> [--destination ... --clear-expires --password --yes]
inv shorturl enable|disable|delete local <link-id>   # enable and delete ask first (--yes skips)
inv shorturl analytics local <link-id>           # open the detailed statistics (paid once per link)
inv shorturl stats local <link-id> [--range 7|30|90|all]
inv shorturl preview local <link-id>             # what /s/<code>+ shows, and whether it works now
inv shorturl qr local <link-id> --out link.png
inv todo login local <email>                    # password: TODO_PASSWORD, else a hidden prompt (never an argument)
inv todo add local "pay rent every month on the 1st"   # the date is read from the title (--no-parse: don't)
inv todo add local call the dentist --due 2026-11-05T15:00 --priority 2 --label health --parent 1200
inv todo list local [--view today|upcoming|all|closed|trash --q "rent*" --regex --include-closed]
inv todo list local --state in-progress --state blocked | --view closed --resolution wont-do
inv todo list local --priority 1,2 --label home --from 2026-11-01 --to 2026-11-30 --sort priority
inv todo get local 1234 [--history]             # everything: state, blockers, description, comments, reminders, files, referenced by
inv todo history local 1234 [--limit 50 --before <cursor>]   # the activity log, newest first
inv todo edit local 1234 [--title ... --priority 1 --due 2026-11-05T09:00 --clear-due --label home --remove-label later]
inv todo edit local 1234 --state on-hold | --blocked-by 1200 --blocked-by 1201 | --clear-blocked-by
inv todo add local "send invoice" --state in-progress --blocked-by 1200
inv todo done local 1234 1235 | trash local 1234 | restore local 1234    # done = close as Done
inv todo close local 1234 [--wont-do --note "not needed" --subtasks done|wont-do|leave] | reopen local 1234
inv todo resolution local 1234 done|wont-do | state local 1234 todo|in-progress|on-hold
inv todo block local 1234 1200 1201 | unblock local 1234 1200
inv todo postpone local 1234 tomorrow|next-week|next-weekend|2026-12-24
inv todo overdue-to-today local
inv todo comment local 1234 asked the landlord  # comments local 1234 lists them
inv todo labels local | label-add local home --color "#336699" | label-edit local home --name house | label-delete local home [--yes]
inv todo projects local [--archived | --all] | project-add local Website relaunch --color "#5b8def" | project-edit local Website --name Site
inv todo project-archive|project-unarchive|project-delete local Website [--yes] | section-add local Website Design | section-rename local Website Design Visuals | section-delete local Website Design [--yes]
inv todo add local "review mockups" --project Website --section Design | edit local 1234 --project Website | --no-project | --section Design | --no-section
inv todo list local --project Website [--project none --include-archived --sort manual]
inv todo remind local 1234 60 [--channel in_app|email|both] | unremind local 1234 <reminder-id>
inv todo upload local 1234 contract.pdf photo.jpg   # SHA-256, presigned PUT, complete; exit 1 if any failed
inv todo download local <attachment-id> [--out contract.pdf --force]   # streams to .part, then renames
inv todo rename-file local <attachment-id> Whiteboard notes   # the new name without the extension, which is kept
inv todo export-files local --out ./zips [--range this-year|last-30-days|... --from 2026-01-01 --to 2026-12-31 --yes --force --wait 30]   # the files of the tasks created in the range as zip files: quotes, asks to confirm the cost, waits, downloads (issue #326)
inv todo exports local | export-get local <id> | export-download local <id> --out ./zips [--force] | export-delete local <id> [--yes]
inv todo export-xlsx local --out tasks.xlsx [--range ... --from ... --to ... --force]   # the free quick workbook of the tasks (a Tasks and a Comments sheet)
inv todo filters local | filter-run local <id-or-name> [--limit 20]
inv todo settings local [--default-due-time 09:00 --default-reminder 15|none --default-channel both --default-view today|upcoming|all]
inv todo inbox local                            # the address tasks can be emailed to
inv todo regenerate local [--yes]               # retire the address and issue a new one
inv notes login local <email>                   # password: NOTES_PASSWORD, else a hidden prompt (never an argument)
inv notes add local "Weekly plan" --file plan.md [--tag work --yes]   # or pipe it: cat plan.md | inv notes add local Weekly plan --yes
inv notes list local [--view active|archived|trash|all --q "deploy*" --regex --tag work --shared --sort updated --dir desc]
inv notes get local <note-id> > plan.md         # the Markdown on stdout, title/id/version/tags on stderr
inv notes edit local <id> [--title ... --file plan.md --tag work --remove-tag later]   # sends the version it read; a conflict (409) exits 1
inv notes archive|unarchive|trash local <id> | restore|duplicate local <id> [--yes] | delete local <id> [--yes]   # restore/duplicate ask when it costs
inv notes download local <id> [--out plan.md --force]   # streams to .part, then renames
inv notes versions local <id> | version-restore local <id> <version-id> [--yes]
inv notes links local <id> | share local <id> [--edit --label "for Sam" --expires 2026-12-31] | unshare local <id> <link-id> [--yes]
inv notes tags local | tag-add local work --color "#336699" | tag-edit local work --name job | tag-delete local work [--yes]
inv notes filters local | filter-run local <id-or-name> [--limit 20]
inv worldtime login local <email>               # password: WORLDTIME_PASSWORD, else a hidden prompt (never an argument)
inv worldtime tabs local | tab-add local Team Europe | tab-rename local Team Work | tab-delete local Work [--yes]
inv worldtime now local [--tab Team --at 2026-11-20T15:00]   # the time in every location of a tab
inv worldtime locations local [--tab Team]      # the rows of a tab, with their ids
inv worldtime search local porto                # what the location search offers (cities, zones, PST)
inv worldtime add local porto [--tab Team --label "Porto office" --first] | add local --zone UTC | --city 2735943
inv worldtime label local Porto Porto office | home local Tokyo | remove local Tokyo [--yes] | reorder local Tokyo Lisbon
inv users create local me@example.com [<password>] [--superuser | --staff] [--confirm]
inv users confirm local me@example.com          # what following the emailed link does, without the email
```

Every command accepts `--dry` to print the shell command without running it (the JWT HTTP-client
CLIs -- `qrcode`, `filetransfer`, `receipts`, `shorturl`, `todo`, `notes`, `worldtime` -- run no shell command, so they have no `--dry`). The app names `inv`
accepts come from `admin/django_app.py`, which discovers them from `apps/*/apps.py`.

**`inv users`** (`admin/users.py`) is not an HTTP client: it runs the management commands
`create_user` and `confirm_email` (`apps/accounts/management/commands/`) in the environment you
name, so it acts on that environment's database. `create <env> <email> [<password>]` takes
`--superuser` (also staff) or `--staff` (mutually exclusive) and `--confirm`; the password may be
omitted (typed with the echo hidden) or come from `USERS_PASSWORD`, and reaches the management
command through its environment, never its arguments, so it isn't in `ps`; an argument stays in
shell history. It must pass the sign-up rules (`PasswordValidator`), and an email that differs
from an existing one only in case is refused (unlike `createsuperuser`). Creation is one
transaction with the confirmation. `confirm <env> <email>` goes through
`accounts.services.email_confirmation.confirm_user`, the function the emailed link uses too, so
the `email_confirmed` signal fires (billing grants a promo code's credits then), pending
confirmation links for the address are retired, and an already confirmed account is untouched.
`prod` loads `.env.prod`, whose `DATABASE_URL` host is only reachable inside the server's
network: use a tunnel with `DATABASE_URL` overridden, or run the management command in the
container. Tests: `apps/accounts/tests/test_user_commands.py`, `admin/tests/test_users.py`.

`admin/server.py` and `admin/api.py` each define one typer command, which typer collapses away
when the module is run directly (`python3 -m admin.server`) but which `inv` preserves
(`inv server run`, `inv api generate`).

### Running tests directly

Run pytest from the repo root; `DJANGO_SETTINGS_MODULE=config.settings` and
`testpaths = ['apps', 'admin']` are set in `pyproject.toml`, and default addopts include
`--reuse-db --no-migrations`. `admin` is there for `admin/tests/` (currently
`admin/filetransfer.py`'s, `admin/receipts.py`'s, `admin/shorturl.py`'s and the token-file and request handling of `qrcode`/`utils`) -- plain HTTP-client CLI logic with no Django/database
dependency of its own, picked up by the same `pytest`/`inv test unit` run as every app's tests:

```bash
ENVIRONMENT=local pytest apps/accounts/tests/unit/test_jwt.py::test_access_token
```

### Dependencies

`admin/pip.py` wraps `uv` over the single lockfile. Scopes are `main` (`[project.dependencies]`) and
`dev` (`[dependency-groups].dev`). There are no per-app groups: the site deploys as one unit.

```bash
inv pip sync dev                  # main + dev tools
inv pip package dev -p django     # upgrade one declared package
inv pip compile --clean           # delete uv.lock and re-lock from scratch
```

`admin/pip.py` validates `-p` names against what's declared, so update `pyproject.toml` first.

## Architecture

### Dependency rules between apps

```
qr_code | file_transfer | receipts | short_url | todo | notes | world_time | w9   products; may not import each other
billing | feedback | vendors   shared, not products; may not import each other either
accounts
core
```

Each app may import only from layers below it. Enforced by the import-linter contract in
`pyproject.toml` (tests are exempt). Consequences worth knowing:

- `core` can't import `accounts`, so the admin site's request type is `PermissionsMixin`, and the
  nav/landing page learn about products from the `apps.core.products` registry, which each
  product fills in its `AppConfig.ready()`. The registry also orders and filters them per user (`products_for`,
  `visible_products`: a user's `app_order` / `hidden_apps` read as plain attributes, see "Auth" >
  "Apps"), which is why the `products` context processor only returns the visible ones.
- `accounts.User` has no `credits`; the balance lives in `billing.CreditAccount`. Change it only
  through `apps.billing.services` (`add_credits`, `spend_credits`, `apply_credits`,
  `get_balance`), passing `source='<app label>'` from a product. Templates get the balance as
  `credits_balance` from `apps.billing.context_processors.credits`.
- **The storage price is shared** (issue #98): credits per GB stored per day is one number for every
  product that stores files for a logged-in user (file transfer now, receipts later), the
  `BillingSettings` singleton's `storage_price_per_gb_per_day` (`BillingSettings.load()`, admin at
  `/admin/billing/billingsettings/`). Products read it through
  `apps.billing.services.get_storage_price_per_gb_per_day()` and do the daily accrual arithmetic
  with `storage_charge(accrued, size_bytes, price)` -> `(whole_credits_to_spend, new_remainder)`
  (floor, remainder carried, quantized to 6 decimal places like `Transfer.accrued`) rather than
  each rolling their own. `file_transfer`'s
  `meter_transfer` takes the price as an optional argument so the daily job loads it once per run.
  It used to be `FileTransferSettings.price_per_gb_per_day`: `file_transfer` migration
  `0006_copy_price_to_billing_settings` copied any customised value into `BillingSettings` (it
  lives in `file_transfer` because `billing` can't depend on a product; it only copies when no
  `BillingSettings` row exists yet), and `0007` dropped the old column (#102, a release after the
  copy, so an old container serving during that deploy never lost the column it read).
- `billing` can't import a product either, so it exposes a `credits_added` signal
  (`apps.billing.signals`, sent from `add_credits` after commit) for a product to react to a top-up
  without `billing` knowing it exists. `file_transfer` listens for it to re-enable a user's
  suspended transfers (`apps/file_transfer/apps.py`). A suspended transfer is re-enabled only when
  the balance covers *its own* next day (`services.metering.daily_cost`: `ceil(price x size / GiB)`,
  at least 1; several of a user's: oldest suspension first, running sum) -- the receiver, the daily
  fallback and `reenable_transfer_action` all apply it, since a flat 1 credit would forgive the day
  it couldn't pay on every run (free storage). Re-enabling a *disabled* transfer needs a day's cost
  too, on purpose: it is the next charge the transfer incurs. The write is conditional on the status
  that was read (`reenable_transfer` returns whether it matched), so racing the grace-period delete
  or delete-now can't resurrect an ended transfer. A suspended transfer's billing clock restarts at
  now; a disabled one keeps its `last_billed_at`, clamped to no earlier than 24h ago, so
  disable + re-enable can't dodge the day in progress and a long disabled stretch is still not a
  backlog. A transfer held for abuse review is re-enabled without counting toward the running sum.
  The suspension email states the credits needed; a suspension also creates an in-app notification
  (see "Notifications").
- The same shape covers background jobs: `core` can't import a product to discover its jobs, so
  `apps.core.scheduler` is a registry (like `apps.core.products`) that a product fills from its own
  `AppConfig.ready()`. See "Queue and scheduler" below.
- `accounts` can't import `billing` either, so the register page's optional promo code field
  (issue #70) is a hook: `apps.accounts.signup_codes` holds one `SignupCodeHandler` (`validate(code,
  email)` raising a `ValidationError` the form shows, `attach(user, code)` after the row exists)
  that `BillingConfig.ready()` registers; without one a typed code is "Invalid code". And
  `accounts` emits `signals.email_confirmed` (on commit, `send_robust`, from `confirm_token` and
  from a password reset that confirms the address) for `billing` to grant the credits a signup
  code reserved. See "Promo codes". It also emits `signals.account_created` (every new `User` row,
  in the creating transaction, `send_robust`, from a `post_save` receiver in `AccountsConfig`) for
  `billing` to open the welcome credits of a genuinely new account, including one created already
  confirmed by "Sign in with Google/Microsoft", which gets no `email_confirmed`. See "Welcome
  credits".
- Cross-app links in templates (a `{% url 'core:privacy' %}` in a file_transfer template)
  are fine; they aren't imports. A link to the Credits page is built by `apps.billing.services.credits_url`
  or `{% credits_url %}`, never by hand (see "Credit usage report").

### Settings and environment

`config/settings.py` is the only settings module. It calls `select_env()` from
`config/environment.py` and **raises on failure** rather than falling back to defaults — except
under pytest, which must not depend on machine-local config. `config/environment.py` must stay
Django-free (settings imports it before Django is configured); `admin/environment.py` is a thin
binding over it for the CLIs.

The convention: `.env.<environment>` at the repo root where `<environment>` ∈ {`local`, `prod`}; if
`ENVIRONMENT` is set, use it; otherwise require exactly one `.env.*` file (ignoring
`.env.example` and `.env.staging`). `.env.*` is gitignored — copy `.env.example` to `.env.local`. `apps/core/checks.py`
re-validates env selection and `EMAIL_BACKENDS` at `runserver` startup.

The deployments' env files are `.env.prod` and `.env.staging` at the repo root, next to `.env.local`,
scp'd to `/opt/docker/ziptrigo-apps/<env>/.env` on the VPS. This repo is their only home; the
`infra` repo holds none. Both deployments run with `ENVIRONMENT=prod` (staging mounts its own file
as `.env.prod`), which is why `.env.staging` is in `IGNORED_ENV_FILE_SUFFIXES`. With `.env.local` and
`.env.prod` both present, local runs need `ENVIRONMENT` set. All three are listed in
`admin/secrets_files.txt` for `inv secrets backup` / `restore`.

With `ENVIRONMENT=prod`, settings raise `ImproperlyConfigured` if `SECRET_KEY`, `JWT_SECRET` or
the file transfer S3 credentials (`FILE_TRANSFER_AWS_ACCESS_KEY_ID`/`_SECRET_ACCESS_KEY`) are
missing or still placeholders (`config/secret_checks.py`, also Django-free). The same goes for
Receipts' `OPENAI_API_KEY`, `OPENAI_RECEIPTS_MODEL`, `RECEIPTS_S3_BUCKET`,
`RECEIPTS_AWS_ACCESS_KEY_ID` and `RECEIPTS_AWS_SECRET_ACCESS_KEY`: Receipts has no feature flag, so
infra and the env files must land before the app deploy (local and pytest need none of them).
To-do attachments (issue #184) are the same: `TODO_S3_BUCKET`, `TODO_AWS_ACCESS_KEY_ID` and
`TODO_AWS_SECRET_ACCESS_KEY` are required with `ENVIRONMENT=prod` (`config/secret_checks.py`; the
infra side is issue #185 and must land first), `TODO_S3_REGION` defaults to `AWS_REGION` and
`TODO_S3_ENDPOINT_URL` is optional (Floci locally). The same bucket again, keys under `todo/`.
`apps.todo.checks` warns (`todo.W002`) about a partial local configuration.
W-9 Tracker's storage (issue #360) is the opposite: **optional, not in `config/secret_checks.py`**
(`W9_S3_BUCKET`, `W9_AWS_ACCESS_KEY_ID`, `W9_AWS_SECRET_ACCESS_KEY`, `W9_S3_REGION` defaulting to
`AWS_REGION`, `W9_S3_ENDPOINT_URL`; the same bucket, keys under `w9/`), because the infra side (the IAM
scope for `w9/*`) did not exist when it was built and the site must deploy without it. See "W-9 Tracker"
> "Storage". Receiving W-9s by email (phase 5a) is off while that storage is off and needs no other setting beyond
`W9_INBOUND_ADDRESS` (`w9@ziptrigo.com`; **staging must set `w9-staging@ziptrigo.com`**, since the default is the production address and SES would route what staging tells users to production; not a secret; see "W-9 Tracker" > "Receiving W-9s by email" > "Deploy checklist"). Reading a W-9 with the AI (phase 3b) is optional too: `OPENAI_W9_MODEL` (falls back to
`OPENAI_RECEIPTS_MODEL`), `W9_AI_TIMEOUT_SECONDS` (60), `W9_AI_MAX_RETRIES` (1) and the `W9_DOCUMENT_*` budget of
the child process (the `RECEIPTS_DOCUMENT_*` defaults) are not in `config/secret_checks.py`: without a key and a
model reading is off and a W-9 is typed in (`w9.W002` warns about a key with no model).

File transfer storage is one private S3 bucket per environment (`FILE_TRANSFER_S3_BUCKET`, keys
`transfers/<transfer_id>/<file_id>` -- deliberately not `.../<filename>` as spec section 11 says,
see `apps.file_transfer.services.storage`'s module docstring for why), defined with its CORS,
lifecycle rule and IAM user in the `infra` repo's `apps/ziptrigo-apps` (see its README); local points
`FILE_TRANSFER_S3_ENDPOINT_URL` at Floci. Each part of a multipart upload carries its own SHA-256
checksum (`x-amz-checksum-sha256`, computed client-side and passed into the presigned URL --
see `services.uploads.presign_parts`), so that bucket's CORS config (issue #60) must
allow the `x-amz-checksum-sha256` request header and expose the `ETag` response header, or uploads
fail in the browser with a CORS error rather than an S3 one. The checksum and each part's
`Content-Length` are *signed* into the URL, so S3 rejects a PUT whose body differs in size or
content. That only holds under SigV4, so `get_storage()` builds its client with
`signature_version='s3v4'` (#100) and `presign_part_url` refuses a client whose URL doesn't sign
them; `services.uploads.complete_file_upload`'s `head_object` size check against the declared
size stays as a second guard.

The S3 wrapper itself is generic and lives in `core`: `apps.core.services.storage.S3Storage` is a
dataclass over a `bucket` and a boto3 client (`build_client(region, endpoint_url, access_key_id,
secret_access_key)` builds one; an app wires its own settings into it, so apps can use different
buckets/credentials). Besides the multipart methods it has `put_object`, `copy_object`,
`delete_objects` / `delete_prefix` (both raise `RuntimeError` naming the keys when `DeleteObjects`
answers 200 with per-key `Errors`, after deleting the rest, so a caller retries instead of
recording the files as gone),
`get_object_bytes` (optional `max_bytes`), `list_keys` (returns a plain list that may be truncated
at `max_keys`; pass `None` when completeness matters), `presigned_put_url` (a single PUT with
`Content-Length` and `x-amz-checksum-sha256` signed in; it raises
`UnsupportedSignatureVersionError` when the URL it generated doesn't sign `Content-Length`, i.e. a
non-SigV4 client, and so does `presign_part_url` when given a size or checksum; note `client.meta.config.signature_version` reads `'s3v4'` even for a default
client whose presigned URLs are SigV2, so it inspects the URL's signed headers instead) and a `presigned_get_url` with
`disposition` / `content_type` (an explicit `content_type` with `inline` must be one of
`INLINE_CONTENT_TYPES`: PDF, JPEG, PNG, WebP, GIF, plain text).
`apps.file_transfer.services.storage` keeps `get_storage()` (builds that class from the
`FILE_TRANSFER_*` settings), the key helpers and the part-size constants, and re-exports
`S3Storage` / `ObjectInfo`. botocore signs presigned URLs with legacy SigV2 in older regions
(`us-east-1`, `eu-west-1`, ...) unless the client is built with `signature_version='s3v4'`, and
SigV2 does **not** sign `Content-Length`; `build_client` keeps botocore's default unless asked,
so every app passes `'s3v4'` (file transfer since #100, receipts from the start).

### Auth

One `AUTH_USER_MODEL`: `accounts.User` (UUID pk, email login, `status`). Two mechanisms coexist:

- **Django sessions** for the web UI: every page and every HTMX form view is `@login_required`
  (`LOGIN_URL='accounts:login'`). The login page is a session form view
  (`apps/accounts/views/login.py`, CSRF-protected, honours a same-site `next`; without one every
  sign-in -- password, Google, Microsoft -- lands on the home page, see
  `redirects.redirect_target`); logout is
  POST-only (a GET just redirects to the login page and ends nothing). The browser never holds a JWT. `accounts.backends.EmailBackend` is plain
  `ModelBackend` (no overrides; the class stays because sessions and `google_oauth.LOGIN_BACKEND`
  name its path): it hashes once for an unknown email, so login timing doesn't reveal accounts,
  and refuses `is_active=False` users at login and on every session load. Such a login answers
  "Invalid credentials" (the `status` check, "User not active", comes after `authenticate`).
- **JWTs** for `/api/`, i.e. external clients like `admin/qrcode.py`, `admin/filetransfer.py`,
  `admin/receipts.py` and `admin/shorturl.py`
  (`apps.accounts.auth.JWTAuth` / `AsyncJWTAuth` / `AdminAuth`, which also reject non-`ACTIVE`
  users). Claim `sub`, signed with `JWT_SECRET`, token classes in `apps/accounts/tokens.py`.
  **Tokens are bound to the password**: every access and refresh token carries `pwd`
  (`tokens.PASSWORD_CLAIM`, a `SECRET_KEY`-keyed HMAC of the password hash, never the hash itself),
  and `JWTAuth`/`AsyncJWTAuth` (so `AdminAuth` too) and `POST /api/auth/refresh` reject a token
  whose `pwd` doesn't match the user's current password. Any password change -- the account page,
  a reset, the admin, `set_unusable_password` -- therefore revokes every token issued before it,
  like Django's session auth hash does for sessions. So does anything else that rewrites
  `User.password`, e.g. Django rehashing it on login after a hasher upgrade: it kills outstanding
  JWTs and password reset links alike. A token without the claim is rejected, so
  tokens issued before this shipped stopped working and CLI users had to log in again once.
  **Refresh tokens rotate** (issue #252, `services/refresh_tokens.py`, model `accounts.RefreshToken`,
  migration `0009`): a client in regular use never signs in again, an unused refresh token still dies
  after 30 days. `POST /api/auth/refresh` (`{"refresh_token"}`) answers the same `TokenResponse`
  (`access_token`, `refresh_token`, `token_type`, `expires_in`) but `refresh_token` is now a **new**
  token (`CustomRefreshToken.for_user`, so the `pwd` claim is re-stamped and the 30 days restart); the
  client must store it. The status, `is_active` and `pwd` checks run first (403 / 401, as before).
  Login and refresh write one row per issued token (by `jti`; never the token) in a **family** (all
  descended from one login). The first use of a token marks it rotated; **within
  `JWT_REFRESH_GRACE_SECONDS` (60) of that** it may be used again and gets another successor (an app
  and its widget racing on one token; the siblings are all valid) -- but at most `MAX_SUCCESSORS`
  (3, `successor_count` on the row) per token, a fourth use being a replay too; **after the window it
  is a replay**: the whole family is revoked (`revoked_at`) and the request is a 401
  `Invalid or expired refresh token` (the same body as every other invalid token), the real client
  signs in again. **Trade-off, accepted:** replay detection only works after the window; inside it a
  stolen copy of a token just gets a sibling of its own (bounded by `MAX_SUCCESSORS`) and the family
  lives on until someone reuses an old token later. The checks run in order signature, user, status,
  `pwd`, then **`REFRESH_USER`** (60/hour per user, `ratelimit.hit_user` + `enforce`: a JSON 429 with
  `Retry-After`; charged only after those checks, so garbage tokens never spend a user's budget),
  then `rotate`. A token with no row (a **legacy** one, issued before this shipped) is accepted once
  and migrated: a row is made for it in a family of its own, so nobody is logged out by the deploy.
  The decision runs under `select_for_update` in one transaction (the unique `jti` settles two
  concurrent first uses of a legacy token; `now` is read after the lock) and, as in email
  verification, is decided inside `atomic()` and raised after it, so a revocation is committed
  before the 401. **Deploy note:** a client must persist the `refresh_token` that refresh returns
  (the Android app does, `TokenAuthenticator` stores `body.refreshToken`; the CLIs never refresh);
  one that keeps reusing its first token has its second refresh after the window treated as a replay. The daily
  `accounts.purge_refresh_tokens` job (`accounts/jobs.py`, registered from `AccountsConfig.ready()`)
  deletes rows past `expires_at`. Read-only `RefreshTokenAdmin` (filters: revoked, rotated; `accounts.refreshtoken` is in
  `CASCADE_WITH_USER_MODELS`). `accounts.W005` warns when `JWT_REFRESH_GRACE_SECONDS` is outside 0 to
  3600. **Access tokens are not tracked**: revoking a family stops refreshing,
  not an access token already issued. **Decided, not done:** the access token keeps its 14 days
  (`JWT_EXP_DELTA_SECONDS`) because the CLIs (`admin/utils.py`) store only an access token and have no
  refresh; shortening it (to an hour, say) needs them to refresh first, a follow-up. No absolute cap
  on a family's age either (a client in daily use is signed in until it stops); adding one is a column
  (`family_started_at`) and a check in `rotate`. **Follow-ups, not done:** closing the legacy path
  (a row-less token accepted once) after 30 days, and a logout / revoke-family endpoint. ninja_jwt's own `ROTATE_REFRESH_TOKENS` /
  `token_blacklist` are not used. Tests: `apps/accounts/tests/api/test_refresh_rotation.py`.

`POST /api/auth/login` only issues JWTs; it never starts a session. Register, forgot-password,
reset-password and resend-confirmation (issue #52) are session form views too, the same as login
-- CSRF-protected, POST-only, following the "HTMX form views" convention below; the browser never
sees a JWT on any of them. `/api/auth/…` still exposes `forgot-password`, `reset-password` and
`resend-confirmation` for non-browser clients; both surfaces share the same
`apps.accounts.services` logic (`password_reset.get_password_reset_service`,
`email_confirmation.get_email_confirmation_service`) and the same `apps.core.ratelimit` rules, so
validation and throttling can't drift between them. A reset also confirms the account's email (see
below).

**Accounts are created only on the web register page** (issue #117): `POST /api/auth/signup` was
removed, so an API client (or, later, an MCP client -- issue #121) always works on behalf of an
account a person created in the browser. The register page has a **Cloudflare Turnstile captcha**
(`apps.accounts.services.captcha`), on only when `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`
are both set (`apps.accounts.checks` warns, `accounts.W002`, about one without the other; pytest
runs with both blanked by an autouse fixture in `apps/accounts/tests/conftest.py`). The widget is
rendered explicitly by `accounts/js/turnstile.js` so the form htmx swaps in after a 422 gets a fresh
one (tokens are single-use), and the submit button stays disabled until it yields a token; after a
429 (retargeted to `#register-msg`, so the form isn't swapped and the token may already be spent)
it resets the widget. The view checks, in order: the form (an invalid one spends neither the token
nor a rate limit), the captcha (`SIGNUP_CAPTCHA_IP` bounds the calls to Cloudflare; an empty token
is rejected without one), then `SIGNUP_IP`, then `create_account`. `RegisterForm` never checks
whether the email is taken (issue #117 review): it runs before the captcha and every rate limit.
`captcha.verify` **fails closed** (timeout, non-200, bad JSON: rejected) and, with a real secret,
requires the reply's `hostname` to be `BASE_URL`'s host and its `action` to be `register`; Cloudflare's test
secrets skip those two checks, since they answer with placeholder values -- so a test secret with a
non-local `BASE_URL` triggers `accounts.W003` (shown by `manage.py check` and the container's
`migrate` step). Login, and "Sign up with Google", have no captcha. README's "Signup captcha" has
the Cloudflare setup.

**Email case** (audit #15): `User.email` is stored with `normalize_email` (domain lower-cased, local
part as typed) and its unique constraint is **case-sensitive**, so the database alone does not stop
`Alice@gmail.com` next to `alice@gmail.com`; only application checks do, and not everywhere:

- *Web forms.* The login, forgot-password, resend-confirmation and register forms share
  `forms.email.NormalizedEmailMixin.clean_email` (like the API's `EmailStr`), so a mixed-case
  *domain* finds the account on every surface. Login and the reset/resend lookups stay **exact on
  the local part, on purpose**: the local part is the stored spelling, legacy rows may differ only by
  case (so a case-folded lookup could hit the wrong one of two, or several), and a case-insensitive
  lookup on those paths would also make them behave differently from the API's.
- *Checks that ignore case entirely* (`email__iexact`): `create_account`,
  `handle_signup_for_existing_email`, `PUT /api/account` and the admin user forms
  (`forms/admin.py`: `UserAdminCreationForm` and `UserAdminChangeForm` refuse another account's
  address in any case and normalize the domain; an unchanged address isn't re-checked, so one of two
  legacy rows stays editable). A case-variant signup takes the existing-account path (see "Auth"),
  never a second row (Google linking matches `iexact` and refuses two rows as `AccountConflict`).
  Where legacy case-duplicates exist, that path picks the row spelled exactly like the signup
  address, else the oldest (`created_at`, `pk`), and locks down / mails the *stored* spelling.
- *Not covered:* `createsuperuser` and the Django shell still rely on the
  case-sensitive constraint alone (`inv users create` / `manage.py create_user` check `iexact`). **Open race:** two concurrent signups of a *new* address in
  different case both pass the `iexact` pre-check and both insert; only a database constraint
  closes it. `UniqueConstraint(Lower('email'))` is deliberately not added yet: prod data needs
  checking for existing duplicates first (`SELECT lower(email), count(*) FROM accounts_user GROUP BY
  1 HAVING count(*) > 1`), and they need resolving, since the migration would fail on them.
  **Index caveat:** Django compiles `email__iexact` on Postgres to `UPPER(email) = UPPER(%s)`, so an
  index only helps if it is on `Upper('email')` (or the lookups are switched to a `Lower`
  annotation to match a `Lower('email')` index); until then the `iexact` checks are a sequential
  scan over `accounts_user`. Check with `EXPLAIN` when the table is large enough to matter.

**No page or endpoint reveals whether an email address has an account** (issue #125; forgot-password
and resend-confirmation already worked this way). The register page gives the same answer for every
valid submission that passed the captcha and `SIGNUP_IP`: the same redirect to `accounts:created`
(whose copy is neutral: "Check your email", not "Account created"), whatever the address. A new
address gets an account and a confirmation email, as before. For an address that already has one,
`create_account` raises `EmailAlreadyRegistered` (also for an `IntegrityError` from a concurrent
signup) and the view -- outside its `except` block, so a logged traceback doesn't chain the address
-- calls `services.existing_account.handle_signup_for_existing_email(email, password)`, which
creates nothing, never stores or logs what the visitor typed, and never raises (a failure there is
logged with the account's id, never the address, so it can't turn into an error page only an
existing address produces):

- **Confirmed account:** queues the `send_account_exists_email` task ("someone tried to create an
  account with this address, you already have one": absolute `BASE_URL` links to sign-in and
  forgot-password, or only to sign-in with "Sign in with Google" for an account with a `google_sub`
  and no usable password). It carries nothing from the form, so the form can't make it say
  something of an outsider's choosing; the task skips if the account has moved to another address
  since. Nothing about the account changes.
- **Unconfirmed account: locked down, and the confirmation link is *not* resent** (review of
  #127). Whoever left it unconfirmed chose its password, and that may be someone other than the
  address's owner -- the "pre-hijack": register a victim's address with a password you know and
  wait; if the victim's own signup resent the link and they clicked it, the account would be
  confirmed with the attacker's password (and a later "Sign in with Google" would link it, exactly
  what the Google-linking rules above refuse). So `_lock_down_unconfirmed` (on *every* attempt, even
  when the email below is rate limited, since it is what closes the hole) makes the password
  unusable -- which also revokes its JWTs and sessions, being derived from the password hash -- and
  invalidates every pending confirmation link for the address (`invalidate_pending_for_email`);
  name and email are untouched. Then the `send_finish_setup_email` task mails the address "Finish
  setting up your ZipTrigo account" with a **set-password link** (the ordinary reset token,
  `PasswordResetService.reset_url_for`, valid `PASSWORD_RESET_TOKEN_TTL_HOURS`, made when the task
  runs). It has no `user.name` greeting and nothing from the form (on an unconfirmed row the name
  is the creator's; `render_finish_setup_email` doesn't even take the user), and is autoescaped like
  the other notices. An unconfirmed account that has a `google_sub` (only an email change can
  produce one: someone is using it), a staff/superuser one (`createsuperuser` leaves the email
  unconfirmed, and an admin's account was never a stranger's to pre-register) and an
  inactive/deleted one are left alone, no email.
  **Trade-off, accepted:** an owner who signed up legitimately but never confirmed, and whose
  address someone else then submits, finds their password dead until they follow that email (or
  use forgot-password, below); an account whose email was changed through `PUT /api/account` and
  not yet confirmed suffers the same if someone submits that address. The way back is always the
  same: forgot-password accepts an unconfirmed account, so an owner over the email budget, or whose
  link expired, requests a reset there.
- Both emails share one per-address budget: `SIGNUP_EXISTING_EMAIL` (1 per hour) and
  `SIGNUP_EXISTING_EMAIL_DAY` (3 per day), per lower-cased address across IPs. `_may_email`
  `peek`s both and counts both only when an email is going to be queued; over either, the email is
  skipped silently and the response is unchanged.
- **Inactive/deleted account:** nothing is sent.

**A password reset through an emailed link confirms the account's email** (review of #127; the
shared `PasswordResetService.reset_password`, used by the reset page and `POST
/api/auth/reset-password`, which both also invalidate any confirmation link still out for the
address): the link went to that address. That is how the "finish setting up" email completes, and
it makes forgot-password work end to end for an unconfirmed account. Because that only holds for the
address the link was *sent to*, the reset token carries it (`tokens.RESET_EMAIL_CLAIM`, set by
`PasswordResetToken.for_user`): a link for an address the account has since left is invalid (it used
to be able to reset the password too), a link without the claim (sent before it existed) still
resets the password but confirms nothing, and the confirming write is conditional on the address
still being the one on the link. **A link works once** (audit #7): it also carries the `pwd`
fingerprint of the password the account had when it was sent (`tokens.PASSWORD_CLAIM`, as login
tokens do; checked by `validate_token`, so the reset page's GET and POST and the API all refuse
it), so any password change -- this link, another link, the account page -- kills every link
issued before it; a link without `pwd` (emailed before this shipped, which also covers the
"without the address claim" case above in practice) is refused, like login tokens were. The check
is repeated inside `reset_password`'s transaction against the user row it locks
(`select_for_update`), because `validate_token` only reads: two requests with the same link can
both pass it, and the loser gets `InvalidResetTokenError` (the API answers 400, the page redirects
to the expired-link page) with nothing written. For an unconfirmed account the first lockdown
(`existing_account._lock_down_unconfirmed`) retires every reset link issued under the creator's
password; later signup attempts don't change the (already unusable) hash, so all the finish-setup
links emailed since stay valid until one of them is used (or expires). Claim-on-login (file transfer) needs
`email_confirmed`, so it becomes possible at the next login after such a reset, the same as after a
confirmation link.
Residual, not new: the confirmation email sent to the victim at the attacker's *first* signup (and
resend-confirmation) still confirms an account with its creator's password if the victim *clicks*
it; that is inherent to confirming by link and password signup, and is not closed here. A mail
scanner or link previewer no longer does it for them (audit #11): `GET /account/confirm-email/<token>/`
(`views.pages.confirm_email_page`) only renders a CSRF-protected "Confirm my email" button, without
reading the token, and only the **POST** from that button calls `confirm_token` (then redirects to
the success page, or -- post/redirect/get -- to `accounts:email-confirmation-expired`, which shows
the expired message and the resend form). The POST is rate limited per IP (`CONFIRM_EMAIL_IP`, 429
page); the GET is not. The URL is unchanged, so links already sent work; file transfer's anonymous
confirm link works the same way. `POST /api/auth/confirm-email` takes the token in a JSON body, which
no scanner sends. The button stops prefetchers and link previewers, which only fetch; it does not
stop every automated sandbox, since some mail-security products render the page and click buttons.
The email's copy ("open the link below and press Confirm my email") is neutral between signup and
an email change, as `send_confirmation_email` serves both.

**Timing is roughly equalised** (review of #127): the existing-address path hashes the submitted
password once and discards it (`make_password`, like `ModelBackend` does for an unknown user), the
new-account path hashes it in `create_user`, and both then queue exactly one email with
`enqueue_after_commit` -- a new account's confirmation is the `send_signup_confirmation_email` task
(`services.email_confirmation`, skipped if the address moved or was confirmed; a queue failure is
logged and the page's resend-confirmation is the recovery), not an inline send. Forgot-password
and resend-confirmation (web views and `/api/auth/...` alike) queue a task for **every** submitted
address, known or not -- `send_password_reset_email(email)` and `resend_confirmation_email(email)`,
which look the account up by that address when they run (nothing is sent for an unknown one, one
the account has since left, or an already confirmed one) -- so the request does the same work
either way. `PUT /api/account` (logged-in) still calls `send_confirmation_email` inline. What's
left is a database round trip or two, not the SES latency or a password hash. The confirmation email itself now renders from
an autoescaped template (`accounts/emails/email_confirmation.html`, as does the password-reset
one): `user.name` is free text, an attacker's on an account they created.
Not covered by this rule, on purpose: `PUT /api/account` still answers `400 Email already in use`
for an address that has an account, but only to a logged-in caller, and every attempted *change*
spends `ACCOUNT_EMAIL_CHANGE_USER` (5/hour per user) before that check, so an authenticated,
attributable and throttled caller can probe a handful of addresses an hour, which was judged
acceptable next to an anonymous page; hiding it would mean redesigning the email-change flow. And "Sign in with Google"
(see below) links an existing confirmed account or refuses with a specific message, which needs an
identity Google has verified, so it is no free oracle either; left as is.

Changing the email through `PUT /api/account` needs `current_password` (a stolen bearer token
alone would otherwise be the first step of a takeover: change the address, then forgot-password):
400 if it is missing or wrong -- a wrong guess is charged to `ACCOUNT_EMAIL_CHANGE_USER` like any
attempted change, and the password is checked before the "Email already in use" probe -- and 400
for an account with no usable password (Google-only: nothing to re-authenticate with; it can create
one via forgot-password). A name-only update needs none; `name` is capped at the model's 255
characters (422). It un-confirms the account and sends a new
confirmation email. If the address being left had been confirmed, it also gets a notice
(`services.email_change`, "your email address was changed from X to Y"). It's a notice only, with
no "do this if it wasn't you" step (a product decision): the old owner can't use forgot-password
(it goes to the new address) or a password login (it needs a confirmed email), and the project has
no support address.

**Change password** is a session form view on the account page (`POST /account/password/`,
`views/password.py`, `forms.ChangePasswordForm`; web only, no `/api/` endpoint). It needs the
current password and refuses an unchanged one; the new one goes through `PasswordValidator` *and*
Django's `AUTH_PASSWORD_VALIDATORS` (too common, all digits, too similar to the email or the
name: `user_attributes` is `('name', 'email')`, since `User` has no username, first or last name --
signup and reset still apply only `PasswordValidator`, which also refuses a password over
`MAX_PASSWORD_LENGTH` (128) characters on every surface that uses it: signup, reset, change
password, the API's reset and `inv users create`). `services.password_change.change_password`
saves it and, on commit, queues the `send_password_changed_email` task ("your password was
changed", with a link to `accounts:forgot-password` in case it wasn't the owner -- sent only to a
*confirmed* address, like the feedback receipt). The view calls `update_session_auth_hash`, so this
session stays signed in while the user's other sessions are signed out, and every JWT issued
before the change stops working (see the `pwd` claim above). **Every** attempt counts against
`CHANGE_PASSWORD_USER` (per user, `hit_user` before the current password is checked): a
"`peek`, then record failures" counter like login's `LOGIN_ACCOUNT` lets a burst of parallel
requests through before the first failure is recorded, and only the session's own user can spend
this budget, so there's no lockout of someone else to avoid. A "Sign in with Google" account with
no usable password doesn't get the form (and a POST just redirects, `hx_redirect`).

**Theme** (issue #166) is chosen under "Appearance" on the account page (system / light / dark;
the header has no toggle) and stored on the account, `User.theme` (default `system`, with a
`db_default` too: the #102 lesson), so it follows the user across devices instead of living in
`localStorage` (the old key is simply ignored). It is a session form view like the two above
(`POST /account/theme/`, `views/theme.py`, `forms.ThemeForm`, `services.theme.set_theme`; web only,
no `/api/` endpoint, no rate limit: one column write per call; `save(update_fields=['theme',
'updated_at'])`, like the Google/Microsoft linking saves). The three radios submit on `change` (htmx,
`hx-sync="this:queue last"` so quick clicks save in order; a `<noscript>` Save button covers no JS);
success answers 200 with the re-rendered partial but `HX-Reswap: none` (swapping the radios would
drop the keyboard focus from the one the user is on) and `HX-Trigger: {"themeChanged": {"theme":
...}}`, which a listener in `core/base.html` applies to the page at once, **with no reload** (the
Tailwind Play CDN generates the `dark:` variants whatever the class, so toggling `dark` is enough);
without htmx it is a redirect, and a bad value is a 422 with `partials/theme_form.html` swapped over
the form, saving nothing. `views.pages.account_page_context` builds the account page's context for
the profile, password and theme views. `core/base.html` renders it for a signed-in user (`core`
can't import `accounts`, but the template just reads `user.theme`): `<html data-theme="...">` plus
`class="dark"` for "dark", server-side, so there is no flash; the early boot script in `<head>` has
one `apply` that reads `data-theme` each time (`dark` for "dark", none for "light",
`prefers-color-scheme` for "system"), so its live follow of the OS setting only matters while the
theme is `system`, and the `themeChanged` listener sets `data-theme` and calls it. `User.theme` is
read-only in the user admin ("Personal info"). A visitor without a session is rendered as `system`. The admin's own toggle (`core/js/admin_theme_toggle.js`) is separate.

**Color scheme** is chosen in the same form, under the theme: one of the eight schemes of
`apps.core.color_schemes` (Sage, the default, Honey, Ember, Sky, Midnight, Lagoon, Plum, Graphite),
stored in `User.color_scheme` (`default` and `db_default` `sage`, migration `0010`) and independent
of light and dark. `ThemeForm.color_scheme` is optional (a post with only `theme` keeps the saved
scheme; an unknown one is the 422), `services.theme.set_color_scheme` saves it, and the
`themeChanged` event also carries `scheme` (`id`, `theme_color`, `logos` by size), which the
listener in `core/base.html` applies with no reload. The scheme tiles are radios
(`partials/color_scheme_option.html`) whose swatches are inline styles. A saved value that is no longer a scheme renders as Sage and
the picker checks Sage. **High contrast** is a checkbox styled like the theme options, after
`Dark` in the same form: `User.high_contrast` (boolean, `default` and `db_default` false,
migration `0011`), `services.theme.set_high_contrast`. An unticked checkbox posts nothing, so the
form also posts a hidden `contrast_posted`; without it (a post with only `theme`) the setting is
left alone. The `themeChanged` event carries `high_contrast` and the listener sets or removes
`<html data-contrast="high">`. It combines with every theme and scheme. Tests:
`apps/accounts/tests/test_high_contrast.py`, AI case ACC-50. Read-only in the user admin. Web only, like the theme. See "Templates and static files" > "Colour schemes". Tests:
`apps/accounts/tests/test_color_scheme.py`, `apps/core/tests/test_color_schemes.py`, AI case ACC-49.

**Apps** (issue #246) are chosen under "Apps" on the account page (after Appearance): one tile per
registered product (checkbox, icon and name only, plus a drag handle; one column), stored on the account as two
`JSONField`s, `User.app_order` (every product label in the user's order, switched-off apps keep their
place) and `User.hidden_apps` (the labels switched off), both `default=list` and `db_default=[]` (the
#102 lesson; migration `0007`). A switched-off app leaves the header menu and the home page cards and
nothing else: its pages, emails, notifications, public links (`/go/`, `/s/`, `/t/`, `/n/`, `/w/`, `/q/`, `/w9s/`, `/w9r/`) and jobs keep
working and a direct link opens it. `core` can't import `accounts`, so
`apps.core.products.products_for(user)` reads the two attributes off the user with `getattr` (the way
`base.html` reads `user.theme`): every registered product as `(product, visible)` in the user's order,
unknown or repeated labels skipped, a product missing from `app_order` (added after the user saved)
appended in registry order and visible (visible unless it is in `hidden_apps`); an anonymous visitor, or an object without the attributes,
gets everything in registry order. `visible_products(user)` is the shown ones, and the `products`
context processor returns only those, so `base.html` and `home.html` need no other logic. The header's
links are `core/partials/product_nav.html` (`id="product-nav"`, `display: contents`), which the save
swaps out of band; the home page shows an empty state linking to `/account/#apps` when a signed-in
user has every app off. It is a session form view like the theme (`POST /account/apps/`,
`views/apps.py`, `forms.AppsForm`, `services.apps.set_app_preferences`; web only, no `/api/`
endpoint, no rate limit: one row write): the form posts `order` (a hidden input per tile, in DOM
order) and `enabled` (the ticked checkboxes), both checked against the registry; an unlisted
registered product is not hidden by being missing (a page rendered before an app was added): that
rule lives in `set_app_preferences(user, order, enabled)`, which derives `hidden` itself, so any later
caller shares it; the stored order always lists every product. Every change submits (htmx `change`, `hx-sync="this:queue
last"`); success is 200 with `HX-Reswap: none` (keeps the keyboard focus) and the nav out of band,
without htmx a redirect, an unknown label a 422 with the partial. A save that fails (a 5xx or no
answer, which htmx doesn't swap) shows a `role="alert"` "Couldn't save your apps. Try again." and
re-fetches the stored form (`GET /account/apps/form/`, `accounts:apps-form`, `?failed=1` keeps the line). `static/accounts/js/apps_order.js`
wires core's shared `initSortableList` (see "Templates and static files") onto the grid: SortableJS by
the `.drag-handle` and the arrow keys on a focused handle (up earlier, down later; one column, so no
`horizontalKeys`; focus stays, the `[data-apps-live]` polite region also says "already first/last" at
the ends, one save per burst of presses), saving by an htmx `change` on the form; the handles are `hidden`
until it runs, and a `<noscript>` Save button covers no JS (ordering needs JS). `app_order` and
`hidden_apps` are read-only in the user admin ("Personal info"). Tests:
`apps/accounts/tests/unit/test_app_preferences.py`, the products tests in
`apps/core/tests/test_products.py`, Playwright `tests_e2e/test_app_preferences.py`, AI case ACC-45.

**App actions** (issue #315 follow-up) are the account page's per-app area under the apps list, before "Notifications on
this device": things done now and then with an app's data. It is a registry like the Costs page's: a product gives its
`ProductApp` an `actions` provider (`apps.core.app_actions`: `ActionsProvider = Callable[[request], AppActions | None]`,
called with the account page's request, an `AppActions(template, context, scripts)`; `None` = nothing to show;
`scripts` are static paths the tag writes once each, as classic scripts before the blocks, so a block can bring an
Alpine component; a block's query fields on the account page take a prefix of its app, like Receipts' `receipts_`), and `{% load app_actions %}{% app_actions %}`
(`apps/core/templatetags/app_actions.py`, included by `accounts/account.html` inside `<section id="apps">`) walks
`products_for(user)` (every product, **switched-off ones included**, in the user's order), renders each product's template
with the request inside a block with its icon and name (`core/partials/app_actions.html`, subheading "App actions"), and
renders nothing when no product has actions. A provider that raises is logged (`logger.exception`) and its block says
"Not available right now."; the page stays up. A provider must not create the product's account. **A new action registers
a provider (or extends the product's template); nothing is added to the account page.** Receipts (its
Download files and Export CSV, see "Receipts" > "Exports"), To-do (Download files and Export XLSX, issue #326, see
"To-do" > "Exports") and W-9 Tracker (Download files and Export CSV, issue #360 phase 5c, see "W-9 Tracker" > "Exports")
use it: each block prefixes its query fields with its app (`receipts_`, `todo_`, `w9_`), keeps its own
`<app>-export-*` ids and its own dialog host (`#export-modal`, `#todo-export-modal`, `#w9-export-modal`), and all list
`core/js/fragment_modal.js` (the `fragmentModal` dialog component), which is written once. The blocks share the
date ranges (`apps.core.date_ranges`). Tests: `apps/core/tests/test_app_actions.py`, the Receipts, To-do and W-9 view
tests, AI case ACC-55.

**Time zone** (issue #177) is a property of the account, for "today", due dates with a time and
reminders in the user's local time (the To-do app, #161). `User.timezone` is an IANA name or `''` for
"not set yet", treated as UTC everywhere (`CharField(max_length=64, blank=True, default='',
db_default='')`: the #102 lesson again). A non-empty value must be in `zoneinfo.available_timezones()`
(`validators.is_valid_timezone`, cached); the field's validator (`validators.validate_timezone`, so
a `ModelForm` without the field is unaffected by a stale value), the profile and admin forms, the
detection endpoint and the API schema all refuse anything else with `Unknown time zone.`. The
`tzdata` package is a dependency on every platform (it used to come only on Windows), so that set,
legacy names such as `US/Pacific` included, doesn't depend on the host: Debian since trixie (the
`python:3.14-slim` image) and Ubuntu ship those names in a separate `tzdata-legacy` package, and
the CI runner's move to Ubuntu 26.04 made them unknown there.
`services.timezones` is the one place to compute with it: `user_tz(user)` (a `ZoneInfo`, UTC for an
empty or stale name, which logs a warning once per process per value and never raises),
`user_today(user)`, `local_datetime(user, date, time | None)` (the instant in UTC; a skipped local
time lands forward by the gap, a repeated one is its first occurrence, `fold=0`), `timezone_choices()`
(UTC first, then the canonical `Area/City` names of the tz database's `zone.tab` -- read from the
system tz directories, else the `tzdata` package -- so without `Etc/`, `US/`, `posix/`, bare
aliases such as `GMT` or `Japan`, the `Canada/`-style links and the old `Area/City` aliases such
as `Asia/Calcutta`; if no `zone.tab` can be read it falls back to the prefix filter alone) and `set_timezone(user, name, *, only_if_unset=False)`,
which compares with the row under a lock, saves with `update_fields`, returns whether it changed
and, **on commit and only on a change**, sends `signals.timezone_changed` (`sender=User`, `user`,
`old`, `new`; `send_robust`, a failing receiver is logged). A product connects to it from its own
`AppConfig.ready()` (the To-do reminders recompute their instants); `accounts` never imports one.
`TimezoneMiddleware` (`apps/accounts/middleware.py`, right after `AuthenticationMiddleware`)
activates the signed-in user's zone and deactivates it again after the response (a streamed body
is read after that, in UTC), which is why every product's `|date`/`localtime()` output follows the
user; see "Templates and static files" for how it relates to the browser-side helpers. It never
touches `request.user` (a session and a user query) for a path starting with one of
`settings.TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` = `('/go/', '/s/', '/t/', '/n/', '/w/', '/q/', '/w9s/', '/w9r/', '/static/', '/api/', ...)`: the
public redirects, download page and shared notes, static files and the JWT API, none of which has a session
zone, so they render in `TIME_ZONE` (UTC) even for a signed-in owner (a visitor's browser-side
`{% local_time %}` is unaffected). A new hot public prefix goes in that setting. **Behaviour change
for existing users once they have a zone:** everything that asks Django for "now" or "today" while
a request is active follows the saved zone, notably file transfer's end-of-day expiry picker (a
bare date means the end of *that* day in the user's zone) and Receipts' date-range presets ("This
month", "Last 30 days" ending today); with no zone they stay UTC, as before. Expect a "my expiry
is off by a few hours" report to mean the saved zone differs from where the user is. Ways to set it:

- *Account page:* the profile form (`ProfileForm`, model field `name` plus a hand-validated
  `timezone`, a select with `UTC` first; a user with no zone gets a leading "Not set (UTC)" option
  so saving the name alone doesn't set one, a valid zone outside the usual list that the account
  already has is added to it, and a saved name that is no longer in the tz database is still
  offered, labelled "<name> (no longer recognised)"). The zone is not a model-form field: `save()`
  writes only `name` and `updated_at` (`update_fields`) and the zone only through `set_timezone`
  (so the signal fires, and a zone changed since the request loaded the user is never reverted by
  a snapshot of the row; `PUT /api/account` does the same). The form posts a hidden
  `timezone_rendered`, the zone it was built against (for a 422 re-render, the stored one, not the
  typed one): a posted `timezone` equal to it means "untouched" and never writes, and is not even
  validated, so detection saving a zone while the page still showed "Not set", or an untouched
  stale zone, survives saving the name. A post without `timezone`, or without `timezone_rendered`
  (an older client), still works: the former keeps the zone, the latter compares with the database.
  Under the select, `accounts/js/timezone.js` shows "Detected from your browser: ..." with a "Use
  it" button when the browser's zone differs from the selected one and is one of the options, and,
  when detection saves the zone while the select shows "Not set", selects it there.
- *Detection:* the same script (loaded deferred by `core/base.html` for signed-in users only, with
  the endpoint in its `data-url`; `<html data-user-timezone>` carries the saved zone; the profile save keeps it current with a
  `profileSaved` `HX-Trigger`) posts the
  browser's zone, form-encoded with the CSRF token, to `POST /account/timezone/` (`accounts:timezone`)
  once per browser session (`sessionStorage` `tzSent`), only while the account has no zone. The view
  writes with `set_timezone(..., only_if_unset=True)`, so a zone saved meanwhile is never overridden
  (only the account page changes a saved one); it answers 204, 400 `{"detail": "Unknown time
  zone."}`, or the JSON 429 of `ACCOUNT_TIMEZONE_USER` (10/hour per user, charged on every call).
- *API:* `PUT /api/account` takes an optional `timezone` (`""` clears it; an unknown name is a 422
  from the schema validator; no password needed, it isn't security-relevant) applied through
  `set_timezone`, and returns it in `user`; `GET /api/account` returns `{id, name, email, timezone}`.
- *Admin:* a plain editable field in "Personal info" (not a list filter); `UserAdmin.save_model`
  writes a changed zone through `set_timezone` so the signal fires for staff edits too.

Tests: `apps/accounts/tests/unit/test_timezone.py` and the Playwright `tests_e2e/test_timezone.py`
(detection on the page after sign-in, the "Use it" hint, a saved zone surviving a new session).

**Date and time format** (issue #245) is the other half of "when": how the site *writes* a date and a
time. `User.date_format` (`mdy` = `mm/dd/yyyy`, the default, or `dmy` = `dd/mm/yyyy`) and
`User.time_format` (`12h`, the default, or `24h`) are `CharField(max_length=8, choices, default,
db_default)` (the #102 lesson; migration `accounts.0008_user_date_time_format`). They are chosen under
**Appearance** on the account page, next to the theme, and apply to the whole site for a signed-in user:
every date is numeric (`11/05/2026`, `05/11/2026`), zero-padded, and a time is `9:05 PM` or `21:05`
(midnight `12:00 AM`, noon `12:00 PM`); a date with a time is `11/05/2026, 9:05 PM`. **Existing users
get `mdy` + `12h` on deploy**, a visible change from the 24-hour times the site used to show. The form
is a session view in Theme's shape (`POST /account/formats/`, `accounts:formats`,
`views/display_formats.py`, `forms.DisplayFormatsForm`, `services.display_formats.set_display_formats`,
`partials/display_formats_form.html`): two themed dropdowns (`core/components/select.html`, see "Templates and static files"; options from `templatetags/display_formats.py`) that save on `change` (`hx-sync="this:queue last"`, a
`<noscript>` Save button and a native select), htmx success is 200 with `HX-Reswap: none` (the dropdown keeps its focus;
other pages show the new format when they next load, the form says so), without htmx a redirect to the
account page; both fields are optional, a post with only one changes only that one, an unknown value or
an empty post is a 422 (the partial for htmx, the whole page otherwise); no rate limit (one column
write, like Theme). `set_display_formats(user, *, date_format=None, time_format=None)` writes only
the columns that changed (plus `updated_at`) and returns whether anything did; a value outside the
choices is a `ValueError`. `GET /api/account` returns both and `PUT /api/account` accepts either or both
(an unknown value is a schema 422, no password needed); both are read-only in the user admin's "Personal
info". The JWT API's dates stay ISO values and **its text fields are always the public wording**
(`Nov 5, 2026`), whatever these settings say. The formatting itself is `core`'s (`apps.core.datetime_format`, see "Templates and static files" >
"Date and time wording"). Tests: `apps/accounts/tests/unit/test_display_formats.py` and the Playwright
`tests_e2e/test_date_time_formats.py`.

Tasks queued from inside a transaction go through `apps.core.services.queue.enqueue_after_commit`
(on commit; a failure to enqueue is logged and swallowed, since the domain write is already
committed and raising would only turn it into an error page). `accounts`, `feedback` and
`receipts` use it.

**Sign in with Google** (issue #91) is a third way in to the *web UI*, and it is a session login
like the password form, not a JWT one: `GET /auth/google/login` and `GET /auth/google/callback`
(`apps/accounts/views/google.py`, URLs in `google_urls.py` under their own `google_auth:` namespace
since Django can't serve two URLconfs under `accounts:`; exact paths, no trailing slash -- the
callback is a registered redirect URI at Google) run an OpenID Connect authorization code flow with
Authlib's Django client, and the callback ends in the same `django.contrib.auth.login()` the
password form uses, so `user_logged_in` fires (claim-on-login, `last_login`) and a same-site `next`
captured at `/auth/google/login` (kept in the session, validated by the shared
`views.redirects.redirect_target`, which the password login uses too) is honoured. Authlib owns
`state`/`nonce`; no token or code is ever logged.
`apps.accounts.services.google_oauth` holds the lazily built, cached client and `resolve_user`:
require Google's `email_verified` (else a 403 page), match `User.google_sub` first (nullable,
unique), then link an existing account by case-insensitive email (storing the `sub`), else create
one (confirmed email, unusable password, no confirmation email). **Signing in by `sub` does not
require `email_confirmed`**, deliberately unlike the password login: the Google identity is the
proof, so a linked user whose address was later changed (and so un-confirmed) through
`PUT /api/account` can still sign in with Google. **Linking rules (anti-takeover):** an existing
account is linked by email only if (a) its `email_confirmed` is true -- an unconfirmed account is
*never* linked (`UnconfirmedAccountConflict`, "confirm it or reset your password, then try
again"), because its holder never proved the address and may hold a password or JWTs that outlive
an email change, which would otherwise survive the link; and (b) Google is authoritative for the
address: a `gmail.com`/`googlemail.com` domain (case-insensitive) or a non-empty `hd` claim
(Google Workspace) -- otherwise `LinkNotAllowed` ("sign in with your email and password
instead"), since `email_verified` is only "verified at some point" for a domain Google doesn't
host. Creating a *new* account from any verified email stays allowed. Linking changes nothing but
`google_sub` (no confirmation, no password change), so it needs no
`invalidate_pending_for_email`. An account already linked to a different
`sub`, or two accounts matching the email, are refused rather than guessed at; inactive users
(`status`/`is_active`) are refused like the password login ("User not active"). Every failure
(denied consent, bad state, failed exchange, unexpected error) logs and redirects to the login page
with a `messages` banner. The feature is on only when `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and
`GOOGLE_REDIRECT_URI` are all set (`google_oauth.is_configured()`, passed to the login/register
templates as `google_enabled`); unset, the button is hidden and both routes redirect with a message,
and `apps.accounts.checks` warns (`accounts.W001`) about a *partial* configuration. The callback is
rate limited per IP (`GOOGLE_LOGIN_IP`). `resolve_user(identity, *, create=True)` is shared with the native endpoint below.
The linking refusals ("an account with this email already exists ...") do say that an address has
an account, which the no-enumeration rule above (issue #125) otherwise forbids; that was left on
purpose: they appear only after Google has verified the caller controls that very address, so
nobody learns anything about an address they don't hold.

**Native Google sign-in for the Android app** (issue #251) is `POST /api/auth/google` (`auth=None`, body
`{"id_token": "..."}`; `routers/auth.py`), which trades a **Google ID token** the app got on the device
(Credential Manager, with `serverClientId` = the web client id) for the same `TokenResponse` as `POST
/api/auth/login` (`_issue_tokens`: `refresh_tokens.issue(user)` + `CustomAccessToken.for_user(user)`, so
the refresh token starts a rotation family). It is not the web flow (no redirect, state or nonce) and it
**does not fire `user_logged_in`**, so claim-on-login stays a web thing. `services.google_id_token`
verifies the token with `joserfc` (Authlib's JOSE library, now an explicit dependency): RS256 only,
signature against Google's key set, `exp` (60 s leeway; a future `iat`/`nbf` is refused too), `iss` in
`accounts.google.com` / `https://accounts.google.com`, `sub` present and `aud` (string or list)
containing one of `allowed_audiences()`: `GOOGLE_CLIENT_ID` **plus** `GOOGLE_ANDROID_AUDIENCES`
(extra audiences, comma-separated, default empty; added to the web client id, never replacing it).
A Credential Manager token has `aud` = the web client id (`serverClientId`) and `azp` = the Android
client id, so the new optional `GOOGLE_ANDROID_CLIENT_IDS` (comma-separated, default empty) pins
`azp`: when set, the token's `azp` must be one of them (none, or another, is the 400 invalid-token
answer), so only the app, not an ID token issued to the website itself, can present a token.
**Set it in production.** Without it any ID token for the web client is accepted for its ~1 h life:
safe today because the web flow keeps its ID tokens server-side, but adding Google One Tap or the GIS
button to the site would expose them to page scripts (XSS, an extension) that could turn one into a
30-day refresh-token family, so set `GOOGLE_ANDROID_CLIENT_IDS` before that. No `nonce` binding: a
possible follow-up. **On while at least one audience resolves** (the web flow's `is_configured()`
needs all three web settings; this needs neither the secret nor the redirect URI); otherwise 404;
`manage.py check` warns `accounts.W006` when `GOOGLE_ANDROID_CLIENT_IDS` is set but no audience
resolves. The key set
(`https://www.googleapis.com/oauth2/v3/certs`) is cached in the process for an hour, fetched with a 5 s
timeout by the patchable `fetch_keys` (outside the lock: the attempt slot is claimed under it, the
result swapped in under it); an unknown `kid` (or none) triggers a refetch, and every fetch attempt
(failed ones too) is spaced 60 s apart, so forged `kid`s or a Google outage cost one request a minute.
If the keys cannot be fetched and none are cached: 503; an expired cached set is still used as a
fallback. The user is resolved by `google_oauth.resolve_user(identity, create=False)`: all the web's
rules (`email_verified`, `google_sub` first, linking only a confirmed account with Google
authoritative for the address, the same refusals), but **an identity matching no account is
`NoAccount`, never a new account** (accounts are created in the browser, #117). The token and its
claims are never logged. Rate limit `GOOGLE_TOKEN_IP` (30 per 5 min per IP), charged before the token
is verified (not while the endpoint is off). Status codes: **400** `{"detail": "Invalid or expired Google token."}` for any token that
is malformed, badly signed, expired, for another audience/issuer, or lacks `sub`/`email`; **403** with
`detail` the web's wording for `email_verified` false (`Google hasn't verified the email address of
this Google account, ...`), an unconfirmed account (`An account with this email already exists but
hasn't been confirmed yet. ...`), a non-authoritative domain (`An account with this email already
exists. Sign in with your email and password instead.`), a different linked identity (`We couldn't sign
you in with this Google account because ...`), `User not active`, and no account (`No ZipTrigo account
uses this Google account. Create one at app.ziptrigo.com first.`); **409** `We couldn't sign you in
with Google. Please try again.` (a concurrent sign-in won a unique-constraint race, `SignInRaceLost`:
retry); **404** `Google sign-in is not available.` while off; **422** ninja's own, for a missing
`id_token` or one over 8,192 characters; **429** over the limit; **503** `Google sign-in is not
available right now.` with `Retry-After: 60`. The status map is explicit (`_google_status` in the
router). Tests:
`apps/accounts/tests/api/test_google_token_api.py` (real signed JWTs, only `fetch_keys` patched), AI
case ACC-48.

**Sign in with Microsoft** (issue #156) is a fourth way in to the *web UI* and mirrors Google's in
structure: a session login ending in `django.contrib.auth.login()` (so `user_logged_in` fires), an
Authlib OpenID Connect authorization code flow against the Microsoft identity platform (Entra ID),
`GET /auth/microsoft/login` and `GET /auth/microsoft/callback` (`apps/accounts/views/microsoft.py`,
`microsoft_urls.py`, namespace `microsoft_auth:`, exact paths with no trailing slash since the
callback is a registered redirect URI), a same-site `next` kept in the session, every failure a
logged redirect to the login page with a `messages` banner, rate limited per IP
(`MICROSOFT_LOGIN_IP`). The login always sends `prompt=select_account`. On only when
`MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET` and `MICROSOFT_REDIRECT_URI` are all set
(`microsoft_oauth.is_configured()`, `microsoft_enabled` in the login/register context; unset, the
button is hidden and both routes redirect with a message; `accounts.W004` warns about a *partial*
configuration). `MICROSOFT_TENANT` (default `common`) is the sign-in authority: `common`,
`consumers`, `organizations` or one tenant id; it must agree with the app registration's supported
account types. The client is built with `client_secret_post` token auth. Setup (Entra app
registration, redirect URIs, secret, optional claims) is in README's "Sign in with Microsoft".

What is *different* from Google, and why: a Microsoft ID token has no `email_verified` claim, and
in a work/school (Entra) tenant `email` is whatever a tenant admin set, so an attacker with their
own tenant can put a victim's address on a user and sign in with it ("nOAuth"). Microsoft's own
guidance is to identify users by `sub` or `oid` and never by email. So
`services.microsoft_oauth`:

- **Matches `User.microsoft_id` first** (nullable, unique): `<tid>:<oid>`, lower-cased
  (`MicrosoftIdentity.account_id`), the ID token's tenant and object id. Not `sub`: that is unique
  per user *and per app registration*, so recreating a registration (a new client id) would give
  every linked user a new one, and the email path would then refuse them as "linked to a
  different" identity, whereas `oid` (requested with the `profile` scope we ask for) is the same
  for every app. The tenant is part of the key because an `oid` is only unique within its tenant
  (a guest has a different one in each). A token without `oid` or `tid` is refused
  (`InvalidClaims`). This needs **neither an email nor `email_confirmed`**: a linked user keeps
  signing in even if the token carries no email, the tenant stops vouching for it, or the address
  was changed through `PUT /api/account`.
- **Creating an account and linking one by email both need an address Microsoft vouches for**
  (`_vouches_for_email`; stricter than Google, where any verified address may create). A *personal*
  account (`tid` = `9188040d-6c67-4c5b-b112-36a304b66dad`) counts only for a mailbox Microsoft
  hosts, from the explicit table `MICROSOFT_MAIL_DOMAINS` (`outlook.com`, `hotmail.com`,
  `live.com`, `msn.com`, `windowslive.com` and their country variants; deliberately a list, not a
  pattern over country suffixes, which would also match domains Microsoft doesn't run -- one
  missing from it **fails closed**: such a user is told to use their password or Google, so add
  it), because a personal account can carry a third-party address verified once, at signup, that
  may since have changed hands. A *work/school* account counts only with the `xms_edov` claim true
  ("email domain owner verified"), an **optional ID-token claim that has to be added to the app
  registration** (Token configuration); without it the email is just text. The `email` claim must
  be a well-formed address (`validate_email`; `live.com`, or one with whitespace, is treated as no
  email at all). `identity_from_claims` falls back to `preferred_username` (a personal account's
  sign-in name, which Microsoft assigns: no tenant admin can set it) **only for the personal
  tenant and only when `email` is absent**, and it then still has to pass the mail-domain rule;
  for a work/school account `preferred_username` and `upn` are never used. A token with no email
  can only sign in a linked user (`NoEmail` otherwise); an unvouched one is `UnverifiedEmail`;
  both write nothing.
  Why creating needs it too: the new account is confirmed and has no password, so an unproven
  address would be a pre-hijack of whoever owns it (the attacker's identity would stay linked after
  the owner reset the password).
- **Linking** then follows Google's rules: only an account whose `email_confirmed` is true
  (`UnconfirmedAccountConflict` otherwise, nothing written), changing nothing but `microsoft_id`;
  an account linked to a *different* Microsoft identity, or two accounts matching the email, are refused
  (`AccountConflict`); inactive users are refused before anything is written. An unconfirmed
  account with a `microsoft_id` is left alone by the signup-for-an-existing-address path, like a
  Google one, and a password-less Microsoft account is told to "Sign in with Microsoft".
- **The issuer is checked by us, not Authlib.** The `common`/`organizations`/`consumers`
  discovery documents name a *templated* issuer (`https://login.microsoftonline.com/{tenantid}/v2.0`)
  that no token carries, so Authlib's own `iss` check would reject every sign-in. The callback
  passes `claims_options=CLAIMS_OPTIONS` (`iss` essential, no values) -- Authlib still validates
  the signature, audience (the client id), expiry and nonce -- and `identity_from_claims` requires
  `iss == https://login.microsoftonline.com/<tid>/v2.0` for the token's own `tid`.
  `tests/test_microsoft_auth.py` signs a real JWT and runs Authlib's validation for this.
- The login and register pages render one "or" divider and the enabled buttons through
  `partials/social_buttons.html` (`google_button.html` and `microsoft_button.html` are the buttons
  alone, each taking `verb`).

**Sign in by emailed code or link** (issue #295) is a fifth way in to the *web UI*, for any account whatever
its password (Google/Microsoft-only accounts included). `/account/login/code/` (`accounts:login-code`, linked as
"Email me a sign-in code" from the login page, which forwards `next`) takes an address and always answers with a
redirect to `/account/login/code/verify/` (`login-code-verify`: address, prefilled from the session, plus the code);
the emailed link is `/account/login/link/<token>/` (`login-link`). Both end in `django.contrib.auth.login()` with
`google_oauth.LOGIN_BACKEND` (`EmailBackend`), so `user_logged_in` fires, a same-site `next` is honoured
(`redirects.redirect_target`; carried through the pages and into the emailed link only as a same-site *path*,
`notifications.is_safe_url`) and the terms gate applies as for any session. Web only: no JWT endpoint (a follow-up if
the Android app wants one). Code: `services/login_otp.py` (its docstring is the long version), `views/login_code.py`,
`forms/login_code.py`, templates `accounts/login_code*.html`, `login_link.html`, `emails/login_code.html`.

- **Built on `core.services.email_verification`**, purpose `accounts.login_otp`, so an email-confirmation token or code
  cannot sign anyone in and a sign-in token cannot confirm an email (a test per direction). One row holds both the
  code and the link: using either burns the other. `start(..., validity=timedelta(minutes=
  settings.LOGIN_OTP_VALIDITY_MINUTES))`, default **10 minutes** (env `LOGIN_OTP_VALIDITY_MINUTES`); the code length
  is the shared `CoreSettings` one. Two small additions to core: `confirm_latest_by_code(email, code, purpose)` checks a
  code against the *newest* row for the address (the request queued the send, so it never learned a row id; a newer code
  replaces older ones, everything else is `confirm_by_code`'s: single use, `max_attempts` wrong codes burn the row,
  expiry) and `confirm_by_token(..., single_use=True)` drops the token path's "works again within its window"
  idempotence (a login link must not be reusable).
- **Who gets a code: an active account (`is_active` and `status == ACTIVE`) with a *confirmed* email**
  (`login_otp.can_sign_in_with_code`); staff and superusers like anyone (the admin login is separate). **An unconfirmed
  account gets nothing**, even a legitimate one: whoever created it chose its password and may not own the address (the
  "pre-hijack" under "no page reveals whether an address has an account"), so emailing the real owner a way into it
  would put them in an account the attacker can also enter. Their way in is the "finish setting up" email or
  forgot-password. Eligibility is checked again after the code or link is verified (the row is consumed either way).
- **No enumeration.** `request_code` queues `send_login_code_email(email, next)` for **every** valid submission
  (`enqueue_after_commit`, like forgot-password); the task looks the account up and returns without sending for an
  unknown, inactive, deleted or unconfirmed one, and swallows the shared resend cooldown (60 s), the per-address daily cap
  (`EMAIL_VERIFICATION_START_EMAIL`) and a failed send. The request's answer, the code page and every failure
  (`INVALID_CODE_MESSAGE`: no account, no code started, wrong, expired, burned, replaced, used, no longer eligible) are
  the same for every address, and the limits below count every address alike, so even a 429 says nothing. The address
  typed is kept in the visitor's own session (`login_otp_email`) only to prefill the code page.
- **The link** opens a page whose only content is a CSRF-protected "Sign in" button; only the POST consumes the token
  (`confirm_email_page`'s pattern, a scanner's GET does nothing and consumes nothing). **The GET does look the row up
  read-only** (`core.email_verification.peek_by_token`: no write, no attempt counted, `None` for an unknown, used,
  superseded or expired token) and shows the **masked** target address (`apps.core.services.mask.mask_email`:
  `j•••@gmail.com`) next to the button, so a person sees which account it signs them into; a dead link shows the generic
  invalid message and a "Request a new code" button with no sign-in button. **Decision (login CSRF):** an attacker's
  valid link would otherwise silently switch a victim's browser to the attacker's account, so when the visitor is signed
  in as a *different* user the page adds "You're signed in as X; continuing signs you in as j•••@... instead.", and the
  code page tells a signed-in visitor that a code switches this browser to the code's account. A bad, expired, replaced
  or used link on the POST is reported by redirecting (PRG) to the request page with a message. **The token is in the
  URL**, so it appears in access logs (gunicorn, nginx, `django.request` on a 500) like `/n/<code>`; it is consumed by
  the POST and valid `LOGIN_OTP_VALIDITY_MINUTES` only. **Which account:** the user signed in is the one whose address
  the verification row stores, never the address typed with a code (two legacy case-variant accounts can't cross).
- **Rate limits** (`RATELIMIT_RULES`, commented there): `LOGIN_OTP_REQUEST_IP` (10/h), `LOGIN_OTP_REQUEST_EMAIL_IP` (5/h per
  address and IP) and `LOGIN_OTP_REQUEST_EMAIL` (10/h per address, any IP), all counted per valid submission; checking a code
  has the `login_throttle` shape: `LOGIN_OTP_VERIFY_IP` (20/5 min) and the strict `LOGIN_OTP_VERIFY_EMAIL_IP` (10/5 min)
  on every attempt, and the looser `LOGIN_OTP_VERIFY_EMAIL` (30/15 min, any IP) peeked first and counting failures
  only, plus the row's own attempt limit and the daily **`LOGIN_OTP_VERIFY_EMAIL_DAY`** (50 failures/day per address across
  IPs, failures only, peeked before checking; arithmetic in the `RATELIMIT_RULES` comment: the other limits still allow
  ~1,200 guesses a day against one address, ~0.12% of a 6-digit space, forever; 50 a day is ~0.005%). The link's POST is charged `LOGIN_OTP_VERIFY_IP` only (its token is 43
  random characters); the GET is not. A refused form (bad address, non-digit code) spends nothing.
- **Pending codes are retired by security changes:** a password change (`change_password`), a password reset
  (`PasswordResetService.reset_password`) and an email change (`PUT /api/account` and the admin, for the address being
  left) call `login_otp.invalidate_pending(address)` (`email_verification.invalidate(address, PURPOSE)`), so a code or
  link emailed before the owner secured the account can't be used after it.
- **Accepted trade-offs.** Someone who knows an address can supersede or burn its pending code (a request after the
  cooldown, or five wrong guesses); the owner asks for a new one, the limits bound how often, and nothing locks the
  account or touches its password. **Burning the code leaves the link in the same email usable** (a token isn't
  guessable, so a guesser can't lock the recipient out of it). **A stranger can also use up the per-address budgets**
  (`LOGIN_OTP_REQUEST_EMAIL`, `LOGIN_OTP_VERIFY_EMAIL`, `LOGIN_OTP_VERIFY_EMAIL_DAY`: keyed by address across IPs) so the
  owner gets a 429 for a while; it costs the owner only this way in, never the account or the password login, and it
  takes many requests from many IPs. `LOGIN_BACKEND` now lives in `apps.accounts.backends` (`google_oauth` and
  `microsoft_oauth` re-export it). `manage.py check` warns `accounts.W007` when `LOGIN_OTP_VALIDITY_MINUTES` is
  outside 1 to 60 (a Warning, never an Error). A successful sign-in this way never changes the password, never confirms an email
  and never writes `google_sub`/`microsoft_id`. The email's subject is fixed with no code in it, the HTML is
  autoescaped (`user.name` is free text), links are absolute (`BASE_URL`).
- **Tests:** `apps/accounts/tests/test_login_otp.py`, `apps/core/tests/test_email_verification_otp.py`; AI plan cases
  ACC-51 to ACC-54 and MAIL-26.

**Privacy Policy, Terms of Use and accepting them** (issue #96).

- *The documents.* `GET /privacy/` (`core:privacy`) and `GET /terms/` (`core:terms`) are public pages
  (`apps/core/views/legal.py`, `core/legal.html`), linked from the footer of every page. The texts are
  Markdown templates, `core/templates/core/legal/privacy.md` and `terms.md`, filled in with
  `apps.core.legal.context()` (operator name and country, contact email, governing law, effective
  date) and rendered once per process through `apps.core.markdown.render` (so: a single newline is a
  `<br>`, every paragraph is one line, no tables, no raw HTML). They are written for the current
  situation: **a free service run by an individual** (no company, no purchases, "as is"); revise the
  Terms' credits, disclaimer, liability and governing-law sections when a company takes over or paid
  credits arrive. **A change that adds a kind of personal data, a processor, a cookie or a retention
  period updates `privacy.md` in the same PR.** The owner reviews the text; it is not legal advice.
- *The version.* `apps.core.legal.TERMS_VERSION` (a date string, equal to `EFFECTIVE_DATE`). **Bump
  both when either document materially changes**: every signed-in user is then asked to accept again.
  A typo fix needs no bump.
- *The record.* `User.terms_version` (`''` = never; `db_default` too) and `User.terms_accepted_at`
  (migration `accounts.0010`), read-only in the user admin ("Status"). `services.terms`:
  `needs_acceptance(user)` (recorded version differs from the current one), `accept(user)` (writes the
  two columns once, keeps the first date), `acceptance_fields()`, `TermsNotAccepted` (a
  `ValidationError` keyed `accept_terms`) and `TERMS_REQUIRED_MESSAGE`.
- *Sign-up.* The register form has one required, unticked checkbox (`accept_terms`,
  `partials/accept_terms_field.html`: "I agree to the Terms of Use and acknowledge the Privacy
  Policy", both links in a new tab). `RegisterForm` refuses without it (422, `Terms: ...`) and
  `create_account(..., accept_terms=)` refuses again and creates the account with the acceptance on
  record. There is no API sign-up (#117), so nothing else to guard.
- *The gate.* `apps.accounts.middleware.TermsAcceptanceMiddleware` (after
  `HtmxLoginRedirectMiddleware`) sends a signed-in **session** user for whom `needs_acceptance` is
  true to `GET|POST /account/terms/` (`accounts:terms-accept`, `views/terms.py`,
  `accounts/accept_terms.html`: the same checkbox, "Accept and continue", "Sign out instead"; a
  plain form, 422 without the tick, then a redirect to the same-site `next`). That is how an account
  made by "Sign up with Google/Microsoft" (which never sees the form), an account older than the
  feature, one made by `inv users create` and everyone after a version bump accept: once, on their
  next visit. A GET is redirected with `next` = where it was going; any other method is redirected
  without being handled; an htmx request gets an empty 204 with `HX-Redirect` (no redirect when it
  comes *from* the accept page: the bell's polling would reload it). Never gated: the accept page,
  logout, the two documents, `accounts:timezone`, `/admin/` (staff are never locked out of it; the
  site itself still asks them), `/__e2e__/` and `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (`/go/`, `/s/`,
  `/t/`, `/n/`, `/w/`, `/q/`, `/w9s/`, `/w9r/`, `/static/`, `/api/`, the service worker). **The JWT API is not gated** (decided: accounts
  are created in the browser), so the Android app works for an account that has yet to accept on
  the web.
- *Tests.* The gate is **off in every test** (root `conftest.py` patches
  `terms.needs_acceptance`) unless marked `@pytest.mark.terms_gate`; the e2e seeds
  (`tests_e2e/conftest.py`, `tests_e2e/ai/serve.py`) mark their accounts accepted.
  `apps/accounts/tests/test_terms_acceptance.py`, `apps/core/tests/test_legal_pages.py`, AI cases
  ACC-49, ACC-50, CORE-27, ADM-55.
- *Pasting an image to upload it (#313) needed no change to either document, and `TERMS_VERSION` was not bumped.* A pasted
  image is read from the clipboard only at the moment the user presses paste (no permission, nothing read in the background; see
  "Templates and static files" > "Paste an image to upload it"), and from then on it is a file the user uploads, kept, billed
  and deleted exactly like one they picked; the policy already lists "the files you upload" (and the receipts, attachments and
  transfers) as collected data. No new kind of data, processor, cookie or retention period.
- *Not done:* self-service account deletion (the policy says to email `info@ziptrigo.com`), mirroring
  the links on the `ziptrigo.com` homepage (another repo), and the Google Cloud brand verification
  steps listed on the issue.

For typed views, use `AuthenticatedHttpRequest` / `MaybeAuthenticatedHttpRequest` from
`apps/accounts/http.py`.

### Email verification

`apps.core.services.email_verification` (issue #58) is generic email-address confirmation --
a code and a link -- for any app that needs to prove someone controls an email address without
necessarily having a user for it yet (`core` can't import `accounts`, and an anonymous
`file_transfer` sender isn't a user at all). It's keyed on
`(email, purpose)`, where `purpose` is a free string the caller picks (e.g.
`'accounts.email_confirmation'`) that `core` never interprets beyond scoping rows to it --
`confirm_by_code(id, code, purpose)` / `confirm_by_token(token, purpose)` both require it and
filter on it, so a code or token minted for one purpose can never confirm a row belonging to
another (indistinguishable from `NotFound` if it doesn't match). `start(email, purpose,
build_email=...)` generates a code and a token (via `secrets`, stored only as HMAC-SHA256 digests
keyed with `SECRET_KEY`, compared with `hmac.compare_digest`), emails them through the caller's
`build_email` callback (which builds the subject/body and any confirmation link from
`context.token` -- `core` doesn't know a caller's URL names) and `apps.core.services.email`, and
returns the new row's id; the two confirm functions return the verified email or raise a typed
`EmailVerificationError` subclass (`Expired`, `Burned` after too many wrong codes, `Superseded` by
a resend, `NotFound`, `AlreadyConfirmed`, `SendFailed`, or `IncorrectCode`/`ResendTooSoon` carrying
attempts-left/retry-after). Starting a new verification invalidates any previous pending one for
the same `email`/`purpose` -- only the latest is ever valid; `invalidate(email, purpose)` does the
same on demand, for a caller that needs to retire pending rows for a reason other than a resend
(`accounts` calls it for a user's *old* address right when it changes, so a link already sent
there can't later confirm whatever account claims that address next). `confirm_by_token` is
deliberately idempotent for a row its own token already confirmed, but only while that row is
still within its validity window -- past `expires_at` it raises `Expired` like any other stale
link, rather than succeeding forever (unlike `confirm_by_code`, which is strictly single-use from
the start); see the module docstring for why. Code length, max attempts and the resend cooldown
come from the admin-editable `CoreSettings` singleton (`CoreSettings.load()`, defaults: 6 digits,
5 attempts, 60s cooldown; each field is bounded with `Min`/`MaxValueValidator`s enforced by the
admin form, e.g. code length 6-10, max attempts 1-10, validity >= 1 minute). Validity normally
comes from there too (default 30 minutes) but `start(..., validity=timedelta(...))` lets a caller
override it per call -- `core` stays generic and doesn't know or care why; it just means one
purpose's needs don't force every other purpose onto the same window. Email matching (the resend
cooldown, "only the newest is valid", `invalidate`) is case-insensitive, but the stored/returned
`email` value is always exactly what the caller passed in -- never normalised -- so it round-trips
safely into `accounts`' own case-sensitive `User.objects.get(email=...)`.

Concurrency: `start`, `confirm_by_code` and `confirm_by_token` each run inside
`transaction.atomic()` with `select_for_update()` on the row(s) touched, which serialises
concurrent callers for real on Postgres (prod) and degrades to a harmless no-op on SQLite (dev/
test). Independently of that lock, the writes that matter under a race -- the attempt counter and
`confirmed_at` -- only ever go through a conditional `UPDATE` keyed on the value just read, never
a blind `instance.save()`, so a stale-snapshot request fails closed (`Burned` / `AlreadyConfirmed`)
instead of silently succeeding or undercounting guesses. Neither function ever raises from inside
its `atomic()` block -- every outcome is decided first as plain local variables, then acted on
once the block has exited normally -- so a business-rule rejection can never trigger a spurious
rollback of a concurrent request's already-committed work. A failed `start` (every email backend
failing) rolls back the whole call (the new row and the previous row's invalidation) and raises
`EmailVerificationSendFailed` rather than leaving a dangling, undelivered row or a cooldown for an
email nobody received.

`accounts`' signup/email-change confirmation (`apps.accounts.services.email_confirmation`) is
built on this instead of its own JWT (the now-removed `EmailConfirmationToken`); it only ever
calls `confirm_by_token` since today's flow is link-only, and it passes `validity` explicitly
from `EMAIL_CONFIRMATION_TOKEN_TTL_HOURS` (default 48h) to keep the historical signup-link
lifetime unchanged rather than adopting the shared 30-minute default. `send_confirmation_email`
catches `ResendTooSoon` and `EmailVerificationSendFailed` specifically (not the whole
`EmailVerificationError` base) and swallows both, matching the old JWT-based flow's behaviour: a
send failure was already silent from the caller's perspective before this port, since
`send_email` itself never raised on a total failure. `PUT /api/account` invalidates any pending
verification for the address a user is leaving (via `invalidate_pending_for_email`) before
sending a new one to the new address, so a stale link to the old address can't later confirm
whatever account claims it next. One migration-time consequence: any confirmation email sent
before this shipped used the old JWT and can no longer be validated at all, so those users need
to hit "resend confirmation" once (judged low-impact -- see the port's module docstring).

`file_transfer`'s anonymous-sender confirmation (`apps.file_transfer.services.anonymous`, purpose
`'file_transfer.anonymous_send'`) uses both entry points: the sender either types the 6-digit code
on the send page (`confirm_by_code`, which needs the specific `EmailVerification` row's id --
stored on `Transfer.email_verification_id` when confirmation starts, since a code alone doesn't
identify which row to check it against) or clicks the emailed link (`confirm_by_token`, looked up
by the token alone, from a different browser if the sender wants -- the link's URL carries the
transfer id only for routing, not as part of what proves the click legitimate). Both funnel into
the same `_activate` step: check the per-IP-per-day caps (see "File transfer specifics" below),
then flip the transfer `ACTIVE` and queue the recipient + sender emails, exactly like
`services.send.finalize_send` does for a logged-in sender.

### Mail parsing

`apps.core.services.mail` (issue #186) is the code that reads a raw inbound email, moved out of
Receipts so To-do reads mail with the very same parser and sender authentication; it imports only
the stdlib (and Pillow in `images`), so `core` gains no dependency. **Receipts' behaviour did not
change**: `apps.receipts.services.mime` and `.addresses` are now thin modules that import from here,
re-export everything and bind Receipts' parameters (small wrapper functions with the signatures the
Receipts call sites always had; Receipts' `inbound.py` is untouched).

- `mime.py` (the old `receipts/services/mime.py`, whose module docstring is still the long version
  of the SES header shapes, the parser limits and the defensive `Authentication-Results` reading --
  see "Receipts" > "Email intake"): `parse_message`, `scan_recipients`, `read_verdicts` /
  `Verdicts.vouches_for`, `iter_leaves`, `analyze`, `build_stripped_eml` and the forwarding-
  confirmation helpers. What was product-specific is a parameter:
  - `scan_recipients(msg, *, inbound_address)` and `recipients_from_addresses(addresses, *,
    inbound_address)` take the product's `<product>@<domain>` base address (Receipts passes
    `settings.RECEIPTS_INBOUND_ADDRESS`, To-do `settings.TODO_INBOUND_ADDRESS`);
    `addresses.inbox_code_from_address(address, *, inbound_address)` likewise, and the canonical
    `<product>+<code>@<domain>` is built from it (the Receipts-only `accounts.inbox_address` import
    is gone).
  - `analyze(msg, *, allowed_types, max_file_bytes, min_inline_image_px, sniff, html_to_text=None,
    image_dimensions=None, image_types=())`. The three things that used `receipts.services.
    documents` are parameters: `sniff` (`documents.sniff_content_type`), `html_to_text` (to choose a
    body; **without it no body is chosen**) and `image_dimensions` + `image_types` (the tiny-inline-
    image check; without them nothing is skipped as an inline image). **`allowed_types=None` means
    any type** -- an unrecognised one included (`content_type` is then `''`) -- which To-do uses;
    a list filters as before.
  - `build_stripped_eml(raw, parsed, markers, *, marker_headers, stripped_header)`: the names of the
    headers that mark a stripped part (`('X-Receipts-Receipt-Id', 'X-Receipts-Skipped')`) and of the
    "headers only" line (`X-Receipts-Stripped`) are the caller's (Receipts' wrapper has them as
    `RECEIPT_ID_HEADER`, `SKIPPED_HEADER`, `STRIPPED_HEADER`). To-do keeps no copy of the message.
- `addresses.py`: `normalize_address`, `parse_allowlist`, `matches_allowlist`, `inbox_code_from_address`.
- `text.py`: `html_to_text(html, *, max_chars)`, the stdlib-parser conversion To-do uses for a
  description (block elements become lines, `li` starts `- `, a link becomes `text (url)` -- only
  `http`, `https` and `mailto`; scripts, styles and the head are dropped). Receipts keeps its own
  `documents.html_to_text` (it runs in the document child process and has no links).
- `images.py`: `image_dimensions` (Pillow, header only) and `IMAGE_TYPES`, the To-do binding for the
  inline-image check (Receipts passes its HEIC-aware `documents` versions).
- Tests: `apps/core/tests/mail/` (`test_mime.py` and `test_addresses.py` are Receipts' old tests moved
  and adjusted to pass the parameters -- the `_HeaderLineCounter.readline` spy test moved with the
  parser --, `test_text_and_images.py`); `apps/receipts/tests/test_mail_wrappers.py` checks the
  wrappers bind the right values. The tests build messages with `apps/receipts/tests/emails.py`
  (tests are exempt from the import contract, and To-do's use it too). The one edit to a Receipts
  test that stayed: `test_inbound.py` patches `MAX_EML_BYTES` on the core module now, and
  `test_admin.py` looks its permissions up by app label too (To-do has an `InboundMessage` model).

### Renaming files

A file's name can be changed after it is added, wherever a user adds files and the name matters:
To-do's task attachments and comment files, the file transfer send pages (before **Send**) and a
receipt's file. **The name is edited without its extension, which is kept**
(`apps.core.services.filenames`): `split_extension` (a final `.` and 1 to 10 ASCII letters or
digits after at least one other character, so `.env`, `README` and `Report v1.2 final` have none),
`clean_stem` (control and format characters dropped, except a zero-width joiner between two
characters, which holds emoji sequences together; `/` and `\` to `_`; white space collapsed)
and `renamed(current, typed, max_length=255)` (`Whiteboard` for `2026-11-21-10-45-30.webp` is
`Whiteboard.webp`; a typed name already ending in the same extension isn't given it twice; any
other ending is part of the name; the name, never the extension, is cut to fit; `''` when nothing is
left, which each product refuses with `EMPTY_NAME_MESSAGE`, "Give the file a name."). The template
filters `{{ name|file_stem }}` / `{{ name|file_extension }}` (`{% load filenames %}`) fill a rename
box and the extension shown beside it. Only rows change: every product keys its objects by id.

- *To-do.* `services.attachments.check_rename` (no lock, no write: an empty name, an upload in
  flight, a task in the Trash) and `rename_attachment` (locks the attachment row only,
  `select_for_update(of=('self',))`, so the task is read, not locked, keeping To-do's lock order;
  the same name is a no-op; a change
  is logged, `EventKind.ATTACHMENT_RENAMED`, `{from, to, comment}`, migration `0021`, except for a
  comment draft, logged when its comment is saved). A task file's row has **Rename** (an inline
  Alpine form, `POST /todo/attachments/<id>/rename/`, `todo:attachment-rename`, `TODO_EDIT_USER`
  after the check, answers the list with `#attachment-msg` cleared out of band; a refusal is a 422
  into `#attachment-msg`; not on a trashed task; a comment's file is a 404 there; `tasks.js` puts the
  focus back on the row's Rename after the swap, on `htmx:afterSettle`, since htmx would otherwise
  focus the hidden box with the same id). A comment's files are renamed from its forms: each saved
  file of the edit form, and each freshly attached chip (`comment_files.js`), has a box
  `file_name_<id>`, which `add_comment` / `edit_comment(..., file_names=)` apply **before**
  linking (`rename_comment_files(comment, names, attaching)`: the comment's files and the drafts
  this save attaches, so a draft is logged once, attached under its new name; a name equal to the
  file's takes no lock; a file the same edit removes isn't renamed first; a files-only change is
  still not an edit of the text). An empty name is keyed `file_name_<id>` and names the file
  (`File name: Give photo.png a name.`, `views.common.validation_lines` labels those keys), so
  `field_errors.js` puts it under that box. The API's `PATCH
  /api/todo/attachments/{id}` (`AttachmentRenameSchema`, `extra='forbid'`, `filename` at most 255
  characters, a 422 over it, where the web cuts) renames either kind, 400 for an empty name before
  the budget is spent, 404 for another user's file or one still uploading;
  CLI `inv todo rename-file`.
- *File transfer.* `services.uploads.rename_file(file, name)`: an **uploaded** file of a **draft**
  only (a paused upload keeps its name: resuming matches the re-picked file by name and size), then
  `limits.validate_filename`. `POST /transfer/send/<draft>/files/<id>/rename/` (`send-rename-file`,
  `FT_UPLOAD_USER`) and its anonymous twin (`anon-send-rename-file`, `FT_ANON_UPLOAD_IP`), JSON
  `{name}` -> `{ok, name}`, an empty name a 422 before the rate limit. `resumable_upload.js` shows a
  pencil on a finished row when the page passes `canRename: true` (the two send pages; **not** a
  file request's upload page); the box has no `name` and Enter is caught, since the row sits inside
  the send form; an answer that is the login page (a followed redirect, or a 200 that isn't JSON)
  says "Your session has ended. Sign in again to rename the file." Not after sending, and not in
  the JWT API.
- *Receipts.* `services.actions.rename_file(receipt, name)` (refused in the Trash and for a receipt
  with no file name, an email body; conditional on `deleted_at IS NULL`, `updated_at` set by hand).
  The receipt page shows `File: <name>` with **Rename** (icon Save and Cancel buttons, so no second
  "Save" text button on the page; `POST /receipts/<id>/rename/`,
  `receipts:rename-file`, no rate limit like the form's save; success a flash and `HX-Redirect`, a
  refusal a 422 into `#receipt-file-msg`). The new name is the download name and the one exports
  use. Not in the JWT API.
- *Tests:* `apps/core/tests/test_filenames.py`, `apps/todo/tests/test_attachment_rename.py`,
  `apps/file_transfer/tests/test_rename_files.py`, `apps/receipts/tests/test_rename_file.py`,
  `admin/tests/test_todo.py`, the Playwright `tests_e2e/test_file_rename.py` (all four surfaces,
  Escape, Enter, the focus after saving, the send form not submitted); AI cases TODO-79, FT-72,
  RCPT-73.

### Notifications

`apps.core` has a site-wide **in-app notification system** (issue #169): a bell in the header of
every page for a signed-in user, a dropdown, and a `/notifications/` page. A notification is
generic because `core` cannot import a product: a product creates one through a `core` service and
hands it plain text and a relative URL it built itself with `reverse(...)`.

```python
from apps.core.services import notifications

notifications.notify(
    user,  # a user, or just its id
    source='file_transfer',  # the creating app's label
    title='Transfer suspended: report.pdf',  # one line, <= 140 chars
    body='It ran out of credits ...',  # optional plain text, <= 500 chars
    url=reverse('file_transfer:dashboard'),  # optional, relative; where a click goes
    key=f'transfer_suspended:{transfer.id}',  # optional; what the notice is about, to clear it later
)
```

- **`notify`** writes one `core.Notification` row (UUID id, `user` FK with `CASCADE`, `source`,
  `title`, `body`, `url`, `key`, `created_at`, `read_at`, `opened_at`, `dismissed_at`; indexes on
  `(user, read_at)`, `(user, created_at)`, `(user, key)` and `created_at` for the retention job) inside a
  savepoint in the caller's transaction, so it commits or rolls back with the caller's work and a
  failed insert cannot poison it. It does not queue anything, and **there is no email channel in v1**:
  products keep sending their own emails and call `notify` next to them. The title's whitespace is
  collapsed and title/body are *truncated* (with an ellipsis) to the model's limits rather than
  refused, because they often carry something a user typed (a file name) and the event reported must
  not fail over it. No HTML: every template escapes everything (a test renders a `<script>` title). A
  missing `source`/`title`, or a `url` that is not a **same-site path** (`is_safe_url`: one leading
  `/`, so not `//host`; no scheme, backslash, space or control character; Django's
  `url_has_allowed_host_and_scheme` with no host allowed) is a programming error and raises
  `ValueError`. The open view checks the stored URL again, so even a row written another way can
  never become an open redirect (it then sends the user to the notifications page).
- **`key`** (optional, <= 200 characters, not shown, not unique) is a string the creating app
  chooses to say *what the notice is about* (`transfer_suspended:<transfer id>`,
  `receipts_account:frozen`), so the app can delete exactly that notice when the subject is fixed:
  `delete_for_key(user, key, source=None)` (an empty key is a `ValueError`, since every keyless
  notice carries one). It exists because `url` can't do that job: every suspended transfer of a
  user links to the same dashboard, so `delete_for_url` would wipe the notices of the ones still
  suspended. `delete_for_url` stays for a link that names one thing. `delete_for_keys(user, keys,
  source=None)` is the same for several keys in one statement, and `delete_keyless_for_urls(user,
  urls, source=)` deletes only a source's notices **without** a key that link to those URLs (for a
  product that started giving a kind of notice a key and must still clear the ones written before;
  `source` is required).
- **Two products use it so far**, next to their existing emails and in the same transaction:
  Receipts "storage paused" (`receipts.services.metering.freeze_account`, url: the Receipts
  dashboard, key `receipts_account:frozen`) and file transfer "suspended"
  (`file_transfer.services.metering.suspend_transfer`, url: the transfer dashboard, key
  `transfer_suspended:<transfer id>`, from `metering.suspended_notice_key`; its body says how many
  credits are needed, `daily_cost`, like the email). Each hook runs in **its own savepoint**
  (`transaction.atomic()` around the whole body, inside a `try/except` that logs), not just
  `notify`'s: on Postgres a database error that is merely caught still aborts the surrounding
  transaction, and the commit would then roll the freeze or suspension back. For the same reason the
  hook queries nothing it can be handed: `meter_transfers` loads `suspension_grace_days` and the
  storage price once per run and passes them through `meter_transfer` -> `suspend_transfer`
  (loaded in the hook only when a caller passes nothing).
  **Both delete their notice when the subject is resumed**, in the resume's own transaction and
  savepoint, logged and never raised, so tidying a notice can't undo or fail a resume: file
  transfer in `metering.reenable_transfer`, only on a successful re-enable of a *suspended* transfer
  (the credits receiver, the daily fallback and the dashboard/API action all go through it; a lost
  race or a transfer that stays suspended keeps its notice, as does a disabled one's re-enable), and
  Receipts in `metering.unfreeze_account` when it wins the write. A notice for a transfer that is
  instead deleted at the end of its grace period stays, as a record of what happened.
- **Read, opened, dismissed** (`apps.core.services.notifications`' module docstring is the long
  version). *New* means `read_at` is null. The bell counts what is new and not dismissed
  (`unread_count`, one indexed `COUNT`). The dropdown lists the latest 10 (`DROPDOWN_LIMIT`) that
  are neither dismissed nor *opened*, newest first, and **rendering it marks the ones it lists
  read** (so the badge clears when the user looks; the response still highlights the ones that were
  new). A notification stays in the dropdown, read, until the user clicks it (`opened_at`) or
  dismisses it (`dismissed_at`, which also counts as read). "Mark all as read" clears the *new*
  state of everything, including what the 10-item cap left out, and leaves the notifications listed.
  The page lists everything not dismissed, 20 per page, newest first; read ones are visibly
  different (lighter weight, no dot, no "Mark as read" button), and looking at the page marks
  nothing. One consequence of the rules: a notification **without a `url`** is not a link, so it can
  only leave the dropdown by being dismissed. **Keyboard focus survives the swaps** (`components.js`):
  a container marked `data-keep-focus` (`#notification-dropdown-body`, `#notification-list`) remembers,
  when a request starts from inside it, the place of the control used among the container's controls and
  focuses the control now at that place after the swap (else the container), instead of dropping to
  `<body>`; and Escape closes the dropdown from anywhere (`@keydown.escape.window`).
- **Scoping.** Every service function takes the requesting user and filters on it; someone else's
  notification raises `Notification.DoesNotExist`, which the views turn into a **404, never a 403**.
  `mark_read(user, ids)` ignores ids that are not the user's; `mark_all_read(user)`;
  `mark_opened(user, id)`; `dismiss(user, id)` (idempotent); `get_notification`;
  `dropdown_notifications`; `page_notifications`; and `delete_for_key(user, key, source=None)` /
  `delete_for_url(user, url, source=None)`, for a product whose target no longer needs attention
  (a stale notification).
- **Views** (`apps/core/views/notifications.py`, mounted at the site root under `core:`):
  `GET /notifications/` (page), `GET notifications/list/` (the page's list partial, htmx
  pagination; opened directly it redirects to the page), `GET notifications/bell/` (the badge, polled),
  `POST notifications/dropdown/` (opens the dropdown: a POST because it writes, `read_at`),
  `POST notifications/read-all/`, `POST notifications/<id>/read/`, `POST notifications/<id>/dismiss/`
  and `GET notifications/<id>/open/` (marks read and opened, then redirects to the stored URL, a
  plain link so middle-click works; a write on a GET, the deliberate trade-off being that a link
  previewer following it would take the item out of the dropdown). All are `@login_required` and session + CSRF; the actions follow
  the htmx convention (an htmx request gets the list it came from back, chosen by the posted `scope`
  of `dropdown` or `page`, plus the bell's badge out of band; without htmx they redirect to the
  page). The two fragments htmx fetches in the background (the bell and the dropdown) answer an htmx
  request with no session an empty **204** instead of the login redirect, so the login page is never
  swapped into the header. `core`'s views use `apps.core.http.AuthenticatedHttpRequest`
  (`user: PermissionsMixin`), since `core` can't import `accounts`. No rate-limit rule: the endpoints
  are cheap, session-bound and covered by nginx's coarse limit.
- **The bell** (`core/partials/notification_bell.html`, included by `core/base.html` inside
  `{% if user.is_authenticated %}`, so an anonymous page does nothing and costs nothing). The count
  comes from the `{% unread_notification_count %}` tag (`templatetags/notification_tags.py`), not a
  context processor, so only a page that renders the bell pays for the one `COUNT`. The badge
  (`#notification-badge`) polls `notifications/bell/` **every 60 seconds, only while the tab is
  visible** (`every 60s [document.visibilityState === 'visible']`), and fetches once when a hidden
  tab becomes visible again (`visibilitychange[...] from:document`), then replaces itself; it is
  always rendered (hidden at 0) so the polling element persists, and the dropdown, list and action
  responses swap it out of band to keep the count in step. It shows `99+` past 99 (the digits are
  `aria-hidden`; an `sr-only` "N new notifications" carries the full count). **The button has no
  `aria-label`**: that would replace the name made from its content and hide the badge, so its
  accessible name is its `sr-only` "Notifications" plus the badge's sentence, which lives inside
  the button and so survives every swap (`test_notification_bell.py` parses the rendered button
  to check it). It uses `aria-controls="notification-dropdown"` and `aria-expanded`, not
  `aria-haspopup` (the panel is not a `role="menu"`). The `notificationBell` Alpine component
  (`core/js/components.js`) opens the panel and triggers its htmx POST (so closing asks for
  nothing). The dropdown's "new" highlight lasts only for the response that opened it: an action
  inside it re-renders the list after the opening request marked its rows read (accepted). On a phone the panel
  spans the header (`<header class="relative">`, `inset-x-4`); from `sm` it hangs under the bell.
- **Retention**: `NOTIFICATION_RETENTION` (90 days, `core/jobs.py`), applied to `created_at`
  whatever the state, by the daily `core.purge_old_notifications` job in `PURGE_BATCH` batches
  (registered from `CoreConfig._register_jobs`, like `core.purge_old_task_results`).
- **Admin**: read-only `NotificationAdmin` (filter by source, read state, dismissed, date; search by
  the user's email or name and by title). Deleting a user removes their notifications through the
  cascade; `accounts`' `UserAdmin` lists `core.notification` in `CASCADE_WITH_USER_MODELS` (a
  model-scoped twin of `CASCADE_WITH_USER_APP_LABELS`, so a future `core` model isn't exempted
  silently) so the read-only admin doesn't refuse that.
- **Not in v1**: an email or push channel, per-user preferences, grouping, a JWT API, websockets
  (the count is polled), a browser-extension or mobile client. Web Push exists now (issue #239, see
  "Web Push") but is not wired to `notify`: a product calls `send_push` itself.

### Web Push

`apps.core.services.push` (issue #239; `models/push.py`, `views/push.py`, `push_checks.py`,
`signals.py`, `static/core/js/push.js` and `sw.js`, `templatetags/push_tags.py`, migration
`0005_push`; dependency `pywebpush`, which brings `py-vapid`) sends Web Push notifications to a
user's devices. `notify` (the bell) doesn't push; a product sends its own pushes. The one user so far
is To-do: an in-app reminder is also pushed, with Complete and Snooze buttons (see "To-do" >
"Reminders" > "Push"). README's "Push notifications" has the setup and the phone test.

- **Configuration.** `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` (both base64url, raw P-256 keys, from
  `./manage.py generate_vapid_keys`, which prints them and stores nothing), `VAPID_SUBJECT`
  (`mailto:` or `https:`) and `PUSH_TIMEOUT_SECONDS` (10), from the env file. **Optional**: while any
  of the three is unset push is off (`is_configured()`: no account page section, no script,
  `send_push` sends nothing, the subscribe endpoint 404s) and `core.W020` warns about a partial
  setup, `core.W021` about a subject that isn't `mailto:`/`https:` (warnings only: `migrate` runs the
  checks). `push_checks` is imported in every process from `CoreConfig.ready()`, unlike
  `core.checks` (runserver only). Changing the key pair strands every subscription (browsers must
  turn push on again; `push.js` replaces a subscription made with another key when it is turned on).
- **Models.** `PushSubscription` (UUID, `user` CASCADE `related_name='push_subscriptions'`,
  `endpoint` unique, `p256dh`, `auth`, `user_agent`, `password_fingerprint`, `created_at`,
  `last_success_at`) and
  `PushAction` (UUID, `user` CASCADE `related_name='push_actions'`, `push_id` **unique**, `kind`,
  `action`, `created_at`). Both are in `accounts`' `CASCADE_WITH_USER_MODELS` and have read-only
  admins; the subscription admin shows the push service's **host only** (`__str__` too): the
  endpoint is a capability URL, never shown or logged.
- **Subscriptions** (`save_subscription`, `delete_subscription`). The endpoint must be https on a
  known push service (`PUSH_SERVICE_HOSTS`: `fcm.googleapis.com`, `android.googleapis.com`,
  `push.services.mozilla.com`, `push.apple.com`, `notify.windows.com`, and their subdomains; no port
  but 443, no userinfo), because the server POSTs to it: an arbitrary URL would be an SSRF. A browser
  on another push service gets "This browser's push service is not supported." until its host is
  added. The endpoint identifies the browser, so the same endpoint for another user **moves** the row
  (a shared device), and the same user's is updated. `MAX_SUBSCRIPTIONS_PER_USER` (20): past it the
  oldest is deleted (under a lock on the user row). The keys are checked as base64url within the
  model's lengths.
- **Sending** (`send_push(user, title, body='', url=None, actions=None, tag=None, data=None, *,
  kind='', ttl=DEFAULT_TTL) -> PushResult(push_id, sent, removed, failed)`). The payload is JSON
  (`build_payload`): title and body whitespace-collapsed and cut to 140 / 500 like `notify`, `icon`
  and `badge` (static `app_icon_192.png` / `push_badge_96.png`), `tag` (a notification with the same
  tag replaces the earlier one, `renotify`), `actions`, and `data` (the caller's, plus `url`,
  `push_id` and, with actions, `action_url` and `action_token`). `url` must be a same-site path
  (`notifications.is_safe_url`; `None` is `/`). At most `MAX_ACTIONS` (2: Chrome's limit; Safari on
  iPhone shows none, so a caller must not rely on the buttons alone), ids `[a-z0-9_-]{1,50}`,
  distinct, each with a title. A payload over `MAX_PAYLOAD_BYTES` (3,500) or any bad argument is a
  `ValueError` (programming error), checked before anything is sent. Nothing is sent while push is
  off or the account can't sign in (`is_deliverable`: `is_active` **and** the model's
  `STATUS_ACTIVE`, compared through the model since `core` can't import `accounts`; `deactivate()`
  and `mark_deleted()` only change `status`). The user is read again by id, never trusted from the
  caller. A subscription whose `password_fingerprint` (`salted_hmac` of the session auth hash) no
  longer matches the user's is deleted and counted in `removed`: a password change or reset signs
  the user's other sessions out, and stops pushes to their devices the same way; the
  change-password view keeps the current device's (`refresh_session_subscription`). Each
  subscription is one `pywebpush.webpush` call (VAPID signed with
  a cached `py_vapid.Vapid`, `ttl` default 1 day, `Urgency: normal`, the timeout above; a fresh
  claims dict each call, pywebpush writes into it): **404/410 deletes the subscription**, any other
  `WebPushException` logs a warning with the subscription id and status only, any other exception
  logs and continues; success stamps `last_success_at`. Never raises for a delivery problem.
  `queue_push` checks the arguments now and queues `send_push_task` (`default` queue) with
  `enqueue_after_commit`; nothing is queued while push is off. `send_test_push(user)` is the
  Yes/No test (kind `core.test`, tag `core-test`, opening the account page); `queue_test_push`
  queues it.
- **Answers** (`make_action_token`, `record_action`). A notification with buttons carries a
  `django.core.signing` token (salt `core.push.action`, compressed) of the user, the push id, the
  `kind`, the allowed actions and the first `TOKEN_FINGERPRINT_LENGTH` characters of the password
  fingerprint (so a password change ends the answers too), valid `ACTION_TOKEN_MAX_AGE` (7 days: longer than the TTL, a
  notification can sit in the tray). `POST /push/action/` (`{"token", "action"}`, JSON) is
  **CSRF-exempt and needs no session**: a service worker can't read the CSRF cookie, and the
  device's session may have expired; the token, which travels only inside the payload encrypted for
  that browser, is the authentication. A bad, expired or forged token, an action not offered, a
  changed password and an account that can't sign in are all `InvalidActionToken` -> the same 400
  `{"detail": "Invalid answer."}`; while push is off the endpoint answers 404. One `PushAction` per push (`get_or_create` on `push_id`): the first answer is kept, a
  repeat answers 204 and changes nothing. A new answer sends `apps.core.signals.push_action`
  (`send_robust`, on commit, a failing receiver logged) with `user_id`, `push_id`, `kind`, `action`
  and `push_action`; a product checks `kind` is its own.
  **A product that must answer the tap** registers a handler for its `kind` from its
  `AppConfig.ready()` (`push.register_action_handler(kind, handler)`, one per kind; `core` can't
  import products). `record_action` runs it for a new answer **in the same transaction as the
  `PushAction`**, and leaves the plain text it returns on the row as `confirmation` (not stored;
  cut to `CONFIRMATION_MAX_LENGTH`, 200). The view answers 200 `{"message": ...}` with it, 204 for
  a repeat or a kind with no handler. A handler that raises rolls the row back with it and is
  raised as `ActionFailed`, which the view answers 500 `{"detail": "That didn't work. Open the site
  to try again."}`: nothing was recorded, so a retry runs the handler again. `queue_push` returns
  the id the notification will get (`send_push` and `send_push_task` take `push_id=`), so a
  product can record it before the push goes out and find its own row again from the answer.
- **Endpoints** (`views/push.py`, `core:` names, mounted at the root). `GET /sw.js`
  (`service-worker`: the file `static/core/js/sw.js` read once per process, `text/javascript`,
  `Cache-Control: no-cache`, `Service-Worker-Allowed: /`; at the root because a service worker only
  controls the pages under its path; also reachable under `/static/`, harmless) and `GET
  /manifest.webmanifest` (`manifest`, `application/manifest+json`, `no-cache`: name ZipTrigo,
  `start_url`/`scope` `/`, `display: standalone`, sage colours, 192/512 and a maskable 512 icon
  generated from `ziptrigo_logo.png`), both public; `base.html` links the manifest (with
  `crossorigin="use-credentials"`: a browser fetches a manifest without cookies otherwise, and
  staging's Cloudflare Access refuses a request without its cookie), an
  `apple-touch-icon` and `theme-color` (an iPhone only delivers push to a site added to the Home
  Screen). Login required, JSON, CSRF via `X-CSRFToken`: `GET /push/key/` (`{"enabled",
  "public_key"}`), `POST /push/subscribe/` (the browser's `PushSubscription.toJSON()`; 201 `{"id"}`,
  400 `{"detail"}`, 404 while off, JSON 429 over `PUSH_SUBSCRIBE_USER` (30/hour per user), which
  is charged only after the body passed `clean_subscription`, so a refused body spends none of it;
  bodies over 4 KB are not read) and `POST /push/unsubscribe/` (`{"endpoint"}`, 204 whether or not
  it was the user's; the session forgets its subscription only when that was the one deleted). The three root paths are in `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`.
- **Sign-out.** Subscribing stores the subscription id in the session (`push.SESSION_KEY`); a
  `user_logged_out` receiver connected in `CoreConfig.ready()` (`_forget_push_subscription`, never
  raises) deletes that row if it is still the user's, so a shared device stops getting the previous
  user's pushes. The browser keeps its subscription: after the next sign-in **by the same account**,
  `push.js` posts it again without a prompt. Another account signing in there gets nothing until it
  turns push on itself (which moves the endpoint to it).
- **The browser** (`static/core/js/push.js`, loaded deferred by `base.html` for signed-in users
  through `{% push_script %}`, only while configured; `data-*` carries the URLs, the public key,
  `data-synced` (this session saved a subscription) and `data-owner`, `browser_owner_id(user)`, an
  opaque per-user `salted_hmac`). **Turn on** keeps `{"endpoint", "owner"}` in `localStorage`
  (`zt-push`). On every page the script re-posts the browser's subscription only when permission is
  granted, the stored owner is the signed-in account's, and the session hasn't saved it or the
  endpoint differs (a renewed subscription); without `localStorage` it never re-posts. The section
  shows "on" only for that account (or when the session saved it): a subscription another account
  left in the browser reads "off". The account
  page's **Notifications on this device** section (`core/partials/push_settings.html` through
  `{% push_settings %}`, included by `accounts/account.html`; core's template, not an import) shows
  one `[data-push-state]`: `checking`, `off` (**Turn on notifications**), `on` (**Turn off**),
  `blocked` (permission denied: allow it in the site settings), `ios` (an iPhone/iPad browser tab:
  add to the Home Screen first) or `unsupported`, plus a `role="status"` message. **Turn on** asks
  for permission straight from the click, registers `/sw.js` with scope `/`, subscribes
  (`userVisibleOnly`, the VAPID key; an existing subscription with another key is dropped first) and
  posts it; if the server refuses, the browser unsubscribes again. **Turn off** posts the endpoint
  to unsubscribe and unsubscribes the browser.
- **The service worker** (`sw.js`, `skipWaiting` + `clients.claim`): `push` always shows a
  notification (an unreadable payload shows "ZipTrigo"); `notificationclick` closes it, then with
  an `event.action` posts `{token, action}` to `data.action_url` (same origin only, `credentials:
  'same-origin'` -- the token authenticates it, the cookies only get it past Cloudflare Access on
  staging --, up to 3 tries on a network error) without opening anything, then shows the answer in
  place of the notification (same tag, same title, `silent`, no buttons): the server's `message`
  for a 200, nothing for a 204, and "That didn't work. Open the site to try again." for any other
  status or a network failure. A tap on the notification itself focuses a tab already on
  `data.url` or opens one (same origin only). No `pushsubscriptionchange` handling: the page script
  re-saves a renewed subscription on the next visit.
- **Test send**: `./manage.py send_test_push <email>` (sends now; exact, then case-insensitive
  email; errors when push is off, the user is unknown, has no subscription, or no device accepted it)
  and the subscription admin's **Send test notification** action (superusers only,
  `has_send_test_permission`; **queues** it for the users of the selected rows with
  `queue_test_push`, since a request waiting on many push services could outlast the worker
  timeout).
- **Not done**: no `pushsubscriptionchange` re-subscription in the worker, no per-user preferences,
  no JWT API, no push from `notify` (To-do reminders push on their own), no Declarative Web Push
  for Safari. Not
  verified on a real phone by the tests (pywebpush is mocked): see README for the manual test.
- **Tests**: `apps/core/tests/test_push.py`, `test_push_answers.py` (the handler registry, the
  confirmation, a failing handler rolled back, the known push id); the Playwright `tests_e2e/test_push.py` (the section's
  states with `Notification.permission` stubbed, since headless Chromium always reads "denied";
  `/sw.js` registering at `/`; the owner rule, with a fake registration in place of a real
  subscription; `receipts_server` runs with a VAPID pair made per run); AI plan cases NOTIF-19 to
  NOTIF-22 and ADM-54.

### Markdown

`apps.core.markdown` (issue #176) is a library with no views, for any app that stores Markdown
(the TODO app's descriptions and comments, #161): it renders a fixed subset of Markdown to
sanitised HTML, produces the plain text search runs over, and flips a checklist box inside a
document. It has no dependency on a product; the TODO-specific pieces, turning `#1234` into a link
and knowing which URL is a task page, are a callback and a pattern the caller passes in.
Dependencies: `markdown-it-py` (CommonMark; `>=3.0,<5.0`, the lock selects 4.x, the version `rich`
also uses), `mdit-py-plugins` (`tasklists`), `linkify-it-py` (bare URLs) and `nh3` (sanitiser;
`bleach` is deprecated). Layout: `parser.py` (the one parser), `renderer.py` (token -> HTML
rules), `references.py` (task references), `extract.py` (`extract_references`), `tasklist.py`
(checklist items), `links.py` (which destinations are links), `inline_text.py` (the text of inline tokens, shared by plain text and
image labels), `limits.py` (the length guard), and the public `render.py`, `plain.py`,
`checklist.py`, all re-exported from `__init__.py`.

- **`render(markdown, *, reference_resolver=None, task_url_path=None) -> SafeString`.** Raises
  `ValueError('Document too long')` over `MAX_MARKDOWN_CHARS` (50,000); callers validate their own
  field caps first (description 20,000, comment 10,000). The same guard (the same `ValueError`)
  is applied by `to_plain_text` and `search_text`, so the functions that turn a document into HTML
  or text share one contract; `normalize_for_search` takes plain text, not a document, and has none, and the
  checklist functions don't either (the caller has validated what it stored). `task_url_path` is
  the caller's `re.Pattern` for a task page's site-relative path, with a named group `number` and
  matching the whole path (`fullmatch`; `^/todo/(?P<number>[0-9]{1,9})/?$` for the To-do app --
  use `[0-9]`, not `\d`, which matches other scripts' digits); a pattern without the group is a
  `ValueError`. **Core knows no task URL itself**: with `None`, URLs are never task references.
  `task_number_from_href(href, task_url_path)` (exported) is the function behind it, for a caller
  that needs the same recognition elsewhere. `extract_references(markdown, *, task_url_path=None)
  -> list[int]` (exported; issue #180) is the same traversal `render` does to find what to hand
  its resolver, without rendering: every task number a document mentions (`#1234`, and links to a
  task page when the caller passes `task_url_path`), once each, in order of appearance, with the
  same size guard and pattern check as `render`; what the TODO app stores as `TaskReference` rows. The `markdown` template filter
  (`{% load core_markdown %}{{ text|markdown }}`, `templatetags/core_markdown.py`) calls `render`
  without a resolver or pattern; a caller with references renders through its own tag. **The
  filter never raises**: a value over the limit (a `ValueError` from `render`) comes out
  unrendered, HTML-escaped with line breaks kept, in one `<p>` (and a warning with its length,
  never its content, is logged), so a page showing an over-long field is not a 500.
- **Profiles** (issue #260). `render`, `to_plain_text`, `search_text`, `extract_references`,
  `count_checklist_items` and `toggle_checklist_item` take `profile='basic'` (the default, everything
  described here, which To-do keeps using) or `'extended'` (Notes): `basic` plus **tables** (`table`
  rule; alignment is a class, `text-left|center|right`, never a `style`; wrapped in `<div
  class="md-table">` for horizontal scroll) and **Pygments syntax colouring** of a fenced block whose
  language tag is on an **allow-list** (`apps/core/markdown/highlight.py`, `HIGHLIGHT_LANGUAGES`: fence
  tag -> Pygments alias, ~65 tags for python, ts/js/jsx/tsx, shells, json/yaml/toml/ini/xml/html/css/scss,
  sql, the common compiled and scripting languages, dockerfile, makefile, nginx, diff, markdown, graphql,
  hcl/terraform, text). Pygments' lexers are backtracking regexes with a history of ReDoS advisories and
  the tag is the author's choice on pages anonymous visitors can reload, so a tag off the list, a real
  Pygments language included (`brainfuck`), renders as `basic` does. Each lexer class is resolved once at
  import (a test checks every alias; no `get_lexer_by_name` at render time), instantiated per call, with
  one module-level `HtmlFormatter(nowrap=True, classprefix='hl-')`. Bounds: a fence over
  `MAX_HIGHLIGHT_CHARS` (20,000) stays plain, and a document gets at most
  `MAX_HIGHLIGHT_CHARS_PER_DOCUMENT` (40,000) characters of colouring in total (counted in the render
  `env`; a fence that would pass it stays plain). Output is `<pre class="hl"><code
  class="language-<tag>">` with `hl-`-prefixed spans; no tag, no allow-listed tag, the caps, a Pygments
  error and indented blocks all render as `basic` does. An unknown profile is a `ValueError`.
  `parser.get_parser(profile)` keeps one parser per thread **per profile**; the `extended` sanitiser
  allow-list adds `table thead tbody tr th td span div` and `class` on `th td span div pre`; plain text
  separates table cells by a space and ends rows in a newline. The stylesheet is generated:
  `./manage.py build_highlight_css` writes `core/css/highlight.css` (Pygments `xcode` scoped to `pre.hl`,
  `github-dark` to `.dark pre.hl`, plus the `.md-table` rules; loaded by `core/base.html` after
  `site.css`) from `apps/core/markdown/highlight_css.py`. The block background is
  `rgb(var(--c-gray-50))` / `rgb(var(--c-gray-900))` (follows the colour scheme and high contrast, no
  hex), and the generator raises any token colour under 4.5:1 on the Sage gray-50 / gray-900 (a few dark
  tokens; `xcode` needs none). `apps/core/tests/test_highlight_css.py` fails while the committed file
  differs (re-run the command after a Pygments upgrade too) and asserts every emitted colour is >= 4.5:1.
  `pygments` is a runtime dependency.
- **Supported syntax, exactly:** paragraphs, `*italic*`/`_italic_`, `**bold**`/`__bold__`,
  `` `code` ``, fenced and indented code blocks, headings `#` to `######` (no `id`, no anchors),
  ordered and unordered (nested) lists, checklists, block quotes, horizontal rules, links, bare
  URLs and task references. A single newline is a `<br>` (`breaks`). **Not supported, and shown as
  literal text:** tables, footnotes, strikethrough, and raw HTML (`html=False`: escaped, never
  rendered). `[^1]: note` is still a CommonMark link reference definition, so it disappears into
  the reference-style link it defines. **Images are never rendered**: `![alt](url)` is a link with
  the alt text (the URL when the alt is empty), or just that text when the URL is not a safe link
  or the image sits inside a link. The alt text is `inline_text`, the very text `to_plain_text`
  keeps: literal text, code spans, `#1234` references (as text, not resolved) and nested alt
  text, emphasis marks dropped. Whether an image is inside a link is known from a stack of open
  links in the render `env` (`link_open` pushes, `link_close` pops), so rendering is linear in
  the document (a 50,000-character document of `![](a) ` renders in well under a second). A fence's first info word becomes `class="language-<tag>"` on
  `<code>`: lower-cased, anything but `a-z 0-9 - +` dropped, cut to 20 characters, no class when
  nothing is left.
- **Links.** `parser._Parser.validateLink` accepts everything (markdown-it's own check would leave
  `[x](javascript:...)` as literal source) and `links.classify_href` decides: `http`/`https`,
  `mailto:` or a site-relative path (one leading `/`, not `//host` or `/\host`) are anchors; any
  other scheme or shape renders the link's text with no anchor. External `http`/`https` get
  `target="_blank" rel="noopener noreferrer nofollow ugc"`, `mailto` gets `rel="nofollow ugc"`, a
  site-relative link neither. **A same-site absolute link** (`LinkKind.SAME_SITE`: `http`/`https`
  with exactly the authority of `settings.BASE_URL`, case-insensitive; a different port, a
  userinfo or a longer name like `app.example.com.evil.com` is another site) renders like a
  relative one, no `target`, no `rel`, its `href` unchanged. The URL is only what markdown-it's
  `normalizeLink` makes of it. **Bare URLs** (`parser._configure_linkify`): linkify-it's
  `fuzzy_link` is off, so only text that names its scheme (`http://...`, `https://...`), starts
  with `www.` or is an e-mail address (`fuzzy_email` stays on: `mailto:`) becomes a link;
  `manage.py`, `README.md`, `settings.py`, `example.com` stay text (`.py`, `.md`, `.sh`, `.io` are
  country TLDs). linkify-it has no separate switch for `www.`, so it is added back as a schema of
  its own (`www.` followed by at least one more label, normalised to `http://www....`).
- **Task references and the resolver.** `ReferenceResolver = Callable[[list[int]], dict[int,
  str]]` is called **once per render** (not at all when the document mentions no task) with every
  task number found, deduplicated, in order of appearance, and returns the numbers it recognises
  mapped to the URL each links to; a number missing from the result stays plain text. What counts
  as a mention: `#` plus 4 to 9 digits (`#1` to `#999` never; numbers start at 1000) at the start
  of the text or after whitespace or one of `( [ { " ' , * _`, with the end of the text,
  whitespace or one of `) ] } " ' , . ; : ! ? * _` right after (`references.task_reference`, an
  inline rule before `emphasis`, which is why `**#1234**` and `_#1234_` are references: it sees
  the raw `*`/`_`; never inside a code span or block, nor inside a link's text,
  `state.linkLevel`); and a bare or `[text](...)` link whose path matches the caller's
  `task_url_path`, site-relative or on the host of `settings.BASE_URL`, with no query or fragment
  (`links.task_number_from_href`, marked by a core rule after `linkify` so bare URLs count; the
  pattern travels in `env['task_url_path']`, and the rule does nothing without one). A resolved one renders
  `<a href="<url>" class="task-ref">`, with the text unchanged; the URL the resolver returns must
  itself be a safe link or it is ignored. Without a resolver both render as plain text and
  ordinary links.
- **Checklists.** `- [ ]`, `- [x]` and `- [X]` render
  `<li class="task-list-item"><input class="task-list-item-checkbox" type="checkbox" disabled
  data-index="<n>">`. The plugin's raw `html_inline` checkbox is replaced in the token stream by a
  `task_checkbox` token (`tasklist.number_checkboxes`, a core rule after the plugin's) that carries
  the index, so no HTML is rewritten; `n` counts checklist items in document order from 0. The
  boxes stay `disabled`: the caller's own script removes it when the viewer may edit. What is an
  item is the plugin's rule (`[ ]`, `[x]` or `[X]` then whitespace and more text, first thing in a
  list item's first paragraph), shared with the functions below through
  `tasklist.checklist_inlines`, so the indexes always agree.
- **`toggle_checklist_item(markdown, index, checked)` / `count_checklist_items(markdown)`** work
  on the source text: the parser's token map gives the source line of the `index`th item and only
  its three-character marker changes (`[x]` or `[ ]`); whitespace, the rest of the line and the
  line endings (`\r\n`, `\r`, `\n`) are kept byte for byte. Items in nested lists and block
  quotes count; a fence's content does not. `IndexError` when there is no such item. The caller
  validates and saves the result (and its own search text) in its own endpoint.
- **`to_plain_text(markdown)`, `normalize_for_search(text)`, `search_text(markdown)`.** Plain text
  keeps the text of paragraphs, headings, code (inline and blocks), link text (a bare URL is its
  own text), image alt text and the literal `#1234` of a reference; it drops emphasis and heading
  marks, checklist boxes, link destinations and fence markers. Paragraphs and list items end in a
  newline, other blocks (headings, quotes, lists, code blocks, rules) are separated by one space.
  `normalize_for_search` is NFKD, characters with a combining class (`unicodedata.combining`,
  the accents NFKD splits off Latin, Greek, Cyrillic ...) dropped, `casefold`, everything that is
  not a letter, number, mark (categories L, N, M, any script) or whitespace turned into a space,
  whitespace collapsed: `Cão, Ação & Coração!` is `cao acao coracao`. Marks with combining class 0
  (the vowel signs of Devanagari, Bengali, Thai ...) stay, so `किताब` is one word, not three
  fragments; a nukta or virama has a class and goes with the accents (`पढ़ो` is `पढो`, on the
  stored text and the query alike, so matching is unaffected; so is NFKD splitting voiced
  Japanese kana, `ガ` -> `カ`). `search_text` is the two
  in a row, what the TODO app stores next to every Markdown column.
- **Sanitiser.** The renderer's output goes through `nh3.clean` with an explicit allow-list, and
  only then `mark_safe`: tags `p br strong em code pre h1`-`h6 ul ol li input blockquote hr a`;
  attributes `a: href target rel class`, `code: class`, `input: type checked disabled class
  data-index`, `ol: start`, `li: class`; URL schemes `http`, `https`, `mailto`; `link_rel=None`
  (the renderer sets `rel`). A consequence: the plugin's `contains-task-list` class on `ul`/`ol`
  does not survive (style `li.task-list-item`). nh3 writes boolean attributes as `disabled=""`.
- **One parser per thread** (`parser.get_parser`): `linkify-it-py` keeps match state on the
  instance, so a shared parser is not thread-safe under a threaded gunicorn worker.
- **Tests:** `apps/core/tests/test_markdown.py`.

### Rate limiting

`apps.core.ratelimit` (issue #53) is a small, in-house fixed-window limiter, not
`django-ratelimit`: this project's endpoints are a mix of plain sync Django views, async ninja
routers (`apps/qr_code/api/qrcode.py`, the `/go/<code>` redirect), and ninja routers whose
parameters are only resolved *inside* django-ninja's own request pipeline (so a decorator wrapping
the registered view function never actually sees the parsed payload before django-ninja's own
signature introspection runs) -- a plain function call at the top of a view composes with all
three without fighting any of that, whereas a decorator-based library would need different
integration paths for each. Also lives in `core` for the same reason `apps.core.services.email_verification`
does: everyone can import it, and `apps.core.services.client_ip.client_ip` (the trusted client-IP
reader every per-IP rule uses, moved here from `file_transfer` for this issue) needs the same reach.

- **`hit(key, rule)`** counts one hit against `key` under a named rule in `settings.RATELIMIT_RULES`
  (`{name: (limit, window_seconds)}`) and returns a `RateLimitResult` (`allowed`, `remaining`,
  `retry_after`); **`peek(key, rule)`** reports the same thing *without* counting the call -- for a
  caller that must decide whether to even attempt something sensitive (`authenticate()`) before
  recording a hit for it (see "Login" below). Fixed-window, keyed by a per-`(rule, key,
  time_bucket)` HMAC-SHA256 hash (`SECRET_KEY`-keyed, matching `email_verification`'s own digest)
  -- never the raw key -- so a long value (an email) can't overflow a storage column and nothing
  identifying ever sits in the cache/table in the clear. See `apps/core/ratelimit/limiter.py`'s
  docstring for the counting scheme in full.
- **Two storage backends** (`settings.RATELIMIT_STORAGE`, code review of the first version of this
  issue): `'db'` (local/prod's default, and pytest's, when `CACHE_URL` isn't set) -- a dedicated
  model, `apps.core.models.RateLimitCounter`, one row per bucket, incremented with a single atomic
  upsert (`INSERT ... ON CONFLICT ("key") DO UPDATE SET "count" = "count" + 1 RETURNING "count"`,
  raw SQL through `connection.cursor()`; Postgres and SQLite >= 3.35 both support `RETURNING` on an
  upsert). `apps.core.jobs.purge_expired_rate_limit_counters` (an hourly scheduler job, like
  `purge_old_email_verifications`) deletes rows whose window has passed -- the DB path's stand-in
  for a cache entry's own TTL expiring. `'cache'` (when `CACHE_URL` is set) -- the `'ratelimit'`
  `RedisCache` alias, `cache.add` then `cache.incr`; `LocMemCache` under pytest when a test opts
  into this path with `override_settings(RATELIMIT_STORAGE='cache')`, to keep it covered too. The
  DB path replaced an original `DatabaseCache`-backed design with two bugs, both now covered by
  `apps/core/tests/test_ratelimit.py`: `DatabaseCache.incr` falls back to a plain `get`-then-`set`
  at the cache's *default* timeout once a bucket's second hit lands, silently shortening any window
  over 5 minutes; and its `MAX_ENTRIES` culling could evict a live, unrelated counter under
  ordinary traffic. `RedisCache`/`LocMemCache` never had either problem (`INCR`/`incr` are atomic
  and preserve the key's TTL) -- only `DatabaseCache` needed replacing, and only for that reason.
  `hit_ip(request, rule)` / `hit_user(user, rule)` / `hit_value(str, rule)` /
  `hit_ip_and_value(request, str, rule)` are the key shapes call sites need (IP, authenticated
  user, an arbitrary string like an email or a transfer slug, and the combination of the two);
  `peek_value` is `hit_value`'s read-only counterpart; `ahit_ip` / `ahit_value` are the async
  equivalents (thread the same `hit()` through `sync_to_async`, needed because the DB storage path
  touches the DB connection, which Django forbids calling straight from an async context).
- **Trusted proxy** (issue #53 code review): `apps.core.services.client_ip.client_ip` only honours
  `X-Real-IP` when `REMOTE_ADDR` -- the real TCP peer -- is itself in `settings.TRUSTED_PROXIES`
  (env var, IPs/CIDRs, default loopback + RFC 1918 + `fc00::/7`); otherwise, or when the header
  fails to parse, it falls back to `REMOTE_ADDR` -- never `None` (which every per-IP rule would
  read as *unlimited*). This is what makes trusting the header safe at all: our nginx reaches
  gunicorn over a private Docker bridge address, so **gunicorn must only ever be published on an
  internal interface in production**, never a public one directly.
- **IPv6**: per-IP keys collapse a real IPv6 address to its /64 (the block size most ISPs hand one
  customer) and unwrap an IPv4-mapped address to its plain IPv4 form first (`apps.core.ratelimit.keys`)
  -- otherwise a host that merely rotates within its own /64, or presents its IPv4 address in
  mapped form, would get a fresh budget for free.
- **Fails open, explicitly**: a storage error (a Redis outage, or anything else unexpected from
  either backend) is caught, logged with `logger.exception`, and treated as unlimited -- every
  limit here is headroom against abuse, and an outage turning into a site-wide 500 on every
  rate-limited view is a worse failure mode than letting requests through unmetered for a while.
  Every over-limit result also logs `logger.info` with the rule name (never the key) so 429 rates
  are visible in ordinary log monitoring.
- **`RATELIMIT_ENABLE`** is the project-wide kill switch (env var, default on in local/prod, off
  under pytest) -- tests that exercise a limit turn it on with the `settings` fixture; the DB
  storage path needs no special test cleanup (each test's own DB transaction rolls it back), and
  `conftest.py`'s autouse `_clear_ratelimit_cache` fixture still clears the `'ratelimit'` cache
  alias for tests that opt into the cache storage path. A test that makes two requests against a
  limit per fixed window, or asserts on `Retry-After` / `retry_message`, uses the root
  `conftest.py`'s `ratelimit_clock` fixture (freezes the limiter's own clock 1,000 s into an hour,
  `advance()` to move it): windows are aligned to the wall clock, so with the real one such a test
  fails whenever it runs within a window length of a boundary.
- **Responses**: ninja endpoints call `ratelimit.enforce(result)`, which raises `RateLimitExceeded`
  -- one exception handler in `config/api.py` turns that into `{"detail": ...}` with a
  `Retry-After` header for every router. Plain/HTMX views call `ratelimit.web_response(request,
  result)` (or `.htmx_response`/`.page_response` directly) -- `core/base.html`'s `htmx-config` swaps
  429 like 422, so a partial actually renders into the page rather than htmx discarding it as an
  error response. `register_page`/`forgot_password_page` (issue #52) both call
  `ratelimit.web_response` directly, retargeting the 429 partial onto their own message element,
  the same as every other rate-limited HTMX form view -- there's no client-side JS reading a
  JSON `data.detail` on these pages anymore.
- **Login and other password-style checks are throttled, never locked out** (issue #53 code
  review; see `apps.accounts.services.login_throttle`'s module docstring for the full reasoning):
  a single per-account rule that counts every attempt lets anyone who merely knows a victim's email
  lock them out by submitting it with wrong passwords from anywhere. Login instead splits into
  `LOGIN_ACCOUNT_IP` (strict, per (email, IP), every attempt) and `LOGIN_ACCOUNT` (looser, per
  email across every IP, but counting only *failed* `authenticate()` calls -- checked with `peek`
  before authenticating, recorded with `hit` only once it returns `None`) -- shared between the
  session view and `POST /api/auth/login` so one surface can't double the other's budget.
  `file_transfer`'s `FT_UNLOCK_TRANSFER` (a transfer's download password) gets the same
  failed-attempts-only treatment (`FT_UNLOCK_IP` stays strict); `forgot-password` gets a strict
  `FORGOT_PASSWORD_EMAIL_IP` paired with a looser, cross-IP `FORGOT_PASSWORD_EMAIL` (there's no
  authenticate-style outcome there to gate a failed-only counter on, so it's a flat cap instead,
  but still needs many different IPs to exhaust rather than a handful of requests from one).
- **The rules** (`settings.RATELIMIT_RULES`, one dict, each entry commented with its reasoning):
  login (as above), `GOOGLE_TOKEN_IP` (`POST /api/auth/google`, issue #251, per IP, charged before the
  token is verified), signup (plus `SIGNUP_CAPTCHA_IP` and the per-address limits on the email an
  existing address gets, `SIGNUP_EXISTING_EMAIL` and `SIGNUP_EXISTING_EMAIL_DAY`, see "Auth"), `ACCOUNT_EMAIL_CHANGE_USER` (email changes through
  `PUT /api/account`, per user), `ACCOUNT_TIMEZONE_USER` (the browser's time zone detection, 10/hour per
  user, see "Auth" > "Time zone"), `REFRESH_USER` (`POST /api/auth/refresh`, 60/hour per user, see "Auth"), forgot-password (as above,
  and its response shape never changes so existence still isn't leaked), resend-confirmation, `CONFIRM_EMAIL_IP` (the confirming POST of the emailed link, per IP, generous), QR preview/create (per user, shared between
  the web editor and `/api/qr/`), the `/go/<code>` redirect (per IP,
  generous, charged *before* the code lookup so made-up codes spend the budget too -- over the limit
  a known code still redirects, only the scan-count write is skipped, protecting
  `QRCode.scan_count`'s accuracy under a shared-IP/NAT burst rather than shedding load, and an
  unknown one is still a 404, never a 429, since a real visitor must never see an error just
  because someone else scanned the same code), `BILLING_USAGE_USER` (the credit usage report, 60/min per user, see "Credit usage report"), `QR_SHARE_VIEW_IP`, `QR_SHARE_IMAGE_IP`, `QR_SHARE_USER`, `QR_SHARE_EMAIL_USER`, `QR_SHARE_REPORT_IP` and `QR_SHARE_REPORT_CODE` (sharing a QR
  code, issue #5: the public `/q/<code>` page and, on its own looser rule, its image and download, per IP, charged before the lookup like `/go/`'s, but
  over them a plain 429 page; the owner's share dialog per user, creating and editing only, validated first and charged after, **revoking is never rate limited**; and `QR_SHARE_EMAIL_USER`, 30 an hour per user, **one hit per email queued**, the same shape as
  `FT_RECIPIENT_EMAIL_USER`; the report form of the public page, `QR_SHARE_REPORT_IP` (5 an hour per IP, every submission, charged first) and the looser
  per-QR-code `QR_SHARE_REPORT_CODE` (20 an hour, *peeked* before a report is tried and hit only once one was created), the shape of Notes' `NOTES_REPORT_*`;
  see "QR code specifics" > "Sharing"), and every file_transfer surface called
  out in issue #53 (anonymous upload/confirm endpoints, logged-in uploads, the download page,
  password attempts on it -- per IP *and* per transfer, so brute-forcing one transfer is throttled
  even from many IPs -- and the manage link), plus abuse reports (issue #59: `FT_REPORT_IP` strict
  per IP, `FT_REPORT_TRANSFER` a looser per-transfer ceiling, same split reasoning as the download
  password), and `FT_RECIPIENT_EMAIL_USER` (30/hour per user: "Resend" and "Add recipients" on an
  existing transfer, web and `/api/ft/` sharing one budget; a file request's invites and resends spend
  it too, see "File requests"). It is charged **one hit per email
  queued** (a resend is 1, an add is one per new address), so 30 is the most such emails an account
  sends an hour, not calls. The charge is a `charge=` callback
  (`services.actions.charge_recipient_emails`, bound to the user by the dashboard view and the API
  endpoint) that `add_recipients` / `resend_recipient_email` call only after every other check
  (actionable, held, blocked, address format and recipient cap, cooldown, "anything new") and
  before anything is created or queued: a refusal costs no budget, and a call that does not fit
  the budget emails nobody (a `RateLimitExceeded` whose message says "try again in N minutes",
  built by `ratelimit.retry_message`; the htmx 429 re-renders the dashboard row with it rather
  than replacing it). So a held transfer is a 409 (422 on the web) even when the budget is spent.
  The budget bounds how much one account sends, not at whom: `services.actions.RESEND_COOLDOWN`
  (10 min) refuses a resend (a `ValidationError`, 422/400) while the recipient's `last_sent_at`
  (set by the initial send, an add and every resend) is newer, so one address gets at most 6 an
  hour from a resend. `limits.validate_recipients` also checks the address format now (the JWT API
  passed raw strings through). `LOGIN_IP` (20/5 min) and `SIGNUP_IP` (5/hour) can
  still legitimately bite a shared NAT/CGNAT/office IP; the `logger.info` above is there so that's
  visible if it becomes a real complaint, rather than tuned blind up front.
  W-9 Tracker's rules (issue #360) are `W9_UPLOAD_USER`, `W9_UPLOAD_COMPLETE_USER`, `W9_DOWNLOAD_USER`, `W9_REPROCESS_USER`,
  `W9_EDIT_USER` (accounting contacts), `W9_SEND_USER` (30/hour, **one hit per email queued**, the `QR_SHARE_EMAIL_USER`
  shape: peeked, so a request that does not fit emails nobody) and, for the public page of a share, the per-IP
  `W9_SHARE_VIEW_IP`, `W9_SHARE_CODE_IP` (30/hour: one accounting office behind a NAT), `W9_SHARE_VERIFY_IP`,
  `W9_SHARE_DOWNLOAD_IP` and `W9_SHARE_ZIP_IP`, charged before the lookup, plus two **failures-only** caps per share on
  checking a code, `W9_SHARE_VERIFY_SHARE_EMAIL_DAY` (20 a day per share and typed address) and `W9_SHARE_VERIFY_SHARE_DAY`
  (100 a day per share), peeked before and hit only on a failure like `LOGIN_OTP_VERIFY_EMAIL_DAY` (the arithmetic is in
  the `RATELIMIT_RULES` comment); see "W-9 Tracker" > "Sending W-9s to accounting".
  W-9 exports (phase 5c) are `W9_EXPORT_FILES_USER` (5/hour), `W9_EXPORT_DIALOG_USER` (30/min), `W9_EXPORT_DOWNLOAD_USER`
  (60/min) and `W9_EXPORT_CSV_USER` (10/min), To-do's `TODO_EXPORT_*` shape (see "W-9 Tracker" > "Exports").
  Asking a vendor for a W-9 (phase 5b) adds `W9_REQUEST_USER` (30/hour per user: **one hit for the request plus one per email
  queued**, peeked first), and the per-IP `W9_REQUEST_VIEW_IP` (120/min, before the lookup, on the vendor's page and both its
  endpoints) and `W9_REQUEST_UPLOAD_IP` (20/hour, on starting an upload, after the lookup and the file checks); see "W-9 Tracker" >
  "Requesting a W-9 from a vendor".
- **The per-email-address-per-day cap** on email verification (`EMAIL_VERIFICATION_START_EMAIL`) is
  enforced once, centrally, inside `apps.core.services.email_verification.start` itself (raising
  `EmailVerificationRateLimited`) rather than by each caller, within a caller-supplied
  `rate_limit_group` (`start`'s parameter, default: `purpose` itself -- issue #53 code review: a
  single cap shared unconditionally across *every* purpose would let one app's flows starve
  another's, e.g. an anonymous file_transfer send burning through a victim's budget and blocking
  their own signup confirmation). `accounts` needs no override (its one purpose is already shared
  across signup/resend/email-change). `file_transfer` gives every transfer's confirmation its own
  `purpose` (so one transfer's resend cooldown/guess limit can't interfere with another's) but
  passes one shared `rate_limit_group` (`anon_emails.PURPOSE`) across all of them, so the daily cap
  still closes the cross-transfer gap this was built for -- see `start`'s docstring for why a
  per-endpoint IP limit alone can't (issue #55 phase 2's per-transfer verification purpose means
  `file_transfer` has no per-address cooldown across different transfers at all).
  `accounts.services.email_confirmation.send_confirmation_email` and
  `file_transfer.views.anonymous`'s confirm views both catch and swallow/surface it like the
  existing `ResendTooSoon`.
- **nginx** (issues #119, #170): a coarse per-IP `limit_req` sits in front of the whole site as
  defense-in-depth below the application layer. It is configured in the separate `infra` repo
  (`apps/ziptrigo-apps/nginx.conf`, both `app.ziptrigo.com` and `app-staging.ziptrigo.com`), not
  here, and is described here as designed, not as deployed (check the issue's checkboxes). Per
  environment there are two zones, routed by a pair of `map`s on the raw `$request_uri` (what
  gunicorn receives; `$uri` is normalized, so it would let `/x/../go/abc` pass for a short link):
  the main zone (`ziptrigo_apps_prod` / `_staging`, keyed on `$binary_remote_addr` -- the visitor,
  since both HTTPS server blocks include `cloudflare-realip.conf` -- for everything except the short
  link shapes below) at 20 r/s with `burst=100 nodelay`, and **short links on their own looser
  zone** (`ziptrigo_apps_go_prod` / `_staging`, 50 r/s, `burst=500`; the `go` in the name is
  historical, it now serves `/s/` too) instead of an exemption: a scan burst from one NAT address is
  sized to stay well inside it, so a crowd does not see an error, the same reason the app itself
  never refuses the redirect, but a flood of made-up codes (one lookup each, which the app's own
  rule does not shed: an unknown code over its limit is still looked up and 404s) is still shed. The
  short link shapes are Django's routes read off the raw URI, each followed by the end or a query
  string: QR's `/go/<code>` (`^go/(?P<short_code>[^/]+)/?$`) and, since issue #170, Short URLs'
  `/s/<code>`, `/s/<code>+` and `/s/<code>/unlock` (`apps/short_url/redirect_urls.py`: code
  `[A-Za-z0-9_-]+`, an optional trailing slash). The "a crowd never sees an error" reasoning covers
  the redirects and `GET /s/<code>/unlock` (the form, which a scan of a password-protected link
  reaches through its 302): the app answers those whatever the load (over `SU_REDIRECT_IP` it only
  skips recording the click, and for a link with `max_clicks` still writes the counter, without the
  event). The preview (`SU_PREVIEW_IP`, 60/min, a plain 429) and `POST /s/<code>/unlock`
  (`SU_PASSWORD_IP`, 15 per 10 min) have much stricter per-IP limits of their own in the app, so for
  those the zone is only a ceiling. Dot-segment, percent-encoded, `/go/a/b/c` and `/s/a/b/c` paths
  are counted by the main zone, and so is `/s/<code>/report` (a form POST that the app limits
  strictly per IP, `SU_REPORT_IP`). The numbers are far above ordinary use (the receipts list polls
  every 3 s, htmx search per keystroke pause, upload JSON calls), so the app's own limits above
  remain the real ones. Over the limit nginx answers **429** with a short plain-text body and
  `Retry-After: 1`, not the app's JSON or htmx partial: `core/base.html`'s `htmx-config` swaps 429,
  so an htmx request rejected by nginx swaps that text into its target, acceptable during a flood.
  nginx keys IPv6 on the full /128, unlike the app's /64. Presigned S3 uploads never reach nginx at
  all. Nothing in this repo depends on it.

### API

`config/api.py` builds one `NinjaAPI`; each app exposes a `router` from its `api` module/package
and is mounted under its prefix (`/api/` for accounts, `/api/billing/` (also `GET /api/billing/usage`, see "Credit usage report"), `/api/qr/`, `/api/ft/` for
file_transfer, `/api/receipts/` for receipts, `/api/s/` for short_url, described under "Short URLs"
above, including how it handles credits for a client with no one to confirm with, `/api/todo/`
for the To-do app, described just below and under "To-do" > "API and CLI", `/api/time/` for World Time,
described under "World Time" > "API and CLI", and `/api/notes/` for Notes,
described under "Notes" > "API and CLI"; `/api/qr/` also has the share-link endpoints, see "QR code
specifics" > "Sharing"). Docs at `/api/docs`. **Schema class names are unique across
the whole API**: the OpenAPI document keys a component by class name alone, so two apps' classes with
one name silently replace each other in the spec. A new schema that would clash takes the app's name as
a prefix (`NoteLinkSchema`, `NoteFilterSchema`; `apps/notes/tests/test_api_wiring.py` fails on a Notes
class that shares a name with another app's). Receipts and To-do already share `FileUrlSchema`,
`InboxSchema`, `UploadStartSchema` and `UploadTicketSchema`, which the spec lists once: a known
wart, not fixed here.

**OpenAPI document** (issue #254). `docs/openapi.yml` is the API spec (OpenAPI 3.1, what Django
Ninja emits) committed for clients other than the website: the Android app, the CLIs, anyone
building against the API. `inv api generate` (`admin/api.py`) writes it from `config/api.py`'s
`NinjaAPI`, with Ninja's key order, no line wrapping (a change is a small diff) and a "do not edit"
header. **Its version is `config/api_version.py`'s `API_VERSION`**, which `NinjaAPI(version=...)`
also reads, so `/api/docs` and the file agree. The command compares the backend's spec with the
committed file, ignoring `info.version`: **unchanged, it writes nothing; changed, it raises the
version** (`--bump minor` by default, `major` for a breaking change, `patch` for wording only),
rewriting the one `API_VERSION = '...'` line and the file. The very first file kept `1.0.0`.
`--check` writes nothing and exits 1 when the file is out of date. `apps/core/tests/
test_openapi_doc.py` runs in CI and fails while the committed file differs from the backend or its
version from `API_VERSION`; its message says to run `inv api generate`. JSON is served live at
`/api/openapi.json`. No `servers:` block: a client sets its own base URL (the paths start with
`/api/`). Each app's router sets a tag (accounts' two sub-routers: `Authentication` and
`Account`); the spec's top-level `tags` list, `TAGS` in `config/api.py` (passed as
`openapi_extra`), gives the groups their order and a description each, and the same test fails
when a router uses a tag that isn't in it, so **a new app's router adds its tag to `TAGS`**.
Tests of the command: `admin/tests/test_api.py`.

`apps/file_transfer/api/` also has the file request endpoints (`/api/ft/requests`, issue #306): see "File requests".

`apps/file_transfer/api/` (issue #55 phase 3) is JWT-only (logged-in users; anonymous sending stays
web-only) and mirrors the web send/dashboard flow endpoint-for-endpoint, calling the exact same
`apps.file_transfer.services` functions the views do: create a draft (`POST /transfers/`), add/
presign/resume/complete/remove a file (`.../files/...`, see "Resumable uploads" below), finalize
with the send options (`POST /transfers/{id}/send`), list (`?filter=active|ended|all` +
`limit`/`offset` pagination), get, update (`PATCH`, partial -- only fields present in the body are
applied, via `payload.dict(exclude_unset=True)`), delete, add recipients and resend one's email.
`GET /transfers/{id}` (unlike the list endpoint) also returns a still-in-progress draft, since a
caller that already knows a specific id needs that to resume an interrupted upload. Its two
endpoint modules (`transfers.py`, `files.py`) share one `Router` instance from `router.py` rather
than nesting sub-routers, since `Router.add_router` only takes a static prefix and can't express a
nested path parameter like `/transfers/{id}/files/...`. `TransferSchema.recipients` is a list of
`{id, email, last_sent_at}` objects (not bare email strings), so a caller can resend to one without
a separate lookup (`POST /transfers/{id}/recipients/{recipient_id}/resend`, `admin/filetransfer.py
resend`). Status codes: 400 for a service `ValidationError` (including a malformed `PATCH` --
`expiry_date` without `expiry_choice`, or `?filter=` outside `active`/`ended`/`all`; an `expiry_date`
with no UTC offset is read in `TIME_ZONE` by `resolve_expiry`, not a 500; a date alone, `2027-12-31`, means the end of that day like the web date picker -- `schemas.transfer.ExpiryDate`), **402** for
`InsufficientCreditsError` (a documented choice over 400 -- the request is well-formed, the account
just can't cover it right now), 404 for another user's transfer (never 403, so it doesn't confirm
the id exists), 429 via the site-wide rate-limit handler (`FT_UPLOAD_USER`, same rule and budget as
the web upload endpoints, applied per user -- including `POST /transfers/`, which also reuses the
caller's existing empty draft rather than creating a fresh one per call, same as
`get_or_create_draft`). `PATCH /transfers/{id}` applies its one-service-call-per-field updates
inside `transaction.atomic()` (as does the dashboard's own combined settings form,
`views.dashboard.update_settings`), so a later field failing can't leave an earlier one committed.

`apps/receipts/api/` (issue #98 phase 4; `/api/receipts/`) is JWT-only like the file_transfer one
(router-level `auth=JWTAuth()` in `api/router.py`, so no endpoint can be added without it; endpoint
modules `receipts.py`, `uploads.py`, `export.py`, `exports.py`, `categories.py`, `vendors.py`, `inbox.py`
share that one `Router`; schemas in `apps/receipts/schemas/`) and calls the exact same
`apps.receipts.services` the web views do. Paths are relative to the mount, so the list is
`/api/receipts/receipts`: `GET /receipts` (`status` -- one or several comma-separated, plus the
`in_progress` shorthand for the three in-flight ones --, `category` an id or `none`, `vendor` a
vendor id (an id that isn't the caller's matches nothing, like an unknown category id), `q`,
`date_from`/`date_to` on `receipt_date`, `sort`, `duplicates`, `trashed` to list the Trash, `limit`
1-100 default 20 / `offset`, answering `{count, limit, offset, results}` like the ft list),
`GET|PATCH|DELETE /receipts/{id}` (`GET` also returns a trashed receipt; `PATCH` is partial via
`payload.dict(exclude_unset=True)`, an explicit `null` clears a field -- unlike `PATCH /inbox`,
where `null` means unchanged -- and both update schemas are `extra='forbid'`, so an unknown key such
as `status` or a typo is a 422, never a silent no-op; `DELETE` moves to the Trash and answers 204,
idempotently), `POST /receipts/{id}/restore|reprocess|dismiss-duplicate`, `GET
/receipts/{id}/file?disposition= attachment|inline` (a JSON `{url, disposition, filename,
expires_in}` with a short-lived presigned URL -- never a redirect, never the S3 key; `filename` is
`services.file_name`, the very name the URL downloads under, so an email body is
`email.html`/`email.txt`, not empty), `POST /uploads` (`{filename, size, content_type?,
checksum_sha256}` -> 201 `{receipt_id, url, headers, expires_in}`, the receipt's `source` being
`api`) and `POST /uploads/{id}/complete` (idempotent; answers the receipt), `GET /export.csv` (same
filters, a streamed `text/csv`; filters are validated before streaming starts so a bad one is a 400
and not a broken download, and before `RECEIPTS_EXPORT_USER` is charged so it costs no budget -- the
web export parses its lenient filters before charging too, to keep the two in step; it takes
`vendor=` too), the **file export endpoints** (issue #315, `api/exports.py`, `schemas/export.py`, every
class `ReceiptExport...`; the same services and rate-limit budgets as the web's "Download files", no rule of
its own; see "Receipts" > "Exports"): `POST /exports/quote` (the list's filters -- `status`, `category`,
`vendor`, `q`, `date_from`, `date_to`, `duplicates`, as body fields, dates hand-parsed so a bad one is a 400 --
plus `layout` = `year_vendor` (default) or `vendor_year`; answers `{file_count, total_bytes, part_count,
price_per_file, cost, balance, affordable, frozen, retention_days, part_bytes}`, writes and charges nothing,
spends `RECEIPTS_EXPORT_DIALOG_USER` after the body is validated), `POST /exports` (the same body and
`expected_cost`; 201 with the export; **`expected_cost` is the confirmed total: a different cost is a 409 whose
detail names the real one and says to send `expected_cost=N`, nothing charged; left out, it is accepted
whatever it costs**, like Short URLs and Notes), `GET /exports` (`limit`/`offset`, `{count, limit, offset,
results}`, newest first, deleted ones left out, the parts of the whole page in one query), `GET /exports/{id}`
(`status` `building|ready|failed|expired`, `layout`, `filters` `{summary, params}`, counts and sizes,
`price_per_file`, `charged_credits`, `refunded_credits`, `skipped_count`, `parts` `[{number, filename,
size_bytes, file_count, built}]` -- empty for a failed or expired one --, `created_at`, `ready_at`,
`expires_at`; a deleted one is a 404), `GET /exports/{id}/parts/{number}/url` (`{url, filename, size_bytes,
expires_in}`: a presigned GET to fetch **without** the `Authorization` header, never the key) and `DELETE
/exports/{id}` (204, no refund). Registered literal-first (`/exports/quote` before `/exports/{id}`).
Statuses: **400** a bad layout, filter or date, nothing to export, an export that is not ready (a part's URL);
**402** frozen account or too few credits; **404** another user's or a deleted export, or a part number the
export doesn't have (a ready export's built parts only); **409** another export being prepared (one at a time),
a changed cost (`ExportCostChangedError`) and deleting one still being built (all mapped in
`common.mapped_errors`, before the generic 400); **429** the shared rules. **A refused request spends none of its
budget**: `POST /exports` runs `check_export` (the frozen account, one at a time, an empty selection, a changed
cost, the balance) *before* charging `RECEIPTS_EXPORT_FILES_USER` and hands its `Prepared` to `create_export`
(the list is read once). **That read is bounded too**: `RECEIPTS_EXPORT_DIALOG_USER` is *peeked* first (429
over it, nothing read) and *hit* when `check_export` refuses (the refusal read the whole list), so a client
can't loop a wrong `expected_cost` for free reads; `RECEIPTS_EXPORT_FILES_USER` is *peeked* there too (a request
it would refuse reads nothing, spends nothing, so a user over it can't loop whole-list reads) and *hit* after
the check, for the race; the website's confirm (`views/exports.py::_confirm`) does
the same. A part's URL is made by `services.part_download` (which returns the part too; a part the export
doesn't have is `ExportPartMissingError`, mapped to 404 in `mapped_errors`, the frozen 402 coming first)
before `RECEIPTS_EXPORT_DOWNLOAD_USER` is charged, and the export is looked up first. `GET|POST /categories`, `POST /categories/reorder` (`{ids}`),
`PATCH|DELETE /categories/{id}`, the **vendor endpoints** (issue #123, `api/vendors.py`; the same
`services.vendors` the Vendors page calls, with no new rate-limit rule, like categories):
`GET /vendors` (`status=all|to_vet|vetted`, `q` over names and alias names, `limit`/`offset`,
`{count, limit, offset, results}`; ordered by name), `GET|PATCH|DELETE /vendors/{id}` and
`POST /vendors/merge` (`{keep, merge: [ids]}`, answers the kept vendor). A vendor is `{id, name,
vetted, vetted_at, aliases, receipt_count, trashed_count, last_receipt_date}`: `aliases` are the
*other* names it is known by (names only, oldest first; `services.with_alias_names`), and the
counts are the Vendors page's -- `receipt_count` and `last_receipt_date` over **live** receipts,
`trashed_count` the ones in the Trash (the page shows them as "+N in Trash"; a vendor is
deletable only when both are 0). `PATCH` takes `name` and/or `vetted` (`extra='forbid'`, so an
unknown key is a 422; an explicit `null` means unchanged, as in `PATCH /inbox`): a `name` renames
through `rename_vendor` and, like the web dialog, leaves the vendor vetted unless the same body
says `"vetted": false`; `vetted` alone calls `set_vetted`. A rename another vendor's name or key
clashes with is a **409** `{detail, conflicting_vendor_id, conflicting_vendor_name}` (declared as
the 409 response of the operation, from `VendorNameTaken.other`; nothing is changed) so a client
can offer `POST /vendors/merge`. `DELETE` answers 204, or a 400 when the vendor still has receipts
(live or trashed) with the service's "merge it instead" message. In `merge`, a repeated id or
`keep` itself is ignored, no other id is a 400 (`Choose at least two vendors to merge.`), and one
that isn't the caller's (including `keep`) is a 404 before anything is merged; `merge` holds at
most `MAX_MERGE_IDS` (100, `schemas/vendor.py`) ids, a longer list is a 422, so one request can't
lock an unbounded set of vendors in a single transaction. A vendor deleted between the ownership
check and the service call (merged away or deleted from another tab; `rename_vendor` re-reads the
row under its lock) is a 404 too, not a 500 (`_vendor_errors` in `api/vendors.py`); the check
itself is a plain lookup, and the statistics and alias names are built only for the response.
`GET|PATCH /inbox` (address, `sender_allowlist`, `default_currency`, the latest
`forwarding_confirmation` of the last 7 days via `services.forwarding`, shared with the settings
page) and `POST /inbox/regenerate`. Receipts carry every field of the model except the S3 keys, the
raw AI response and the upload checksum; `amount` is a string with two decimals, `category` is `{id,
name}`, `possible_duplicate_of` an id, `missing_fields` lists which of vendor/amount/receipt date
are unset. A receipt's `vendor` is still the vendor's name; `vendor_id` (`null` while none),
`vendor_vetted` and `vendor_extracted` (what the AI read, before matching) came with issue #123, and
`PATCH /receipts/{id}` takes `vendor_id` next to `vendor`: either moves *that receipt* through
`update_receipt` (so matching, vetting and teaching apply as on the web; but sending the vendor the
receipt already has -- the same `vendor_id` or the same name -- changes nothing, its vetted state
included, so to vet a vendor use `PATCH /vendors/{id}` with `{"vetted": true}`), both at once is a
400 (`vendor_id: Send either vendor or vendor_id, not both.`), `null` clears the vendor, and a
`vendor_id` that isn't the caller's is a **400** (`vendor_id: Unknown vendor.`, like a foreign
`category`: the receipt in the path exists, the value is what is refused), not a 404.
Status codes (`api/common.py`): **400** for a service `ValidationError` (field-keyed ones as
`field: message`, including the daily file cap) or one of the few hand-parsed query parameters
(`date_from`/`date_to` and `disposition`), **422** for everything django-ninja validates itself
before an endpoint runs -- a non-UUID `{receipt_id}`, `limit=abc`, `duplicates=maybe`, a wrongly
typed body field, an unknown `PATCH` key -- whose `detail` is a *list* of `{loc, msg, ...}` rather
than a string (the CLI's `_error_text` flattens it), **402** for
both `AccountFrozenError` (storage unpaid: new uploads, re-runs, `.../file`) and
`InsufficientCreditsError` (a re-run the balance can't cover) -- one documented code, as in the
file_transfer API; reading, listing, editing and exporting stay available while frozen, **404** for
another user's (or an unfinished upload's) receipt, category or vendor (also a foreign id inside a
merge) and never 403, **409** for a vendor rename that clashes with another vendor (above),
**429** from the site-wide `RateLimitExceeded` handler with `Retry-After`. The rate limits are the
web's, so the budgets are shared: `RECEIPTS_UPLOAD_USER` (`POST /uploads`),
`RECEIPTS_UPLOAD_COMPLETE_USER` (`.../complete`), `RECEIPTS_REPROCESS_USER`, `RECEIPTS_EXPORT_USER`
`RECEIPTS_REGENERATE_USER` and, for `GET /reports` (issue #351, receipts by vendor or category: see
"Receipts" > "Reports"), `RECEIPTS_REPORT_USER`.
Where the endpoint looks up a receipt, the lookup (404) comes before its rate limit is charged
(`reprocess`); `POST /uploads/{id}/complete` is the exception and charges
`RECEIPTS_UPLOAD_COMPLETE_USER` first, like the web view. Tests: `apps/receipts/tests/
test_api_*.py` over Django's test client (the real `/api/receipts/...` URLs), helpers in
`tests/api_support.py`.

`apps/todo/api/` (issue #187; `/api/todo/`) is JWT-only like the receipts one (router-level
`auth=JWTAuth()` in `api/router.py`; endpoint modules `tasks.py`, `labels.py`, `comments.py`,
`reminders.py`, `attachments.py`, `filters.py`, `settings.py`, `parse.py`, `exports.py` share that one `Router`;
schemas in `apps/todo/schemas/`) and calls the exact same `apps.todo.services` the web views do,
adding no rule of its own. A task is addressed by its **number** (`/tasks/{number}`), everything
else by its UUID. **Version 2 of the API (issue #275, `docs/openapi.yml` 2.0.0) is a breaking
change** of this router: `completed_at` is `closed_at`, `view=completed` is `view=closed`,
`include_completed` is `include_closed` (the old name is a 400), and `complete` / `uncomplete` are gone
for `close` / `reopen` (the two old routes stay only to answer **410**; see "To-do" > "API and CLI").
**Version 2.1 (issue #284, 2.1.0) is additive** (the Android app's parity with the website: `dir`, comment
files, recent emails, filter counts, blocker suggestions, search snippets, the credit balance, and a task's
`offers_stop_repeating` plus `recurrence.open_occurrences`: the web's `Task.offers_stop_repeating` read from
the same `open_occurrences` annotation that `decorated` adds, `false` for a closed, trashed or
non-repeating task, and `DELETE /tasks/{number}?stop_recurrence=true`, the web's "Also stop repeating": trash and end the
running rule in one transaction for one `TODO_EDIT_USER` charge, ignored for a task that doesn't repeat; 2.1.0 is not released, so these joined it; see "To-do" >
"API and CLI"). Endpoints, relative to the mount: `GET /tasks` (`view`, `q`,
`mode`, `include_closed`, `resolution`, `state`, `priority`, `label`, `date_range`/`date_from`/
`date_to`, `sort`, `dir`, `parent`, `limit` 1-100 default 50, `offset`; `{count, limit, offset, results}`),
`POST /tasks` (201),
`GET|PATCH|DELETE /tasks/{number}` (`DELETE` moves to the Trash, 204, idempotent, optional `stop_recurrence`; `GET` also returns
a trashed task, with its uploaded `attachments` and `referenced_by`), `POST /tasks/{number}/` with
`close`, `reopen`, `resolution`, `state`, `restore`, `delete-forever`, `postpone`, `checklist`,
`recurrence/stop`, `POST|DELETE /tasks/{number}/blockers[/{blocker_number}]`, `GET /tasks/{number}/blockers/suggest`,
`GET /tasks/{number}/activity`,
`POST /tasks/reschedule-overdue` and `POST /tasks/reorder` (both `{count}`), labels (`GET|POST
/labels`, `PATCH|DELETE /labels/{id}`, `POST /labels/reorder`), comments
(`GET|POST /tasks/{number}/comments`, `PATCH|DELETE .../comments/{id}`, `POST .../restore`, `GET
.../history`), reminders (`POST /tasks/{number}/reminders`, `PATCH|DELETE .../reminders/{id}`,
`GET /reminders/history`, optionally `?task=<number>` for one task's deliveries), attachments (`POST /tasks/{number}/attachments`, `POST
.../attachments/{id}/complete`, `POST /attachments/{id}/cancel`, `POST /attachments/{id}/discard`, `GET /attachments/{id}/url`,
`PATCH /attachments/{id}` (rename, `{filename}` without the extension; OpenAPI 2.19.0), `DELETE /attachments/{id}`), saved
filters (`GET|POST /filters`, `GET /filters/counts`, `PATCH|DELETE /filters/{id}`, `POST /filters/reorder`, `GET
/filters/{id}/tasks`), `GET|PATCH /settings`, `GET /inbox`, `POST /inbox/regenerate` and `POST
/parse`. Status codes (`api/common.py`): **400** a service `ValidationError` (`field: message`, a
message that belongs to no field plain) or a hand-read query parameter (`view`, `mode`, `sort`,
`priority`, `label`, `date_range`, `date_from`/`date_to`, `disposition`); **402**
`InsufficientCreditsError` and `AccountFrozenError`; **404** another user's task, label, comment,
reminder, attachment or filter (never 403), also `delete-forever` of a task that isn't in the Trash
(as the web) and an attachment that never completed (except for `cancel` and `DELETE`, which cancel
it); **409** `POST /tasks` while a repeating task's next occurrence is waiting to be paid for,
`{detail, unpaid_task_numbers}` (raised by the service as `TaskCreationBlockedError`, never matched
by its text); **422** ninja's own validation (a malformed number or id, a mistyped field, an unknown
body key: every body schema is `extra='forbid'`; a title over `TITLE_MAX` (500) in `POST /tasks` or
`PATCH`; a reorder list over its cap: 500 tasks or labels, `MAX_SAVED_FILTERS` filters) and an empty
or over-long title for `POST /parse`; **429** from the site handler;
**503** only for a storage failure while deleting an attachment. A reference in a body to something
that isn't the caller's (`labels`, `parent`) is a 400 with the service's own message, like Receipts'
foreign `vendor_id`. The rate limits are the web's, so the budgets are shared: `TODO_CREATE_USER`
(`POST /tasks`), `TODO_EDIT_USER` (every other change; an empty `PATCH`, and deleting or restoring
a comment that already is, spend nothing), `TODO_COMMENT_USER` (adding and editing a comment, and the note of `close` as Won't do),
`TODO_SEARCH_USER` (a `GET /tasks` with `q` or any of `priority`, `label`, `date_range`, and
`GET /filters/{id}/tasks`; charged before the query, so a refused pattern still spends it),
`TODO_PARSE_USER` and `TODO_PARSE_USER_DAY` (`POST /parse` and `parse_title`; peeked first and hit
only when the model is called), `TODO_UPLOAD_USER`, `TODO_UPLOAD_COMPLETE_USER` (charged first),
`TODO_DOWNLOAD_USER` and `TODO_REGENERATE_USER`. **A refused request spends no budget**
(`POST /tasks`, `PATCH /tasks/{number}`, postpone, reorder and the label, comment, reminder, filter
and settings writes check first, as Short URLs' `check_new_link` / `check_update` do, then charge,
then write): the fields, the 409, the cap on open tasks and the balance are told by
`services.check_new_task` / `check_update_task` (no writes, no lock). What only the locked write can
decide still spends one hit: a race for the last task slot or credit, a task trashed or completed
since it was read, a task with subtasks moved under a parent, a subtask given a repeat rule, a
sender allowlist the service refuses, and a `parse_title` reading that then fails the create. The
attachment endpoints keep the web's order (charged before the lookup; `cancel` answers its 400 for a
completed file first). Where the endpoint looks up a task the lookup (404) comes before its limit is
charged. Tests: `apps/todo/tests/test_api_*.py` over Django's test
client (the real `/api/todo/...` URLs), helpers in `tests/api_support.py`.

The **file export endpoints** (issue #326, `api/exports.py`, `schemas/export.py`, every class `TodoExport...`;
OpenAPI 2.16.0; the same services and rate-limit budgets as the web's "Download files" and Export XLSX, no rule of
their own; Receipts' export API without the `layout` and with a created-date range for the filters; see "To-do" >
"Exports"): `POST /exports/quote` (body `date_range` = `any`, `last_15_days`, `last_30_days`, `this_month`,
`this_quarter`, `this_year` or `custom`, with `date_from`/`date_to` as `YYYY-MM-DD`; the `date_range` values are an `enum` in the OpenAPI document, built from `apps.core.date_ranges.DATE_RANGES`, while an unknown one stays the 400; answers `{file_count,
total_bytes, part_count, price_per_file, cost, balance, affordable, frozen, retention_days, part_bytes}`, writes
and charges nothing, spends `TODO_EXPORT_DIALOG_USER` once the range is valid), `POST /exports` (the same body plus
`expected_cost`; 201 with the export, `status: building`; `expected_cost` is the confirmed total: a different cost is a
409 naming the real one, nothing charged, and left out it is accepted whatever it costs), `GET /exports` (`limit`/
`offset`, newest first, deleted ones left out, the parts of the page in one query), `GET /exports/{id}`,
`GET /exports/{id}/parts/{number}/url` (`{url, filename, size_bytes, expires_in}`: a presigned GET to fetch
**without** the `Authorization` header) and `DELETE /exports/{id}` (204, no refund), plus `GET /export.xlsx`
(`date_range`/`date_from`/`date_to`; the free quick workbook, `tasks-<date>.xlsx`, `private, no-store`,
`TODO_EXPORT_XLSX_USER`). The range is validated **strictly** (`common.export_range`: the web's lenient parsing would
quietly widen what a client pays for): an unknown `date_range`, a malformed date (only `YYYY-MM-DD`: `20260101` and the ISO week `2026-W01-1` that `fromisoformat` would read are refused, see `common._strict_date`), dates sent with a preset or with `any`
and a first date after the last are a 400; no `date_range` is `custom` when a date is sent, else `any`; `custom` with
no date is every task. Statuses as Receipts' (`common.mapped_errors` maps the export errors before the generic 400):
**400** a bad range, nothing to export (no file in the range; use `GET /export.xlsx`), a part's URL of an export that
is not ready; **402** frozen account or too few credits; **404** another user's or a deleted export or a part number
it doesn't have; **409** another export being prepared (one at a time), a changed cost and deleting one still being
built; **429** the shared rules. **A refused request spends none of its budget**, in Receipts' order: the range is
validated first; `POST /exports` *peeks* `TODO_EXPORT_DIALOG_USER` and `TODO_EXPORT_FILES_USER` (over either nothing is read), runs `check_export` (frozen,
one at a time, nothing to export, a changed cost, the balance), *hits* the dialog budget when that refuses (it read the
files) and *hits* `TODO_EXPORT_FILES_USER` only after it passed (the peek, not the hit, is what keeps a user over it from looping reads), handing its `Prepared` to `create_export`; a part's
URL (`services.part_download`) is made before `TODO_EXPORT_DOWNLOAD_USER` is charged. Tests: `apps/todo/tests/
test_api_exports.py`.

**Resumable uploads** (spec section 2, issue #55 phase 3): `TransferFile.client_last_modified`
(nullable, the browser/CLI's `lastModified`, ms since epoch) plus its name and size let a client
match a file it's re-uploading back to an existing, not-yet-finished `TransferFile` row after a
break. `S3Storage.list_parts` (`ListParts`) reports which parts of that file's multipart upload S3
already has; `services.uploads.list_uploaded_parts` wraps it, maps any other `ClientError` (e.g.
`AccessDenied`) to a plain `ValidationError` rather than letting it escape as a 500, and raises
`UploadExpired` when S3 no longer recognizes the upload id (the bucket's lifecycle rule aborted it,
or `cleanup_drafts` beat the client to it); `restart_upload` then abandons it and starts a fresh one
at the same storage key -- its DB write is conditional on the file still holding the exact
`upload_id`/`uploaded=False` state it was read in (a compare-and-swap), so a `resume` racing a
concurrent `complete` in another tab can't un-complete a file that just finished. Both the web JSON
endpoints (`views.uploads.resume_file` / `views.anonymous.resume_file`) and the JWT API
(`api/files.py::resume_file`) expose this as one `.../files/{id}/resume/` endpoint that
transparently restarts an expired upload rather than erroring, returning `{restarted,
part_size_bytes, part_count, uploaded_parts}` either way -- `part_size_bytes` is
`TransferFile.part_size_bytes`, pinned at `add_file` time rather than read live off
`services.storage.PART_SIZE_BYTES`, so a resumed upload's parts still line up even if that constant
changes while it's in flight.

Every part in `uploaded_parts` also carries its `checksum_sha256` (from S3's `ListParts`, since
every upload here is created with `ChecksumAlgorithm='SHA256'`): S3 requires that checksum again on
*every* part -- including ones a resume isn't re-uploading -- when completing the multipart upload,
or `CompleteMultipartUpload` fails outright. A resumed part's checksum must therefore round-trip
unchanged from `.../resume/`'s response into the eventual `.../complete/` call; `FakeS3Storage`
enforces this the same way S3 does, for any part it recorded through `upload_part` (see its
docstring). The server-side multipart write `services.zip._S3MultipartWriter` uses for the
"download all" zip opts out of this (`create_multipart_upload(key, checksum_algorithm=None)`) --
its parts never cross an untrusted network hop, so there's nothing for a checksum to verify.

- **Web**: `send.html`/`anon_send.html` share one script,
  `apps/file_transfer/static/file_transfer/js/resumable_upload.js`, since both pages upload the
  same way and need the same resume-matching logic. `initDropZone`, shared with the Receipts upload page and loaded before it from `apps/core/static/core/js/drop_zone.js`, makes each page's drop zone accept dropped files *and* folders (walked recursively, flat like the "Add folder" picker), feeding the same `handleFileSelection`. Presigned part URLs are requested a small batch
  at a time (`PART_URL_BATCH_SIZE`) rather than for the whole file up front, so a later part's URL
  on a slow connection doesn't sit long enough to expire before it's used; the same batching (plus
  streaming the file a part at a time rather than holding it all in memory) applies to the CLI's
  upload, below. A "paused" (not-yet-finished) row is silently left out of the transfer at send
  time (`services.send.finalize_send`/`start_confirmation` only count `uploaded=True` files), so
  the script asks for confirmation before letting the options form's htmx submit through
  (`htmx:confirm`) whenever one exists. A problem with a file (a network error, a refused part, a failed
  complete) is a `role="alert"` line on its own row, never an `alert()`; a network error also marks
  the row "Paused" and offers a "Choose the file" button to resume (`tests_e2e/test_file_transfer_upload.py`). The logged-in send page additionally has to solve
  identifying the *same draft* again across a reload -- `get_or_create_draft` deliberately never
  reuses a draft that already has files, nor an empty one older than `DRAFT_REUSE_WINDOW` (1 h; the
  anonymous twin the same) -- see its own docstring: that behaviour predates hydration and stays as
  the default for a fresh, un-parameterized visit, so the moment a draft's first file
  lands, the page adds `?resume=<draft id>` to its own URL with `history.replaceState` (no
  navigation); `send_page` picks that query param up and fetches that specific draft, files and
  all, serialized into the page (`{% ... |json_script %}`) for the script to rebuild its file list
  and offer to resume whichever rows aren't uploaded yet -- the sender re-selects the same file (a
  browser can't reopen one on its own) and it's matched by name + size (+ `client_last_modified`
  when the row has one). The dashboard also links to the most recent draft that already has a file
  on it (`views.dashboard._resumable_draft`), since opening the send page from the nav rather than
  a literal reload otherwise starts a fresh, empty draft and strands the in-progress one. The
  anonymous flow needs none of this bookkeeping: `current_anonymous_transfer` already resumes the
  session's current draft (files included) on every reload regardless of file count.
  **Pasting an image** (issue #313) is the third way in besides the picker and the drop zone: all three pages (`send.html`,
  `anon_send.html`, `request_upload.html`) call `initClipboardPaste(upload.handleFileSelection, ...)`; see "Templates and static files"
  > "Paste an image to upload it" (a pasted file has a unique timestamp name, so it never matches a file to resume).
- **CLI**: `admin/filetransfer.py send --draft-id <id>` re-fetches that draft
  (`GET /transfers/{id}`, which is why that endpoint returns drafts) and matches its local files
  against its `files` list by name, size *and* `client_last_modified` (tracking which draft rows
  it's already matched this run, so two distinct local files can't both claim the same one) before
  re-uploading anything, so re-running a `send` that was interrupted partway through only uploads
  what's missing. `_collect_files` names a file found inside an expanded folder by its path
  relative to that folder (not just its own name), and skips an empty one with a warning rather
  than aborting the whole send. Every request goes through `_request`, which applies a default
  timeout and a bounded retry on 429 honouring `Retry-After` (an ordinary multi-file folder send
  can otherwise hit `FT_UPLOAD_USER` easily); any failure once a draft exists prints the
  `--draft-id` hint. `login`/`set-password` accept their password as an optional positional
  argument -- omit it to be prompted with echo hidden, or set `FILETRANSFER_PASSWORD` for
  non-interactive use -- rather than always taking it in the clear on the command line.

### Admin

`apps/core/admin_site.py` owns `custom_admin_site` (mounted at `/admin/`) and the tools page (test
email, masked environment). Every app registers its `ModelAdmin`s on it from its own `admin.py`.
"Show Environment" masks (`display_env_value`) any variable whose name has a `_`-separated word
like SECRET, PASSWORD, TOKEN or KEY (so `*_ACCESS_KEY_ID` too) or starts with `AWS_`/`GCP_`/`AZURE_`,
except a few harmless names and duration-named ones (`*_TTL_HOURS`, `*_SECONDS`), showing at most
the last 4 characters of a long value; a password inside any URL value (`DATABASE_URL`,
`CACHE_URL`) is masked whatever the name (E2E run #152 found both shown in clear).
`core/templates/admin/login.html` overrides jazzmin's login template to add the hidden `next`
field Django's own has (without it a login from a bare `/admin/login/` went to
`LOGIN_REDIRECT_URL`'s default `/accounts/profile/`, a 404) and keep the email after a failed
login; keep it in step with jazzmin's when upgrading.
The manual credit adjustment tool lives on `CreditTransactionAdmin` (`/admin/billing/credittransaction/adjust/`).
The ledger is read-only in the admin (no add/change/delete, so no `delete_selected`; the same for
`CreditAccountAdmin`), because the balance only changes through `apps.billing.services`. The tool
checks `billing.add_credittransaction` itself with `has_perm` (not `has_add_permission`, which is
False on purpose), the changelist shows its link only to users with it, and
`POST /api/billing/users/{id}/credits` (`AdminAuth` is only `is_staff`) requires the same
permission (403 otherwise). A dedicated `adjust_credits` permission, with a data migration granting
it to whoever holds the add permission, would be cleaner and is a follow-up. `readonly_fields` on
both admins is what shows `id`/`created_at`/`updated_at` on the detail page: those are
non-editable, so without it the page omits them. **Deleting a user still works with a credit
history:** `CreditAccount`/`CreditTransaction` cascade from the user and Django asks each cascaded
row's admin `has_delete_permission`, so `UserAdmin.get_deleted_objects` (`apps/accounts/admin.py`,
`CASCADE_WITH_USER_APP_LABELS`) drops a billing model from `perms_needed` when the caller holds its
`delete_<model>` permission (what the default check asked before): superusers pass, staff still
need it granted. `receipts`, `vendors`, `short_url`, `todo`, `notes` and `world_time` are in that list too, so their rows go with the
user (Receipts' files go through its own `pre_delete(User)` receiver; a user who had opened Receipts
used to be undeletable, E2E run #152). The file_transfer read-only admins still refuse delete, so a
user with transfers can't be deleted from the admin.
The user admin builds on Django's `UserAdmin` with email-based forms (`apps/accounts/forms/admin.py`),
so passwords are only ever set through hashed password fields; its add page has its own
`admin/accounts/user/add_form.html` (jazzmin's says "enter a username"). Jazzmin's top menu links to
the site and to the admin tools page, the latter only for superusers: jazzmin can only test
permissions, so the link asks for `core.superuser_only`, which exists nowhere and so only a
superuser has (`test_admin_tools.py` fails if it is ever created); the dashboard's "Admin Tools" box is also superuser-only, and a staff user who opens
the page anyway gets a 403 that shows none of the tools. The light/dark toggle
(`core/js/admin_theme_toggle.js`) sets jazzmin 3's `data-bs-theme` and stores it under jazzmin's
own `jazzmin-theme-mode` key, which jazzmin's early script reads before the page paints.
**Admin actions leave History** (`apps.core.admin_log.log_change` / `log_addition`, one `LogEntry`
per object): Django logs only change-form saves, so the moderation actions (take down, block
sender/domain, deactivate owner, release hold, dismiss) and the feedback status actions log what
they did themselves; a takedown's line carries the reason the sender sees, never the internal note.

Singleton settings pages (superusers only, one row, `changelist_view` redirects straight to the
change form): `CoreSettingsAdmin` (`/admin/core/coresettings/`, email verification knobs -- issue
#58), `BillingSettingsAdmin` (`/admin/billing/billingsettings/`, the storage price shared by all
products -- issue #98) and `FileTransferSettingsAdmin`
(`/admin/file_transfer/filetransfersettings/`, spec section 9, plus the issue #59
`auto_hold_report_threshold`). All three share the
`apps.core.admin_singleton.SingletonSettingsAdmin` base (superusers only, never "Add" -- the
changelist creates the row on first visit --, never delete, changelist redirects to the change form; the URL name is derived from the
model), and each loads its row with the model's own `.load()` classmethod
(`apps.core.models.singleton.load_singleton`, which re-reads the row if a concurrent first use
loses the insert race) rather than a fixture. The free-text fields are checked in the model's
`clean()` (which the admin form runs): `FileTransferSettings.anonymous_allowed_expiry_days` must be
whole days >= 1 (it is `int()`-parsed on every anonymous send) and `ReceiptsSettings.allowed_types`
only the supported content types.

`AbuseReportAdmin` (`/admin/file_transfer/abusereport/`, issue #59) is a read-only report list --
filter by status/reason/date, a link to the reported transfer -- with three bulk actions: "Dismiss",
and "Take down"/"Block sender" (both two-step, an intermediate confirmation page collecting a
reason, same shape as `CreditTransactionAdmin`'s adjustment tool). `TransferAdmin`
(`/admin/file_transfer/transfer/`) stays read-only in the ordinary sense (its change form still has
no save button) but gets the same "Take down"/"Block sender" bulk actions plus "Release abuse-review
hold" -- an admin *action* is independent of `has_change_permission`, the same way Django's own
built-in `delete_selected` needs only `has_delete_permission`, so these work without loosening the
model's read-only-ness at all. `BlockedSenderAdmin` (`/admin/file_transfer/blockedsender/`) is plain
CRUD; `save_model` stamps `created_by` from `request.user` on creation. See "File transfer
specifics" below for the takedown/block-list/auto-hold mechanics these actions drive.

### HTMX form views

Web forms post (form-encoded) to session-authenticated Django views in each app's `views/`
package, never to `/api/`. Conventions, with helpers in `apps/core/htmx.py`:

- Validate with a Django form (`forms/` package). On success, `hx_redirect()` or return the
  updated partial (`templates/<app>/partials/`); without htmx, fall back to a plain redirect.
- On validation errors, return the partial with status **422**. `core/base.html` configures htmx
  (`htmx-config` meta tag) to swap 422 responses; use `HX-Retarget` to send errors somewhere
  other than the request's target (see `apps/qr_code/views/editor.py`).
- **An htmx request without a session** gets `HX-Redirect` to the login page instead of the 302
  `@login_required` answers (`apps.core.middleware.HtmxLoginRedirectMiddleware`, after
  `TimezoneMiddleware`; sync and async): htmx's XHR would follow the 302 and swap the whole login
  page into the target. The `next` it carries is the page htmx was on (`HX-Current-URL`, same-site
  only, else `/`), not the partial endpoint. Only a redirect to `LOGIN_URL` is rewritten, so the
  notification bell's own 204 and every other redirect are untouched.
- Put shared create/update logic *and its validation rules* in the app's `services/`, so the web
  view and the API endpoint both call it and enforce the same rules (e.g.
  `apps.qr_code.services.create_qrcode` / `validate_content`). Forms call the service validators
  to show friendly errors; the API maps the service's `ValidationError` to a 400.

- **Field errors** (issue #219): the message slot keeps its `Label: message` lines, and each field's error
  also shows under the field that failed.
  - *Server side.* `apps.core.field_errors` collects them: `from_form`, `form_lines(form)`,
    `validation_lines(exc, labels, names)` (a non-field line is plain and first, as in `form_lines`) and
    `message_lines(exc, names)`; the last three return an `ErrorLines`, the slot's list of lines that also carries
    `.field_errors`, `{html input name: [messages]}`. `names` maps a service field to the input's name and is only
    needed when they differ (the products' `views/common.py` wrappers say when). `field_errors_of(source)` reads a
    form, an `ErrorLines` or a dict (a string or lazy translation is one message). The errors partial adds
    `{% load field_errors %}{% field_errors source %}` (`core/templatetags/field_errors.py`,
    `core/partials/field_errors.html`), which renders only a hidden `<ul data-field-errors>` with one
    `<li data-field-error="<input name>">` per message (`scope="<id>"` names the element to look in when the data
    isn't inside the form and the request wasn't sent by it; `fallback=True`, for a form with no slot, also lists the
    messages in a `<noscript>`). The products' `form_error_lines` / `validation_lines` (receipts, short_url and todo
    `views/common.py`) are thin wrappers over the core ones, so every `message_response` / `refuse` call carries the
    field data with no change at the call site; a view that builds the response by hand passes the form (QR editor,
    accounts, feedback, file transfer's send forms) or a dict.
  - *Browser side.* `core/js/field_errors.js` (loaded by `base.html`) applies the data after every htmx settle
    and on `DOMContentLoaded`. **Which form a list belongs to is decided per request**: `data-scope`, else the form the
    list sits in, else the form that sent the request whose answer swapped it in (a `WeakMap` xhr -> form filled in
    `htmx:beforeRequest`; `afterSettle` runs for each element a response swapped in, out-of-band ones too, so only
    the lists that response brought are applied). Never a "latest request" global: the Receipts list polls from
    inside its filter form. It puts a `<p id="…-error">` under the control (after its wrapping label, `.relative` box
    or flex/grid row; a `<form>` that is itself a flex row or grid needs its fields wrapped in a block), sets
    `aria-invalid="true"` and puts the message's id first in `aria-describedby`, moves focus to the first invalid
    control unless the person is typing in one of the form's fields (an `autofocus` field the swap itself
    rendered, one the person was not on -- the register form's Name after a refused submit -- is not
    typing: the script remembers the focused element at `htmx:beforeSwap`), and removes a field's message as soon as it is
    edited. A form's messages are cleared when the **form or one of its submit buttons** sends a request, not for a
    poll or a live check from a control inside it. Two names that resolve to one control each keep their message
    (the control's `data-field-error-id` holds every id) and editing it removes both. A widget made of buttons (the
    date picker) marks its wrapper `data-field-wrap`: a click inside it counts as an edit. Every attribute selector
    escapes with `CSS.escape`. A name with no matching control and every non-field error stay in the slot only.
    `site.css` draws the red border from `aria-invalid`. `skeleton.js` ties its in-flight bookkeeping to the xhr's
    own `loadend` for the same reason (a refused request retargeted away from its list must still end the shimmer).
  - *Not covered, on purpose:* the file transfer dashboard row (it re-renders collapsed, its error is the row's
    banner), the promo-code form and the vendor rename dialog (single-field forms with their own message), and the
    plain-POST password pages (`/t/<slug>/`, `/s/<code>/unlock`), which keep their server-rendered message. *Known
    limitation:* a message about two related inputs ("A time needs a date.") stays under the field it names until
    that field is edited; clearing every message of a form on its first edit, or letting a message name related
    inputs, is a product decision left for a follow-up.
  - *Tests:* `apps/core/tests/test_field_errors.py` (helpers, tag, the date picker's `data-field-wrap`), a
    `test_field_errors.py` in `qr_code`, `short_url` and `todo` (real forms), `tests_e2e/test_field_errors.py`
    (browser, including a request racing a refused submit, a poll inside the form and two names for one control) and
    `tests_e2e/test_list_skeleton.py`.

QR code specifics: a tracked code encodes `<BASE_URL>/go/<code>`, so in prod every printed code
reads `https://app.ziptrigo.com/go/...` -- the chosen short-link host (issue #49; there is no
separate short-link setting), and prod's `BASE_URL` must never change once codes are out.
Previews are returned as PNG `data:` URIs and never written to disk. A saved code's image is
rendered on demand from its row (`qr_code:image`, `/qr/image/<id>/`, and `GET /api/qr/{id}/image`
for JWT clients; `QRCodeGenerator.render_png`), because the `image_file` that `create_qrcode` still
writes lives in `MEDIA_ROOT` on the container's disk, which `static()` serves only with
`DEBUG=True` and a redeploy empties: nothing displays it. Short codes
for tracked QR codes are issued by the server (`qr_code:short-code`) and kept in the session until
the save, so users can't choose their own; a code taken in the meantime is replaced.
A scan of an unknown or a *deleted* code gets the same neutral 404 page (`qr_code/unavailable.html`,
standalone rather than the site layout and rendered without the request, so a made-up code costs no
session or user query; a deleted code used to send the public to the login-only dashboard), and the edit and duplicate pages 404 for a
deleted code. The dashboard sorts by Newest (default) or Name (`?sort=`, the search URL-encoded
into the links); it has no row checkboxes. The editor can't set the error-correction level, so its
"too long" message only says to shorten the text (or, for a URL, to turn on tracking).
The image options only the API sets (`size`, `border`, `qr_format`, `error_correction`, the two
colours) are checked by `services.validate_render_options`, called by `create_qrcode` and
`render_preview` before anything is saved or rendered (so a bad one is a 400 and leaves no row):
`size` 1-50 (segno's pixels per module; the image is built in memory), `border` 0-20, the model's
format and error-correction choices, and colours segno itself accepts for that format (a dry
render of a tiny code per colour; `transparent` is allowed for either colour except a PDF's
foreground, and not for both at once, which segno 1.6.6 cannot draw as a PNG). It ends with one dry render of
the content that will really be encoded (the `/go/<code>` link under URL shortening, checked at the
longest short code) with both colours together, scale 1 and no border, so a payload too big for
a QR code (`MAX_CONTENT_LENGTH` counts characters, capacity is bytes: 1,000 emoji fit no level) is
a 400 before anything is saved; the web editor's form calls `check_content_fits` for the same
reason and its views turn a late `ValidationError` into a 422.

**Sharing** (issue #5, all four PRs: copy-link sharing, sending by email, reports and takedown, and the JWT API with the CLI). The owner of a QR code makes a **share link**, `<BASE_URL>/q/<code>`, that shows the
code (image, name, what it encodes) to anyone who has the address, with no account, and lets them download the PNG.
Sharing is free (the Costs page says so, `services/costs.py`). The link shows the QR code **as it is now**, not a
snapshot: renaming it changes what the link shows, deleting it stops every link of it. It is Notes' share link
(`apps/notes/models/link.py`, `services/links.py`) without a mode and without editing. Code: `models/share.py`,
`limits.py`, `services/share.py`, `views/share.py` (owner), `views/public.py` and `public_urls.py` (public),
`forms/share.py`, templates `qr_code/shared.html` and `qr_code/partials/share_*.html`, migration `0002_share_links`; sending by
email: `services/share_emails.py`, templates `qr_code/emails/share.{txt,html}`, migration `0003_share_recipients`.

- **`QRShareLink`** (UUID, `qrcode` `CASCADE` with `related_name='share_links'`, `code` unique and not editable:
  `secrets.token_urlsafe(16)`, 22 characters, case-sensitive, never reused, `label` up to `LINK_LABEL_MAX` 100 -- the
  owner's own reminder, never shown publicly --, `expires_at`, `revoked_at`, `created_at`; index `(qrcode, revoked_at)`).
  A link is **active** while it is not revoked and has not expired (`is_active`) and **works** (`services.share.
  is_available`) while it is active, its QR code is not deleted and **its owner's account can still sign in** (`is_active` and an
  `ACTIVE` status, read from the owner `get_available` already loads: no extra query) and **it has not been taken down** (PR 3, below). A revoked link is never
  re-activated. At most `MAX_ACTIVE_LINKS_PER_CODE` (10, `limits.py`: the app has no settings singleton) links are
  active per code ("A QR code can have at most 10 active links."; revoked and expired ones don't count, extending an
  expired one counts it again). The migration only adds a table, so the container still serving during a deploy reads
  nothing that changed.
- **Services** (`services/share.py`, exported as `services.share`; refusals are `ValidationError`s keyed by field, `__all__`
  for none; lock order: the `QRCode` row, then the link; `owner_of(qrcode)` types `created_by` for `ty`). `create_link(qrcode,
  *, label='', expires_on=None)`, `update_link(link, *, label=None, expires_on=UNCHANGED, clear_expiry=False)` and
  `revoke_link(link)` (idempotent, final, **always allowed** whatever the code's state, and never rate limited); `check_create` / `check_update` are the
  same refusals with no lock and no write, which the views run **before** charging `QR_SHARE_USER` (validated first, charged
  after). `expires_on` is a date = the end of that day in the owner's zone (`local_datetime`, not in the past: "Choose a date
  that has not passed."), or a date-time (that instant; naive = the owner's wall clock read by `local_datetime`'s rule: a skipped time lands forward, a repeated one is its first occurrence), as Notes' links take them (the API of a later
  PR needs the latter); the date a link already expires on is no change, so an expired link's label can be edited. A deleted
  code is refused ("This QR code was deleted."), decided again under the lock (the owner's pages 404 on a deleted code, so only a held reference reaches it). The label goes through `services/text.clean_line` (World Time's, copied): control and format characters (zero-width, bidi overrides) are dropped, white space collapsed. `get_available(code)` returns the link with its
  code and the code's owner loaded, or `None` for **every** reason alike (unknown, over `MAX_CODE_LENGTH`, revoked, expired,
  code deleted or taken down). `list_links(qrcode)` (active first, newest first, each with `url`, `state`, `expiry_value`: one query),
  `link_url` (`BASE_URL` + `/q/<code>`, never read from a request), `with_active_link_flag(queryset)` (one `Exists`, for the
  dashboard's icon).
- **The owner's dialog.** The QR app has no detail page, so the panel is a dialog: the dashboard row menu's **Share** item
  (between Duplicate and Download) and the editor's **Share** button (edit mode only, next to the heading) `hx-get`
  `qr_code:share` (`/qr/share/<id>/`) into a `#qr-share-modal` host, with the shared `fragmentModal` (`core/js/fragment_modal.js`,
  which both pages load as a classic script). The response is `partials/share_modal.html` (the overlay) around
  `#qr-share-panel` (`partials/share_panel.html`, the content every action re-renders: htmx `hx-target="#qr-share-panel"`). A
  non-htmx GET redirects to the dashboard with `?share=<id>`, which opens the dialog on load (`hx-trigger="load"` on the host,
  only for an id that is the user's, non-deleted code). `POST .../new/` (`share-create`), `.../<link>/edit/` (`share-edit`: a
  field missing from the POST is left alone, a posted empty `expires_on` removes the expiry) and `.../<link>/revoke/`
  (`share-revoke`). A refusal is a 422 with `Label: message` lines in `#qr-share-msg` (`partials/share_messages.html`, field
  errors under the fields: the usual convention); the dialog lists links active first, then revoked/expired greyed with their
  state, each with its address and **Copy link** (the shared `copyText`), the label, the expiry, **Edit** and **Revoke**. **Revoke
  goes through the shared confirmation modal** (`confirmModal`, a plain POST, never rate limited: a flash "Link revoked." and back to
  the page it came from with `?share=<id>`, so the dialog is open again: the editor when the Referer's path is the editor's
  (`views.share.back_url`; only that path is compared, nothing the client sends is redirected to, and the editor opens the dialog
  on load for its own code's `?share=`), else the dashboard); the panel gives that modal its own `x-data="confirmModal"` scope wrapped around the
  link list **only**, because `confirmModal` and `fragmentModal` both define `close()` and the inner one would shadow the Close
  button's. The overlay's Escape handler skips while the confirmation shows (`#confirm-modal-title` visible), so Escape closes
  only the confirmation. A plain (non-htmx) action flashes and redirects the same way (`back_url`). Each action's answer also carries an
  out-of-band `<span id="qr-shared-<id>">` that swaps the dashboard row's link icon ("Shared", shown while the code has an active
  link; the dashboard renders the same span from `with_active_link_flag`: one subquery, no query per row). Another user's code or
  link, a deleted code, and a link under another code are a 404. There is no "QR code of the link" popup: the thing shared is itself
  a QR code.
- **The public pages** (`public_urls.py`, `app_name = 'q'`, root-mounted in `config/urls.py` next to `/n/` and `/w/`: `/q/<code>`,
  `/q/<code>/image` and the POST-only `/q/<code>/report`, paths spelled without a trailing slash, one is accepted; the code is `[A-Za-z0-9_-]+`). `/q/` is in
  `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`, so the pages are never terms-gated, load no session and render in UTC with the public date
  wording. **The page** (`qr_code/shared.html`, extending `core/base.html` like the shared note and event pages): the name, the QR
  image, **Download PNG** (the image is always a PNG, so the button says so), and **This QR code leads to** (a URL code: `original_url` for a tracked code, else its content) or **This
  QR code contains** (a text code) as plain text with **Copy** -- never a clickable link, with a note saying so; "Expires <time>"
  (`{% local_time %}`) when the link has an expiry. Nothing about the owner, the label, the scan count or other links; everything
  is escaped. **The image** is `QRCodeGenerator.render_png(qrcode)`, the owner's own settings, always PNG; `?download=1` makes it
  an attachment named after the code (`slugify(name)` or `qr-code`); it carries `X-Content-Type-Options: nosniff`. A tracked
  code's image still encodes `/go/<code>`, so **a scan of a shared copy counts in `scan_count`** like any scan. **Every answer**:
  `Cache-Control: no-store, private`, `Referrer-Policy: strict-origin` (not `no-referrer`: with it a browser sends `Origin: null`
  on a same-origin form POST and Django's CSRF check refuses it, which the report form hits), `X-Robots-Tag:
  noindex, nofollow` and a `noindex` meta. **Every link that doesn't work** gets the existing standalone `qr_code/unavailable.html`,
  404, rendered from no context, byte for byte the same for every reason and the same page `/go/<code>` shows for an unknown code
  (a test pins it; it makes at most one query). `QR_SHARE_VIEW_IP` (120/min per IP) is charged **before** the lookup on the page, and the looser
  `QR_SHARE_IMAGE_IP` (300/min per IP) before the lookup on the image and its download, so made-up codes spend them too but a page
  view is one hit of the first (the image is its own budget: a crowd behind one NAT address, a classroom or an office, must not see an
  error); over either a plain 429 page (`Retry-After`, the same headers). A code appears in access logs like `/n/<code>`'s does. nginx counts `/q/` in its main per-IP zone: nothing changed in
  the `infra` repo.
- **Admin** (`admin.py`): the read-only `QRShareLinkAdmin` (no add, change or delete; the people a link was emailed to are a read-only
  inline on its page) and the links as a read-only inline on
  `QRCodeAdmin`. **Never a full code**: only the first 6 characters (`abc123...`) are listed, the search doesn't look in it, and
  `_NoCodeLookupMixin.lookup_allowed` (Notes' `ReadOnlyModelAdmin.lookup_allowed`, copied: products can't import each other) refuses
  any query-string lookup with a `code` part (`?code__startswith=`, `?share_links__code=`...), which Django would otherwise accept
  and use to narrow a code down a character at a time; `short_code` lookups stay allowed. `QRCodeAdmin` allows delete, so it
  overrides `get_deleted_objects` to drop the share links' read-only admin from `perms_needed` for a caller who holds
  `qr_code.delete_qrsharelink` (a superuser does), and `qr_code.qrsharelink` is in `accounts.admin.CASCADE_WITH_USER_MODELS` so
  deleting a **user** with shared codes keeps working (`qr_code`'s other models have admins that allow delete, so the app is not in
  `CASCADE_WITH_USER_APP_LABELS`). Deleting a user or a QR code cascades its links.
- **Sending a link by email** (PR 2; `services/share_emails.py`, the module docstring is the long version). Each active link
  in the dialog has a **Send by email** form (`POST /qr/share/<qr>/<link>/email/`, `share-email`: **Email addresses**, separated by
  commas, semicolons, spaces or new lines, and an optional **Message**) and, once people were emailed, an **Emailed to** list with
  when each was last sent and a **Resend** button (`POST .../<link>/recipients/<recipient>/resend/`, `share-resend`). htmx answers
  the panel again with a green notice in `#qr-share-msg` ("Emailed the link to 2 people.", "Sent the email to X again."); a refusal
  is the usual 422 with `Label: message` lines (`Email addresses: ...`, `Message: ...`) and the field errors; without htmx a flash
  and back to the dialog. An owner whose **email is not confirmed** sees "Confirm your email address to send a QR code by email."
  once above the list of links, with a link to `accounts:resend-confirmation` (the page with the resend form; the account page has none), instead of the forms (an unconfirmed account must not be able to email strangers). Another user's
  code, link or recipient is a 404, and a person of another link is too.
  - **`QRShareRecipient`** (UUID, `link` `CASCADE` with `related_name='recipients'`, `email` with its domain lower-cased and the
    local part as typed, `last_sent_at`, `created_at`; unique on `(link, Lower(email))`: one row per person per link ignoring
    case). New table only (migration `0003_share_recipients`), so nothing the old container reads changed. The message is **kept
    only with the task**: a first send passes it to the task as an argument, so a resend carries none (the panel and the tests say so),
    but `django_tasks_db` persists the arguments in the task's result row until `core.purge_old_task_results` removes it (14 days), and
    the Privacy Policy line says so. It cascades with the
    link, the code and the owner (`qr_code.qrsharerecipient` is in `CASCADE_WITH_USER_MODELS`, though it has no admin of its own
    -- only a read-only inline on `QRShareLinkAdmin`, with the same no-add/change/delete permissions).
  - **`send_link(link, emails, *, message='', charge=None)` and `resend(recipient, *, charge=None)`** make **every refusal before
    `charge`**, in this order (a refused request spends no budget): the link works (`share.is_available`, which already covers an owner whose
    account can sign in: "This link no longer works."); the owner's email is confirmed (`require_sendable`); the addresses
    (`clean_addresses`: a copy of file transfer's rule, since products can't import each other -- valid, de-duplicated ignoring case,
    first spelling kept, domain lower-cased; "Enter at least one email address.", `"x" is not a valid email address.` cut to 80
    characters, and more than 20 different ones refused as it goes so a huge list isn't all validated); the message (`clean_message`
    in `services/text.py`: line endings normalised, control and format characters dropped -- zero-width and bidi overrides --,
    white space inside a line collapsed, more than one blank line cut to one; at most `SHARE_MESSAGE_MAX` 500 characters
    *after* cleaning); the cap (`MAX_RECIPIENTS_PER_LINK` 20 people on the link in all, existing ones counted, a resend at the cap is
    fine: "A link can be emailed to at most 20 people."); and the cooldown of every address already on the link (`RESEND_COOLDOWN`,
    10 minutes: typing an address again is a resend, and **one address still in its cooldown refuses the whole request**, naming it:
    `"x" was emailed recently; you can resend in N minutes.`; a resend says `This person was emailed recently; ...`). All limits are in
    `limits.py`.
  - **Charging and writing.** `charge(n)` (`charge_share_emails`, bound to the user with `functools.partial` by the view) spends **one
    hit of `QR_SHARE_EMAIL_USER` per email**, so a request for 5 addresses (a resend included) is 5 hits; a call that doesn't fit
    raises `ratelimit.RateLimitExceeded` ("Too many requests. Please try again in N minutes.", `Retry-After`) and emails nobody. The
    remaining budget is `peek`ed first, so a request that does not fit spends **no hit**; only a race with another request can pass the
    peek and then run out part way, leaving the hits already made spent; the view answers it as a 429 retargeted to `#qr-share-msg`. Then one transaction with the QR
    code and link rows locked (`share.locked_link`, the order of every share write) re-checks the link, the cap and, per address,
    **creates the row or claims `last_sent_at` with a conditional `UPDATE`** (never or past the cooldown), so two quick clicks email the
    person once: the loser gets the cooldown message and the transaction, with the rows it created, rolls back; an `IntegrityError`
    from two requests adding one address is the same refusal. `enqueue_after_commit` queues one `send_share_email(link_id, email,
    message, claimed_at)` task per address (`default` queue); `claimed_at` is the `last_sent_at` (ISO 8601) the request claimed, and the
    task sends nothing when the person's current `last_sent_at` differs, so a duplicate run (tasks are at-least-once) or a run after a
    newer resend stays quiet. The task arguments, the message included, are persisted with the task result (purged after 14 days like
    every task result).
  - **The email** (`send_share_email`, `qr_code/emails/share.{txt,html}`): fixed subject **`A QR code was shared with you`** (nothing the
    owner typed is ever in a subject), body "<owner's account name> shared the QR code "<name>" with you." (the name, or "Someone" when
    the account has none -- never the email address), the message if any, the absolute link (`share.link_url`, `BASE_URL`) and, for a
    link with an expiry, "The link expires on <date, time> UTC." in the public wording (`format_utc`). The HTML part is autoescaped; the
    text part has autoescape off and is plain text. **The task re-reads everything and sends nothing** when the link is gone,
    revoked, expired, its code deleted, its owner can't sign in or has an unconfirmed email, or the person is no longer on the link (the
    row is deleted). No in-app notification and no copy to the owner: the recipient may have no account. **Accepted risk:** the email
    carries free text (the owner's name, the code's name, the message) to addresses the owner chose, so it could be used for phishing;
    that is bounded by a confirmed owner email, the per-user budget, the per-person cooldown and the cap of 20 people per link, and PR 3
    added reports and takedown (below).
  - **Not done:** the JWT API (`POST .../email` and `.../resend`, PR 4), an unsubscribe or "stop emailing me" for a recipient, and
    storing the message so that a resend can repeat it.
- **Reports and takedown** (PR 3; a copy of Notes' and Short URLs' abuse tooling, cut down to what applies, without an auto-hold or a
  block list; `models/share.py`, `services/share_reports.py`, `services/takedown.py`, `services/errors.py`, `forms/report.py`,
  `forms/admin.py`, `views/public.py`, migration `0004_share_reports_takedown`).
  - **Report form.** The public page ends with a collapsed **Report this QR code** (`partials/report_box.html`: **Reason** (Short URLs'
    and Notes' choices: phishing, malware, spam, illegal content, copyright, other), **Details (optional)** up to
    `MAX_DETAILS_LENGTH` 2,000, **Your email (optional)** -- never shown to the owner), `POST /q/<code>/report` (`q:report`, no login, CSRF
    protected; a plain POST answers the whole page, htmx answers the box: a 422 with the errors, or the thank-you). **Rate limits**:
    `QR_SHARE_REPORT_IP` (5 an hour per IP) counts every submission and is charged first; the link is then looked up (so a made-up code
    makes no per-code key); `QR_SHARE_REPORT_CODE` (20 an hour per QR code, across IPs) is *peeked* before a report is tried and *hit* only
    once one was created, so attempts that never become a report can't lock genuine reporters out. A link that stopped working between
    the page and the POST is a 204 with `HX-Refresh` for htmx (the page reloads into the neutral one) and the neutral 404 otherwise.
  - **`QRShareReport`** (UUID, `qrcode` `CASCADE` with `related_name='share_reports'`, `link` `SET_NULL` `related_name='reports'`, `reason`,
    `details`, `reporter_email`, `reporter_ip` -- the trusted client address (`apps.core.services.client_ip`) --, `status` `pending` /
    `actioned` / `dismissed`, `reviewed_by` / `reviewed_at`, `resolution_note`, `created_at`). `share_reports.create_report(link, *,
    reason, details, reporter_email, reporter_ip)` locks the QR code row for the checks and the insert, re-reads the link and raises the
    typed `ReportUnavailableError` (a `LinkUnavailableError`, never matched by text) when it no longer works (revoked, expired, code
    deleted or taken down); a repeat from the same **normalised** address (an IPv6 address as its /64, an IPv4-mapped one unwrapped:
    `normalize_ip_for_key`) against the same code within 10 minutes is a form error, not a second row ("You already reported this QR code
    recently. Thank you."). `dismiss_report` is conditional on `pending`. The owner is never told that a report exists or who made it.
  - **Takedown** (`services/takedown.take_down_qrcode(qrcode, *, by, reason, internal_note='')`, admin only, **final: there is no release**):
    `QRCode.taken_down_at`, `taken_down_by` (`SET_NULL`), `takedown_reason` and `takedown_internal_note` (text columns with a
    `db_default`, the #102 lesson) and the permission `qr_code.takedown_qrcode` (`QRCode.Meta.permissions`). One conditional `UPDATE ...
    WHERE taken_down_at IS NULL` that also marks the code's pending reports `actioned`, in one transaction; it returns whether *this call*
    did it. `QRCode.is_taken_down`. Its effects: `is_available` is false, so every link of the code gives the neutral page (a test pins
    that the bodies stay byte for byte identical, and the words "taken down" appear nowhere public); `share.require_shareable` refuses
    creating or changing a link and `share_emails.require_sendable` refuses sending or resending (first, with the same message) with the
    typed `QRCodeTakenDownError` ("This QR code was taken down and cannot be shared.", a plain non-field `ValidationError`, so the API of the
    last PR can answer 409 without comparing text), decided again under the lock (`_locked_qrcode` re-reads the row); **revoking is
    still always allowed**; the queued email task sends nothing. The owner still sees, edits, downloads and deletes the code but **can't duplicate it**: the dashboard menu
    has no Duplicate for it and `qr_code:duplicate` redirects to the dashboard with the flash "This QR code was taken down and cannot be
    copied." (`share.COPY_TAKEN_DOWN_MESSAGE`; the create submit doesn't know which code a duplicate came from, so refusing the page is the
    whole check, like Notes' `check_duplicable`). A rename saves **only `name` and `updated_at`** (`update_fields`, web and JWT API), and
    `QRCodeAdmin.save_model` saves only the changed form fields on a change, so a takedown that landed after the code was read is never
    reverted by a stale full save. **No email and no notification** to the owner. **`/go/<code>` is not touched**: `views.redirect` never
    reads these columns, because a tracked code is printed on physical codes and killing a redirect is a different decision (a test pins that
    a taken-down tracked code still redirects and counts scans).
  - **What the owner sees.** The dashboard row gets a red line "Taken down. <reason> Its share links no longer work." (`data-taken-down`;
    the reason only, never the internal note, the staff user or the reporter) and loses its "Shared" icon (`with_active_link_flag` ignores a
    taken-down code, with the link subquery filtered on the link table and the outer row's `taken_down_at` combined with `&`, and the panel's out-of-band span follows `shared`, not `active_count`). The share dialog opens with a red **This QR code
    was taken down.** box with the reason, has no create form, and its links show a **Not working** pill with **Revoke** only (no **Copy
    link**, **Edit**, **Send by email** or **Resend**); refused POSTs answer 422 with the message above (a flash without htmx).
  - **Admin** (`admin.py`, a copy of Notes'): the read-only `QRShareReportAdmin` (list: QR code (a link), reason, status, reporter email and IP,
    created; filters status, reason, date; search by the code's name, the owner's email and the reporter; no add, change or delete) with the
    actions **Dismiss selected report(s)** and **Take down the reported QR code(s)**, and **Take down selected QR code(s)** plus a **Taken
    down** column and filter on `QRCodeAdmin` (whose takedown columns are read-only in its change form). Both takedown actions are two-step
    (`admin/qr_code/takedown_confirm.html`: a required **Reason** the owner sees and a staff-only **Internal note**, `forms.admin.TakedownForm`,
    no "notify" box); several reports of one code take it down once, a code already taken down is skipped and said so ("Took down 1 QR
    code(s). 1 had already been taken down."). **All three actions name `qr_code.takedown_qrcode`** (`has_takedown_qrcode_permission`: a plain
    admin action ignores `has_change_permission`, so view-only staff would otherwise get them, even by posting) and log with
    `apps.core.admin_log.log_change` (a takedown started from the report list also logs "Actioned: QR code taken down" on each report it
    actioned). Reporter IPs are kept 90 days: the daily `qr_code.purge_report_ips` job (`jobs.py`, registered in `QrCodeConfig.ready()`) nulls `reporter_ip` on older reports, through `apps.core.services.ip_retention.clear_old_ips`, the rule Notes and Short URLs share (`IP_RETENTION` 90 days, file transfer's download IPs too; batches of 1,000 rows per `UPDATE`, idempotent, errors propagate to `ScheduledJob.last_error`); the report itself stays. The `code` lookup refusal covers the new admin too (`link__code`, `qrcode__share_links__code`). The report
    admin is read-only, so `qr_code.qrsharereport` is in `accounts.admin.CASCADE_WITH_USER_MODELS` (deleting a **user** with reported codes keeps
    working) and `QRCodeAdmin.get_deleted_objects` also drops it from `perms_needed` for a caller holding `qr_code.delete_qrsharereport`.
  - **Not done:** an auto-hold after N reports, a block list, a staff notification on a report (there is no admin email setting), a release
    of a takedown, and an email to the owner.
- **Privacy Policy**: `privacy.md` says a share link shows the QR code to anyone who has it and that the link (with its label and
  expiry) is kept, has a "Shared QR codes" line next to the shared notes and events ones, and (PR 2) says the email addresses a link
  was emailed to are kept with it, with when each was last emailed, and (PR 3) that a report of a shared QR code stores the reason, the
  details, the reporter's IP address and optional email (the abuse-reports lines name a shared QR code too); `TERMS_VERSION` was bumped to
  `2026-11-17` for these lines, so every signed-in user is asked to accept the documents again, and to `2026-11-18` when
  reporter IPs became kept 90 days (see "Reports and takedown").
- **API and CLI** (PR 4; `api/share.py`, `schemas/share.py`, `admin/qrcode.py`; no migration; OpenAPI 2.17.0, additive). Under
  `/api/qr/`, JWT only (`JWTAuth()` per endpoint; sync endpoints on the same `router` as the async ones), calling the services the
  Share dialog calls and adding no rule of its own. Every schema class is `QRCodeShare...` (names are unique across the spec; a test
  checks the share schemas). Endpoints, relative to the mount: `GET|POST /{qr_id}/links`, `PATCH|DELETE /{qr_id}/links/{link_id}`,
  `POST /{qr_id}/links/{link_id}/email` (`{emails, message?}`) and `POST .../recipients/{recipient_id}/resend`. A link is `{id, url,
  label, expires_at, revoked_at, active, recipients: [{id, email, last_sent_at}], created_at}` (`url` is `BASE_URL` + `/q/<code>`;
  `active` is not revoked and not expired, whether it *works* also depends on the code). `expires_at` is a bare date (the end of that
  day in the owner's zone) or an ISO date-time (naive: the owner's zone), `null` clears it (`label: null` clears the label); `PATCH`
  applies only the keys sent, a `PATCH` that would change nothing (empty, the same label, the expiry the link already has, `null` for
  no expiry) answers the link and spends nothing; every body is `extra='forbid'`; each address of `emails` is at most 320 characters. `DELETE` revokes
  (204, idempotent, **never rate limited**, allowed on a taken-down code). `email` answers the link (with its people read afresh);
  the people are two queries for any number of links. `QRCodeSchema` gains `has_active_link` (an active link on a code that is not
  taken down: the list annotates it, `share.with_active_link_flag`, so it is no query per row), `taken_down` and `takedown_reason`
  (`null` unless taken down; never the internal note).
  - *Status codes* (documented in `api/share.py`): **400** a service refusal (`field: message`, a message that belongs to no field
    plain: the cap, a revoked link, the unconfirmed owner, the cooldown, "This link no longer works."; a field is named as the request body
    names it, so a past date is `expires_at: ...`); **404** another user's code,
    link or recipient, a link of another code, a deleted code (never 403); **409** a taken-down code (`QRCodeTakenDownError`, caught
    by type, not by text: create, change, email and resend; listing and revoking still work); **422** ninja's own (a malformed id,
    an unknown key, an empty `emails`); **429** the site handler with `Retry-After`. The spec declares 400, 404 and 409 as a
    `QRCodeShareErrorSchema` (`{detail}`) on the endpoints that can answer them.
  - *Budgets are the web's*: create and change check first (`check_create` / `check_update`, no lock, no write), then charge
    `QR_SHARE_USER`, then write, so a refused request spends nothing; `email` and `resend` pass `charge_share_emails` bound to the user
    to the service, which spends `QR_SHARE_EMAIL_USER` once per email after every other refusal (a request that does not fit emails
    nobody: 429 with "try again in N minutes").
  - *CLI* (`inv qrcode ...`, the new commands go through `admin/utils.py`'s `api_request`; the older ones still use `requests`
    directly): `links <env> <qr-id>` (table: id, url, label, state, expiry, the people emailed), `share <env> <qr-id> [--label
    --expires 2026-12-31 --to a@x --to b@y --message ...]` (makes the link and prints its address and id; with `--to` it then emails
    it, and if that fails it says the link was made but not emailed and exits 1; `--message` without `--to` is a usage error; a bad
    `--expires` and `--message` without `--to` are refused before any request) and `unshare <env> <qr-id> <link-id> [--yes]` (asks first). User text is printed
    escaped. Tests: `apps/qr_code/tests/test_api_share.py` (every endpoint and status, other users' 404s, refusals that spend no
    budget, the 409s, revoke never limited, the new fields, query counts) and `admin/tests/test_qrcode.py`.
- **Not done**: a "save a copy" for a signed-in visitor.
- **Tests**: `apps/qr_code/tests/test_share_links.py` (rules, expiry in the owner's zone, the cap, availability, query counts),
  `test_share_panel.py` (the dashboard item and icon, the dialog, create/edit/revoke, refusals, 404s, rate limits),
  `test_share_public.py` (every unavailable case identical, headers, image and download, a tracked code's image and scan count,
  the rate limit), `test_share_admin.py` (masked code, refused lookups, read-only, deleting a code or user with links, the recipients
  inline), `test_share_emails.py` (the order of checks and that a refusal spends nothing, the budget per email, the cooldown and its
  race, the cap, the unconfirmed owner, the task skipping a dead link or a removed person, the rendered email with a hostile name and
  message, the panel's forms, 429, 404s and constant query count), `test_share_reports.py` (the service, the repeat window, every unavailable
  case, the form with and without htmx, the CSRF check, both budgets), `test_share_takedown.py` (the service, what it does to links, emails
  and the owner's pages, that `/go/` still redirects), the report and takedown classes of `test_share_admin.py` (actions, confirmation
  page, permissions, History), helpers in
  `share_support.py`; the Playwright `tests_e2e/test_qr_share.py` (share from the dashboard and the editor, copy, a second anonymous
  context opens, downloads, Escape and revoke, an emailed link shown at `/__e2e__/mail/`, and a report followed by a takedown seen by the
  visitor and the owner); the AI plan cases QR-32 to QR-42, MAIL-31, ADM-68 and ADM-69.

File transfer specifics: the send page's file upload endpoints
(`apps/file_transfer/views/uploads.py`, and their anonymous twins in `views/anonymous.py`) are a
deliberate exception to "form-encoded" above -- the browser uploads directly to S3 with presigned
multipart URLs and only coordinates with Django over JSON, so those views speak JSON in and out.
The options form (recipients, message, expiry, max downloads, password) that finishes the send *is*
a normal HTMX form and follows the 422 convention. The public download page (`/t/<slug>/`,
`apps/file_transfer/download_urls.py`) needs no login and never explains *why* a transfer isn't
available (expired, disabled, suspended, deleted, or its download limit reached all render the same
neutral page). A password gates the download links (including "download all", below), not the
file list itself. **QR code** (issue #267): a subtle `QR code` button opens an Alpine popup (the
confirmation modal's look, `role="dialog"`, focus on Close, Escape / backdrop / Close return focus to the
button) with a black-on-white code of the page's own link, `Transfer.absolute_download_url`
(`BASE_URL` + the path, never the request's host), rendered in memory by `apps.core.services.qr_image.render_png`
as a `data:` PNG in the page itself (`views.download.download_qr_data_uri`): no endpoint, no stored file, and
only on an available transfer's page (the neutral page has none). A password-protected page has it too; it
encodes the page, which still asks for the password. A transfer with no expiry shows **no** expiry text on this
page (the dashboard still says "Expires: Never"). Tests: `tests/test_download_qr_code.py`, AI case FT-53.
`DownloadEvent.ip` is read from `X-Real-IP`
(`apps.core.services.client_ip.client_ip`, shared by the download views, the anonymous send flow,
and every per-IP rate limit -- see "Rate limiting" above's "Trusted proxy" for the full story),
never the client-controlled `X-Forwarded-For` -- **this requires nginx to set `X-Real-IP` from the
real TCP peer** (stripping any client-supplied one) *and* `REMOTE_ADDR` to be a trusted proxy
address (`settings.TRUSTED_PROXIES`) for the header to be honoured at all; otherwise, or on a
malformed value, it falls back to `REMOTE_ADDR`.

Ending a transfer (natural expiry, the download that reaches `max_downloads`, disable, dashboard
delete-now, or the suspension grace period running out) normally deletes its S3 objects
immediately (`services.lifecycle.end_transfer`). The one exception: reaching `max_downloads`
defers the deletion (`Transfer.files_deleted_at` stays null) because that download's own presigned
GET URL must still resolve -- `expire_transfers` sweeps up the objects (and fires the "files
deleted" email) once `GET_URL_EXPIRES_SECONDS` has safely passed since `Transfer.ended_at`.

**Status changes are conditional writes** (audit #16). `end_transfer` claims the move with
`UPDATE ... WHERE status IN from_statuses` (default: any non-terminal status; the grace-period job
passes `SUSPENDED`, the expiry job `ACTIVE`/`DISABLED`, delete-now the actionable ones, the
anonymous activation failure `PENDING_CONFIRMATION`) and returns whether it won; only the winner
runs `before_delete`, deletes S3 objects and notifies, so a stale instance never overwrites a
newer state (a second call on an ended transfer is a no-op; a failed delete is retried by the
deferred-deletion sweep). `take_down_transfer` and `abort_draft` return that bool too,
`delete_transfer_now` raises "already ended" on a loss, and `disable_transfer` writes only
`WHERE status = ACTIVE`. `abort_draft` claims `DRAFT`/`PENDING_CONFIRMATION` -> `DELETED` first, in
one transaction with its S3 work (a storage error rolls the claim back so `cleanup_drafts`
retries; `finalize_send`'s row lock serialises with it). That rollback cannot un-delete S3
objects already removed, and the claim holds the row lock across the S3 calls (both accepted, see
`abort_draft`'s docstring).

Status is not the only precondition a caller acted on from a stale read, so `end_transfer` also
takes `only_if`, a `Q` ANDed into the claim's `WHERE`: delete-now passes
`held_for_review_at__isnull=True` (a hold applied after its check still freezes the transfer), the
expiry job `expires_at__lte=now`, the grace-period job `suspended_at__lte=cutoff` and the
max-downloads fallback `max_downloads__lte=<count it saw>`; an owner who extended, raised or
re-enabled in the meantime wins. A service that loses a claim (`disable_transfer`,
`delete_transfer_now`) refreshes the instance before raising, so the 422 row shows the state that
won; the API's draft delete returns 204 when the draft was already `DELETED` and only falls through
to delete-now when it became an actionable transfer. The admin takedown and block-sender messages
count only transfers this call took down and say how many were skipped because they had already
ended.

**Anonymous sending** (`apps.file_transfer.services.anonymous`, spec section 2 phase 2): the same
picker-then-options-then-send page a logged-in sender uses, session-owned instead of user-owned,
gated by `FileTransferSettings.anonymous_enabled`, and free within its own (smaller) limits
(`services.limits.validate_new_file_anonymous` / `validate_recipients_anonymous`,
`services.expiry_choices.resolve_expiry_anonymous` -- fixed day values only, from
`anonymous_allowed_expiry_days`). **`anonymous_enabled` defaults to `False`.** The plan originally
tied this to #53 (rate limiting) landing first -- it has (see "Rate limiting" above: the anonymous
upload/confirm endpoints, the download page and password attempts are all covered), so the
remaining `False` is now a plain product/rollout decision, not a known gap; flip it deliberately
when ready. `send_page` redirects an already-authenticated visitor to the normal, metered send page
instead (and `start_confirmation` refuses one directly, as a second guard) -- this flow is for
senders without an account, not a free lane for one.

Draft ownership (`services.anon_session`) is a random per-draft token generated on creation and
kept only in the session's own data (`request.session[...]`) -- never the session's own key
(`session.session_key`). Only an HMAC-SHA256 digest of the token is persisted, on
`Transfer.draft_token_hash`, compared with `owns_draft`. Two things this avoids: storing the raw
session key would put a real, authenticated session's own key -- session-takeover material -- into
`TransferAdmin`'s read-only list the moment an authenticated user (however that happened) used this
flow; and `django.contrib.auth.login()` rotates the session's own key (`cycle_key()`) but *keeps*
its data, so a sender who logs into an unrelated account mid-flow keeps their draft/pending
confirmation for free, with no special-casing needed. `get_or_create_anonymous_draft` /
`current_anonymous_transfer` resolve straight from the session's own "current draft id" rather than
a DB lookup keyed by session, so there's no longer a `session_key` column to index at all.

A draft only becomes a real transfer once its sender's email is confirmed
(`services.anonymous.start_confirmation` / `confirm_by_code` / `confirm_by_link` -- see the email
verification section above): unconfirmed transfers sit in `PENDING_CONFIRMATION` and are cleaned
up by the same `cleanup_drafts` job as plain drafts. Each transfer confirms through its own
`core.services.email_verification` "purpose" (`services.anon_emails.verification_purpose`,
`'file_transfer.anonymous_send:<transfer id>'` rather than one shared purpose per app) -- otherwise
two pending transfers from the same sender email would share one `(email, purpose)` row in `core`
and invalidate each other's verification, and worse, a confirmation link minted for one transfer
could `core`-side match *any* other transfer whose sender email happened to be the same (swap the
transfer id in the link's URL). `confirm_by_link` also independently checks the confirmed row's own
id (`core.services.email_verification.confirm_by_token_verbose`) against
`transfer.email_verification_id`, a second, cheap guard against exactly that. The trade-off: the
resend cooldown and guess-attempt limit are now per-transfer rather than per-sender-email --
closed at the `core` level instead by a per-email-address-per-day cap on verification starts
across every purpose (`EMAIL_VERIFICATION_START_EMAIL`, issue #53; see "Rate limiting" above),
since that's the one layer that sees every transfer's confirmation attempts against the same
address regardless of which transfer's purpose they were started under.

The confirmation link (`GET /send/anon/<id>/confirm/link/<token>/`) only ever *shows* a
CSRF-protected "Confirm this transfer" button; only the matching **POST** actually confirms.
Mail scanners and link-previewers fetch a URL automatically before a recipient ever clicks it --
if the bare GET confirmed, an attacker could upload files, enter a victim's address as
`sender_email`, and have the victim's own mail provider confirm (and, eventually, claim-on-login
meter) a transfer the victim never sent.

Per-IP-per-day caps (spec section 13, `services.anon_limits`) are enforced three times:
`check_upload_bytes_cap` at every file upload (summing the real `TransferFile.size` of every other
in-flight transfer's files -- never that transfer's own `size_bytes`, which stays `0` until it's
actually confirmed); a pre-check in `start_confirmation`, before a one-time code/link is even sent,
so a transfer that's already over the cap doesn't burn one pointlessly; and the authoritative
`check_send_caps` at actual confirmation (transfer count and bytes, only counting transfers that
actually got confirmed). Every check takes the *higher* of two counts -- by IP and by an opaque id
from a long-lived signed cookie (`services.anon_cookie`) -- so neither clearing cookies nor a
shared/rotating IP alone raises the effective limit; `check_send_caps` specifically checks against
*every* IP/cookie the transfer has ever presented -- the one recorded at draft creation
(`transfer.sender_ip`/`.anon_cookie_id`) as well as the confirming request's own -- since
confirming from a different network/browser than the one that uploaded is completely legitimate
(the point of the link at all) and checking only the confirming request's identifiers would let
that always see zero usage. If the authoritative check rejects at confirmation time -- the code/
token having already been burned (single-use) by then -- the transfer is ended outright
(`DELETED`) rather than left stuck `PENDING_CONFIRMATION` forever with no way to get a clear answer
out of it.

The anonymous sent page (`/transfer/sent/anon/<id>/`) and one-time manage link
(`/t/<slug>/manage/<token>/`, `views/manage.py`) both avoid leaking `sender_email` and the
download link to an arbitrary visitor who merely has (or guesses) the transfer's UUID. The manage
link offers disable and the download count; looked up by `slug` (already public) and compared with
`hmac.compare_digest` on **bytes** (not `str` -- a non-ASCII token would otherwise raise `TypeError`
and 500 the page), not a separate hashed column -- the slug alone already makes the row unguessable
to enumerate; disabling redirects back to the manage page (post/redirect/get) rather than
re-rendering it. The sent page is gated by `services.anon_session.can_view_sent_page`: either the
session that created the draft (`owns_draft`), or the session that clicked the confirmation link
(`mark_confirmed_via_link`, set right when that link's POST activates the transfer) -- the latter
is deliberately a *different* session than the one that drafted it (the sender opening their email
on their phone), so it needs its own, separate proof.

**Claim on login** (`services.claim.claim_transfers_for_user`, wired to Django's `user_logged_in`
signal in `apps/file_transfer/apps.py`, `weak=False` for the same reason as the `credits_added`
receiver above) hands a confirmed, unowned anonymous transfer to whichever user logs in with a
matching, *already-confirmed* email -- not merely matching, since an account that hasn't itself
proven it controls that address shouldn't be able to grab someone else's transfer by signing up
with their address first; claiming is simply deferred to that account's first login after its own
email gets confirmed. Only the session login page and the Google callback fire
`user_logged_in` (signup never starts a session), so those are the two places
claiming happens. **User decision:** claiming is also deferred while the account's balance is
below `services.send.MIN_BALANCE_TO_SEND` (1 credit, the same minimum required to start a logged-in transfer) -- claiming turns a free transfer into a
metered one with no chance to opt out first, and at a near-zero balance the very next metering run
would immediately suspend it. Such a transfer stays anonymous and free (still fully usable by its
recipients) until a *later* login finds the balance topped up.

"Download all" (`services.zip`, spec section 5) is a lazily-built, per-transfer zip at
`transfers/<id>/all.zip`, not billed and not part of `size_bytes`. The first request claims the
build with one conditional `UPDATE` (`zip_status` `NONE`/`FAILED`, or a `BUILDING` row whose
`zip_build_started_at` is older than `services.zip.BUILD_LEASE` -- a build that never finished,
say a worker died mid-build -- -> `BUILDING`, so concurrent requests only ever enqueue one
`build_zip` task) and the download page polls a status partial (`hx-trigger="every 2s"`, capped at
`_MAX_AUTO_ZIP_POLLS` automatic polls before it asks for a manual click instead) until it's `READY`
or `FAILED` (retriable). The whole build -- including the writer's own constructor -- is wrapped so
any failure reliably lands on `FAILED` rather than leaving `BUILDING` stuck; after a successful
`finish()`, the transfer is re-read fresh and, if it ended (or its files were otherwise deleted)
while the build was running, the just-written object is deleted and `zip_status` reset instead of
being left an orphan (`services.lifecycle.delete_transfer_files` / `end_transfer` also reset
`zip_status` themselves, for the ordinary case where deletion runs after the zip already exists).
Zip entries de-duplicate a repeated `TransferFile.name` (`a (1).txt`), flatten `/`/`\` out of the
name (a "zip slip" guard against a naive/vulnerable extractor -- `services.limits.validate_filename`
only strips control characters, so a raw path stays in the stored name otherwise), and carry the
file's own `created_at` instead of zipfile's default 1980-01-01. The build streams both ends --
`S3Storage.get_object_stream` reads each source file a chunk at a time, and `S3MultipartWriter`
turns `zipfile`'s output into an S3 multipart upload `PART_SIZE_BYTES` (64 MB) at a time -- so
neither a whole source file nor the whole zip is ever held in memory; this only works because
`S3MultipartWriter` deliberately has no `.tell()`, which makes `zipfile.ZipFile` fall back to its
own non-seekable-stream support instead of assuming it can seek. **The streaming helpers live in
`apps.core.services.zip_stream`** (issue #315: `S3MultipartWriter` with a `size` counter and a
`part_size` argument, `safe_entry_name`, `dedupe_entry_name`, `copy_stream`), since Receipts' exports
need them too and products may not import each other; `services/zip.py` imports them under their old
underscore names, its behaviour and tests unchanged (tests of the helpers: `apps/core/tests/test_zip_stream.py`). A "download all" click counts as
one `DownloadEvent` (`file=None`) toward the same `max_downloads` limit as any other download.

**File previews** (issue #311; mock `docs/ui-design/mocks/file-preview.html`; `services/preview.py`, `services/renditions.py`,
`services/rendition_render.py`, `views.download` (`preview_file`, `preview_status`, `preview_page`, `preview_full`),
`partials/preview_dialog.html`, `static/file_transfer/js/preview.js`, migrations `0010`, `0011`). Someone with the link can preview a file
before downloading it, **only after a click** (even for a single file): the page shows a hint line above the list ("2 of 3 files can be
previewed before you download them." and its one-file, all-files and password-locked wordings, `preview.hint_text`; none when nothing can be
previewed), each previewable row has a file-type icon, its name as a button and a **Preview** button, the others read "no preview" (only
when something else can be previewed), and a locked page shows the hint and **Locked** but renders no button and **no preview URL**
(`page_context` returns `previews=[]` while locked). The dialog (Alpine `ftPreview`, a classic script loaded before Alpine) is the
confirmation modal's look: focus to Close and back to the trigger, a Tab trap, Escape / backdrop / Close, Left / Right and Previous / Next
among the **previewable files only** ("2 of 4"; not while focus is in a text area, where the arrows scroll), Page Up / Page Down and
Previous page / Next page among a PDF's pages, Download in the footer. There is deliberately **no** sentence saying a preview is not a
download (the owner's decision), but it isn't one: no `DownloadEvent`, nothing against `max_downloads`, no sender email.
- ***A preview is a sample, never the file*** (the owner's redesign after the review, which found that previewing the whole file bypassed a
  download limit). Images and PDFs show **downsized WebP renditions**, text and Markdown the **first 64 KB**; video and audio have **no
  preview** (playing them is downloading them; the first version had them). **View full image / View full document counts as a
  download** (below). The kinds: `image` (JPEG, PNG, WebP, GIF), `pdf`, `text`, `markdown` (`PreviewKind`).
- *What a file is comes from its bytes, never its name or the claimed type.* When an upload completes, `uploads.finish_upload_in_storage`
  makes one ranged `GetObject` of the first 4 KB (`S3Storage.get_object_range`) and `preview.detect_preview_type` stores the result in
  `TransferFile.preview_type` (`db_default=''`, the #102 lesson; best effort: a failed read is "no preview", never a failed upload;
  `request_upload.complete_file` writes it in its conditional `UPDATE`). Types: `sniff_inline_type` (PDF, JPEG, PNG, WebP, GIF) and
  `looks_like_text` (valid UTF-8 allowing a cut character, no NUL or other control but tab, LF, FF, CR), both in
  `apps.core.services.sniff`; `sniff_inline_type` is unchanged so To-do's attachments still serve only PDF and images inline. A text file
  whose **name** ends in `.md` / `.markdown` is `text/markdown` (the name only picks formatted-vs-plain among files whose bytes already say
  text, so it can't make a binary previewable). **Existing files** have `preview_type=''`, so no preview: the page never sniffs (an S3
  request per file per view); see "Deploy notes" below for `./manage.py file_transfer_backfill_previews`. A file nobody can describe as one
  of the above is simply not previewable.
- *Text and Markdown* (`GET /t/<slug>/preview/<file id>/`, `t:preview`, `preview_file`; GET only, `xframe_options_sameorigin`,
  `Cache-Control: no-store, private`, `nosniff`): the first `TEXT_PREVIEW_BYTES` (64 KB, a ranged read; the incremental UTF-8 decoder holds
  back a cut character) as `text/plain; charset=utf-8` from Django (never from S3) with `Content-Security-Policy: default-src 'none';
  sandbox`, fetched by the page and put in with `x-text` (textContent): **any text, HTML and SVG included, is inert text**. A Markdown file
  answers JSON `{text, html, html_truncated}`, `html` being `apps.core.markdown.render(profile='extended')` with no resolver and no
  `task_url_path` (raw HTML escaped, images never rendered, nh3 sanitised; the renderer's 50,000-character guard means a longer sample is
  rendered up to the last line break under it and `html_truncated` says so). The dialog shows it **Formatted** by default with a Formatted
  / Raw control. The formatted HTML goes in with `x-html`, which is safe **only** because `apps.core.markdown`'s nh3 allow-list never lets an
  `x-*`, `@*`, `:*` or `on*` attribute or a `javascript:` link through: `test_preview.py::TestMarkdownIsSafeForXHtml` renders hostile Markdown
  and fails if that stops being true, and the template says so next to the `x-html`. The decoded sample / rendered JSON is **cached per file
  id** for 5 minutes (`preview.text_sample`, the Django cache; the gates run before it). A text file the sample cut (over 64 KB) and
  at most `FULL_TEXT_MAX_BYTES` (5 MB) offers "View full document" (the whole file as plain text; the formatted view belongs to the
  sample); a bigger one says "Download the file to read all of it".
- *Images and PDFs: downsized renditions* (`services/renditions.py`, `rendition_render.py`; the module docstrings are the long version).
  An image is **one WebP**, longest side at most **1600 px** (never enlarged), quality 75, EXIF orientation applied, EXIF/XMP/ICC dropped (the
  first frame of a GIF); a PDF is **one WebP per page, the first 20** (`MAX_PREVIEW_PAGES`), each at a scale that keeps its longer side within
  1600 px (at most 144 dpi). They live in the **file transfer bucket under the transfer's own prefix**,
  `transfers/<transfer id>/previews/<file id>/<n>.webp` (`preview_key`), so they are deleted with it, and are **not billed and not part of
  `size_bytes`** (like the "download all" zip). Built **lazily on the first Preview click**, then reused: `TransferFile.preview_status`
  (`PreviewStatus`: `none`, `building`, `ready`, `failed`, `unavailable`; with `preview_pages`, `preview_total_pages`, `preview_started_at`,
  `preview_last_used_at`, all with `db_default`s). `GET .../status/` (`t:preview-status`; `?start=1` on open and on "Try again" **claims the
  build** with one conditional `UPDATE` (`none`; a `failed` one only after `RETRY_COOLDOWN`, 5 min, so a file that keeps making the child fail can't occupy the worker once per click -- an earlier "Try again" just reports `failed` again; or a `building` older than `BUILD_LEASE`, 10 min), as `services.zip` does, and queues the
  `build_preview` task on commit; plain polls never start one, so a failure is reported, not retried by every poll) answers JSON `{status:
  preparing|ready|failed|unavailable|none, pages, total_pages, page_urls}`; the dialog shows "Preparing preview..." and polls every 1.5 s
  (at most 40 times). `GET .../page/<n>/` (`t:preview-page`) answers a 302 to a short-lived presigned **inline** URL of that WebP page, never of the
  file. Both have `_preview_gate`: `FT_PREVIEW_IP` (240/min) first, then **exactly the download's gates** (`_password_gated_transfer`: available,
  password, a file request's access rules and "owner only until done"), a refused password / access gate answering a plain **403** (an `<img>` or
  `fetch()` would take the whole page), an unavailable transfer the neutral 404, a file with no `preview_type` or of the wrong kind a 404.
  `touch` bumps `preview_last_used_at` at most once an hour per file. **A failed build** (`failed`: the child killed from outside, a timeout, an
  S3 error) shows "Preview not available for this file." with **Try again**; **`unavailable`** is a verdict kept for the file (corrupt, a file over
  `MAX_SOURCE_BYTES` = 50 MB which is never read, an image whose header claims over 100 megapixels, refused before decoding, or a child that
  exceeded its budget) and shows the same text with no retry. Either way **View full** and Download stay offered. Every load failure of an
  image, page or the full view (403/404/network) shows "This file can't be previewed here. You can still download it.", never a blank dialog.
- *Untrusted input, bounded resources* (`renditions.render_in_child`; `rendition_render.py` run as `python -I` is the child, bytes on stdin,
  JSON on stdout): the same pattern as Receipts' document preparation (`apps.receipts.services.documents`, see "Receipts" > Processing for the
  budget, the two kinds of failure and the "a resource budget, not an isolation boundary" caveat), kept as a small copy because products may
  not import each other and promoting the runner into `core` would have meant rewriting Receipts' internals and tests (a possible follow-up):
  `RLIMIT_AS` (Linux only), `RLIMIT_CPU`, a wall-clock timeout, own session, minimal environment, an unprivileged user when the worker is root,
  `oom_score_adj` 1000, the `#started` marker so exit 127 only counts as "over budget" from a child that started. Settings
  `FILE_TRANSFER_PREVIEW_SANDBOX` (off under pytest: unit tests reduce in-process with the same error mapping),
  `_MEMORY_MB` (1024), `_CPU_SECONDS` (25), `_TIMEOUT_SECONDS` (60), `_CHILD_USER` (`nobody`). The container needs headroom for the worker plus
  that budget while a build runs. Over-budget deaths and the child's own `unreadable` / `too_complex` replies are `unavailable`; SIGKILL (the OOM
  killer), other signals, an ordinary non-zero exit, no or malformed reply, a timeout and a failure to start are `failed`.
- *Queue.* `build_preview` runs on the **`default` queue**: each build is bounded (the budget above) and happens once per file, so no new worker
  was added. The accepted risk: a sender who uploads many worst-case PDFs and a visitor who clicks them all occupy the `default` worker, which also
  sends file transfer's emails and builds zips. If that ever bites, give it its own queue like Receipts' (`'previews'` in
  `TASKS['default']['QUEUES']`, `@task(queue_name='previews')`, and a `db_worker --queue-name previews` in `supervise.py` **and**
  `docker-compose.yml`).
- *Deletion* (every place a file or its object goes): the whole transfer prefix is deleted by `lifecycle.delete_transfer_files` (natural
  expiry, delete now, the last allowed download's deferred deletion, takedown, the suspension grace period) and `uploads.abort_draft`, and
  `delete_transfer_files` resets the files' `ready`/`building` states to `none`; a single file's removal (`uploads.remove_file` for a draft,
  `request_upload._remove` for a file request, the owner's `remove_file_as_owner` included) deletes `previews/<file id>/` (no S3 call for a file that
  never had any). A build racing any of these **re-checks at its end** (the zip's pattern: its conditional `UPDATE` matching nothing, the transfer
  ended or its files deleted) and deletes what it wrote, but never the pages of a sibling build that finished first. The daily job
  **`file_transfer.purge_previews`** (`jobs.purge_previews` -> `renditions.purge_unused`, registered in `FileTransferConfig.ready()` with a
  `description`, 24 h, lease 1 h) deletes the pages of a `ready` file unused for `PREVIEW_CACHE_DAYS` (14; `preview_last_used_at`) and resets it
  to `none` (state claimed first with the same stale condition, objects deleted after, so a click in between finds no preview rather than pages
  that vanish; per-row try/except + `logger.exception`), so the next click builds them again.
- ***View full image / View full document counts as a download*** (`GET .../full/`, `t:preview-full`, `preview_full`): `FT_DOWNLOAD_IP`, the
  download's gates, then `services.record_download(..., inline=True)` -- the very service of the Download button (a `DownloadEvent`, `max_downloads`
  counting and ending the transfer with the files kept for the deferral window, `notify_on_download`) -- answering JSON `{url, content_type, name}`
  with a presigned GET (inline with the sniffed type where `INLINE_CONTENT_TYPES` allows, else an attachment; Markdown is never inline). It is
  offered for every image and PDF and for a cut text file up to 5 MB (`preview.full_label`). **Only one download is counted**:
  1. *The Blob path.* `preview.js` `fetch()`es the URL into a Blob (no cookies), shows it (`<img>`, `<iframe>`, or the text) and keeps up to 3 Blobs;
     the dialog's Download and the row's Download then **save the Blob with a download link, with no request at all**. This needs the bucket to
     allow the page's origin to GET (CORS), which the `infra` repo configures.
  2. *The session guard* (always on, `services.downloads`: `mark_counted`, `consume_counted`, `is_replayable`, session key
     `ft_counted_downloads`, a dict `"<transfer id>:<file id>" -> expiry` capped at 50 entries, window `COUNTED_WINDOW_SECONDS` = the presigned
     URL's 15 minutes): "View full" remembers the file in the visitor's session, and the **next** `download_file` for it is served (a 302 to the
     attachment URL) **without counting again**, once (`consume_counted` forgets it); asking "View full" again within the window is free too. It is
     the fallback when the browser can't read the bucket (the dialog then shows the bucket's URL directly) and covers an evicted Blob or a link opened
     in another tab. **If the count itself ended the transfer** (the last allowed download), `download_file` and `preview_full` still serve that
     session within the window: `_password_gated_transfer(replay_file_id=...)` lets an unavailable transfer through only when `is_replayable`
     (counted in this session, files not deleted, not held, status `ACTIVE` or `EXPIRED`, never disabled, suspended, deleted or taken down), and the
     password / request access gates still apply. Previews of other files are refused then (the transfer is unavailable).
  After it the dialog says "This counted as a download." and offers **Open in new tab** (below). The Download buttons hold no request in the Blob path, so a stolen link isn't needed;
  the session record cannot be forged by a visitor (it is in the server-side session and only set by a request that passed the gates).
- *The bucket's CORS* (the `infra` repo, `apps/ziptrigo-apps/main.tf`) already allows **`GET`** (with `PUT` and `HEAD`) from each
  environment's origin (`app.ziptrigo.com`, `app-staging.ziptrigo.com`), checked on the live buckets on 2026-11-16, so the Blob path works in
  both; nothing was changed there. The fallback (the bucket's URL shown directly, the Download after it still one download through the guard,
  the file transferred twice) only applies if that rule is ever narrowed. The e2e fake bucket answers `GET, PUT` CORS and the browser test
  covers both paths.
- *Open in new tab.* Once the whole image or PDF shows, the footer has **Open in new tab** (`#preview-open-tab`, a `target="_blank"
  rel="noopener"` link to the very address the dialog shows: the `blob:` URL of the fetched file, or in the fallback the bucket's URL), so the
  new tab costs no request and no second download. Not offered for text. A `blob:` tab stops working on reload once the dialog revokes its URL
  (moving to another file or closing the dialog); it shows the file until then.
- *Deploy notes.* After deploying, run **`./manage.py file_transfer_backfill_previews` once** so files uploaded before this shipped get their
  `preview_type` (it reads the first bytes of every active, disabled or suspended transfer's stored file; idempotent; one ranged S3 request per
  file). Until then those files simply have no Preview button. The preview columns have database defaults, so the old container keeps working
  while `0011` runs. The three `FILE_TRANSFER_PREVIEW_*` limits default sensibly; no new secret.
- *Not billed, not metered, not in the API.* No change to the JWT API or `docs/openapi.yml` (previews are web only). A file request in the **Done**
  state renders the same `download.html`, so previews and "View full" work there for the people with access, under the request's access rules.
  **While a request is still open nobody previews**: its public page is the upload page, which has no Preview button, and the dashboard row has none
  either (deliberately: not added). The endpoints themselves apply the download's gate, which lets the *owner* of an open request through, but
  the UI offers no way to reach them.
- Tests: `apps/file_transfer/tests/test_preview.py` (sniffing, the text sample and its cache, the gates, the page, the x-html safety),
  `test_renditions.py` (what is built, caps, the claim and lease, races at the end of a build, the child process budget, the endpoints and their
  gates, every deletion path, the purge job), `test_preview_full.py` (counts once, the guard, the last-download edge, text full), the sniffer tests in
  `apps/core/tests/test_sniff.py`, `tests_e2e/test_file_preview.py` (hint, keys, Markdown, downsized sample, "Preparing preview...", PDF pages,
  View full + one download in the database, the no-CORS fallback), AI cases FT-64, FT-65, FT-67 to FT-69 and ADM-64 (step 7).

**Recipients are optional** (issue #310) for the logged-in send flow: the web form (`Recipients (optional)`, not `required`), `SendOptions.recipients`
(default empty; `validate_send_options` no longer refuses an empty list), `POST /api/ft/transfers/{id}/send` (`recipients` defaults to `[]`,
OpenAPI 2.9.0) and `inv filetransfer send` (no `--to`). With none, no recipient email is queued; the sender's own
copy (`send_sender_copy`) still goes out, reading "Your transfer "x" is ready. Nobody was emailed: share the link below." under the subject
`... is ready to share`; the sent page says **Your files are ready** with the link and Copy instead of "We emailed the recipients"; a dashboard
row lists "No recipients: nobody was emailed..." and **Add recipients** later works as before. Nothing else assumed a recipient (metering,
claim, admin, `notify_on_download`). **Anonymous sending keeps recipients required** (`services.anonymous`: "Add at least one recipient."),
as decided: with an unconfirmed sender and no account, a recipient-less link has nobody to hold accountable and the confirmation email is
the only trail; revisit if anonymous users ask. Tests: `test_send_service.py`, `test_send_views.py`, `test_api.py`, `admin/tests/test_filetransfer.py`;
AI cases FT-06 and FT-66.

**Titles** (issue #318). A send and a request can both have an optional title: `Transfer.title` (100, blank
for none; the column came with requests, #306, and only its `help_text` changed, migration `0012`). One cleaner for both,
`services.limits.clean_title` (control and format characters removed -- zero-width, bidi overrides --, white space collapsed,
stripped, at most 100: `ValidationError({'title': ...})` over it; blank is fine). The forms have **no `max_length`** on the title (the HTML `maxlength` is
only a hint): the service alone judges the length after cleaning, and the send views show its `title` error under the Title field
(`forms.add_service_errors`, shared with the request views). **Sends**: `SendOptions.title` /
`AnonymousSendOptions.title` (set by `finalize_send` / `start_confirmation`, validated first), a **Title (optional)** field on
the send and anonymous send forms (`SendOptionsForm.title`, first on the logged-in form), `title` in the body of `POST /api/ft/transfers/{id}/send`
(`FinalizeTransferSchema`, default `''`; a long one is a 400) and `inv filetransfer send --title/-t`; `TransferSchema` now returns `title` next to
`display_name`. **Requests**: the title is optional everywhere (the form's field is not `required`, `RequestOptions.title` defaults to `''`,
`FileRequestCreateSchema.title` too, `inv filetransfer request-create [TITLE]` takes it as an optional argument, an empty
`title` in `request-edit` / `PATCH /requests/{id}` / the dashboard settings form clears it). **Naming**:
`Transfer.display_name` is the title, else `Transfer.file_label`: a send's first file name ("Untitled transfer" with no file), a request's
"Untitled request". The dashboard rows, the sent page (a title line above the heading, escaped), the download page and notices use
`display_name`; a public request page without a title says **Upload files** (heading and browser title) and the
password gate **File request**, never "Untitled request". **Emails**: bodies name the transfer by `display_name`
(`services.naming.transfer_display_name`); **subjects of a send keep naming the first file** (`transfer_file_label`), never
the title (free text; MAIL-12), and the recipient's email starts with `Title: <title>` when there is one. A request's owner-only emails
(suspension, expiry, deleted) still name it by its title in the subject, as before (a request has no file to name it by; they are
`file_label`). The two request emails (invite, done) show the title only when there is one (no "Untitled request" to an invitee).
Not done: editing the title of a *sent* transfer from the dashboard or `PATCH /transfers/{id}` (a request's title is editable).
Tests: `apps/file_transfer/tests/test_titles.py`, `admin/tests/test_filetransfer.py` and `test_filetransfer_requests.py`; AI cases FT-02, FT-54, FT-71 and MAIL-12, MAIL-27. OpenAPI 2.10.1.

**The message is Markdown** (issue #356; `forms/preview.py`, `views/message_preview.py`, `templatetags/ft_ui.py`, `partials/message_field.html`
and `message_preview.html`, `static/file_transfer/js/message_field.js` and `css/message.css`; no migration, no model change). The optional
message of a send and of a request (still at most `MAX_MESSAGE_LENGTH`, 2,000 characters, so far under the Markdown guard) is rendered by
**one filter**, `{{ text|render_message }}` (`ft_ui`): `apps.core.markdown.render(profile='extended')` with no resolver and no
`task_url_path` (tables, coloured code, links, checklists; raw HTML is escaped, images never render, nh3-sanitised), falling back to the
escaped text with its line breaks on a `ValueError` (a damaged row over the guard) so a page never 500s. The filter also post-processes the
sanitised HTML: **headings are demoted two levels** (`#` is an `<h3>`, capped at `<h6>`) so a message never repeats the page's `<h1>`, and
**every link to another site is followed by where it goes**, ` <span class="ft-link-host">(evil.example)</span>` (the host of an `http(s)`
link, the ones core opens with `target="_blank"`, taken from `netloc` without userinfo and shown as stored, so an IDN is its punycode; the
address of a `mailto:`; nothing for a link on this site or one whose text already is the URL, the host or the address), so a sender can't
dress `[Upload files](https://evil.example)` up as something else without the host showing. **Accepted risk:** the host is shown next to a
sender's wording, not instead of it, so a recipient who ignores it can still be misled by a link whose text names another site, and
the sender's free text is on a page under the site's own domain; the sender is signed in or confirmed (anonymous sends need a
confirmed address), reports and takedown exist, and the message stays plain text in emails. **Recipient side:** `download.html`
(a send, and a request once Done) and `request_upload.html` show it formatted in a `.ft-message` block (`data-transfer-message`), with **no
raw/text switch**; `message.css` is a short copy of Notes' `.note-body` (products can't share a stylesheet; scheme variables only, the code
colours are core's `highlight.css`), loaded through `extra_css` by every page that shows or edits a message. **Sender side:** the logged-in
send page, the anonymous send page, the Request files page and a request's Settings on the dashboard put the textarea through
`partials/message_field.html`, the Alpine `ftMessageField` (a classic script loaded before Alpine, so `alpine:init` finds it): a **Write /
Preview** switch (hidden without JavaScript, where the plain textarea works) and a "Markdown: ..." help line. Choosing Preview posts the text
once with `htmx.ajax` (not while typing: the textarea is hidden while the preview shows; `hx-params="message,csrfmiddlewaretoken"` on the
wrapper keeps the rest of the form -- the transfer's password, the recipients -- out of the request) to `POST /transfer/message/preview/`
(`file_transfer:message-preview`, `@login_required`, **`FT_PREVIEW_USER`** 120/min per user) or, on the anonymous send page,
`POST /transfer/send/anon/message/preview/` (`anon-message-preview`, a 404 while anonymous sending is off, **`FT_PREVIEW_ANON_IP`** 60/min
per IP). Both answer `partials/message_preview.html` (`no-store`; the text is read stripped, as stored; a text over 2,000 characters answers the
service's `validate_message` wording, "Message must be at most 2000 characters."; an empty one "Nothing to preview yet."), CSRF-protected,
and **204 over the limit**, which the script turns into "The preview is busy. Switch back and try again in a moment." in the pane rather
than keep a preview of older text (unlike Notes' live preview, which keeps the last). A session that ended (the `HX-Redirect` answer, caught in
`htmx:beforeOnLoad`) shows "Your session has ended. Sign in again to preview." in the pane instead of leaving the page, and a refused save
that marks the textarea `aria-invalid` while Preview shows switches the field back to Write. Every message box (the Request files page and a
request's Settings included) has `maxlength` 2,000. Distinct from `FT_PREVIEW_IP` (file previews,
#311). **Emails:** none renders the Markdown (a mail client can't be trusted to
show where a link goes): the file request invite's HTML part shows the message as escaped plain text with line breaks, as before, its text part
and the recipient email of a send (text only, so SES escapes it) carry the **source as typed**. **API:** the message fields
are still plain strings; only their OpenAPI description now says Markdown (`MESSAGE_DOC`, 2.21.1). Existing plain messages render the same
except where they contained Markdown characters (`*`, `#`, `-` at a line start, ...) and a single newline is still a line break. Privacy
Policy: nothing new is collected, `TERMS_VERSION` not bumped. Tests: `apps/file_transfer/tests/test_markdown_message.py`; AI case FT-73.

**Abuse reports, takedown and the block list** (issue #59, deferred from #55's phase 3 spec
section 16): the download page has a "Report this transfer" link (an htmx-collapsed
`AbuseReportForm`, `views.download.report_transfer`, `POST /t/<slug>/report/`) -- reason, optional
free-text details (2,000 chars) and an optional reporter email, no login and **no password**
(reporting must work for anyone who merely has the link, not just someone who could unlock it).
Only for a transfer that's currently *available*: an already-unavailable one returns `HX-Refresh`
(this endpoint is only ever posted to via htmx, so `_unavailable`'s full 404 page -- a status
outside this app's `htmx-config` swap list -- would otherwise just sit there doing nothing; a
full-page reload lands on the ordinary neutral "no longer available" page instead). Rate limited
per IP (`FT_REPORT_IP`, strict) and per transfer (`FT_REPORT_TRANSFER`, looser -- many different
IPs genuinely reporting the same transfer shouldn't be throttled by the IP rule alone); the
per-transfer rule is *peeked* before validation/creation and only actually counted (`hit_value`)
once `services.reports.create_report` succeeds, so a run of failed attempts (bad reason, the
dedupe window) can't exhaust a transfer's whole budget before a genuine report gets through, and
the slug is looked up before this key is ever touched so a made-up slug can't create one either.
`create_report` also dedupes an obvious repeat (same *normalized* IP, same transfer, within a
10-minute window) as a `ValidationError`, shown as a form error rather than a second row --
normalized with `apps.core.ratelimit.normalize_ip_for_key` (an IPv6 address collapsed to its /64,
an IPv4-mapped IPv6 address unwrapped to plain IPv4), the same helper rate limiting itself uses,
so the same visitor can't dodge the window just by reporting from a different address in their own
/64.

**Takedown** is a distinct terminal status, `TransferStatus.TAKEN_DOWN`, not a reuse of `DELETED`
-- so the dashboard, the API and any future reporting can always tell an admin takedown apart from
the sender's own delete-now, even though both end the transfer and delete its files (including the
"download all" zip) the same way (`services.lifecycle.end_transfer`). `services.takedown.take_down_transfer`
records `taken_down_by`/`taken_down_at`/`takedown_reason` and marks every pending report against
the transfer `ACTIONED` -- **inside the same transaction as the status change**, via
`end_transfer`'s `before_delete` hook, and *before* the S3 delete is even attempted: if that call
raises (an S3 outage), the admin still sees an error, but the transfer isn't left stuck `ACTIVE`
with its reports still `PENDING` -- `files_deleted_at` simply stays null until a retry (or the
deferred-deletion sweep, see below) succeeds. It's reached only from the admin
(`apps.file_transfer.admin`), never a dashboard or API action a sender can trigger:
`TransferAdmin`'s bulk "Take down selected transfer(s)" action and `AbuseReportAdmin`'s "Take down
the reported transfer(s)" action (which dedupes the selected reports down to their distinct
transfers first) both go through the same two-step confirmation flow as `CreditTransactionAdmin`'s
credit adjustment tool -- an intermediate page (`admin/file_transfer/takedown_confirm.html`)
collects a `reason` (**always** shown to the sender, on the dashboard and in the email if
notified -- never who reported it), a separate `internal_note` (staff-only, never shown to the
sender anywhere), and a "notify sender" toggle, **default off**: the notification email only goes
out when staff explicitly opt in. That choice is recorded on the transfer itself
(`Transfer.takedown_notify`) rather than only passed as an argument, so if the S3 delete above
fails and `jobs.expire_transfers`'s deferred-deletion sweep is the one that eventually finishes it,
the sweep honours the choice staff actually made for a `TAKEN_DOWN` transfer instead of its own
always-notify default (every other ended transfer still gets the sweep's normal behaviour). The
notification email itself (`services.emails.send_files_deleted_notification`) uses wording distinct
from an ordinary expiry/deletion ("your transfer was removed", optionally including the reason --
already visible on the dashboard either way) since "deleted and no longer available" reads like the
link simply ran its course; it's sent to `sender_email` when the transfer has no `owner`
(anonymous), rather than silently doing nothing. The public page shows the same neutral "no longer
available" message as any other unavailable transfer; the owner's dashboard shows `TAKEN DOWN` plus
`takedown_reason` (never `takedown_internal_note`, never the reporter's identity); the API reports
`status: "taken_down"` like any other terminal status, no schema change needed.

**The block list** (`BlockedSender`: `kind` `EMAIL`/`IP`, an exact email or a `*@domain` wildcard
(matches only that exact domain, not its subdomains) or an IP address/CIDR -- IPv4 and IPv6 both,
`services.blocklist`) is checked at every point a transfer's sender identity is established,
confirmed, or used to send again: logged-in draft creation (`views.send.send_page`, on the owner's
email + client IP) and `POST /api/ft/transfers/`; logged-in finalize/send
(`services.send.finalize_send`, now on the owner's email *and*, when the caller has one, the
client IP -- threaded through from both the web send page and the JWT API's finalize endpoint);
anonymous draft creation (`views.anonymous.send_page`, IP only -- no sender email exists yet);
anonymous email confirmation, both when it starts (`services.anonymous.start_confirmation`, the
address just typed in) and when it completes (`services.anonymous._activate`, the confirmed
address plus the confirming IP); and, on an *existing* transfer, adding recipients
(`services.actions.add_recipients`), resending a recipient's email
(`resend_recipient_email`), and re-enabling (`reenable_transfer_action`) -- all three are send
paths too (a blocked spammer could otherwise keep emailing new addresses, or re-enable a disabled
transfer, from anything they already had running), checked against the owner's email plus `ip`
when the caller has it. **Decision**: blocking a sender otherwise leaves their *existing* transfers
running -- it only stops these send paths and starting a new one. The block-sender confirmation
form has two opt-in (default off) extras: "also take down this sender's other active transfers"
(`services.blocklist.active_transfers_for_sender` + `services.take_down_transfer` per match;
requires the `takedown_transfer` permission even for a staff user who otherwise only has
`add_blockedsender`, checked separately so the checkbox can't be used to bypass that permission),
and, for an owned transfer, "also deactivate the sender's account" (sets `User.status` to
`STATUS_INACTIVE`, which `JWTAuth` and session login already reject on their own -- belt-and-
suspenders alongside the email block, since a logged-in sender could otherwise dodge it via
`PUT /api/account`). `block_ip` itself defaults **off** on this form (a shared/CGNAT or office IP
can put unrelated senders behind the same address). A block never says *why* --
`blocklist.BLOCKED_MESSAGE`, "Sorry, you can't send transfers at this time" -- rendered as a plain
403 page for the two draft-creation checkpoints (nothing to submit yet) and surfaced through the
existing `ValidationError`/422 machinery everywhere else (`blocklist.BlockedSenderError` is a
`ValidationError` subclass, so every existing `except ValidationError` already handles it
correctly, and a new `services.actions.TransferHeldError` -- see auto-hold below -- follows the
same pattern); the JWT API instead maps `BlockedSenderError` to 403 specifically (catching it
before the generic `ValidationError`-to-400 mapping), per the issue's decision that a block is
worth its own status there. Re-blocking a value whose earlier block had lapsed *reactivates* that
row (clears `expires_at`) rather than silently creating nothing, which is what a plain
`get_or_create` used to do since it matched an expired row without checking `expires_at` at all;
looking only among *active* rows also means two identical active rows (nothing stops that through
the admin's own CRUD) can no longer make that lookup raise `MultipleObjectsReturned`.
`BlockedSender.clean()` validates `value` against `kind` (a real email or `*@domain` wildcard; a
parseable IP/CIDR) and refuses a second *active* duplicate -- an *expired* duplicate is fine, since
that's just the value's block history and a `UniqueConstraint` can't distinguish the two without a
condition awkward enough (`expires_at IS NULL OR expires_at > NOW()`, not something either SQLite
or Postgres can index portably as a fixed condition) that it wasn't judged worth adding; the
application-level check in `clean()` plus `services.blocklist`'s own "look only among active
entries" logic cover the same ground without it. `TransferAdmin` and `AbuseReportAdmin` both offer
a "Block sender of this transfer" convenience action (`services.blocklist.block_transfer_sender`,
same two-step confirmation shape as takedown); `BlockedSenderAdmin` itself is plain CRUD for staff,
with `expires_at` for a temporary block.

**Auto-hold** (optional, `FileTransferSettings.auto_hold_report_threshold`, `0`/default = off) puts
a transfer on hold once it has that many *pending* reports from *distinct, normalized* IPs
(`services.hold.maybe_hold_for_reports`, called from `create_report`) -- counting normalized keys
(`apps.core.ratelimit.normalize_ip_for_key`, same as the report dedupe above and rate limiting
itself) rather than raw report rows or exact stored addresses, so one visitor mashing "report"
can't hold a transfer alone, and one host can't reach the threshold alone just by rotating its
address within its own /64. **Caveat, worth documenting because it's easy to assume otherwise**:
this only raises the bar, it doesn't remove it -- anyone genuinely controlling N distinct real IPs
(N distinct /64s, for IPv6) can still trigger a hold alone, so pick `auto_hold_report_threshold`
with that in mind rather than as a hard guarantee of N distinct reporters. **Decision:** the hold
itself is a plain flag, `Transfer.held_for_review_at`, never `TransferStatus.SUSPENDED` -- that
status is owned by `services.metering` (out-of-credits) and is undone by the `credits_added` signal
and deleted by that status's own grace-period job (`delete_files_past_grace_period`); an abuse hold
must survive both untouched, so it needed a mechanism neither of those two look at. A held transfer
keeps whatever status it already had (normally `ACTIVE`) underneath: `services.downloads.is_available`
treats a non-null `held_for_review_at` as unavailable (same neutral page, so every public download
endpoint -- the page itself, per-file/zip download, zip status -- already refuses it for free), and
`services.metering.meter_transfer` skips billing while it's set (re-checked under the row lock, and
`jobs.meter_transfers`'s own query also excludes held rows up front) -- no backlog accumulates, the
same way none does across a disabled/suspended stretch. `jobs.expire_transfers` also skips the
"expires tomorrow" reminder for a held transfer (misleading when the link doesn't work right now)
but still lets it expire naturally on schedule if its `expires_at` passes -- the retention promise
holds regardless of an ongoing review.

**A hold freezes the transfer** (`services.actions._require_not_held`, `TransferHeldError`): while
`held_for_review_at` is set, every owner action on it is refused except *disabling* it outright --
add recipients, resend, extend/shorten expiry, change max downloads/password, delete now, and
re-enable are all blocked, web-side with a plain error in the dashboard row (422, same as any other
`ValidationError`) and API-side with **409** (`TransferHeldError` mapped before the generic
`ValidationError`-to-400 mapping, the same pattern `BlockedSenderError`/403 uses -- 409 was picked
over 400 as a better fit for "the resource is in a conflicting state", and is documented here since
the issue left the choice open). Disabling stays available regardless: taking the link down
entirely is never something a hold should prevent.

Staff release a hold from `TransferAdmin`'s "Release abuse-review hold" action (dismisses its
pending reports at the same time, so the very next report doesn't immediately re-trigger it, and
resets the billing clock -- `last_billed_at = now`, same as `services.metering.reenable_transfer`
does for a suspended transfer coming back, so a held stretch is never billed for after the fact) or
take the transfer down instead; dismissing the *last* pending report against a held transfer through
`AbuseReportAdmin`'s "Dismiss" action releases the hold too (`services.reports._release_hold_if_clear`).
No staff-notification email on a hold -- there's no `ADMINS`/admin-email setting in this project to
send one to, so this was skipped rather than invented (see Known gaps).

**Admin permissions** (issue #59 code review): a plain `ModelAdmin` action is independent of
`has_change_permission` (same as Django's own built-in `delete_selected`), so without an explicit
check, any staff user who could merely *view* the transfer or report list could take a transfer
down (permanently deleting its S3 objects), release a hold, dismiss a report, or add block-list
entries. `take_down_action`, `release_hold_action` (both on `TransferAdmin`) and `dismiss_action`
(on `AbuseReportAdmin`) all require a new custom permission, `file_transfer.takedown_transfer`
(`Transfer.Meta.permissions`); `block_sender_action` on both admins requires the model-default
`file_transfer.add_blockedsender`. Superusers pass implicitly, same as every other permission
check in this project. `take_down_action` and `block_sender_action` go through an intermediate
confirmation page before applying; `release_hold_action` and `dismiss_action` apply immediately
from the changelist, same as Django's own built-in actions.

### File requests

Issue #306 (`models/request_invite.py`, `services/requests.py`, `request_access.py`, `request_uploader.py`,
`request_upload.py`, `request_invites.py`, `request_notices.py`, `views/request_public.py`,
`request_upload.py`, `request_owner.py`, `api/requests.py`, `schemas/request.py`, `forms/request.py`,
`templatetags/ft_ui.py`, migration `0009_file_requests`). A **request** is a link the owner (signed in) sends
so that *other people* upload files to them. While it is **Open** people with access upload and remove their
own files; once it is **Done** the same link shows the download view to the same people. The owner downloads
from the dashboard at any time. Only signed-in users create requests.

- **A request is a `Transfer`** with `kind='request'` (`TransferKind`; `send` is the default), so storage,
  metering, the download page and its zip, expiry, suspension, takedown, auto-hold and the block list apply
  unchanged. New `Transfer` columns (all with a `db_default`, the #102 lesson): `kind`, `title` (100),
  `upload_audience` (`anyone` / `signed_in` / `selected`: `UploadAudience`), `max_files` and
  `max_total_size_bytes` (null = the site's `logged_in_max_files` / `logged_in_max_total_size_bytes`,
  `Transfer.effective_max_files` / `effective_max_total_size_bytes`), `done_at` (**Open vs Done is this
  column, not a status**), `done_by_user` / `done_by_name`, `upload_notice_due_at` / `upload_notice_since`
  (the debounce, below; a partial index on the first). A request is `ACTIVE` from creation (no draft),
  `completed_at` and `last_billed_at` set then, `max_downloads` null and `notify_on_download` false.
  `Transfer.display_name` is the title (see "Titles" below), so the emails and the metering line that name a transfer
  name it. `TransferFile` gained `uploaded_at` (set for **both** kinds by `complete_file_upload`),
  `uploader_user` (SET_NULL), `uploader_name`, `uploader_email` (copies at upload time),
  `uploader_token_hash` (an anonymous uploader's browser, the `anon_session` HMAC pattern) and
  `uploader_ip`. `RequestInvite` (a separate model from `TransferRecipient`, so a send's recipients and a
  request's invitees never mix; unique on `(transfer, Lower(email))`). `size_bytes` is always the sum of the
  *uploaded* files (`requests.refresh_size`), so the owner is billed for what is stored; no creation price,
  uploaders never pay. **The sends' surfaces list sends only**: the dashboard's Sent tab, `GET /api/ft/transfers`
  and the transfers endpoints by id filter `kind='send'`, and `update_settings`, `add_recipients` and
  `resend_recipient` 404 a request.
- **Creating** (`services.requests.create_request(owner, RequestOptions, ip=, charge=)`, shared by the form and
  `POST /api/ft/requests`): the title (optional since issue #318: control characters removed, stripped, at most 100, blank for none; `limits.clean_title`), the message
  (`validate_message`), the audience, the invitees (the `limits.validate_recipients` rules, at most
  `logged_in_max_recipients`, normalised by `request_invites.normalize_invite_email`: domain lower-cased;
  required for "Only these people", ignored otherwise), `max_files` 1 to the site's, `max_total_size_bytes` 1
  to the site's, the expiry (`resolve_expiry`) and the password. Then the block list (the owner's email and the
  client IP, `BlockedSenderError`: 403 page / API 403) and a balance of at least `MIN_BALANCE_TO_SEND`
  (`InsufficientCreditsError`: 422 with the message / 402). `charge` is called with the invite count after every
  check and before anything is created: `requests.charge_request_creation(user, n)` spends one hit of
  **`FT_REQUEST_CREATE_USER`** (30/hour per user) and `n` hits of `FT_RECIPIENT_EMAIL_USER`, so a refused request
  spends nothing and one over the budget creates nothing (429). A field problem is a `ValidationError` **keyed by
  the field name** (`{'title': ...}`), which `forms.request.add_service_errors` shows under the field and the API
  turns into `field: message`. The invite email is `emails.send_request_invite` on commit.
- **Access** (`services/request_access.py`, `check_access(transfer, user, session) -> Access`), in this order for
  every request page and endpoint (upload, remove, done, download, zip, unlock): the owner, signed in, passes
  everything (never asked for the password); a **password**, if set, is the existing unlock page and rules
  (`FT_UNLOCK_IP` / `FT_UNLOCK_TRANSFER`); then the **audience**: `anyone` needs nothing, `signed_in` a session
  (`NEEDS_SIGN_IN` redirects to the login page with `next=/t/<slug>/` -- always the page, built with `reverse`, never
  the POST-only URL being answered, e.g. `/t/<slug>/upload/done/` --, the terms gate not applying to `/t/`), `selected`
  a session whose account's email matches an invite ignoring case **and** is confirmed (a matching unconfirmed
  account is `NEEDS_CONFIRMED_EMAIL`: "Confirm your email address to use this link." with the resend link; anyone
  else `NOT_INVITED`: "This link is for specific people." and a Sign out button, naming no invitee). The same
  audience applies to downloading after Done; there is no separate setting.
- **The link** is the existing `/t/<slug>/` (so nginx, `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` and the terms gate
  already treat it right). `views.download.download_page` and `unlock` branch on `transfer.is_request` into
  `views.request_public.render_request_page`: the gate (`request_gate.html`, 200 for the password, 403 for the
  other two), the **upload page** (`request_upload.html`, while Open) or `download.html` (Done, with the uploader
  names shown only to the owner). Every unavailable state is the same neutral page as a transfer's
  (`downloads.is_available`). `_password_gated_transfer` (zip, per-file download) applies `check_access` and also
  requires Done, **except for the owner**, who may download an Open request through the same endpoints (so the
  dashboard's Download and Download all reuse them; the zip widget takes `?area=zip-area-<id>` so several rows can
  have one, validated by `_ZIP_AREA_RE`). `PublicHttpRequest` moved to `views/types.py` and gained `.user`.
- **Uploading** (`services/request_upload.py`, JSON endpoints `/t/<slug>/upload/files/...` in
  `views/request_upload.py`: add, `parts/`, `resume/`, `complete/`, `remove/`, the same shape as the anonymous send
  ones, driven by `resumable_upload.js`, whose options gained `formId`, `confirmSubmit`, `confirmRemove` and
  `extraAddBody`). Each call spends `FT_REQUEST_UPLOAD_IP` (90/min) first; only once the request is found **and the access check
  passed** does it spend `FT_REQUEST_UPLOAD_TRANSFER` (3,000/hour per request across IPs, sized for a ~200-photo
  batch at about three calls a file; a made-up slug, or a visitor without the password or not invited, creates no
  key and spends none of it, so they cannot lock real uploaders out), then, signed in, `FT_UPLOAD_USER`.
  `add_file` runs **under the request's row lock** and `complete_file` / removal take it only for their database
  write (below): the request must be open, available and its owner's account able to sign in
  (`request_upload.require_accepting`, `NOT_ACCEPTING_MESSAGE`, "This link is not accepting files right now."; a
  deactivated owner's request takes no uploads),
  the per-file limit is the site's, `max_files` and `max_total_size_bytes` count **every** file of the request
  (every uploader's, finished or in progress; messages "This request accepts at most 10 files." / "... at most 2.0
  GB in total."), the block list is checked (the uploader's IP and, signed in, the account email: 403, the neutral
  message). `complete_file` also recomputes `size_bytes`, forgets a stale zip (`invalidate_zip`) and, unless the
  owner uploaded it, starts or pushes back the notice debounce (`uploaded_at` is the batch's clock).
  **S3 round trips stay out of the lock where they can** (review of #308): `complete_file` runs
  `CompleteMultipartUpload` + `HeadObject` (`uploads.finish_upload_in_storage`) outside any lock, then locks the
  request, re-checks `require_accepting` and flips the row with a conditional `UPDATE ... WHERE uploaded = false
  AND upload_id = <the one completed>`; if the request was closed (done, disabled, expired) or the file removed
  meanwhile, the object S3 just assembled is deleted again (and an unfinished row of a closed request dropped) and
  the upload is refused, so finishing and Done still resolve one way. A wrong size deletes the object, clears the
  row's `upload_id` and **persists** (the S3 step is outside the transaction); `resume_file` then starts the file
  over (`restart_upload`) instead of leaving it with no upload. Removal (`_remove`) locks, re-checks the request is
  open (uploader path), **re-reads the file row** (so a file that finished meanwhile is deleted, not aborted),
  deletes the row and refreshes `size_bytes`, and only after the commit aborts the upload or deletes the object,
  best effort and logged (a failure leaves an unbilled orphan the prefix sweep removes when the request ends).
  **Trade-off, accepted:** `add_file` still creates the multipart upload inside the lock, so the limits are decided
  under it (one cheap S3 call; creating it first would let a refused caller spend S3 calls). S3 error text never
  reaches an uploader: `ClientError`s on completing or listing parts are logged and shown as "Could not complete
  the upload. Please try again." (all send flows share `uploads.py`). An **uploader
  only ever sees and removes their own files** (`request_uploader.own_files`: this account, or this browser's
  token, which is made on the first upload and kept in the session as a raw token with only its digest stored;
  another person's file id is a 404); the typed name is remembered in the session. Unfinished uploads (`uploaded=False`) count toward the
  limits at their declared size, so on a link anyone can use a caller could otherwise hold the request's capacity
  without sending a byte: `cleanup_drafts` (`requests.cleanup_abandoned_files`) deletes one with **no part in S3
  yet after `ABANDONED_EMPTY_UPLOAD_AGE` (2 hours)** (a `list_parts` per such file; `NoSuchUpload` counts as no
  parts; an S3 error leaves it for the next run) and any older than `ABANDONED_UPLOAD_AGE` (24 hours). The owner's
  dashboard row lists pending files ("Upload in progress", no Download) with a Remove button, so a griefing file
  can be cancelled at once (`remove_file_as_owner`).
- **Done and reopen** (`requests.mark_done`, `owner_mark_done`, `reopen`). `mark_done` is one conditional `UPDATE ...
  WHERE done_at IS NULL AND status = ACTIVE` under the row lock; losing the race is a no-op answered as success. An
  uploader needs at least one uploaded file in the request ("Upload at least one file first."); the owner may do it
  with none. In the same transaction every file that is not `uploaded` yet (all uploaders') is deleted (their
  multipart uploads are aborted after commit), the pending notice is cleared and **only when someone other than the
  owner** did it the owner's in-app notice and email are queued. `reopen` is the owner's (dashboard, API): files
  stay, nothing is sent. The upload page's "Mark as done" and "Remove" go through a script-driven confirmation
  dialog (`window.ftAsk`, an Alpine `init()` method: an `x-init` expression that evaluates to a function is
  *called* by Alpine, which opened the dialog on load); Done is an htmx form (`HX-Redirect` back to the page with
  the flash "Thanks, <owner name> has been told."). The owner is named by the account name, never the email.
- **Notices to the owner.** *New files*: in-app only, **debounced**: every finished upload by anyone but the owner
  sets `upload_notice_due_at = uploaded_at + 15 min` (`request_upload.NOTICE_DEBOUNCE`) and `upload_notice_since`
  if the batch has not started; the job **`file_transfer.send_request_notices`** (every minute, lease 5 minutes,
  `jobs.send_request_notices` -> `request_notices.send_due_notices`) claims each due open request with a conditional
  `UPDATE` clearing `upload_notice_due_at`, counts the files uploaded since `upload_notice_since` (removed ones
  and the owner's own are not counted), resets it and writes one notification `3 new files in "Title"` (title cut to stay within 140;
  body "From Jane, john@example.com and 1 other"; url the dashboard's Requests tab; key
  `transfer_request_uploads:<id>`, `delete_for_key` then `notify`); an inactive owner is not told. *Done*:
  `transfer_request_done:<id>`, body `7 files, 1.2 GB. Marked done by Jane.` (`by someone` when anonymous without a
  name), which also deletes the pending uploads notice, and the email `emails.send_request_done_email` ("Your file
  request is done", the owner's **confirmed** address only, autoescaped HTML, nothing in the subject). Invite emails:
  fixed subject "You've been asked to upload files", title and message in the autoescaped body.
- **Invites** (`services/request_invites.py`): sent at creation and when an address is added; **Resend** per invitee
  has the same `actions.RESEND_COOLDOWN` and `FT_RECIPIENT_EMAIL_USER` budget as a transfer recipient's and the same
  refusals before the charge (actionable, not held, owner not blocked, cooldown); the send itself is claimed by a
  conditional `UPDATE ... WHERE last_sent_at IS NULL OR last_sent_at <= now - cooldown`, so two quick clicks email
  the invitee once (the loser gets the cooldown message). Removing an invitee stops their
  access; files they uploaded stay. The settings form's textarea is the whole invitee list (new addresses are invited,
  missing ones removed); invitees are kept while the audience is not "Only these people".
- **Changing** (`requests.update_request(transfer, data, ip=, charge=)`, the row locked for the write only): only the
  keys in `data`; the invite emails are validated and **charged before the lock** (`_plan_update` runs once to count
  new invitees, then again under the lock to decide; invitees a concurrent edit removed in between are charged for
  there, rarely), so a rate-limit write never joins the locked transaction; limits never below what is already uploaded ("Already N files uploaded; choose at least N.",
  "Already X uploaded; choose at least X."); switching to "Only these people" needs an address; the web form posts
  every field (a blank limit clears it, a blank password keeps it, `remove_password` clears it). A held request is
  frozen except disabling it (`TransferHeldError`: 409 on the API).
- **Dashboard.** `?kind=send|request` (default Sent) with **Sent | Requests** underline tabs (`data-tabs`) above the
  Active/Ended control, a **Request files** button next to **Send files**, `partials/request_row.html` for a request
  (Open/Done, status, file count and size, distinct uploaders, expiry, who marked it done; Manage: link + QR popup
  (`partials/request_qr.html`), the files with uploader and time, Download, a Remove per file, Download all, the
  settings form, the invitees with Resend, the download log). Disable, re-enable and delete now are the transfer
  actions and answer a request's row (`_row_template`); a non-htmx action redirects to the Requests tab. The row's
  Alpine state is `manage`, never `open`. Owner actions: `request-done`, `request-reopen`, `request-settings`,
  `request-remove-file`, `request-resend-invite`, the create page and `request-created`.
- **Billing, expiry, suspension, abuse**: exactly a transfer's (see above). The Costs page has the line "Request files
  from others: free to create; what they upload is billed to you per day like a transfer's storage." and counts
  requests with transfers ("active transfers and requests"). `TransferAdmin` shows `kind`, `title`, audience and Done
  (filter by `kind`), the file inline shows the uploader's name, email and **IP (staff only; `purge_download_ips`
  nulls it after 90 days)**, and a read-only invite inline; a taken-down request refuses uploads.
- **JWT API** (`api/requests.py`, `/api/ft/requests`, the same services; every schema is `FileRequest...`):
  `POST /requests` (201), `GET /requests` (`filter`, `limit`, `offset`), `GET|PATCH|DELETE /requests/{id}`,
  `POST /requests/{id}/done|reopen|disable|reenable`, `POST /requests/{id}/invites/{invite_id}/resend`,
  `GET /requests/{id}/files/{file_id}/url` (presigned, counted in the download log), `DELETE /requests/{id}/files/{file_id}`.
  400 validation (`field: message`), 402 credits, 403 blocked, 404 another user's (never 403), 409 held, 429.
  **Uploading through a request is web only.** CLI: `admin/filetransfer.py` `request-create|requests|request-get|
  request-edit|request-done|request-reopen|request-download|request-delete` (the link password via
  `FILETRANSFER_LINK_PASSWORD`, never an argument; `request-download` writes `.part` files, never overwrites without
  `--force`, flattens names). OpenAPI 2.8.0.
- **nginx** counts `/t/<slug>/upload/...` in its main per-IP zone like the other `/t/` shapes (nothing changed in the
  `infra` repo); the app's own `FT_REQUEST_UPLOAD_*` rules are the real limits.
- **Not done / accepted.** A "download all" zip being built while a file changes can be stale (the build uses its own
  snapshot; `invalidate_zip` leaves a `BUILDING` zip alone). A request cannot be marked done by an uploader while
  it is disabled or suspended (the link is unavailable). `TERMS_VERSION` was **not** bumped for the Privacy Policy lines
  about request uploaders (the owner decides). Out of scope: uploading through the API/CLI, emailing invitees when it
  is done, per-uploader limits, a separate download audience, max downloads, malware scanning.
- **Tests**: `apps/file_transfer/tests/test_requests_service.py`, `test_request_access.py` (the audience x password x
  visitor matrix), `test_request_upload_service.py`, `test_request_notices.py` (the debounce job, invites),
  `test_request_views.py`, `test_request_owner_views.py`, `test_request_api.py`, `test_request_admin_costs.py`,
  `admin/tests/test_filetransfer_requests.py`, the Playwright `tests_e2e/test_file_requests.py`, and the AI plan cases
  FT-54 to FT-63, MAIL-27, MAIL-28, NOTIF-31, NOTIF-32 and ADM-64.

### Promo codes

`apps.billing` (issue #70; `models/promo.py`, `services/promo.py`, `views/promo.py`,
`forms/redeem.py`, `admin_promo.py`, `jobs.py`, migration `0003_promo_codes`). A **promo code grants
credits** on redemption (`PromoCode.effect`, only `credits` so far: there is no purchase flow yet, #54,
so a discount has nothing to attach to; the field is the hook for percent-off / bonus-on-purchase
effects later, and "apply automatically at checkout" waits for #54 too). The design decisions are on
the issue (comment of 2026-10-31); the short version:

- **`PromoCode`**: `code` (unique, stored upper-case, letters/digits/hyphens 4-32,
  `models.promo.CODE_PATTERN`; matched ignoring case through `services.promo.normalize_code`; blank
  in the admin generates one from an alphabet without `0 O 1 I`), `credits` (1 to 1,000,000),
  `campaign` (free text, filterable, shown in the ledger line), `notes`, `active`, optional
  `starts_at`/`ends_at`, optional `max_redemptions` across all users, `claimed_count` (granted
  redemptions plus pending signup reservations, bumped with one conditional `UPDATE` so racing
  redemptions can't overshoot the cap), optional `new_accounts_within_days` (the account's
  `created_at` must be within it), `allowed_emails` (lower-cased list; empty = anyone),
  `created_by`. **`PromoRedemption`** is one user's use of one code: `status` `pending` (reserved
  at signup) / `granted` (`transaction` is the ledger row) / `released`; `source` `form`/`signup`;
  `credits` as granted. A partial unique constraint on `(code, user)` for pending+granted rows is
  the **once per user** rule (a user may redeem any number of *different* codes; a released
  reservation lets them redeem that code on the form later). `code` is `PROTECT`: a code with
  redemptions is deactivated, never deleted (the admin refuses it first). The ledger row is
  `CreditTransactionType.PROMO`, `source='billing'`, description `Promo code LAUNCH2026 (campaign)`,
  which is how the credits history names the code.
- **`services.promo.redeem(user, raw, source=)`**: one transaction with the code row locked:
  `find_code` (unknown, malformed or inactive -> `InvalidPromoCode`; `PromoCodeNotStarted`;
  `PromoCodeExpired`), `check_eligibility` (in this order: the email binding, where an outsider gets
  `InvalidPromoCode` so a guesser never learns whose a code is; `PromoCodeAlreadyRedeemed`;
  `PromoCodeExhausted`; `PromoCodeNewAccountsOnly`; `EmailNotConfirmed`, always required: no farming
  codes with throwaway signups), the conditional claim, the row (an `IntegrityError` is
  `AlreadyRedeemed`), `add_credits`. Refusals are `PromoCodeError` subclasses whose `message` is
  what the user sees, **specific where harmless**. An inactive or deleted user is `InvalidPromoCode`.
- **Signup** (the register page's optional field, through `apps.accounts.signup_codes`, see
  "Dependency rules"): `validate_for_signup(raw, email)` judges the code, its dates and the email
  binding (no account yet, so not the new-accounts window or the confirmed email) before the captcha,
  rate limited per IP; after `create_account` the handler's `attach` calls `reserve_for_signup`,
  which claims a use and writes a `pending` row (a cap reached in between is logged, never raised).
  **A reservation is honoured as judged at signup**: `grant_reservations(user)`, run by the
  `email_confirmed` receiver in `BillingConfig.ready()`, adds the credits without re-checking the
  code's validity, and leaves an in-app notification ("Your promo code added N credits", key
  `promo_granted:<code id>`, since the user isn't on a page that could show a flash).
  `release_stale_reservations()` (the daily `billing.release_promo_reservations` job) gives back the
  uses of reservations whose account is still unconfirmed `RESERVATION_MAX_AGE` (30 days) later. For
  an address that already has an account the register page's answer is unchanged whatever the code
  (#125) and nothing is reserved.
- **Web**: `billing/partials/redeem_form.html` ("Have a promo code?") is included by the account
  page's Credits section, the credits history page and the redeem link page; it needs no form object
  (`promo_code`, `promo_next`, `promo_error` are optional context). `POST /billing/redeem/`
  (`billing:redeem`, `views/promo.py`, the 422 convention: success is a flash "Added N credits with
  promo code X." and `hx_redirect` to the same-site `next`, a refusal re-renders the partial with the
  message; without htmx a refusal is an error flash). **Rate limits** `PROMO_REDEEM_USER` (10/hour)
  and `PROMO_REDEEM_IP` (30/hour) are charged before the lookup, so codes can't be guessed; the
  register page's code check shares the IP rule. The **redeem link** `GET /billing/redeem/<code>/`
  (`billing:redeem-code`) only shows the form prefilled; without a session it redirects to the login
  page with `next` and `promo=<code>`, the login page's "Create one" link forwards `?promo=` to the
  register page, which prefills its field from it (`signup_codes.QUERY_PARAM`).
  That sign-in page (`accounts/login.html`, only `?promo=` present) says "Sign in to redeem your
  promo code" whatever the code is, so it can't be used to probe codes; the form's `#promo-msg` is
  `role="alert"` so a refusal is announced.
- **Admin** (`admin_promo.py`, icons `fa-ticket-alt` / `fa-tags`): `PromoCodeAdmin` (list: usage
  "granted (+pending) / max", credits granted, last redeemed; `StateFilter` live / scheduled /
  expired / fully redeemed / inactive; search over code, campaign, notes and emails; the add form
  generates a blank code and takes `allowed_emails` as a textarea; **once claimed the code, effect and
  credits are read-only**, dates, cap, eligibility and notes stay editable; **delete only while never
  redeemed**; actions **Duplicate** (a copy with a fresh code) and **Export CSV**; the **Create many**
  tool at `bulk/` makes up to `BULK_MAX` (1,000) single-use codes with an optional prefix
  (`FAIR-7K3M9QX2WD`) under one required campaign and redirects to the list filtered by it with a
  "Download them as CSV" link, `export/?campaign=`), a read-only `PromoRedemptionInline` on the code
  page, and the read-only `PromoRedemptionAdmin` (search by user email or code, filter by status,
  source, campaign). `billing` is in `CASCADE_WITH_USER_APP_LABELS`, so deleting a user takes their
  redemptions (the code's use stays spent).
- **Not in v1** (deferred on the issue): discount effects and automatic application (#54), credit
  expiry (welcome credits, #160, are built apart from promo codes: see "Welcome credits"), revoking
  a redemption, email-domain eligibility, a per-user count, a credits budget per code, a Campaign
  model, a JWT endpoint, an email on redemption.
- **Tests**: `apps/billing/tests/test_promo_services.py`, `test_promo_views.py`, `test_promo_admin.py`,
  `apps/accounts/tests/test_register_promo.py`.

### Welcome credits

Issue #160 (`billing/models/welcome.py`, `billing/services/welcome.py`, `accounts/models/known_email.py`,
`accounts/services/known_emails.py`; migrations `accounts.0006_known_emails`,
`billing.0004_welcome_credits`; `docs/welcome-credits.md` has the admin-facing write-up). A
genuinely new account gets `BillingSettings.welcome_credits` credits (default 1,000, `db_default`
too; **0 turns it off**) once its email is confirmed, with no code to type. It is its own mechanism,
not a `PromoCode`: a promo code needs someone to type it and says nothing about whether the address
was ever used.

- **The rule.** A `WelcomeCredit` row (`billing`, one per user: a `OneToOneField`, the once-per-user
  guard) is opened `pending` by the `accounts.account_created` receiver
  (`welcome.on_account_created`, in the creating transaction and its own savepoint) for every new
  account **except staff and superusers, and only while the setting is above 0**. Accounts that
  existed before, and accounts created while it was 0, have no row and never get anything (turning
  it on later is not retroactive). `welcome.settle(user_id)` -- the `settle_welcome_credit` task,
  queued on commit by `on_account_created` for an account created already confirmed and by
  `on_email_confirmed` (the `email_confirmed` receiver) for the emailed link and a reset -- does
  nothing unless the row is `pending`, the user is confirmed and active and the setting is still
  above 0 (set to 0 meanwhile, the row waits) and is not staff (made staff later, e.g. by the
  admin's add form, it waits forever). Then it asks `known_emails.remember(user)`: true only
  for the **first account to have confirmed the address, or any variant of it, ever**. True: one
  transaction with `add_credits(type=WELCOME, description='A gift for your new account', source='billing')`
  (`CreditTransactionType.WELCOME`; the credits history hides a description equal to the type's
  label, which older rows have), the row `granted` (`credits`, `transaction`) and an in-app
  notification (key `welcome_credits`, its own savepoint). False: the row is `refused` with reason
  `address_seen`, and **final** (moving to a fresh address afterwards does not reopen it), and the
  user is emailed once.
- **Remembered addresses** (`accounts.KnownEmail`: `fingerprint` the primary key, `first_user_id` a
  plain UUID, `created_at`). The fingerprint is `HMAC-SHA256(SECRET_KEY, 'known-email:' +
  canonical)`, so the table keeps no address; **rows are never deleted with the user**, which is the
  point: closing an account, or moving it to another address, does not make the old address new.
  `known_emails.canonical_email`: lower-case, everything from the first `+` of the local part
  dropped for **every** domain, and for `gmail.com`/`googlemail.com` only also the dots, with
  `googlemail.com` read as `gmail.com`. It only ever *refuses* a grant, so it errs on being generous.
  **It is written when an address is confirmed, not at signup** (a deliberate narrowing of the
  issue's "at signup"): a signup proves nothing about the address, and if registering claimed it,
  anyone could register a victim's address, or a `+tag` of it, and have the owner refused. The places
  an address becomes confirmed call `remember`: `email_confirmation.send_email_confirmed` (the link,
  a reset, `inv users confirm`, all of which also use it) and the `post_save` receiver for an
  account created already confirmed, and the user admin when staff tick `email_confirmed` (it
  goes through `send_email_confirmed`). Both callers use `remember_quietly` (own savepoint, errors
  logged): remembering an address must never fail a confirmation or a sign-up. `remember` is
  first-come and idempotent, the primary key decides a race. `settle` calls it again itself, so
  an account that has a welcome row is covered even if a path forgot; one without a row is not. Two unconfirmed `a@` and `a+shop@` signups: whoever confirms first is the holder and the
  other is refused. The migration backfills confirmed accounts, oldest first; an address an existing
  account has already moved away from cannot be recovered. **Rotating `SECRET_KEY` silently makes
  every remembered address new again** (nothing else here is keyed so persistently): don't, or
  re-fingerprint first.
- **The refusal email** (`welcome.send_welcome_refused_email`, a `default` queue task through
  `enqueue_after_commit`; template `billing/emails/welcome_refused.html`, autoescaped, the greeting
  carries the user's free-text name; a fixed subject; nothing about the other account): sent to the
  confirmed address of an active user whose row is `refused`, claimed by a conditional `UPDATE` of
  `refusal_emailed_at`, so once per account however many times it runs. A switched-off setting sends
  nothing (there is no row to refuse).
- **Safety net.** The daily `billing.settle_welcome_credits` job (`welcome.settle_pending`) settles
  `pending` rows of confirmed, active, non-staff users and sends the email of a `refused` row whose
  task was lost (or whose send failed: when every backend fails the claim on `refusal_emailed_at` is
  released); both are idempotent, paged oldest first by keyset so rows it can never settle cannot
  starve the rest, and it does nothing while the setting is 0.
- **Admin.** The setting is on `BillingSettings`; `WelcomeCreditAdmin` is read-only (status, reason,
  credits, dates; filter by status and reason; the object is titled `<email>: <status>` and its
  ledger line is a readable link). `BillingSettingsAdmin` saves with "Billing settings saved." (a
  singleton's own name would double in Django's message). `KnownEmail` has no admin on purpose
  (hashes).
- **Tests.** `apps/billing/tests/test_welcome_credits.py` (marked `welcome_credits`: the root
  `conftest.py` has an autouse fixture that patches `welcome.configured_credits` to 0 for every other
  test, so no test creates rows or credits by accident) and `apps/accounts/tests/test_known_emails.py`.

### Credit usage report

Issue #347 (`billing/services/usage.py`, `usage_ranges.py`, `links.py`, `forms/usage.py`, `views/credits.py`, `views/usage.py`,
`api/usage.py`, `templatetags/billing_ui.py`, `static/billing/js/usage_filters.js`; no migration, no new table). The Credits page,
`/billing/credits/` (`billing:credits-history`, name unchanged), has two tabs: **Usage** (the default) and **History**
(`?tab=history`, the ledger, now with an **App** column, plus the promo code form). An unknown `tab` is Usage. The mock is
`docs/ui-design/mocks/credit-usage-report.html`.

- **Credits used** = what the ledger took out per app (`CreditTransaction.source`): spends **minus refunds** (a refund is
  subtracted in the period it was made, so a period can be negative in the table; a bar is drawn to `max(0, period total)`,
  taking negative app amounts off the positive segments, largest first: `views.usage.period_stack`, so the chart, the "Highest" line, the
  sentence and the y scale all use the same totals) plus negative
  adjustments. Credits added (purchase, promo, welcome, positive adjustment) are only a summary tile, by type. A source that is
  no registered product (`apps.core.products`), or blank, is `other`. Apps come in registry order; an app with no usage in the
  interval is not listed. Days are the account's (`user_tz`); a period is a whole day, week (Monday), month, quarter or year even
  where the interval cuts it short.
- **Periods** (`usage_ranges.RANGES`): last 7/30 (default)/90 days, this month, last month, this quarter, this year, last 12
  months, all time (from the first transaction), custom (`date_from`/`date_to`, put right when swapped, a future end cut to
  today, nothing before 2000). **Grouping** is `auto_group`: up to 31 days day, 190 week, 1,100 month, else year; more than
  `MAX_PERIODS` (120) periods is a `PeriodLimitError`, raised from the dates alone before any query.
- **`build_report(user, first=, last=, group=, apps=, lenient=)`** is two queries (a grouped aggregate with `Trunc*` in the
  account's zone, and the credits added by type); empty periods are filled in Python. `apps` limits the tiles, chart and table
  to those labels; every app with usage stays in the report with `shown` set, so a chip can be turned back on. A filter naming
  no app with usage shows nothing (the API) or, `lenient` (the web), everything.
- **Web.** The filters are a GET form (`#usage-filters`): Period is the themed select, Custom shows two core date pickers, Group
  by is radios styled as the segmented control (`aria-current`), the legend chips are `app` checkboxes. htmx refreshes
  `#usage-report` from `GET /billing/credits/usage/` on `change` (the Group by control comes out of band, since the period
  decides the suggestion) and the answer carries `HX-Push-Url` with the page's canonical address (defaults left out; `group`
  only when it differs from the suggestion; `app` only for a partial selection); opened without htmx the fragment redirects to the page;
  without JavaScript an Apply button submits the form. `usage_filters.js` forgets the chosen grouping, and an app filter
  naming every app, when the period or dates change, and keeps the last ticked app chip ticked ("At least one app stays shown." in `#usage-hint`). Parsing is lenient (`forms/usage.py`); the one refusal shown is the 120-period
  line (amber, `role="alert"`) with the suggested grouping applied. The fragment **and the full page's Usage tab** spend `BILLING_USAGE_USER` (60/minute per user,
  after the request parsed; a direct visit that redirects spends nothing, the History tab is not charged); over it the page is a
  429 with the filters, the message in `#usage-msg` and no report (`views.usage.limited_context`, no report query), and a refresh
  that works clears that line (an out-of-band `#usage-msg` in `usage_fragment.html`). The chart is server-rendered SVG like Short URLs' stats
  (no library): stacked bars, gridlines, a y axis, `role="img"` with a sentence, a `<title>` per segment, and the table has every
  number. Colours are the chart palette (below). An empty interval shows `core/partials/empty_state.html` and the tiles.
- **Chart palette** (`core/css/site.css`, `--c-chart-1` to `--c-chart-8` and `--c-chart-other`, light and dark values, the
  same in every colour scheme; docs/ui-design/README.md "Chart palette"): an app takes the slot of its place in the product
  registry (`UsageApp.slot`, `.color`), so it keeps its colour everywhere. Each is at least 3:1 against the card in every scheme
  and mode (`apps/core/tests/test_chart_palette.py`). Templates paint with `style="--chart: var(--c-chart-3)"` and the
  `.chart-fill` / `.chart-swatch` classes: no hex in a template.
- **"Top up" links.** Every link, email and notification that sends a user to add credits opens **History**, where the promo form
  is, and is built in one place: `apps.billing.services.credits_url(tab, absolute=False)` in Python and `{% load billing_ui %}{%
  credits_url 'history' %}` in a template (the products' `views/common.py` `credits_url()` helpers wrap it). A link about
  *usage* (the account page's **Credits** button, the Costs page heading, Receipts' "Balance" link) opens Usage.
  `apps/billing/tests/test_credits_url_guard.py` fails on any non-test file under `apps/`, `admin/` or `config/` that names `credits-history` or hard-codes `/billing/credits/` (only `billing/urls.py`, `services/links.py` and the page's own views are allowed).
- **API.** `GET /api/billing/usage` (`JWTAuth`, tag `Credits`; the caller's own usage; OpenAPI 2.20.0, 2.20.1 for the `app` wording): `range`, `date_from`,
  `date_to`, `group`, `app` (labels, repeated or comma-separated); answers `{date_from, date_to, group, timezone, balance, used, refunded,
  added: [{type, credits}], apps: [{app, name, used}], periods: [{start, label, total, apps}]}`, schemas `BillingUsage...`, period
  labels in the public wording. Strict, unlike the web: an unknown range, group or app, a malformed date, dates with a preset and
  more than 120 periods are a 400 with a `detail`; `BILLING_USAGE_USER` is charged after validation.
- **Tests**: `apps/billing/tests/test_usage_ranges.py`, `test_usage_service.py`, `test_usage_views.py`, `test_usage_api.py`,
  `test_credits_url_guard.py`, `apps/core/tests/test_chart_palette.py`, Playwright `tests_e2e/test_credit_usage.py`; AI cases
  BILL-40 to BILL-45. Not done: CSV download, a CLI command, a category per charge, opening a period's transactions from the chart.

### Costs page

`GET /billing/costs/` (`billing:costs`, `views/costs.py`, `billing/costs.html`, signed-in only; the
**Costs** button on the Credits page's header next to the Usage and History tabs, and the account page's Credits section) lists what every app
charges. **Prices are never written in a template**: each is read live from its settings singleton,
so the page follows the admin. `billing` can't import a product, so each product registers a
`costs` provider on its `ProductApp` (`apps.core.products`): a callable taking the user and returning
an `apps.core.costs.CostSection` (`lines`: `CostLine`s built with `free`, `charge` -- a price of 0
shows as Free -- and `storage`, the shared price, which the page links to; `usage`: lines about the
user's own allowance and what renews when, e.g. To-do's "This month: 4 of 10 free tasks used. The
allowance starts again on 12/01/2026." and Notes' next renewal; `footnote`: what happens when the
credits run out). The providers live in `apps/<product>/services/costs.py` and **read without
creating** a product account. **Storage is shown at the rate that accrues** (`daily_storage_rate`,
`daily_rate_text`, `storage_usage`: price x size, fractions kept), never at a product's resume
threshold (file transfer's `daily_cost`, Receipts' and To-do's `daily_storage_cost`, at least 1
credit): the daily jobs spend only the whole credits of the running total. Each line's note says
whether the user confirms the cost first (Notes, Short URLs, a Receipts re-run) or it is taken as it
happens (a To-do task beyond the allowance, a Receipts file, a renewal). A provider that raises is
logged and its section reads "not available right now"; the page stays up. The page is capped at
`MAX_QUERIES` (20) in its tests. The page shows billing's shared section (the storage price with a
2 GB x 30 days example, the welcome credits) and then **every** product, switched-off ones too (a
hidden app still charges), in the user's order (`products_for`). **A new product, or a new price,
updates its provider in the same PR**; `test_every_product_has_a_cost_section` fails on a product
without one. Tests: `apps/billing/tests/test_costs_page.py`; AI cases BILL-34 to BILL-37. The mock it
was built from is `docs/ui-design/mocks/costs-page.html`.

### Feedback

`apps.feedback` (issue #82) is the footer's "Feedback" page (`core/base.html` links to it with
`{% url 'feedback:submit' %}`; a template link isn't an import). It lives above `accounts` rather
than in `core` because it needs the user (the `created_by` FK, the submitter's address, a lookup of
superusers) and `core` can't import `accounts`; it sits in the same layer as `billing`.

- **Login required.** `GET/POST /feedback/` is an HTMX form view (`views/feedback.py`) that follows
  the 422 convention; success is `hx_redirect` to `/feedback/thanks/` (post/redirect/get, so a
  refresh never sends it twice). The `FEEDBACK_USER` rate limit (10/hour per user, because every
  submission emails every superuser) is checked only after the form validates, so rejected
  submissions don't spend it. No `/api/` endpoint.
- **`Feedback`** (UUID id, `created_at`, `updated_at`, `created_by` `SET_NULL`, `description` up to
  5,000 characters, `status` `new`/`in_process`/`closed`). `services.validate_description` strips
  the text and normalizes `\r\n` to `\n` (a browser submits `\r\n`, which would otherwise count
  twice against the cap); the form and `submit_feedback` both go through it.
- **Emails** (`services/emails.py`) are `django.tasks` tasks enqueued in `transaction.on_commit`
  from `submit_feedback`: a receipt to the submitter and a notification to every superuser who is
  `is_active`, has `status=ACTIVE` and a non-empty email (one `send_email` each; no active
  superuser logs a warning). Both pass an explicit autoescaped `html_body` (without one,
  `SesEmailBackend` sends `text_body` HTML-escaped inside a `<pre>`: since the E2E plan audit it
  escapes it, so a text-only email -- every file transfer email is one, carrying the sender's
  message and file names -- can't render markup; it used to be unescaped) and no feedback text
  ever goes into a subject.
  The receipt goes only to a user whose `email_confirmed` is true: `PUT /api/account` un-confirms
  an account on an email change but leaves the session valid, so otherwise someone could aim a
  receipt (their text and name) at a third party's address. Submitting is *not* blocked for an
  unconfirmed user, and superusers are still notified; the form and thanks page just leave out the
  "a copy will be emailed to ..." wording in that case.
- **Thanks page** is reachable only right after a submission: `feedback_page` sets a one-shot
  session flag and `thanks_page` pops it, redirecting to the form without it. A refused form
  (422) follows the slot convention (#224): the `Label: message` lines (`form_lines`) go in the
  `#feedback-msg` slot (`role="alert"`), swapped out of band for an htmx response (which also
  clears a leftover rate-limit message) and rendered in the page's own slot without htmx, and the
  same message shows under the textarea. Its messages are plain: "Write something before sending."
  and "Keep it to 5,000 characters or fewer."
- **Admin** (`FeedbackAdmin`): filter by status and date, search, everything read-only except
  `status`, no add permission, and bulk "Mark selected as New / In process / Closed" actions that
  set `updated_at` explicitly (`QuerySet.update` skips `auto_now`); the actions require the
  `change` permission (`permissions=['change']`), since an action ignores `has_change_permission`.

### Vendors

`apps.vendors` (issue #360, phase 1 of the W-9 Tracker plan; app label `vendors`) holds the user's vendor list
that Receipts built (issue #123, see "Receipts" > "Vendors") so that more than one app can use it: Receipts and
W-9 Tracker (phase 3a, see "W-9 Tracker") do. Products may not import each other, so the models and rules left Receipts for a non-product app
in the shared layer (`billing | feedback | vendors`). **It is not a product**: `VendorsConfig` registers no
`ProductApp`, so it is not in the menu, on the home page or in Settings > Apps, and can't be switched off.
Phase 1 moved the models and rules out of Receipts with no visible change; phase 2 (below, "The shared pages")
moved the Vendors page out of Receipts into `/vendors/` and added the vendor page.

- **Models** (`models/vendor.py`): `Vendor`, `VendorAlias`, `VendorAliasSource` and `MAX_VENDOR_NAME_LENGTH`,
  unchanged fields. **The tables and constraints keep their `receipts_` names** (`db_table = 'receipts_vendor'` /
  `'receipts_vendoralias'`, `receipts_vendor_user_name_ci`, `receipts_vendor_alias_user_key`,
  `receipts_ve_user_id_2e4a71_idx`); renaming them is a later cleanup. `Vendor.user`'s `related_name` is still
  `receipt_vendors`. `apps.receipts.models` re-exports the four names so Receipts' code and tests import them
  as before. `Receipt.vendor_ref` is a foreign key to `vendors.Vendor` (`related_name='receipts'`, `RESTRICT`).
- **Migrations: the models moved in state only.** `vendors.0001_initial` creates the two models inside
  `SeparateDatabaseAndState` (no database operations; it depends on `receipts.0006_exports`, whose chain
  created the tables), `receipts.0007_vendors_moved` (depends on it) alters `Receipt.vendor_ref` to point at
  `vendors.Vendor` and deletes the two models from Receipts' state, again with no database operations, and
  `vendors.0002_move_content_types` renames the `ContentType` rows (`receipts` -> `vendors`, models `vendor` and
  `vendoralias`) in place, so permissions, groups and admin history keep their ids (reversible; nothing to do
  on a fresh database; when both rows exist the old row's permissions the new row lacks move, the ones both
  have are replaced by the new row's for every group and user that held them (no duplicates), the admin's
  history entries are re-pointed and the old row goes; the reverse does the same the other way round). No SQL runs, so
  the previous release's container keeps working while a deploy migrates, and **existing vendors, aliases and
  their receipts are untouched**. Receipts' earlier migrations (`0003`, `0004`) keep working: they use the
  state of their time. `apps/vendors/tests/test_migration.py` checks the table and constraint names, that rows
  written by plain SQL on the old tables read through the new models, the content type move, and (with the
  autodetector) that migrations and models agree; `test_migration_executor.py` runs the migrations for real
  with `MigrationExecutor` (back to `receipts.0006` and forward again, a vendor, its alias, a receipt and a
  group's `view_vendor` surviving each way; it writes the migration history the `--no-migrations` suite lacks
  and removes it afterwards). They were also run forward and backward on Postgres by hand (the both-rows case
  included) when written.
- **Deploy notes.** The content types move in `vendors.0002`, which runs before the container swap, so for
  that short window the *previous* release's non-superuser staff lose the vendor admin permissions (its
  `ModelBackend` reads `app_label` from the database and now finds `vendors`; superusers are unaffected),
  and the old process may recreate a stale `receipts | vendor` / `receipts | vendoralias` content type (with
  no permissions) the first time it needs one. The new release behaves correctly either way and the stale
  rows are harmless. **`vendors.0003_drop_stale_content_types` (phase 2) removes such stale rows**, but only a
  `receipts | vendor` / `vendoralias` row that has **no permissions** (one with permissions is in use, so it is
  left alone); the admin's history entries of a row it removes are re-pointed to the `vendors` row first (a row
  with history and no `vendors` row to take it is kept); reversible as a no-op, idempotent, tested by calling the
  function (`apps/vendors/tests/test_stale_content_types.py`). It removes what exists when it runs; a row the previous
  release's container recreates during that same deploy is as harmless as before and goes the next time the function runs.
- **Services** (`services/`: `names.py` (`clean_name`, `normalize_key`, `check_name`), `aliases.py`,
  `matching.py` (`find_vendor`, `create_with_alias`, `match_vendor`, `vet_vendor`), `editing.py`
  (`rename_vendor`, `set_vetted`, `merge_vendors`, `delete_vendor`, `drop_if_orphan`, `lock_vendor`, which Receipts' `lock_vendor_for_assignment` calls and which returns the row read under the lock, or `None` when it is gone),
  `listing.py` (`list_vendors`, `filter_by_name`, `vendor_counts`, `suggest_vendors`, `with_alias_names`), `errors.py`
  (`VendorNameTaken`), all re-exported from `__init__.py`, whose docstring is the long version). The rules, messages and lock order are
  exactly those described under "Receipts" > "Vendors". What used to touch `Receipt` goes through the
  registry; the receipt statistics (`receipt_count`, `trashed_count`, `last_receipt_date`) stay Receipts':
  `list_vendors` and `suggest_vendors` take an `annotate` function (and `suggest_vendors` a `popularity`
  annotation to break ties by), which `apps.receipts.services.vendors.list_vendors` / `suggest_vendors` pass.
- **The registry** (`registry.py`): each app that uses vendors registers one frozen `VendorUse` from its
  `AppConfig.ready()` (`registry.register(use)`; the label is the key, registering it again replaces it;
  `registry.registered(*uses)` is the context manager tests use and `apps/vendors/tests/conftest.py` restores
  the registry around every test). The hooks, all with a harmless default so an app implements what it needs:
  `count(user_id, vendor_ids) -> {vendor id: rows}` (the **guard**: every row of the app that references the
  vendor, **whatever its state**: Receipts counts the ones in the Trash and an unfinished upload too, since they
  all stop the vendor being deleted; `user_id`, not a user, so the orphan check inside a receipt's transaction
  costs no extra query), `reassign(keep, others) -> list` (merge: re-point the app's rows; runs inside the merge
  transaction after the vendor locks; what it returns is handed back to the same app's `merged`),
  `renamed(vendor, old_name)` (Receipts rewrites `Receipt.vendor`) and `merged(keep, moved)` (Receipts
  re-checks duplicates). Two more are optional (default `None`): `exists(user_id, vendor_id) -> bool` (a
  cheap `.exists()` for the single-vendor questions, `registry.is_in_use` stops at the first app that says
  yes; without it `count` answers) and `annotate(queryset)` (the **display** number: adds the integer annotation `<label>_count` to a
  queryset of vendors in the same query, for the admin column, the list's "in use", the suggestions and the merge dialogs).
  **Which rows a number counts**: the guards (`count`, `exists`) count every row that references the vendor; the numbers a
  user sees (`annotate`, Receipts' column and card, the receipt count of the vendor field) leave out what the user can't
  see yet (a receipt with `uploaded=False`, an upload in flight) and keep the Trash. So a vendor whose only reference is an
  unfinished upload shows no receipts but still can't be deleted: the delete service refuses it with its message (the
  list's Delete button, read from the display number, is enabled in that one theoretical case: a receipt only gets a vendor
  once it has been uploaded). `noun` / `singular` name its rows in the messages ("ACME still has receipts. Merge
  it into another vendor instead of deleting it."). **Rename, merge and delete hooks are not caught**: an
  exception rolls the whole change back. The "try again" message of a merge that finds a row filed meanwhile,
  and the delete refusal of the same race, name only the apps that have rows on a re-check (with only
  Receipts registered they read exactly as before), or a neutral wording when the re-check finds none.
  Delete is refused while any app counts a row and `drop_if_orphan`
  only drops an unvetted vendor no app uses. **Lock order, for every hook**: vendor rows first
  (`FOR NO KEY UPDATE`, in id order), then the app's own rows; `drop_if_orphan` keeps its `SKIP LOCKED`
  because it is called with an app's row lock held. **Three optional hooks for the shared pages** (phase 2, all
  default `None`; **read-only and caught**: a provider that raises is logged with `logger.exception` and its
  column or section says "Not available right now.", its tabs are left out, the page stays up, like the account
  page's App actions): `column(user, vendors) -> VendorColumn | None` (one column on the list for the page's
  vendors, **one or two queries in all, never one per row**; `VendorColumn(heading, template, cells, icon='',
  numeric=False, width='9rem')`: the template is rendered once per vendor with `cell` (that vendor's entry of
  `cells`, `{}` if none) and `vendor`, **with no request** (up to 50 renders a page: a context processor would run for each);
  a cell whose template raises says "Not available right now." for that cell only, a template that can't be loaded fails the
  whole column, both logged), `section(user, vendor) -> VendorSection | None` (a card on the vendor's page:
  `VendorSection(template, context, scripts=(), link_url='', link_label='')`, the `AppActions` shape; the card is headed
  with the product's icon and name and, when it gives a link, that link on the right of the header ("View receipts")) and `tabs(user) -> [VendorTab]` (extra tabs after All / To vet / Vetted: `VendorTab(key, label,
  narrow)`, `narrow` takes the user's vendors queryset and returns the tab's; its count is that queryset's;
  `key` is what `?status=` carries; W-9 Tracker's "No W-9"). **`narrow` is guarded too**: a tab whose `narrow`
  raises, or whose queryset fails when counted or listed, is logged and left out, and when it was the tab asked for the page
  falls back to All; the tab providers are asked **once per request** (`list_context` takes the list `parse` was given). A `VendorUse.label` equals its product's
  label, which is how the pages find the product's name and icon and **the user's app order** (`ordered_uses(user)`:
  `products_for`, switched-off apps included, then any use that is no product); `visible_uses(user)` is the ones
  not switched off. The vendor field's suggestions are ordered vetted first, then by `usage_total`
  (`registry.annotate_usage`: the sum of every app's `annotate` count, **trashed rows included**, which is the
  count Receipts' `annotate` has always given), then by name, so an app gets its vendors suggested first by
  providing `annotate`; no new hook. Helpers the views use: `usage_of(user_id, vendors)` (`{id: [(use, rows)]}` **read from the
  `<label>_count` annotations the vendors already carry**, so the list, the suggestions and the merge dialogs ask the database
  nothing more; an app without `annotate`, or a vendor loaded without it, is counted with `count`; the views load their vendors
  with `list_vendors(..., annotate=registry.annotate_usage)`), `usage_by_vendor(user_id, ids)` (the same by `count`),
  `usage_text(pairs)` ("3 receipts", "3 receipts and 1 form"), `merge_usage`, `extra_tabs(user)`.
- **`activity` and `lookup_vendor`** (phase 3a). A seventh optional hook, `activity(user, year, vendor_ids | None)
  -> {vendor id: Activity}` (`registry.Activity(count, totals={currency: Decimal}, last_date)`, with `plus` to add two),
  tells what an app did with each vendor in a calendar year, **in one query**, for the vendors that have any
  (`None` asks for all of the user's). Receipts supplies it (`vendor_pages.vendor_activity`: the same definition as its
  reports and vendor card, live finished `processed` receipts by `receipt_date`'s year, currencies kept apart) and
  W-9 Tracker reads it through `registry.activity_of(user, year, vendor_ids)` (adds every app's answer up; an app that
  raises is logged and counts as having none) without importing Receipts: its "Missing W-9" list, the "Receipts <year>"
  column of its dashboard and the "Missing" state of its vendor cell. `services.lookup_vendor(user, name)` is
  `match_vendor`'s decision **without creating or changing anything** (a vetted match by key or name, then a near
  match on a vetted vendor, then an unvetted one), for an app that wants to *offer* a vendor and not file under it
  (W-9 Tracker's vendor field). `VendorAliasSource.W9` ("From a W-9", `vendors.0004`, choices only: no SQL) tags the
  names a W-9 teaches; a vendor's page says "from a W-9". **The vendors tests** (`apps/vendors/tests/conftest.py`)
  take W-9 Tracker out of the registry so they stay about Receipts plus their fake apps; the pages with both apps
  are tested in `apps/w9/tests/test_vendor_pages.py`.
- **Admin** (`admin.py`): the read-only `VendorAdmin` (the "In use" column is built from each app's `annotate` hook in the
  queryset, so the changelist costs the same queries for any number of rows, and sorts by the total; an app
  without `annotate` is counted per row), registered on `custom_admin_site`; `vendors` is in `CASCADE_WITH_USER_APP_LABELS`, so deleting
  a user with vendors still works. The admin URLs are `vendors_vendor_*` now.
- **The shared pages** (phase 2; `urls.py`, `views/`, `forms/vendor.py`, `templates/vendors/`, `static/vendors/js/`,
  `templatetags/vendors_ui.py`; mounted at `/vendors/`, `app_name = 'vendors'`; **the old `/receipts/vendors/...`
  URLs and their `receipts:vendor-*` names are gone, with no redirects**; the layout is `core/base.html`, not
  Receipts'). Every view is `@login_required` and another user's vendor is a **404**, never a 403. No rate limits
  (there were none). URLs: `vendors:list` (`/vendors/`), `list-partial` (`/vendors/list/`, htmx; a direct GET
  redirects; `HX-Push-Url` is the page URL), `detail` (`/vendors/<id>/`), `suggest` (the vendor field's listbox),
  `vet`, `merge`, `rename` (`<id>/rename/`) and `delete` (`<id>/delete/`).
  - **The list** (`views/listing.py`): tabs All / To vet / Vetted plus the apps' (`VendorTab`), search over names and
    aliases, 50 per page, the bulk bar and the row menu as before (Open vendor, Rename, Mark as (not) vetted, Merge
    into, Delete -- disabled while any app uses the vendor, "Only a vendor with no receipts can be deleted"; the
    nouns are the registered apps'). **One column per app that has a `column` hook, in the user's app order, a
    switched-off app's included**; the grid's tracks (`md:grid-cols-[...]`, built by `providers.grid_template` from each
    column's `width`) follow the columns; the cells are in the same `<li>` on a phone, under the name. A vendor's name
    links to its page; the Receipts cell's count links to the dashboard filtered to the vendor. The list's query count
    does not depend on the number of rows (a test pins it).
  - **`?from=<label>`** (only ever an app label; the merge dialog for one vendor takes the vendor as `?source=<id>`) is the app the user came from: it sets the back link ("<- Receipts", `ProductApp.url_name`) and
    is carried by the tabs, the search (a hidden input), the pager, the row links and every `next` (so an action comes
    back to the same page). It is **not a filter** (`ParsedVendorFilters.from_label`; `is_filtered` ignores it). An
    absent or unknown value falls back to the first app that uses vendors and is not switched off; none when every
    such app is off. The Receipts dashboard's Vendors link is `/vendors/?from=receipts`.
  - **A vendor's page** (`views/detail.py`, `detail.html`): the name, the Vetted / New vendor chip, **Rename...**,
    **Merge into...**, **Mark as (not) vetted** (a plain POST form, `next` = the page), **Delete** (confirmation modal;
    disabled while any app uses it: a focusable `aria-disabled` button described by a visible line giving the reason, in the row
    menu too), "Also known as" (each alias except the one for the vendor's own name, with its
    source: "read on a receipt", "set by you", "merged"; a source added later shows its choice label), then an empty `#vendor-msg` (`role="status"`, `aria-live="polite"`: where a merge that finds its vendor gone says so), then **one card per
    app that has a `section` hook**, in the user's order (a bordered `shadow-sm` card, the app's link in the header as in the mock). Rename and merge are the same dialogs as on the list, fetched into
    `#vendor-modal`; `then=detail` rides along (normalised by the views to `detail` or nothing, so nothing else is ever written into a link), so a **merge of this vendor into another continues to the kept vendor's
    page** (the page it was on is gone), and a rename stays on the page; deleting goes to the list (also when `next` is an absolute URL of the page that is gone: its path is compared).
  - **Receipts' column and card** (`apps/receipts/services/vendor_pages.py`, `partials/vendor_cell.html`,
    `vendor_section.html`): the cell is the live receipt count (linking to `receipts:dashboard?vendor=<id>`), "+N in
    Trash" and "last <date>", from **one query** for the page's vendors; the card is receipts **per year and currency**
    with their totals (never added across currencies), the latest date and "View receipts" (in the card's header), counting **what Receipts'
    reports count: live, processed receipts only** (`reports.report_receipts`; the card says so, and how many are in
    the Trash). Neither counts an unfinished upload (see the registry's rule above).
  - **The dialogs** (`views/actions.py`) keep their behaviour and messages; what they say about rows is built from the
    apps' `count`, so it is app-neutral ("All 2 receipts from ACME will show the new name", "Merged 2 vendors into ACME. 5
    receipts now show ACME."; with several apps "3 receipts and 1 form"). Those numbers **include receipts in the Trash**
    (a merge moves them too). A vendor used by nothing leaves the sentence out.
  - **The vendor field on a receipt's page stays Receipts'** (`receipts/partials/vendor_field.html`), but its suggestions
    (`vendors:suggest`), rename dialog (`vendors:rename`) and the combobox script (`vendors/js/vendor_combobox.js`) are
    here. Its **"Mark as vetted"** is Receipts' own view, `receipts:vet-vendor` (`POST /receipts/<id>/vendor/vet/`,
    `views/vendors.py`): `vendors:vet` knows nothing about receipts. It is a 404 for a receipt in the Trash (the page has no button
    for it) and, without htmx, a refusal is a flash message and a redirect back to the receipt.
  - **The account menu's Vendors item** is an `apps.core.account_menu.AccountMenuItem` that `VendorsConfig.ready()`
    registers (`label='Vendors'`, `url_name='vendors:list'`, `fas fa-store`, `active_app_name='vendors'`, `visible` = a
    registered app that uses vendors is **not switched off** for the user). **`core` keeps no knowledge of `vendors`**: the
    registry (`apps/core/account_menu.py`: `AccountMenuItem(label, url_name, icon, visible, active_app_name)`, `register`,
    `items_for(user)`, keyed by `url_name`) and the tag `{% account_menu_items %}` (`core/templatetags/account_menu.py`, rendered
    by `core/base.html` after Settings through `core/partials/account_menu_items.html`) are generic, like `products` and
    `app_actions`; a `visible` that raises is logged and hides the item, a `url_name` that doesn't resolve is skipped, the
    item is `aria-current="page"` on the pages of its namespace, and `apps/core/tests/test_account_menu_items.py` also checks that no
    non-test file of `core` names the vendors app. `vendor_chip` is in `vendors_ui` (Receipts' `receipts_ui` registers it too).
  - **Copy is app-neutral**: the shared templates talk about "everything filed under" a vendor and the nouns the registered apps
    give (`in_use_nouns`, "3 receipts and 1 form"), never about receipts alone. Design checklist (section 16): the list is a
    `shadow-sm` card, the empty list the shared `empty_state.html`, the tab counts the shared `{% pill %}`.
- **Unchanged**: the JWT API (`/api/receipts/vendors...` calls the same services; `docs/openapi.yml` is
  untouched) and the CLI.
- **Tests**: `apps/vendors/tests/test_views.py` (the list, the partial, the actions: the old Receipts vendor tests, moved),
  `test_pages.py` (columns in the user's order and a switched-off app's, a column or section or tabs hook (`narrow` included) or a cell
  template that raises, the query counts of the list, the detail page and the dialogs, `from`, a vendor's page and its Receipts card, the actions from that page, the menu item shown and
  hidden, the design checklist, a hostile `then`), `test_stale_content_types.py` (`0003`), the Playwright `tests_e2e/test_vendors.py` (open from
  the account menu, rename, merge, a vendor page), AI plan `tests_e2e/ai/vendors.md`; `apps/receipts/tests/test_vendor_pages.py`
  (Receipts' column and card) and `test_views_vendor_field.py` (the receipt-side parts). The vendors tests import Receipts'
  fixtures (`apps/vendors/tests/conftest.py`: tests are exempt from the import contract).
  `apps/vendors/tests/test_services_package.py` (no exported name is a submodule) and `test_registry.py` (a fake second app: merge re-points its rows and hears what
  moved, delete is refused while it has rows, `renamed` gets the old name, a failing hook rolls the merge or
  rename back), `test_migration.py` (above, plus `lint-imports`); Receipts' vendor tests, whose patch targets
  for `find_vendor` and `ensure_alias` are `apps.vendors.services.matching` / `editing`, and whose backfill
  test redirects the migration's `get_model('receipts', 'Vendor')` to `vendors` (same tables).

### Receipts

`apps.receipts` (issue #98; app label `receipts`) takes receipts and invoices the user *receives*
and extracts vendor, amount, date and a category with an OpenAI-compatible vision model. It is a
product (same layer as `qr_code`/`file_transfer`). **Built so far:** models, settings, the
`receipts` queue, uploads, the processing/AI pipeline, billing, jobs, admin (phase 1), email
intake (phase 2: the S3 poller, MIME parsing, `ingest_message`, `receipts_ingest_eml`) and the web
UI (phase 3, "Web UI" below) and the JWT API and `admin/receipts.py` CLI (phase 4, "API and CLI"
below; the API itself is described under "API" above).
Layout like `file_transfer`: `models/`, `services/`, `jobs.py`, `admin.py`, `checks.py`,
`management/commands/`.

- **Models.** `ReceiptsAccount` (pk = the user; `default_currency`, `sender_allowlist`, and the
  storage-billing state `stored_bytes`/`last_billed_at`/`accrued`/`billed_days`/`frozen_at`) is
  created lazily by `services.accounts.get_account`, which also seeds the 12 default
  `ReceiptCategory` rows and issues the first `InboxCode`. Codes are 8 lowercase characters from an
  alphabet without look-alikes (`i l o 0 1`), unique across *all* rows and never reissued: a
  regenerated code is retired (`active=False`, `retired_at`) and kept forever, with a partial unique
  constraint allowing one active code per account. `Receipt` is one stored file: `receipt_date`
  (the date on the document) is separate from `created_at`; `vendor`, `amount` (Decimal, 2 dp) and
  `receipt_date` are the *required* fields (all nullable/blank until filled); `notes` is the user's
  alone (max 5,000) and never touched by the AI or a re-run; trash is `deleted_at`, not a status.
  `status`: `received` -> `processing` -> `processed` | `needs_review` | `failed`, plus
  `waiting_for_credits`; `failure_reason`: `multiple_receipts`, `not_a_receipt`, `unreadable`,
  `unsupported_type`, `too_large`, `extraction_error`. Beyond the issue's list `Receipt` also has
  `preview_size_bytes` (so a purge subtracts exactly what was added), `upload_checksum_sha256`,
  `processing_started_at` (what `retry_due` uses to find a receipt stuck in `processing`) and
  `last_error`, and (issue #123) `vendor_ref` / `vendor_extracted` (see "Vendors");
  `InboundEmail` has `attention_notified_at`; `InboundMessage` has `failed_key`. `ReceiptsSettings` is a
  `SingletonSettingsAdmin` singleton (`price_per_file`, `max_file_bytes` 15 MB, `allowed_types`,
  `min_inline_image_px`, `max_files_per_user_per_day`, `max_inbound_rows_per_day`, `trash_days`,
  `max_pdf_pages_to_ai`, `max_ai_attempts`); the per-GB storage price is the shared `BillingSettings` one.
- **Storage.** `services.storage.get_storage()` builds the core `S3Storage` from the `RECEIPTS_*`
  settings with `signature_version='s3v4'` (required: `presigned_put_url` fails closed on a client
  that doesn't sign `Content-Length`). One bucket shared with file transfer; keys
  `receipts/users/<user_id>/files/<receipt_id>` (id only, never the filename),
  `.../previews/<receipt_id>.jpg`, `.../emails/<email_id>.eml`, `receipts/inbound/` for SES, and
  `receipts/failed/` for inbound messages that failed to ingest (see "Email intake").
  Everything of a user sits under one prefix so deleting an account is one `delete_prefix`: the
  `pre_delete(User)` receiver (`apps/receipts/apps.py`, `weak=False`) queues `delete_user_storage`
  on commit; `delete_prefix` raises on a per-key S3 error and the user row is gone, so the task
  queues itself again (`attempt` + 1, `run_after` a backoff when the backend can defer, else at
  once) up to `len(USER_STORAGE_RETRY_DELAYS)` times, then logs the prefix at error level and gives
  up. Tests swap in `FakeReceiptsStorage` (autouse in `apps/receipts/tests/conftest.py`).
- **Uploads** (`services.uploads`): `start_upload` validates (frozen account, size, allowed type --
  the claimed type is normalized, falling back to the extension for browsers that send none -- a
  base64 SHA-256, and the daily cap), creates a `Receipt(uploaded=False)` and presigns a single PUT with the exact
  `Content-Length` and `x-amz-checksum-sha256` signed in. The **daily cap** is a counter on the account
  (`ReceiptsAccount.intake_count` over a 24-hour window starting at the first file,
  `intake_window_started_at`; `accounts.take_intake_slot`, run under a row lock in the same
  transaction that creates the `Receipt`), deliberately not a count of `Receipt` rows (deleting
  receipts would free slots) and not the rate limiter (static rules, fails open, off under pytest);
  being a fixed window it allows up to twice the cap across a boundary, and email intake calls
  the same function, once per file. `complete_upload` checks the object's size, reads it back, compares
  `base64(sha256(data))` with the declared checksum **unconditionally** (not only when S3 echoes one
  back), sniffs the **magic bytes** (`documents.sniff_content_type`; a
  mismatch with the claimed type deletes the object and fails the receipt `unsupported_type`),
  computes the SHA-256 server-side, adds to `stored_bytes` and queues processing on commit.
  `cleanup_uploads` removes uploads not completed within 24 h.
- **Processing** (`services.processing`, task `process_receipt` on the `receipts` queue; read its
  module docstring). A conditional `UPDATE` claims `received`/`waiting_for_credits` -> `processing` (not before
  `next_attempt_at`, so a stray duplicate task can't skip a backoff);
  in the same `atomic()` it charges `price_per_file` **once per `attempt_id`** (`charged_attempt_id`;
  a price of 0 skips `spend_credits`). A frozen account or `InsufficientCreditsError` parks the
  receipt in `waiting_for_credits`. Input preparation (`services.documents`: HEIC -> JPEG via
  `pillow-heif` with the JPEG kept as the preview, downscale, an explicit `MAX_IMAGE_PIXELS` check
  (Pillow's process-wide limit is left alone) and an image shrunk to `MAX_IMAGE_SIDE_PX` *before*
  the EXIF rotation and the RGBA flattening copy it (a palette or 1-bit one is cut down with NEAREST
  to twice that first, before it is expanded to RGB), PDF text via `pypdf` under `PDF_TEXT_LIMITS`
  (2 MB decompressed **per stream** instead of its 75 MB default, `pypdf.apply_configuration`, per
  call; a PDF over it is refused, not rendered, since pdfium decodes the same stream with no limit of
  its own) or rendered pages via `pypdfium2` -- each page is sized with `get_size()` first and
  rendered at a scale that keeps its longer side within `MAX_IMAGE_SIDE_PX` (a page over 14,400 pt on
  a side is refused), the PIL image going straight to the JPEG encoder -- HTML -> text with the
  stdlib parser) **runs in a child process under a resource budget**, because a per-stream
  cap bounds nothing else: a 5 KB PDF whose page draws one 1.9 MB Form XObject 40 times needs 1.4 GB
  in pdfium (it decodes the form again for every use; 40 different forms do the same) and 40 big
  streams cost pypdf minutes of CPU. `prepare_input` starts `python -I documents.py` (the module run
  as a script: importing it as `apps.receipts.services.documents` would import the whole
  Django-dependent package, so it keeps no relative imports) with bytes on stdin and JSON on stdout,
  never touching the database, with an environment cut to `PATH`/locale (no keys), in its own
  session (`start_new_session`, so a Ctrl-C on a local worker doesn't reach it), with stderr dropped
  (the child also silences `logging` and `warnings`; nothing it writes is kept or logged -- only
  its exit status or signal name), under three limits: `RLIMIT_AS` = `RECEIPTS_DOCUMENT_MEMORY_MB`
  (default 1024; address space, not resident memory. Measured on Linux: ordinary receipts need
  96-128 MB, the worst legitimate input, a 48-megapixel HEIC or a 50-megapixel PNG, passes at 512
  MB, so the default leaves 2x; **Linux only**: macOS ignores `RLIMIT_AS`), `RLIMIT_CPU` =
  `RECEIPTS_DOCUMENT_CPU_SECONDS` (default 25; ordinary receipts measured 0.1-0.7 CPU s in the
  image, the worst legitimate ones, a 48 MP noise PNG or a 12 MP HEIC, 1.7-2.6 s; SIGXCPU, with
  `RLIMIT_CORE` 0) and a wall-clock `RECEIPTS_DOCUMENT_TIMEOUT_SECONDS` (default 60, 2-3x the CPU
  limit on purpose: CPU time doesn't grow with host load, so it is what refuses a CPU-heavy file,
  and the wall clock only catches a hang). `apps.receipts.checks` flags bad values, but **only a
  value that cannot work at all is an Error** (`receipts.E001` memory <= 0, `E002` timeout <= 0):
  `migrate` runs the checks and the deployed entrypoint has `set -e`, so an Error stops the whole
  site from starting. The rest are Warnings: `W003` memory under 512 MB (the measured value that
  passes a 48 MP photo), `W004` CPU under 1 s, `W005` timeout under 1.5x the CPU limit (or not above
  it). `W006` (`check_document_child`) runs the real child on a tiny text payload and warns if it
  can't read it (a missing capability for the user switch, an unreadable venv, a broken import); it
  is skipped with the sandbox off and under `DEBUG`, since a child start costs ~0.3 s. Before it
  sets its limits the child writes `1000` to `/proc/self/oom_score_adj`, so if the container's
  cgroup limit is hit first (RLIMIT_AS counts address space, not RSS) the kernel kills the child,
  not the worker (whose death restarts the container). **Container headroom: the worker plus
  `RECEIPTS_DOCUMENT_MEMORY_MB`** (one child at a time per `receipts` worker). A root worker starts
  the child as `RECEIPTS_DOCUMENT_CHILD_USER` (default `nobody`, no supplementary groups; empty
  disables; skipped when not root; a user that doesn't exist logs a warning once and runs it as
  root; a `PermissionError` on the switch, e.g. a container with `cap_drop` SETUID/SETGID, logs a
  warning and retries once as the worker's own user), so it can't read a 0600 env file; verified in
  the image. **The deployed `.env` is bind-mounted from the host, so that depends on the host
  file's mode: `chmod 600` it on the VPS** (`scp` without `-p` keeps an existing file's mode, and
  Docker Desktop ignores bind-mount permissions, so only Linux proves it). The Dockerfile sets
  `UV_COMPILE_BYTECODE=1` in the builder so the unprivileged child doesn't recompile pypdf and
  friends on every start. One child per receipt (~0.1-0.5 s). A pdfium failure (`_RenderFailedError`: pdfium reports a failed allocation as its
  own error, not `MemoryError`) after the child had mapped over 85% of its budget (`VmPeak`) is
  reported as over the budget; any other unreadable error whose `__cause__`/`__context__` chain
  holds a `MemoryError` is too.
  **Two kinds of failure.** Only outcomes that mean "this file is over the budget" raise
  `DocumentTooComplexError` (a subclass of `UnreadableDocumentError`, also raised for the per-stream
  cap, an image header over `MAX_IMAGE_PIXELS` and an absurd page size): the child ended with
  SIGABRT (a failed allocation under `RLIMIT_AS`), SIGSEGV, SIGBUS, SIGILL, SIGTRAP (native crashes;
  pdfium's out-of-memory crash on x86-64 is `int3`/`ud2`) or SIGXCPU, **exit status
  127 after the child announced it had started** (it writes `#started` to stdout once its limits are
  set; on x86-64 glibc's dynamic loader can end a child that used up its address space with
  `_exit(127)`, "cannot allocate memory for thread-local data", instead of SIGABRT -- found by CI;
  127 *without* the marker is a broken install and is retried), raised `MemoryError`, or replied
  `too_complex`. **SIGKILL is not one of them**: with the limits a file
  over its budget fails an allocation instead, so SIGKILL is the kernel's OOM killer, i.e. memory
  pressure on the container or host (the child is its first victim), and is retried.
  `processing._run` logs a warning with the receipt id (never content) and fails it as
  **`too_large`** (reused rather than a new reason, so no migration; its help text says "too large
  or too complex", and, like any `too_large`, it can't be re-run), refunded like every file that
  could not be read. Everything that says nothing about the file -- an ordinary non-zero exit, no or
  a malformed or undecodable reply (the reply is untrusted: `ok: null`, bad base64),
  SIGINT/SIGTERM/SIGHUP/SIGKILL, the wall-clock timeout, the child failing to start or to import a
  library (reply `failed`) -- raises `DocumentChildError`, deliberately *not* an
  `UnreadableDocumentError`: `_run` logs an **error** and treats it as a transient failure
  (`_transient_failure`, backoff, `max_ai_attempts`), so a hostile file still ends after a few
  budgets while a broken image or a mistaken setting doesn't permanently fail every receipt.
  Both the child and the in-process path go through `documents._prepare_guarded`, which maps
  unexpected exceptions (-> unreadable) and `MemoryError` (-> too complex) in one place, so unit
  tests with the sandbox off exercise the production branches. **This is a resource budget, not an
  isolation boundary**: the child has no keys in its environment and (as root's child) no root, but
  can use the network and read what its user can read, and a memory-corruption bug in pdfium,
  libheif or libde265 isn't contained by it; keep secret files 0600. `RECEIPTS_DOCUMENT_SANDBOX`
  (default on; off under pytest, which prepares in-process and monkeypatches inside; the `tests_e2e`
  server runs it for real) switches the child off. Preparation
  and the AI call (`services.ai`) happen outside any transaction; the result is applied under a row lock only if
  the receipt is still `processing` for the same `attempt_id`. A HEIC preview is
  written before its conditional `UPDATE`; if that matches nothing and no row references the key
  (the receipt was purged, or its user deleted, meanwhile) the object is deleted again. The AI client is
  `ai.get_client()` (tests: autouse `FakeAIClient`; the suite never touches the network); its
  `openai.OpenAI` comes from `apps.core.services.ai.build_openai_client` (shared with To-do, issue
  #183) and its reply is validated with pydantic (`ai.parse_response` first unwraps, through
  `apps.core.services.ai.unwrap_json`, one code fence, one-item list or
  JSON string around the object -- an OpenAI-compatible endpoint need not enforce the strict
  `json_schema`, and `qwen/qwen3.6-plus` replies `[{...}]` -- and logs the start of a reply that
  still fails, card-like digits masked), `payment_method` is masked to its last 4 digits (a run of 5+ digits
  joined by single spaces/hyphens, or 12+ digits joined by any whitespace, dots, hyphens or slashes;
  also for hand-typed values and the copy kept in `ai_result`), a `category` is matched case-insensitively against the user's own list. `document_number` is the receipt or invoice number, else an order
  confirmation's order number (the prompt asks for it), with a leading `#` dropped. **An Etsy order is
  filed under the vendor "Etsy"**, not the shop that sold it (`services.marketplaces`, a table of
  marketplaces and their email domains, Etsy's `etsy.com` only): the prompt says so, and `detect`
  makes it certain for mail -- the inbound email's From or envelope sender on a marketplace domain
  (a subdomain counts), or a forwarded `From:` line in the document's text with such an address (a
  forward by hand). Only the domain counts, never the display name. `vendor_extracted` is then the
  marketplace (the AI's reading stays in `ai_result`); a vendor the user set is kept. Tests:
  `tests/test_marketplaces.py`, `test_processing.py::TestMarketplaces`, AI case RCPT-77.
  Outcomes: more than one receipt -> `failed/multiple_receipts`; not a receipt ->
  `failed/not_a_receipt` (neither fills any field); a required field missing or confidence below
  0.5 (unless the user supplied all three) -> `needs_review`; else `processed`. `user_edited_fields`
  are never overwritten. **Transient** AI errors (timeouts, 5xx, 429, malformed reply) put the
  receipt back to `received` with `next_attempt_at` (5 min / 30 min / 2 h backoff) for the
  `retry_due` job -- neither `django.tasks` retries nor `run_after` (the Immediate backend rejects
  it) -- and after `max_ai_attempts` it fails `extraction_error`. **Refunds** go through
  `add_credits(tx_type=REFUND, source='receipts')` guarded by a compare-and-swap on `refunded_at`:
  for retries exhausted, a permanent AI error, and a file that could not even be read (no AI call
  was made -- a deliberate extension of the issue, which only mentions exhausted retries). A receipt
  the AI *did* answer about (not a receipt, several receipts, needs review) stays charged.
  `credits_added` fires for a refund too; that is fine, the receiver is idempotent. Duplicates
  (`services.duplicates`): another live receipt of the user with the same `sha256`, or the same
  vendor + date + amount (oldest wins; a receipt flagged *as a duplicate of this one* isn't offered
  back); dismissing sets `duplicate_dismissed`. Tasks are queued with
  `enqueue_after_commit` (`apps.core.services.queue`; on commit, a failure logged and swallowed -- `retry_due`
  re-queues receipts nobody picked up).
- **Vendors** (issue #123; since issue #360 the models, matching, aliases and the vendor-list rules live in
  **`apps.vendors`**, see "Vendors" below; Receipts keeps `services/vendors.py` as a module that re-exports
  them and holds what is about receipts: `assign_vendor`, `clear_vendor`, `lock_vendor_for_assignment`,
  `link_unlinked_receipts`, the receipt statistics and `VENDOR_USE`, its registry entry. The text below
  describes the behaviour, which did not change; `_find`, `_create`, `_vet` and the other private helpers
  it names are now `find_vendor`, `create_with_alias`, `vet_vendor`, ... in `apps/vendors/services/`.
  Migrations here: `0003_vendors`,
  `0004_backfill_vendors` (still using `apps.get_model('receipts', 'Vendor')`, as the migration state was
  then), `0005_unlinked_vendor_index` and `0007_vendors_moved`). A `Vendor` is one of a *user's* vendors (per user, like categories;
  `UniqueConstraint(Lower('name'), 'user')`); `vetted_at` null means only the AI read it. A
  `VendorAlias` is a name it is known by, stored under a normalized `key` (`normalize_key`: NFKC,
  casefold, Latin accents stripped, `&` -> "and", dots and apostrophes removed, other punctuation a
  word break, a leading "the" and trailing legal forms like LLC/Inc/Ltd/GmbH dropped, never down to
  nothing; `ACME Industries, LLC`, `Acme Industries LLC` and `ACME INDUSTRIES L.L.C.` are all
  `acme industries`); **a key belongs to one vendor per user** (`UniqueConstraint(user, key)`), which
  is what makes matching deterministic. `Receipt.vendor_ref` is a nullable FK with `on_delete=RESTRICT`
  (a vendor with receipts can only go through a merge; deleting the *user* still cascades through
  both tables) and `Receipt.vendor_extracted` is what the AI read, before matching. **`Receipt.vendor`
  (the text) stays**, kept equal to `vendor_ref.name`: search, duplicates, the CSV, the API schema,
  the CLI and the "required fields" all read it unchanged. Only processing, `update_receipt`,
  `rename_vendor` and `merge_vendors` write it (the last two with one `UPDATE ... WHERE vendor_ref`,
  setting `updated_at` by hand). `vendor_extracted` has a `db_default`, so the container still
  serving while `0003` runs (it doesn't know the column) can keep inserting receipts (the #102
  lesson).
  - **Matching** (`match_vendor`, run by `processing._fill_fields` unless `'vendor'` is in
    `user_edited_fields`), in the issue's order: (1) a *vetted* vendor, by alias (or by exact name)
    or by a near match (`difflib` ratio >= 0.92, both keys >= 6 characters, exactly one such
    vendor -- never a guess between two); (2) an *unvetted* vendor, by alias or exact name (the
    pipeline never builds on its own guesses); (3) otherwise a new unvetted vendor named as the AI read it, created in a savepoint
    that on `IntegrityError` (a sibling receipt of the same email creating it at the same moment)
    re-reads the winner's, with no lock on the account row. `find_vendor` looks up the alias key first and
    the exact name (case-insensitive) only when nobody holds the key; when they are two different
    vendors (a backfill leaves a vendor without the alias for its own name when another group claimed
    the key) the vetted one wins, the key's holder if both or neither are, so `match_vendor('Staples')`
    and `match_vendor('STAPLES INC')` can't disagree. A near match does not teach an alias. A
    new or unvetted vendor does **not** change the receipt's status. A re-run that matches another
    vendor deletes the unvetted one it left once it has no receipts (`drop_if_orphan`, called after the
    receipt row is saved, because until then it still references it; `lifecycle.purge_receipt` does the
    same).
  - **Teaching and vetting.** `update_receipt` takes `vendor` (a name) or `vendor_id` (one of the
    user's, `vendor_ref` after cleaning; both is an error keyed `vendor_id`) and calls
    `assign_vendor`: it moves *that receipt*, vets the chosen vendor ("the user confirmed it": a name
    typed in, picked, renamed, merged into or marked), points the alias for the name the AI read
    (`vendor_extracted`) at it so the next receipt read that way lands there, and drops the vendor
    left behind if it is unvetted and empty. **Teaching never takes a vetted vendor's own-name key**
    (`is_own_name_key`: `normalize_key(vendor.name)`; `point_alias`, `ensure_alias`, `vet_vendor` and `create_with_alias` are the other shared helpers): moving a receipt read as "Staples" away from
    the vetted `Staples` still moves the receipt but leaves `staples` with `Staples`, otherwise
    matching would send "Staples" and "STAPLES INC" to different vendors and renaming `Staples` would
    be refused as a clash with the thief. `teaches_extracted_name(user, extracted)` says whether a
    move teaches; the receipt page renders the "future receipts read as ... will be filed under ..."
    hint only when it does (`vendor_field_context`'s `teaches`), so the page never promises it. The
    alias of a typed name found by exact name is tagged `user`, not `extracted`. The vendor the receipt already has, by name or id, is a
    no-op, so saving other fields never vets anything. A typed name resolves to the user's vendor
    with that name or key, else creates a vetted one: typing `Staples Inc` over `Staples` files the
    receipt under the existing `Staples` (the page says so; "Rename vendor" is how to change a name).
    **Renaming** (`rename_vendor`) is the separate action that changes what every receipt of a vendor
    shows; it raises `VendorNameTaken(other)` (a `ValidationError`) when another vendor has the name or
    its key, which the page turns into an offer to merge into that vendor, and keeps both the old and
    the new name as aliases. `merge_vendors` moves receipts (link and text) and aliases to the vendor
    kept, in one transaction under row locks taken in id order, and vets it; it is also the one place
    that re-checks something, running `refresh_duplicate` on the live receipts it moved whose text
    changed (newest first, each flag saved before the next check so two copies don't flag each other,
    bounded by `MERGE_DUPLICATE_CHECK_LIMIT`, a dismissed flag respected), which is fine because a
    merge is an explicit, retroactive user action. `delete_vendor` refuses while it has receipts,
    trashed ones included. **No retroactive matching**: nothing but a rename or a merge changes
    receipts that already exist. **Lock order**: rename and merge lock vendors with
    `select_for_update(no_key=True)` (`FOR NO KEY UPDATE`: excludes each other but not a receipt being
    filed under the vendor) and then update their receipts, while processing holds a receipt lock and
    may then drop an orphan vendor; `drop_if_orphan` therefore locks the vendor `skip_locked` and
    leaves it for the next orphan check or the user when someone has it, instead of waiting (the
    other order would deadlock on Postgres). Saving a receipt that moves it to a vendor vets that
    vendor (an `UPDATE`) under the receipt's lock, so `update_receipt` first takes the target
    vendor's `FOR NO KEY UPDATE` (`lock_vendor_for_assignment`, before locking the receipt): vendor
    then receipt on every path. SQLite can't show a deadlock, so `TestLockOrder` asserts the order
    `select_for_update` is called in.
  - **Duplicates and search.** `find_duplicate` compares `vendor_ref` (or the text for a receipt
    without one); `ReceiptFilters.vendor` filters by vendor id; `q` also matches `vendor_extracted`
    (so a renamed vendor's receipts are still found by the old name); the CSV has a trailing
    `vendor_as_read` column.
  - **Backfill** (`0004`): per user, receipts with a vendor are grouped by stripped, casefolded text;
    each group becomes a vendor named by its most common spelling (receipts spelled differently get
    that text), vetted if the user typed any of them, with aliases claimed by vetted groups first, then
    by receipt count (own key, then the names the AI read), each only if still free -- a group whose
    key is taken stays a separate vendor, under "To vet", for the user to merge. Reversible (clears
    the links and the vendors). Its tests call `backfill_vendors` directly (the suite runs with
    `--no-migrations`). The migration carries its own frozen copy of `normalize_key` and imports
    nothing from the app (a test checks), so the keys it writes keep their meaning whatever the
    matcher becomes.
  - **Receipts the backfill missed** (`link_unlinked_receipts`). The migration runs while the
    previous release is still serving, and a receipt that release processes afterwards has a vendor
    text and no `vendor_ref` (no chip, absent from the Vendors page and the `?vendor=` filter, not
    updated by a rename or merge). `services.vendors.link_unlinked_receipts(user_id=None)` links
    every such receipt, live or trashed, to the user's vendor *called* that (exact, case-insensitive),
    else to a new unvetted one with its alias when the key is free. It never rewrites `Receipt.vendor`
    and never uses `match_vendor`'s key or near tiers (they could file a receipt under a differently
    named vendor, which is retroactive); it reads in id order in batches, groups by user and name,
    and its `UPDATE` only touches receipts still unlinked (a vendor it just created and no one used
    is dropped again; losing a creation race uses the winner's). It runs as the hourly job
    `receipts.link_vendors` (per-user `try/except`) -- a partial index (`0005`,
    `receipts_unlinked_vendor`, `WHERE vendor_ref_id IS NULL AND vendor <> ''`) makes a run with
    nothing to do a single index probe -- and as `./manage.py receipts_link_vendors`, to run by hand
    right after the deploy.
  - **Web.** The receipt page's vendor field is an ARIA combobox (`apps/vendors/static/vendors/js/
    vendor_combobox.js`, suggestions from `GET /vendors/suggest/` into a listbox) with a Vetted / New
    vendor chip, "Read on the receipt as ...", "Mark as vetted" (Receipts' `receipts:vet-vendor`) and "Rename vendor..."
    (the shared `vendors:rename` dialog, fetched into a `#vendor-modal` host on the receipt page);
    `forms.ReceiptForm` carries the picked `vendor_id` but keeps it only while the text still is that
    vendor's name. **The Vendors page is not Receipts' any more** (issue #360, phase 2): it is the shared
    `/vendors/` page of `apps.vendors` (see "Vendors" > "The shared pages"), which shows Receipts' column and card through
    Receipts' `VendorUse` hooks; the old `/receipts/vendors/...` URLs are gone. Its dialogs keep the htmx rules:
    a refusal re-renders the form in place
    (422), success is an `HX-Redirect` to `next` with a flash message, and bulk/row actions
    re-render the list from `HX-Current-URL`. htmx 2.0 can't resolve an inherited
    `hx-disabled-elt="find ..."` for a control with no such button inside it (it throws), so every
    htmx control inside the receipt form sets its own, or `unset`. The dashboard has a "Vendors" link
    (to `/vendors/?from=receipts`) with "N to vet" and a `?vendor=<id>` filter chip (a hidden input in `#receipt-list`, so it
    travels with search, tabs, paging and the export link; an id that isn't the user's is dropped).
  - **API and CLI.** `/api/receipts/vendors` (list, get, rename/vet, merge, delete), the
    `vendor_id`/`vendor_vetted`/`vendor_extracted` receipt fields, the `vendor=` filter on the list
    and the export, and the `admin/receipts.py` vendor commands are described under "API" and
    "API and CLI" below; the API only maps `services.vendors` (`VendorNameTaken` -> 409 with the
    conflicting vendor, any other `ValidationError` -> 400), it adds no rule of its own.
  - **Admin**: a read-only `VendorAdmin` (aliases inline, vetted filter, searches names and alias
    names, receipt count); `ReceiptAdmin` lists and searches `vendor_extracted`.
- **Notifications** (`services.emails`, tasks on the `receipts` queue, owner only, only to a
  *confirmed* address, autoescaped `html_body`, no sender-controlled text in a subject):
  `send_attention_email` is queued once per `InboundEmail` (CAS on `attention_notified_at`) when its
  last receipt settles and any failed or need review (a settling receipt row-locks its
  `InboundEmail` right after its own row, `emails.lock_inbound_email`, so concurrent siblings run
  the "everyone done?" check one after the other; always receipt, then email) -- email intake
  creates every receipt of an email in one transaction and queues their processing on commit, so
  all siblings exist before the first settles; `send_storage_paused_email` on freeze. Links are
  absolute: `settings.BASE_URL` + `reverse('receipts:dashboard')` / `reverse('receipts:detail', ...)`.
- **Billing** (`services.metering`). `receipts.meter_storage` (daily) bills *per account*:
  `stored_bytes` (originals, previews, stripped emails; trashed ones included until purged) x the
  shared `BillingSettings` price through `billing.storage_charge`, row lock, `last_billed_at +=
  24h`, floor of `accrued`, like file transfer's per-transfer metering. `stored_bytes` changes only
  through `services.accounts.add_stored_bytes` (floored at 0; the billing clock restarts when an
  empty account gets its first bytes). `InsufficientCreditsError` **freezes** the account
  (`frozen_at`), emails the owner and notifies them in-app (see "Notifications"): nothing is deleted, but previews, downloads, new uploads,
  re-runs and processing are refused (`AccountFrozenError`; the API answers 402), and the frozen
  days are never billed (unfreezing sets `last_billed_at = now`). The `credits_added` receiver
  (`weak=False`, wrapped in `try/except` because `send` would otherwise skip file transfer's
  receiver) only queues `resume_account(user_id)`, and only for users with a Receipts account;
  `resume_account` unfreezes only when the balance covers **one day of that account's storage**
  (`metering.daily_storage_cost`: `ceil(price * stored_bytes / 1 GiB)` at the shared price, at least
  1) -- a flat "1 credit" would let a 5-credit-a-day account buy a forgiven day with every 1-credit
  top-up -- and then queues `waiting_for_credits` receipts oldest first, stopping at the first the
  balance can't cover. The daily job also resumes frozen accounts as a fallback, but only those
  that were **already frozen before its metering pass** (it snapshots their ids first); otherwise
  an account frozen in that very run would be unfrozen again at once, its day forgiven and its
  owner told "paused" every day for nothing.
- **Actions** (`services.actions`, shared by the web views and the API; `ValidationError` -> 422/400,
  `AccountFrozenError`/`InsufficientCreditsError` -> 402): `update_receipt` (partial; an amount goes
  through `ai.parse_amount`, also the AI reply's, which rounds to cents half up: a comma before
  exactly three digits is always thousands (`1,234` is 1234; the first group can't start with 0), a
  lone `,` + 1-2 digits is a decimal comma (`12,50`), any other comma (`0,500`) is refused, and so
  are space/dot thousands separators (`1 234,50`, `1.234,56`); the search box reads a term the same
  way; records the
  extracted fields that actually changed in `user_edited_fields`, `notes` aside; the vendor goes
  through `assign_vendor`, see "Vendors"; refuses extracted
  fields while the AI owns the receipt; moves `needs_review` <-> `processed` as the required fields
  are filled/cleared), `reprocess` (new `attempt_id`, charged again, refused up front when the
  balance can't cover it), `trash`/`restore` (both bump `updated_at`, which `.update()` skips, so `retry_due`'s "never queued"
  branch doesn't re-queue restored rows) /`delete_forever` (refused while the receipt is
  `processing`; `purge_trash` skips such rows too), `dismiss_duplicate`,
  `regenerate_inbox_code`, `update_inbox_settings` (allowlist of emails and `*@domain`, normalized
  by `services.addresses`, plus default currency as an ISO 4217 code), category create/rename/
  reorder/delete (deleting uncategorizes). `services.filters` has `filter_receipts` (status,
  category, `vendor` (an id), `q` over vendor (also the name the AI read) + notes + amount -- a numeric term (`75`, `275,5`, `$75`) also matches
  the amount as text with two decimals, built from whole cents so `75` finds 275.50 the same way on
  Postgres and SQLite --, `receipt_date` range, duplicates, sort; default `-receipt_date` with
  undated first) and the CSV export (`iter_csv`/`export_csv`, columns per the
  issue plus a trailing `vendor_as_read`; every cell goes through the formula guard, which also catches leading whitespace); `services.files` has the presigned inline/attachment URLs
  (an HTML body is *never* served inline from S3 -- `views.detail.body_view` streams it with a CSP; a nameless
  file downloads as `email.html`/`email.txt`/`receipt`).
  The `RECEIPTS_*_USER` rate-limit rules exist in `RATELIMIT_RULES`; the web views and the API both enforce them, sharing each budget.
  `filter_receipts` and `dashboard_counts` (the tab and Trash numbers, one query) never include a
  receipt with `uploaded=False` (a direct upload still in flight or abandoned).
- **Jobs** (`apps/receipts/jobs.py`, registered in `ready()`): `receipts.meter_storage` (daily),
  `receipts.purge_trash` (daily; deletes S3 objects and rows past `trash_days`, and the stripped
  `.eml` with the email's last receipt. `lifecycle.purge_receipt` decides from the row as it is now,
  under its lock and before any S3 delete: still trashed, not `processing` and, for the job, trashed before the
  cutoff -- else it returns `False` and leaves a receipt restored meanwhile alone --, and the
  `.eml` under a row lock on the `InboundEmail` too), `receipts.retry_due` (5 min; due retries, `processing`
  stuck over 30 min counted as a failed try, `received` rows nobody queued for 15 min),
  `receipts.cleanup_uploads` (hourly), `receipts.poll_inbound` (every minute, 2 min lease; see
  "Email intake" below), `receipts.purge_inbound_messages` (daily; deletes `done` `InboundMessage`
  rows that went `done` more than 30 days ago and have no `InboundEmail`, i.e. mail for
  unknown/retired codes; `pending`/`failed` and ones with emails stay; see "Email intake"),
  `receipts.link_vendors` (hourly; links receipts with a vendor text and no
  vendor, see "Vendors"), `receipts.purge_exports` (daily; expires exports past their retention
  and finishes deleting ended ones, see "Exports"); `receipts.retry_due` also resumes stalled export
  builds. Idempotent, per-row `try/except` + `logger.exception`.
- **Reports** (issue #351; `services/reports.py`, `services/report_files.py`, `forms/reports.py`, `views/reports.py`,
  `api/reports.py`, `schemas/report.py`, templates `reports.html` and `partials/report_{content,tabs,downloads}.html`; no
  migration; OpenAPI 2.21.0, additive). A link **Reports** (chart icon, before Vendors) on the dashboard's header row opens
  `/receipts/reports/` (`receipts:reports`): the user's receipts totalled **by vendor or by category** (underline tabs, `?group=
  vendor|category`) in a period. Free.
  - *What is counted.* Live receipts only (never the Trash, never `uploaded=False`), and by default only **processed** ones;
    unticking **Processed receipts only** adds `needs_review` and nothing else (failed and in-progress receipts are never
    counted). **Vetted vendors only** keeps receipts whose `vendor_ref.vetted_at` is set (so receipts with no vendor go too).
    The period is the dashboard's **Receipt date** select (`apps.core.date_ranges.DATE_RANGES`, themed select, the core date
    pickers for Custom) on `receipt_date`, inclusive; a receipt with no date is in a report only when no bound is set.
    **The default is this year** (the dashboard's is every date), so the canonical query spells out `date_range=any`.
  - *Currencies are never added together.* `build_report(user, ReportFilters)` is **one aggregate query**
    (`values()` + `Count`/`Sum`/`Max`, no query per row; a test pins 1): a row is a vendor (or category) **in one
    currency** (`ReportRow`: key, name, currency, count, total, average over the receipts that have an amount, last date, a
    vendor's `vetted`, `share` = percent of *that currency's* total); `totals` is one `CurrencyTotal` per currency; a
    receipt with no currency is its own group (`''`, shown "no currency", last). Rows: currency, then total descending. A
    vendor-less receipt is "(no vendor)" (no link: the dashboard has no such filter), a category-less one "Uncategorized".
  - *The page.* `forms.reports.parse_report` is the one lenient parser (page, partial, downloads): `report_form=1` (a hidden
    field of the form) makes an unticked checkbox mean "off" instead of "the default"; the canonical `params` write
    `processed=0` / `vetted=1` only when they differ from the defaults. The filters are a GET form that htmx re-fetches into
    `#report` (`hx-trigger="change delay:50ms, submit"`, like the Credits Usage tab); the answer carries `HX-Push-Url` = the
    page URL, the group **tabs and the download links come out of band** (`#report-tabs`, `#report-downloads`: both carry the
    filters), and `reports/list/` opened without htmx redirects to the page. A name links to the dashboard filtered by that
    vendor or category and the same dates (`ParsedReport.dashboard_query`). The sentence in words is
    `reports.describe_filters` (the active date wording on the page, `PUBLIC` in the files and the API).
  - *Downloads* (`reports/export.xlsx|csv|pdf`, plain links with the page's query plus `group`; `report_files`): the same
    table in all three, with one **Total** line per currency. **CSV** `receipts-by-vendor-<date>.csv` (ISO dates, two
    decimals, every cell through the formula guard `cell_text`); **XLSX** (openpyxl write-only: real numbers and dates, the
    share as a percentage, inline strings with `quotePrefix` for formula-like text, control characters dropped first;
    a second sheet **Filters** says what is covered); **PDF** (reportlab, a new dependency; A4, Helvetica, user text escaped
    before it reaches a `Paragraph`; the standard fonts hold Latin text only, so a name in another script loses those
    characters instead of failing). `Cache-Control: private, no-store`; the date in the name is the user's today. They share
    `RECEIPTS_REPORT_USER` (30 per minute), charged after the filters are parsed; the page and the partial spend nothing.
  - *API.* `GET /api/receipts/reports?group=&date_range=&date_from=&date_to=&processed_only=&vetted_only=` (`api/reports.py`):
    the same service, parsed strictly (an unknown group or range, a bad date, dates sent with a preset, a first date after
    the last: 400, before the budget is charged; presets resolve against the caller's today). Answers `ReceiptReportSchema`
    (`rows`, `totals`, `description`; amounts as two-decimal strings). Not in the CLI.
  - *Also renamed:* every date dropdown's "Any date" is now **All** (`DATE_RANGES`, To-do's filter bar, Notes' "Updated"); the
    stored value is still `any`, so links keep working.
  - *Tests:* `apps/receipts/tests/test_reports.py` (service and parsing), `test_views_reports.py` (page, partial, the three
    downloads opened with openpyxl, `csv` and a PDF header), `test_api_reports.py`; AI cases RCPT-74 to RCPT-76.
- **Exports** (issue #315, PR 1 of 2: backend and web, PR 2: the JWT API and CLI, see the two bullets at the end of this list. `models/export.py`,
  `services/export_plan.py`, `services/exports.py`, `views/exports.py`, `forms/export.py`, migration
  `0006_exports`; templates `exports.html`, `export.html`, `partials/export_{modal,form,panel}.html`,
  `emails/export_ready.{txt,html}`). **Download files** (a button in the account page's "App actions", next to Export CSV, see "Auth" > "Apps") packs the
  user's receipt files into independent zip files and one CSV, kept in S3 for 30 days.
  - *Shared engine* (issue #326: To-do's export, see "To-do" > "Exports", and W-9 Tracker's (issue #360 phase 5c, see "W-9 Tracker" > "Exports") reuse everything that is not
    about receipts; Receipts' behaviour, URLs, API and data did not change, and its migration is a no-op):
    `apps/core/models/exports.py` (abstract `BaseExport` / `BaseExportPart` / `BaseExportItem` with the shared
    columns, `ExportStatus`; `ReceiptExport*` subclass them with the same table names, constraint and indexes),
    `apps/core/services/export_names.py` (pure: the folder and file name cleaning, `Folders` and `unique_path`
    for the case-insensitive uniqueness, `pack_parts`, `part_file_name`, and the formula guard `cell_text` (over `looks_like_formula`), which
    `filters._cell` is now an alias of), `apps/core/services/export_errors.py` (`ExportCostChangedError`,
    `ExportInProgressError`, `ExportPartMissingError`, re-exported by `receipts.services.errors`),
    `apps/core/date_ranges.py` (the date select) and `apps/core/services/exports.py`: the lifecycle from the
    moment the rows are written -- `build_part`, the lease/attempts/`resume_stalled`, `finish_export` and
    `fail_export` with their refunds, the notices, `part_download`, `discard`, `delete_export`,
    `expire_exports` -- written against an **`ExportKind`** a product fills in (its three models, storage and key
    prefix, the `build_part` and email tasks, `source`, the notice texts, `is_frozen` and its
    `AccountFrozenError`, `can_notify`, `write_index` -- what goes into part 1 besides the files, here the CSV --
    and `refund`, a hook because `core` can't import `billing`). `apps/receipts/services/exports.py` keeps
    `select_rows`, `prepare_export`, `check_export`, `create_export`, the `KIND`, the `@task(queue_name='receipts')
    build_part` and thin wrappers (`finish_export(id)`, `resume_stalled()`, `part_download_url(export, n)`, ...)
    with their old signatures, so its views, API and CLI did not change; its tests that patched a private step
    (`_claim`, `_write_part`, `_end`) patch `apps.core.services.exports` (`claim`, `write_part`, `end`, which
    take the `kind` first). The creation half (planning, the quote, the refusals, the charge) stays in each
    product, because what a file is and what a "selection" is differ. Tests: `apps/core/tests/test_export_names.py`,
    `test_export_models.py`, `test_date_ranges.py`; the engine itself is tested through both products.
  - *Settings* (`ReceiptsSettings`, all `db_default`ed): `export_price_per_file` (verbose name **"Export
    per receipt"**, default **3** credits, 0 = free; nothing hard-codes the number, the dialog, the
    Costs page and the emails read it), `export_retention_days` (30) and `export_part_bytes` (100 MB, "about":
    a file is never cut, a zip is closed when the next file would take it over; flexible, the goal is no
    huge downloads and a failed download repeating one part only; **between 10 MB and 1 GB**, so a part
    is built within one lease).
  - *What is exported*: **what the dashboard lists** (`filter_receipts`, same filters as the list and the
    CSV: the dialog's URL and hidden fields carry `parsed.params`), every live receipt with a stored file
    whatever its status (an email body is `email.html` / `email.txt`), one receipt = one file = one price.
    Never the Trash, unfinished uploads, HEIC previews or stored `.eml`s. **No compression** (`ZIP_STORED`).
  - *Models*: `ReceiptExport` (status `building` / `ready` / `failed` / `expired` / `deleted`, layout
    `year_vendor` / `vendor_year`, `filters` JSON = `{summary, params}`, counts, `price_per_file`,
    `charged_credits`, `refunded_credits`, `skipped_count`, `attempts`, `progress_at`, `lease_until`,
    `ready_at`, `expires_at`, `last_error`), `ReceiptExportPart` (one zip: key
    `receipts/users/<user>/exports/<export>/part-NN.zip`, under the user's prefix so deleting the account
    deletes them, within the IAM scope; `built_at` null until written) and `ReceiptExportItem` (the plan:
    `receipt_id` a **plain UUID, no foreign key**, `file_key`, `path`, `part_number`, `skipped`, and a copy of
    the CSV data, so a later edit or delete of the receipt changes nothing). Parts and items are **deleted
    when the export ends**. Exports are **not part of `stored_bytes`**: the price covers them.
  - *Planning* (`export_plan.plan_export`, pure): paths are `Year/Vendor/file` or `Vendor/Year/file`
    (`No date` / `No vendor`; the year is the receipt's own date). A name becomes one path component every
    platform takes (`/ \ : * ? " < > |`, control and format characters (zero-width, bidi), leading dots,
    trailing dots and spaces, Windows reserved names, cut to 80 / 120 characters); folders and files are
    unique **ignoring case across every part** (`name (1).pdf`; the first spelling of a folder wins), so
    extracting all the zips into one folder merges cleanly; the order of rows is deterministic (receipt
    date, `created_at`, id) so the older receipt keeps the plain name; then items are sorted by path and
    packed in order.
  - *CSV*: `receipts.csv` at the root of **part 1**, covering every part: `date, vendor, type, amount,
    currency, file, part` (`file` is the path inside the zip, `part` the zip number; `currency` and `part`
    are additions to the issue's list), every cell through the formula guard `filters._cell`, `\r\n`
    endings like the dashboard's CSV. Skipped files are not in it.
  - *Creating* (`prepare_export`, `check_export`, `create_export`, `quote_export`): `prepare_export` reads what the
    filters list and plans it (`Prepared`: plan, the settings used, the `Quote`), **outside any lock** (it can
    be tens of thousands of rows); `quote_export` is its quote, no writes. `check_export` is the refusals with
    no lock and no writes (frozen -> `AccountFrozenError`, one `building` export at a time ->
    `ExportInProgressError`, unknown layout / nothing to export -> `ValidationError`, `expected_cost`
    differing -> `ExportCostChangedError` with `.quote`, **nothing charged or created**, `None` accepts any
    cost, too few credits -> `InsufficientCreditsError`), which the view runs **before** it spends
    `RECEIPTS_EXPORT_FILES_USER` (which it also peeks before reading), so a refused request spends no budget; it returns the `Prepared`, which the
    view hands to `create_export(prepared=)`, so **a confirm reads the list once** and every refusal draws the
    dialog from the same plan. `create_export` then, in one transaction, re-checks only what can have changed
    (`_recheck`: frozen, the number of files, the price and part size; a different list is **planned again**,
    rare, and the cost is judged on the new plan), writes the export, its parts and its items and **only then**
    `spend_credits(source='receipts')` (the billing row is locked as briefly as possible), and queues the first
    part on commit. **It takes no lock on the `ReceiptsAccount`** (uploads, intake and metering never wait for
    a plan): "one export at a time" is the partial unique constraint `receipts_export_one_building_per_user`,
    whose `IntegrityError` is turned into `ExportInProgressError` (nothing charged). `InsufficientCreditsError`
    rolls everything back.
  - *Building*: **one task per part** (`build_part(export_id, number)`, `receipts` queue), each queueing the
    next. **Part 1 is built last** (`build_order`: 2, 3, ... then 1), because its CSV must say what really
    went in. `write_part` streams every file from S3 into a zip written through `S3MultipartWriter`
    (16 MB buffer, never a whole file or zip in memory); an object that is gone (`NoSuchKey`) marks its item
    `skipped` and is left out. A part is claimed with a **lease** (`lease_until`, 15 min, conditional
    `UPDATE`) and marked built by one conditional update; a task for the wrong part hands over to the right
    one. **A duplicate task** (`resume_stalled`, an out-of-order hand-over) that claims a part another worker
    has just finished looks the part up again after its claim and lets go (`release`: the claim is not an
    attempt); and `part_done` deletes the object it wrote **only when the export has ended** (failed, expired,
    deleted), never for a `ready` or still `building` one: a late duplicate writes the same bytes under the same
    key, so the object is the part. After the last part `finish_export` runs: one transaction whose
    compare-and-swap is `building` -> `ready` (`expires_at = now + retention`, `skipped_count` recounted from
    the items, the **refund of the skipped files** at the stored price, notification, email queued).
  - *Failure*: **every claim of a part counts an attempt** on the export (`attempts`, incremented in the claim's
    own `UPDATE`, reset to 0 by each part that is built), so a worker that dies without raising (the OOM killer,
    a deploy) is counted too. A part that raises keeps the lease for `RETRY_BACKOFF` (2 min) and does **not**
    move `progress_at` (a failure is not progress, so that is the only wait added); once `MAX_ATTEMPTS` (3)
    claims have passed without a part being built, `fail_export` runs -- from `_part_failed`, from the next
    `build_part` that cannot claim, or from `resume_stalled`. `fail_export`: the
    compare-and-swap `building` -> `failed` in one transaction with the **full refund** (`add_credits(
    tx_type=REFUND, source='receipts')`), a notification, then the objects and rows are deleted. Both
    refunds are therefore once-only. `receipts.retry_due` (every 5 minutes) calls `resume_stalled`: a build with
    no lease (or an expired one: a dead worker, a failed part whose backoff has passed) and no progress for 5
    minutes gets its next part queued, or is failed when its attempts are spent (the plan suggested 30
    minutes; the lease is the real guard, so 5 is enough). A failed part is therefore retried at the first run
    after its 2-minute backoff, never before the build has been 5 minutes without progress.
  - *Ending*: `delete_export` (the user; not while building; no refund), `expire_exports` (the daily job:
    `ready` past `expires_at`) and a failure all do **status first (the compare-and-swap), then
    `delete_prefix` of `exports/<id>/`, then the parts and items rows** (`discard`); the job also finishes any
    ended export whose objects or rows are still there (a storage error), so nothing leaks. A deleted export
    is a 404; an expired or failed one stays listed with its state and what was charged or refunded.
  - *Download*: `part_download_url` (`AccountFrozenError` while storage is paused, `ValidationError` unless
    `ready` and the part is built) presigns an attachment URL named `receipts-2026-11-16-part-01-of-05.zip`
    (no suffix for one part), the date being the day it was asked for **in the user's time zone** (`ExportKind.timezone_of`,
    issue #326; the server's UTC date before). **No public link**: the page is behind sign-in; the email links to the page,
    never to a file.
  - *Web*: the buttons are **not on the dashboard** any more: they are Receipts' block of the account page's
    **App actions** (`apps.core.app_actions`, see "Auth" > "Apps"; `services/account_actions.py`,
    `partials/account_actions.html`). A GET form (`#receipts-export-form`, action `receipts:export`) holds a
    **Receipt date** select (the dashboard's `DATE_RANGES`; Custom shows the two core date pickers, disabled and so
    unsent otherwise; ids `receipts-export-*`) and the buttons: **Export CSV** submits it, **Download files**
    (`#receipts-export-files`, `hx-include="closest form"`) fetches `GET /receipts/exports/new/?date_range=...` into
    `#export-modal` (inside the block; `fragmentModal` from `core/js/fragment_modal.js`, which the provider lists in
    `AppActions.scripts`, like the vendor rename dialog; a non-htmx GET redirects to `/account/#apps`, spending
    nothing, and a confirm refused without htmx goes back there with its range preselected, `?receipts_date_range=`
    / `receipts_date_from` / `receipts_date_to`, the block's prefixed query fields; the only filter is the date range,
    the rest of `parse_filters` still works for a hand-made URL; the dialog scans the list to quote it, so it spends
    `RECEIPTS_EXPORT_DIALOG_USER`): "N files (size) in P zip files of about 100 MB", the filters in words, the layout radios
    (Year / Vendor default, with an example path each), "This costs C credits (3 per file). Your balance is
    B.", a Top up link when short, `Download for C credits`, and `confirm_cost` posted back. A refusal is a
    **422 that re-renders the form in place** (`partials/export_form.html`); a changed cost shows the new
    total and charges nothing; success is `HX-Redirect` to `/receipts/exports/<id>/` with a flash.
    `/receipts/exports/` lists exports (not the deleted); the page polls `exports/<id>/panel/` every 3 s
    while building (capped at 40), then shows a Download button per zip (size, file count), the expiry, what
    was skipped, the charge and Delete (confirmation modal). `exports/<id>/parts/<n>/download/` redirects
    (`RECEIPTS_EXPORT_DOWNLOAD_USER`, 60/min). Another user's export is a 404. A link "Exports" sits next to
    Vendors and Trash.
  - *Rate limits*: `RECEIPTS_EXPORT_FILES_USER` (5/hour, peeked before the list is read, charged after validation and `check_export`),
    `RECEIPTS_EXPORT_DIALOG_USER` (30/min, the dialog's GET, charged before the scan; over it the usual htmx
    429 message; the confirm POST and `POST /api/receipts/exports` peek it before reading the list and spend
    one hit when `check_export` refuses after reading it), `RECEIPTS_EXPORT_DOWNLOAD_USER` (60/min).
  - *Notices*: in-app `Your receipts export is ready` / `could not be prepared` (key `receipts_export:<id>`,
    one per export, url the export's page, written in the transaction of the change in its own savepoint);
    email `send_export_ready_email` (`receipts` queue, fixed subject, autoescaped HTML, confirmed address of an
    active account only, link to the page); a failed build gets the notice only. **Neither goes to an account
    that can't sign in** (`is_active` and `status == ACTIVE`).
  - *Also*: the Costs page line **"Download all files as zip"** (`services/costs.py`, read live from the
    setting); `ReceiptExportAdmin` (read-only, parts inline, filter by status); the Privacy Policy retention
    line (`TERMS_VERSION` **not** bumped; the owner decides).
  - *Tests*: `tests/test_export_plan.py` (names, collisions, packing, CSV), `test_exports.py` (quote, create,
    every refusal, building against the fake storage, skipped files, both refunds, resuming, download,
    ending, the job, email and notice), `test_views_exports.py`, `apps/core/tests/test_zip_stream.py`, the
    Playwright `tests_e2e/test_receipt_exports.py` (filter, dialog, confirm, download the zip and open it,
    delete) and the AI plan cases RCPT-63 to RCPT-70 (+ MAIL-29, NOTIF-33/34, ADM-66, BILL-38).
  - *API* (PR 2): the endpoints, statuses and budgets are described under "API" above (`api/exports.py`);
    `common.export_data` builds an export's JSON from the model with its parts prefetched, `owned_export` is
    the 404 lookup, and the API's `quote` is `services.quote_export`'s dataclass read as the schema
    (`affordable` is the property). OpenAPI 2.15.1. Tests: `tests/test_api_exports.py` (every endpoint and
    status, another user's 404s, refusals that spend no budget, the 409s, the one-query list).
  - *CLI* (`admin/receipts.py`, PR 2): `export-files <env> [--layout year-vendor|vendor-year --status
    --category --vendor --q --from --to --duplicates --out DIR --yes --force --wait MIN]` quotes
    (`POST /exports/quote`), prints files, size, zip files and the cost, stops (exit 1) for nothing to export,
    a frozen account or a balance that can't pay, **asks `This costs N credits. Continue?`** (no question for a
    free export) and sends the confirmed amount as `expected_cost` (with `--yes`: no question and no
    `expected_cost`, whatever it costs), creates the export (a 409 -- another one being prepared, or a changed
    cost -- is shown and nothing downloaded), then **polls `GET /exports/{id}`** (every 3 s at first, backing off by half
    again to 15 s; printing "Written so far: N of P zip files" when it changes; a dropped connection, a 5xx or
    a 429 `_request` gave up on is warned about and tried again within the time limit) until it is no longer `building`,
    for at most `--wait` minutes (default 30). **Ctrl-C (exit 130), running out of time and any other error that ends the wait leave the export
    building** and print `receipts export-download <env> <id> --out <dir>`. A `failed` export is reported with
    its refund (exit 1). Then every built part is downloaded: its URL from `.../parts/N/url`, streamed **with no
    API token** (it is a storage URL) to `.<name>.part` in `--out` (created if needed), checked against the
    size the API gave and renamed into place, so a dropped connection leaves nothing cut off; one failing part
    doesn't stop the rest (exit 1, says to run `export-download`); **Ctrl-C while downloading** (the export is paid for)
    removes the part being written, prints the same `export-download` hint and exits 130. A 409 when creating is shown
    without a doubled full stop and pointing at `exports`, except a changed cost, which says the cost changed and to
    run the command again for the new quote (the API's `Send expected_cost=...` is for API clients). Before downloading, **a file of the same name is refused
    without `--force`** (`export-files` also refuses an `--out` folder that already holds any `receipts-*.zip`
    **before quoting**, so nothing is charged; a clash that still appears after creation says the export is
    paid for and ready and points at `export-download`); `export-download` instead **skips one that
    is already complete (the size the API gave)** and refuses only one of another size, which is what lets it
    finish an interrupted run (sizes only: no checksum exists, so use a folder per export; both helps say so). `exports` lists them,
    `export-get` shows one (the selection in words, escaped, the charge and refund, the zip files),
    `export-download <env> <id>` waits for a building one and downloads (no charge), `export-delete <env> <id>`
    asks first (`--yes`) and answers the API's 409 for one still being prepared. Tests:
    `admin/tests/test_receipts.py` (the `TestExport...` classes, HTTP mocked); AI cases RCPT-71 and RCPT-72.
- **Queue.** `TASKS['default']['QUEUES']` is `['default', 'receipts']`; every receipts task is
  `@task(queue_name='receipts')`, served by its own `db_worker --queue-name receipts` process (see
  "Queue and scheduler" and "Docker"). Tests: `ImmediateBackend` runs a task inline at
  `.enqueue()` and swallows its exceptions, so assert on database state and use
  `django_capture_on_commit_callbacks(execute=True)` around anything queued on commit; call a task
  as `<task>.call(...)` (or the underlying service function) in a test, not `<task>(...)`.
- **Email intake** (`services.inbound` for the flow and the decisions, `services.mime` for reading a
  raw message -- now a thin wrapper over `apps.core.services.mail.mime`, see "Mail parsing"; issue
  #98 phase 2). To-do's intake (#186) is this one reproduced for `todo/inbound/`. SES drops each accepted message in `receipts/inbound/`; nothing
  is pushed to us. The `receipts.poll_inbound` job lists up to 100 keys under `receipts/inbound/`
  (`list_keys`), `get_or_create`s an `InboundMessage` (`pending`) per new key and queues
  `ingest_message(id)` on commit, and nothing more: no parsing. It also re-queues `pending` rows
  that are *due* (never claimed and older than 10 min, or a retry whose `next_attempt_at` has
  come; throttled by `queued_at` to once per 5 min so a slow queue doesn't collect a duplicate per
  poll), deletes the object of a `done` message that is still listed (its delete failed) and
  finishes parking a `failed` one (below). `ingest_message` runs on the `receipts` queue:
  - **Claim and retries.** One conditional `UPDATE` (`pending`, `next_attempt_at` null or past)
    bumps `attempts` and sets `next_attempt_at` to a 10-minute lease, so a duplicate task can't
    ingest twice and a worker that dies mid-ingest just lets the lease run out (a message claimed
    more than 3 times is failed as "interrupted"). A failure records `last_error` and schedules the
    retry (1 min, then 5 min; `poll_inbound` re-queues it); the third failure sets `failed`. Over the
    40 MB guard (`get_object_bytes(max_bytes)`), a message `mime.parse_message` refuses
    (`MessageTooLargeError`: more than `mime.MAX_PARTS` (500) MIME parts, more than
    `mime.MAX_HEADER_LINES` (10,000) header lines in total, continuation lines included, a header
    over `mime.MAX_HEADER_BYTES` (64 KB) or headers over `mime.MAX_TOTAL_HEADER_BYTES` (256 KB)),
    unparseable, or an object that is gone (with no work done) fail at once. The task never raises
    (the queue backends don't retry; the row *is* the retry mechanism). The object is deleted only
    after the row is marked `done`. The final writes (`done`, `failed`, the retry schedule) are
    conditional on `attempts` still being the value the worker claimed with (a claim token), so a
    slow worker whose lease ran out can't disturb the one that took over (and doesn't delete the
    object).
  - **Parser limits.** `MAX_RAW_BYTES` caps bytes, not parts, lines or header sizes: 40 MB can be
    millions of tiny `Message` objects, or one part with millions of `a:b` header lines (the parser
    holds a part's header lines in a list before reading them), or one multi-megabyte `To` /
    `Subject` / `Content-Type` (parsing and reading a header with `policy.default` costs far more
    than its length: a 1.5 MB `To` of 80k addresses took 28 s and ~450 MB in `scan_recipients`, a
    1.6 MB `Subject` 20 s, a 250 KB `Content-Type` 2.9 s inside `parse_message` itself, since
    feedparser calls `get_content_type()` while parsing), and any of them is gigabytes or minutes
    -- an OOM kill of `db_worker` restarts the whole container. So `parse_message` counts all of it
    *as the parser reads* and stops at once, per call (no shared state). Parts are the `Message` objects its factory
    creates, so any delimiter shape counts (a `-`-leading or over-70-character boundary, trailing
    whitespace, CR-only endings -- which a pre-scan of the raw bytes missed). Header lines are
    counted by a `BufferedSubFile` subclass put in place of the `BytesFeedParser`'s private
    `_input` (there is no public hook), and only the lines read between a part's creation and its
    first non-header line count, so a body of `Name: value` or indented lines does not. The same
    counter budgets header **bytes**: one logical header (first line plus its continuation lines)
    may have `MAX_HEADER_BYTES` = 64 KB and all header lines of the message, nested parts included,
    `MAX_TOTAL_HEADER_BYTES` = 256 KB (`HeadersTooLargeError`). The margin: SMTP servers cap a
    whole message's headers at 64-100 KB, a normal big message (30 `Received`, 10 DKIM, a
    600-entry `References`, 400 recipients) is ~50 KB, and the cost is ~10-20 microseconds per
    byte, so the worst message that passes is a few seconds of parsing. Because it replaces the
    private `_input`, `parse_message` first checks that it is a plain `BufferedSubFile` and raises
    `RuntimeError` otherwise (the ingest then fails permanently and the parked message can be
    retried from the admin once fixed), and a test spies on `_HeaderLineCounter.readline` so a
    CPython change that stops the parser reading through it fails the suite. The readers that still
    use `get_all` (`_header_addresses`, `From`) are therefore bounded by `MAX_HEADER_LINES` and the
    byte caps. Nothing is stored on the message or its policy, so copying and re-serialising never
    trips a counter.
    Readers that want only the topmost of a repeated header (`Received`, in `scan_recipients`,
    `received_at`, `_first`) use `mime._first_n`: `get_all` builds a header object for every one
    before any slicing.
  - **Failed messages are parked.** Anyone can make a message fail, and a failed object left under
    `receipts/inbound/` would stay in the poller's 100-key listing forever, crowding new mail out
    (the first version listed extra keys per failure as a workaround, which just moved the
    problem). So `_mark_failed` copies the object to `receipts/failed/<same name>`, records it in
    `InboundMessage.failed_key` (`s3_key` stays the original key: it is what identifies the
    message, and a leftover original is still recognised), then deletes the original
    (`inbound.park_failed_object`; the poller repeats it for a `failed` row whose object is still
    listed). Admin "retry" (`reset_message_for_retry`) copies it back, resets the row and deletes
    the parked copy. Nothing expires `receipts/failed/` (the infra lifecycle rule only covers
    `receipts/inbound/`, and the IAM user is scoped to `receipts/*`, which includes it).
  - **Old `done` messages are purged** (`inbound.purge_done_messages`, daily job
    `receipts.purge_inbound_messages`, audit #18): a `done` row with no `InboundEmail` (mail for an
    unknown or retired code) is deleted `DONE_MESSAGE_RETENTION` (30 days) after `processed_at`
    (`created_at` for a row without one; `created_at` is not used because an admin retry leaves it
    alone while the object copied back gets a fresh lifecycle clock), in batches of `PURGE_BATCH`.
    `poll` registers any key under `receipts/inbound/` it has no row for, so a row may only go once
    its object is gone: each batch's objects (`s3_key`, and `failed_key` if set) are deleted first
    with `S3Storage.delete_objects` (batched `DeleteObjects`; a missing key is a no-op, a per-key
    error raises), then the rows; a storage error propagates, leaving the rows for the next run, and
    the runner records it as `last_error`. As a second guard `DONE_MESSAGE_RETENTION` must stay well
    above the 14-day expiry the `infra` repo puts on `receipts/inbound/`, so an object whose delete
    keeps failing is gone before its row is. `pending`/`failed` rows and ones with emails stay.
  - **Recipients.** One `InboundEmail` per recipient that is an *active* `InboxCode`
    (`receipts+<code>@<RECEIPTS_INBOUND_ADDRESS domain>`, case-insensitive, matched by
    `addresses.inbox_code_from_address`); unknown or retired codes, and inactive users, are logged
    and dropped without a row. Each recipient's work is a single transaction that also creates its
    `InboundEmail`, so "the row exists" means "done" and a retry skips recipients already handled;
    objects written for a transaction that then fails are deleted again (no leaked cap slots).
    The email id and each receipt id are `uuid5` of (message pk, recipient[, leaf index])
    (`inbound.email_id_for` / `receipt_id_for`), so every try writes the *same* S3 keys: objects
    left by a try that was killed hard (OOM, SIGKILL -- no cleanup ran) are overwritten by the
    next one rather than orphaned and billed-never. A try that loses the unique-constraint race to
    a concurrent duplicate leaves the objects alone when the winner's `InboundEmail` row exists.
  - **Header shapes -- confirmed on real staging mail by the infra spike** (issue #98, comment
    "Spike results: SES inbound headers on staging",
    https://github.com/ziptrigo/ziptrigo-apps/issues/98#issuecomment-6124695849; all in
    `services.mime`). SES prepends its headers, so the *topmost* instance wins and nothing a
    sender wrote lower down can fake a verdict. Envelope recipient: the `for <addr>` of the
    *first* `mime.SES_RECEIVED_HEADER_COUNT` (1) `Received` header (`from <host> (...) by
    inbound-smtp.us-east-1.amazonaws.com with SMTP id <id> for <recipient>; <date>`), only if its
    `by` host is `inbound-smtp.*.amazonaws.com` (a sender-written copy sits directly beneath SES's,
    so a "contiguous run" would have trusted it); else `Delivered-To`, `X-Original-To`, `To`/`Cc`
    (first source with an inbox address wins -- a Gmail auto-forward has the user's own address in
    `To`). **Not yet verified on real mail: a BCC and a Gmail auto-forward**, the two cases where
    `To` is not our address and the `Received ... for` header is all we have. Spam/virus:
    `X-SES-Spam-Verdict`/`X-SES-Virus-Verdict` (topmost; only `FAIL` rejects; missing = "not
    flagged").
  - **Sender authentication reads one header.** SES writes **no** `X-SES-Spf-Verdict` /
    `X-SES-Dkim-Verdict` (the spike found none), so those and `Received-SPF` are *ignored
    entirely*: a sender could put `X-SES-Spf-Verdict: PASS` in their own message, and trusting
    it was an authentication bypass. SPF, DKIM and DMARC come **only** from the *first*
    `Authentication-Results` header, and only if its authserv-id is `amazonses.com` (a later copy,
    or Google's `ARC-Authentication-Results`, is not it).
    Its real shape: `amazonses.com; spf=pass (spfCheck: ...) client-ip=...; envelope-from=<addr>;
    helo=...; dkim=pass header.i=@gmail.com; dmarc=pass header.from=gmail.com;` -- the SPF
    clause's `envelope-from` is a *separate* `;`-segment (properties belong to the clause before
    them), and DKIM may carry `header.i` only, no `header.d` (we read `header.d`, else the domain
    of `header.i`). The parsed result is `mime.Verdicts` (`spf_pass`, `spf_envelope_from`,
    `dkim_pass`, `dkim_domains`, `dmarc_result`, `dmarc_from_domain`); anything missing means "not
    authenticated" (fail closed). Envelope sender: `Return-Path`.
  - **That header echoes sender-controlled values, so it is parsed defensively** (the
    "header injection" hole found in review of #108): MAIL FROM (`envelope-from`) and EHLO (`helo`)
    land in it, and a `;` in either used to start a `dkim=pass` / `dmarc=pass` clause of the
    sender's choosing (a quoted MAIL FROM local part and an RFC 5321 address-literal EHLO can hold
    `;`, `=`, `,` and `@`). `mime._auth_clauses` therefore (1) splits on `;` only outside
    quoted-strings and comments, with quote- and quoted-pair-aware comment stripping (RFC 8601);
    (2) accepts exactly SES's structure: at most one `spf` clause, first, then its `client-ip` /
    `envelope-from` / `helo` segments (in that order), then any `dkim` clauses, then at most one
    `dmarc`; a repeated or out-of-order method, an unknown method/segment/property, or properties
    not separated by whitespace reject it; (3) validates every value against a strict grammar
    (`envelope-from` = dot-atom `@` LDH domain, no quotes/spaces/`;`/`,`; `helo` = hostname --
    underscores tolerated -- or a plain `[IPv4]` / `[IPv6:...]` literal; `header.i` = optional
    dot-atom `@` domain; `header.d` / `header.from` = domain); (4) cross-checks the echoed values
    against headers SES wrote elsewhere: `envelope-from` must equal the `Return-Path` address
    (case-insensitive, exact -- the `+tag` normalization applies only later, in `vouches_for`) and
    `helo` the `from <host>` of SES's topmost `Received`, so a value cut short by a `;` no longer
    matches; (5) reads the raw header values, since the decoded ones have RFC 2047 encoded words
    expanded after the fact. If **any** check fails the whole header is dropped -- no SPF, DKIM or
    DMARC credit, `Verdicts` as if SES had said nothing -- and `logger.warning` records the reason
    plus the first 80 characters of the header (never the whole value), so a real change in SES's
    format shows up in the logs. An unparseable but legitimate header therefore costs the sender
    their authentication (it fails closed), never the other way round.
  - **Order of decisions per recipient:** spam `FAIL` -> `rejected_spam`; virus `FAIL` ->
    `rejected_virus`; a forwarding confirmation (below); the allowlist -> `rejected_sender`;
    then attachments / body / `no_receipt` / `rejected_too_large`; then the daily cap per file.
    Rejected rows keep only metadata (from, envelope sender, subject, `received_at`, status,
    `note`); no S3 objects, no `stored_bytes`, no cap slot, no charge.
  - **Allowlist** (`ReceiptsAccount.sender_allowlist`, exact addresses and `*@domain`): empty
    accepts anyone, with no authentication needed. Otherwise the `From` address **or** the envelope
    sender must match after `addresses.normalize_address` (lowercase, `+tag` stripped, so Gmail's
    `orders+caf_=user=gmail.com@vendor.com` becomes `orders@vendor.com`; it takes a bare addr-spec
    and removes angle brackets only around the *whole* value, so a quoted local part holding
    `<listed@vendor.com>` is not "listed" while authentication vets the domain after the last
    `@`), **and** SES must have
    authenticated *the address that matched* (`mime.Verdicts.vouches_for`):
    - a matching **envelope sender** needs an SPF pass for *that address's domain* with the
      `envelope-from` SES checked equal to the `Return-Path` (after `normalize_address`). An SPF
      pass for some other address -- the attacker's own domain -- does not count. Note SPF proves
      the sending IP may send for the domain, not who wrote the local part, so an exact-address
      entry (`alice@bigprovider.com`) on a shared provider or ESP is **domain-level proof**: anyone
      who can pass SPF for that domain matches it;
    - a matching **`From`** needs a DMARC pass whose `header.from` is exactly the `From` address's
      domain (case-insensitive; not a subdomain or parent). A DMARC `fail`, `temperror` or
      `permerror` is final. Only when SES reports no DMARC clause, or `none` (a domain that
      publishes no policy), does it fall back to a DKIM pass whose signing domain is **strictly
      aligned** with the `From` domain (`mime.strictly_aligned`): equal, or one is a subdomain of
      the other (`mail.vendor.com` signs for `vendor.com`, and the reverse). There is no
      organizational-domain list on this path, so siblings under a shared suffix
      (`attacker.github.io` vs `victim.github.io`) never align; the cost is an ESP that signs with
      an unrelated domain no longer authenticates a no-DMARC `From`. With no signing domain, a
      `From` match is **not** authenticated (fail closed).

    So passing SPF/DKIM for a domain of your own never lets you pose as an allowlisted address, and
    a header you write yourself (`X-SES-*-Verdict`, `Received-SPF`, a second `Authentication-
    Results`) authenticates nothing. A Gmail auto-forward (SPF broken, vendor DKIM intact, so DMARC
    still passes for the vendor's domain) is accepted through `From`.
  - **Forwarding confirmations.** A message from `mime.FORWARDING_CONFIRMATION_SENDERS`
    (`forwarding-noreply@google.com`; Outlook.com/Microsoft 365 forwarding sends no such
    confirmation that we found, so there is no entry for it) that SES authenticated *as that
    address* (the same `vouches_for` check: DMARC for `google.com` / a strictly aligned DKIM signature, or
    SPF on a matching envelope sender -- a pass for some other domain does not count) skips the
    allowlist and is stored as `forwarding_confirmation`: free, no receipts, no `.eml`, no cap slot,
    with the code (`Confirmation code: 123456789`, else `(#123456789)` in the subject) and the link
    in `forwarding_confirmation_code`/`_url` for the settings page to show later. The link is kept
    only if `mime.is_forwarding_link` accepts it (`https` and the *whole* authority is
    `mail-settings.google.com`: no userinfo, port, backslash or control character, since browsers
    read `\` as `/`; a candidate that doesn't parse, like `https://[x`, is skipped); without that
    authentication the email is an ordinary one (the allowlist applies and nothing is extracted).
  - **What becomes a receipt** (`mime.analyze`). The tree is walked through `multipart/*` *and*
    `message/rfc822`, so a forward-as-attachment is searched too. Every non-text (or
    attachment-disposition) part is an attachment candidate: eligible when its **magic-byte** type
    (`documents.sniff_content_type`, never the declared type or the name) is in
    `ReceiptsSettings.allowed_types` and it is within `max_file_bytes`; skipped (with a reason on
    the part in the stripped copy) when empty, unsupported, too large, or an image referenced from
    an HTML body by `cid:` with **both sides** under `min_inline_image_px` (size read from the
    header with Pillow; an unreadable image is not assumed to be a logo). With no eligible
    attachment the body is the receipt: HTML preferred, else text, needing at least 20 visible
    characters, re-encoded as UTF-8, stored with content type `text/html`/`text/plain` and an empty
    `original_filename` (the notification email then calls it "the email body"); for a message
    carrying a forwarded message, the body with the most visible text wins over a cover note. An
    over-size attachment with nothing else eligible is `rejected_too_large` (the body is *not*
    substituted); nothing usable is `no_receipt`.
  - **Cap and storing** (`inbound._store`). How many files fit is planned from an unlocked read of
    the cap (`accounts.intake_slots_remaining`); none -> `rejected_cap`; fewer than there are ->
    the rest are skipped and `note` says "N of M files skipped: daily limit ...". The objects are
    uploaded **first**, outside any transaction (files to `receipts/users/<user>/files/<receipt>`,
    the stripped `.eml` to `.../emails/<email>.eml`), then **one short transaction** takes the
    slots (`accounts.take_intake_slot`, the uploads' counter, under the account row lock -- held
    only for this, not for the uploads), creates the `InboundEmail` and the `Receipt` rows
    (`source=email`, `inbound_email`, sniffed type, `sha256`), adds exactly files + `.eml` to
    `stored_bytes` and queues `process_receipt` per receipt on commit; if the transaction fails the
    objects are deleted. If another upload took slots in between (the plan no longer fits), it is
    re-planned, up to 3 rounds, then the ordinary retry. **Stripped `.eml`** = the original
    re-serialized (from a deep copy of the tree parsed once, not re-parsed per recipient) with
    every attachment-like part's payload emptied and one header added: `X-Receipts-Receipt-Id:
    <id>` or `X-Receipts-Skipped: <reason>`; a body that became a receipt is stripped the same way.
    **It is bounded**, because the user pays for it and the sender chooses what is in it: any
    other text part over `mime.MAX_KEPT_TEXT_BYTES` (256 KB) is emptied (`X-Receipts-Skipped: too
    large`), leaves past `MAX_LEAVES` (300) and anything below `MAX_DEPTH` (30) are emptied, and if
    the result is still over `MAX_EML_BYTES` (1 MB) -- or can't be serialized -- only the top-level
    headers are kept (`X-Receipts-Stripped: headers only`). Likewise `mime` never keeps the bytes
    of a part it skipped, and does not even choose a body when an attachment is eligible. One depth
    measure (`mime._walk`: each `multipart/*` and `message/rfc822` is a level) serves every walker,
    and `_choose_body` skips a part the main walk didn't reach (≈20+ nested forwards used to raise
    `KeyError` there). **Rows ceiling:** an email that stores nothing (rejected, ignored, a
    forwarding confirmation) gets its `InboundEmail` row only while the user has fewer than
    `ReceiptsSettings.max_inbound_rows_per_day` (500) rows from the last 24 hours; beyond that it
    is only logged, so a flood of junk can't fill the list or the database. Accepted mail is never
    dropped by it (the file cap limits that). A frozen account still gets everything stored
    (`process_receipt` parks the receipts in `waiting_for_credits`). An email with receipts that fail or need
    review triggers the usual single "needs your attention" email once the last one settles.
  - **Local runs.** `./manage.py receipts_ingest_eml file.eml --to receipts+<code>@ziptrigo.com`
    uploads the file to `receipts/inbound/local-<uuid>` and runs the real `ingest` inline (claim,
    download, parse, allowlist, cap, store, delete); `--to` (repeatable) replaces the headers'
    recipient, omit it to use them. The verdict headers are read from the file, so add them to
    exercise the allowlist or a rejection.
- **Web UI** (`apps/receipts/{urls,views,forms,templatetags}`, `templates/receipts/`, `static/receipts/js/`;
  mounted at `/receipts/`; every view `@login_required`, another user's (or an unfinished upload's)
  receipt is a 404; all pages follow `docs/ui-design/README.md` and extend `receipts/layout.html`,
  which adds the **"Storage is paused" banner** (with a Top up link, `credits_url('history')`)
  while the account is frozen -- every page renders through `views.common.render_page`, which also
  creates the `ReceiptsAccount` on first visit). Views call `services.actions`/`filters`/`uploads`/
  `files`, never re-implementing a rule; `ValidationError` is a 422, `AccountFrozenError` and
  `InsufficientCreditsError` are 422 too on htmx views (htmx does not swap 402) with a Top up link.
  - **Pages**: `/receipts/` (dashboard), `/receipts/list/` (its partial), `/receipts/export.csv`,
    `/receipts/upload/` (+ JSON `upload/start/`, `upload/<id>/complete/`), `/receipts/<id>/` (page
    on GET, the form on POST), `<id>/body/`, `<id>/download/`, `<id>/reprocess/`, `<id>/trash/`
    (move to the Trash), `<id>/restore/`, `<id>/delete/` (forever), `<id>/dismiss-duplicate/`,
    `/receipts/trash/`, `/receipts/settings/` (+ `settings/inbox/`, `settings/regenerate/`,
    `settings/categories/...`), `<id>/vendor/vet/` (the receipt page's "Mark as vetted"; the Vendors pages are
    `/vendors/`), `/receipts/reports/` (+ `reports/list/`,
    `reports/export.xlsx|csv|pdf`). URL names are in `urls.py` (`receipts:detail`, ...).
  - **Dashboard**: status tabs with counts (All, Needs review, Processing = received + processing +
    waiting for credits, Failed, Duplicates), search (vendor, notes, amount; `autocomplete="off"` so
    the browser's past-search suggestions don't cover the list), category, a receipt-date dropdown
    (`date_range`: All, Last 15/30 days -- ending today --, This month/quarter/year -- the whole
    calendar period --, or Custom, which alone shows and enables the `date_from`/`date_to` inputs;
    `forms.filters.resolve_date_range` turns a preset into dates against `timezone.localdate()` on
    every request, so a "This month" link stays relative, and ignores the date inputs; dates without
    a `date_range` -- older links, and the canonical URL of a custom range -- mean Custom, while
    "All" sends an explicit `date_range=any` that wins over them: picking it fires the list
    request before Alpine disables the date inputs, so the old dates still arrive), sortable
    Receipt date (default newest first, undated on top) and Added columns, 25 per page, a
    "Vendors" link (with the number to vet) next to Trash and the vendor filter chip (see "Vendors").
    `forms.parse_filters` reads the query string *leniently* (a bad value is dropped) into
    `ReceiptFilters` for the services; the page, `receipt_list` and the CSV export all use it, so
    "current filters" means one thing. The filter form `hx-get`s `/receipts/list/` into
    `#receipt-list` (which sits *inside* the form, so its hidden `status`/`sort` inputs travel with
    the next request) and the response's `HX-Push-Url` puts the **dashboard** URL in the address bar
    (a reload or shared link renders the full page; the list URL opened directly redirects there).
    The tabs are re-sent out of band (`hx-swap-oob`) with every refresh, so
    they carry the filters. (The Download files and Export CSV buttons moved to the account page.) While a row is `received`/`processing` the list re-fetches itself every
    3 s (`polls=` in the URL counts, capped at 40; `waiting_for_credits` is not polled, nor is a
    `received` receipt with a retry scheduled -- `Receipt.retry_scheduled`, shown as "trying again in
    ..." on the row and the detail page).
  - **Detail**: preview left, form right (stacked on phones); the vendor field is described under
    "Vendors". Required fields (vendor, receipt date,
    amount) are marked `*`, and while one is missing on a settled receipt it gets an amber border and
    a hint. A save is an htmx form: 422 puts `Label: message` lines in `#receipt-form-msg` (the form
    keeps what was typed), success flashes "Saved." and redirects back (so the heading, status pill
    and duplicate banner are all fresh). `forms.ReceiptForm` only gathers the fields and maps
    `actions.clean_changes` errors to fields (dates are ISO only). A failed receipt shows the reason
    and next step (`templatetags.receipts_ui.FAILURE_HELP`) instead of the form, with Re-run
    (a confirmation modal naming the credit cost, `RECEIPTS_REPROCESS_USER`), Move to trash and Download still available; a receipt
    being read shows a progress panel that polls `GET <id>/?polls=n` and swaps only the right-hand
    panel (`hx-select`) plus the heading, duplicate banner and added line (`hx-select-oob`), so the
    preview doesn't flicker. A trashed receipt opens read-only with a Restore button. Images and
    PDFs are previewed through a presigned *inline* S3 URL generated when the page renders (a HEIC
    through its stored JPEG); downloads go through `<id>/download/`, which redirects to a fresh
    presigned *attachment* URL (frozen: back to the page with a message).
  - **Email bodies** (`body_view`): the HTML an email carried is the sender's, so it is served by
    Django, never by S3, as an isolated document: `Content-Security-Policy: default-src 'none';
    img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors
    'self'; sandbox` (`views.detail.BODY_CSP`; the bare `sandbox` makes the document opaque-origin even
    if its URL is opened top-level, where the iframe's own attribute does not apply), `X-Content-Type-Options: nosniff`, `Referrer-Policy:
    no-referrer`, `Cache-Control: private, no-store`, shown only inside `<iframe sandbox>` (a bare
    attribute: no `allow-scripts`, forms, popups or same-origin). So no script runs and nothing remote
    loads (a tracking pixel is blocked). The detail page that frames it also sends `Content-Security-
    Policy: frame-src 'self'`, so a `<meta http-equiv="refresh">` in the email cannot navigate the
    frame to a remote URL. A `text/plain` body is HTML-escaped into a `<pre>` and served the same
    way. A frozen account gets a 402 notice (with the same headers), a missing object a 404 notice,
    a body over `MAX_BODY_BYTES` a 413.
  - **Upload** (`views/uploads.py`, `static/receipts/js/upload.js`): drop zone (files and folders,
    core's shared `initDropZone`, `core/js/drop_zone.js`, with the empty-drop alert turned off), "Choose files" and "Take photo" (`accept="image/*"
    capture="environment"`). Per file: refuse an unsupported type/size/empty file in the row; the
    browser computes SHA-256 (base64); `POST upload/start/` (session + CSRF, JSON in/out,
    `RECEIPTS_UPLOAD_USER`; a `size` that isn't a whole number of bytes, `1e400` included, is a 422 -- every JSON size,
    timestamp and part number in the web upload views, file transfer's too, goes through
    `apps.core.json_numbers.whole_number`, never a bare `int()`; 422 rejected, 402 frozen, 429 waits for `Retry-After` up to 3 times) ->
    XHR `PUT` to the presigned URL with exactly the headers the server returned (never
    `Content-Length`, which the browser sets) and a type-less Blob so no `Content-Type` is sent (it
    would otherwise need to be in the bucket's CORS `AllowedHeaders`) -> `POST upload/<id>/complete/`.
    Three files at a time, a progress bar and an error line per row. Both JSON endpoints are rate
    limited per user: `start` by `RECEIPTS_UPLOAD_USER`, `complete` by the looser
    `RECEIPTS_UPLOAD_COMPLETE_USER` (it is *not* bounded by `start`: a receipt whose object never
    arrived stays `uploaded=False`, so each `complete` on it is a free S3 HEAD); the script waits out
    a 429 on either. Once the PUT has succeeded the row's cancel button is hidden and a cancel can no
    longer stop the `complete` (which would verify, queue and bill the receipt).
  A **pasted image** (issue #313, `initClipboardPaste(addFiles, {keep: ['image/jpeg', 'image/webp'], accept: [...], skipEditable: true})`) is added like a picked
    file, named `<time>.webp` (a copied JPEG, PNG, WebP or HEIC file keeps its format), and goes through the same type/size checks; the drop zone's hint says so (not while frozen).
  - **Trash** (`/receipts/trash/`): plain POST forms ending in a redirect with a flash message (restore;
    delete forever through a confirmation modal, an S3 error is a message, not a 500); how long is
    left comes from `ReceiptsSettings.trash_days`.
  - **Settings**: the address (Copy; Regenerate in a modal, `RECEIPTS_REGENERATE_USER`, then redirect), the
    latest forwarding confirmation of the last 7 days (code, and an Open link only if it is https
    to `mail-settings.google.com`, re-checked with `is_forwarding_link` before it becomes an
    `href`; none at all when the code is empty and the link is withheld), accepted senders
    (Anyone / Only these, `forms.InboxSettingsForm` over `addresses.parse_allowlist`) with the
    default currency in one htmx form, the category editor (add, rename inline, move up/down, delete
    in a modal; each action re-renders `#categories`; deleting names how many receipts become
    uncategorized) and the 20 most recent inbound emails with their outcome and `note`.
  - **UI parts**: `{% status_pill receipt.status %}` (`receipts_ui`; colours in the design doc),
    `core/partials/confirm_modal.html` driven by the `confirmModal` Alpine component and the `copyText`
    component, both shared with Short URLs and so in `apps/core/static/core/js/components.js`
    (loaded *deferred* by `core/base.html`, ahead of Alpine; the modal also posts the trigger's
    `data-cost` as `confirm_cost`, empty when there is none). `fragmentModal` (the dialog fetched into a host element: Receipts' vendor dialogs and the
    "Download files" dialogs of the account page) is in `apps/core/static/core/js/fragment_modal.js` (issue #326: it was Receipts'
    `common.js`), loaded as a *classic* script (not `defer`) so its `alpine:init` listener exists before Alpine
    starts: by Receipts' layout and by the account page's App actions blocks (`AppActions.scripts`). Multi-line template comments
    use `{% comment %}`: `{# #}` is single-line only.
  - **Tests**: `tests/test_views_*.py`, `test_ui.py` (every page, 404s, 422 paths, rate limits via the
    `settings` fixture, frozen account, CSV, the body headers, the `sandbox` attribute, the upload flow
    against the fake storage and AI). One Playwright test file (`tests_e2e/test_receipts.py`: upload ->
    processed -> edit -> trash -> restore, the filters and URL, the sandboxed body) runs against
    `tests_e2e/receipts_e2e_settings.py`: the real site with an `INSTALLED_APPS` entry that swaps
    the receipts storage and AI for the unit tests' fakes, an extra URL (`/__e2e__/s3/<key>`) acting
    as the bucket the fake presigned URLs point at (it checks `x-amz-checksum-sha256` like S3),
    inline tasks, and its own `db.e2e.sqlite3` -- no test switch in production code. The same
    server also swaps in an in-memory file transfer bucket (`tests_e2e/site_fakes.py`: `FakeS3Storage`
    with part and download URLs pointing back at `/__e2e__/ft-s3/<key>`, so a real browser send and
    download work), for `tests_e2e/test_drop_zone.py` (a file and a folder dropped on the shared drop
    zone of the Receipts upload and the file transfer send pages), keeps every email the site sends
    at `/__e2e__/mail/`, answers CORS on both fake buckets, and opens SQLite with
    `transaction_mode: IMMEDIATE` (threaded runserver, parallel uploads). Run it with `inv test e2e`
    (needs `.env.local`). The AI-agent plans in `tests_e2e/ai/` use the same settings through
    `tests_e2e/ai/serve.py`, by default with `E2E_SERVICES=real` (local Postgres, Floci and
    SMTP/IMAP instead of the fakes, see "AI-agent test plans" under Conventions; `--fakes` keeps the
    SQLite file and in-memory fakes), seeded accounts, `--port`/`--host <name>.localhost` to run
    several at once.
- **API and CLI** (phase 4). The endpoints, status codes (400/402/404/429) and shared rate-limit
  budgets are in "API" above. Two service additions came with it: `services.forwarding`
  (`forwarding_confirmation(user)`, the Gmail confirmation code/link of the last 7 days, moved out of
  the settings view so the API's `/inbox` and the page share it) and `services.list_categories`
  (a user's categories with `receipt_count`, **ordered explicitly**: `Meta.ordering` is dropped from
  a query that aggregates, so the settings page's earlier `annotate(Count(...))` left the order to
  the database). `admin/receipts.py` mirrors `admin/filetransfer.py`: `login` (password as an
  optional argument, a hidden prompt, or `RECEIPTS_PASSWORD`), `list` (`--status --category --vendor
  --q --from --to --sort --duplicates --trashed --limit --offset`, the full receipt id in the table
  because `get` needs all of it), `upload <files or folders>` (SHA-256 base64 of the file, `POST
  /uploads`, a `PUT` of the bytes to the presigned URL with exactly the headers the API returned,
  `POST .../complete`; an extension outside PDF/JPG/PNG/HEIC/WebP, or an empty file, is skipped with
  a warning, one file failing doesn't stop the rest, and the exit code is 1 if any failed), `get`
  (the vendor with `(vetted)` / `(not vetted)`, its id, and "Read as" -- the name the AI read --
  when that differs from the vendor's),
  `export --out file.csv` (also `--vendor`; streamed to `.<name>.part` next to `--out` and renamed
  into place only when complete, so a dropped connection never leaves a cut-off CSV), the zip file
  exports (`export-files`, `exports`, `export-get`, `export-download`, `export-delete`: issue #315, see
  "Exports" above), `inbox` and
  `regenerate` (confirms unless `--yes`), and the vendor commands (issue #123): `vendors` (`--to-vet
  --q --limit --offset`; id, name, vetted, receipts incl. "+N in trash", last receipt date),
  `vendor-rename <id> <name> [--not-vetted]` (a 409 clash names the other vendor, quoted, by id and
  name, prints the `vendor-merge <env> <other> <id>` command that would combine them and then the
  `vendor-rename <env> <other> <name>` that gives the merged vendor the new spelling -- the merge
  keeps the other vendor's -- exit 1),
  `vendor-vet <id>... [--unvet]` (one `PATCH` per distinct id; a failure doesn't stop the rest, the
  exit code is 1 if any failed) and `vendor-merge <keep> <id>...` (unless `--yes`, it first `GET`s
  every vendor so the prompt shows which is kept and which are merged away -- and a wrong id fails
  before the question --, then `POST /vendors/merge`; the kept id and repeats are dropped from the
  list). The JWT CLIs share their plumbing in `admin/utils.py` (audit follow-up): the token
  is **per CLI and environment**, `~/.<cli>_token.<env>` (`token_file`, so the prod JWT is never
  sent to the local server; the single `~/.<cli>_token` of earlier versions is ignored -- log in
  again, then delete it), written by `write_private_file` (mode 0600 set on the open descriptor so
  a pre-existing looser file is tightened, `O_NOFOLLOW`); `get_headers(cli)`,
  `password_from_prompt_or_env` (`QRCODE_PASSWORD` / `FILETRANSFER_PASSWORD` /
  `RECEIPTS_PASSWORD` / `SHORTURL_PASSWORD` / `TODO_PASSWORD` / `NOTES_PASSWORD` / `WORLDTIME_PASSWORD`, and `SHORTURL_LINK_PASSWORD` for the password of a
  short link itself, else a hidden prompt: no CLI takes a password on the command line any
  more) and `select_environment` (loads the env file and remembers which, for `token_file`; prints
  `Site: <url> (<env>)` to stderr and warns when `API_BASE_URL` differs from the file's `BASE_URL`,
  since the token is chosen by environment but sent wherever the URL points). Every request goes through `_request`: default timeout; a 429 is retried
  after its `Retry-After` only when that is <= 60 s (`MAX_RETRY_AFTER_SECONDS`) and the call's total
  wait stays within `MAX_TOTAL_RETRY_WAIT_SECONDS` -- the hourly rules (export, regenerate, re-run,
  login) are not slept on, the error says "rate limited, try again in N minutes" instead; and any
  `requests` exception exits 1 with a message (or raises `NetworkError` for the upload loop, which
  carries on with the next file). Errors print the API's `detail`, a ninja 422 list flattened to
  `field: message`. The site URL (`utils.site_url` /
  `api_url`) is read when a command runs, after `select_environment` has loaded the env file:
  `API_BASE_URL`, else the file's `BASE_URL`, else `http://localhost:8000` (`qrcode` and
  `filetransfer` used to read `API_BASE_URL` at import time, before that file was loaded, so
  `<cli> prod ...` talked to localhost). Unit tests: `admin/tests/` (`test_receipts.py`,
  `test_cli_utils.py`, ...), HTTP mocked, no Django.
- **Admin.** `ReceiptsSettingsAdmin` (singleton, superusers), read-only `ReceiptAdmin`
  (status/reason/source filters; `VendorAdmin`, see "Vendors"; no add/change/delete -- deleting a row would orphan its S3 objects
  and skew `stored_bytes`), `InboundMessageAdmin` (status, attempts, next attempt, last error; a "retry" action
  needing `change_inboundmessage`, which moves the parked object back to `receipts/inbound/`,
  resets `failed` -> `pending` and queues `ingest_message` again through
  `services.inbound.reset_message_for_retry`), `InboundEmailAdmin`, `ReceiptsAccountAdmin` (codes inline, frozen state, stored bytes).
- **Settings/env**: `OPENAI_API_KEY`, `OPENAI_BASE_URL` (optional), `OPENAI_RECEIPTS_MODEL`,
  `RECEIPTS_AI_TIMEOUT_SECONDS`/`_MAX_RETRIES` (explicit timeout, bounded SDK retries),
  `RECEIPTS_DOCUMENT_SANDBOX`/`_MEMORY_MB`/`_CPU_SECONDS`/`_TIMEOUT_SECONDS`/`_CHILD_USER` (the document-preparation budget),
  `RECEIPTS_S3_BUCKET`/`_REGION`/`_ENDPOINT_URL`, `RECEIPTS_AWS_ACCESS_KEY_ID`/`_SECRET_ACCESS_KEY`,
  `RECEIPTS_INBOUND_ADDRESS`; the five required ones are checked in prod (see "Settings and
  environment"), `apps.receipts.checks` warns about a *partial* local configuration. To-do's AI
  date parsing (#183) reuses `OPENAI_API_KEY` and `OPENAI_BASE_URL` and adds `OPENAI_TODO_MODEL`
  (falls back to `OPENAI_RECEIPTS_MODEL`) and `TODO_AI_TIMEOUT_SECONDS` (6) /
  `TODO_AI_MAX_RETRIES` (0); none is required in prod (see "AI date parsing" under "To-do").

### Short URLs

`apps.short_url` (issue #162; app label `short_url`) is a URL shortener: `<BASE_URL>/s/<code>` redirects
to a destination the owner can edit. A product (same layer as `qr_code`/`file_transfer`/`receipts`),
**logged-in owners only** (no anonymous shortening). Creating and following a link is free; each
extra costs credits once per link. Built in four phases (links and billing; password, preview and
analytics; abuse tooling; API, CLI, docs and E2E). The QR app's `/go/<code>` links are untouched, and
the two products share nothing: a link's QR image comes from the small `core` helper
`apps.core.services.qr_image.render_png` (segno), not from `qr_code`.
Layout like `receipts`: `models/`, `services/`, `views/`, `forms/`, `api/`, `schemas/`, `jobs.py`,
`admin.py`, `checks.py`.

- **Models** (`models/`). `ShortLink` (UUID pk, `owner` FK that cascades with the user, `code` as
  displayed, `code_key` its lower-case form, **unique**, what every lookup uses, `is_alias`,
  `destination` up to 2,048, `title`, `tags` JSON list, `status` `active`/`disabled`/`taken_down`/
  `deleted`, `expires_at`, `max_clicks`, `password_hash`, `filter_bots` (default true), `click_count`,
  `bot_click_count`, `last_clicked_at`, the four `*_paid_at` columns, `held_for_review_at`, the
  takedown columns, `deleted_at`). The `status` is what the owner or staff did; whether the link
  works *right now* is `services.is_available` (status `active`, no hold, not expired, not past its
  cap, destination not blocked) and what the owner sees is `services.display_state` (`active`,
  `disabled`, `expired`, `capped`, `held`, `blocked`, `taken_down`). `ShortUrlSettings` is a
  `SingletonSettingsAdmin` singleton (`/admin/short_url/shorturlsettings/`): the four prices
  (`custom_alias_price`, `password_price`, `analytics_price`, `extra_link_price`, default 1 credit
  each; 0 makes an extra free), `free_active_links` (25), `max_active_links` (500, the hard cap),
  `click_event_retention_days` (90) and `auto_hold_report_threshold` (0 = off). Click analytics:
  `ClickEvent`, `DailyLinkStat`, `DailyLinkDimension`; abuse: `LinkReport`, `BlockedDomain`;
  `RetiredCode`.
- **Codes** (`services.codes`). A random code is 7 base62 characters (`secrets`); an alias is 3-32 of
  `[A-Za-z0-9_-]`. Both live in one namespace compared **case-insensitively** (`/s/Sale` and `/s/sale`
  can't both exist; the redirect accepts any case, the display keeps the case as typed). `RESERVED`
  words (`admin`, `api`, `s`, `go`, `login`, ...) are refused as an alias. **A code is never issued
  twice**: a deleted or taken-down link keeps its row, the alias can't be edited (changing it would
  free the old code), and deleting the *user* (their links cascade) first copies their `code_key`s into
  `RetiredCode` (a `pre_delete(User)` receiver in `apps.py`, `weak=False`), which `codes.is_available`
  also checks. `AliasTakenError` (taken, reserved, retired) deliberately says nothing about whose.
- **Destinations** (`services.destinations`, the one check every create and destination edit goes
  through, web and API): `http`/`https` only, at most 2,048 characters, a syntactically valid public
  host (IP literals in loopback/private/link-local/multicast/reserved ranges, `localhost`, `.local`/
  `.internal` names and hosts a browser would read as an IP, like `2130706433`, are refused), no
  credentials in the URL, and **no loops**: a destination on this site's own `/s/` or `/go/` paths is
  refused after percent-decoding and resolving dot segments. Stored in normalized form (IDNA host,
  percent-encoded path). The UTM builder (`apply_utm`) merges `utm_source/medium/campaign/term/content`
  into the query first and the result is validated as a whole; an empty value never removes a
  parameter. `services.blocklist` then refuses a **blocked domain** (below). This checks what is
  written, not what a name resolves to; only `titles.fetch_title` resolves a host, and it checks.
- **The redirect** (`views/redirect.py`, mounted at the site root by `redirect_urls.py`,
  `app_name = 's'`: `^s/<code>(\+)?/?$` plus `/s/<code>/unlock` and `/s/<code>/report`, spelled
  without a trailing slash everywhere in docs and links). `SU_REDIRECT_IP` is charged **before** the
  lookup, so made-up codes spend the budget too. Every unavailable state (unknown, disabled, expired,
  past its cap, deleted, taken down, held, destination blocked) renders the same neutral
  `unavailable.html`, HTTP 404, `Cache-Control: no-store, private`; it never says why, and the
  preview, password and report pages answer the same. A password link redirects to `/s/<code>/unlock`
  first (not counted). Otherwise a **`GET` is a click** (a `HEAD` redirects without recording) and the
  answer is a **`302`, never a `301`** (the destination can be edited) with `Cache-Control: no-store,
  private`. **Over the rate limit** a known link still redirects and an unknown code is still a 404,
  never a 429 (a visitor must never see an error because someone else used the same address): the
  click is simply not recorded (no counter, no event). **The exception is a link with
  `max_clicks`**: it is still counted over the limit (the counter without the event,
  `clicks.record(with_event=False)`), because there the counter is what ends the link, not a
  statistic. Don't "fix" this back to `/go/`'s behaviour.
- **Counting and bot filtering** (`services.clicks`, `services.useragents`). `record` bumps the
  counters with one conditional `UPDATE` (the cap is in the same statement, so racing clicks can't
  overshoot it; it returns False and the view answers the neutral page when the cap was reached
  meanwhile) and inserts the `ClickEvent` in a savepoint (an analytics failure never breaks a redirect).
  A click is a bot's when its `User-Agent` matches `BOT_PATTERN` (crawler words, link-preview fetchers,
  scanners, headless browsers, HTTP libraries; a **missing `User-Agent` counts as a bot**) or
  `ua-parser` calls the device `Spider`. It is a filter for statistics, not a security control. The
  event is always recorded, with `is_bot`. The two counters: `click_count` is the headline number and
  what `max_clicks` caps; `bot_click_count` is the clicks flagged as bots. With `filter_bots` on (the
  default) a bot click adds only to `bot_click_count`; with it off every click adds to `click_count`
  and a bot's also to `bot_click_count` ("of these, this many were bots"). **A link with `max_clicks`
  counts every redirected click, bot or not**, whatever `filter_bots` says (otherwise anyone could
  follow a "first 100 visitors" link without limit by setting a header); its `click_count` therefore
  includes bots. The counters record the choice in force at the time; switching `filter_bots` later
  doesn't rewrite them, while the stats page re-reads the events with the current choice. The bot list
  only names crawler tokens, never a bare brand, so the DuckDuckGo, Pinterest, Flipboard and Yandex
  in-app browsers count as people.
- **Analytics** (`services.clicks`, `rollup`, `stats`, `geoip`, `jobs`). A `ClickEvent` holds the UTC
  time, an **HMAC-SHA256 of the UTC day and the normalized client address keyed with `SECRET_KEY`**
  (an IPv6 address as its /64, an IPv4-mapped one unwrapped: the rate limits' grouping; the address
  itself is never stored, and the hash changes daily, so uniques are per day and nothing links a
  visitor across days), the referrer **host** only (never path or query; own-site referrers are
  dropped), the country, device class (`desktop`/`mobile`/`tablet`/`bot`), browser and OS family and
  `is_bot`. Country comes from a MaxMind GeoLite2-Country database at `GEOIP_PATH` (`geoip2`, opened
  once per process, memory-mapped); without it every country is unknown and `manage.py check` warns
  `short_url.W001` (never an error: `migrate` runs the checks under `set -e`). Setup is in README's
  "Short URLs: country statistics"; getting the file into the deployment is a follow-up (below). Two
  scheduler jobs, both idempotent, errors propagating to `ScheduledJob.last_error`:
  `short_url.rollup_clicks` (hourly) rewrites whole **complete UTC days** into `DailyLinkStat` (clicks,
  uniques, bot clicks, uniques with bots) and `DailyLinkDimension` (referrer/country/device/browser
  per day, a day's tail folded into one `(other)` row past 50 values so made-up referrers can't grow
  the table), starting *at* the newest rolled-up day (repairing it) and stopping at the first day that
  fails; `short_url.purge_click_events` (daily) deletes events of whole days older than
  `click_event_retention_days`, **never a day that isn't rolled up yet nor the newest rolled-up
  day** (the rollup rewrites that one). Rollups are kept forever. `services.stats` reads rollups up to
  the watermark (`rolled_up_through`, read once per page/request so every figure splits at the same
  day) and the raw events after it, with the same arithmetic, so the numbers are exact whatever the
  rollup's lag. "Unique visitors" over a range is the sum of the days: someone back on another day
  counts again.
- **Password** (`services.passwords`, `views/password.py`). Set or cleared on the form (a paid extra,
  charged once per link, `None` removes it). Stored with Django's hasher. `/s/<code>/unlock` shows a
  form; a correct password is remembered in the session as a **fingerprint of the hash** per link (at
  most 100 remembered), so changing or removing the password locks everyone out again, then goes
  through the ordinary `/s/<code>` path, which counts the click. `SU_PASSWORD_IP` (strict, every
  attempt) and `SU_PASSWORD_LINK` (looser, across IPs, **failed attempts only**, peeked before the
  guess and hit after it fails) mirror `FT_UNLOCK_*`, so someone who merely knows a code can't lock
  the real recipients out. An over-long guess is refused before hashing. Nothing on the page, nor on
  the preview, says anything about the destination or title until unlocked.
- **Preview** (`views/preview.py`, `/s/<code>+`): the destination's host, the title, "created N ago", a
  Continue button, `noindex` and `no-store`, `SU_PREVIEW_IP` (a plain 429 over the limit: nobody
  follows a printed code to it). A protected link's preview shows neither destination nor title before
  unlock. It hosts the report form.
- **Billing** (`services.billing`, `limits`; `source='short_url'`). Four extras, each charged **once
  per link** by `charge_extra`: a compare-and-swap on `alias_paid_at`/`password_paid_at`/
  `analytics_paid_at`/`extra_link_paid_at` under the link's row lock in the same transaction as
  `spend_credits` (a refused spend rolls the claim back; a price of 0 still stamps it as paid). The alias
  is charged at creation, the password the first time one is set, the detailed analytics when the
  owner opens them (`enable_analytics`; **while the price is 0 the first view stamps it paid**, so a
  later price rise doesn't take away what a link already had) and **an active link beyond
  `free_active_links`** when it is created or enabled (`is_extra_link`: the *unpaid* active links;
  a link that paid keeps its place for good, disabling and re-enabling it is free). Turning an extra
  off and on, changing a paid password, or re-enabling are free; there are no refunds and no recurring
  charge. The **hard cap** (`max_active_links`) counts active *and* disabled links, so disabling
  doesn't free a slot; only deleting does. `InsufficientCreditsError` is a 422 with a Top up link on
  the web and a 402 on the API.
- **Cost confirmation and `expected_cost`.** Credits are never spent unseen. The web quotes the cost
  (`quote_create`/`quote_update`/`quote_enable`/`quote_analytics`), answers a first POST with a
  confirmation panel or the shared `confirmModal` (which posts `confirm_cost`), and passes the
  confirmed total to the service as `expected_cost`; `create_link`, `update_link`, `set_enabled` and
  `enable_analytics` **recompute the cost inside the charging transaction (after the owner's row is
  locked) and raise `CostChangedError` (nothing charged or changed) when it differs**, so a free
  allowance used up in another tab, or a price change, asks again. `expected_cost=None` means
  "accept whatever it costs", for a caller with no one to ask. The API uses both: see "API" below.
  The services leave what they charged on the link as `credits_spent` (not stored) so the API can
  report it.
- **Limits and validation** (`services.links`): `title` up to 255 characters; up to 20 `tags`, ASCII
  `[a-z0-9_-]`, lower-cased, spaces turned into hyphens (so the tag filter works on SQLite and
  Postgres); `max_clicks` 1 to 2,000,000,000; `expires_at` must be in the future when set or changed
  (an unchanged one that has since passed is not an error); the cap on links above. `update_link` is
  partial and all-or-nothing, diffed against the **locked** row; the code and alias never change. An
  owner whose `User.status` isn't `ACTIVE` can create, edit or enable nothing (`OwnerInactiveError`,
  checked under the lock, since a deactivated owner's web session outlives the deactivation); disabling
  and deleting stay open.
- **Title fetching** (`services.titles`, the `fetch_title` task, queued by `enqueue_after_commit` when
  a link is created without a title, and again when the destination of a title-less link changes):
  **the one place the server requests a URL a user chose**, so it has SSRF guards. Every host is
  resolved and refused unless *all* its addresses are public; the connection then goes to the address
  that was checked (not a second lookup: DNS rebinding) with the host kept for `Host`, SNI and
  certificate verification; the same after each redirect (at most 3), every target also passing
  `validate_destination`; 5 seconds in total (a watchdog timer, so a drip-feeding server can't stretch
  it), at most 256 KB read, no compression, only `text/html` is parsed, the title is cut to 255
  characters; any failure leaves the title empty and logs only the link's id. The final write is
  conditional on the title still being empty **and the destination unchanged**, so a slow fetch can't
  save a title for a page the link left. **Trade-off, accepted:** it runs on the `default` queue (no
  `short_url` queue or worker) because a fetch is bounded to 5 s and a `default` worker is free right
  after; Receipts has its own queue because its work is minutes long. If title fetching ever
  starves file transfer's emails and zip builds, give it its own queue and `db_worker` in
  `supervise.py` and compose.
- **Abuse tooling**, modelled on file transfer's (#59) and written up in the same terms:
  - **Blocked domains** (`BlockedDomain`, `services.blocklist`; admin CRUD with an optional
    `expires_at`): an exact host, or `*.host`, which blocks the host **and every subdomain** (a wildcard
    covers its own bare host; it needs two labels; an IP can only be blocked exactly). Refused at
    create and destination edit (`BlockedDomainError`, the neutral "That address cannot be used.", an
    unchanged destination stays editable) and checked by `is_available` **and by `set_enabled(True)`**
    (so an owner can't pay to enable a link that can't work), which takes existing links offline too.
    It costs one indexed query on every redirect, deliberately uncached for now.
  - **Reports** (`services.reports`, `views/report.py`, `POST /s/<code>/report`): reason, optional
    details (2,000) and reporter email, no login, no password (it works on a protected link without
    unlocking it). `SU_REPORT_IP` strict per IP; `SU_REPORT_LINK` a looser per-link ceiling that is
    *peeked* first and *hit* only once a report was created, with the link looked up before the key
    is touched (a made-up code creates none). A repeat from the same normalized IP against the same
    link within 10 minutes is a form error, not a second row. The htmx path answers `HX-Refresh`
    when the link became unavailable (htmx doesn't swap a 404). The reporter's IP is kept 90 days:
    the daily `short_url.purge_report_ips` job nulls it on older reports
    (`apps.core.services.ip_retention.clear_old_ips`, shared with QR codes and Notes), so a pending
    report older than that no longer counts toward the auto-hold's distinct IPs.
  - **Auto-hold** (`services.hold`, off at `auto_hold_report_threshold` 0): `held_for_review_at`, a
    plain flag (not a status) set once the link has that many pending reports from *distinct
    normalized IPs* (the same /64 caveat as file transfer's: it raises the bar, it isn't a guarantee
    of N people). A held link is unavailable and **frozen for its owner except disabling it**
    (`LinkHeldError`; the API answers 409). Staff release it, or dismiss the last pending report.
  - **Takedown** (`services.takedown.take_down_link`, only from the admin): a distinct terminal status
    via one conditional `UPDATE ... WHERE status IN (active, disabled)`, recording who, when, the
    `takedown_reason` (**always shown to the owner**, never who reported it) and a staff-only
    `takedown_internal_note` (shown nowhere else), clearing a hold and marking pending reports
    actioned, all in one transaction. The owner is emailed ("one of your links was removed",
    `emails.send_link_taken_down_email`, autoescaped, no free text in the subject, confirmed address
    of an active account only) **only if staff opt in** on the confirmation page.
  - **Admin** (`admin.py`): read-only `ShortLinkAdmin` (search code/alias/destination/owner, state
    filter, pending reports), `LinkReportAdmin`, `BlockedDomainAdmin` (CRUD), `ShortUrlSettingsAdmin`,
    read-only `DailyLinkStatAdmin`. The abuse actions are admin *actions* (independent of
    `has_change_permission`), so each names a permission: `short_url.takedown_link`
    (`ShortLink.Meta.permissions`) for **Take down** (two-step page: reason, internal note, notify
    toggle default off), **Release abuse-review hold** and **Dismiss**; `short_url.add_blockeddomain`
    for **Block the destination domain** (two-step; subdomains toggle); `takedown_link` *and*
    `accounts.change_user` for **Deactivate the owner's account** (two-step; skips staff and the
    caller; optionally also takes down the owner's other active links). Deactivation sets
    `User.status` inactive, which the API and new sign-ins refuse, and `create_link`/`set_enabled`
    refuse for a session that outlived it. Superusers pass implicitly.
- **Safe Browsing** (issue #163; `services/safe_browsing.py` the client, `services/reputation.py`
  the policy, `hold.hold_for_threat`; migration `0005_safe_browsing`). Destinations are checked
  against Google's **Lookup API v4** (`threatMatches:find`: malware, social engineering, unwanted
  software, harmful apps), only when `SAFE_BROWSING_API_KEY` is set. Unset, every check is skipped
  and `manage.py check` warns `short_url.W002` (a Warning, never an Error: `migrate` runs the
  checks), like `GEOIP_PATH`. Settings: `SAFE_BROWSING_API_KEY`, `SAFE_BROWSING_TIMEOUT_SECONDS`
  (3: a person is waiting). The Lookup API sends the **URL itself** to Google (the hash-prefix
  privacy is the Update API's, which keeps a local database and was not built); the key is a
  query parameter, so errors raise `SafeBrowsingUnavailable` carrying only the exception type or
  status, never the request. Google offers it for non-commercial use and points commercial use to
  Web Risk (same shape, `uris:search`): a swap would be a change to `safe_browsing.py` only.
  - **Create and edit.** `reputation.check_destination(url)` raises `UnsafeDestinationError` (a
    `BlockedDomainError` subclass: the same neutral "That address cannot be used.", the same 403
    from the API, nothing about the list or the threat) and returns whether the URL was verified
    clean. It is called by `links._prepare` (so by `create_link` *and* the dry run
    `check_new_link`, before the transaction opens), by `update_link` (for a destination or UTM
    change, **before the row lock** is taken; a destination that only shows up under the lock is
    looked up there) and by `check_update`, so a refused request spends no rate-limit budget. An
    unchanged destination is never looked up. A verdict is remembered per process for 10 minutes
    (`CACHE_TTL`, at most `CACHE_MAX` entries), so a dry run and its real call make one lookup. A
    verified destination stamps `ShortLink.reputation_checked_at`; an unverified one (off, or
    failed open) leaves it null, which is what the recheck looks for.
  - **Fails open**, everywhere: not configured, a timeout, a non-200 or an unreadable reply never
    refuses a create or edit and never holds a link (logged at warning level). The destination
    rules, the block list, reports and takedown remain the baseline.
  - **The recheck** (`short_url.recheck_destinations`, hourly, lease 10 min; `reputation.recheck`):
    active, not-held links whose `reputation_checked_at` is null or older than `RECHECK_INTERVAL`
    (24 h), oldest first, up to `RECHECK_BATCH` (500) **distinct destinations** per run, which is
    **one API request** (hourly runs are 24 requests a day, far below the default quota; capacity
    is about 12,000 links a day, the backlog is worked oldest first). Clean destinations get
    `reputation_checked_at = now`; a flagged one puts each link on the abuse-review hold from #162
    (`hold.hold_for_threat`: unavailable, frozen for the owner except disabling) and files a
    **pending `LinkReport`** (`source='safe_browsing'`, reason phishing for social engineering,
    malware for the other threats, details naming the threat, no reporter) so it shows in the
    admin's report list (new `source` column and filter) for staff to take down or release. That
    report has no address, so it never counts toward `auto_hold_report_threshold`. An API failure
    **propagates** (it shows in `ScheduledJob.last_error`) and marks nothing, so the next run
    takes the same links. Disabled links are not rechecked (enabling one makes it due again soon).
  - **Releasing is remembered.** Dismissing the automated report, or "Release abuse-review hold",
    stores the destination in `ShortLink.reputation_cleared_destination`, and the recheck skips a
    link whose destination equals it: otherwise a false positive would be held again within a day.
    Changing the destination makes the link due again. (Editing a link *back* to a cleared
    destination is still refused at the edit, since Google still flags it.)
  - **Not done:** no check at redirect time (a link flagged since its last check keeps working
    until the next recheck, at most about a day), no Update API, and nothing for the owner beyond
    the "under review" state.
- **Web** (`urls.py` under `/links/`, `views/`, `templates/short_url/`): the dashboard (`/links/`, tabs
  All/Active/Disabled/Expired/Click limit reached/Taken down matching `display_state`, search over code,
  destination, title and tags, tag filter, sort by created/clicks, 25 per page, htmx list with
  `HX-Push-Url`: the receipts dashboard's pattern; the shared filtering is `services.filters`), create
  and edit forms (422 convention; the "your link will be ..." line; the cost panel), the link page
  (`/links/<id>/`, copy, QR from `/links/<id>/qr.png` rendered on demand with `SU_QR_USER`, never
  stored), row actions (`enable`, `disable`, `delete`: plain POSTs with a flash message), and the stats
  page (`/links/<id>/stats/?range=7|30|90|all`: totals always; a server-rendered SVG chart with a table
  fallback and the four top lists behind the paid analytics extra). Another user's link, or one the
  owner deleted, is a 404 on every page. `copyText`/`confirmModal` are the shared Alpine components in
  `core/js/components.js`. The Expires field (a date field and a time field, issue #245) and the link page's times use core's local-time
  helpers (see "Templates and static files"); the edit form is prefilled in UTC with `Z`
  (`views.form._initial`) for the script to show locally. The list's column header (the sort links)
  is hidden on a phone, so `link_list.html` also has a `md:hidden` "Sort by" bar with the same two
  links. The tab counts are the user's totals and **ignore the search and tag filter**, on purpose
  (the Receipts dashboard's rule). A flash refusal for too few credits (`enable`, the analytics
  extra) carries a "Top up your credits" link (`views.common.out_of_credits_message`). The admin's
  two-step confirmation pages use the admin theme's card/form/button classes (`admin/short_url/_*.html`).
- **Rate limits** (`RATELIMIT_RULES`): `SU_REDIRECT_IP` (120/min, also charged by `/unlock` GETs),
  `SU_CREATE_USER` (30/h), `SU_EDIT_USER` (60/h), `SU_QR_USER` (60/min), `SU_PASSWORD_IP` (15/10 min),
  `SU_PASSWORD_LINK` (30/10 min), `SU_PREVIEW_IP` (60/min), `SU_REPORT_IP` (5/h), `SU_REPORT_LINK`
  (20/h), and `SU_QUOTE_USER` (120/min, API only: see "Status codes"). The web and the API share
  the other user rules' budgets.
- **API** (`apps/short_url/api/`, `schemas/`; mounted at `/api/s/`, JWT only: router-level
  `auth=JWTAuth()` in `api/router.py`, so no endpoint can be added without it; `links.py` and
  `stats.py` share that one `Router`). It calls the same `apps.short_url.services` as the web views.
  Paths are relative to the mount: `GET /links` (`q`, `tag`, `status` = `all|active|disabled|expired|
  capped|taken_down`, `sort` = `-created_at|created_at|-click_count|click_count`, `limit` 1-100 default
  20, `offset`; answers `{count, limit, offset, results}`; the same `services.filters` as the
  dashboard; an unknown `status` or `sort` is a 400), `POST /links`, `POST /links/quote`,
  `GET|PATCH|DELETE /links/{id}`, `POST /links/{id}/enable|disable|analytics`, `GET
  /links/{id}/stats?range=`, `GET /links/{id}/qr.png` (`image/png`, `SU_QR_USER`) and `GET
  /links/{id}/preview` (what the public preview shows, plus `available`; the owner always gets the
  destination). `PATCH` is partial via `model_dump(exclude_unset=True)`; both bodies are
  `extra='forbid'` (an unknown key, including `alias` on a `PATCH`, is a 422); an explicit `null`
  clears `expires_at`, `max_clicks` and `password` and is a 422 for the other fields; `utm_*` are flat
  fields merged into the destination; an empty `PATCH` changes nothing and spends no rate-limit
  budget. `expires_at` takes an ISO 8601 date-time (no offset: read in `TIME_ZONE`) or a bare date
  (`2027-12-31`), which means the end of that day in `TIME_ZONE` -- `schemas.link.ExpiresAt`, like
  file transfer's `ExpiryDate`, so every client means the same thing and the CLI sends the date as
  it is. A `LinkSchema` is the link without the password (only `password_protected`), with `state`
  (`display_state`, the block list queried once per page), `analytics_enabled` and `takedown_reason`
  (only when taken down, never the internal note or the reporter); the single-link endpoints return
  `LinkDetailSchema` (adds `costs` and `credits_spent`).
  - **Costs for a client with no one to confirm with.** The API accepts whatever a request costs
    **unless the client says what it expects**: `expected_cost` (the body of `POST /links` and
    `PATCH`, a query parameter of `enable` and `analytics`) is passed to the services as their
    `expected_cost`, so a mismatch is a **409** (nothing charged or changed) whose detail names the real
    total. Every write reports **`credits_spent`**, what it actually charged (0 on a read, on a free
    write, and on a no-op such as enabling an active link). `POST /links/quote` validates a create body
    exactly like the create (`services.check_new_link`: fields, alias shape and availability, owner
    status, the cap; no writes, no password hash) and answers `{credits, charges, balance,
    affordable}`; it spends none of `SU_CREATE_USER` (only `SU_QUOTE_USER`). `GET /links/{id}` reports `costs`
    (`{enable, analytics, password}`: what each paid action would cost that link now, or **`null`**
    for an action the link's state would refuse: `enable` unless the link is disabled, not under
    review and not pointing at a blocked destination; `analytics` for a taken-down link;
    `password` for one under review or taken down. 0 still means free or already paid). The CLI
    uses all of it: quote, ask, create with `expected_cost`; for a `null` it says "not possible
    right now" instead of asking to pay (and enabling an already active link just says so).
    Write responses carry the real `updated_at` (the services set it on the instance they write
    through `QuerySet.update`, which skips `auto_now`).
  - **Status codes** (`api/common.py`): **400** a service `ValidationError` (a bad field as `field:
    message`, the cap on links, a link that can no longer be changed, an unknown `status`/`sort`/
    `range`); **402** `InsufficientCreditsError` (one documented code, as in the other APIs);
    **403** `BlockedDomainError` (the neutral "That address cannot be used.") or `OwnerInactiveError`;
    **404** another user's link, or one the caller deleted (never 403; deleting twice is a 404 the
    second time); **409** the alias is taken/reserved/once someone's (`AliasTakenError`, never saying
    whose), a link held for review (`LinkHeldError`, only disabling works) or `CostChangedError`;
    **422** ninja's own validation (a list-valued `detail`); **429** `RateLimitExceeded` with
    `Retry-After`. `POST /links/quote` and every `POST /links` first charge the loose per-user
    `SU_QUOTE_USER` (120/min), so polling a quote or retrying a refused create is bounded. A refused
    create (400/403/409, anything `check_new_link` catches) spends none of `SU_CREATE_USER`: that
    budget is charged after the check and before `create_link`. `PATCH` runs `services.check_update`
    (not editable, held, inactive owner, any field that is invalid, a blocked destination: 404/409/
    400/403) *before* it charges `SU_EDIT_USER`, so those refusals spend none of it; a 409 for a
    changed cost needs the transaction and **does spend one edit**. Enable/disable/delete/
    analytics/stats/preview have no rule, as on the web.
    Tests: `apps/short_url/tests/test_api_*.py` (helpers in `api_support.py`) over Django's test
    client.
- **CLI** (`admin/shorturl.py`, `inv shorturl ...`; `SHORTURL_PASSWORD`, token `~/.shorturl_token.<env>`):
  `login`, `create <url> [--alias --title --tag... --expires --max-clicks --password --include-bots
  --utm-* --yes]`, `quote`, `list`, `get`, `update`, `enable`, `disable`, `delete`, `analytics`,
  `stats [--range]`, `preview`, `qr --out`. It is the first CLI on the shared plumbing in
  `admin/utils.py` (`api_request`: default timeout, a bounded 429 retry that doesn't sleep on an
  hourly rule's `Retry-After`, a connection error exiting 1; `api_error_text`/`raise_for_api_error`
  flattening ninja's 422 list; `receipts` and `filetransfer` still carry their own copies, to be moved
  over). Anything that can charge **asks first and sends the confirmed amount as `expected_cost`**
  (`create` quotes, `update --password`/`enable`/`analytics` read `costs` from `GET /links/{id}`; a
  refused or unaffordable one exits 1 before charging); `--yes` skips the question and the guard and
  accepts any cost; `delete` asks too. The link's own password is never an argument (shell history):
  `--password` is a flag that reads `SHORTURL_LINK_PASSWORD` or prompts with echo hidden. `--expires`
  takes an ISO date (the end of that day) or date-time; `update` has `--clear-tags|expires|max-clicks|
  password` and `--include-bots/--filter-bots`. Tables show the full link id (what the other commands
  take). Tests: `admin/tests/test_shorturl.py` (HTTP mocked) and the shared helpers in
  `admin/tests/test_cli_utils.py`.
- **Tests**: `apps/short_url/tests/` (the redirect matrix, every service, the web views, admin,
  analytics, abuse, the API and the services' API support), `admin/tests/test_shorturl.py`, the
  Playwright `tests_e2e/test_short_url.py` (create with an alias and the cost panel, follow, edit,
  preview, stats, disable and the neutral page, enable; run on the same server as the Receipts test,
  `receipts_server`, which hosts every product; a follow is Playwright's HTTP client with
  `max_redirects=0` and a person's `User-Agent`, because the destination is a made-up public host a
  browser couldn't load, and headless Chromium would count as a bot) and the AI plan
  `tests_e2e/ai/short_url.md`. A change to its API regenerates `docs/openapi.yml` (see "OpenAPI
  document" under "API").
- **Not done / follow-ups.** Safe Browsing (#163) is built (see its bullet above; it needs
  `SAFE_BROWSING_API_KEY` in the env files, a manual step). One infra follow-up: the GeoLite2 database and
  `GEOIP_PATH` have to reach the containers (#171). A dedicated short domain, anonymous shortening,
  bulk create, a trash with restore and device/geo routing are out of scope for v1.

### To-do

`apps.todo` (issue #161, foundation #178; app label `todo`) is a task manager in the spirit of
Todoist: tasks with a Markdown description, a due date with an optional time, a priority, labels
and subtasks one level deep, shown on Today / Upcoming / All / Closed / Trash pages. A product
(same layer as `qr_code`/`file_transfer`/`receipts`/`short_url`), logged-in users only. **Built so
far:** the foundation (this section), repeating tasks (#179, "Recurrence"), comments with task
references (#180, "Comments and references" below), search with saved filters (#181, "Search and
saved filters" below), attachments (#184, "Attachments and storage billing" below), reminders
(#182, "Reminders" below), AI date parsing in the title (#183, "AI date parsing" below) and tasks
added by email (#186, "Email intake" below), the JWT API with the `inv todo` CLI (#187, "API and
CLI" below), task states and resolutions (#272, part 1 of 4 of #271, "States and resolutions"
below) blockers (#273, part 2 of 4, "Blockers" below) and the activity log (#274, part 3 of 4,
"Activity log" below) and the API/CLI change for all of that (#275, version 2 of the JWT API, "API and
CLI" below; the Android app follows in its own repository).
Layout like `receipts`/`short_url`: `models/`, `services/`, `forms/`, `views/`, `templatetags/`,
`templates/todo/`, `static/todo/`, `jobs.py`, `admin.py`, `checks.py`, `urls.py` (mounted at
`/todo/`, `app_name = 'todo'`).

- **Constants** (`apps/todo/limits.py`, re-exported by `services/limits.py`: the models need them
  and a model can't import the `services` package, whose `__init__` imports the models):
  `TITLE_MAX` 500, `DESCRIPTION_MAX` 20,000, `LABEL_NAME_MAX` 50, `LABEL_DESCRIPTION_MAX` 255,
  `FIRST_TASK_NUMBER` 1000.
- **Models.** `TodoSettings` (a `SingletonSettingsAdmin` singleton, `/admin/todo/todosettings/`):
  `free_tasks_per_month` (10), `task_price` (10 credits; 0 makes tasks free), `trash_days` (30),
  `max_open_tasks_per_user` (10,000, a hard cap on non-trashed open tasks) and `max_labels_per_user`
  (200). `TodoAccount` (pk = the user) is created lazily by `services.accounts.get_account`: the
  next task number, `default_due_time` (09:00), the month count (`month_key` `YYYY-MM` in the user's
  zone + `month_task_count`) and `creation_blocked_at`. `Label` (per user, `#rrggbb` lower-case
  colour, a description shown as the chip's native `title`, `position`; unique per user ignoring
  case; `Meta.ordering` is `position, name`, but an aggregating query drops it, so
  `services.labels.list_labels` orders explicitly). `Task`: UUID pk, `number` (**per user**,
  unique with the user, never reused: a trashed or purged task keeps its number out of circulation),
  `parent` (self FK, `CASCADE`, one level: a subtask's parent has no parent, enforced by the services
  and `clean()`), `title`, `description` (Markdown), `description_text` and `title_text` (the
  normalised copies search will run over; `Task.save()` keeps them in step, also with
  `update_fields`), `priority` (0 none, 1 highest to 3), `due_date` and `due_time` (the user's local
  date and wall-clock time, **not an instant**; a time only with a date), `completed_at`,
  `deleted_at` (the Trash is a column, not a status), `position` (manual order among a parent's
  subtasks) and `today_position` (manual order of the Today list: two columns, see "Ordering"),
  `source` (`web`, `api`, `email`, `recurrence`), `charged_credits`, `unpaid_at`, `labels` (M2M). The user's time zone
  turns the local date into an instant only when something needs one: `services.dates.due_at(task,
  account)` uses `local_datetime` with `due_time` or the account's `default_due_time`; "today" is
  always `user_today(user)` (`apps.accounts.services.timezones`).
- **Numbering and billing** (`services.accounts`, `services.billing`). `tasks.create_task` is one
  `transaction.atomic()` that calls `allocate_number(account)` (locks the account row with
  `select_for_update`, so two creations can't read the same number, reads and bumps
  `next_task_number`, and refreshes the passed account from the locked row), then
  `charge_task_creation(account, settings, *, number, allow_unpaid)`: it counts the task in the
  user's calendar month (`month_key` in **their** zone; a new month resets the count), and beyond
  `free_tasks_per_month` spends `task_price` credits (`spend_credits`, `source='todo'`, description
  `To-do: task #<number>`) unless the price is 0. Subtasks and every occurrence count, from any
  source. `InsufficientCreditsError` **rolls the whole creation back** (the number and the count
  too), the web showing a 422 with a Top up link. `allow_unpaid=True` is for a task the user did not
  ask for (the next occurrence of a repeating task, #179): it is created owed (`unpaid_at` set,
  `charged_credits` = the price) and `TodoAccount.creation_blocked_at` is set, which makes
  `create_task` refuse (`'Top up your credits to add tasks: a repeating task is waiting to be
  paid.'`, `__all__`) for everything that is not `allow_unpaid`. The `credits_added` receiver
  (`apps.py`, `weak=False`, `try/except`; connected next to Receipts' and file transfer's) calls
  `billing.on_credits_added`, which only queues `settle_unpaid_tasks(user_id)` (a `default` queue
  task, through `enqueue_after_commit`, and only for a user whose account is blocked). It settles the
  user's unpaid tasks oldest first, each in its own transaction with the task row locked, stopping at
  the first the balance can't cover, and clears the block when none remain; idempotent. That last
  step (`billing._unblock_if_settled`) runs its "none remain" check and the clearing in one
  transaction under the account row lock (the one `allocate_number` takes), so a concurrent
  `create_task(..., allow_unpaid=True)` can't have its block cleared over its new unpaid task.
  **An unpaid task cannot be deleted forever** (decision on the review of #192): deleting the debt
  would let the user top up 1 credit, have `settle` find nothing owed and unblock creation. So
  `delete_forever` refuses a task that is unpaid, or whose subtasks are (`tasks.owes_credits`; a
  `ValidationError` with `UNPAID_MESSAGE`, which the web shows as a 422 / flash message, the 422
  with a Top up link (`credits_url('history')`)), and `purge_trash` skips such tasks, and a
  parent holding one, until a settle pays them; they then follow the normal Trash rules. Trashing,
  restoring and completing an unpaid task stay allowed, and deleting one does not clear the block
  (only a settle does). Nothing is ever refunded: completing, trashing, deleting forever or
  purging keep what was paid. `get_account(user)` hands back an account whose `.user` is the
  `user` passed in, so billing and the pages cost no extra query. `month_usage` is
  `(tasks created this month, free allowance)`; the pages show `min(used, free)`
  (`views.common.free_line`) as "N of F free tasks used this month".
- **Services** (`services/tasks.py`; a refusal is a `django.core.exceptions.ValidationError` keyed
  by field, `__all__` for none). `create_task` validates before writing anything: title (stripped,
  1 to 500), description (`\r\n` normalised, at most 20,000; the form has no `max_length` of its own and calls
  this same check, so a browser submission at the limit is accepted), priority 0 to 3, a time needs a date,
  the parent is the user's own open non-trashed top-level task (`'A subtask cannot have
  subtasks.'`; re-read under its row lock inside the creation transaction, after the account lock,
  so it can't be moved under another task in between), labels are the user's own, the blocked state and the open-task cap (both checked
  under the account lock). `update_task(task, *, changes)` is partial (`UPDATABLE` keys), computes
  every value before assigning any (a refusal leaves the instance untouched), clears the time when
  the date is cleared, lets a task move under a parent only when it has no subtasks of its own (decided inside the
  write's transaction with the task and the new parent locked, `select_for_update` in pk order, so
  two concurrent moves can't leave two levels of nesting), and refuses a trashed task. A date
  change resets `today_position`. `complete_task` is "close as Done" (`close_task`, see "States and
  resolutions"): a conditional write (`completed_at IS NULL`) that also completes the open, non-trashed
  subtasks in the same transaction by default (the web asks first, see below; it also creates the next
  occurrence of a repeating task, see "Recurrence"); `uncomplete_task` leaves a subtask's parent as it is.
  `postpone_task(task, preset=, date=)`: `tomorrow`, `next_week` (the next Monday *after* today,
  so on a Monday it means in 7 days), `next_weekend` (the next Saturday after today, on a Saturday
  in 7 days), `date` (today or later), "today" being the owner's, keeping the time; a task without a
  date gets one. `reschedule_overdue(user)` sets `due_date` to today on every open overdue task that is not
  muted (On hold, Blocked).
  `trash_task` stamps the task and its not-yet-trashed subtasks with **one** `deleted_at`;
  `restore_task` clears it on the task and the subtasks with that same value (a subtask trashed on
  its own stays trashed) and refuses a subtask whose parent is still trashed; `delete_forever`
  cascades; `purge_trash()` (the daily `todo.purge_trash` job, lease 1 h) deletes what was trashed
  more than `trash_days` ago in batches, logging and skipping a row that fails.
  `toggle_checklist(task, index, checked)` is `apps.core.markdown.toggle_checklist_item` applied to
  the description *as it is now* (the row is re-read with `select_for_update` in the same
  transaction as the save, so two boxes ticked at once both survive) and saved through
  `update_task`; it returns the fresh task. `reorder(user, scope=, ids=, parent=)` writes the
  index of each id into the scope's column (`today`: `today_position` of the tasks due today,
  `dates.todays_tasks`, the overdue ones excluded; `subtasks`: `position` of the children of
  `parent`) and ignores the rest.
  `services/labels.py`: `create_label` (name whitespace-collapsed, unique ignoring case with a
  friendly message, the per-user cap, colour validated and lower-cased, empty = `#8fa89e`),
  `update_label` (`None` leaves a field), `delete_label` (tasks keep their other labels),
  `reorder_labels`, `list_labels` (with `task_count` of tasks not in the Trash).
  `services/references.py`: `resolver_for(user)` is the `ReferenceResolver` for
  `apps.core.markdown.render` (one query; only the user's own non-trashed tasks link) and
  `TASK_URL_PATH` the pattern of a task page's path (`/todo/<number>/`) that makes a pasted task
  URL a reference too; comments render through both (see "Comments and references").
- **Ordering** (`services/dates.py`). The default sort, in every list: due date ascending with
  undated last, then date-only before timed, then the time, then priority (1 first, none last),
  then oldest; done in the database (`order_tasks`, so pagination works). **Today and Upcoming (issue #272)
  group each day by state first** (In progress, To do, muted: `dates.order_grouped`, see "States and
  resolutions"); the API keeps this plain order. `?sort=` on All:
  `priority` (then date), `created` (newest), `title` (the normalised title). **`?dir=asc|desc` reverses it** (`dates.sort_direction`; each sort has a default: `date`, `priority` and `title` ascending, `created` descending; `order_tasks(qs, sort, direction)` returns the exact reverse of the default order for the opposite direction, ties included, and an unknown `dir` means the default). The "Sort by" bar (`views.lists.sort_links`) links the active sort to the opposite direction, so a second click reverses it, shows a small up/down arrow (with an `sr-only` "sorted ascending/descending") on it, and writes `dir` into the URL only when it isn't the sort's default. Only the All page has the bar; the search page's sort `<select>` is unchanged. **The All page's bar has a last sort, Manual** (`dates.LIST_SORTS` = `SORTS` + `manual`; the API, saved filters and search keep `SORTS`): `Task.all_position` (migration `0016`, third column), `order_tasks(qs, 'all_manual')`; the open rows (subtasks included, as in the list) have drag handles; Manual has **no direction** (`?dir` is ignored, its link never flips, no arrow), and `order_tasks` reverses `all_manual`/`today_manual` like any sort if asked (`data-scope="all"`, `reorder(scope='all')`). The list is paged, so a reorder only swaps the places the posted page's ids already hold in the whole order (`_reorder_all`, under the account lock), numbering every task by place (ties at 0 settle) and writing only the rows that change; a new task goes last (`next_all_position`) once a manual order exists. **Clicking anywhere on a row opens the task** (`tasks.js`: a click on a `.task-row` that is not on a link, button, field, menu, `[x-data]` or the handle, and not ending a text selection, clicks the row's `a.task-title`; Ctrl/Cmd-click `window.open`s it in a new tab). The first drag numbers every open task (`bulk_update` in batches of 500). Playwright: `tests_e2e/test_todo_manual_sort.py`. **Manual order exists
  in three lists, each with its own column**, so ordering one never changes another (the third, All tasks, is described above): Today
  (the tasks due *today*, subtasks included; the overdue ones keep the default sort above them) in
  `Task.today_position`, and a parent's subtasks in `Task.position`. Judgement call, since a task
  can't otherwise tell "never positioned" from "positioned first": `reorder` writes 0, 1, 2, ...,
  so a list with any value above 0 in its column is *manually ordered* (`dates.has_manual_order`)
  and gets that column then the default order, otherwise the default sort. **The rule: the set
  that decides, the set a new task's value is taken over and the set the view orders are the same
  set.** Today: `dates.todays_tasks`; `create_task` gives a new task due today `max
  today_position + 1` over that set when it is manual, and every other task 0 (so a task created
  for another day, or while nobody reordered Today, never changes how any Today sorts, and the
  default stays due time then priority unless the user reordered *that* list). A date change
  (`update_task`, `postpone_task`, `reschedule_overdue`) resets `today_position` to 0, since a
  place in one day's order means nothing on another. Subtasks: `dates.subtasks_of(parent)`;
  `next_position` takes the max over that parent's subtasks, so a drag in one parent's list never
  orders another's. A top-level task's `position` stays 0. SortableJS (`sortablejs@1.15.6` from
  cdnjs, loaded with core's `initSortableList` through `core/partials/sortable_script.html`, only on Today, the
  task page, Labels and Filters) posts the order to `POST /todo/reorder/`
  (`scope`, `ids[]`, `parent`: the parent's number), answered 204. The handle (`.drag-handle`) is a
  focusable `role="button"` span (not a `<button>`: Firefox won't start a drag from one inside the
  draggable row) named "Reorder <name>"; the **up and down arrow keys move the row** and post the order
  (one request per burst, announced in a polite live region, which also says "already first/last" at the
  ends), so ordering needs no mouse (`initSortableList`, wired by `tasks.js`'s `makeSortable`).
  The filters list also fetches `todo:filter-sidebar` into `#sidebar-filters` after a save
  (`data-after-reorder-url`), so the sidebar shows the new order.
- **Views and URLs** (`views/`; every one `@login_required`; another user's task, and a *trashed*
  task where a view doesn't accept one, is a **404**, never a 403: `views.common.owned_task`).
  `todo:home` `/todo/` (no list of its own: a 302 to the list the account opens on, keeping the
  query string; see "Start page" below), `todo:today` `/todo/today/`, `todo:upcoming` `/todo/upcoming/` (14 days, every day listed, "Nothing
  due"), `todo:all` `/todo/all/` (50 per page, `?sort=`), `todo:completed`, `todo:trash`,
  `todo:list` `/todo/list/` (the partial every page fetches with htmx: `view`, `sort`, `page`; the
  response's `HX-Push-Url` is the *page* URL, a direct GET redirects to the page),
  `todo:create` `POST /todo/new/` (the quick-add form: on success the list of the hidden `view` is
  re-rendered into `#task-list`, with the cleared form `#quick-add` and the sidebar count swapped
  out of band), `todo:task` `/todo/<number>/` (also a trashed task, read-only with Restore),
  `todo:edit` (`part=title|description|details`, so each part of the page saves on its own; no part
  is the whole form; **the details have no Save button**: `form[data-autosave]` submits itself from
  `tasks.js` on every change of a named control (the date and time fields' hidden inputs, the
  priority select, an accepted AI chip), coalesced into one request, `hx-sync="this:queue last"`,
  nothing sent when the values equal those last sent; the labels and repeat popovers save when they
  close (their Alpine `open` watch sends `popover-closed`; changes inside `[data-save-on-close]`
  wait). **A save swaps nothing itself** (`hx-swap="none"`): the answer is still the whole panel, and
  the script sets `hx-select-oob` per request to the parts the change touched (`#task-msg` always,
  `#task-details-fields` for any change but the priority, `#task-repeat-line` unless only labels
  changed, `#task-reminders` for the date or time), so an editor or menu open elsewhere in the panel
  stays open and the form with `#details-save-status` ("Saving…" / "Saved" / "Not saved", one
  persistent `role="status"`) is never replaced; those ids must stay in every panel
  (`tests/test_details_autosave.py`). A time typed on a task with no date waits for the date ("Choose
  a date to save the time."); typing takes an earlier "Saved" away; the "Type a date" chip is not
  accepted by an autosave (`title_parse.js` accepts on submit in the quick-add box only); a change not
  sent when the page is left goes out with `navigator.sendBeacon` on `pagehide` (not one clearing a
  date that has reminders, which asks first: the count is on `#task-details-fields`, the saved date is
  the one last sent, since a hidden input's `defaultValue` follows its value); text typed into a field
  that a swap replaces, while the request was in flight, is put back; and a `<noscript>` Save button
  covers no JavaScript),
  `todo:complete`, `uncomplete`, `postpone` (`preset`, `date`), `trash-task`,
  `restore`, `delete` (a trashed task, forever; an unpaid one is a 422, see "Numbering and billing"), `checklist` (`index`, `checked`; answers the
  re-rendered `#task-description`), `subtask-add`, `todo:reorder`, `todo:reschedule-overdue`,
  `todo:labels` (GET the page, POST add) with `labels/<id>/edit/`, `labels/<id>/delete/`,
  `labels/reorder/`, and `todo:settings` (GET, POST the default due time). Every page renders
  through `views.common.render_page` (creates the `TodoAccount` on first visit; adds the sidebar
  entries, the count beside Today, `todo_blocked` and the free-tasks line). **htmx answers**: an
  action on a row (`ctx=row`, the default, with the `view` the row is in) answers the re-rendered
  `task_row.html`, or an *empty* body when the row no longer belongs to that list
  (`views.lists.belongs`: completed from Today, postponed past the date, trashed anywhere), which
  htmx swaps in to remove it, plus the sidebar count out of band (completing a parent that had open subtasks adds an out-of-band
  `<li id="task-N" hx-swap-oob="delete">` per subtask it completed, so their rows leave the same
  list instead of staying open until a reload); from the task page (`ctx=page`)
  it answers the whole `task_panel.html` (`#task-panel`); without htmx it redirects back (a POSTed
  same-site `next`, else the `Referer`, else Today). Errors follow the 422 convention with
  `HX-Retarget` to the slot of the control that was used (`#quick-add-msg`, `#task-msg`,
  `#subtask-msg`, `#label-msg`, `#settings-msg`, else `#todo-msg`); `InsufficientCreditsError` is a
  422 with a Top up link (`credits_url('history')`). A parent with open subtasks asks first: its
  circle and its Complete button open the close dialog (plain POST, so the redirect-back path above;
  see "States and resolutions"), which replaced the shared `confirmModal` question. The Postpone menu
  is Alpine in the template.
  `static/todo/js/tasks.js` (deferred, wired through `htmx.onLoad` so it covers swapped-in HTML)
  enables the description's checklist boxes (the server renders them `disabled`; a change posts to
  the block's `data-checklist-url`) and makes `[data-sortable]` lists sortable by their
  `.drag-handle`. Template tags (`templatetags/todo_ui.py`): `{% render_description task %}` (the
  Markdown through `apps.core.markdown.render` with `resolver_for` and `TASK_URL_PATH`; a text over
  the Markdown size guard is shown escaped instead of failing the page), `{% due_badge task %}` (red
  when overdue, `Today`, `Tomorrow`, the weekday for the next 6 days, else `5 Nov`, with the year
  when it isn't this year's; the time when set), `{% priority_flag task %}` (red / amber / sky for
  1 / 2 / 3, each with a dark twin), `{% label_chip label %}` (the colour at 20% as the background
  and as the text, the description as `title`; in dark mode the text is `--chip-dark`, the colour lightened
  until it has 4.5:1 on the dark card, `todo_ui.dark_mode_color`, applied by the layout's `.dark .label-chip`). Times a page shows (`completed_at`, `deleted_at`) go
  through `|date`, so they follow the user's saved zone.
- **A row action refreshes what else on the page it changes** (`views.tasks.after_action` /
  `_refreshed_neighbours`, out of band, ignored by htmx when the target is not on the page): the other
  open occurrences of a repeating task (`offers_stop_repeating` depends on how many are left) and, for a
  subtask, the parent's Complete button (`partials/complete_button.html`, its question names the open
  subtasks). A success on the Labels and Filters pages clears the earlier refusal in `#label-msg` /
  `#filter-msg` (`clear_msg`), and a successful row action clears `#todo-msg` (`CLEAR_PAGE_MSG`).
  **Trashing, restoring or deleting forever a parent also removes its subtasks' rows** (out of band,
  `_rows_removed`: only the subtasks the action really moved, so one trashed on its own stays listed), as
  completing it already did, and a completion that makes task creation blocked fills the always-present
  `#todo-blocked` slot with the "Tasks are blocked" banner (`partials/blocked_banner.html`) instead of
  waiting for a reload. **A list whose last row has left shows its empty state**: lists marked
  `data-empty-list` carry a `<template data-empty-state>` (or, like the Overdue section, a
  `data-vanish-when-empty` section) that `tasks.js` shows or removes as rows leave and come back, since an
  action answers the row, not the list. The filter rename and delete answers carry the sidebar's filters
  block out of band (`#sidebar-filters`).
- **Editors discard on Cancel and Escape** (title, description, label, filter rename): the Alpine handlers
  call `todoCancelEdit(form, slot)` (`tasks.js`), which resets the form to the saved text and clears the
  refusal an earlier save left in the slot, as the comment editor already did. The Repeat control is not
  rendered on a subtask or a completed task (it could only answer "A subtask cannot repeat."); its button
  label writes an `until` date in the user's format (`11/02/2026`) like the chip (`recurrence.js`, `untilText`). An inline rename
  updates the tab title (`#task-panel[data-document-title]`); the settings page is "Settings - To-do - ZipTrigo".
  Accessibility: a rendered checklist box is named from its item's text (`tasks.js`), looks dark in dark mode
  (`color-scheme`), and the sidebar's "Filters" label is a plain paragraph inside the labelled nav, not an
  `h2` that came before the page's `h1`. On a phone the sidebar menus are horizontal scrollers:
  `[data-scroll-hint]` lists get `data-more-right` from `tasks.js` while items are hidden to the right, and
  the layout's CSS fades their right edge. A trashed task's page has no Subtasks section (its subtasks are
  trashed with it). Admin: `ReminderDelivery`'s plural is "reminder deliveries", the Tasks changelist's
  Unpaid column says "Unpaid" only for an owed task (a red cross for the normal state read as an alarm).
- **Start page.** `TodoAccount.default_view` (`DefaultView`: `today` default, `upcoming`, `all`;
  `db_default` too, migration `0020`) is the list To-do opens on. `/todo/` (`todo:home`, the
  product's `url_name`, so the header menu and the home page card) only redirects to it
  (`views.lists.home_page`), which is why Today has its own address, `/todo/today/`; a link that
  means Today specifically (the sidebar, "Reschedule overdue") keeps `todo:today`, while a generic
  "back to To-do" (the fallback of `redirect_back`, quick add with no usable Referer) goes to
  `todo:home`, so it lands on the chosen list. The redirect is deliberate (each list keeps one
  address, which the sidebar highlight and `HX-Push-Url` rely on). Chosen on the settings page ("Start page", `SettingsForm.default_view`; a post
  without it leaves it alone, an unknown value is a 422 `Open To-do on: Choose Today, Upcoming or
  All.`), `services.accounts.clean_default_view` / `set_default_view`, `GET|PATCH /api/todo/settings`
  (`default_view`; a bad value, `null` included, is a 400 before `TODO_EDIT_USER` is spent; OpenAPI
  2.18.0) and `inv todo settings local --default-view upcoming`. Tests:
  `apps/todo/tests/test_default_view.py`; AI case TODO-78.
- **Rate limits** (`RATELIMIT_RULES`): `TODO_CREATE_USER` (60 per minute: task and subtask
  creation, web and later the API) and `TODO_EDIT_USER` (240 per minute: every other mutation), plus `TODO_COMMENT_USER` (60 per
  minute: adding and editing a comment; deleting and restoring one spend `TODO_EDIT_USER`) and
  `TODO_BLOCKER_SUGGEST_USER` (120 per minute: the "Blocked by" box's suggestions; over it the box offers
  nothing, never an error; issue #273); the four `TODO_EXPORT_*` rules are under "Exports" below.
  A form is validated first and the limit charged after, so a refused form spends nothing; over the
  limit `ratelimit.web_response` (retargeted to the control's message slot).
- **Admin**: `TodoSettingsAdmin` (singleton, superusers), and read-only `TaskAdmin` (search title,
  number, user email; filters for priority, source, completed, trash, unpaid), `TodoAccountAdmin`,
  `LabelAdmin`, `CommentAdmin` (revisions inline) and `RecurrenceAdmin`, none with add, change or
  delete (the user admin lists `todo` in `CASCADE_WITH_USER_APP_LABELS` so deleting a user still
  works).
- **Recurrence** (issue #179; `models/recurrence.py`, `services/recurrence.py`,
  `static/todo/js/recurrence.js`, migration `0003_recurrence`). A repeating task is a chain of
  ordinary `Task` rows, each billed, numbered, completed and searched like any task, sharing one
  `Recurrence` (`Task.recurrence`, `SET_NULL`, `related_name='tasks'`): `rrule` (an RFC 5545 `RRULE`
  value, canonical, no `RRULE:` prefix, no `DTSTART`), `mode`, `anchor_date`, `ended_at` and
  `anchor_day` and `occurrences_created` (1 for the first task). Each occurrence also stores the
  anchor it was scheduled for, `Task.recurrence_anchor`. Only a top-level task repeats. Dependency:
  `python-dateutil` (`dateutil.rrule`).
  - **Rules** (`services.recurrence.parse_rule`, the one place a rule is validated; the form and
    `create_task` / `update_task` all go through it): `FREQ` `DAILY|WEEKLY|MONTHLY|YEARLY`
    (required), `INTERVAL` 1..365, `BYDAY` (an ordinal `-1`, `1`..`4` only for `MONTHLY`: `1MO`,
    `-1FR`), `BYMONTHDAY` 1..31 or -1, `BYMONTH` 1..12, `COUNT` 1..1000 *or* `UNTIL` `YYYYMMDD`;
    `WKST` is ignored and anything else (`BYHOUR`, `BYSETPOS`, `SECONDLY`, ...) is
    `ValidationError('Unsupported repeat rule.')`. It returns the canonical form (upper case, parts in
    the order FREQ, INTERVAL, BYDAY, BYMONTHDAY, BYMONTH, COUNT/UNTIL, `INTERVAL=1` dropped, which
    `recurrence.js` also writes); a rule over 255 characters, or with no date from yesterday on
    (`UNTIL` in the past, 30 February), is refused. "No date from yesterday on" is judged on the
    **user's** today, not UTC's: `parse_rule(value, today)` and `clean_rule(value, today)` take
    `user_today(user)` (the form, `create_task` and `update_task` pass it), so `UNTIL` of the user's
    own today is accepted at 23:30 in Chicago. `describe(rrule)` is the sentence for the UI
    (`Every 2 weeks on Monday, Wednesday`, `Every month on the last day`, `Every year on March 3,
    5 times`, `..., until 12/31/2026`; any other combination `Custom repeat (<rule>)`). The rule keeps
    words ordered by the date format (`March 3`, or `3 March` for `dmy`); the end date is a real date
    in the active wording (`describe(rrule, formats=None)`; the API passes `PUBLIC` explicitly).
    `next_date(rrule, after, day=None)` is `rrulestr(..., dtstart=after).after(dtstart, inc=False)`:
    **an explicit `BYMONTHDAY` beyond the month's length is skipped by dateutil, not clamped** (`31`
    has no February) and `-1` is the last day. **A monthly/yearly rule with no day of its own** (no
    `BYMONTHDAY`, no `BYDAY`) repeats on the day of the month the schedule was set on, **clamped to
    a short month's last day** instead of skipping it: 31 Jan, 28 Feb (29 in a leap year), 31 Mar,
    30 Apr, 31 May; a yearly one on 29 Feb falls on 28 Feb in other years and on the 29th again in
    leap years. Over the 28th (`day`, default `after`'s day) `_iterate` runs the rule on the 1st of
    each period (`BYMONTHDAY=1`, from the 1st of `after`'s month so `INTERVAL` still counts from it;
    `BYMONTH` = `after`'s month for a yearly one) and moves each result to `min(day, month length)`,
    checking `UNTIL` against the moved date. `Recurrence.anchor_day` keeps the intended day once
    `anchor_date` itself has been clamped (set with the anchor when the schedule is set: creation or
    a rule change; fixed mode passes it as `day`, from completion uses the completion date's own).
    **`COUNT` is stripped from
    `next_date`**: dateutil would restart the count at every computed date, so
    `occurrences_created` counts instead.
  - **Anchor and the two modes.** `anchor_date` is the date the *current* occurrence was scheduled
    for by the rule. Postponing or editing an occurrence's `due_date` never changes it (rent
    postponed from the 1st to the 5th still has its next one computed from the 1st). Editing the
    *rule* (a different rule or mode, through `update_task`'s `rrule`/`recurrence_mode`, which
    the details form posts) sets it to the task's date; the same rule and mode change nothing. A
    task given a rule and no date gets `services.recurrence.first_date`: the first date on or
    after today (the series starts at today and includes it, so a rule with no day of its own,
    "every 3 months", is due today). **fixed** counts the next one from the anchor, **from
    completion** from `user_today(user)` (the completion date in the user's zone; completing early
    moves the next one earlier).
  - **Completion** (`complete_task` -> `recurrence.on_completed(task)`, inside its transaction,
    after `completed_at` is set and *before* the open subtasks are completed, so they can be
    copied). **An occurrence spawns its successor at most once.** The `Recurrence` row is
    `select_for_update()`d and the next occurrence is created only while the task's own
    `recurrence_anchor` (the anchor it was scheduled for: set when it is created as an occurrence,
    to its due date, and again when a rule change re-anchors it) equals the recurrence's
    `anchor_date`. Creating the successor moves `anchor_date` on, so completing the same
    occurrence again after an uncomplete (in either mode), completing an older open occurrence while
    a newer one exists, and two tabs completing at once all create and charge nothing. It ends
    the rule (`ended_at`, no task) when `next_date` is `None` or `occurrences_created >= COUNT`;
    otherwise it creates the next occurrence with `create_task(..., source='recurrence',
    allow_unpaid=True)` (title, description, priority, labels, `due_time`, the `recurrence`,
    `due_date` = the next date) and each **open** subtask the same way (title, description,
    priority, labels, no date; a manual order is kept), then `anchor_date = next`,
    `occurrences_created += 1`. Every row counts toward the month and is charged (or created
    owed, see "Numbering and billing": completing always succeeds). A refusal creating the next
    one (a `ValidationError`, usually the open-task cap) is rolled back to a savepoint and retried
    **once without the copied subtasks**; the user is told in-app either way, with one notice per
    recurrence (`recurrence.failure_key`: `todo_recurrence_failed:<recurrence id>`, replacing the
    last, and cleared by the next clean creation; url: the completed task's page; written in its own
    savepoint and never raising): "Couldn't create the next "<title>"" when even that fails, in which
    case the recurrence and its anchor are unchanged and the completion stands -- uncompleting and
    completing the task once there is room tries again, since the anchors still match --, or "The
    next "<title>" has no subtasks" when only the subtasks were left out. `copy_extras(from_task, to_task)` carries the task's reminders to the
    next occurrence (see "Reminders").
  - **Changing the rule** (`recurrence.change`, an edit of a running one) sets the anchor (and
    `anchor_day`) to the task's date, makes that task the one whose completion spawns the next
    (`Task.recurrence_anchor`; older open occurrences no longer do) and **resets
    `occurrences_created` to 1**: the edited task is the first occurrence of the changed series,
    the same as a new `Recurrence` (a rule given to a task with none, or after stopping) starting at
    1, so a `COUNT` means the same whether it was set at creation or by an edit. The same rule and mode change nothing.
    `update_task` judges the rule change (open task, not a subtask, not becoming one) against the
    task row it locks and re-reads, like its other checks.
  - **Uncompleting** an occurrence that already spawned the next leaves the next one (no refund, no
    deletion; the task page says so), and completing the old one again creates nothing more (see
    above). **Trashing** an occurrence does not end the rule: the confirmation of the trash button of
    a repeating task that is **the only open occurrence** of its running rule (`Task.
    offers_stop_repeating`, from the `open_occurrences` annotation `dates.with_open_occurrences`
    that `decorate` adds, so a list doesn't query per row) -- the shared
    `confirmModal`, which learnt an optional checkbox from `data-checkbox-name` /
    `data-checkbox-label` -- offers "Also stop repeating", posted as `stop_recurrence=1`. **Stop
    repeating** (`recurrence.stop(task)`, `POST /todo/<n>/recurrence/stop/`, `TODO_EDIT_USER`) sets
    `ended_at` and keeps the task; an empty `rrule` in the details form does the same.
    `Task.active_recurrence` is the rule while `ended_at` is null, which every chip and button reads.
  - **Web.** The task form (quick add and the task page's details) has a "Repeat" button opening a
    popover (`repeatControl`, an Alpine component in the classic script `recurrence.js`, which
    also parses an existing rule back into the controls and keeps one the controls cannot express
    until they are used) that builds `rrule` and `recurrence_mode` into two hidden inputs; the form
    only reads them when the request has the keys (a request without them leaves the rule alone,
    since an empty `rrule` means "does not repeat"). Month offers the same day of the month, a day,
    the last day, or the nth weekday; year a month and day or the same date. Rows and the task
    page show `{% repeat_chip task %}` (`fas fa-repeat`, the sentence, the mode: always on the page,
    in a row only for "from completion", the mode name as the tooltip); Closed lists each
    occurrence as its own row. The 422 for a bad rule is `Repeat: Unsupported repeat rule.`.
  - **Admin**: read-only `RecurrenceAdmin`; `TaskAdmin` lists `recurrence`. Tests:
    `apps/todo/tests/test_recurrence.py`; the AI plan has TODO-19 (fixed) and TODO-20 (from
    completion).
- **Tests**: `apps/todo/tests/` (`test_numbering_and_billing.py`: numbering, the lock, the allowance
  and price, the month in the user's zone, unpaid tasks and settling through the `credits_added`
  signal; `test_tasks_service.py`; `test_labels_and_references.py`; `test_views.py`;
  `test_wiring_and_ui.py`; `test_comments.py` and `test_references.py`, see "Comments and
  references") and the AI plan `tests_e2e/ai/todo.md`. A test that needs a fixed day
  uses the `wednesday`/`freeze_now` fixtures (`timezone.now` is replaced), billing tests the
  `config` fixture (2 free tasks, price 5).

#### States and resolutions

Issue #272 (part 1 of 4 of #271; spec `docs/todo-task-states.md`; migration `0011_task_states`).
The fourth, muted *Blocked* state is #273 ("Blockers" below), the activity log is #274 ("Activity
log" below); the API/CLI change (#275) is described under "API and CLI".

- **Model.** `Task.state` (`TaskState`: `todo`, `in_progress`, `blocked` (#273), `on_hold`; default `todo`, `db_default`
  too: the #102 lesson, the old container keeps inserting while `0011` runs) is what an *open* task is
  doing. `Task.resolution` (`Resolution`: `done`, `wont_do`; `''` while open, `db_default` too) is how a
  *closed* one was closed. **`completed_at` keeps meaning "closed at" for both**, so the API and every
  reader of it keep working, and `Task.is_open` / `is_completed` are unchanged. There is deliberately
  **no database constraint** tying `resolution` to `completed_at`: a container serving during a deploy
  writes `completed_at` alone, so a closed task with no resolution **reads as Done** (`is_wont_do` is
  the only test, `dates.closed_set(user, 'done')` excludes `wont_do` rather than matching `done`).
  `0011` marks every already completed task Done (`mark_completed_as_done`, reversible as a no-op; the
  rows' state is To do through the column default). `models.MUTED_STATES` (`{on_hold, blocked}`) is the one place
  that says which states are muted (`SELECTABLE_STATES`, without `blocked`, are the ones a person can
  choose). `Task.is_muted`, `Task.state_group`
  (`in_progress`, `todo`, `muted`: how Today and Upcoming group a day, and what a drag stays inside) and
  `Task.is_overdue` (false for a muted task) read it. `TodoAccount.muted_overdue` (`MutedOverdue`:
  `dimmed` default, `hidden`, `section`; `db_default` too) is the To-do setting below.
- **Services** (`services/tasks.py`). `close_task(task, resolution=DONE, *, subtasks='done', note='')`
  closes in one transaction: a conditional `UPDATE` on `completed_at IS NULL` writes `completed_at`,
  `resolution` and resets `state` to To do (a closed task has no state; reopening sets To do too), then
  `recurrence.on_completed` -- **whatever the resolution**: Won't do means "skip this one", so the next
  occurrence is created and billed exactly as on Done and starts To do (a changed resolution later
  never triggers it) -- then the open, non-trashed subtasks per `subtasks` (`done`, `wont_do`, or
  `leave`; `SUBTASK_ACTIONS`; nothing said is `done`, which is what the circle, the push notification's
  Complete button and `POST /api/todo/tasks/{n}/close` do, so where nobody can be asked Done closes
  them as Done) and, for a non-empty `note`, `comments.add_comment` (its rules; the length is checked
  up front by `clean_note`, so a refusal writes nothing). A task already closed (another tab won the
  conditional `UPDATE`) is left as it is, **but a typed note is still added as a comment** and the
  returned task carries a transient `already_closed` flag, which the view turns into the flash "This
  task was already closed."; a task trashed meanwhile is refused as before. `complete_task(task, *, subtasks='done')` is
  `close_task(task, DONE, ...)`. `set_resolution(task, resolution)` changes how a *closed* task was closed
  ("Only a closed task has a resolution to change." for an open one; the conditional `UPDATE` also requires the task out of the Trash, else "Restore the
  task before changing it."): no occurrence, no subtasks touched, `completed_at` kept. `uncomplete_task` clears the resolution and sets Blocked when one of the task's blockers is
  still open, else To do (#273). `set_state(task, state)`
  is for an open, non-trashed task (a closed one: "Reopen the task before changing its state."; an
  unknown state, **Blocked included**, which only blockers set: "Choose To do, In progress or On hold."), under the row lock, a no-op for the same state;
  parent and subtask states are independent (nothing propagates). A task due today that changes state
  goes to the end of Today's manual order (`dates.next_today_position`; `services.task_state.write_state` is the one state write, shared with the blockers). `create_task(state=...)` (To do by
  default, whatever the source; the quick-add box's State select posts it, `TaskForm.requested_state()`,
  which `changes()` leaves out because `update_task` doesn't take it).
- **Muted tasks.** A muted task is dimmed (grey title, not struck), never shown overdue (no red badge,
  `due_badge` reads `is_overdue`) and never moved by "Reschedule overdue to today"
  (`dates.overdue_set` leaves them out; `dates.muted_overdue_set` is the other half). **Where a muted
  *overdue* task shows on Today is `TodoAccount.muted_overdue`** (settings page, "On hold and blocked tasks on Today";
  `set_muted_overdue`): `dimmed` (the bottom of Overdue, after the movable ones, which the reschedule
  button and its question count alone), `hidden` (not on Today), `section` (an "On hold & blocked
  section": a collapsed `<details>` "On hold & blocked (N)" at the bottom of Today). A muted task due
  *today* stays in Today's list in its group whatever the setting. `dates.today_count(user, account)`
  (the number beside Today; replaces `today_set(...).count()` in the views) leaves muted overdue tasks
  out unless they are shown dimmed. The search "overdue" date range leaves them out too.
  **The API reads and writes it:** `GET /api/todo/settings` returns `muted_overdue` (`"dimmed" | "hidden" |
  "section"`) and `PATCH` accepts it, through the same `set_muted_overdue` (`clean_muted_overdue` first,
  so an unknown value, `null` included, is a 400 `muted_overdue: Choose Today (dimmed), ...` before
  `TODO_EDIT_USER` is spent); `inv todo settings local --muted-overdue dimmed|hidden|section`.
- **Closing marks the task's notices seen.** `close_task` (so the circle, Won't do, the push Complete
  button and the API, whatever the resolution) calls `notifications.mark_opened_for_urls` for the
  notifications of source `todo` that point at the task's page, and at those of the open subtasks it
  closes with it: they get `opened_at` and `read_at` (so they leave the bell and the dropdown, stay on the
  notifications page, and an earlier `opened_at` is kept). It runs before the next occurrence is made, so
  "Couldn't create the next ..." (which points at the closed task) stays new. Own savepoint, logged and
  never raised. Tests: `apps/todo/tests/test_close_marks_notices.py`.
- **Held reminders** (`services/reminders.py`; see its module docstring). `deliver_due` skips a muted
  task's reminders (they stay unsent, due) and `sweep_stale` does not sweep them while the task is open
  and muted. Leaving a muted state (`set_state`, or an automatic unblock: `task_state.write_state`, in its transaction) calls `reminders.release_held(task)`:
  **one** reminder for the task, on the union of the channels the held (unsent, already due) reminders
  used (`in_app`, `email` or `both`; in-app brings its push), delivered through `_deliver` with a channel
  override as a delivery of the earliest held one (email dedupes on a fresh `fire_token`), and **every**
  held reminder marked sent -- the one delivered (the earliest) as a normal "Sent", the others
  `skipped` ("Skipped" on the task page: folded into it); reminders still ahead stay armed. A delivery that raises is
  rolled back in its own savepoint and logged: the state change stands and the reminders stay unsent for
  the job. A task that is *closed* (closing resets the state) or *trashed* while muted follows the
  ordinary rules (the job skips it, the sweep ends the old reminders). Nothing is released by closing.
- **Sorting.** `dates.order_grouped(queryset, today, manual=False)` is the order of Today and Upcoming:
  due date, then within a day **In progress, To do, muted** (`dates.state_rank`), then the usual order
  (time, priority, oldest); with `manual` the ones due today follow `today_position` *inside* their group
  (the group comes first, so a position only ever competes with its own group). The Today page renders one
  sortable list whose rows carry `data-group`; core's `initSortableList` gained a `canMove(item, other)`
  option (SortableJS `onMove` and the arrow keys, announcing "already first/last in its group") that
  `tasks.js` sets for `data-scope="today"`, so a drag never moves a row into another group; changing a
  state re-renders the whole list (`HX-Retarget: #task-list`) so the row lands in its group. A Blocked row is in the muted group. `order_today`
  and `order_tasks` are untouched (the API uses them); All, filters and search are unchanged.
- **Web.** `partials/state_menu.html` is the state chip (`{% state_pill task %}`: To do / In progress /
  Blocked / On hold, with `todo_ui._STATE_STYLE`; the menu lists only the three a person can choose) and its Alpine menu (`role="menu"`, `menuitemradio`), on every
  open row and on the task page; it posts `todo:set-state` (`POST /todo/<n>/state/`, `StateForm`, a
  `ctx=row` answer is the row, or the whole list on Today and Upcoming; `ctx=page` the panel; 422 for an
  unknown state or a closed task; `TODO_EDIT_USER` charged after validation; 404 for another user's task). The task page's muted note
  ("This task is on hold: ... its reminders wait."; for Blocked, "This task is blocked: ...") adds "Set it to To do or In progress to get one
  reminder for what you missed." only when the task has a held reminder (`reminders.has_held`, one
  query in `panel_context`, never per list row). **Keyboard**: the menu follows the `menu` pattern
  (opening focuses the checked item; Up/Down move, wrapping, Home/End jump, Escape closes and returns
  focus to the chip, Tab closes), in the template's Alpine, no new script.
  **Closing.** `POST /todo/<n>/complete/` takes an optional `subtasks`; `POST /todo/<n>/wont-do/`
  ("Close as won't do", **the task page only**: no row button, no push button) takes `note` and
  `subtasks`; `POST /todo/<n>/resolution/` (`resolution=done|wont_do`) is "Mark as done" / "Mark as won't
  do" on a closed task's page; `uncomplete` is "Reopen". All share `CloseForm` / `ResolutionForm` and
  `views.tasks._close`, charge `TODO_EDIT_USER`, and remove the closed subtasks' rows out of band.
  **A Won't do note also spends `TODO_COMMENT_USER`** (it becomes a comment): `_act(also_limit=...)`
  peeks both rules first (over either: the usual 429, nothing spent), then charges both; a close with
  no note spends the edit budget only.
  **The close dialog** (`partials/close_dialog.html`, `static/todo/js/close_dialog.js`, one per page in the
  layout; opened by `todoOpenCloseDialog(button)` reading `data-url`, `data-mode`, `data-ctx`, `data-title`,
  `data-count`) replaced the `confirmModal` question for a parent with open subtasks (the row circle and
  the page's Complete button): "close them as Done / as Won't do / leave them open"; Won't do adds the
  optional note (becomes a comment) and the same question. It is a plain POST that redirects back (like
  the confirmation modal). A **Won't do** row has a crossed circle (`fa-circle-xmark`, `.is-wont-do` in
  `site.css`; clicking it reopens, like the tick), a struck title and a "Won't do" pill
  (`{% resolution_pill task %}`; on the Closed page both resolutions have one). The task page says
  "Done <time>" or "Won't do <time>".
- **The Closed page.** The Completed page became **Closed** (nav label, heading, title; view key
  `closed`, `todo:closed` at `/todo/closed/`, template `closed.html`): both resolutions, a pill-tab
  filter All / Done / Won't do (`?resolution=`, kept by the pager and the pushed URL). `/todo/completed/`
  (`todo:completed`) stays as a login-required redirect (the query string is kept); `view=completed`
  (the list partial, a row action posted by a page loaded before the deploy) is aliased to `closed`
  (`views.lists.VIEW_ALIASES`).
- **Search and saved filters.** `FilterParams` gained `states` (a subset of the open states; an open task
  in any of them matches; closed tasks are not narrowed by it) and `resolution` (`done` / `wont_do`, read
  as empty unless `include_completed`: which closed tasks "Include closed" lists; a closed task with no
  resolution counts as Done). **The `include_completed` key and query parameter of the website are
  unchanged** (the API calls it `include_closed`, below); the label says "Include closed", and the
  resolution `<select>` ("Closed as") shows while it is ticked. `has_criteria` counts states, not the resolution alone. `to_dict()` writes `states` and
  `resolution` **only when set**, so a filter saved before them reads back identically and the stored
  form of everything else did not change; `describe_params` says `state in progress, on hold` and
  `including closed` / `including won't do`. The JWT API shows and takes them (#275): see "API and CLI"
  > "Saved filters".
- **The API** (#272 kept it unchanged on purpose; #275 changes it): the fields `state`, `resolution` and
  `closed_at`, `close` / `reopen` / `resolution` / `state` and the list filters are described under "API
  and CLI". A muted (On hold, Blocked) task is **not overdue** for the API: `date_range=overdue` leaves
  it out and `POST /tasks/reschedule-overdue` neither moves nor counts it, while `view=today` still lists
  it (`today_set` / `order_today`).
- **Admin.** `TaskAdmin` lists and filters `state` and `resolution`; the "completed" filter is titled
  "closed".
- **Tests.** `apps/todo/tests/test_states.py` (model and migration function, every service rule, held
  reminders per channel, the three Today settings, grouping and manual order, the endpoints, the dialog's
  POSTs, the Closed page, the settings page, filters, the API's states and saved filters); the AI plan has TODO-42 to
  TODO-48. Existing tests changed legitimately: the Completed page is `todo:closed`, the task page says
  "Done"/"Reopen" instead of "Completed"/"Uncomplete", a parent's row opens the close dialog
  (`data-count`) instead of the confirm modal text, and the summary of `include_completed` is "including
  closed".

#### Blockers

Issue #273 (part 2 of 4 of #271; spec `docs/todo-task-states.md` section 4; migration
`0012_task_blockers`: the `TaskBlocker` table, the `blocked` choice of `Task.state` and the wording of
`MutedOverdue.section`). The activity log is #274 and the API/CLI change #275 ("API and CLI"): the
rules below apply to everything that closes, trashes or reopens a task, the JWT API included: a task
closed or trashed by an API call frees what it blocked, and reopening one through it gives Blocked when
a blocker is open.

- **Model** (`models/blocker.py`). `TaskBlocker` (UUID, `blocker` and `blocked` FKs to `Task`, both
  `CASCADE`, so deleting a task for good, or its user, removes its links; `blocks_links` /
  `blocked_by_links` on `Task`; `created_at`): one row says `blocker` blocks `blocked`. A unique
  constraint on the pair and a check constraint that the two differ. The owner is implied by the tasks;
  `services.blockers` is the only writer and refuses a pair of two users. `MAX_BLOCKERS_PER_TASK` (20, in
  `limits.py`) per blocked task. **Links are kept** when either task closes or goes to the Trash.
- **The Blocked state.** `TaskState.BLOCKED` is in `MUTED_STATES` (dimmed, never overdue, never moved by
  "Reschedule overdue", reminders held, grouped with On hold on Today, the Today setting applies) but not
  in `SELECTABLE_STATES`: **nobody chooses it** (`set_state`, `create_task(state=)`, `StateForm`, the
  quick-add select and the state menu refuse or omit it: "Choose To do, In progress or On hold."). A
  Blocked task's menu offers the three others and picking one keeps the links; adding another open
  blocker makes it Blocked again.
- **What sets it** (`services/blockers.py`; module docstring is the long version). `add_blocker(task,
  blocker)` (the user's account row locked first, then both tasks, so links added at once take turns and
  **no cycle of any length** can be committed, three in a ring included): both the user's
  own and out of the Trash, not the same task (`'A task cannot block itself.'`), at most 20 (`'A task can
  have at most 20 blockers.'`), no cycle (`'#1200 is already blocked by #1234, directly or through other
  tasks.'`: a walk of the "blocked by" links, a query per level, over closed and trashed tasks too since
  the links are kept), an existing link is a no-op (`False`). **An open blocker (open and not in the Trash)
  sets an open task Blocked, from any open state**; a closed blocker, or a closed task, only links.
  `check_add` is the same checks without writes or locks (the view uses it so a refusal spends no budget).
  `remove_blocker(task, blocker)`: a Blocked task left with no open blocker goes to To do, **without** a
  notice (the user did it); an On hold task keeps its state. `create_task(blocked_by=[numbers])` (the
  quick-add box; `check_new_task` too) links the new task and sets it Blocked when one is open, **over** the
  state asked for; the numbers are the user's own, not in the Trash, at most 20 (`blocked_by` errors:
  "There is no task #N." for a foreign or unknown number, so a number can't be probed; "#N is in the trash.
  Restore it first."). `parse_numbers` reads `1200, 1201` / `#1200 #1201`. The next occurrence of a
  repeating task is created through `create_task` with none (**no links are copied**) and starts To do.
- **Reopening** (`uncomplete_task`): Blocked when any blocker is open and not trashed, else To do (a
  trashed blocker does not count). **Restoring from the Trash keeps the state** (a task restored Blocked
  stays Blocked; an unblock that happened while it was trashed corrected its state silently, below).
- **Auto-unblock** (`blockers.ended(ids)` -> `released(dependents)`, called in the transaction of
  `close_task` (the task *and* the open subtasks closed with it), `trash_task` (the task and its
  subtasks), and `_delete_with_attachments` (an open task deleted for good; one already trashed was handled
  when it was trashed and sends nothing twice): `blockers.open_ids` reads which of them were open
  blockers *before* the write, so only a blocker that stops being open triggers it). `released` locks
  the dependents (pk order, so two blockers closing at once: the last to commit sees all), skips the closed
  ones -- which of them still have an open blocker is **one query over all the locked rows**, however many
  tasks the blocker blocks (there is no cap on the Blocks side; what is left per dependent is the state
  write, the held reminders and the notice, a test pins that the blocker reads don't grow) --, and for each with **no open, non-trashed blocker left**: a task in the **Blocked state goes to To
  do** (`write_state`, which releases the held reminders as leaving On hold does), and **every such task
  that is open and not in the Trash, whatever its state, gets one in-app notice** (a task the user put In
  progress or On hold by hand keeps its state, still told). A **trashed** dependent only has its state
  corrected, silently and without delivering reminders. Every close path therefore works: the web, the
  phone's Complete button (`reminders.answer_push`), `POST /api/todo/tasks/{n}/close`, a repeating
  task, a parent closing its subtasks.
- **A blocker coming back** (`blockers.reopened(ids)`: `uncomplete_task`, and `restore_task` for the
  restored tasks that are open -- the task and the subtasks restored with it): the **open** tasks it blocks
  get a notice and **keep their state** (a reopened blocker does not block them again).
- **Notifications** (in-app only, `notifications.notify`, source `todo`, url the task's page, each in its own
  savepoint, logged and never raised so a notice can't undo the close): `todo_unblocked:<task id>` --
  "#1234 Pay rent is no longer blocked" (the title cut to 60 characters in the notice's title), body
  "Everything that was blocking it is closed." -- and `todo_blocker_reopened:<task id>` -- "#1200 was
  reopened and blocks #1234", body naming both and saying the blocked task keeps its state. Each is written
  as `delete_for_key` then `notify`, so there is one per task, the latest.
- **Closing with open blockers** asks on the web, either resolution: `CloseForm.confirm_blockers`,
  `views.tasks._close` refuses without it (a 422 / flash: "This task is still blocked by #1200 Title.
  Confirm to close it anyway."; **from a page that was out of date** the refusal also sends the row, or the
  task page's Complete buttons, out of band, so the next click opens the dialog that names the blockers) and
  **when the close also closes the open subtasks** (Done or Won't do, not "leave them open") the confirmation
  covers the subtasks that have open blockers of their own, named in the same refusal ("#1205 Sub is still
  blocked by #1100 Title."; `blockers.subtasks_with_open_blockers`: a blocker that closes in the same cascade,
  the parent or a sibling, is not "still" open and is not named). The **close dialog** (`close_dialog.html`, `close_dialog.js`) lists them
  (`data-blockers` is the count, set from the row's prefetched open blockers, `data-blockers-url`
  `GET /todo/<n>/blockers/open/` -> `{"blockers": [{number, title}], "subtasks": [{number, title,
  blockers: [...]}]}`, `no-store`, 404 for another user's task, fetched when it opens and rendered with
  `x-text`; the subtasks are listed while the radio is not "leave them open") and posts
  `confirm_blockers=1`. The links are kept.
  A row's circle and the page's Complete button open it for a task with open blockers (as for open
  subtasks). **Push Complete and the API close without asking.**
- **Task page** (`partials/blockers.html`, in the panel after Subtasks): **Blocked by** lists every blocker
  (closed and trashed ones too, a `Done` / `Won't do` / `In the trash` marker from `{% blocker_marker %}`,
  struck through) with a Remove button each and the add box; **Blocks** is the read-only list of the tasks it
  blocks, each linking to its page. The add box is a text input with a `<datalist>` fed by
  `GET /todo/<n>/blockers/suggest/?blocker=` (**`TODO_BLOCKER_SUGGEST_USER`, 120 per minute per user**, a loose
  bound on a script: over it the box offers nothing, never an error; htmx, `blocker_options.html`: the user's open tasks, not the
  task, not one it already has, **not one that would be refused as a cycle** (every task reachable from it
  through "Blocks", `blockers.dependents_closure`), by number or title words, at most 10, the value `#1200`, the label the
  title). It takes a number (`1200`, `#1200`, `#1200 anything`) or words from a title: the one open task
  whose title is exactly these words, or that contains them and no other does, else "Choose a task from the
  suggestions, or type its number." (`blockers.find_blocker`). `POST /todo/<n>/blockers/` and
  `POST /todo/<n>/blockers/<number>/remove/` (`views/blockers.py`, 422 into `#blocker-msg`, **`TODO_EDIT_USER`
  charged after the checks pass**, 404 for another user's or a trashed task; the answer is the re-rendered
  panel). A trashed task's lists are read-only. `views.tasks.task_page` puts the decorated task back in the
  context after the attachments' context (which has its own `task`).
- **Quick add** has a "Blocked by" text box next to State (`TaskForm.blocked_by`, `requested_blockers()`,
  only without a `part`; a refusal is a 422 in `#quick-add-msg` and creates nothing).
- **Rows.** `views.lists.decorate` prefetches the open blockers (`open_blocker_links`, a `Prefetch` with
  `to_attr`, one more query for the whole list, never one per row; a test pins it on All, Today and the
  task page): `Task.open_blockers` reads them. The Blocked chip's tooltip names them (`Blocked by #1200 Pay
  rent, #1201 ...`, five then "and N more", `todo_ui.blockers_text`). The Today setting's section is titled
  "On hold & blocked (N)" and its option "On hold & blocked section".
- **Search and filters.** Blocked is a state in the search's multi-select (`FilterParams.states` accepts it;
  `describe_params`: `state blocked, on hold`); the "overdue" range leaves a Blocked task out. The API's
  saved filters carry `states` too ("API and CLI" > "Saved filters").
- **Admin.** Read-only `TaskBlockerAdmin` (blocker, blocked, user; search by title and number) and two
  read-only inlines on `TaskAdmin` ("Blocked by", "Blocks").
- **Layout note.** `services/task_state.py` holds `lock_tasks` and `write_state`, shared by `tasks` and
  `blockers` (`tasks` closes tasks and calls `blockers`; `blockers` changes states). `next_position` and
  `next_today_position` moved to `dates.py` (re-imported by `tasks`).
- **Lock order** (`services.blockers`' module docstring, the way Receipts' vendor lock order is written).
  Every write that touches the blocker graph, or locks more than one task, runs in a transaction whose
  **first** lock is the user's `TodoAccount` row (`accounts.lock_account`; `allocate_number` takes the same
  row, a repeat by the same transaction doesn't block): `close_task`, `trash_task`, `restore_task`,
  `uncomplete_task`, `_delete_with_attachments` (delete forever, the Trash purge), `add_blocker`,
  `remove_blocker`, `create_task` (through `allocate_number`), `set_state`, `set_resolution`, `update_task`
  (moving a task under a parent locks two), `toggle_checklist`, `reorder`, `reschedule_overdue` and the
  unpaid-task settling. After the account: **the task acted on (the closing one), then its subtasks, then
  its dependents** (`released`, pk order within the call). So one user's graph writes take turns, which is
  what closes the four deadlocks of the review of #278 (a duplicate add or a refused cycle racing the close
  of the blocker, a parent and a subtask that blocks it closed at once, two blockers with a common dependent)
  and makes the no-cycle rule hold however many links are added at once. A new task's blockers are locked
  after the account (`link_new_task`; the task is invisible to others, so it can't deadlock) and read
  after, so a blocker that closed meanwhile is seen; `uncomplete_task` locks the task's row before reading
  its blockers. The cost is that one user's own writes queue behind each other. SQLite has no row locks, so
  `test_blocker_locking.py::TestLockOrder` records the order `select_for_update` is asked for (Receipts'
  `TestLockOrder` style) and the two read-after-lock races are simulated by closing the blocker from the
  lock's hook.
- **Tests.** `apps/todo/tests/test_blockers.py` (links, caps, cycles, every close path, notices, reopen and
  restore, the dialog's POSTs and JSON, the page, quick add, rows and their query count, search, admin, the
  the API's blocker fields), `test_blocker_locking.py` (the lock order, the races it closes, the stale-page refusal,
  closing blocked subtasks, many dependents, the suggestions and their rate limit), the Playwright `tests_e2e/test_todo_blockers.py`; the AI plan has TODO-49 to TODO-55,
  `notifications.md` NOTIF-25 and NOTIF-26 and `admin.md` ADM-56.

#### Activity log

Issue #274 (part 3 of 4 of #271; spec `docs/todo-task-states.md` section 6; migration
`0013_task_events`). Every change to a task is recorded and can be read on its page, on request.

- **Model** (`models/event.py`). `TaskEvent`: UUID `id`, `task` (`CASCADE`, `related_name='events'`),
  `user` (the owner, `CASCADE`), `kind` (`EventKind`), `data` (JSON snapshot), `automatic`, `channel`
  (`EventChannel`: `web`, `api`, `email`, `push`, `system`), `created_at`; ordered newest first
  (`-created_at, -id`, a total order, which the paging relies on), index `(task, created_at)`. **Both
  foreign keys are declared `db_constraint=False`** (and `task` `db_index=False`, the composite index
  covers it): see "Recording". `data`
  holds the values themselves (old and new titles, task numbers and titles, label names, file names), so
  an entry still reads right after the task, label or file it mentions is gone. `db_default`s on
  `data`, `automatic` and `channel`.
- **Retention: as long as the task.** The rows cascade with the task (delete forever, the daily
  `todo.purge_trash`, a deleted account), so there is no purge job. `delete_forever` counts the *task*
  rows it removed (`delete()[1]['todo.Task']`), since the total now includes the log. **Not searchable**
  (no search column); revisions of comments and reminders have their own histories and are not logged here.
- **Recording** (`services/events.py`, the module docstring lists every kind and its `data`). By the
  **services**, never the views, so the web, the API, the phone's buttons, the email intake and jobs
  all record. `record(task, kind, data, automatic=)` / `record_many(entries)` is **one insert inside the
  transaction of the change** (so it commits or rolls back with it) in **its own savepoint**, and a
  failure is **logged, never raised**: a history line can't refuse the user's edit. **It asks for no
  row lock of its own** (no `select_for_update`) **and takes none through its foreign keys**: an insert
  into a table with a foreign key takes `FOR KEY SHARE` on the referenced row on PostgreSQL, which
  conflicts with the `FOR UPDATE` the services hold on tasks (and on the parent's, the old parent's and
  the user's rows, which a transaction does not otherwise lock) and could close a deadlock cycle, so
  `TaskEvent.task` and `.user` have no database constraint (Django's collector still cascades, tests
  cover delete forever, the purge and a deleted user). The order stays `lock_account` first, then the
  tasks, exactly as "Blockers" > "Locking" says; tests spy on `select_for_update` and assert the two
  foreign keys have `db_constraint` False, so neither can regress silently (SQLite has no row locks). Only **real changes** are recorded (callers
  compare the locked row with the new values; an empty `PATCH`, the same title, a no-op state, closing a
  closed task record nothing). **One entry per logical field**: an `update_task` that changes the title,
  priority and description writes three; a due date and its time are one `due` entry; the labels are one
  entry listing `added` and `removed` names; entries of one call are written in one bulk insert with
  times a microsecond apart so "newest first" keeps their order.
- **What is recorded.** `created` (source, parent, the occurrence it follows, the repeat rule; automatic
  for a next occurrence and for a task made from an email), `state`, `closed` (resolution; the parent's
  entry carries how many open subtasks the same close closed), `reopened`, `resolution`, `title`,
  `priority`, `due` (set, changed, cleared; also **postpone** and "Reschedule overdue to today", one entry
  per task), `labels`, `repeat` (set, changed, mode changed, stopped; an automatic one when the rule runs
  out), `description` ("Description edited", no text stored), `checklist` (**a ticked or unticked box is
  its own entry, "Checklist item ticked: <text>"**, not a description edit: `toggle_checklist` passes
  `update_task(checklist=(checked, text))`, the text read by `apps.core.markdown.checklist_item_text`
  through the same checklist machinery as the toggle: plain text, right for quoted and nested items and
  any line ending), blockers (`blocker_added` / `blocker_removed` by the user and,
  as **separate automatic** entries, `blocked` when it turned the task Blocked and `unblocked` naming the
  blockers that were closed, trashed, deleted or removed: `blockers.causes_of` reads them before the links
  go), subtasks on the parent's log (`subtask_added`, `subtask_removed`, `subtask_closed` with the
  resolution. **Not symmetric, by decision:** the parent's log records a subtask being added, moved in or
  out and closed, but not one reopened, trashed on its own, restored or deleted, so it can end on
  "closed" for a subtask that is open again or gone; a move under or out of a parent is also `moved` on the task itself; the copies a repeating
  task makes of its subtasks don't flood the new parent) , `attachment_added` / `attachment_removed` (by
  file name; a comment's file is logged when it is attached to a comment, not when the draft uploads, and a
  discarded draft never), `trashed` / `restored`. **Cascades are automatic**: a parent closed with its
  subtasks, trashed or restored gives each subtask its own entry, `automatic`, naming the parent. **Not
  logged:** reminders, comments, reordering, a label renamed or deleted, saved filters, settings.
- **Automatic** means nobody asked for it in that moment: unblocking, the next occurrence, a task made from
  an email (and its files), a rule that ended, what a parent's close/trash does to its subtasks. The phone's
  Complete button is the user's own action, so it is **not**.
- **Channel** is not passed down the services: a context variable in `core`
  (`apps.core.request_channel`: `current_channel()`, the `channel(name)` context manager, plain strings
  `web`/`api`/`email`/`push`/`system`, default `system`: jobs, the shell; `events.channel` re-exports it)
  holds it. `apps.core.request_channel.RequestChannelMiddleware` (in `MIDDLEWARE`, sync and async) sets
  `api` for `/api/` and `web` for every other request and resets it after the response, also when the
  view raises (a `StreamingHttpResponse` body is consumed after the reset, so changes made while
  streaming would log as `system`; nothing does); the push answer handler
  (`reminders.answer_push`, for Complete) wraps its work in `push`, and `inbound.ingest` in `email`. A new
  entry point that is not a request wraps its work in `with events.channel(...)`.
- **Sentences** (`services/event_text.py`, `describe(event)`): from `kind` and `data` only, **no query**,
  so a page of entries costs none beyond the page's own. Dates and times inside them are written in the
  viewer's formats (`apps.core.datetime_format`, the active ones: `Due date changed from 11/05/2026, 3:00 PM
  to 11/07/2026, 9:00 AM`, `dd/mm/yyyy` and 24-hour for another user, the public wording outside a request)
  and a repeat rule is described when shown, not when stored. Plain text: the template escapes it, so a
  hostile task title can't inject markup.
- **The page** (`views/activity.py`, `GET /todo/<n>/activity/`, `todo:task-activity`). **Not visible by
  default and not even queried:** the task page has a small muted "History" button
  (`#task-activity-toggle`, `aria-expanded`, `aria-controls="task-activity-body"`) in `#task-activity`
  after the comments, outside `#task-panel`. `static/todo/js/activity.js` fetches the first page on the
  first press (`htmx.ajax` into `#task-activity-body`, then focus moves to the heading), later presses
  show or hide what is there ("Hide history"), and the history is fetched again while it is open when the server says the task changed: the
  views that can record an entry (`views.common.announces_change`: the panel actions, description save,
  checklist, blockers, subtask add, comment add/edit, the attachments list refresh) send `HX-Trigger:
  taskChanged` on a successful htmx answer, which `activity.js` listens for (no list of swap targets). The first page is
  the latest `PAGE_SIZE` (20) entries newest first (sentence, an "Automatic" pill, the time as
  `{% local_time %}`); "Show more" is a keyset cursor `?before=<cursor>` (the time and id of the last entry as
  base64url without padding, URL-safe as it is; so entries written meanwhile
  never repeat or skip one; a malformed cursor, the earlier `time_id` text or one without a time zone is a 404) that appends rows to `#task-activity-list` and
  replaces `#task-activity-more` out of band, and focus moves to the first new row
  (`data-activity-new`). It only reads, so a task in the Trash works too; another user's task is a 404;
  `@login_required`. **No rate-limit rule**, like the notification endpoints: session-bound and one
  indexed query per page.
- **Admin.** Read-only `TaskEventAdmin` (time, task, user, kind, the sentence, automatic, channel; filters
  kind, automatic, channel, date; search task title/number and email). `todo` is already in
  `CASCADE_WITH_USER_APP_LABELS`.
- **The JWT API exposes the log** (#275): API actions record entries with channel `api`, and
  `GET /api/todo/tasks/{number}/activity` reads them ("API and CLI" > "Activity log"). The paging helpers
  (`events.page`, `cursor_of`, `parse_cursor`) are shared with the web view.
- **Tests.** `apps/todo/tests/test_activity_log.py` (every kind from every path, no-change records
  nothing, automatic flags and channels through the web, the API, the push answer, the email intake and
  the shell, cascades, the failing insert, no lock and no foreign key constraint, the `taskChanged` header,
  checklist item texts, query counts of the write path, `apps/core/tests/test_request_channel.py`, the sentences in both date formats, the endpoint's
  paging, cursor, 404s, escaping and query counts, that the task page neither renders nor queries the
  log, the admin) and the Playwright `tests_e2e/test_todo_activity.py`; the AI plan has TODO-56 to
  TODO-58 and `admin.md` ADM-57.

#### Projects

Issue #314, **all three parts** (`models/project.py`, `services/projects.py`, `views/projects.py`,
`forms/project.py`, migrations `0017_projects` and `0018_sections`; the mock all three parts were designed from is
`docs/ui-design/mocks/todo-projects.html`). Part 2 added sections inside a project and a manual order
on the project page ("Sections and the manual order" below); part 3 put projects and sections in
the JWT API and the CLI ("The API and the CLI" below). Projects are **free** (the Costs
line says so).

- **Model.** `Project` (UUID, `user` with `related_name='todo_projects'`, `name` up to
  `PROJECT_NAME_MAX` 80, unique per user ignoring case by `todo_project_name_user`, archived ones
  included; `color` `#rrggbb`; `description` Markdown up to `PROJECT_DESCRIPTION_MAX` 10,000;
  `position`; `archived_at`; `created_at`). **Flat**: no folders, no nesting. `Task.project`
  (nullable FK, `SET_NULL`, `related_name='tasks'`): **a task is in at most one project, or in
  none**. **A subtask is always in its parent's project**: the column is kept equal on both by the
  services (`create_task` gives a subtask its parent's whatever is passed, read again under the
  parent's lock; `move_task` moves the subtasks with their parent, closed and trashed ones too;
  `update_task` gives a task moved under a parent that parent's), so every list filters on the one
  column. `TodoSettings.max_projects_per_user` (100, `db_default` too; archived ones count).
- **Services** (`services/projects.py`; refusals are `ValidationError`s keyed by field; every write
  takes `lock_account` first). `create_project`, `update_project` (`None` leaves a field; an
  archived project can still be renamed), `reorder_projects`, `list_projects(user, archived=False |
  True | None)` (each with `open_count` and `closed_count`: its tasks outside the Trash, subtasks
  included, **one query**; `Project.progress_percent`), `unfiled_count`, `overdue_count`,
  `outside_blocked_count` (open tasks outside the project that an open task inside it blocks).
  `clean_project(user, project | id | None, allow_archived=False)` is the one check a task's project
  goes through: someone else's, an unknown id and a malformed one are all `project: Unknown
  project.`; an archived one is `This project is archived. Unarchive it to add tasks to it.`
  `create_task(project=..., allow_archived_project=False)` and `check_new_task(project=...)` take
  it, and it is read again under the account lock (a project deleted or archived meanwhile is a
  refusal, never a foreign-key error); a subtask may still join a parent in an archived project
  (it is muted with it); the next occurrence of a repeating task is created in the same project
  (`recurrence._create_occurrence` passes `allow_archived_project=True`). `move_task(task, project | None)`
  (`check_move` is the same refusals with no writes, for the view to run before the rate limit): a
  task in the Trash (`Restore the task before changing it.`) and a subtask on its own (`A subtask is
  in its parent's project. Move the parent instead.`) are refused; the project it already has is a
  no-op; a closed task can move.
- **Archive** (`archive_project` / `unarchive_project`, both idempotent conditional `UPDATE`s that
  return whether they won) is reversible and deletes nothing. **While a project is archived its open
  tasks are muted as a whole, like On hold**: off Today, Upcoming and All (`dates.not_archived()`, a
  `Q`; `dates.listed_tasks(user)` is `open_tasks` without them, which `today_set`, `upcoming_set`,
  `todays_tasks`, `overdue_set`, `muted_overdue_set` and the All page are built on, so the count
  beside Today and "Reschedule overdue" leave them out too; **`open_tasks` is unchanged and still
  what the cap on open tasks counts**), never overdue (`Task.is_overdue`, `Task.in_archived_project`),
  shown dimmed (`Task.is_dimmed`), and **their reminders wait** (`reminders.deliver_due` and
  `sweep_stale` exclude `task__project__archived_at`). Unarchiving sends **one** reminder per task
  for what it held (`reminders.release_held`, through `projects._held_tasks`), except a task that is
  also On hold or Blocked, which keeps waiting for that; leaving On hold *inside* an archived project
  releases nothing (`task_state.write_state`). A task moved out of an archived project, and the
  tasks of an archived project that is deleted, get the same one reminder. Nothing else changes: a
  repeating task closed meanwhile still makes its next occurrence (in the project, so muted with
  it), and **a task outside the project that one inside it blocks stays Blocked** (the Archive
  question on the project page says how many). Closed tasks of an archived project stay on the
  Closed page.
- **Delete** (`delete_project`) removes only the project: its tasks (trashed ones too) are kept and
  are then in no project, each with an automatic log entry. There is no Trash for projects.
- **Activity log.** `EventKind.PROJECT` (`data`: `from`, `to` project names or none, `via` the
  parent a subtask moved with, `reason: 'deleted'`): "Added to the project X", "Moved from the
  project X to Y", "Removed from the project X", "... with its parent, #n Title" (automatic), "The
  project X was deleted: the task is in no project" (automatic). `created` carries `project` for a
  top-level task ("Created, in the project X"). A task that takes a project by being moved under a
  parent (`update_task`) gets an automatic `project` entry naming the parent, and the reminders an
  archived project held are released (`projects.followed_parent`). Archiving records nothing on the tasks.
- **Pages** (`views/projects.py`; another user's project is a 404). `todo:projects`
  `/todo/projects/` (`?tab=archived`): the htmx list in the Labels page's shape
  (`partials/project_list.html` into `#projects`, refusals 422 into `#project-msg`): add (name,
  colour), edit in place, drag to reorder (active tab; the sidebar's Projects block has its own drag handles, wide screens only, which post to the same `todo:project-reorder`, and `reorder_projects` makes the listed projects swap the places they hold, so the sidebar's first 20 can be reordered without disturbing the rest), a progress bar and `N open · M closed` per
  project, a "No project" line linking to the search with `projects=none`; an add or edit also
  sends the sidebar block out of band. Archive, Unarchive and Delete go through the shared
  confirmation modal (plain POSTs: `project-archive`, `project-unarchive`, `project-delete`, flash
  and redirect). `todo:project` `/todo/projects/<uuid>/`: the name, counts and overdue count, the
  progress bar, the rendered description, an Edit form (name, colour, description; `project-edit`
  with `ctx=page`, an `HX-Redirect` back), the quick-add box with the project preselected, and its
  tasks (see "Sections and the manual order"; **a plain
  page**, the sort bar and pager are links, no list partial). Rows there use `view='project'`
  (`belongs`: any non-trashed task stays, so a completed row is struck in place) and a task added
  from its quick-add box answers `HX-Redirect` to the page. An archived project's page has no quick
  add, a note and Unarchive.
- **Everywhere else.** `views.common.projects_context(user)` (one query: every project with its
  counts; a view that needs the projects itself -- the projects page, a project's page, the task
  page, the search -- calls it and passes the result in its context, and `render_page` then does
  not read them again) gives every page `todo_projects` (active), the sidebar's first `SIDEBAR_LIMIT` (20), "and
  N more" and "N archived" (`partials/sidebar_projects.html`, between the menu and Filters; counts
  are part of the render, a plain grouped count, unlike the saved filters' regex counts). A row
  shows the project as a chip (colour dot + name, a link) on every list but the project's own page
  (`decorate` and `owned_task` `select_related('project')`: no query per row) and a folder button
  for a top-level task that opens the **Move dialog** (`partials/move_dialog.html`, one per page in
  the layout, inline Alpine, opened with a `open-move-dialog` window event; a plain POST to
  `todo:move` `/todo/<n>/project/`, flash "Moved A to X." and a redirect back). The quick-add box
  has a **Project** select (`TaskForm.project`, `requested_project()`; not one of `changes()`). The
  task page shows "In X" in its top line and, for a top-level task, a Project select under Details
  that saves on change (`todo:move` with `ctx=page`, answers the panel); a subtask says "with its
  parent"; a task of an archived project gets the `#archived-note`. `todo:move` runs `check_move`
  before `TODO_EDIT_USER` is charged; every project write spends `TODO_EDIT_USER`, validated first: the lock-free
  `check_new_project`, `check_project_name`, `check_new_section` and `check_section_name` (the
  fields, a name already used, the caps, an archived project) run before the charge on the web and
  in the API, and an empty reorder list spends nothing. The task page's Project select posts the
  project the task already has when only the section changes: `todo:move` does not judge it again.
- **Search and saved filters.** `FilterParams.projects` (project ids sorted, and `none`; a task in
  any of them) and `include_archived`. **Without `include_archived` the tasks of archived projects
  are left out of every search, filter and filter count, unless `projects` names projects**
  (choosing a project lists it, archived or not; the `overdue` range still leaves an archived
  project's tasks out, as they are never overdue). Unlike labels, **an id that is no project of the
  user's is kept and matches nothing** (a filter on a deleted project lists no task instead of every
  task; its summary says `in a deleted project`); `projects` counts for `has_criteria`,
  `include_archived` alone does not. `to_dict()` writes both only when set, so stored filters are
  unchanged. `describe_params`: `in Website, no project`, `including archived projects`;
  `filters.label_names(user)` now maps project ids too (one dict for both). The search page has a
  Project checkbox group and "Include archived projects".
- **The API and the CLI** (part 3; `api/projects.py`, `schemas/project.py`, `admin/todo.py`; no
  migration; OpenAPI 2.13.0, additive; 2.13.1 is wording). Every endpoint calls `services.projects` and adds no rule.
  - *Projects.* `GET /projects?archived=false|true|all` (the projects and their sections are two
    queries whatever their number; a description that mentions tasks adds a lookup per number), `POST /projects` (201), `POST /projects/reorder`,
    `GET|PATCH|DELETE /projects/{id}` (`DELETE` keeps the tasks, 204), `POST
    /projects/{id}/archive|unarchive` (idempotent: the state it already has is answered and spends
    nothing). A project is `{id, name, color, description, description_html, position, archived_at,
    open_count, closed_count, sections: [{id, name, position}], created_at}`. *Sections:* `POST
    /projects/{id}/sections` (201), `POST .../sections/reorder`, `PATCH|DELETE
    .../sections/{section_id}`, each answering the project (the `DELETE` a 204). `POST
    /projects/{id}/tasks/reorder` `{section, ids}` is `reorder_tasks` for one list (`{count}`).
  - *Tasks.* A task's JSON has `project` (`{id, name, color, archived}` or `null`), `section`
    (`{id, name}` or `null`) and `project_position`, joined by `decorated` (no query per task; a
    100-task page stays within its pinned count). `POST /tasks` takes `project` and `section` (ids;
    checked by `check_new_task` before the budget is spent). `PATCH /tasks/{number}` takes
    `project` (`null`: out of its project) and `section` (`null`: out of its section; a section of
    the project the task ends up in): `check_move` / `clean_section` run before `TODO_EDIT_USER`,
    the values the task already has are a no-op that spends nothing (never a refusal, also for a
    subtask and for a task in an archived project, so a client may send back what it read), and
    the move, the section and the other fields are one transaction. **They are judged against the
    task as the same request leaves it** (`_plan_place`): with `parent` in the body, the parent it
    will have (`{parent: null, project: X}` moves a subtask out and files it; a new parent with
    another project is a 400 before the budget). `GET /tasks` takes `project` (comma ids and `none`; naming
    a project lists it even when archived; counts as a criterion, so it spends `TODO_SEARCH_USER`),
    `include_archived` (with `view=all`) and `sort=manual`, which needs exactly one project id and
    no `dir` (a 400 otherwise): sections in their order, the tasks with no section first, then
    `project_position`. `today` and `upcoming` **always** leave the tasks of archived projects out;
    `all` leaves them out unless `project` or `include_archived` says otherwise (`_view_queryset`); the filters themselves
    run with `include_archived`, so a filter on `view=closed`, the Trash or a parent's subtasks
    never drops them. `FilterParamsSchema` has `projects` and `include_archived`.
  - *Status codes*: 400 for a service refusal (`project: Unknown project.`, `section: Unknown
    section.`, an archived project, a subtask moved on its own; a project or section **id in a
    body** that isn't the caller's is a 400, like a foreign label), 404 for another user's project
    in the path and for a section that isn't that project's, 422 ninja's own (a malformed UUID, an
    unknown key: every body is `extra='forbid'`), 429. The activity log's `kind` enum has `project`
    and `section`.
  - *CLI* (`inv todo ...`): `projects [--archived | --all]`, `project-add <name...> [--color
    --description]`, `project-edit <project> [--name --color --description]`, `project-archive`
    (asks; `--yes`), `project-unarchive`, `project-delete` (asks), `section-add <project>
    <name...>`, `section-rename <project> <section> <name...>`, `section-delete` (asks). A project
    and a section are named by name (ignoring case) or id; an unknown one stops before anything is
    sent. `add --project X [--section Y]`, `edit --project X | --no-project | --section Y |
    --no-section` (`--section` alone means a section of the project the task is in), `list
    --project X` (repeatable, `none` allowed) `--include-archived --sort manual`; the list table has
    a Project column (`Project / Section`, `(archived)`), and `get` prints it. Tests:
    `apps/todo/tests/test_api_projects.py`, `admin/tests/test_todo.py`.
- **Admin.** Read-only `ProjectAdmin` (archived mark and filter, task count); `TaskAdmin` lists
  `project`. Deleting a user takes their projects (`todo` is in `CASCADE_WITH_USER_APP_LABELS`).
- **Sections and the manual order** (part 2).
  - *Model.* `Section` (UUID, `project` `CASCADE` with `related_name='sections'`, `name` up to
    `SECTION_NAME_MAX` 80, unique in its project ignoring case by `todo_section_name_project`,
    `position`); at most `MAX_SECTIONS_PER_PROJECT` (50, `limits.py`). `Task.section` (nullable,
    `SET_NULL`): always a section of the task's project, or none; **a subtask has its parent's**, kept
    equal like the project. `Task.project_position` (`db_default=0`) is the manual order of a
    project's page, **a fourth column** (Today, All and a parent's subtasks keep theirs), an order
    among the tasks of one section of the project (or of its tasks with no section).
  - *Services* (in `services/projects.py`). `create_section`, `rename_section`, `delete_section`
    (its tasks stay in the project with no section, at the end of that group, each with an automatic
    log entry), `reorder_sections`, `list_sections`; all three writes refuse an archived project
    (`Unarchive the project to change its sections.`). `clean_section(project, section | id | None)`:
    one of another project, an unknown or malformed id, and any section without a project are all
    `section: Unknown section.` `create_task(section=...)` (and `check_new_task`) puts a new task at
    the end of its section (`projects.next_position`); the next occurrence of a repeating task keeps
    the section and goes to its end. `set_section(task, section | None)` (`check_section` without
    writes) moves a top-level task and its subtasks (`A subtask is in its parent's section. Move the
    parent instead.`). **`move_task` to another project leaves the section** (and puts the task at the
    end of the new project's unsectioned tasks); `delete_project` clears it. `reorder_tasks(user,
    project, section | None, ids)` writes `project_position` 0, 1, 2... for the rows of **one list**
    in the order sent (ids that are not the user's non-trashed tasks of the project are ignored); a
    row listed that is in another section **joins this one**, with its subtasks, and that move is
    logged, and its subtasks take its place in the order (so they stay next to it); a subtask listed
    alone in another section is skipped (it stays with its parent). **The ids sent swap the places
    they already hold in the list** and the whole list is then numbered by place (one bulk write for
    the rows that changed), so a list that is not complete (an API client's, or the page's open rows
    while closed ones keep their places) never makes two tasks tie; a row that joins lands right
    after the listed row sent before it. **A subtask's place is its parent's** everywhere: a new
    subtask, a task moved under a parent (`update_task`, which also logs the automatic `section`
    entry), `move_task` and `set_section` all give it the parent's `project_position`, and the
    default order then keeps it after the parent. **An archived project is frozen**: adding,
    renaming, deleting and reordering its sections, reordering its tasks and changing a task's
    section (`set_section`) are all `Unarchive the project to change its sections.`; a task can
    still be moved out of it. The section is read again under
    the account lock, as it is in `create_task` (a section deleted meanwhile is "Unknown section.",
    never a foreign-key error; the next occurrence of a repeating task then goes to no section).
  - *Activity log.* `EventKind.SECTION` (`from`, `to`, `via`, `reason: 'deleted'`): "Moved to the
    section X", "Moved from the section X to Y", "Removed from the section X", "The section X was
    deleted: the task is in no section" (automatic). Reordering inside a list records nothing.
  - *The project page.* The open tasks are **grouped by section** (the ones with no section first,
    with no heading), **not paged**: up to `PROJECT_PAGE_LIMIT` (500), then a line pointing at the
    search. The sort bar is `PROJECT_SORTS`: **Manual** (the default, no direction; `order_tasks(...,
    'project_manual')`), then Due date, Priority, Newest, Title, which sort inside each section and
    show no handles. `?closed=1` adds a **Closed** block of its own below, 50 a page. In Manual on a
    project that isn't archived each list is a sortable (`data-scope="project"`, `data-project`,
    `data-section`) posting to `todo:reorder`, whose `scope=project` branch calls `reorder_tasks`;
    with sections the lists share `data-sort-group`, so a row is **dragged into another section**
    (core's `initSortableList` gained `group` and `canLeave`: the list a row lands in posts its
    order; a subtask row, `data-subtask`, can't leave its list). The arrow keys move a row inside its
    list; changing section by keyboard is the task page's select. **After a row lands in another
    list the page reloads** (`fromOtherList` in `onReorder`: its subtasks moved with it and both counts
    changed). **A list cut at the cap is not dragged** (numbering only the rows shown would let the
    hidden ones land among them). A section's header has its own
    handle (`.section-handle`, `data-handle`; `todo:section-reorder`), a collapse button (remembered
    in the browser's `localStorage`, key `todo-section-<id>`; **its Alpine state is `expanded`, never
    `open`**, which would shadow the confirmation modal's and stop it opening from inside a section), the count of its open tasks, rename in place and delete (the
    confirmation modal), and each section ends with a one-line "Add a task to <name>" form. **Add
    section** is below the last one. `section-add`, `section-edit`, `section-delete`,
    `section-reorder` under `/todo/projects/<id>/sections/`: `HX-Redirect` back with a flash, 422
    into `#todo-msg`, 404 for another user's project or a section of another project; all spend
    `TODO_EDIT_USER`, validated first.
  - *The task page.* A **Section** select next to Project when the project has sections (posted with
    `project` to `todo:move`, which applies the section only when the request has the key **and the
    project stays the same** (the two selects are one form, so a new project arrives with the old
    project's section), in one transaction with the move); the top line reads "In X / Design". The Move dialog on rows chooses
    a project only.
  - *Not in part 2:* a section filter in search, a board view.
- **`#project` and `@label` in a new task's title** (`services/title_tags.py`, its docstring the long version). A tag
  starts a word and runs to the next white space (trailing `.,;:!?)]}` dropped); it names an existing *active* project
  or a label of the user's, compared ignoring case, spaces, `-` and `_`; `#` with digits only is a task reference, never
  a project. A used tag leaves the title (a title of tags alone is kept whole); one that names nothing stays as typed and
  **nothing is ever created**. The first `#` that matches wins, every matching `@` is added. Read at creation only: the
  quick-add box (the Project select wins over `#`), the subtask form (`@` only), `POST /api/todo/tasks` (`project` in
  the body wins, `labels` and `@` merged) and an emailed subject (read before the date, so the model never sees the
  tags). The date reader puts back a tag its `clean_title` dropped (`title_tags.keep_in`), so Accept never loses one.
  Renaming a task does not read tags. Tests: `apps/todo/tests/test_title_tags.py`; AI case TODO-69.
- **Tag pills while typing a title** (`static/todo/js/title_tags.js`; the title's container is `data-title-tags`,
  the pills go in `#quick-tag-pills` / `#subtask-tag-pills`). From the first character after `@` or `#` every matching
  label or project shows as a pill under the title (like the date chip), up to 3 per tag and 6 in all, matched **in the
  browser** against what the form renders: nothing is fetched. Matching ignores case, accents, spaces, `-` and `_`: an
  exact name first, then a name starting with the text, then a later word of a name; a label already ticked or the
  project already chosen comes last, marked "added". **A click confirms it.** In the quick-add box (the `labels`
  checkboxes carry `data-tag-name`, `data-tag-color` and `data-tag-dark` -- the `chip_dark` filter, `dark_mode_color`
  cached per colour -- and the Project options `data-tag-color`) the label's box is ticked or the Project select
  chooses the project, and the tag leaves the title (punctuation kept; a tag at the end leaves a space so the next tag
  starts a word). The subtask form has no label controls, so it renders the labels as hidden `[data-tag-option]`s and
  a click **completes the tag in the title** (`@website-relaunch`, spaces as `-`) for the server's `title_tags` to read;
  a tag that already names a label exactly offers nothing. A click fires the title's `input`, so the date chip reads it
  again. Escape in the title, or the row's "Hide suggestions" button, hides the suggestions of the tags typed so far
  (those exact texts are not offered again). A screen reader hears the number of suggestions once the typing pauses
  (600 ms), not at every key. A pill not clicked changes nothing (the server still reads an exact tag at creation);
  submitting does not accept pills (unlike the date chip). The Labels button counts ticked boxes live
  (`data-labels-summary`, any task form). Tests: `TestPills` in `test_title_tags.py`, the Playwright
  `tests_e2e/test_todo_tag_pills.py`, AI case TODO-78.
- **Not done:** reading a project from a renamed title, bulk moves, and
  the sidebar's order updating without a reload after a drag on the Projects page. The Privacy Policy's
  To-do line names projects; `TERMS_VERSION` was **not** bumped for it (the owner decides).
- **Tests.** `apps/todo/tests/test_projects.py`; the Playwright `tests_e2e/test_todo_projects.py` (the
  confirmation modal from inside a section, collapse across a reload, the Move dialog, the task
  page's Section select); the AI plan has TODO-63 to TODO-68 and ADM-65.

#### Comments and references

Issue #180 (`models/comment.py`, `models/reference.py`, `services/comments.py`,
`services/references.py`, `views/comments.py`, migration `0002_comments_and_references`).

- **Models.** `Comment` (UUID id, `task` FK `related_name='comments'`, `user` the author -- always
  the task's owner today, kept for the future --, `body` Markdown up to `COMMENT_MAX` 10,000,
  `body_text`, `created_at`, `edited_at` null until the first edit, `deleted_at`, `revision_count`;
  ordered by `created_at`, indexed `(task, created_at)`). `CommentRevision` (`comment` FK
  `related_name='revisions'`, `body` = the text **before** the edit that made it, `replaced_at`;
  ordered by `replaced_at`). `TaskReference` (`from_task` -> `to_task`, `comment` null for a mention
  in the description; two unique constraints, `todo_reference_unique` on the three columns and
  `todo_reference_unique_description` on `(from_task, to_task)` where `comment` is null, because a
  unique constraint treats NULLs as distinct on SQLite and Postgres alike). All cascade from the
  task, so deleting a task (or its user) removes them.
- **The revision model.** `edit_comment` re-reads the comment under `select_for_update` and, in one
  transaction, writes `CommentRevision(body=<old body>, replaced_at=now)`, the new `body` and
  `body_text`, `edited_at` and `revision_count + 1`, then `sync_references`; two edits at once make
  two revisions, never one lost (the instance passed in is brought up to date either way). An edit
  to the same text (after stripping and `\r\n` normalisation) is a no-op: no revision. At most
  `MAX_REVISIONS` (100) edits per comment, then `'This comment has been edited too many times.'`;
  a deleted comment cannot be edited. `comment_history` is oldest first; the page shows newest
  first. **Deleting is soft** (`delete_comment`: `deleted_at`, `body_text=''`, the comment's
  `TaskReference` rows deleted; body and revisions kept); `restore_comment` clears `deleted_at`,
  rebuilds `body_text` and the references. Both are no-ops in the state they ask for. `add_comment`
  needs the user's own, non-trashed task (a completed one is fine) and strips the text
  (1 to 10,000 characters; empty is `'Write a comment.'`).
- **What is and is not searchable.** `Comment.body_text` is `search_text(body)`, the column the
  search sub-issue (#181) reads. It is `''` for a deleted comment, so a deleted comment is never
  found, and it follows every edit. **Revisions have no search column and are never searched**
  (`CommentRevision` carries only the raw `body`). Their text is still viewable by the owner: on the
  page and in the admin.
- **References.** `services.references.extract_task_numbers(markdown)` is
  `apps.core.markdown.extract_references(markdown, task_url_path=TASK_URL_PATH)`: the very
  traversal `render` does to find what to hand its resolver (`#` plus 4-9 digits not in code or a
  link's text, and links to `/todo/<n>/`, site-relative or on `BASE_URL`'s host), once each, in
  order; a text over the Markdown size guard mentions nothing. (**Judgement call:** the issue wrote
  `extract_references(markdown)`; core knows no task URL, so, like `render`, it takes the caller's
  pattern as the keyword `task_url_path` and without it only `#1234` counts.)
  `sync_references(task, comment=None)` resolves those numbers to the owner's tasks (open,
  completed **or in the Trash**; a number that isn't theirs, doesn't exist or is the task itself
  is dropped) and makes the rows of `(task, comment)` equal that set in one transaction (insert
  missing with `ignore_conflicts`, delete stale). It runs from `create_task` (when there is a
  description), `update_task` (when the description changed; so also a ticked checklist box), and
  `add_comment`, `edit_comment`, `delete_comment` (which just deletes the rows) and
  `restore_comment`. Description and comments keep separate rows. **Rows are stored for any of the
  owner's tasks, trashed ones included, and filtered only when read**, so trashing and restoring a
  task (as target or as source) needs no re-sync and "Referenced by" never disagrees with what the
  text says: a mention made while the target was in the Trash is listed once it is restored.
  What is displayed is decided by `referenced_by(task)` -> `[(Task, Comment | None)]`: open and
  completed non-trashed tasks that mention it, ordered by the mentioning task's number, the
  description before its comments (oldest first); the same task appears once per place it
  mentions it. It lists nothing for a task that is itself in the Trash, and hides a trashed
  source and a deleted comment (their rows stay). The links in rendered text are decided at
  render time by the resolver, which links only non-trashed tasks, so a trashed target shows as
  plain text until it is restored. `update_task` compares the description with the stored one,
  saves and syncs under the task's row lock in one transaction (so the rows always match the text
  that was saved, and a task trashed meanwhile is refused).
- **Rendering.** `references.resolver_for(user)` now remembers what it has been asked, so a page
  rendering every comment through one resolver looks each number up once.
  `resolver_for_request(request)` keeps one per request, which the description (`render_description`)
  and the comments (`comments_context`) share, so a task page looks each number up once in all. `render_markdown(text,
  resolver)` is `render` with `TASK_URL_PATH` and the fall-back to escaped text for a text over the
  size guard (what the comments, the history and the deleted text use).
- **Web** (all `@login_required`, htmx partials, 422 convention; another user's task, a comment of
  another task, a trashed task for every action that changes something, and the deleted-text
  partial of a comment that isn't deleted are a 404). The comments section
  (`partials/comments.html`, `#task-comments`) sits **beside** `#task-panel` on the task page, not in
  it, so an action on the task (complete, postpone, a label, an edit, a ticked checklist box) neither
  re-renders the comments nor loses a draft or an open inline edit; `panel_context` has no comments,
  `task_page` adds `comments_context`. The one exception is moving the task to the Trash and back:
  it makes the section read-only/editable (and decides whether `#1234` to the task itself links),
  so those two responses carry the section again out of band (`hx-swap-oob`, `refresh_comments`).
  It is what each comment action answers: `POST /todo/<n>/comments/`
  (`todo:comment-add`), `.../comments/<id>/edit/`, `/delete/`, `/restore/`, `GET .../history/`
  (the revisions partial, newest first, each rendered, with when it was replaced; works for a
  deleted comment and a trashed task) and `GET .../deleted/` (the deleted comment's rendered text
  with Restore and History). Each comment: initial avatar, relative time (`|ago`) with the exact
  local time as `title` (`{% local_time ... title=True %}`), "(edited)" (click: the history is
  fetched into `#comment-history-<id>`), the rendered body, and a row menu with Edit (inline
  textarea, same Markdown hint as the description, Save/Cancel; Cancel and Escape also reset the
  textarea to the saved text) and Delete (the
  page's shared `confirmModal`, a plain POST that redirects back to `#comment-<id>`). A deleted
  comment is a muted "Comment deleted <time>" with Show. The add box is at the bottom;
  Ctrl+Enter / Cmd+Enter submits it (and the edit box). Refusals go to `#comment-msg` (add,
  delete, restore) or `#comment-msg-<id>` (edit). **Rate limits:** `TODO_COMMENT_USER` (60 per
  minute, add and edit; a refused form spends nothing) and `TODO_EDIT_USER` for delete and
  restore; deleting a comment that is already deleted, or restoring one that isn't, is a no-op that
  spends nothing (the view checks the state before charging); without htmx they flash "Comment
  deleted." / "Comment restored.". "Referenced by" (`partials/referenced_by.html`, hidden when empty,
  in the panel): `#<number> <title>`
  per mention, "in a comment" and a `#comment-<id>` anchor when it is one. The section order on the
  page is the title, the description (right under it, above the action buttons: it is what the task
  *is*), the actions, details, reminders, subtasks, referenced by, attachments, comments (the comments
  last, with their add box). `task_row.html` shows a comment icon
  with the count of comments that aren't deleted (`with_comment_counts`, a subquery in
  `views.lists.decorate`; a join would multiply the subtask counts).
- **Admin.** Read-only `CommentAdmin` (newest first; task number, user, created, edited, revisions,
  deleted, the body; search over body, task and user) with `CommentRevision` as a read-only inline. A deleted
  comment's body is shown there too.
- **Tests.** `apps/todo/tests/test_comments.py` (add/edit/delete/restore rules, the revision
  chain, the cap, `body_text`, the views and partials, 404s, rate limits, the admin),
  `test_references.py` (extraction, `sync_references` on create, description edit, comment
  add/edit/delete/restore, self-reference, foreign and trashed targets, `referenced_by`, the
  panel), the `extract_references` tests in `apps/core/tests/test_markdown.py`, and TODO-17 and
  TODO-18 in `tests_e2e/ai/todo.md`. Also covered: a panel action's response has no comments
  section (`TestCommentsBesidePanel`), a mention made while the target is trashed shows after the
  restore, the shared resolver and `update_task`'s lock (`test_review_fixes.py`).

#### Attachments and storage billing

Issue #184 (migration `0004_attachments_and_storage_billing`). Files attached to a task, uploaded straight to S3 with a presigned PUT like Receipts'
uploads, downloaded through short-lived presigned URLs, billed by storage at the shared
`BillingSettings` price. Everything is the Receipts pattern re-applied; read its sections for the
long reasoning.

- **Storage** (`services/storage.py`): `get_storage()` builds the core `S3Storage` from the
  `TODO_*` settings with `signature_version='s3v4'` (required: `presigned_put_url` fails closed on a
  client that doesn't sign `Content-Length`), `reset_storage_cache()`, keys
  `todo/users/<user_id>/attachments/<attachment_id>` (`attachment_key`: id only, never the filename)
  and `user_prefix(user_id)` (one `delete_prefix` removes everything of a user). The test suite
  swaps in `tests/fakes.py::FakeTodoStorage` (autouse in `tests/conftest.py`).
- **Models.** `Attachment` (`models/attachment.py`): `task` FK (`related_name='attachments'`,
  `CASCADE`), `user`, `filename` (cleaned: control characters stripped, `/` and `\` become `_`,
  empty -> `file`, at most 255), `size_bytes`, `declared_type` (what the browser said; recorded,
  never trusted), `inline_type` (the type **sniffed from the bytes** when it is one a browser may
  show inline -- PDF, JPEG, PNG, GIF, WebP -- else empty), `sha256` (base64, declared by the client
  and verified by S3 through the signed checksum header), `uploaded`, `created_at`; index `(task,
  created_at)`. `TodoAccount` gained Receipts' four billing columns (`stored_bytes`,
  `last_billed_at`, `accrued`, `billed_days`) and `frozen_at`; `TodoSettings` gained
  `max_attachment_bytes` (50 MiB) and `max_attachments_per_task` (20). `stored_bytes` counts only
  uploaded attachments, changed only through `services.accounts.add_stored_bytes` (floored at 0, the
  billing clock restarts when an empty account gets its first byte).
  `apps.core.services.sniff.sniff_inline_type(head)` is the magic-byte check (Receipts keeps its own,
  wider sniffer).
- **Uploads** (`services/attachments.py`). `start_upload(task, *, filename, size, declared_type,
  checksum_sha256)` refuses a trashed or completed task, a size of 0, one over
  `max_attachment_bytes` ("The file is too large (max N MB)."), a malformed checksum, and -- under a
  lock on the task row, which also re-reads its state and **the account's frozen state**
  (`AccountFrozenError`, a `ValidationError` subclass with the fixed message "Storage is paused:
  top up your credits to upload or download files."; catch it *before* a generic
  `ValidationError`) -- more than `max_attachments_per_task` rows (pending ones count). A blank
  filename is not refused: it becomes `file`. It creates `Attachment(uploaded=False)` and
  presigns the PUT with `Content-Length` and `x-amz-checksum-sha256` signed in, returning the
  headers to send. `complete_upload` is idempotent: `head_object` must report the declared size, then
  the object is **read back and its SHA-256 compared with the declared one unconditionally** (the
  way Receipts does, never "only when S3 echoes a checksum"), streamed in `READ_CHUNK_BYTES` chunks
  so memory stays bounded for a 50 MiB file; a mismatch (size or checksum) deletes the row and then
  the object ("The upload did not complete correctly."), while a read-back that fails (S3 error,
  connection dropped) is a retryable 422 that keeps the row. The first `SNIFF_BYTES` (12, the
  sniffer's own constant in `apps.core.services.sniff`) of the same pass are sniffed into
  `inline_type`; one conditional `UPDATE ... WHERE uploaded=false` marks it uploaded and calls
  `add_stored_bytes` in the same transaction, so two racing completes count once. Nothing is billed
  before that. **It refuses a task in the Trash** (422, deleting the upload) and **a row that is
  gone** raises `Attachment.DoesNotExist` (the view answers 404, never a 500), deleting any object
  it finds (`discard_orphan_object`, which only runs while no row has that id and only on the
  requesting user's own prefix; a `complete` for a task that no longer exists does the same).
  `cancel_upload` (the Cancel button, `POST /todo/<n>/attachments/<id>/cancel/`, `TODO_EDIT_USER`)
  deletes a *pending* row and then its object so it stops counting toward the per-task cap
  (idempotent: a row that is gone is `ok`; an uploaded one is a 422 -- delete it instead; the
  script calls it when a row is cancelled or dismissed after `start`, and after a failed PUT).
  `abandon_uploads` (the hourly `todo.cleanup_uploads` job) and `cancel_upload` **claim the row
  first** (a conditional `DELETE ... WHERE uploaded=false`) and delete the object only after
  winning, so a late `complete` finds no row instead of an attachment counted and billed with no
  object behind it; if that object delete then fails the object is left behind, logged (the row is
  already gone), one bad row skipped.
- **Downloads.** `download_url(attachment, *, inline)` refuses a frozen account and an upload that
  never completed, and presigns a GET: `disposition='inline'` **only** when the caller asked and
  `inline_type` is set, `content_type=inline_type or None`. So a `.exe` named `photo.png` is always a
  download; the declared type is never consulted.
- **Thumbnails** (issue #344; `Attachment.has_thumbnail`, `services.attachments.thumbnail_url`, `views.attachments.
  attachment_thumbnail`, `partials/attachment_thumbnail.html`, no migration). An **uploaded** attachment whose *sniffed*
  `inline_type` is JPEG, PNG, GIF or WebP (`models.attachment.THUMBNAIL_TYPES`; never the declared type or the name, and
  never a PDF) **and is at most `THUMBNAIL_MAX_BYTES` (10 MiB)** (`Attachment.has_thumbnail`, the one decision the template and
  the endpoint share; a bigger image has none and its endpoint is a 404, signing nothing) shows a small preview (`<img loading="lazy" decoding="async">`, 5 rem high, `alt=""`) on its
  own line under its row, both in the task's Attachments list (`attachment_list.html`, so the list the upload script
  re-fetches too) and under a comment's files (`comment_files.html`); the `<img>` sits in a link to the file's
  `?inline=1` download (new tab, `rel="noopener noreferrer"`), i.e. a Ctrl/Cmd/Shift or middle click is "Open"; **a plain click shows the full image in a popup over the same page** (`partials/image_dialog.html`, once per page in the layout, Alpine `imageDialog` in `static/todo/js/image_dialog.js`: one delegated click listener, since htmx swaps the lists; the popup loads the same thumbnail `src`, which redirects to the full image; Escape, a click outside or Close close it and focus returns to the thumbnail; "Open in new tab" is the same link; no new endpoint or budget); the link is `tabindex="-1"` and
  `aria-hidden="true"` (it duplicates **Open**, which is the keyboard and screen-reader path), so it is a mouse shortcut only. Pending uploads and draft comment
  chips have none, and **none are rendered while the account's storage is frozen** (`attachments_frozen` /
  `comment_files_frozen`). The `src` is **`GET /todo/attachments/<id>/thumbnail/`** (`todo:attachment-thumbnail`), not a
  presigned URL in the HTML (those expire and htmx re-renders the lists): it redirects (302) to a fresh presigned
  *inline* URL of the very object (signed with `ResponseCacheControl: private, max-age=<URL lifetime>`, the optional
  `cache_control` argument of `S3Storage.presigned_get_url`), with `Cache-Control: private, max-age=600`
  (`THUMBNAIL_CACHE_SECONDS`, two thirds of `GET_URL_EXPIRES_SECONDS`, 15 minutes), so a cached redirect never outlives it. It is a separate view from `attachment_download` because only an `<img>` ever loads
  it: the download view's frozen answer (a flash message and a redirect to the task) and `limited()`'s page/htmx 429
  would leave junk in the session or the image slot. Here a refusal (another user's file, a pending upload, a file with
  no thumbnail, frozen storage) is a plain **404** (the 404 template), over the limit a JSON **429** with `Retry-After`;
  nothing is added to the session (no flash message), and nothing a person would see in the `<img>` slot matters. Another user's file stays a 404 (`_owned_attachment`), a trashed task's file is still served
  (as the download is). **Rate limit `TODO_THUMBNAIL_USER` (600/min per user)**, its own budget so a page of images
  can't spend `TODO_DOWNLOAD_USER` (120/min): one hit per thumbnail each time the list or comments are drawn. The
  browser scales the full image; no rendition is built (hence the 10 MiB cap: a bigger image gets no preview), no Pillow, no child process. Tests: `apps/todo/tests/test_attachment_thumbnails.py`, the Playwright
  `tests_e2e/test_todo_comment_files.py` (the image really loads, and the popup opens in the same tab and closes with Escape or Close), AI case TODO-80.
- **Deleting.** `delete_attachment` deletes the object first (a storage error raises and leaves
  everything as it was), then, under the row lock, the row and -- for an uploaded one, only by the
  call that actually deleted the row -- its bytes. **Trashing a task keeps its attachments, still
  billed.** `delete_forever` and `purge_trash` call `attachments.delete_for_tasks` (the task and its
  subtasks) inside the transaction that deletes the task: one `delete_objects` (a per-key S3 error
  raises after deleting the rest, so the task stays for the next run: the purge logs and skips it,
  `delete_forever` turns it into a "files could not be deleted" message), then the rows and the
  uploaded bytes under a lock, then the *pending* rows' keys are deleted once more (best effort,
  logged: the rows are already gone). **Known window, accepted:** keys are per attachment, not per
  task, so an upload whose PUT lands *after* its task was deleted for good has no prefix to sweep.
  The object is deleted when the browser then calls `complete` (no row: `discard_orphan_object`);
  what remains is a PUT landing after both deletes whose tab never calls `complete` (it was closed
  mid-upload). That object is never billed and goes with the user's prefix when the account is
  deleted. A `pre_delete(User)` receiver (`apps.py`) queues
  `lifecycle.delete_user_storage(user_id)` (`delete_prefix(user_prefix)`; Receipts' retry shape: a
  failure queues itself again after 5 min, 30 min, 2 h, 6 h, then logs the prefix and gives up; on
  the `default` queue).
- **Metering** (`services/metering.py`, the twin of Receipts'): `meter_account(account_pk, price)`
  adds one day of `stored_bytes` x the shared price to `accrued` per 24 h and spends the floor
  (`storage_charge`), under the account row lock, advancing `last_billed_at` by one period and
  `billed_days`; the ledger line is "To-do storage, day N" (`source='todo'`). An
  `InsufficientCreditsError` **freezes** the account (`freeze_account`: `frozen_at`, the
  `todo/emails/storage_paused.{txt,html}` email to a confirmed address, queued on commit, and an
  in-app notification "Your to-do file storage is paused" -> `todo:settings`, key
  `todo_account:frozen`, in its own savepoint like Receipts'). Frozen: uploads and downloads are
  refused, nothing is deleted, the clock stops. `resume(user_id)` (task `resume_account`, `default`
  queue) unfreezes only when the balance covers `daily_storage_cost(stored_bytes)` (`ceil(price x
  bytes / GiB)`, at least 1) with `last_billed_at = now` (the frozen days are never billed) and
  deletes the notice. `billing.on_credits_added` -- the existing `credits_added` receiver's work --
  now also queues `resume_account` for a user with a frozen `TodoAccount`, each of the two queueings
  guarded on its own so one failing never skips the other. The daily `todo.meter_storage` job meters
  every account with `stored_bytes > 0` and not frozen, then offers `resume` only to the accounts
  that were **already frozen before its pass** (snapshot first), so an account frozen by this very
  run isn't unfrozen again with the day forgiven.
- **Web** (`views/attachments.py`, `templates/todo/partials/attachments.html` and
  `attachment_list.html`, `static/todo/js/attachments.js`). The block sits on the task page *outside*
  `#task-panel` (an action on the page re-renders the panel, which would drop the rows of an upload
  in flight), like the comments. **Page order** (`todo/task.html`): the task panel, then Attachments,
  then Comments, so the task's content comes before its discussion; `task_page` merges
  `panel_context`, `comments_context` and `attachments_context`. Endpoints:
  `POST /todo/<n>/attachments/start/` (JSON in and out) and
  `POST /todo/<n>/attachments/<id>/complete/`, `POST /todo/<n>/attachments/<id>/cancel/`,
  `GET /todo/<n>/attachments/` (the list partial the
  script fetches after a file lands; opened directly it redirects to the task page),
  `GET /todo/attachments/<id>/download/` (`?inline=1` for Open; a redirect to the presigned URL,
  `no-store`; frozen: back to the task with a flash message), `POST /todo/attachments/<id>/delete/`
  (from the shared confirm modal; a plain POST ending in a redirect to the task with a message, an
  S3 error is a message, not a 500). Statuses of the JSON endpoints: **422** for a refusal (including
  a task trashed since the upload started) *and* for
  a frozen account (with `frozen: true` and `top_up_url`, which the script turns into a "Top up"
  link on the row), **429** with `Retry-After` from the rate limits, **404** for another user's task
  or attachment (never 403), for a trashed task on `start`, for an upload whose row is gone on
  `complete`, and for an attachment that never completed on download and delete. The size goes through `apps.core.json_numbers.whole_number`.
  `attachments.js` mirrors Receipts' `upload.js`: SHA-256 in the browser, `start`, an XHR `PUT` with
  exactly the returned headers and a type-less Blob, `complete`, three at a time, `Retry-After`
  honoured up to 3 times; the drop zone is core's shared `initDropZone`. A completed attachment can
  be removed from a trashed task and while frozen (it saves money); an open task takes uploads, a
  trashed or completed one doesn't (the block hides the drop zone and doesn't load the script).
  A **pasted image** (issue #313) anywhere on the page outside a comment form is attached to the task (`attachments.js` registers
  `initClipboardPaste(uploader.addFiles, {skipEditable: true})` with no `within`; the comment forms register their own, `comment_files.js`, see
  "Files on comments"); the hint is `#attachment-paste-hint`, shown only when the block is wired.
  `layout.html` shows the "Storage is paused" banner (with Top up) while `frozen_at` is set, and the
  settings page's "Files" section shows "N MB stored, about 0.02 credits a day" -- the **actual**
  rate (`metering.daily_storage_rate`, `describe_daily_rate`: fractions kept, "less than 0.01
  credits a day" below a hundredth), not `daily_storage_cost`, whose 1-credit minimum is the resume
  threshold only.
- **Rate limits**: `TODO_UPLOAD_USER` (120/min, `start`), `TODO_UPLOAD_COMPLETE_USER` (240/min,
  `complete`, charged **first** like Receipts' because each call is an S3 HEAD even for an object
  that never arrived), `TODO_DOWNLOAD_USER` (120/min) and `TODO_EDIT_USER` for removing and for cancelling an upload.
- **Files on comments.** A comment's add and edit forms have an "Attach files" control
  (`partials/comment_files_field.html`, `static/todo/js/comment_files.js`). A comment file is the same
  `Attachment` row with `for_comment` true, plus a nullable `Attachment.comment` FK (migration
  `0008_comment_attachments`): the browser uploads it as soon as it is picked, as a **draft** (`comment`
  still null; the same `start` / PUT / `complete` calls with `for_comment: true` in the `start` body,
  which also works on a *completed* task, since a completed task can be commented on, and refuses a
  trashed one), and the finished file becomes a chip holding a hidden `attachment_ids` input.
  Submitting the form posts those ids: `add_comment(task, user, body, attachment_ids)` /
  `edit_comment(comment, body, attachment_ids, remove_attachment_ids)` tie the drafts to the comment
  inside its transaction (`attachments.link_to_comment`: each must be an uploaded, unlinked comment
  file of the same task and owner, else the whole comment is refused with an `attachment_ids` error --
  all or nothing) and delete the files an edit removes, after the transaction (`remove_from_comment`:
  a storage error is a refusal; the text is already saved). A files-only change is not an edit of the
  text (no revision, no "(edited)"); a comment still needs text. Removing a chip before saving posts
  `POST /todo/<n>/attachments/<id>/discard/` (`todo:attachment-discard`, `TODO_EDIT_USER`, idempotent;
  a saved file is a 422), and the hourly `todo.cleanup_uploads` job also deletes drafts older than a day
  (`attachments.abandon_comment_files`). Files show under the comment text (`comment_files.html`, Download
  and, for a sniffed image or PDF, Open, through the existing download view); the edit form lists them
  with a "Remove" checkbox each. **The task's own Attachments list, `attachment_count` and the API's
  task `attachments` leave `for_comment` files out**; everything else is shared: billing and the
  daily metering, the frozen state, the per-task cap on files (a comment's files count toward it), the
  size limit, deleting with the task or user. Deleting a comment keeps its files, still billed, until it
  is restored or the task is deleted. No API endpoint adds files to a comment yet. **Pasting an image while the focus is in a comment form** (the text box included) adds it as a draft file of that comment
  (`initClipboardPaste(uploader.addFiles, {within: form})`, hint inside the box); a text paste in the box is untouched. The upload engine is
  `static/todo/js/uploader.js` (`TodoUploader.create`), which `attachments.js` (the task's block) and
  `comment_files.js` both use; the script is wired from `htmx:load` because htmx swaps the comments
  section after every action, and the form's submit button is disabled (and a submit stopped) while a
  file is still uploading. Tests: `tests/test_comment_files.py` and the Playwright
  `tests_e2e/test_todo_comment_files.py` (on the shared e2e server, whose To-do bucket is
  `site_fakes.TodoE2EStorage` at `/__e2e__/todo-s3/`).
- **Admin**: read-only `AttachmentAdmin` (task, filename, size, uploaded, inline type, user);
  `TodoAccountAdmin` also lists `stored_bytes` and the frozen state. The new `TodoSettings` fields
  are on the singleton page.
- **Tests**: `tests/test_attachments.py` (start/complete against the fake, sniffing, caps, frozen
  refusals, delete, Trash, purge, user deletion, download dispositions), `tests/test_metering.py`
  (the arithmetic, the daily rate text, freeze, email and notice, resume, the job's snapshot rule, the
  `credits_added` wiring), `tests/test_attachment_views.py` (the JSON views, 422/429/404, `whole_number`, the
  banner, the settings line), `tests/test_storage_and_config.py` (keys, the SigV4 client, `todo.W002`,
  prod refusing to start) and `apps/core/tests/test_sniff.py`.

#### Exports

Issue #326 (migration `0019_exports`). **Download files** packs the files attached to the user's tasks *and to their comments* into
independent zip files (about 100 MB each, no compression), with `tasks.xlsx` -- a workbook of the tasks and their
comments -- in the first one, kept in S3 for 30 days; **Export XLSX** is that workbook on its own, free. The twin of
Receipts' export (issue #315, see "Receipts" > "Exports" and its *Shared engine* bullet): the lifecycle is
`apps.core.services.exports`, the models subclass `apps.core.models.exports`, the names and packing are
`apps.core.services.export_names`. Read those for the long reasoning (leases, attempts, the two refunds, ending);
this section is what is To-do's own.

- **Settings** (`TodoSettings`, all `db_default`ed): `export_price_per_file` (verbose name **"Export per file"**, default
  **3** credits, 0 = free; nothing hard-codes the number, the dialog, the Costs page and the emails read it),
  `export_retention_days` (30) and `export_part_bytes` (100 MB, between 10 MB and 1 GB).
- **What is exported**: the user's **live tasks created in a date range** (`services/export_range.py`: the account page's
  **Task created** select, the same ranges as Receipts' "Receipt date" -- `apps.core.date_ranges` -- including Custom;
  presets are resolved against the **user's** today and a day is the user's own, from its local midnight, so a task made
  at 23:30 their time on 31 October is October's whatever the server's clock says) and every uploaded file on them: the
  task's own and those of comments that are **not deleted**. **All states and subtasks** are included; **never** the Trash
  (a task with `deleted_at`), a deleted comment (its files stay stored and billed, but are left out), a draft comment
  upload (`for_comment` with no comment), an upload that never completed, or comment revisions. One file = one price,
  **3 credits per attached file** whatever it hangs on. `exports.select_rows` reads them; `task_scope()`
  (`export_workbook.py`) is the one definition of "the user's live tasks created in the range", used by the files, the
  workbook and the quick XLSX.
- **Models** (`models/export.py`): `TodoExport` (the shared columns plus `filters` JSON = `{summary, params, start, end}`:
  lines for display, the account-page query, and the two instants), `TodoExportPart` (key
  `todo/users/<user>/exports/<export>/part-NN.zip`, under the user's prefix so deleting the account deletes them, inside
  the IAM user's `todo/*` scope, so **no infra change**) and `TodoExportItem` (the plan: `attachment_id`, `task_id` and
  `comment_id` are **plain UUIDs, no foreign keys**, plus `file_key`, `path`, `part_number`, `skipped`). Parts and items are
  deleted when the export ends. The partial unique constraint `todo_export_one_building_per_user` is "one export being
  prepared per user". Exports are **not part of `stored_bytes`**.
- **Zip layout** (`export_plan.plan_export`, pure): `<Project>/<number> - <title>/<file>`, `No project` for a task in none,
  and a comment's files under `<number> - <title>/comments/`. A task with no files gets no folder (it is still a row of the
  workbook); a task's own file called `comments` is numbered so it can't take that folder's name. Names are cleaned and
  de-duplicated exactly as Receipts does it (case-insensitive, across every part, the first spelling of a folder wins;
  rows ordered by task number, the task's own files before its comments', then when attached, then id; the number comes
  first in the folder name so a long title is what is cut). Zip files are called `task-files-2026-11-16-part-01-of-05.zip` (`export_plan.DOWNLOAD_PREFIX`, the one place the
  prefix is written; `KIND` reads it), **dated in the owner's time zone** like the XLSX name: the engine's
  `part_name` goes through the optional `ExportKind.timezone_of` hook (`user_tz`, passed by Receipts and To-do, as `core`
  can't import `accounts`), so an evening export in UTC-8 is not named for tomorrow.
- **The workbook** (`export_workbook.write_workbook`, openpyxl **write-only** mode into a temp file, copied into the zip
  entry): sheet **Tasks** (number, title, description, state, resolution, priority, due date, due time, project, section,
  labels (comma-separated, by position), parent (number), created, closed -- the issue's `closed_at` is `completed_at` --,
  comments (not deleted), files) and sheet **Comments** (task number, task title, created, edited, comment as Markdown,
  files). A closed task says state `Closed` and its resolution (`Done` when an old row has none). Dates and times are real
  spreadsheet dates **in the user's time zone** (created/closed are the wall clock; due date/time are the local values the
  task keeps); the header is bold and frozen and the columns have widths. **Never a formula**: every text cell is written as an
  inline string (never a formula), after the characters a spreadsheet can't hold (control characters) are **dropped
  first** -- so a `\x01=HYPERLINK(...)` can't hide from the guard and then lose its mask -- and a text that
  `export_names.looks_like_formula` calls formula-like (a leading `=`, `+`, `-` or `@`, even after whitespace, also a
  Markdown bullet `- item`; the same predicate `cell_text` uses, so the CSV and the XLSX can't drift) gets the
  **`quotePrefix` cell style**: the text is exactly as typed, with **no visible apostrophe**. (The CSVs, which have no
  styles, still prefix an apostrophe.) A text over 32,767 characters is cut. The
  files column is one line per file: **its path in the zip plus ` (part N)` when there is more than one zip** in the export
  (built from the items, so a skipped file is not claimed); the quick XLSX lists file names. The workbook in part 1 is built
  last, from the database **as of then**, for the instants the export kept and **only tasks created, and comments written,
  up to the moment it was asked for**. **It says what is in the zips**: the items were fixed when the export was asked for,
  so the tasks and comments they refer to are written whatever happened to them since (a task moved to the Trash or a comment
  deleted in between keeps its row; `deleted_at` is ignored for those ids), and the rare file whose task or comment row is gone
  altogether (hard-deleted) goes into a last sheet **"Files not listed above"** (kind, id, files), which exists only then.
  So no file in the zips is unlisted.
- **Creating** (`services/exports.py`: `prepare_export`, `quote_export`, `check_export`, `create_export`) is Receipts' flow
  with `ExportRange` for the filters and no layout: a `Prepared` read once and re-checked in the transaction (frozen,
  the number of files, the price and part size), the `expected_cost` / `ExportCostChangedError` contract, one building export
  per user (an `IntegrityError` becomes `ExportInProgressError`), **no lock on the `TodoAccount`**, the charge last
  (`spend_credits(source='todo', description='To-do export: N files')`). **Nothing to export is refused**
  (`NOTHING_TO_EXPORT`, "No files in this range; use Export XLSX for the task list."): there is no zip that only holds
  the workbook. Frozen storage refuses creating an export and downloading a part (`AccountFrozenError`, the To-do one, a
  `ValidationError` -- caught before the generic one); the XLSX still works, it holds no files.
- **Building and ending** are the engine's: `build_part` is a `@task(queue_name='default')` (To-do has no queue of its own, so
  no worker or compose change; the zip builds of file transfer run there too), parts are built 2, 3, ... then 1, a vanished
  object is `skipped` and refunded at the end (`To-do export: N file(s) no longer there`), a failed build is refunded in
  full (`To-do export could not be prepared`), and every refund is the compare-and-swap of its status change. Jobs
  (`jobs.py`, registered in `apps.py`): **`todo.purge_exports`** (daily, lease 1 h: expire past `expires_at`, finish ended
  exports whose files are still there) and **`todo.retry_exports`** (every 5 minutes, lease 10 min: `resume_stalled`;
  no existing 5-minute To-do job could host it).
- **Notices**: in-app `Your to-do export is ready` / `could not be prepared` (key `todo_export:<id>`, source `todo`, url the
  export's page, "N files in P zip files. Available until ...") and the email `emails.send_export_ready_email`
  (`default` queue, `todo/emails/export_ready.{txt,html}`, fixed subject, autoescaped HTML, **confirmed address of an
  active account only**, a link to the page, never to a file). Neither goes to an account that can't sign in.
- **Web** (`views/exports.py`, `forms/export.py`, `services/account_actions.py`): To-do's block of the account page's **App
  actions** (`apps.core.app_actions`, see "Auth" > "Apps"; registered on `ProductApp(actions=...)`, shown for a user who
  switched To-do off too, creating no `TodoAccount`): "Download your task files as zip files, or your tasks as a
  spreadsheet.", a **Task created** select with Custom date pickers (a GET form `#todo-export-form` to `todo:export-xlsx`;
  fields `date_range`/`date_from`/`date_to`, prefixed `todo_` in the account page's query string so a refused confirm
  without htmx sends the user back with the range, ids `todo-export-*`), and the buttons **Download files**
  (`#todo-export-files`, `hx-include="closest form"`, fetches `GET /todo/exports/new/` into **`#todo-export-modal`**, so it
  can't collide with Receipts' `#export-modal`) and **Export XLSX** (`#todo-export-xlsx`, submits the form:
  `GET /todo/export.xlsx?date_range=...`, **free**, `tasks-2026-11-16.xlsx`, `private, no-store`, rate-limited, charged
  after the range is parsed), and the link **Your exports**. The dialog (`partials/export_modal.html` + `export_form.html`,
  the `fragmentModal` of `core/js/fragment_modal.js`) says "N files (size) in P zip files of about 100 MB", the range in
  words, "This costs C credits (3 per file). Your balance is B.", a Top up link when short, `Download for C credits` and
  `confirm_cost` posted back; a refusal is a **422 that re-renders the form in place** (a changed cost shows the new total
  and charges nothing), success is `HX-Redirect` to the export's page with a flash. `/todo/exports/` lists them (not the
  deleted); `/todo/exports/<id>/` polls `exports/<id>/panel/` every 3 s while building (capped at 40), then a Download
  button per zip (size, file count, `with tasks.xlsx` on the first), the expiry, what was skipped, the charge and Delete;
  `exports/<id>/parts/<n>/download/` redirects to a presigned URL; another user's export is a 404, a deleted one too. The
  pages are To-do pages (`nav='settings'`, the settings page links "Your exports"). The shared
  `export_status_pill` tag is in `core_ui`.
- **Rate limits**: `TODO_EXPORT_FILES_USER` (5/hour, peeked before the files are read, charged after validation and `check_export`),
  `TODO_EXPORT_DIALOG_USER` (30/min, the dialog's GET, charged before the scan; the confirm peeks it before reading and
  spends one hit when `check_export` refuses after reading), `TODO_EXPORT_DOWNLOAD_USER` (60/min) and
  `TODO_EXPORT_XLSX_USER` (10/min). A refused request spends no export budget; over a limit the usual 429, retargeted to
  `#todo-export-msg` for htmx.
- **Also**: the Costs page line **"Download all files as zip"** (`services/costs.py`, read live from the setting; the free
  line now also names the spreadsheet), read-only `TodoExportAdmin` (parts inline, filter by status) and the three settings on
  the singleton, the Privacy Policy retention line (`TERMS_VERSION` **not** bumped; the owner decides), and the
  `openpyxl` dependency.
- **Not included**: a project filter, a layout choice, exporting the Trash or comment revisions, a public share link,
  re-building an expired export for free.
- **API** (PR 2): `POST /exports/quote`, `POST /exports`, `GET /exports`, `GET /exports/{id}`,
  `GET /exports/{id}/parts/{n}/url`, `DELETE /exports/{id}` and `GET /export.xlsx` under `/api/todo/`, described under
  "API" above (`api/exports.py`; the range is parsed strictly, a 400 for anything the web would quietly drop; the
  budgets are the web's and a refused request spends none). `common.export_data` builds an export's JSON from the model
  with its parts prefetched (the names of the parts are dated in the owner's zone, so `owned_export` joins the user),
  `common.owned_export` is the 404 lookup. OpenAPI 2.16.0.
- **CLI** (`admin/todo.py`, PR 2): Receipts' export commands with a range in place of the filters and layout.
  `export-files <env> [--range any|last-15-days|last-30-days|this-month|this-quarter|this-year|custom --from --to --out
  DIR --yes --force --wait MIN]` checks the range before any request (`--range` as typed in any case with `-` or `_`;
  `--from`/`--to` with a preset other than `custom` is refused: they go with `custom` or with no `--range`), quotes,
  prints the files, size, zip files and cost, stops (exit 1) for nothing to export (pointing at `export-xlsx`), a frozen
  account or a balance that can't pay, **asks `This costs N credits. Continue?`** (no question for a free export) and
  sends the confirmed amount as `expected_cost` (with `--yes`: no question and none, whatever it costs), creates the
  export (a 409 is shown with a pointer at `exports`, nothing downloaded), **polls** `GET /exports/{id}` (3 s, backing off
  by half again to 15 s, "Written so far: N of P zip files"; a dropped connection, a 5xx or a 429 is tried again within
  `--wait`, default 30 minutes; **Ctrl-C (130), the time limit and any other error leave the export building** and print
  `todo export-download <env> <id> --out <dir>`), reports a failed export with its refund, then downloads every built
  part: its URL from `.../parts/N/url`, streamed **with no API token** to `.<name>.part` in `--out`, size-checked and
  renamed, one failing part not stopping the rest; **Ctrl-C while downloading** prints the `export-download` hint and exits
  130, and a changed cost (409 when creating) says to run the command again for the new quote. A file of the same name is refused without `--force` (and `--out`
  folder already holding `task-files-*.zip` is refused **before quoting**, so nothing is charged; a clash that appears
  after creation says the export is paid for and points at `export-download`); `export-download` skips a complete file
  (sizes only) and refuses one of another size. `exports`, `export-get`, `export-download <env> <id>` (waits for a
  building one, no charge) and `export-delete <env> <id> [--yes]` are as Receipts'. `export-xlsx <env> --out FILE
  [--range --from --to --force]` streams `GET /export.xlsx` to `.<name>.part` and renames it (`--out` may be an
  existing folder: the file is then named as the site says, `tasks-<date>.xlsx`); an existing file is refused before
  the request unless `--force`, because it spends one of the few per-minute exports. Tests: `admin/tests/test_todo.py`
  (`TestExportFiles`, `TestExportDownload`, `TestExportListGetDelete`, `TestExportXlsx`, HTTP mocked); AI cases TODO-74
  to TODO-77.
- **Tests**: `tests/test_export_plan.py`, `test_export_workbook.py` (opened with openpyxl: every column, time zones,
  the range's bounds, comments, the formula guard also read from the raw XML), `test_exports.py` (selection, the range,
  quote, create and every refusal, building against the fake storage, skipped files, both refunds, resuming, download,
  ending, the jobs, notice and email), `test_views_exports.py` (the account block next to Receipts', the dialog, confirm,
  rate limits, the quick XLSX, pages, other users' 404s, costs, admin), `test_api_exports.py` (PR 2: every endpoint and
  status, other users' 404s, refusals that spend no budget, the 409s, the one-query list, the quick workbook), the
  Playwright `tests_e2e/test_todo_exports.py` and the AI plan cases in `tests_e2e/ai/todo.md` (TODO-70 to TODO-73) plus ACC, MAIL, NOTIF, ADM and BILL ones.

#### Reminders

Issue #182 (`models/reminder.py`, `services/reminders.py`, `views/reminders.py`, `forms/reminder.py`,
`templates/todo/partials/reminders.html`, `templates/todo/emails/reminder.{txt,html}`, migration
`0005_reminders`).

- **Models.** `Reminder` (UUID id, `task` FK `related_name='reminders'`, `minutes_before` 0 to
  `MAX_REMINDER_MINUTES` (43,200, 30 days), `channel` `in_app`/`email`/`both`, `fire_at` the UTC
  instant it is due, `sent_at` null until delivered or swept, `skipped` true when it was marked
  sent without a delivery, `fire_token` a UUID regenerated at every claim (what the email task
  dedupes on) and `failures` the deliveries that raised since it was last armed; unique `(task,
  minutes_before)`, at most `MAX_REMINDERS_PER_TASK` (10); one **partial index** on `fire_at`
  `WHERE sent_at IS NULL` (`todo_reminder_unsent_fire`: all the job ever looks up, and it stays as
  small as the reminders waiting, however many have been sent)).
  `ReminderDelivery` is the **history**, one row per channel actually used (`reminder` and `task`
  `SET_NULL`, `user` `CASCADE`, `task_number` and `task_title` copied at delivery so it survives a
  purged task, `channel` `in_app`/`email`, `note` `unconfirmed` (an email skipped for an
  unconfirmed address), `failed` (every email backend failed, or the email could not be queued) or
  `skipped` (the reminder was never delivered: see "Delivery"), `sent_at`, `fire_at`,
  `notification_id` of the core notification when in-app, `fire_token` of the firing); it does
  not depend on the notification purge. `TodoAccount.default_reminder_minutes` (null = new tasks get none, default 5) and
  `default_reminder_channel` (default `in_app`), both with a `db_default` (the #102 lesson).
- **Computation.** `fire_at_for(task, minutes_before, account)` is `dates.due_at` (the task's time,
  or the account's `default_due_time` for a date-only task, on the owner's wall clock, #177) minus
  the offset. **An offset of whole days (1440 minutes or a multiple, so "1 day before" and "1 week
  before") is taken on the wall clock**: the due local date minus N days at the same local time,
  then converted to UTC, so across a clock change it stays at the same hour of the day (due 1
  Nov 2026 09:00 in Chicago, "1 day before" is 31 Oct 09:00 CDT, 25 elapsed hours earlier, where
  24 elapsed hours would give 10:00 CDT). **Minute and hour offsets are real elapsed time.** `None`
  without a due date. The tests cross Chicago's 1 Nov 2026 change for both kinds.
- **Defaults.** `create_task` calls `reminders.apply_defaults` for every source once the row exists
  (a task with a date and no reminders gets `default_reminder_minutes` in `default_reminder_channel`),
  and so does a task that first *gains* a date (`update_task`, `postpone_task` on a task without
  one; `reminders.on_due_changed(task, had_date=...)`). A task that had a date and lost its
  reminders on purpose does not get the default back. A completed task is never given one.
- **Adding and changing** (`add_reminder`, `update_reminder`, `delete_reminder`; refusals are
  `ValidationError`s: `'Set a due date first.'`, `'There is already a reminder at that time.'`, the
  cap, a time outside 0..30 days, an unknown channel, `'Only an open task has reminders.'`). The task row
  is locked, so racing adds can't pass the cap together. A reminder is created with `sent_at`
  null even when its time has passed, so one added a little late fires at the next job run; one
  more than `LATE_GRACE` (24 h) overdue is created already sent and `skipped`, with no history row
  (see "Delivery"). Editing the time recomputes `fire_at` and arms it again (`sent_at` null, same
  `LATE_GRACE` rule, `failures` reset); editing only the channel leaves a sent reminder sent.
- **Rescheduling.** Two kinds, on purpose:
  - *The user changed the due moment* (`update_task` when the date or the time changed,
    `postpone_task`, `reschedule_overdue`; `on_due_changed` -> `reschedule(task, rearm=True)`):
    **every** reminder of the task is recomputed, sent ones too, and a sent (or skipped) one whose
    new `fire_at` is ahead of now is **armed again** (`sent_at` null, `skipped` false, `failures`
    0), so a postponed task reminds the user for its new date, and "reschedule all overdue to
    today" (`reminders_of_tasks` before the move, `move_reminders` after: one query to load and
    one `bulk_update`, however many tasks) doesn't silently drop every reminder. A sent one whose
    new time is not ahead stays sent (with the new `fire_at`).
  - *The same due moment, a different instant* (`reschedule_user(user, untimed_only=)`): the
    `timezone_changed` receiver (`apps.py`, `weak=False`, `dispatch_uid`) and
    `update_default_due_time` (only when the time changed: the user's tasks with a date and no
    time) each queue the `default`-queue task `reschedule_user_reminders(user_id, untimed_only)`
    through `enqueue_after_commit`, never run in the request (a user can have thousands of
    tasks). They touch **unsent reminders only and never re-arm**: a re-arm there could fire a
    reminder twice for one due moment. They include completed and trashed tasks, so restoring one
    later finds its reminders already right.
  - **Clearing the due date deletes every reminder of the task** (`fire_at` can't be empty; the
    details form asks first, `tasks.js`: "Clearing the date removes its N reminders"; Cancel puts the
    saved date back in the field).
- **Recurrence.** `reminders.copy_extras` (called by `recurrence.copy_extras`) first deletes the
  reminders `create_task` gave the new occurrence by default, then copies each of the completed
  task's (`minutes_before`, `channel`, `fire_at` recomputed for the new date, `sent_at` null): the
  occurrence has exactly the reminders its predecessor had, none if the user removed them all.
- **Delivery.** `todo.send_reminders` (every minute, lease 5 minutes; `jobs.send_reminders`) calls
  `deliver_due(now)`. (**A muted task's reminders are held**, neither delivered nor swept, and one
  reminder is sent when it leaves the state: see "States and resolutions".) It first sweeps (`sweep_stale`, in batches under row locks): an unsent
  reminder more than `FIRE_WINDOW` (1 h) overdue is marked sent **and `skipped`** without a
  delivery (a long-dated edit, a job that was down), and, when its task is open and its owner
  active, gets a `ReminderDelivery` with `note='skipped'` so the history says why nothing came
  (a completed or trashed task or an inactive owner is only flagged: there was nothing to miss, and
  a row per reminder would bury the history; **neither is a reminder that was already due when it
  was created**, `fire_at <= created_at`, such as the default reminder of a task made for today after
  its time: it was never ahead of the user, and a row for every such task buried the real deliveries.
  The task page still shows it as "Skipped". A reminder whose time the user edited into the past is
  recorded). The task panel and the history show "Skipped" where a
  delivered one says "Sent". Then, in batches of 200 under `select_for_update(skip_locked=True,
  of=('self',))`, the reminders that are unsent, due and **whose task is open and owner active**
  (the query filters these, so a reminder of a completed or trashed task or an inactive user stays
  unsent, and uncompleting or restoring inside the window makes it live again; the sweep marks it
  sent once it is older than the window). Each is claimed with `UPDATE ... WHERE sent_at IS NULL`
  (the compare-and-swap, a lost claim delivers nothing; the claim also writes a new `fire_token`)
  and delivered in a savepoint of its own: a failure is left for the next run (claim included, until
  the sweep ends it an hour after its time) and counted in `Reminder.failures`, which is stored so it
  holds across runs and runners. **Only the first failure logs a traceback**; later ones log a
  one-line warning with the failure number, so a reminder that always fails doesn't log a stack
  every minute. **Because the job's window (1 h) is much shorter than `LATE_GRACE` (24 h), a reminder
  added between 1 and 24 hours late is created unsent but swept at the next run without a
  delivery; `LATE_GRACE` only decides whether such a row is created already sent.**
  - *In-app*: `notifications.notify(source='todo', title=task.title cut to 120, body='Due Oct 28,
    2026, 2:30 PM', url=reverse('todo:task', ...))` (`Due today` for a date-only task due on the
    owner's today, `Due Oct 30, 2026` for a date-only one on another day, with a reminder set days
    ahead; always the public wording, whatever the owner's date and time format: a message is written
    by a job, issue #245) and a `ReminderDelivery` with the notification's id. **One notice per task**: it carries the key
    `todo_reminder:<task id>` (`reminders.notice_key`), and `reminders.clear_notices` deletes the task's
    reminder notice (read, opened or dismissed alike) before a new in-app reminder of the task writes
    one, **and when its due moment changes** (`on_due_changed`: a new date or time, postpone, a cleared
    date; and every task `reschedule_overdue` moves), since its "Due ..." line then names the old
    moment. So the bell shows at most one reminder notice per task, the latest. **Like replaces like**:
    an email-only reminder neither writes nor deletes a notice (the one in the bell is still right).
    A notice written before the key existed (2026-11-16) is recognised as To-do's keyless one linking to
    the task page (`notifications.delete_keyless_for_urls`); `test_every_todo_notice_has_a_key`
    (`tests/test_wiring_and_ui.py`, AST) fails on a `notifications.notify` call in the app without
    `key=`, so no other To-do notice can be caught by it, and that statement can go once 90 days of
    notification retention have passed. Not a guarantee under concurrency: two job runners delivering
    two reminders of one task in the same minute can each miss the other's notice (rare, cosmetic).
    The delivery history keeps every row.
  - *Email*: `send_reminder_email(reminder_id, fire_token)` (`default` queue, queued on commit by
    `_queue_email`; if queuing raises, it is logged and a `ReminderDelivery` with `note='failed'` is
    recorded, since the reminder is already marked sent) renders `todo/emails/reminder.{txt,html}` (autoescaped HTML; the text
    body has autoescape off; the description through `render_markdown(text, None)`, so no task
    links; an absolute `BASE_URL` link; the due date and time with the zone's name) and sends
    through `apps.core.services.email.send_email` **only to a confirmed address**; the subject is
    `Reminder: <title cut to 80>` and carries nothing else. The delivery row is written by the
    task, either way (`note='unconfirmed'`, or `failed` when every backend failed). The footer says
    "You set this reminder on <task>. Change or remove it on the task page; your default for new
    tasks is in To-do settings.", linking both with absolute `BASE_URL` URLs (the settings only
    change the default for *new* tasks, so it doesn't promise to switch existing reminders off). **The
    dedupe is per firing, not per instant**: it sends nothing when the reminder is gone, the task is
    no longer open, the owner is inactive, the reminder's current `fire_token` is not the one it was
    queued with (it has been claimed again since) or an email row with that token already exists (a
    duplicate run). A reminder armed again therefore emails again, even at the same `fire_at`.
  - `both` does both. There is no rate limit on delivery (the system's own job).
  - **Push** (`_queue_push`): an in-app reminder (`in_app` or `both`) is also pushed to the owner's
    devices, when push is configured and they have at least one `PushSubscription` (no new
    channel: turning push off on the account page is the per-device switch). `push.queue_push` on
    commit (title and body as the in-app notice, `url` the task page, tag `todo-task-<task id>` so a
    newer reminder of the task replaces the older one on the phone, `kind`
    `reminders.PUSH_KIND` = `todo.reminder`) with two buttons, **Complete** and **Snooze**
    (`SNOOZE_BUTTON`: "Snooze 15 min", "Snooze 1 h", "Snooze 8 h", "Snooze 1 day"; Chrome shows two
    at most, an iPhone none: a tap on the notification opens the task, where Postpone is). It is
    recorded as a `ReminderDelivery` with `channel='push'` and `push_id`, the notification's id
    (unique), which is how the answer finds its task: nothing about the task travels in the token.
  - **The answers** (`reminders.answer_push`, registered for `todo.reminder` in `apps.py`; runs in
    `core`'s answer transaction and returns the text the phone shows): the delivery is looked up by
    `push_id` **and** the answering user; a task that is gone ("This task no longer exists."),
    trashed ("This task is in the Trash.") or already completed ("Already completed.") changes
    nothing. **Complete** is `complete_task` (open subtasks too, as the website's confirmed
    Complete does; a repeating task creates its next occurrence and is billed as usual): "Completed."
    or "Completed, with N open subtask(s).". **Snooze** is `reminders.snooze`: the reminder is
    armed again `TodoAccount.snooze_minutes` from now (`fire_at` = `snoozed_until`, `sent_at` null,
    not skipped, failures 0; the task must be open), "Snoozed until 2:30 PM." or, on another day of
    the user's clock, "Snoozed until Thu Oct 29, 12:00 PM." (`snoozed_label`, the public wording). A removed reminder is
    "This reminder was removed.". No rate limit: each push is answered at most once.
  - **A snooze is an instant the user chose**, so `_refresh` leaves a snoozed reminder alone in the
    passes that only move the same due moment (time zone, default due time: no `rearm`), and drops
    the snooze when the due moment itself changes (`rearm`: a new date or time, postpone,
    reschedule overdue). Editing the reminder's time drops it too, and so does delivering it (the
    claim clears `snoozed_until`). The task panel says "Snoozed until ..." for one, and the API's
    reminder has `snoozed_until`, and `skipped` (marked sent without a delivery of its own: too late to
    deliver, i.e. more than an hour past its time or created more than a day late, or folded into the
    single reminder sent when a task left On hold/Blocked; `sent_at` is then when that happened). `GET /api/todo/reminders/history?task=<number>` keeps one task's deliveries
    (by the number copied at delivery, so it works after the task is purged). History rows and
    `skipped` reminders do not map one to one (no row for a reminder created already due, for ones
    folded by a release, or swept while the task was closed/trashed or the owner inactive).
  - **Snooze for** (`TodoAccount.snooze_minutes`, `SnoozeChoice`: 15, 60, 480 or 1440 minutes,
    default 15, `db_default` too) is set on the settings page ("Reminders on your phone", the
    settings form's `snooze_minutes`; a post without it leaves it), `GET|PATCH /api/todo/settings`
    (`snooze_minutes`; another value is a 400 before `TODO_EDIT_USER` is spent) and `inv todo
    settings --snooze 60`. `reminders.clean_snooze` / `set_snooze` are the one check. Migration
    `0010_push_reminders` (`snooze_minutes`, `Reminder.snoozed_until`, `ReminderDelivery.push_id`,
    the `push` delivery channel). Tests: `apps/todo/tests/test_push_reminders.py`.
- **Web.** The task page's panel has a "Reminders" block (so each action answers the whole
  panel): each reminder as `5 minutes before (in-app)` (`describe_offset`: the largest of
  days, hours, minutes that divides evenly; `At time of task` for 0) with the time it fires or
  fired in the user's zone, an inline Edit (amount, unit, channel) and Remove; the "Add reminder"
  row (presets At time of task, 5 min, 15 min, 1 hour, 1 day, 1 week, Custom with amount and unit
  minutes/hours/days) with the channel defaulting to the account's; "Set a due date to add
  reminders." without a date; read-only for a completed task; and the task's last 20 deliveries
  under "History". `POST /todo/<n>/reminders/` (`todo:reminder-add`), `.../reminders/<id>/edit/`
  and `.../delete/`, all `TODO_EDIT_USER`, 422 into `#reminder-msg`, a task or reminder that isn't
  the user's (or a trashed task) a 404. `todo:reminder-history` (`/todo/reminders/history/`, linked
  from Settings and the task page): every delivery of the user, 50 per page, newest first, each
  showing `#task_number` and `task_title`, linking to the task while it exists and "task deleted"
  after. Rows show a bell for a task with reminders (`with_reminder_flags`, an `Exists`
  annotation added in `views.lists.decorate`). Settings: the "Default reminder" (no reminder, or an
  amount and a unit) and "Default channel" join the due-time form (one `SettingsForm`; a post
  without `default_reminder_mode` leaves the reminder default alone, and both settings are saved
  together or not at all).
- **Admin.** Read-only `ReminderAdmin` and `ReminderDeliveryAdmin`.
- **Tests.** `apps/todo/tests/test_reminders.py` (the fire time across zones and a clock change,
  defaults for each source, the rules, rescheduling on every trigger including a zone change,
  carrying over, re-arming, a real Chicago clock change for day and hour offsets, delivery, the
  claim, the skips, the stale window, email and its dedupe, failure logging, the job, the admin, the
  index, the pages and 404s, the history and the settings) and TODO-21 in `tests_e2e/ai/todo.md`.

#### AI date parsing

Issue #183. As the user types "pay rent every month on the 1st at 9am" the task form shows a chip
("Sun 1 Nov, 09:00 · Every month on the 1st"); accepting it fills the date, time and repeat and
strips those words from the title. The model is the one Receipts uses, through a client factory
shared in `core`.

- **Shared client** (`apps/core/services/ai.py`, tests in `apps/core/tests/test_ai.py`):
  `is_configured()` (`OPENAI_API_KEY` set), `build_openai_client(*, timeout, max_retries)` (an
  `openai.OpenAI` for `OPENAI_BASE_URL` / `OPENAI_API_KEY`, imported inside the function) and
  `unwrap_json(raw)` (one code fence, a one-item list and a JSON string around the object, then
  `json.loads`; raises `json.JSONDecodeError`, and returns whatever JSON it finds, unvalidated).
  Receipts' `OpenAIReceiptClient` and `ai._parse` call them (it keeps its own error types, its
  logging of a failed reply and `is_configured`, which also needs the model); its behaviour and
  tests did not change. Products may not import each other, so only this much is shared: the prompt,
  the pydantic model, the errors and the process-wide client are each product's own.
- **Settings.** `OPENAI_TODO_MODEL` (`os.getenv('OPENAI_TODO_MODEL') or OPENAI_RECEIPTS_MODEL`),
  `TODO_AI_TIMEOUT_SECONDS` (6: someone is waiting, and a late answer is worth nothing) and
  `TODO_AI_MAX_RETRIES` (0). They are short because the call holds a **sync gunicorn worker** (3 per
  container, 30 s `timeout`) for as long as it lasts: a 15 s timeout with a retry could outlast the
  worker timeout, get the worker SIGKILLed (taking its scheduler thread down mid-job, whose lease
  then stays held) and, with three people typing while the provider is slow, stop the whole site
  from answering. **Not** in
  the prod required-secrets check: without a key the feature is simply off (no chip, no error).
  `apps.todo.checks` warns `todo.W001` when a key is set but no model resolves (a Warning, never an
  Error: `migrate` runs the checks). `.env.example` documents `OPENAI_TODO_MODEL`.
- **Parser** (`services/parsing.py`; no migration, nothing is stored). `AIClient.parse(ParseRequest)
  -> ParsedTitle`; `OpenAITitleParser` implements it; `get_client()` / `set_client()` are
  process-wide like Receipts' (`PermanentAIError` when the key or model is missing; tests use the
  autouse `FakeTitleParser` of `apps/todo/tests/fakes.py`, installed by the `fake_title_parser`
  fixture in `apps/todo/tests/conftest.py`, so the suite never reaches the network).
  `ParseRequest` is the title, the user's local `today` and its `weekday`, the `timezone` name, the
  `default_time` (the account's default due time) and `now_local`. `ParsedTitle` (pydantic,
  `extra='ignore'`) is `has_date`, `clean_title`, `due_date`, `due_time`, `rrule`, `matched_text`
  and `confidence`, and re-validates what the model said: an unreadable date or time is dropped, a
  `due_date` before 2000 or more than 10 years after the user's today is dropped, `due_time` is
  rounded to the minute, an `rrule` that `recurrence.parse_rule` refuses is **dropped, not an
  error** (and an accepted one is stored canonical), a rule with no date gets
  `recurrence.first_date`, a time without a date is dropped (unless it is `time_only`, below), `has_date` ends up false when nothing
  usable is left, `clean_title` has its whitespace collapsed and falls back to the original title
  when empty (the title and the user's today go in as pydantic validation context), `confidence` is
  clamped (a reply without one counts as 0, so it shows no chip). `_SYSTEM_PROMPT` tells the model today's date and weekday, the zone, the time now and
  the default time, to extract only what is written, to leave `due_time` null unless a time is
  written, to express repeats with only `FREQ`, `INTERVAL`, `BYDAY`, `BYMONTHDAY`, `BYMONTH`,
  `COUNT` and `UNTIL`, and never to invent a date; the title goes in the user message as data. The
  call is `chat.completions.create(model=OPENAI_TODO_MODEL, temperature=0, max_tokens=300,
  response_format=json_schema from ParsedTitle with every field `required`, strict=False)`. (Required matters: with the optional ones left out the real model dropped `confidence` from every reply, so no title got a chip.) Any exception (timeout, HTTP error,
  bad JSON, validation) is raised as `ParseUnavailable`; a reply that fails validation is logged
  at warning level as its **length and a short SHA-256 prefix, never any of its text** (it echoes
  the user's task title), and the exception raised carries only the error's type name
  (`from None`, since pydantic's message holds the values). `looks_dated(title)` is the cheap pre-check: a digit or one of
  `DATE_WORDS` (English and Portuguese words, compared accent- and case-insensitively through
  `normalize_for_search`), else no AI call and `has_date=false`; the list only saves calls, the
  model decides what a title means. `parse_title(request, *, charge=None)` ties it together (it
  asks `get_client()` first, so an unconfigured site answers the same whatever the title) and
  applies, in order: the **concurrency limit**, the **rate limits** (`charge`), the call, the
  **confidence** (under `MIN_CONFIDENCE`, 0.5, the answer is "no date" and there is no chip, as
  Receipts sends a doubtful reading to review), **`resolve_when`** and **`safe_title`**.
  **Two readings are worked out by the server, not the model** (the model only says what was
  written): `ParsedTitle.in_minutes` is a time relative to now in minutes or hours ("call dad in 2
  hours", 1 to `MAX_IN_MINUTES`, a year; "in 3 days" stays a `due_date`), which `resolve_when` adds
  to the request's today and `now_local` in its zone, counted in UTC and read back on the user's
  clock (rolls over past midnight, honours a clock change; an unknown zone is UTC); and
  `ParsedTitle.time_only` (only a literal `true`, only with a `due_time` and no `rrule`) is a time of
  day with no date written ("call dad at 2pm"), which `resolve_when` puts **today when that time is
  now or later** on the user's clock (to the minute), **else tomorrow** (at 1 PM, "at 10am" is
  tomorrow at 10:00) -- the model's own `due_date` is ignored for both. A time with no date is
  `time_only` whether or not the model said so (`ParsedTitle._consistent`), and a repeat drops
  `in_minutes` and `time_only` (it has its own first date). **The model's flag is checked against the
  title** (`names_a_day(title)`: today, tonight, a weekday, a month, a numeric date, an ordinal or
  "may 3"; `may`/`mar` alone are not day words): a flagged reading whose title names a day and
  that has a `due_date` keeps the model's date ("tomorrow at 10am"), and an unflagged reading that puts
  a time already past on today, with no day named, goes to tomorrow. A date the user wrote ("today
  at 10am") is kept as read, even when it has passed. The zone comes from
  `accounts.services.timezones.zone_named` (`user_tz` is that over a user). **A relative reading is
  right for the moment it was read**: the web endpoint adds `relative: true`, and `title_parse.js`
  moves the date and time on by the whole minutes the chip has been showing (the browser's own
  clock, wall-clock fields, so a clock change inside those minutes is ignored; the chip's label stays
  as it was read) when Accept, or a submit, applies it. The JWT API's `POST /parse`
  carries the same `relative` flag (a minor bump of `docs/openapi.yml`), for a client that shows a
  reading before applying it; `POST /tasks` applies the reading at once, so needs none. `DATE_WORDS` includes `hour`,
  `minute` and their short forms (`hr`, `min`, Portuguese `hora`, `minuto`), so "in an hour" reaches
  the model. `chip_text` builds the
  label in the user's formats: `Today`, `Tomorrow`, `Mon 11/03` within the next 6 days, else `11/03`
  (`11/03/2027` for another year), `, 9:00 AM` when timed and ` · <describe(rrule)>` when repeating.
  **The model is told how the user writes numeric dates** (issue #245): `ParseRequest.formats` (the
  user's `DisplayFormats`, filled by the web endpoint, `POST /api/todo/parse`, `parse_title` on `POST
  /api/todo/tasks` and email intake) puts one line in `_SYSTEM_PROMPT` (`DATE_ORDER_RULES`: "month
  first: 5/11 is May 11" or "day first: 5/11 is 5 November"), and the chip, the endpoint's `label` and
  `rrule_text` are written in those formats explicitly on the web (`POST /todo/parse/`). **That hint is
  about *reading* the title; what is *written back* is separate** (`ParseRequest.wording`, `None` = in
  `formats`): the JWT API (`POST /api/todo/parse`, `parsed.label` of `POST /api/todo/tasks`) sets
  `wording=PUBLIC`, so every API text field -- chip `label`, `rrule_text`, a task's
  `recurrence.rrule_text`, a saved filter's `summary` -- is the same public wording (`Sun Nov 1, 6:30
  PM`, `Every year on March 3`) for every client, whatever the account's formats. Receipts' extraction
  prompt is untouched.
  - **Concurrency.** `parsing._slot` is a module-level `threading.BoundedSemaphore(1)`, taken
    **without waiting** around the model call. A request that finds it taken gets `ParseBusy` (a
    `ParseUnavailable`) without the model being called and without spending any rate limit; the
    endpoint answers it like a transient failure. It bounds a process to one open call; with sync
    workers a worker serves one request at a time anyway, so there the real bound is the 6 s timeout
    with no retries, and the semaphore is what keeps a threaded server (`runserver`, a `gthread`
    deployment) from piling calls up.
  - **`safe_title`.** The model's `clean_title` is free text that Accept writes into the title
    input (where `maxlength` does not stop a script), so it is used only when it is no longer than
    the original, within `TITLE_MAX`, has a word and every word of it (compared through
    `normalize_for_search`: case, accents and punctuation ignored) is in the original. Anything else
    (rewritten, extended, injected, empty) keeps the original title. `matched_text`, which is only a
    tooltip, is kept only when it is a substring of the title (case-insensitive).
- **Endpoint** (`views/parse.py`): `POST /todo/parse/` (`todo:parse`), `@login_required`, CSRF
  protected, JSON in and out (like the upload views of Receipts). Body `{"title": ...}` (whitespace
  collapsed; empty or over `TITLE_MAX` is a 422 `{"detail": ...}` that charges nothing). Answers 200
  `{"available": true, "has_date", "clean_title", "due_date", "due_time", "rrule", "rrule_text",
  "matched_text", "label"}`; `{"available": false}` when the AI is not configured (permanent: the
  page stops asking); or `{"available": true, "has_date": false, "retry": true}` when the call
  failed or the process is busy (transient: the page backs off). **Two rate limits, both on the
  per-user key and checked together** (the project's two-rule pattern, like `SIGNUP_EXISTING_EMAIL`
  and `_DAY`): `TODO_PARSE_USER` (60/min, a person typing never gets near it) and
  `TODO_PARSE_USER_DAY` (500/day, the ceiling on what a script can make the AI bill, since the call
  is free to the user). The view **peeks both** first (over either: 429 JSON through
  `ratelimit.json_response`, `Retry-After` of the longer wait) and **hits both only inside
  `parse_title`'s `charge` callback**, right before the model is called with the slot taken. So a
  title with no date in it (no call), an unconfigured site, a busy process and a refused request
  spend nothing, while a call that then fails or times out is charged. It saves nothing and spends
  no credits: the AI call is not charged on its own, a task has its price. The server never
  re-parses; the form posts the explicit `due_date`, `due_time`, `rrule` and `recurrence_mode`.
- **The chip** (`static/todo/js/title_parse.js`, `partials/parse_chip.html`, in `task_form.html`):
  a `data-title-parse` container around a text input (`data-parse-input`) and the chip
  (`data-parse-chip`). On `input`, the chip is hidden at once, and after a 600 ms pause, only when
  the text changed and has at least 3 characters, it is posted (an in-flight request is aborted by
  new input, `AbortController`). With `has_date` the chip shows the label (tooltip: `matched_text`)
  with Accept and Dismiss. **Accept** writes `due_date`, then `due_time` and the repeat **only when
  the reply has them** (a title without a time or a repeat leaves the form's own alone; the repeat
  goes through the Alpine component's `setRule`, `recurrence.js`, so its popover and label follow;
  the mode stays what the form has), replaces the title with `clean_title` and hides the chip.
  **This is a deliberate deviation from the issue**, which says Accept writes `due_date`,
  `due_time` and `rrule`: accepting "tomorrow" after picking 18:00 by hand, or typing it into the
  date box of a repeating task, should move the date, not silently drop the time or stop the repeat.
  To keep the chip honest it **says what stays**: when the form already has a time the reply lacks,
  or a repeat the reply lacks, the label gets ` (time kept)`, ` (repeat kept)` or ` (time and repeat
  kept)` (`labelFor` in the script; it follows the form if it changes while the chip is up).
  **Dismiss** hides it and remembers that text (not parsed again; other text is). **Submitting the
  form with the chip showing accepts it first** (a capture-phase `submit` listener on the form, so
  it runs before htmx reads the fields; the user typed a date and expects the task to have it --
  before, the task was created undated with the date words still in its title); a dismissed chip,
  or text whose answer has not arrived yet (submitted within the 600 ms pause plus the model's
  latency), is sent as typed. Accept also writes the hidden `rrule` input directly, because the
  Alpine `:value` binding only refreshes on a later microtask. The chip is keyboard-reachable: Tab to its buttons, Enter on
  the focused chip accepts, Escape dismisses. The task page's details form has the same script
  on an "Or type a date" box (`data-mode="date"`): `clean_title` is ignored, only the date fields
  are applied, the box is emptied, Enter reads it at once and "No date found." is its answer for
  nothing. **Failure handling** (`title_parse.js`): `available: false` (not configured) stops the
  script for the rest of the page load; a transient failure (`retry: true`, a non-2xx answer other
  than 429, a network error) only **backs off**: nothing is asked for 60 s, then the text then in
  the box is asked about; a 429 with a `Retry-After` up to 60 s is waited out silently, and a longer
  one (the daily limit) stops the script for the page, silently, like `available: false`. Neither
  shows any message. A text is marked **handled** (not asked again) only once its answer was
  applied, after the "user kept typing" check, so editing back to a text that never got an answer
  asks again. Each box gets `data-parse-ready="1"` once all its listeners are in place (the
  script is `defer` and wires from `htmx.onLoad`), which the browser tests wait for before typing.
- **Tests.** `apps/todo/tests/test_parsing.py` (the pre-check, `ParsedTitle`, the prompt, the
  OpenAI call with `openai.OpenAI` mocked, the failure paths, the chip text, the endpoint, rate
  limits, the concurrency slot, `safe_title`, confidence, log content and the page wiring),
  `apps/core/tests/test_ai.py`, and the Playwright `tests_e2e/test_todo_parse.py` (accept,
  dismiss/Escape, submit with the chip showing (applies it) or dismissed (as typed), the date box, the "kept" wording) on the shared e2e
  server, whose `receipts_e2e.E2EConfig.ready` installs a `FakeTitleParser` that understands five
  titles (`tests_e2e/todo_fakes.py`).

#### Search and saved filters

Issue #181 (`services/search.py`, `services/filters.py`, `services/saved_filters.py`,
`models/saved_filter.py`, `views/search.py`, `views/filters.py`, migration `0006_saved_filters`).

- **Shared machinery** (issue #260): the model-agnostic parts of this section -- the query language
  (`prepare_query`, `PreparedQuery`, `glob_to_regex`, `normalize_glob`, the unsupported-syntax check,
  `lower_literals`, `to_postgres`), `search_guard`, `make_snippet`, `snippet_regex`, the limits and the
  four messages -- live in `apps.core.search` (tests: `apps/core/tests/test_search.py`).
  `apps/todo/services/search.py` imports and re-exports the same names, so nothing in To-do changed;
  what names `Task`, `Comment` or `User` (the queryset, `attach_matches`, paging, `Narrowing`) stays
  there. A test that patches the PostgreSQL branch patches `apps.core.search.connection`. Notes (#260, PR 5)
  builds on the same module (see "Notes" > "Search and saved filters").
- **What is searched.** Three stored, normalised copies (`apps.core.markdown.normalize_for_search`: NFKD,
  accents stripped, case folded, punctuation turned into spaces, formatting gone): `Task.title_text`,
  `Task.description_text` and `Comment.body_text` (empty for a deleted comment, rebuilt on an edit or a
  restore). **Not searched:** deleted comments, comment revisions (they have no search column), tasks in the
  Trash, other users' tasks; completed tasks only with `include_completed`. A query is normalised the same
  way, so `Cão`, `cao` and `Pay the RENT!` find what they should. **The task number too:** a glob query
  that is only a number (`1000` or `#1000`, ASCII digits, up to 9; `PreparedQuery.number`) also matches the
  task with exactly that number (`search_condition(pattern, number)`, so `filters.FilterParams.condition`
  and the saved-filter counts do as well), next to everything whose text contains it. It is an exact
  match (`100` does not find #1000), not applied to wildcards, text around it or regex mode, and a task
  found only by its number has no snippet.
- **Glob (the default) and regex.** `prepare_query(q, mode)` validates and compiles. In glob mode the query goes
  through `normalize_glob` (`normalize_for_search` except `*` and `?`, which stay wildcards; a separator next
  to a wildcard keeps one space, so `pay *` still means "pay", a space, anything; **a run of `*` is
  collapsed into one** before `glob_to_regex`, so `a*****b` can't make a backtracking-heavy `.*.*.*...`),
  then `glob_to_regex` (`re.escape`, then `\*` -> `.*`, `\?` -> `.`). The pattern is **unanchored**: no wildcard
  is a substring match (`rent` finds `parent`). A query wrapped in slashes (`/.../`, at least one character
  between) is a regex whatever `mode` says; in regex mode the pattern is used as written **except that its
  literal characters are lower-cased** (`lower_literals`: the text it meets is lower-case, so `/Rent/` finds
  "rent"; safe because only an escape's letter is case-sensitive -- `\D` is not `\d` -- and escapes are copied
  untouched; a character whose lower case isn't one character is kept). It is still matched against the
  *normalised* text (no accents, punctuation as spaces); the help popover says both. `q` is at most `MAX_QUERY_CHARS` (200;
  `'The pattern is too long.'` in either mode: the slashes of `/.../` don't count). Refusals are
  `ValidationError`s: empty after normalisation `'Type something to search for.'` (a lone `*` is not empty),
  an invalid regex, a backreference (`\1`..`\9`, `(?P=name)`, `(?(1)..)`) or a lookaround (`(?=`, `(?!`,
  `(?<=`, `(?<!`), or Python-only syntax PostgreSQL's engine rejects -- atomic groups `(?>...)`, possessive
  quantifiers (`a*+`, `a++`, `a?+`, `a{2}+`), named groups `(?P<n>...)`, `\N{...}` -- is refused with
  `'Invalid regular expression.'` rather than the database's "took too long or is not valid" (the dialect is
  what Python's `re` and PostgreSQL's engine share; found by scanning with escapes skipped and bracket
  expressions read as such -- a `]` first in a class is a literal -- so `\\1` and `[(?=]` are fine).
  Nested quantifiers are not detected statically. **`\b` and `\B` are translated to `\y` and `\Y` for PostgreSQL only** (`to_postgres`,
  `PreparedQuery.db_pattern`; in PostgreSQL `\b` is a backspace; a `]` first in a bracket expression, `[]a]` or
  `[^]a]`, is a literal and doesn't end it); the snippets use Python's own pattern.
- **The query** (`search_queryset`): the user's non-trashed tasks, `title_text__regex` OR `description_text__regex`
  OR an `Exists` over the user's non-deleted comments with `body_text__regex`. `__regex`, never `__iregex`
  (`~` on PostgreSQL, a Python `REGEXP` function on SQLite, which has no timeout); the pattern is always a
  parameter. **Judgement call:** the issue wrote the comments as a join with `.distinct()`; an `Exists` is the
  same set without repeating a task per matching comment and without multiplying the subtask counts a list
  annotates (the labels filter is an `Exists` on the through table for the same reason).
- **The timeout** (`search_guard`, a context manager every evaluation of a search runs in): on PostgreSQL
  (`connection.vendor`) a `transaction.atomic()` with `SET LOCAL statement_timeout = '1000'`; an
  `OperationalError` whose message contains `statement timeout`, or a `DataError` (a pattern the server
  rejects), becomes `'That search took too long or is not a valid pattern. Simplify it and try again.'`;
  any other `OperationalError` propagates. `search_queryset` / `filter_tasks` validate when called but run
  when evaluated, so callers evaluate inside the guard (`paginate`, `attach_matches` and the counts do).
  **`SET LOCAL` lasts until the outermost transaction ends**, and releasing a savepoint keeps it, so a guard
  nested in someone's `atomic()` would leave a 1 s limit on everything after it. The guard therefore never
  assumes it is outermost: it reads the value it replaces (`SELECT current_setting('statement_timeout')`) and,
  before leaving *normally*, puts it back with `set_config('statement_timeout', previous, true)` (also local),
  in the same savepoint. When it leaves with an error the savepoint/transaction is rolled back, which reverts
  a `SET LOCAL` made inside it (so nothing is restored by hand, and a restore could not run in an aborted
  transaction anyway). Chosen over asserting `not connection.in_atomic_block`, which would also trip under
  pytest-django's wrapper transaction and would forbid a legitimate caller. Tested with a mocked PostgreSQL
  connection (the statements issued, nested in an `atomic()`, after an error).
- **The snippet pass is bounded** (review of #196: **the database's engine does not protect Python's**.
  PostgreSQL's matcher answers `a.*a.*a.*a.*c` -- the glob `a*a*a*a*c` -- or `(a|aa)+$` at once, so the 1 s
  timeout never fires, while Python's backtracking `re` spent minutes on the same 500-character title; the
  title can be a task's own text, up to `TITLE_MAX`, and gunicorn's 30 s worker timeout is the only other
  bound, with 60 searches a minute allowed per user). Snippets therefore use the third-party **`regex`
  package** (a runtime dependency, used here only), whose `Pattern.search(text, timeout=...)` raises
  `TimeoutError`: the same Python-dialect pattern, compiled with `search.snippet_regex` (a pattern it can't
  compile means no snippets). **One time budget for the page**, `SNIPPET_TIME_BUDGET` (0.2 s) from the moment
  `attach_matches` starts; each search gets what is left as its `timeout`; **the first timeout, or a spent
  budget, ends the snippets: the remaining rows are still listed, without a snippet or a field** (they match;
  only the highlight is missing). **Only the field the database said matched is scanned**: `_matched_texts`
  asks the database, for the page's rows only and under the search guard, which of title and description
  matched (a `Q(...__regex)` annotation each), and then, for the tasks that matched in neither, for the
  **first matching non-deleted comment** (a `Subquery` ordered by `created_at`, `Substr`-ed to the scan cap)
  -- one query for them all, never the bodies of every comment of the page. A title that did not match is
  never read, however hostile. **At most `SNIPPET_SCAN_MAX` (5,000) normalised characters of a field** are
  scanned (a match beyond them is listed without a snippet). If the database refuses those queries (a
  timeout) the page has no snippets. The other places a user's pattern meets Python's `re` -- `re.compile` in
  `prepare_query`, `_has_unsupported_syntax`, `lower_literals`, `to_postgres`, `normalize_glob` -- compile or
  scan the (at most 200-character) pattern once, linearly; nothing there *matches* user text. **SQLite's
  `REGEXP` is Python's `re` too, so the development/test database has no bound inside the query** (it is not
  a deployment target); the regression tests (`TestSnippetBounds`) stand in PostgreSQL's linear-time answers
  for the three hostile patterns (`a.*a.*a.*a.*c` against a 500-`a` title whose short description matches,
  `(a+)+b`, `(a|aa)+$` against a field that matches and backtracks) by replacing SQLite's `regexp` function
  and assert they finish in a couple of seconds with the row returned (and no snippet where the matching field
  is the hostile one).
- **Results.** `order_results`: the foundation's sort (`FilterParams.sort`), completed tasks after open ones
  (a `Case` prepended to the order), 50 per page (`paginate`: a `Paginator` on the ordered query, then the
  page's rows re-loaded through the lists' `decorate` so counts, labels and parent are there). Each task
  carries `search_field` (`title`, `description`, `comment`, or `''`) and `search_snippet`: the first of
  title, description and the first matching non-deleted comment (oldest first) the `regex`-compiled pattern
  finds in, within the budget above, computed in Python on the **normalised** text, `SNIPPET_CONTEXT` (60) characters either side, the match in `<mark>`
  (at most 100 characters of a long match; everything escaped), shown as "Title: ... rent ..." under the
  row and labelled "matches shown without accents or formatting". `search_tasks(user, *, q, mode,
  include_completed, filters, page, decorate)` is the issue's function (the explicit `q`, `mode` and
  `include_completed` win over the filters' own); `filters.filter_page(user, params)` is the same for a
  `FilterParams`.
- **Structured filters** (`FilterParams`, frozen): `q`, `mode`, `include_completed`, `priorities` (a subset of
  0..3, any of them), `states` and `resolution` (issue #272, see "States and resolutions"), `labels` (the user's ids sorted, and `none`; **any of them**), `date_range` (`any`,
  `overdue` (open, before today), `today`, `next_7_days` / `next_30_days` (**today through today + N**,
  inclusive, overdue left out), `no_date`, `custom` with `date_from` / `date_to`, either open-ended; presets
  are resolved against `user_today` on every run, so a saved "Next 7 days" stays relative) and `sort`.
  `from_query` / `from_dict` (`parse_filter_params(query, user)` also drops label ids that aren't the user's)
  read **leniently** (bad values dropped; lists accept repeats and commas; dates without a range mean
  `custom`, an explicit `date_range=any` wins over dates), `to_query()` writes the canonical query (defaults
  left out, lists sorted; the canonical URL is `/todo/search/?<to_query()>`), `to_dict()` the full dict a
  `SavedFilter` stores. `has_criteria` is text, priorities, labels or a date range: the sort and the completed
  switch alone select nothing. `filter_tasks(user, params)` is the queryset (open tasks without `q`;
  `ordered=False` for counting); `describe_params(params, names)` the summary
  (`priority 1 · @home · next 7 days · "rent*"`).
- **Saved filters.** `SavedFilter` (UUID id, `user` with `related_name='todo_saved_filters'`, `name` 50 unique
  per user ignoring case, `params` JSON, `position`, `created_at`): `save()` stores `params` in its canonical
  form (parsed back through `FilterParams`) and `clean()` refuses one that isn't. Services: `save_filter`
  (name cleaned and unique, `MAX_SAVED_FILTERS` = 50 per user under the user's `TodoAccount` row lock, the search
  text validated, labels that aren't the user's dropped), `rename_filter`, `update_filter_params`,
  `delete_filter`, `reorder_filters(user, ids)`. Params are re-read leniently with the user's labels, so **a
  label deleted later simply drops out of the filter** (no cleanup hook in `delete_label`); so that this is
  not a silent surprise (a filter whose only criterion was the label then selects every open task) the
  filter's page and its row on the filters list say that N labels it used were deleted
  (`saved_filters.dropped_label_count`, `FilterRow.dropped_labels`; the notice goes when the filter is
  updated). Counts:
  `open_task_counts(user, {key: params})` counts the open tasks several filters select **in one query** -- one
  conditional `Count('pk', filter=params.condition(user))` per filter over the user's open tasks (completed
  never counted), under a single `search_guard` -- and gives `None` for a filter whose search can't run (an
  invalid pattern) and, **when the one query times out or the server rejects a pattern, `None` for every
  filter** (shown as a dash) rather than one timeout each; `filter_counts(user, filters)` keys it by filter id,
  `open_task_count` is the one-filter form. `FilterParams.condition(user)` / `structured_condition` are the
  filters as one `Q` (`narrow` is `queryset.filter(structured_condition)`), `search.search_condition` the
  text part. `filter_rows(user, filters)` (the filters page) is params + summary, with no count;
  `sidebar_filters(user)` is up to 20 `SavedFilter`s and how many more.
- **Web.** The search box (`q` with `autocomplete="off"`, **Regex** = `mode=regex`, **Include closed** (`include_completed`), a `?`
  help popover) is above the menu in `todo/layout.html` (so at the top on phones) and the sidebar lists
  "Filters" below it with "and N more"; both come from `render_page`. **The counts are not part of the
  render** (review of #196: up to 20 counts, each its own regex scan, on every To-do page and 50 on the
  filters page): the sidebar renders an empty `#side-count-<id>` slot per filter and a hidden element that
  `hx-get`s `GET /todo/filters/counts/` (`todo:filter-counts`, `hx-trigger="load"`, `hx-swap="none"`), whose
  response is out-of-band `<span hx-swap-oob>`s for the slots -- the sidebar's first 20, and with `?scope=all`
  also `#page-count-<id>` for every row of the filters page, whose list is the one that asks (once; the
  sidebar's own request is left out on that page, and the re-rendered list after a rename asks again). One
  query for all of them, `204` for a user with no filters, a dash (with a screen-reader "count not
  available") for a count that is `None`. `GET /todo/search/`
  (`todo:search`) is the page: the form, the filter bar and `#search-results`; every change `hx-get`s
  `/todo/search/list/` (`todo:search-list`; opened directly it redirects to the page) whose `HX-Push-Url` is the
  canonical page URL; a refusal is a 422 line in `#search-msg` (a full page with status 422, or the partial
  retargeted). Nothing selected (no criteria) runs no query and spends no budget. The results use
  `task_row.html` with `view='search'` (`belongs` keeps a completed row; `_view_of` accepts it). "Save as
  filter" is a small Alpine dialog posting the canonical params as hidden inputs to `POST /todo/filters/`
  (`todo:filters`, which is also the filters page on GET): success is a flash message and `HX-Redirect` to
  `/todo/filters/<id>/` (`todo:filter`), a refusal a 422 in `#filter-save-msg`. A filter's page is the search
  page headed by its name with the filter's params applied (any filter key in the query string, `sort`
  included, means "edited": `sort` is written into every URL pushed there so that clearing everything isn't
  read as "as saved"); **Update filter** (`POST .../update/`) appears when the params differ from the saved
  ones; a filter shown as saved always runs, even if its label was deleted and it now selects "all open
  tasks". `/todo/filters/` lists them (summary, count, inline rename `.../rename/`, delete through
  `confirmModal` `.../delete/`, drag to reorder `filters/reorder/` with SortableJS and the shared `tasks.js`).
  Another user's filter is a 404.
- **Rate limits.** `TODO_SEARCH_USER` (60 per minute) is charged by the search page, its list partial and a
  filter's page, **before** the query, only when one runs (a refused pattern still spends it), and by
  **`GET /todo/filters/counts/`, once per call whatever the number of filters** (so each To-do page load
  spends one while the user has saved filters; over the limit the counts are dashes, with no query, never an
  error). The pages themselves, the filters page included, spend nothing. The filter mutations (save, rename,
  update, delete, reorder) spend `TODO_EDIT_USER`; `reorder` refuses more than `MAX_SAVED_FILTERS` ids (422
  for htmx, before any query).
- **Admin.** Read-only `SavedFilterAdmin`. **Tests.** `test_search.py` (`glob_to_regex`, normalisation,
  refusals, what is and isn't searched, snippets and their bounds (`TestSnippetBounds`), the PostgreSQL branch with
  `search.connection` replaced by a mock (the guard's statements, nested in an `atomic()`, after an error) and
  the SQLite branch for real, `FilterParams` parsing and applying, the views, the search rate limit),
  `test_saved_filters.py` (model, services, the one-query counts and their timeout, the pages and endpoints, the
  counts endpoint, 404s, the sidebar, rate limits, admin), TODO-22 and TODO-23 in `tests_e2e/ai/todo.md`.

#### Email intake

Issue #186 (`models/inbox.py`, `services/inbound.py`, `views/inbox.py`, `jobs.py`,
`management/commands/todo_ingest_eml.py`, migration `0007_email_intake`). Each user has an address
`todo+<code>@ziptrigo.com`; the subject becomes the title, the body the description, the email's
attachments the task's attachments, and the AI reads a due date from the subject. It is Receipts'
intake ("Receipts" > "Email intake": SES to S3, a poller, claim and lease, parked failures) for the
`todo/inbound/` prefix, on the mail code shared in `apps.core.services.mail` ("Mail parsing"); read
`services/inbound.py`'s module docstring for the long version.

- **Settings and storage.** `TODO_INBOUND_ADDRESS` (`todo@ziptrigo.com`, `todo-staging@...` on
  staging; **not** a required prod secret: it has a default; the bucket and the `TODO_AWS_*` keys it
  uses are the attachments' and already required). `services/storage.py`: `INBOUND_PREFIX =
  'todo/inbound/'` (where SES drops messages; the SES rule, the prefix's lifecycle expiry and the IAM
  scope are the `infra` repo, issue #185, not done when this was written), `FAILED_PREFIX =
  'todo/failed/'`, `failed_key_for`. `TODO_REGENERATE_USER` is `(5, 3600)`.
- **Models** (`models/inbox.py`). `InboxCode` (FK `account` -> `TodoAccount`, `related_name='codes'`;
  8 characters from Receipts' alphabet without look-alikes; `active`, `retired_at`; `code` unique
  across all rows, retired ones kept forever; a partial unique constraint allows one active per
  account; `InboxCode.issue(account)`). `TodoAccount.sender_allowlist` (JSON list, `db_default=[]`).
  `InboundMessage` (one row per S3 object; `status` `pending`/`done`/`failed`, `attempts` as claim
  token, `next_attempt_at` lease/retry time, `queued_at`, `failed_key`, `last_error`) and
  `InboundEmail` (one per matched recipient: `user` with `related_name='todo_inbound_emails'` --
  Receipts' is `inbound_emails` --, `recipient`, `from_address`, `envelope_sender`, `subject`,
  `received_at`, `sender_authenticated`, `status`, `note`, `task` FK `SET_NULL`; unique on
  `(message, recipient)`). `sender_authenticated` is whether SES authenticated the **From** address
  (`Verdicts.vouches_for` with only that address listed: DMARC for its domain, else an aligned DKIM
  signature, or SPF when it is also the envelope sender), recorded even with an empty allowlist,
  which accepts anyone. `Task.email_from` / `Task.email_from_authenticated` (real columns, with
  `db_default`s) copy the From address and that result onto a task made from an email, so the task
  page needs no lookup of the email.
  `InboundEmail.status`: `accepted`, `rejected_sender`, `rejected_spam`, `rejected_virus`,
  `rejected_credits`, `rejected_too_large` (files), `rejected_task_limit` (the open-task cap),
  `no_content` (no forwarding-confirmation status, and no
  `.eml` copy is stored). `TodoSettings.max_inbound_rows_per_day` (500, with a `db_default` too: the
  #102 lesson). The model names are the same as Receipts' (another app label), so a test that looks
  a permission up by codename (`view_inboundmessage`) filters by `content_type__app_label`.
- **Polling and retries** (`poll`, `ingest_message` on the `default` queue -- a To-do task, no new
  worker --, `ingest`, `reset_message_for_retry`, `purge_done_messages`): exactly Receipts'
  (`CLAIM_LEASE` 10 min, `MAX_ATTEMPTS` 3, `RETRY_BACKOFF` 1 and 5 min, `MAX_RAW_BYTES` 40 MB, a
  failed message's object parked under `todo/failed/`, `DONE_MESSAGE_RETENTION` 30 days, which must
  stay well above the 14-day expiry the infra repo puts on `todo/inbound/`). Jobs (`apps.py`):
  `todo.poll_inbound` (every minute, lease 2 min) and `todo.purge_inbound_messages` (daily); both let
  errors propagate to `ScheduledJob.last_error`.
- **Per recipient** (an *active* `InboxCode` of an active user; else logged and dropped), in this
  order, the first that applies deciding the status: SES spam `FAIL` -> `rejected_spam`; virus `FAIL`
  -> `rejected_virus`; the allowlist (empty accepts anyone with no authentication; otherwise `From` or
  the envelope sender must match **and** `Verdicts.vouches_for` must authenticate the matching
  address, exactly Receipts' rule and code) -> `rejected_sender`; nothing in it -> `no_content`
  (files that were all over the size limit: `rejected_too_large`); then, **before the AI call and the
  uploads**, a cheap look at the open-task cap -> `rejected_task_limit` ("Too many open tasks.") and
  at the credits and `creation_blocked_at` -> `rejected_credits`; then the task.
- **What becomes the task.** *Title*: the decoded `Subject` through `mime.clean_text(..., TITLE_MAX)`
  with leading `Fwd:`/`Fw:`/`Re:` (any case, repeated) removed; empty -> `(no subject)`. *Description*
  (`inbound.body_text`): the first non-attachment `text/plain` part of the message itself (as Markdown,
  unchanged), else the `text/html` one through `core`'s `html_to_text`, else empty; a message
  forwarded as an attachment is not searched for a body; quoted history is kept; control characters
  are dropped; capped at `DESCRIPTION_MAX`, a cut marked by a final line `…` (the result is still
  within the cap). The decoded body is **sliced right after decoding**, before any copy or clean-up
  (`MAX_TEXT_CHARS` = 2 x `DESCRIPTION_MAX` for `text/plain`, `MAX_HTML_CHARS` for HTML, whose
  markup is most of it), so a 30 MB body costs no more than a small one. *Attachments*: `mime.analyze(allowed_types=None, max_file_bytes=
  max_attachment_bytes, min_inline_image_px=INLINE_IMAGE_MIN_PX (150, `limits.py`), sniff=<inline
  sniffer>, image_dimensions=...)` -- any type, no body chosen, tiny `cid:` images (logos,
  signatures) skipped -- up to `max_attachments_per_task`; each is written with `put_object` at
  `attachment_key(user_id, attachment_id)` (the id a `uuid5` of message, recipient and part, so a
  retry overwrites instead of orphaning) and gets an `Attachment` row created `uploaded=True` with
  `inline_type` sniffed, its SHA-256, and its bytes added to `stored_bytes`. The email's `note` says
  what was left out: `'1 of 3 files skipped: too large'`, `'2 of 3 files skipped: 1 too large, 1 over
  the limit of N per task'`, and for a **frozen** storage account (the task is still created, no file
  is stored) `'files skipped: storage is paused'`. *Due date*: `parsing.parse_title` on the title
  (`looks_dated` first, so a subject with no digit or date word makes no AI call), outside any
  transaction and after the cheap refusals above; the result applied when `has_date`, with
  `clean_title` as the title (and the rule as a repeat); `ParseUnavailable`, `PermanentAIError` (not
  configured), an unexpected error or the user's `TODO_PARSE_USER`/`_DAY` limits (spent through
  `charge`, as on the web) leave the task undated. That is **the same per-user AI budget as the web
  quick add** (deliberately one budget: with an empty allowlist a stranger who knows the address can
  use some of it, and past it the task is just created undated). A date `create_task` refuses is
  dropped rather than losing the task.
- **Creation and billing.** `services.tasks.create_task(user, title=..., description=...,
  source='email', allow_unpaid=False)` -- so it counts toward the free allowance and costs what any
  task does. `InsufficientCreditsError`, or `BLOCKED_MESSAGE` (`creation_blocked_at`), is
  `rejected_credits`: nothing is stored (the uploaded objects are deleted again), and the user is told
  in-app by **one coalesced notice per user**: a fixed text ("Emailed tasks were not created: not
  enough credits", linking to the History tab (`credits_url('history')`); nothing the sender wrote, subject included,
  reaches it) under the stable key `todo_email_credits`, written as `delete_for_key` then `notify`
  in its own savepoint next to the email row (a failing notice is logged, never loses the row), so a
  flood of rejected emails leaves a single, fresh notice and the rows ceiling below still bounds the
  writes. The open-task cap (`TOO_MANY_MESSAGE`) is `rejected_task_limit` with the note "Too many open
  tasks." -- normally from the cheap check before the AI call and the uploads, and from `create_task`
  under its lock when a race gets past it (a rejection, not a failing message).
- **One transaction per recipient.** The objects are uploaded first, outside any transaction; then
  one `atomic()` creates the task, the `InboundEmail` row (so "the row exists" means "done" and a retry
  skips it), the attachment rows and the `stored_bytes`; if it fails the objects are deleted again
  (unless another worker finished the same recipient meanwhile and the row exists). The email id is
  a `uuid5` too.
- **Rows ceiling.** An email that creates no task (every rejection, `no_content`) gets its
  `InboundEmail` row only while the user has fewer than `max_inbound_rows_per_day` rows from the last
  24 hours; else it is only logged. Accepted mail is never dropped by it.
- **Addresses** (`services.accounts`): `inbox_address(code)` / `inbox_address_for(user)`
  (`todo+<code>@<domain of TODO_INBOUND_ADDRESS>`; the first code is issued on first use, since
  accounts predate the intake; two first visits at once re-read the winner's code on the
  constraint's `IntegrityError`), `regenerate_inbox_code(user)` (locks the account row, retires the
  active code, issues a new one; a lost race returns the code that is active, never an error), `update_inbox_settings(user, sender_allowlist=...)` through the shared
  `addresses.parse_allowlist` (errors keyed `sender_allowlist`).
- **Web.** The settings page's "Add tasks by email" section (`templates/todo/settings.html`, outside
  the `#settings-form` that one htmx form re-renders): the address with the shared `copyText`
  component, Regenerate through the shared `confirmModal` (`POST /todo/settings/regenerate/`,
  `todo:regenerate`, `TODO_REGENERATE_USER`, a flash message and a redirect), the accepted senders
  (`POST /todo/settings/inbox/`, `todo:settings-inbox`, Anyone / Only these over a textarea of
  addresses and `*@domain`; a refusal is a 422 retargeted at `#inbox-settings-msg`; spends
  `TODO_EDIT_USER`) and the 20 most recent inbound emails (from, subject, received, outcome, note,
  a link to the task). The task page shows "Created from an email from <from address>" for
  `source='email'` only when SES authenticated that address (`Task.email_from_authenticated`), else
  "Created from an email claiming to be from <from address>" (no lookup: both are on the task).
- **Admin.** `InboundMessageAdmin` (status, attempts, last error; the "retry" action needs
  `todo.change_inboundmessage`, `reset_message_for_retry`), `InboundEmailAdmin`, an `InboxCode` inline
  on `TodoAccountAdmin`, all read-only. `./manage.py todo_ingest_eml file.eml --to
  todo+<code>@ziptrigo.com` runs the real ingest on a local file (uploaded to
  `todo/inbound/local-<uuid>`), like `receipts_ingest_eml`.
- **Tests.** `apps/todo/tests/test_inbound.py` (the decision order; the allowlist with and without
  authentication; subject cleaning; plain and HTML bodies and the cap; attachments stored, skipped over
  size, over the per-task cap and while frozen; `rejected_credits` and its notification; the AI date
  through the fake parser; retries, the lease, parking; the rows ceiling; `poll`; purging; atomicity)
  and `test_inbox_settings.py` (the address functions, the page and endpoints, rate limits, the
  command, jobs, admin). `FakeTodoStorage` gained `put_object`, `get_object_bytes` and `copy_object`.
- **Not verified on real mail** (like Receipts' list in "Known gaps"): a BCC and a Gmail auto-forward;
  and nothing here ran against real SES, which needs the infra side (#185).

#### API and CLI

Issue #187 (`api/`, `schemas/`, `admin/todo.py`; no migration), reshaped by #275 (**version 2 of the
API**, `docs/openapi.yml` 2.0.0, a breaking change cut in one release with no deprecation period: the
Android app is rebuilt from the document). The endpoints, status codes and the shared rate-limit
budgets are listed under "API" above; this is how they are built and what the CLI does with them.

- **Shape.** One module per domain on one `Router` (`api/router.py`, `auth=JWTAuth()`), the
  Receipts API's layout. `api/common.py` holds `mapped_errors()` (`AccountFrozenError` and
  `InsufficientCreditsError` -> 402, any other `ValidationError` -> 400), the lookups
  (`owned_task(request, number)`: a trashed task is returned unless the endpoint asks otherwise,
  and the service it calls says what is allowed on it, so changing or commenting on one is a 400
  with the service's message; `delete-forever` asks for a trashed one and is a 404 otherwise, as the
  web view is) and how a task becomes JSON. Responses are built as dicts (`task_data`) and validated
  by the schema, because a task needs the owner's account (the default due time for `due_at`) and
  one reference resolver for `description_html`, made once per request (`TaskContext`).
  `decorated(queryset)` loads what a task's JSON needs without a query per task: the subtask,
  comment and attachment counts (`services.with_attachment_counts`, new, a subquery like
  `with_comment_counts`), the parent, the repeat rule, the labels, the reminders and the tasks it is
  linked to (`blocked_by` and `blocks`: two more queries for the whole page, `TaskBlocker` rows with the
  other task `select_related` and loaded with `.only(number, title, completed_at, deleted_at)` -- not
  its description -- by `common.linked_tasks`, the per-task fallback too); a test pins the number of queries of a 100-task page with blockers. Routes that are not a task number (`/tasks/reorder`,
  `/labels/reorder`, ...) are registered before the `{number}` / `{id}` ones: a router tries paths
  in the order they were added.
- **`GET /tasks`** is the Today / Upcoming / All / Closed (both resolutions) / Trash pages and the search page in
  one. `view` picks the base set (`dates.today_set`, `upcoming_set`, `open_tasks`, `closed_set`,
  `trash_set`, which the web's list pages use too; `parent=<number>` alone lists that task's subtasks, completed ones too, in the
  user's manual order when they gave one), `FilterParams` the rest (`condition(user)` is the
  structured filters and the search text as one `Q`; the text is validated by `search.prepare_query`
  and evaluated inside `search.search_guard()` like every search). `limit`/`offset` replace the
  pages' 50-row pages, so the web's snippets are not computed. The default order is each page's own
  (`services.dates.order_today` is the Today list in one query: overdue first, then today's in
  `today_position` order once the user ordered it by hand, never the stale position of an overdue
  task; Closed latest first, Trash latest first, else by date); `sort` wins; with `view=all` and
  `include_closed` the closed ones go last (`search.order_results`). A search, or any of the
  structured filters (`state` included), spends `TODO_SEARCH_USER`; a plain list spends nothing, and so does
  `view=closed` with a `resolution`.
- **States, resolutions and the list filters** (#275). A task has `closed_at` (was `completed_at`: when it was
  closed, either resolution; `null` while open), `state` (`todo`, `in_progress`, `on_hold`, `blocked`;
  what an *open* task is doing; **`null` while the task is closed**) and `has_open_blocker` (any
  `blocked_by` entry has `open: true`, computed from the prefetch; true also for an open task the owner
  moved to `in_progress` while a blocker is open) and `resolution` (`done` / `wont_do` for a closed task, `done` also for
  one with none recorded; `null` while open: `api/common.resolution_of`). The query parameters:
  `view` is `today|upcoming|all|closed|trash` (**`completed` is a 400**, like any unknown view),
  `include_closed` (was `include_completed`, which is now a 400 `include_completed: Use include_closed.`,
  read from `request.GET` so it is not in the spec; with `view=all`), `resolution` (`done|wont_do`; a 400 unless
  `view=closed` or `include_closed` with `view=all`; the Closed view narrows through `closed_set`, the
  other through `FilterParams.resolution`, which is why the endpoint applies the condition whenever a
  resolution is given: `has_criteria` does not count it) and `state` (comma list of the four states, a
  400 for another; narrows open tasks only, closed ones are not narrowed; counts as a criterion, so it
  spends `TODO_SEARCH_USER`). **Muted tasks (On hold, Blocked) are not overdue** in the API:
  `date_range=overdue` leaves them out and `POST /tasks/reschedule-overdue` neither moves nor counts them
  (their descriptions say so), while `view=today` lists them (they are due today or earlier).
  Request enums (`state`, `resolution`, `subtasks`) are plain strings in the schemas on purpose
  (`SettableState` etc.: an `enum` in `json_schema_extra` documents the choices for generated clients),
  so a bad value is the service's 400 with its message (`state: Choose To do, In progress or On hold.`;
  `blocked` included, which only blockers set), not ninja's list-valued 422; responses use `Literal`s
  (a real `enum`).
- **Closing and reopening** (`api/tasks.py`). `POST /tasks/{n}/close` takes `{resolution = "done",
  subtasks = "done" | "wont_do" | "leave", note}` (every field optional but the body itself, `{}`, is
  required: ninja answers a bodyless POST with 400) and answers the task: `services.close_task`, so a
  repeating task creates its next occurrence **whichever the resolution**, what the task blocked is freed,
  and open blockers are **not** asked about (the links are kept). `note` is a comment, **only with
  `wont_do`** (a 400 `note: A note can only be added when closing as Won't do.`), and spends
  `TODO_COMMENT_USER` as well as `TODO_EDIT_USER`: both are peeked first (`ratelimit.peek_value`), so a
  refusal spends neither, then both are charged. Everything is checked before any budget is spent (the
  resolution, the subtask choice, the note's length, the Trash). Closing a task that is **already
  closed is a 409** `{"detail": "This task is already closed as Done."}` (`... as Won't do.`), checked
  after the 400s and before any budget: nothing is written, no note is added, nothing is spent
  (`resolution` is never applied to a closed task: that is `/resolution`). The web's behaviour is
  unchanged (the note is kept when the close loses a real race). `POST
  /tasks/{n}/reopen` (`uncomplete_task`: Blocked while a blocker is open, else To do; on an
  open task it answers the task and **spends nothing**; the Trash is a 400 checked before the budget), `POST /tasks/{n}/resolution`
  (`{resolution}`, `set_resolution`: 400 for an open task, `Only a closed task has a resolution to
  change.`; the resolution it already has is answered and spends nothing) and `POST /tasks/{n}/state` (`{state:
  todo|in_progress|on_hold}`, `set_state`: 400 for `blocked`, for a closed task `Reopen the task before
  changing its state.` and the Trash; the state it already has is answered and spends nothing). The others spend
  `TODO_EDIT_USER`, after the checks, and each looks the task up once (`_run`). **`complete` and
  `uncomplete` are removed** but stay as `deprecated` routes answering **410** `{"detail": "This app is
  out of date. Update it to keep using To-do."}` (the router's JWT only, no budget, so an installed
  version 1 app says so instead of failing with a 404); `GET /tasks?view=completed` stays a 400.
- **State and blockers on create and `PATCH`.** `POST /tasks` takes `state` (default `todo`) and
  `blocked_by` (task numbers, at most 20 in the schema, a 422 over it) through `check_new_task` and
  `create_task`; an open blocker makes the task Blocked over the state asked for; a number that isn't the
  caller's or doesn't exist is `blocked_by: There is no task #N.`. `PATCH` takes `state` (never `null`: a
  400; refused for a closed task) and `blocked_by`, which **replaces** the set (`null` and `[]` both
  remove every blocker): `_plan_blockers` computes the difference and does every check that needs no
  write (`tasks_by_numbers`, the cap judged on the **final set** -- `len(numbers)`, and
  `check_add(..., count_links=False)` -- so swapping one of 20 blockers works since the removals run
  first, a Trash task) before
  `TODO_EDIT_USER` is spent; then **one `transaction.atomic()`** runs `update_task`, the
  removals, the additions and last the state, so a late refusal rolls the whole `PATCH` back. **The rule
  for `state` with `blocked_by`** (same words in the endpoint docstring and `TaskUpdateSchema`): when both
  are sent, after the links are written the task is `blocked` if any of its blockers is open (whatever
  `state` says), else it has the requested state (`tasks.settle_state`); `state` alone keeps the links
  (`set_state`). A `state` equal to the task's current one is a no-op, so `state: "blocked"` echoed
  back is accepted when the task is blocked (as a change it is the 400). **A no-op spends nothing**: the
  same `blocked_by`, the same `state` and no other key is answered without `TODO_EDIT_USER`.
- **Blockers** (`api/blockers.py`). `POST /tasks/{n}/blockers` `{number}` makes that task block this one
  and answers this task (200; an existing link is a 200 that spends nothing); `DELETE
  /tasks/{n}/blockers/{blocker_number}` is a 204, idempotent, also for a number that doesn't exist or
  isn't the caller's (so it can't be probed) and spending nothing when there is no link. The refusals are
  `services.blockers`' messages as 400s (`number: There is no task #N.` for an unknown or foreign number,
  never a 404, `number: A task cannot block itself.`, the cycle, the cap of 20, a task in the Trash
  either side: **every refusal is keyed by the input the caller used** -- `number` here, `blocked_by`
  on `POST /tasks` and `PATCH` -- through the `field` argument of `check_add` / `add_blocker`, which
  defaults to the task page's `blocker`); the task in the path that isn't the caller's is the usual 404. `TODO_EDIT_USER` after
  the checks. `TaskRefSchema` (`{number, title, open, trashed}`; `open` is not closed and not trashed)
  lists `blocked_by` (every blocker, closed and trashed ones too) and `blocks` on every task.
- **Activity log** (`api/activity.py`). `GET /tasks/{number}/activity?limit=20&before=<cursor>` answers
  `{results: [{id, kind, text, data, automatic, channel, created_at}], next}` newest first: `limit` is
  clamped to 1-100, `next` is the cursor of the following page (`events.cursor_of`, the time and id of the
  last entry as **base64url without padding**, only `A-Z a-z 0-9 - _`, so it needs no percent-encoding;
  `null` on the last page) to send as `before`, a malformed one (the earlier `time_id` text included) is a
  400 `before: Not a valid cursor.`. `text` is `event_text.describe` under `override(PUBLIC)`, so it is the public wording whatever
  the account's formats (and English); `kind` / `channel` are enums in the spec, `data` the raw snapshot.
  A task in the Trash works, another user's is a 404. **No rate-limit rule** (documented in the
  endpoint), like the web page.
- **Saved filters** (#275) expose everything: `FilterParamsSchema` has `include_closed` (the API's name; the
  stored key stays `include_completed`: `to_params()` and `from_stored()` translate), `resolution`
  (`done|wont_do|null`; a 422 without `include_closed`) and `states` (list of the four states); `params` in
  `FilterSchema` is typed (`FilterParamsSchema`, so the spec documents it), and its `summary` is
  `describe_params(..., PUBLIC)` ("state on hold · including won't do", "including closed"). `PATCH
  /filters/{id}` replaces `params` as a whole, as the website does (the #272 carry-over of hidden keys
  and `FilterParams.to_legacy_dict` / `closed_wording` are gone); the old key `include_completed` is a 422
  (the schema is closed). Re-running the shown `params` through `GET /tasks` (`include_closed`,
  `resolution`, `state`) lists what `GET /filters/{id}/tasks` lists (a test pins it).
  Every filter response (list, create, patch, reorder) also carries **`dropped_labels`** (int): how many
  labels the filter was saved with that have since been deleted, the count the website's notice shows
  ("N labels it used were deleted"; `params.labels` already omits them). It returns to 0 when `params` are
  updated (a rename alone doesn't reset it). Computed from the user's label ids loaded once per request,
  so a list costs the same queries whatever the number of filters (a test pins it).
- **`POST /tasks`.** `source='api'`, billed like any task (the free allowance, then the price;
  `charged_credits` in the answer). `labels` are ids, `parent` a number. `reminders` replaces the
  default reminder `create_task` gave the task, inside one `transaction.atomic()` with the creation,
  so a refused reminder (no date, a duplicate time) creates and charges nothing; omitted keeps the
  default, `[]` means none. **Order of work:** the body is checked (`services.check_new_task`: the
  fields, then the 409, the cap on open tasks, a balance that can't pay -- the very checks email
  intake makes before its AI call -- and the reminders), then `TODO_CREATE_USER` is spent, then the
  title is read, then the task is created: a refused request never calls the model and spends neither
  budget. **`parse_title`** runs the title through `services.parsing.parse_title` (the same request
  and the same two rate limits as the web endpoint, spent through its `charge` callback) and uses what it found for each of the date (with its time) and the repeat
  **unless the body sets it**; the title is replaced by the cleaned one only when everything that was
  read was used. Nothing the AI does can fail the request: not configured, busy, failing, over the
  user's limits or no date found just creates the task as typed. `parsed` in the answer
  (`{applied, label, matched_text, reason}`, `null` when `parse_title` was not asked for) says what
  happened. `POST /parse` is the web endpoint's body exactly (`{available, has_date, ...}`), typed by
  `ParseAnswerSchema` (all fields optional, `exclude_unset`, so each of its three shapes is sent as
  the web sends it). Creation refused because of an unpaid occurrence is a 409 with the numbers of
  the user's unpaid tasks: `services.tasks.TaskCreationBlockedError` (a `ValidationError` subclass,
  as is `TooManyTasksError` for the cap), which `mapped_errors(keep=...)` lets through to the
  endpoint; email intake catches the same classes instead of comparing message text.
- **`PATCH`es** apply `model_dump(exclude_unset=True)`: a key left out is unchanged and an explicit
  `null` clears (`description` to empty, `priority` to none, `labels` to none, `parent` to a
  top-level task, `rrule` to stop repeating; `title` cannot be cleared, a 400; on `PATCH /filters/{id}`
  `name` and `params` cannot be cleared either: an explicit `null` is a 400, and a body with nothing
  in it changes nothing and spends nothing). `PATCH /settings` saves
  the due time, the default reminder and the allowlist in one transaction; `null` there clears
  `default_reminder_minutes` and `sender_allowlist` (accept anyone). Reminders' and comments'
  updates have nothing to clear (`null` there is "unchanged" / invalid).
- **Attachments** follow Receipts' upload API (presigned PUT with the signed `Content-Length` and
  `x-amz-checksum-sha256`; `complete` re-reads the object; a complete for a row that is gone is a 404
  that also deletes the object). `GET /attachments/{id}/url` returns the presigned URL and the
  disposition it really has (`inline` only for a sniffed PDF or image, whatever was asked), never the
  key. A pending upload counts toward the task's file cap, so a client whose `PUT` fails cancels it:
  `POST /attachments/{id}/cancel` (`attachments.cancel_upload`: the row, then the object; idempotent,
  204 also for an id that is gone or isn't the caller's, removing only an object under the caller's
  own prefix; a completed file is a 400 -- use `DELETE`; `TODO_EDIT_USER`), and `DELETE
  /attachments/{id}` on a pending row does the same. The CLI's `upload` calls it after any failure
  following the start (best effort: a failed cancel is a warning; the hourly job remains the net).
- **CLI** (`admin/todo.py`, `inv todo ...`; `TODO_PASSWORD`, token `~/.todo_token.<env>`): every
  command takes the environment first. **`login <email>` has no password argument** (issue #187 had
  `[password]`, but this file's rule is that no CLI takes a password on the command line): it reads
  `TODO_PASSWORD`, else prompts with the echo hidden. (`receipts` and `filetransfer` still accept the
  optional positional argument; not changed here.) It goes through `admin/utils.py`'s `api_request` (default
  timeout, bounded 429 retry that does not sleep on an hourly rule), `get_headers('todo')`,
  `select_environment` and `password_from_prompt_or_env`; errors print the API's `detail` (a 422
  list flattened), a 409 names the unpaid task numbers and says to top up, exit 1. `add` sends
  `parse_title=true` unless `--no-parse` and prints what was read; labels are given by name (or
  id) and resolved with `GET /labels`, an unknown one stops before anything is created. `list`
  prints a table (number, due date and time as the owner wrote them, `!1`, the state -- blank for To do,
  Done / Won't do for a closed task --, title, labels, a repeat mark and a bell); `get` prints everything
  (the state or how it was closed, the description as Markdown, **Blocked by** and **Blocks** with a
  `(closed)` / `(in the trash)` note, comments, reminders, files and the tasks that mention it; `--history`
  adds the latest 20 log entries and `history <n> [--limit --before]` pages the whole log: `time  text
  (automatic)  [channel]`, with the `--before` cursor printed when there is more). Version 2 commands
  (#275): `list --view closed|--include-closed|--resolution done|wont-do|--state ...` (repeatable; the
  old `--include-completed` and `--view completed` still work, quietly mapped), `add` and `edit` take
  `--state todo|in-progress|on-hold` and `--blocked-by N` (repeatable; on `edit` it **replaces** the set,
  `--clear-blocked-by` empties it; the two together are a usage error), `close <n>... [--wont-do --note
  --subtasks done|wont-do|leave]` (a note without `--wont-do` is a usage error; one request per number),
  `done` (shorthand: `close` with the API's defaults, prints "Completed"), `reopen` (`undone` stays as a
  hidden alias), `resolution <n> done|wont-do`, `state <n> todo|in-progress|on-hold` (typed with hyphens
  or underscores, any case; `blocked` is a usage error before any request), `block <n> <blocker>...` and
  `unblock <n> <blocker>...` (carry on past a failure, exit 1 if any failed). `done` and `close` take
  several numbers and carry on past a failure (exit 1 if any failed); `upload` hashes each file, skips an empty file or a folder with a warning, carries
  on past a failed file (exit 1 if any) and PUTs with the exact headers the API returned;
  `download` asks for a presigned URL and streams it **without the API token** to
  `.<name>.part` next to the target, renaming it into place only when complete (and refusing to
  overwrite without `--force`); `edit --due DATE` alone keeps the time the task has (only
  `--due YYYY-MM-DDTHH:MM` sets one; `--clear-time` removes it, alone or with a date); `label-delete` and `regenerate` ask first (`--yes` skips). Everything
  that prints a title or a label name escapes Rich markup, so a title like `[bold]` shows as typed.
  Tests: `admin/tests/test_todo.py` (HTTP mocked, no Django).
- **Text is public wording** (issue #245). Every human-readable date in a response -- `recurrence.rrule_text`,
  `POST /parse`'s `label` and `rrule_text`, `parsed.label` of `POST /tasks`, a saved filter's `summary` --
  is written in `PUBLIC` explicitly (`Sun Nov 1, 6:30 PM`, `Every year on March 3, until Dec 31, 2028`),
  the same for every client; the user's own date order only goes to the model, as a hint for reading the
  title (`ParseRequest.formats`, not `wording`). Tests: `apps/todo/tests/test_date_time_formats.py`.
- **Not in v1**: an `expected_cost` / quote for task creation (the price is the setting's and the
  answer reports `charged_credits`).
- **Version 2.1** (#284, `docs/openapi.yml` 2.1.0; additive, nothing removed or changed; each calls the
  service its web twin does, adds no rule, and keeps the web's messages and budgets; a refusal spends
  nothing). Tests: `apps/todo/tests/test_api_parity.py`, `admin/tests/test_todo.py`, AI case TODO-60.
  - **`dir=asc|desc` on `GET /tasks`** (`order_tasks(..., direction)`, `order_results(..., direction)`):
    each sort's own default direction when left out (`date`, `priority`, `title` ascending, `created`
    newest first), the exact reverse for the other one, closed tasks still after the open (a reversed
    queryset flips every term, `open_first` included, so `order_results` asks for it descending then);
    another value is a 400 `dir must be one of: asc, desc.`; `dir` without `sort` means `sort=date`.
  - **Comment files.** `POST /tasks/{number}/attachments` takes `for_comment: true` (a draft:
    `start_upload(for_comment=True)`: fine on a completed task, a 400 on a trashed one, counted toward
    the per-task cap); `POST /tasks/{number}/comments` takes `attachment_ids` and `PATCH
    .../comments/{id}` `attachment_ids` and `remove_attachment_ids` (each at most 100 strings, read as
    strings on purpose so a malformed id gets the web's 400 `attachment_ids: A file is not ready to be
    attached. Wait for uploads to finish.` instead of a 422), all or nothing through
    `services.comments` (`link_to_comment` / `remove_from_comment`). A refused list is told **before the
    budget is charged** by `attachments.check_comment_files` (the same query as `link_to_comment`, via
    `_ready_drafts`, without the locks); the text is still required on an edit, and changing only the files
    leaves no revision. `remove_from_comment` now skips a value that is not a UUID instead of ignoring the
    whole list. `POST /attachments/{id}/discard` (`attachments.discard_draft`, `TODO_EDIT_USER`): 204 for a
    draft (the object and the row, also a pending one), 204 and nothing spent for an id that is gone **or isn't
    the caller's** (as `cancel`: nothing says whose it is), 400 `This file is attached.` for a file that is on a
    comment or isn't a comment file (checked before the charge), 503 when the object could not be deleted.
    `CommentSchema.attachments` is `[{id, filename, size_bytes, inline_type, inline}]` (`inline`: the sniffed
    type is one a browser may show), read for a whole list with one query (`api/comments._files`); a deleted
    comment lists none unless `include_deleted_bodies` asks, like its body. The task's own `attachments` and
    `attachment_count` still leave comment files out.
  - **Email intake.** `GET /inbox` (and `POST /inbox/regenerate`) add `recent_emails`: the 20 latest
    (`services.recent_emails`, moved out of `views.inbox`, which the Settings page still uses) as `{id,
    from_address, sender_authenticated, subject, received_at, status, note, task}` (`task` the number, `null`
    for none or a deleted task; `status` is the `InboundEmailStatus` value), one query with the task joined.
    `TaskSchema` adds `email_from` and `email_from_authenticated`, set only when `source` is `email` (`null`
    otherwise, `Task.is_from_email`).
  - **`GET /filters/counts`** -> `{filter id: count | null}` for every saved filter
    (`saved_filters.filter_counts`: one conditional `Count` per filter in one query, under one
    `search_guard`), spending **one** `TODO_SEARCH_USER` hit however many filters; `null` for a filter whose
    search can't run, **every** count `null` on a timeout or once the budget is spent (never an error), `{}` and
    nothing spent for a user with none. Registered before the `{filter_id}` routes (a path is matched in the
    order added).
  - **`GET /tasks/{number}/blockers/suggest?q=`** (`blockers.suggestions`) -> up to 10 `{number, title}` of
    the caller's open tasks that `add` would accept (not itself, not a current blocker, not a transitive
    dependent), `q` being digits (with or without `#`) for the start of a number or words of the title (at most
    200 characters, a 422 over); `TODO_BLOCKER_SUGGEST_USER` is charged after the task is found and **over it
    the answer is `[]`**. Works for a task in the Trash; another user's is a 404. Registered before the
    `{blocker_number}` route.
  - **Search snippets.** With `q` each task of `GET /tasks` and `GET /filters/{id}/tasks` (a filter with search
    text) carries `search_field` (`title|description|comment`, `""` when no snippet could be made, `null` when
    there was no search), `search_snippet` (**plain text**, `…` where the text goes on) and `match_start` /
    `match_end` (a half-open range in Unicode code points, not UTF-16 units); `null` without a search or a
    snippet. They come from the web's bounded pass (`search.attach_matches`: `SNIPPET_TIME_BUDGET` 0.2 s for the
    page, only the field the database said matched, `SNIPPET_SCAN_MAX` 5,000 characters, the `regex` package's
    timeout, two queries per page); `core.search.snippet_parts` is the plain `(before, hit, after)` that
    `make_snippet` HTML-escapes, and `attach_matches` stores it as `task.search_parts`. The text is the
    **normalised** one (lower case, no accents, punctuation or formatting), as on the website. The list items
    are `TaskListItemSchema` (`TaskSchema` plus those four).
  - **`GET /settings` adds `credits_balance`** (`apps.billing.services.get_balance`: the shared balance).
  - **`GET /settings` (and the `PATCH` answer) add `max_attachment_bytes` and `max_attachments_per_task`** (API 2.3.0),
    read-only, read live from the `TodoSettings` singleton so a client can refuse a file before uploading.
    `max_attachments_per_task` limits **every file of the task**: its own and its comments' (saved, draft or
    still uploading, a deleted comment's files included); `attachment_count` counts only the task's own uploaded
    files, so `GET /tasks/{number}` also returns `files_toward_limit`, exactly what `start_upload` checks
    (`Attachment.objects.filter(task=...).count()`, one query), to compare with the limit. `PATCH` still refuses them (422,
    `extra='forbid'`). `inv todo settings` prints them as "Largest file" and "Files per task".
  - **CLI**: `list --dir asc|desc` and, for a search, a "Where it matched" block under the table with the
    match in bold; `comment <n> text... --file PATH` (repeatable: each is uploaded as a draft first, the comment
    is posted with their ids, and if any step fails the drafts already uploaded are discarded and nothing is
    commented); `comments` and `get` list a comment's files and `get` says who an emailed task came from;
    `filters` adds an "Open" count column (blank dash when it can't be told, and the list still shows against
    a server without the endpoint); `inbox` adds a "Recent emails" table; `settings` shows the credit balance;
    new `block-suggest <n> [--q text]`.
- **Judgement calls** where the issue left room: `GET /tasks/{number}` also returns the task's
  uploaded `attachments` and `referenced_by` (the CLI's `get` needs them and no list endpoint was
  specified); `POST /tasks` answers an extra `parsed`; `POST /tasks/reorder` answers `{count}` (the
  web answers 204); `POST /filters/reorder` exists next to the labels' for symmetry with the web;
  `GET /reminders/history` and the task list take `limit`/`offset` instead of the pages' page
  numbers.

### Notes

`apps.notes` (issue #260, app label `notes`; the foundation is PR 2 of 6, renewals PR 3, sharing PR 4, search and saved
filters PR 5, the JWT API and CLI PR 6) is a Markdown
notebook: a title and Markdown content (tables, coloured code blocks, checklists), tags, a live-preview
editor, a version history with conflict detection, a manual order, archive and Trash, and a billing model of
free slots, a creation price and a yearly renewal. A product (same layer as `qr_code`/`file_transfer`/`receipts`/`short_url`/`todo`),
logged-in users only. Layout like To-do: `models/`, `services/`, `forms/`, `views/`, `templatetags/`,
`templates/notes/`, `static/notes/`, `jobs.py`, `admin.py`, `urls.py` (mounted at `/notes/`,
`app_name = 'notes'`; the shared pages are `public_urls.py`, `app_name = 'n'`, mounted at the site root;
the JWT API is `api/` + `schemas/`, mounted at `/api/notes/`).

- **Markdown.** Every Markdown call in Notes passes `profile='extended'` (`apps.core.markdown`, see
  "Markdown" > Profiles): tables and Pygments-coloured fenced code with a known language. Notes never
  resolve task references (no resolver, no `task_url_path`). `apps/notes/tests/test_wiring.py` checks by
  AST that no call in the app's code leaves the profile out. `templatetags/notes_ui.py`:
  `{% render_note note %}` / `{% render_markdown text %}` (a text over the Markdown guard is shown
  escaped, like To-do's `render_description`), `{% tag_chip tag %}` (To-do's `label_chip` with the
  dark-mode colour, `--chip-dark`, applied by `notes.css`) and `{% version_author version %}`.
  `static/notes/css/notes.css` styles `.note-body` (shared by the note page, the editor preview and
  the history; no hex, only the scheme variables; `pre:not(.hl)` is the plain code block, the coloured
  ones come from `core/css/highlight.css`).
- **Constants** (`limits.py`): `TITLE_MAX` 200, `CONTENT_MAX` 50,000 (equal to `MAX_MARKDOWN_CHARS`, so a
  stored note always renders), `TAG_NAME_MAX` 50, `TAG_DESCRIPTION_MAX` 255, `VERSION_COALESCE` 10 minutes,
  `PAGE_SIZE` 50, `MAX_REORDER_IDS` 500 (and the link, saved-filter limits the later PRs use).
- **Models** (`migration 0001_initial`). `NotesSettings` (a `SingletonSettingsAdmin` singleton,
  `/admin/notes/notessettings/`: `free_notes` 5, `creation_price` 1, `renewal_price` 5, `renewal_days` 365,
  `renewal_warning_days` 7, `trash_days` 30, `max_notes_per_user` 2000 outside the Trash, `max_tags_per_user`
  200, `max_links_per_note` 10, `max_versions_per_note` 50; a price of 0 means free; the last three belong to
  later PRs). `NotesAccount` (pk = the user, created lazily by `services.accounts.get_account`;
  `renewal_warned_at` for PR 3): **its row is the lock** every write that counts notes or free slots takes
  first (`accounts.lock_account`, `select_for_update`). `Tag` (a copy of To-do's `Label`: per user, unique
  ignoring case by the `notes_tag_name_user` constraint, `#rrggbb` colour, description as the chip's
  tooltip, `position`; `related_name='notes_tags'`). `Note` (UUID; `title`, `content`, the search copies
  `title_text` / `content_text` that `save()` keeps in step, also with `update_fields`; `tags` M2M;
  `position`; `version`; `archived_at`, `deleted_at`; `is_free`, `paid_through`, `locked_at`,
  `charged_credits`; `created_at`, and **`updated_at` is a plain field the services set on a title,
  content or checklist save only**, never `auto_now`, so archiving, tagging and ordering don't move it;
  indexes `(user, deleted_at, archived_at, position)`, `(user, updated_at)` and the partial
  `notes_note_renewal_due` on `paid_through` where `is_free = false AND deleted_at IS NULL AND locked_at IS
  NULL`). `is_read_only` is locked, trashed **or taken down** (PR 4: `taken_down_at`, `taken_down_by`,
  `takedown_reason`, `takedown_internal_note`, the last two with a `db_default`, migration `0002`; permission
  `notes.takedown_note`; see "Sharing, reports and takedown").
  `NoteVersion` (`note`, `number` unique with it, `title`, `content` = the state **after** that save,
  `editor` `SET_NULL`, `editor_kind` `owner` / `user` / `anonymous`, `link` (`ShareLink`, `SET_NULL`: the
  link the save came through), `created_at`, `updated_at`; ordered by `-number`).
- **Free slots and cost** (`services/notes.py`). `free_slots_used(user)` counts the user's notes with
  `is_free=True` outside the Trash (archived ones count). `quote_create(user)` is 0 while a slot is open,
  else `creation_price`. `create_note(user, *, title, content='', tags=(), expected_cost=None,
  source='web')` runs in one transaction under the account lock (settings read **after** the lock, so the
  cost is worked out as late as possible): title stripped, 1 to 200 characters (`Give the note a title.`,
  `Keep the title to 200 characters or fewer.`), content with `\r\n` normalised and at most 50,000
  (`Keep the note to 50,000 characters or fewer.`), tags the user's own (`Choose your own tags.`), the cap
  (`You have too many notes. Delete some first.`), then the cost is recomputed and **`CostChangedError`**
  (Short URLs' class: `quote` is the real cost, nothing charged or created) raised when `expected_cost` is
  not `None` and differs. A free slot makes a free note (`is_free=True`, nothing charged); otherwise
  `spend_credits(creation_price, source='notes', description='Notes: "<title cut to 60>"')` unless the price
  is 0, `is_free=False`, `paid_through = now + renewal_days`. `InsufficientCreditsError` rolls everything
  back. The new note goes first in the manual order (`position` = the lowest minus one) and gets version 1.
  `check_can_create` is the same field and cap checks with no writes (the editor asks it before it asks for
  credits, so credits are never asked for a note that can't be made). `duplicate(note, user, *,
  expected_cost=None, keep_title=False)` is `create_note` with the content and no tags: `<title> (copy)`
  (the title is cut so the suffix survives, at most 200 characters) or the source's title when `keep_title`
  (a visitor's copy from a shared page, PR 4). Trashing a free note frees its slot for the next note; a
  paid note never becomes free later; nothing is ever refunded.
- **Saving and versions.** `save_note(note, *, editor, title=None, content=None, base_version, link=None,
  coalesce=True)` is the one function that changes title or content (for the owner and for link editors):
  under the locks it refuses a read-only note (`This note is in the Trash.`, `This note was taken down and can
  no longer be changed.`, `This note is locked until its renewal is paid.`: in that order, a takedown before the
  lock, since paying a renewal will never make a taken-down note editable; `require_writable` and the note
  page's flash for the editor share it), validates, returns without writing when nothing changed (even with a stale
  `base_version`), raises **`NoteConflictError`** (a `ValidationError` carrying `current_version`,
  `current_title`, `current_content`; message `This note was changed by someone else while you were
  editing.`) when `base_version != note.version`, else writes, bumps `version`, sets `updated_at` and records
  a version. `Editor(kind, user, link)` (`versions.py`; `Editor.for_user(note, user)`: `owner` for the
  note's owner, `user` for another signed-in user, `anonymous` otherwise; `link` the share link used).
  **`versions.record`**: when the newest version has the same editor kind, editor **and share link**
  (`link_id`: two anonymous editors on different links are different people, and the owner editing through
  their own link is not merged with the owner on the site), its `updated_at` is within `VERSION_COALESCE` **and
  it still holds exactly the title and content the note had right before this save** (`before=`; without
  it nothing coalesces), it is **overwritten in place**; otherwise a row is inserted with the next number
  and the oldest rows beyond `max_versions_per_note` are deleted. **"Save mine anyway"** posts `overwrite=1`
  and the view passes `coalesce=False`, so the text it overwrote (tab A's, for the owner in two tabs) stays
  in the history. A burst of saves or ticked boxes therefore doesn't use up the cap,
  while the state before another person's session always survives. `NoteVersion.number` counts inserted
  rows, so it is not `Note.version` (which counts every save). `toggle_checklist(note, index, checked, *,
  editor, link=None)` toggles on the content as it is now under the row lock (no `base_version`: two boxes
  ticked at once both survive), refuses `That checklist item no longer exists.` for a bad index, and
  records a version like a save. `restore_version(note, version)` is a `save_note` of that version's title
  and content with **`coalesce=False`** (the state it replaces must stay in the history).
- **Tags, archive, Trash.** `services/tags.py` is To-do's `labels.py` (messages `You already have a tag
  with this name.`, `You have too many tags.`; `list_tags` annotates `note_count` of notes outside the
  Trash). `set_tags` (the user's own; refused on a read-only note), `archive` / `unarchive` (refused on a
  read-only note; no version, `updated_at` untouched; idempotent), `trash` (always allowed, idempotent),
  `quote_restore(note)` / `restore(note, expected_cost=None)`: a free note with no free slot open becomes a
  paid note (`creation_price`, `paid_through = now + renewal_days`), a paid note whose `paid_through` passed
  while it was in the Trash is renewed (`renewal_price`, `locked_at` cleared; ledger line `Notes renewal:
  "<title>"`), else it is free; `CostChangedError`, `InsufficientCreditsError` and the cap as in create.
  `delete_forever` (only a trashed note: `Only a note in the Trash can be deleted for good.`),
  `purge_trash()` (notes trashed more than `trash_days` ago, batches of 200, per-row `try/except` +
  `logger.exception`, re-checked under the lock so a note restored meanwhile stays),
  `reorder(user, ids)` (of the ids that are the user's non-trashed notes, take their current positions, sort
  them and hand them out in the order sent; other ids are ignored; if the listed notes share a position,
  all the user's notes are renumbered 0, 1, 2... first, in their current order, so nothing lands on a
  position a note outside the request holds). The manual order is `position, -created_at, pk`. Tag writes
  (`create_tag`, `update_tag`, `delete_tag`) take the `NotesAccount` lock first, like `set_tags`, so the cap
  can't be passed twice and a tag can't vanish between a note write's lookup and its link.
- **Pages and URLs** (`urls.py`, `views/`; every view `@login_required`, another user's note, tag or version
  is a **404**, never a 403): `notes:list` `/notes/`, `archived`, `trash`, `list-partial` `/notes/list/` (the
  htmx partial; `HX-Push-Url` is the page URL, a direct GET redirects), `new`, `note` `/notes/<uuid>/`,
  `edit`, `preview` (POST), `checklist`, `tags-set`, `archive`, `unarchive`, `trash-note`, `restore`,
  `delete`, `duplicate`, `download`, `reorder`, `history`, `history-version`, `history-restore`, and
  `tags`, `tag-edit`, `tag-delete`, `tags-reorder`. Pages render through `views.common.render_page`
  (creates the `NotesAccount`; the sidebar is a primary **New note** button and Notes, Archived, Trash,
  Tags). **Lists** (`views/lists.py`, `services/lists.py`): 50 per page; `?sort=manual|updated|created|title`
  and `?dir=asc|desc` with To-do's "Sort by" bar (the active sort links to the opposite direction;
  defaults: `manual` ascending on Notes, `updated` descending on Archived, which has no `manual`, Trash by
  `deleted_at` descending with no bar), `?tag=<id>` (a chip row; an id that isn't the user's is ignored).
  **Drag handles are rendered only on the active list in manual order, ascending, with no tag filter**
  (`views.lists.list_context`'s `sortable`); `static/notes/js/notes.js` makes `[data-sortable]` lists sortable
  with core's `initSortableList` (items `[data-sort-id]`, arrow keys on the focused handle, one `POST
  reorder/` per burst; `ids[]` over 500 or unparsable is a 422 `Could not read the new order.`). A row has
  the title (link), an excerpt (the first 140 characters of `to_plain_text` of the first 1,500 characters
  of the content, one line), tag chips, `Updated {% local_time 'short' %}` (days left in the Trash), a lock
  icon when locked and a menu (Edit, Share, Duplicate, Archive/Unarchive, Move to trash; Restore and
  Delete forever in the Trash). **Share** opens the note page with its share panel open
  (`?share=1#share-panel`) and is shown when the page shows its Share button (`links.share_flags`'
  `show_share`: a note that can be shared, or a read-only one that still has an active link).
- **The note page** (`notes/note.html`): title, an Archived pill, "Updated <time>", the Trash banner (days
  left) or the locked banner (with a **Top up** link), the tag chips with an "Edit tags" popover (a checkbox
  list that posts on change with htmx and re-renders only `#note-tag-chips`, so the popover stays open;
  hidden for a read-only note), the buttons (Edit, History, Duplicate, Download, Copy, Archive, Move to
  trash; a trashed note has Download, Copy, Restore and Delete forever), and `#note-body`. Checklist boxes
  are rendered disabled; `static/notes/js/note_view.js` (also naming each box from its item's text and
  adding a **Copy** button to every code block) enables them on a note that can be edited
  (`data-checklist-url`) and posts `index` and `checked` to `notes:checklist`, whose answer is `#note-body`
  again (a refusal is a 422 into `#note-msg`). **Copy** copies the note's Markdown from a hidden `<pre>`
  (the shared `copyText`). `notes:download` answers the Markdown as `<slugified title or "note">.md`
  (`text/markdown`, `nosniff`), also for a locked or trashed note. The plain actions (archive, unarchive,
  trash, delete, restore, duplicate, history restore) are POSTs that flash a message and redirect back
  (`views.common.redirect_back`: a same-site `next`, else the referrer, else the note) through
  `NOTES_EDIT_USER`; a refusal is a flash message.
- **The editor** (`notes/editor.html`, `partials/editor_form.html`, `static/notes/js/editor.js`). A view switch
  (a segmented group of `aria-pressed` buttons, the `noteEditor` Alpine component in `editor.js`, which both
  layouts load as a classic script so it is registered before Alpine starts) offers **Content** (the default,
  every time the editor opens), **Content + preview** (side by side from `lg`, stacked below) and **Preview**
  (the textarea hidden, still submitted); the choice lives in `window.ztNoteEditorView` for the page only, so the
  conflict panel's re-render keeps it, except that a conflict never opens on Preview (the text to compare would
  be hidden): it opens on Content + preview. Hiding the textarea while it has the focus moves the focus to the
  preview (`tabindex="-1"`), and a refused save whose field errors name `content` while on Preview switches to
  Content + preview so the message under the textarea shows. The preview is only asked for while it shows: the textarea posts itself
  to `notes:preview` (`hx-trigger="input[this.dataset.preview=='on'] changed delay:400ms"`, `data-preview`
  bound to the view, `hx-sync="this:replace"`, `hx-disabled-elt="unset"`; nothing on load) and switching to a
  view with the preview fetches it once (`htmx.ajax` from the textarea). It answers the rendered `extended` HTML or "Nothing to
  preview yet."; **over `NOTES_PREVIEW_USER` it answers 204**, so the last preview stays. Ctrl+S / Cmd+S submits the form; a `beforeunload` warning while
  the title or content differs from what the editor opened with (or the conflict panel is up), dropped
  when a save answers `HX-Redirect` and on "Discard my changes"; no autosave. A new note can pick its tags
  in the editor (an existing one has them on its page). The form posts a hidden `base_version`; success is a
  flash (`Note created.` / `Saved.`) and `hx_redirect` to the note page. A refusal is the usual 422 with
  `Label: message` lines in `#editor-msg` (field errors under the fields); without htmx the whole editor
  comes back with the text and the lines (422).
- **Cost confirmation.** Creating, duplicating and restoring never spend unseen (the Short URLs rule): the
  editor's first POST with a cost answers 422 with the panel `partials/cost_confirm.html` into
  `#cost-confirm` ("Your free notes are all in use, so this one costs N credit(s) to create, then 5 credits
  every 365 days. Your balance is B."), whose submit button re-sends the form with
  `confirm_cost=<total>`, passed to the service as `expected_cost`. **`CostChangedError` re-asks with the
  new amount**; `InsufficientCreditsError` is a 422 `You don't have enough credits for this note.` with a
  Top up link. Duplicate and Restore open the shared `confirmModal` (`data-cost`, posted as `confirm_cost`;
  `Duplicate for N credits`, `Restore for N credits`); a post without the confirmed amount is refused with a
  flash (`Duplicating this note costs N credits. Confirm it from the Duplicate button to continue.`,
  `Restoring this note costs ...`), and a cost that changed in between says `... now costs N credits...`.
  The row of the Trash list and the note page quote the restore cost (`quote_restore`; the Trash list loads the settings and the free-slot count once and uses `restore_cost_for(note, config, slot_open)` per row, so it makes no query per row) in the dialog.
- **The conflict panel.** `NoteConflictError` is a 422 that re-renders the editor over itself
  (`HX-Retarget: #editor-form`, `HX-Reswap: outerHTML`) with the person's own text kept in the textarea, a
  read-only block **Current version** (with the title when it differs) and **Copy current version**, and two
  buttons: **Save mine anyway** (the form's `base_version` is now the current version, so it is a plain
  re-post) and **Discard my changes** (reloads the editor). The normal Save / Cancel buttons are hidden
  while it shows.
- **History** (`views/history.py`): newest first, each row with the number, when (`{% local_time %}`), who
  (`You`, the editor's account name, `Someone` for anonymous or a deleted account) and View / Restore (the
  confirm modal); the newest is marked **Current** and has no Restore; a read-only note has no Restore.
  Restoring flashes `Restored version N.` and goes to the note.
- **Tags page** (`/notes/tags/`): To-do's Labels page copied (`partials/tag_list.html`, the `#tags` list,
  `#tag-msg`, drag to reorder, inline edit with `notesCancelEdit`, delete through the confirmation modal:
  `Deleted the tag X. Its notes keep their other tags.`), independent of To-do's labels.
- **Rate limits** (`RATELIMIT_RULES`, validated first and charged after, so a refused form spends
  nothing -- including the checklist tick, the tag popover, archive/unarchive and reorder, which run
  lock-free pre-checks `check_toggle`, `check_tags`, `require_writable` and the `ids[]` parse before
  `hit_user`; the service decides again under the lock): `NOTES_CREATE_USER` (60/min: creating, duplicating, and restoring when it costs credits),
  `NOTES_EDIT_USER` (240/min: every other change, tags page writes and reorder included),
  `NOTES_PREVIEW_USER` (120/min; 204 over it). The sharing rules are under "Sharing" below and
  `NOTES_SEARCH_USER` (60/min) under "Search and saved filters".
- **Admin** (`admin.py`): the settings singleton (superusers), and read-only `NoteAdmin` (search title and
  owner's email; filters Is free, Archived, In the Trash, Locked, Created; a read-only `NoteVersion`
  inline; the filter Taken down and the action **Take down**, PR 4), `TagAdmin` (with `note_count`),
  `NotesAccountAdmin`, `SavedFilterAdmin` (PR 5), `ShareLinkAdmin` and `NoteReportAdmin` (PR 4, below), none with add, change or delete
  (`notes` is in `CASCADE_WITH_USER_APP_LABELS`, so deleting a user takes their notes). Product registration:
  `ProductApp(label='notes', name='Notes', url_name='notes:list', icon='fas fa-note-sticky')`; the product
  lists in `apps/core/tests/test_products.py`, `apps/accounts/tests/unit/test_app_preferences.py` and
  `tests_e2e/test_app_preferences.py` gained `notes`.
- **Jobs** (registered in `ready()`, each with a `description`): `notes.purge_trash` (daily, lease 1 h)
  calls `services.notes.purge_trash`; `notes.renew` (daily, lease 1 h, `jobs.renew`) runs the three
  renewal steps below; `notes.purge_report_ips` (daily, lease 1 h) nulls the IP of reports older than 90 days
  (see "Sharing, reports and takedown").
- **Renewals** (PR 3; `services/billing.py`, `services/emails.py`, `services/notices.py`; no migration, the
  columns `paid_through`, `locked_at` and `NotesAccount.renewal_warned_at` came with the foundation). A note
  created in a free slot is free for good; any other has `paid_through`, the date it renews on, and costs
  `renewal_price` per `renewal_days`. Lock order as everywhere: the `NotesAccount` row, then the note.
  - **`renew_due(now)`** (the job's first step) takes the notes with `is_free=False`, out of the Trash,
    unlocked and `paid_through <= now`, oldest first, each in its own transaction with the note locked and
    **re-checked** (a note trashed, locked or renewed meanwhile is skipped; one failing note is logged and
    skipped): `spend_credits(renewal_price, source='notes', description='Notes renewal: "<title cut to
    60>"')` (nothing at price 0), then `paid_through += renewal_days`, **one period per run** (a note still
    due after that is charged again by the next run). Archived and active notes renew alike. A **successful
    renewal is silent** (a ledger line). `InsufficientCreditsError` **locks** the note instead: `locked_at =
    now`, `paid_through` unchanged, an in-app notice (title `Your note "<title cut to 60>" is locked`, body
    `Its renewal of N credits (every D days) could not be paid. Top up to unlock it.` with D the configured
    `renewal_days`, url the note page, key
    `note_locked:<note id>`, written in a savepoint of its own and logged, never raised, so it can't undo the
    lock) and **one email per user per run, queued as soon as that user's notes are done** (the due notes
    are grouped by user, so a run that dies later has still told the earlier users;
    `emails.send_notes_locked_email(user_id, note_ids)`, queued with `enqueue_after_commit` on the `default` queue; subject `Some of your notes are
    locked`; `notes/emails/notes_locked.{txt,html}`; lists up to 20 titles with the renewal date they missed
    in the public wording, UTC (`Nov 10, 2026`), then "...and N more"; only the notes of the run that are
    **still locked and out of the Trash when it runs**, so a top-up in between sends nothing; only to a
    confirmed, active (`is_active` and `status == ACTIVE`) address; the HTML is autoescaped; no title in
    the subject). **The amount it states** is computed when the task runs from *all* the user's locked,
    non-trashed notes (count x current renewal price) minus the current balance, floored at 0: "Adding N
    credits unlocks all your locked notes; they are unlocked oldest first as soon as your balance covers each
    one."; at 0, "Your balance now covers them; they will be unlocked shortly." (earlier runs' locked notes
    take credits first, so the amount is not just this email's notes). A **trashed note is never
    charged or locked**: restoring it pays the renewal it skipped (`services.notes.restore`, which now also
    deletes the note's `note_locked` notice when that restore unlocks it; `delete_forever` and `purge_trash`
    clear the notice of a note that was locked, each in its own savepoint, so the bell never keeps a link to
    a deleted note). The ledger line of a renewal is one helper, `services.notes.renewal_description`, used by
    the job, `resume` and `restore` (`Notes renewal: "<title cut to 60>"`). The result is a `RenewalResult`
    (`renewed`, `locked`: `{user id: [note ids]}`).
  - **Inactive accounts (decided).** A deactivated or deleted account (`is_active` false or `status !=
    ACTIVE`) keeps being charged and its notes keep locking, consistent with Receipts' and file transfer's
    metering, but **no in-app notice is written for it** (`notices.can_notify`: the locked notice, and the
    renewal warning, which is not stamped either) and no email is sent.
  - **A locked note** is `is_read_only` (the foundation's rules: title, content, checklist, tags and archive
    are refused with `This note is locked until its renewal is paid.`); its share links stop working
    (`links.is_available`) and can't be changed. The
    owner can still open, copy, download, duplicate, trash and delete it. The note page shows the amber
    banner with a Top up link and "Renewal unpaid since <date>".
  - **`resume(user_id, *, locked_before=None)`** (task `resume_notes` on the `default` queue, queued by the
    `credits_added` receiver in `apps.py`: `weak=False`, `dispatch_uid='notes.resume_on_credits_added'`,
    wrapped in `try/except` because the signal is sent with `send`, queues only for a user with a locked,
    non-trashed note, `billing.on_credits_added`): takes the user's locked, non-trashed notes, **oldest
    `locked_at` first**, each in its own transaction re-checked under the locks; each is charged `renewal_price`,
    gets `paid_through = now + renewal_days` and `locked_at = None` and has its `note_locked` notice deleted
    (`delete_for_key`, its own savepoint, logged); **stops at the first the balance can't cover**. The locked
    days are never billed. `locked_before` limits it to notes with `locked_at < locked_before`; the job passes its start (below).
  - **`warn_upcoming(now)`** (the job's third step): for each user with paid, unlocked, non-trashed notes
    whose `paid_through <= now + renewal_warning_days`, when `count x renewal_price` **exceeds** the balance
    (equal is enough) and `NotesAccount.renewal_warned_at` is null or **older than** `renewal_warning_days`
    (at exactly that age it is not yet), and the price is above 0: one notice (title `Notes renewal: not
    enough credits`, body `N notes renew in the next 7 days for M credits and your balance is B.` -- `1 note
    renews` in the singular --, url `credits_url('history')`, key `notes_renewal_warning`, written as
    `delete_for_key` then `notify`, so there is one, the latest), one email (`emails.send_renewal_warning_email`,
    subject `Your notes renew soon`, `notes/emails/renewal_warning.{txt,html}`: the numbers, the first renewal
    date and how many credits are missing; when the earliest renewal date has already passed, "(one renewal is
    overdue)" replaces "(the first on <date>)") and the stamp, all under the account lock with the count and
    stamp **re-read under it**. A per-user `try/except`: one user failing doesn't stop the rest. The account
    row is created if it is missing.
  - **The job's snapshot rule** (`jobs.renew`): it records `run_start` before `renew_due` (which locks with
    `locked_at = run_start`), then calls `resume(user, locked_before=run_start)` for each user that has a
    locked, non-trashed note with `locked_at < run_start` (a `values_list('user_id').distinct()` query, no
    in-memory snapshot of note ids), so a note this very run locked is not offered an unlock in the same run
    (the day would be forgiven), then `warn_upcoming`. Each step's failure is logged (a failed resume doesn't
    skip the warnings); `renew_due` and `warn_upcoming` isolate per row themselves. Idempotent.
  - **What the pages show.** The note page's first line ends with "Free" (a free note), "Renews <date>" (the
    user's date wording), "Renewal unpaid since <date>" (locked) or, for a paid note in the Trash whose
    renewal fell due, "Renewal was due <date>" (the Restore button and the Trash rows name the cost, from
    the foundation: `Restore for N credits`).
- **Sharing** (PR 4; `models/link.py`, `services/links.py`, `views/links.py`, `views/public.py`,
  `public_urls.py`, `forms/links.py`, migration `0002_sharing_reports_takedown`).
  - **`ShareLink`** (`note` cascade, `related_name='links'`; `code` unique, `secrets.token_urlsafe(16)` = 22
    characters, never reused, never editable, **case-sensitive**; `mode` `read` / `edit`; `label` up to 100,
    the owner's own reminder, never shown publicly; `expires_at`, `revoked_at`, `created_at`,
    `last_edited_at`). A link is **active** while it is not revoked and has not expired (`ShareLink.is_active`);
    it **works** (`links.is_available`) only while its note is also out of the Trash, not locked and not taken
    down; archiving changes nothing. A **revoked link is never re-activated** (`revoke_link` is idempotent and
    final: make another). At most `NotesSettings.max_links_per_note` (10) are active per note (`A note can have
    at most 10 active links.`; revoked and expired ones don't count, and extending an expired link counts it
    again). `expires_on` is a **date**: the end of that day in the **owner's** zone
    (`local_datetime(user, date, time(23, 59, 59))`), not in the past (`Choose a date that has not passed.`); the
    date a link already expires on is no change, so an expired link's label can be edited.
  - **Services** (`links`): `create_link(note, *, mode, label='', expires_on=None)`, `update_link(link, *, mode,
    label, expires_on=UNCHANGED, clear_expiry=False)` (`None` leaves a field; `UNCHANGED` is a sentinel since
    `None` means "no expiry"), `revoke_link(link)`. Creating and changing a link are refused on a read-only note
    (`require_shareable`: the Trash and locked messages, `This note was taken down and cannot be shared.`;
    taken down before locked). **Revoking is always allowed, whatever the note's state** (locked, in the Trash,
    taken down): it only reduces what is exposed, so an owner who learns a link leaked can kill it while the
    note is read-only. All in the usual lock order: the owner's `NotesAccount` row, the note, then the link. `check_create` / `check_update` make the
    same refusals with no locks and no writes (the views run them before charging a rate limit;
    `check_update` also applies the cap when an expired link would become active again).
    `get_available(code)` returns the link with its note and owner loaded or `None` for **every** reason
    alike; `list_links(note)` (active first, then revoked and expired, each with `url`, `state`,
    `expiry_value`), `share_flags(note, has_active)` (`can_share`, `links_work`, `show_share`, see below),
    `with_active_link_flag(queryset)` (one `Exists` annotation, no query per row, for the list's
    share icon), `link_url(link)` (`BASE_URL` + `/n/<code>`, never read from a request) and `qr_data_uri(url)`
    (`apps.core.services.qr_image.render_png` as a `data:` PNG, cached per address, stored nowhere).
  - **The owner's panel** (`views/links.py`, `partials/share_panel.html`): the note page's **Share** button
    (hidden while the note is read-only **unless it still has an active link**, `show_share`, so the owner can
    revoke it: also for a note in the Trash) fetches `GET /notes/<id>/share/` into `#share-panel` (`notes:share`; a
    direct GET redirects to `<note>?share=1`, which opens the panel on load), `POST share/new/` (`share-create`),
    `POST share/<link>/edit/` (`share-edit`: a field missing from the POST is left alone, a posted empty
    `expires_on` removes the expiry) and `POST share/<link>/revoke/` (`share-revoke`, the shared confirmation
    modal, a plain POST: a flash and the note page with the panel open). Each htmx action answers the panel
    again (and the "Shared" indicator out of band); a refusal is a 422 into `#share-msg`. **On a read-only
    note** (locked, in the Trash, taken down) the panel has no create form, Edit, Copy or QR code, only the list
    with a **Revoke** button per link and a line saying why: `This note can't be shared right now, and its links
    don't work while that is so. You can still revoke them.`, or, for a taken-down note, `This note was taken
    down; its links no longer work.` The panel lists links
    active first, then revoked/expired greyed with their state, each with its address (shared `copyText`), a mode
    pill, label, expiry (core date picker), a **QR code** popup (`partials/qr_popup.html`, the file transfer
    download page's, self-contained; one per active link) and Edit / Revoke; the create form has the mode
    radios (Read-only by default; Editable says "Anyone with this link can change the note's content."), an
    optional label and expiry. Changes spend `NOTES_EDIT_USER`, validated first and charged after; another
    user's note or link is a 404. A note with an active link **that works** (`links_work`: not locked, in the
    Trash or taken down) shows a **Shared** pill on its page and a link icon on its list row; a read-only note
    shows neither. **Restoring a note** from the Trash (the web restore view; its renewal may also unlock it)
    reactivates the links the owner made before, so the flash says `Note restored. N share link(s) work
    again.` (singular for one) when any are active and now work; the automatic unlock after a renewal has no
    notice of its own.
  - **The public pages** (`public_urls.py`, `app_name = 'n'`, root-mounted; `/n/` is in
    `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`, so they render in UTC and the public wording and are never
    terms-gated). Every answer is `Cache-Control: no-store, private`, `X-Robots-Tag: noindex, nofollow` and
    `Referrer-Policy: strict-origin` (**deviation from the plan's `no-referrer`**: with `no-referrer` browsers send
    `Origin: null` on a same-origin form POST (Fetch spec) and Django's CSRF check refuses it with a 403, so
    the page's plain forms would all fail -- found by the Playwright test; `strict-origin` sends only the
    origin as a `Referer`, never the path that holds the code, not to another site and not on a same-site
    request either (a link in the note to `/s/...`, `/go/...` or another `/n/...`), while `Origin` stays the
    page's own and CSRF keeps working. `same-origin` was tried first and sent the full URL to same-site
    requests), and the pages carry a `noindex` meta. **Codes appear in access logs**: every `/n/<code>`
    request writes its code into gunicorn's and nginx's access logs, and Django's `django.request` ERROR log
    does the same on a 500, as `/t/<slug>` and `/s/<code>` already do (nothing here masks them; a log filter
    that cuts the path to its first 6 characters, the way the admin shows it, would, if it ever matters). **Every unavailable case** (unknown or
    over-long code, revoked, expired, the note in the Trash, locked or taken down, or a `read` link asked
    for an edit page) is the same **standalone** `notes/unavailable.html` rendered from no context (404; every
    case byte for byte identical, a test pins it); an htmx POST that finds its link gone gets a 204 with
    `HX-Refresh`. Paths (spelled without a trailing slash, one is accepted): `GET /n/<code>` (title, tag chips
    -- name and colour, not links --, the rendered content, `Updated {% local_time %}`, **Copy note**, **Raw**,
    **Download**, **QR code**, **Duplicate**, on an `edit` link also **Edit** and enabled checklist boxes, and
    a collapsed **Report this note** form; nothing about the owner, any editor or the label), `/raw`
    (`text/plain; charset=utf-8`, `nosniff`), `/download` (`<slugified title or "note">.md`, an attachment),
    `GET|POST /edit`, `POST /preview`, `POST /checklist` (edit links only), `POST /duplicate`, `POST /report`.
    `NOTES_VIEW_IP` (120/min per IP) is charged **before** the lookup on every GET (made-up codes spend it
    too); over it a plain 429 page. POSTs are CSRF-protected (the page sets the cookie for a visitor with no
    session; the flash after a save is kept in the message cookie). **The visitor is told how an edit is
    recorded**, where they act (the editor and, on an editable link's page, above the checklist boxes:
    `identity_notice`): a signed-in visitor who isn't the owner sees `You're signed in: the note's owner will
    see your account name next to your changes.`, one who isn't signed in `Your changes are saved as
    'Someone'.`, the owner and a `read` link nothing. nginx's coarse per-IP zone counts `/n/`
    in the main zone (the infra repo; nothing changed there).
  - **Editing through an editable link.** `/n/<code>/edit` is the editor of the owner's pages with the title
    shown read-only (`title_readonly`, `preview_url` in `partials/editor_form.html`); a POST saves the
    **content only** through `save_note(..., link=link)` (a posted title is ignored) with the conflict panel and
    "Save mine anyway" as for the owner. **Who the editor is**: the signed-in user (the owner editing through
    their own link is `owner`), else `anonymous`; the version records `link`, so the owner's history says
    `Someone via a shared link` (or the account name for `user`). `save_note` and `toggle_checklist` re-check
    the link **under the locks** (`LinkUnavailableError`: revoked, expired or no longer editable meanwhile
    writes nothing, and the view answers the neutral page), set `ShareLink.last_edited_at` and, for anyone but
    the owner, write the **edit notice** in the same transaction and a savepoint of its own (logged, never
    raised): `delete_for_key(owner, 'note_edited:<note id>')` then `notify(... 'Your note "<title cut to 60>" was
    edited through a shared link', url the note page)`, so a burst of edits is one notice; **no email**; none
    for an account that can't sign in. A save that changes nothing makes no version, no notice and no
    `last_edited_at`. Limits (charged after validation, on save and on a ticked box): `NOTES_LINK_EDIT_IP`
    (30 per 10 minutes per IP) and `NOTES_LINK_EDIT_LINK` (120 per hour per link, across every IP), **both
    peeked first and hit only when both allow** (`ratelimit.peek_ip` is new in `core`), so a request the
    link's ceiling refuses doesn't also spend one of the visitor's;
    the preview has `NOTES_LINK_PREVIEW_IP` (60/min, 204 over it).
  - **Accepted: anonymous editors of one link share a version.** Version coalescing keys on the editor kind,
    the account and the link, so two *anonymous* people editing through the same link within
    `VERSION_COALESCE` (10 minutes) are one editor to it and merge into one version (the version is only
    overwritten while it still holds exactly the text before the save, so nothing but the first person's own
    intermediate text is lost from the history). Keying on something per visitor (a hashed session key) is the
    fix if that ever matters.
  - **Duplicate for a visitor.** `POST /n/<code>/duplicate`: without a session a redirect to sign in with
    `next=/n/<code>`; a signed-in visitor who has yet to accept the current terms is sent to the accept page
    (the shared pages are never gated, making a note in an account is -- a small addition to the plan); else
    `services.duplicate_shared(link, user)` (title and content, no tags, no links, no history; `check_can_create`
    runs **before** `NOTES_CREATE_USER` is charged, so a refused copy spends no budget),
    free while a slot is open, else the creation price **confirmed first** (the shared modal, `confirm_cost`; a missing,
    wrong or changed cost is a flash and nothing is charged; too few credits a flash with a Top up link),
    `NOTES_CREATE_USER`, then a redirect to the new note. **Whether the link still works is decided again inside
    `duplicate_shared`, on a fresh read** (the visitor's account locked first, then the source note's row, then the
    link re-read and `links.is_available` checked, the order of `reports.create_report`): a takedown, Trash, lock,
    revoke or expiry that landed since the page looked the link up is `LinkUnavailableError`, answered as an unknown
    code is (the neutral 404 page), never as "taken down". The owner's own `duplicate` of a taken-down note says
    `This note was taken down and cannot be copied.` (`services.check_duplicable`, read afresh).
  - **Reports** (`models.NoteReport`: `note` cascade, `link` `SET_NULL`, `reason` Short URLs' choices,
    `details` 2,000, `reporter_email`, `reporter_ip`, `status` `pending` / `actioned` / `dismissed`, plus
    `reviewed_by`, `reviewed_at`, `resolution_note` like `LinkReport`; `services/reports.py`, `views.public.
    report_note`). The form needs no login; `POST /n/<code>/report` is Short URLs' shape without the auto-hold
    and the block list: `NOTES_REPORT_IP` (5/hour, strict, every submission), then the link is looked up, then
    `NOTES_REPORT_NOTE` (20/hour per note) is *peeked* and **hit only once a report was created**; a repeat from
    the same **normalised** IP (an IPv6 address as its /64) against the same note within 10 minutes is a form
    error; the note's row is locked for the checks and the insert; `HX-Refresh` when the link stopped
    working (`create_report` raises the typed `ReportUnavailableError`, a `LinkUnavailableError`, which the view
    catches: it never compares message text). htmx gets the report box back (a 422 with the errors, or the thank-you), a plain POST the whole
    page in the same state. The reporter's IP is kept 90 days: the daily `notes.purge_report_ips` job nulls it on older reports
    (`apps.core.services.ip_retention.clear_old_ips`, shared with QR codes and Short URLs).
  - **Takedown** (`services/takedown.take_down_note(note, *, by, reason, internal_note='')`, admin only, **final:
    there is no release**): one conditional `UPDATE ... WHERE taken_down_at IS NULL` setting the four columns
    and, in the same transaction, marking the note's pending reports `actioned` (it takes no other lock than the
    note's row). Returns whether this call did it. A taken-down note is **read-only for its owner** (who sees the
    `takedown_reason` in a banner on the note page, never the internal note or the reporter), all its links are
    unavailable, it can't be shared or copied, it can still be downloaded, trashed and deleted, and it keeps
    renewing like any note. **No email** to the owner and no notification.
  - **Admin** (`admin.py`): **`ShareLinkAdmin`** (read-only; lists the note, owner, mode, state and dates and
    **shows only the first 6 characters of a code**, `abc123...`: the code is the capability, so it is in no
    list, detail page or search, **and in no query-string lookup**: Django accepts any lookup on a model's own
    fields, so `?code__startswith=Ab` would narrow a full code down a character at a time, and an editable
    link's code is a write capability. `ReadOnlyModelAdmin.lookup_allowed`, the base of every Notes admin,
    refuses any lookup with a `code` part, on the model or through a relation, with Django's usual 400); **`NoteReportAdmin`** (read-only list; filters status, reason, date; a link to
    the note; actions **Dismiss selected report(s)** and **Take down the reported note(s)**); **Take down** on
    `NoteAdmin`. Take down is two-step (`admin/notes/takedown_confirm.html`, copied from Short URLs': a required
    **reason** the owner sees, a staff-only **internal note**, no "notify" box), several reports of one note
    take it down once, a note already taken down is skipped and said so. **All three actions need
    `notes.takedown_note`** (`Note.Meta.permissions`, `has_takedown_note_permission`: an admin *action* ignores
    `has_change_permission`, so view-only staff get none of them, by posting either) and every action logs
    with `apps.core.admin_log.log_change`.
  - **Privacy Policy.** `core/legal/privacy.md` now says shared links show a note to anyone who has them, an
    edit through a link while signed in is recorded with the account and shown to the owner, and reports
    store the reporter's IP and optional email (the version was bumped to `2026-11-14` for all of Notes and World Time, #302).
- **Search and saved filters** (PR 5; `services/search.py`, `services/filters.py`, `services/saved_filters.py`,
  `models/saved_filter.py`, `views/search.py`, `views/filters.py`, migration `0003_saved_filters`). To-do's search and
  saved filters (see "To-do" > "Search and saved filters", written up there in full) for notes, on the shared
  `apps.core.search` (the query language, `search_guard` and the snippet helpers are imported and re-exported by
  `apps/notes/services/search.py` exactly as To-do's are; a test that patches the PostgreSQL branch patches
  `apps.core.search.connection`, and the names `attach_matches` uses -- `SNIPPET_TIME_BUDGET`, `snippet_regex`, `time`
  -- are patched on `apps.notes.services.search`). What differs from To-do:
  - **What is searched.** `Note.title_text` and `Note.content_text` of the user's notes **outside the Trash**,
    narrowed by `scope` (below). No number shortcut (`PreparedQuery.number` is ignored), no comments, and **earlier
    versions are never searched** (`NoteVersion` has no search column). Glob, regex, the 200-character cap, the refused
    syntax and the 1 s PostgreSQL `statement_timeout` are To-do's.
  - **Snippets**: the database says which field matched (one query for the page's rows flags the title and the content),
    and the snippet is taken from the title, else the content (`search_field` is `title` or `content`; `search_snippet`
    HTML, `search_parts` plain), with To-do's bounds (the `regex` package's timeout, one 0.2 s budget for the page,
    only the matched field, at most 5,000 characters of it). **The cut is made by the database**: the flag query
    returns each field as `Substr(field, 1, SNIPPET_SCAN_MAX)` (`_matched_texts`), so the cap bounds what is read, not
    just what is scanned, and nothing depends on what the list query loaded. A row past the budget is listed without a snippet.
  - **`FilterParams`** (frozen; lenient `from_query` / `from_dict`, canonical `to_query` / `to_dict`, `to_pairs`,
    `condition(user)` for the counts): `q`, `mode` (`glob` / `regex`), `scope` (`active` default: not archived;
    `archived`; `all`: never the Trash), `tags` (the user's ids sorted, and `none` for untagged; **any of them**, an
    `Exists` on the through table so a note with two matching tags is one row), `shared` (`''`, `yes`, `no`),
    `updated` (`any`, `today`, `last_7_days`, `last_30_days`, `custom` with `updated_from` / `updated_to`; **a custom
    range whose start is after its end is swapped when it is read**, so the canonical query, a saved filter and the
    form all hold the earlier day first), `sort` (`updated` default, `created`, `title`, `manual`:
    `lists.order_notes`, so a search is ordered like a list) and `dir` (`asc` / `desc`, **kept empty when it is the
    sort's own default**, which `__post_init__` enforces so equal params compare equal: `updated` and `created` default
    descending, `title` and `manual` ascending, `lists.DEFAULT_DIRECTIONS`; `FilterParams.direction` is the effective
    one, read with the notes list's own `lists.sort_direction`, the one helper both use, so the list's `?dir=` and the
    search agree on defaults and parsing; the search lower-cases `dir`, the list doesn't). `to_query` / `to_pairs` /
    `to_dict` write `dir` only when it isn't the default, so a filter saved before it reads back (and stores)
    identically; `QUERY_KEYS` has it, and `search_notes` / `filter_notes` order by it (the API's `GET /notes` passes
    `dir` through `FilterParams`). The search page's **Sort by** is a select plus a **Direction** select (Alpine: choosing a
    sort sets the direction box to that sort's default before the request, like the list's sort bar asking for each
    sort's default).
    `has_criteria` is text, tags, `shared` or an updated range: the scope and the sort alone select nothing. **`shared`
    follows the Share panel's meaning** (`links.shared_condition`, next to `share_flags`): the note has an **active**
    link (not revoked, not expired) **and** is not locked and not taken down, an `Exists` again (`no` is its
    complement, so a locked note with an active link is "not shared": its links don't work). **`updated` is a range of
    days in the user's zone**, resolved against `user_today` on every run, so a saved "Last 7 days" stays relative:
    `today`; `last_7_days` is today and the six days before (Receipts' presets); `last_30_days` the 30 days ending
    today; the bounds are `updated_at >= local midnight of the first day` and `< local midnight after the last day`
    (`local_datetime`), so a note edited late in the evening counts as that evening's day, and a custom range is
    inclusive with either end optional (dates without a range, and an unknown range, are read as in To-do).
    `describe_params` writes `@work · shared · last 7 days · "deploy*"` (`no tag`, `not shared`, `from ...` /
    `until ...` / `a to b` in the active date wording, `archived only` / `including archived`, `by title`, and a
    non-default direction in brackets: `by updated (oldest first)`, `by title (Z to A)`; nothing selected is `all
    notes`).
  - **Pages and URLs** (every view `@login_required`, another user's filter is a 404): `notes:search`
    `/notes/search/` (the page: the form and `#search-results`), `notes:search-list` `/notes/search/list/` (the htmx
    partial; `HX-Push-Url` is the canonical page URL, a direct GET redirects, a refusal is a 422 line retargeted to
    `#search-msg`), `notes:filters` `/notes/filters/` (the list; POST saves the posted search), `notes:filter`
    `/notes/filters/<uuid>/` (the search page with the filter's params; any filter key in the query string means
    "edited" and shows **Update filter**), and `filters/<uuid>/rename|update|delete/`, `filters/reorder/`,
    and `filters/counts/` (`notes:filter-counts`). **A drag on the filters page asks for nothing again**: the list
    carries `data-sync-order-with="#sidebar-filters"` and `notes.js` reorders the sidebar's existing items (each
    `<li data-filter-id>`) in the new order by id once the reorder POST has been saved, so the counts stay as they are
    and a drag spends `NOTES_EDIT_USER` only, never `NOTES_SEARCH_USER` (the earlier `filters/sidebar/` fetch, with its
    counts request, is gone; a filter dragged from beyond the first 20 into them shows in the sidebar after the next
    page load). The search page's form has the text, **Regex**, **Look
    in** (the scope), **Sharing**, **Tags** (checkboxes and **No tag**), **Updated** (with two core date fields while
    Custom) and **Sort by**; **Save as filter** is a dialog posting the canonical params. Results are the lists'
    `note_row.html` (`view='search'`: tag chips, the share icon, an **Archived** pill, the row menu whose actions come
    back to the search through `next`), with the snippet line "Title: ..." / "Content: ..." in place of the excerpt
    (`views.lists.decorate` loads the tags and the share flag for the page's notes only).
  - **The sidebar** (`views.common.render_page`, `notes/layout.html`): below **New note** the search box
    (`partials/search_box.html`: text, `?` help, **Regex**, **Include archived** = `scope=all`; the search page
    leaves it out), then the menu, then **Filters** (`partials/sidebar_filters.html`: the first 20, "and N more", the
    heading links to `/notes/filters/`). **The counts are not part of any render**: the sidebar has an empty
    `#side-count-<id>` per filter and one hidden `hx-get` of `GET /notes/filters/counts/` on load (`?scope=all` on
    the filters page, which also fills `#page-count-<id>`); the endpoint answers out of band and runs **one
    aggregate** for all of them (`services.saved_filters.note_counts`: a conditional `Count` per filter over the
    user's notes outside the Trash, **each filter counting the notes its own `scope` selects**), under the search's
    one `statement_timeout`; a filter whose search can't run, and every filter when the query times out, shows a dash.
    It spends `NOTES_SEARCH_USER` once per call (over it: every count is a dash, never an error) and answers 204 when
    there are no filters.
  - **`SavedFilter`** (`related_name='notes_saved_filters'`, constraint `notes_saved_filter_name_user`; `params` is
    `FilterParams.to_dict()`, canonicalised by `save()` and checked by `clean()`; `position`, `created_at`): at most 50
    per user (`MAX_SAVED_FILTERS`, `You can have up to 50 saved filters.`), names unique per user ignoring case
    (`You already have a filter with this name.`), 1 to 50 characters. `save_filter` takes `lock_account` first, like
    every Notes write that counts something. Params are re-read leniently with the user's tags, so **a tag deleted
    later simply drops out of a filter** (no hook in `delete_tag`); the filter's page, and its row on `/notes/filters/`,
    say so (`dropped_tag_count`: "A tag this filter used has been deleted, so it no longer narrows the results", adding
    "this filter now selects every note in its scope" when nothing else is left; "Change the filter and choose
    "Update filter" to fix it."), and the notice goes when the filter is updated. A saved filter shown as saved always
    runs, even when it now selects every note in its scope. `reorder_filters` refuses more than 50 ids. **The tags are
    read once per request** on the search and filter pages (`views.search.UserTags` -- the list, the id set that
    validates `tags` and the names a summary prints -- and `SearchState`, built by `search_state`: the user's tags, the
    filter as saved, the params asked for, and whether the page runs a query); `stored_params(saved, valid_tag_ids=)`
    and `dropped_tag_count(saved, user, stored=)` take what the view already has, so a saved filter's page makes one
    read of `notes_tag` (pinned by a query-count test).
  - **Rate limits.** `NOTES_SEARCH_USER` (60/min, per user) is charged by the search page, its list partial and a
    filter's page, **before** the query and only when one runs (a refused pattern still spends it), and once per call
    by the counts endpoint; the pages themselves (the filters page, every other Notes page) spend nothing. Saving,
    renaming, updating, deleting and reordering a filter spend `NOTES_EDIT_USER`, validated first and charged after.
  - **Admin.** Read-only `SavedFilterAdmin` (name, user, position, the search text; search by name and the owner's
    email); `notes` was already in `CASCADE_WITH_USER_APP_LABELS`, so deleting a user takes their filters.
  - **Tests.** `apps/notes/tests/test_search.py` (the query language over titles and content, what is and isn't
    searched, the scopes, the sort direction and its defaults, the swapped custom range, the database-side snippet cut, the snippets and their bounds with SQLite's `REGEXP` swapped for linear-time answers, the
    PostgreSQL branch with the mocked connection, `FilterParams`, the tag / shared / updated filters across zones
    and the day boundaries, `describe_params`, the search views, paging, the rate limit) and `test_saved_filters.py`
    (the model, the services, the counts in one query and their timeout, the filters pages and endpoints, the sidebar
    on every Notes page, 404s, the dropped-tag notice, the rate limits, the admin); the Playwright
    `tests_e2e/test_notes.py` has a search step (sidebar box, narrowing, a refused pattern, saving a filter, its
    count, renaming and deleting it); the AI plan has NOTES-27 and NOTES-28, with NOTES-01 and ADM-58/59 updated.
- **API and CLI** (PR 6; `api/`, `schemas/`, `admin/notes.py`; no migration). `/api/notes/` is JWT-only like
  To-do's (router-level `auth=JWTAuth()` in `api/router.py`, tag `Notes` in `TAGS`; endpoint modules `notes.py`,
  `versions.py`, `links.py`, `tags.py`, `filters.py`, `settings.py` and `shared.py` share that one `Router`; shared
  helpers in `api/common.py`) and calls the same `apps.notes.services` the web does, adding no rule of its own.
  Paths are relative to the mount, so the list is `/api/notes/notes`; a note is addressed by its UUID. Every body
  schema is `extra='forbid'`; **schema class names carry a `Note` prefix where another app has the name** (see "API").
  Endpoints: `GET /notes` (`view` = `active|archived|trash|all`, `q`, `mode`, `tag` = ids and `none`, `shared` =
  `yes|no`, `updated` = `any|today|last_7_days|last_30_days|custom` with `updated_from` / `updated_to`, `sort` =
  `manual|updated|created|title`, `dir`, `limit` 1-100 default 50, `offset`; `{count, limit, offset, results}`), `POST /notes`
  (201), `GET|PATCH|DELETE /notes/{id}` (`DELETE` moves to the Trash, 204, idempotent; `GET` also returns a
  trashed note), `POST /notes/{id}/archive|unarchive|restore|delete-forever|duplicate|checklist`, `POST /notes/reorder`
  (`{ids}`, at most 500, answers `{count}`), `GET /notes/{id}/versions`, `GET .../versions/{version_id}`, `POST
  .../versions/{version_id}/restore`, `GET|POST /notes/{id}/links`, `PATCH|DELETE .../links/{link_id}`, `GET|POST
  /tags`, `POST /tags/reorder`, `PATCH|DELETE /tags/{id}`, `GET|POST /filters`, `POST /filters/reorder`,
  `PATCH|DELETE /filters/{id}`, `GET /filters/{id}/notes`, `GET /settings` (`free_notes`, `free_notes_used`,
  `creation_price`, `renewal_price`, `renewal_days`, `next_note_cost`, `trash_days`) and `POST
  /shared/{code}/duplicate`.
  - **Shapes.** A note is `{id, title, content, content_html, version, tags: [{id, name, color}], archived_at,
    deleted_at, is_free, paid_through, locked, taken_down, takedown_reason, has_active_link, charged_credits,
    restore_cost, created_at, updated_at}`; a list item is the same without `content` and `content_html` and with a
    140-character `excerpt` (`services.lists.excerpt`, which the web's rows use too: it moved there from
    `views/lists.py`), plus `search_field`, `search_snippet`, `match_start` and `match_end` (To-do's: the snippet as
    plain text and the match's offsets, `null` without `q`). `takedown_reason` is `null` unless the note was taken down,
    never the internal note or the reporter. **`restore_cost` is an addition to the plan's field list**: what taking a
    note out of the Trash would cost now, `null` for a note that isn't in it -- the number a client sends as
    `expected_cost` (the CLI and the Trash list need it, and a client otherwise has nothing to quote a restore
    with). A version is `{id, number, title, editor_kind, editor_name, via_link, created_at, updated_at}` and the
    single version adds `content`; **the history list carries no `content`** (50 versions of a 50,000-character
    note would be 2.5 MB; the plan listed one schema for both, this is the same split as the notes list's
    `excerpt`). `editor_name` is the account's name for `owner` and `user`, `null` for `anonymous` (never an
    email). A link is `{id, url, mode, label, expires_at, revoked_at, active, created_at, last_edited_at}`
    (`url` is `BASE_URL` + `/n/<code>`, `active` means not revoked and not expired: whether it works also depends on
    the note), a tag is the Tags page's (`note_count` leaves out the Trash), a saved filter `{id, name, position,
    params, summary, created_at}` with `params` = `FilterParams` (`q`, `mode`, `scope`, `tags`, `shared` as `yes`/`no`/`null`,
    `updated`, `updated_from`, `updated_to`, `sort`, `dir` as `asc`/`desc`/`null`; a bad value is a 422) and `summary`
    in `PUBLIC` wording.
  - **`GET /notes`** builds a `FilterParams` from the query and reuses `filter_notes` (so a list, a search and a saved
    filter select the same way; the Trash, which `FilterParams` never selects, is `trashed_notes` narrowed by the same
    `params.narrow` plus the text condition). `view=active` sorts `manual` by default, the others `updated`; the
    Trash lists the most recently deleted first, and there **`dir` without `sort` is a 400** `dir: Choose a sort to
    reverse.` (its own order isn't a sort), while for the other views it reverses the default sort. A search, or any
    of `tag`, `shared` and `updated`, spends `NOTES_SEARCH_USER`, **charged after the pattern is validated**
    (`prepare_query`), **unlike To-do's** (where a refused pattern still spends it): an empty, invalid or
    unsupported pattern is a 400 that costs nothing, and only a database timeout, which needs the query, still
    does; a plain list spends nothing. **A list of 100 notes is 4 queries** (the token's user, the
    count, the page, the tags of the page; the active-link flag is a subquery column, the search copy of the content
    is `defer`red, a Trash list adds the settings and the free-slot count once), pinned by
    `test_api_notes.py::TestQueries`. `GET /filters/{id}/notes` is the same page for a saved filter (its scope, sort
    and direction; `NOTES_SEARCH_USER`, charged after its stored pattern is validated, so a saved search that
    can't run is a 400 that costs nothing).
  - **`PATCH /notes/{id}`** applies `model_dump(exclude_unset=True)`: a key left out is unchanged, an explicit `null`
    clears `content` (to empty) and `tags` (to none), a `title` cannot be empty (a 400 `title: Give the note a title.`).
    **`base_version` is required with a `title` or `content`** (`400 base_version: Send the version you edited.`);
    tags alone, or a body with nothing in it (which spends nothing), need none. The text goes through `save_note` with
    `Editor.for_user` and the tags through `set_tags`, in one `transaction.atomic()`, so a stale version changes
    neither. A save on a stale `base_version` is a **409 `{detail, current_version, current_title, current_content}`**
    (`NoteConflictSchema`; nothing written); a save that changes nothing isn't a save, so it never conflicts.
    `POST /notes/{id}/versions/{version_id}/restore` can answer the same 409 if someone saved between the read and the
    write. A checklist box (`POST .../checklist`, `{index, checked}`) takes no version.
  - **Status codes** (`api/common.py`): **400** a service `ValidationError` (`field: message`, a plain message for one
    that belongs to no field: a note in the Trash, the cap on notes) or a hand-read query parameter; **402**
    `InsufficientCreditsError` **and any change refused because the note is locked**; **404** another user's note,
    tag, link, version or filter (never 403), a shared code that doesn't work (every reason alike) and delete-forever
    of a note that isn't in the Trash (as the web); **409** `NoteConflictError`, `CostChangedError` (the detail names the real total and
    says to send `expected_cost=N`) and **any change, copy or share refused because the note was taken down**
    (**except** `POST /shared/{code}/duplicate`, where a takedown is the same 404 as any other reason);
    **422** ninja's own; **429** the site handler. The two statuses by kind need the services to tell the refusals
    apart without reading text, so `require_writable`, `links.require_shareable` and `check_duplicable` now raise
    **`NoteLockedError` / `NoteTakenDownError`** (`services/errors.py`; `ValidationError` subclasses with the same
    non-field message, so every web caller is unchanged) and `mapped_errors` maps them first.
  - **Costs and `expected_cost`.** The API has no one to ask, so it accepts whatever a request costs **unless the
    client says what it expects** (Short URLs' rule): `expected_cost` is a field of the `POST /notes` body and a
    **query parameter** of `restore`, `duplicate` and `POST /shared/{code}/duplicate` (action POSTs with no body;
    the plan said only that they "take" it; `Query(ge=0)`: a negative value is a 422). It is passed to the service, which works the cost out again under the
    account lock and answers 409 when it differs, nothing charged. `restore` of a note that isn't in the Trash is
    returned as it is (idempotent, spends nothing). `duplicate` is the owner's `<title> (copy)`; `/shared/{code}/duplicate`
    keeps the title and needs only the JWT (the API isn't terms-gated, like the rest of it); a
    code that doesn't work is a 404 before anything else, **and so is one that stops working while the copy is
    made** (`services.duplicate_shared` re-checks on a fresh read inside; the endpoint maps its
    `LinkUnavailableError` to the same `Http404` and never a 409 "taken down", so a visitor can't learn the
    note's state). The CLI quotes `next_note_cost` (`GET /settings`) and a
    note's `restore_cost` and sends the confirmed amount, 0 included.
  - **Rate limits** are the web's: `NOTES_CREATE_USER` for `POST /notes`, `duplicate`, the shared copy and a restore that
    costs, `NOTES_EDIT_USER` for every other change, `NOTES_SEARCH_USER` for a search. **A refused request spends no
    budget** wherever the check needs no lock: the fields, the cap, the tags, the read-only state, the version of a
    PATCH (the `check_*` functions and `require_writable` run first, then the charge, then the write). That
    includes **the cap on notes for a restore** (`services.check_restorable`, the lock-free count `restore` makes
    again under the lock) and **the balance** (`services.check_can_afford(user, cost)`, a lock-free read of
    `get_balance`): `POST /notes`, `duplicate`, the shared copy and a restore that costs answer a 402 **before**
    `NOTES_CREATE_USER` is spent, so an account that can't pay, or a user at the cap who retries a restore, can't
    burn the budget on refusals. (The charge still decides atomically; a race for the last credit costs one hit.)
  - **Links.** Creating or changing one is refused on a read-only note (400 in the Trash, 402 locked, 409 taken
    down); **`DELETE` revokes** (204, idempotent, allowed whatever the note's state). `expires_at` takes a bare date
    (the end of that day in the owner's zone) **or an ISO date-time** (that instant; one with no UTC offset is read
    in the owner's zone), `null` clears it. The services took only a date, so `links._clean_expiry` and
    `_expiry_changes` now also accept a `datetime` (aware, or naive meaning the owner's zone) next to the date;
    the web, which passes dates, is unchanged. A `PATCH` with `mode: null` is a 400; `label: null` clears it.
    A refused expiry is named as the body names it (`expires_at: Choose a date that has not passed.`):
    `api/links.py`'s `API_FIELDS` renames the service's `expires_on` through `mapped_errors(fields=...)`.
  - **OpenAPI.** `docs/openapi.yml` is at **2.2.0** (a minor bump: 23 new paths, 25 new schemas, nothing existing
    changed). `TAGS` has `Notes`.
  - **CLI** (`admin/notes.py`, `inv notes ...`; `NOTES_PASSWORD`, token `~/.notes_token.<env>`): the commands are in
    the "Commands" block. On `admin/utils.py`'s shared plumbing (`api_request`, `get_headers('notes')`,
    `select_environment`, `password_from_prompt_or_env`); no password argument; every user-provided title is printed
    escaped or as `Text(...)` (Rich markup in a note title, a version title or a saved filter's name -- which
    is a table's title in `filter-run` -- shows as typed, and `[/]` can't crash a command). `get` writes **the Markdown to stdout and everything else (title, id, version,
    tags, billing) to stderr**, so `get ... > plan.md` works. `add` takes the title as words and the content from
    `--file` (`-` is stdin) or, when stdin is piped, from it; **a cost can't be confirmed when stdin was the
    content**, so a paid note then needs `--yes` (a free one just goes through). `edit` reads the note first,
    sends its `version` as `base_version` when the text changes, merges `--tag` / `--remove-tag` into the note's
    tags and prints a 409's message and the version it is at now, exit 1. Tags are given by name (or id) and
    resolved with `GET /tags`; an unknown one stops before anything is written. `duplicate` reads the note first and, when it
    was taken down, exits 1 with the server's wording (`This note was taken down and cannot be copied.`) before
    any price is asked (the cap is still the server's). Anything that can charge
    (`add`, `duplicate`, `restore`) asks first with the quoted cost and sends it as `expected_cost`; `--yes`
    skips the question and sends none. `delete` needs the Trash and asks, `unshare`, `version-restore` and
    `tag-delete` ask (`--yes` skips). `download` writes `<slugified title>.md` through a `.part` file and refuses to
    overwrite without `--force`. `list` shows what a search matched under the table.
  - **Not done / judgement calls.** No `GET /filters/counts` (the plan lists none; the Android app can count by
    running a filter), no snippets-only endpoint, no API for reports or takedown (admin only). `POST
    /notes/{id}/duplicate` also copies a note in the Trash (the service allows it; the web just doesn't offer it).
- **Tests.** `apps/notes/tests/`: `test_notes_service.py` (create, save, conflict, checklist, archive, Trash,
  purge, duplicate, reorder), `test_free_slots_and_billing.py` (slots open and close with trash and restore;
  the restore of a free note into full slots is charged and becomes paid; cost changed; insufficient credits
  roll back), `test_versions.py` (coalescing by editor and time, the cap, restore, conflicts),
  `test_tags.py`, `test_views.py` (every page, 404s, 422s, the cost flow, the conflict panel, rate limits),
  `test_wiring.py` (product, job, admin, the extended-profile AST check), `test_renewals.py` (renewals, the
  lock and its notice and email, resume order and stop, the receiver, the warning once per window, the
  job and its snapshot rule, trashed notes, the pages); PR 4: `test_links.py` (rules, expiry in the owner's
  zone, the cap, availability), `test_share_panel.py` (the owner's panel, 404s, rate limits, the share
  icon), `test_public_pages.py` (every unavailable case identical, headers, raw and download, a read link
  cannot edit, content-only edits, attribution for owner / user / anonymous, conflicts, the coalesced
  notice, the checklist, the preview, rate limits, Duplicate with and without a session and a cost),
  `test_reports.py`, `test_takedown.py`, `test_admin.py` (including the refused `code` lookups) and the link
  cases of `test_versions.py`; PR 5: `test_search.py` and `test_saved_filters.py` (see "Search and saved filters");
  PR 6: `test_api_notes.py` (list, search, create, read, change with the version and its conflicts, checklist,
  archive, Trash, restore with costs, duplicate, reorder, refusals that spend no budget (a search pattern, the
  cap on a restore, a 402), the 100-note query pin), `test_api_versions_links.py`,
  `test_api_tags_filters_settings.py` (tags, saved filters and running them, settings, the shared copy),
  `test_api_wiring.py` (the tag, a token on every route, unique schema names), the instant-expiry cases of
  `test_links.py` and `admin/tests/test_notes.py` (the CLI, HTTP mocked).
  Playwright `tests_e2e/test_notes.py` (a Python block and a table with live preview and colours, ticking a
  box, keyboard reorder, archive, Trash, restore, the conflict panel) and `tests_e2e/test_notes_sharing.py`
  (an editable link edited from a second, anonymous browser context, the owner's notice, "Someone via a
  shared link" and restoring the earlier version, the QR popup, revoking; a read-only link, raw, download,
  Duplicate asking to sign in, reporting); both run on the shared `receipts_server`. The AI plan is
  `tests_e2e/ai/notes.md` (NOTES-01 to NOTES-34) with ADM-58 to ADM-61 in `admin.md` and NOTIF-30 in
  `notifications.md`.

### World Time

`apps.world_time` (issue #269, app label `world_time`; PR 1 of 3: tabs, locations, the grid and picking a
time range; PR 2: shared events and their public pages; PR 3: the JWT API and the `inv worldtime` CLI) is a world clock in the
spirit of World Time Buddy: named tabs of locations, each row showing the hours of the home row's day on its
own clock. A product (same layer as the others), logged-in users only, **free**: no prices, no credits, and
its Costs section is one "Free" line. Layout: `models/`, `services/`, `forms/`, `views/`,
`templates/world_time/`, `static/world_time/`, `management/commands/`, `data/`, `admin.py`, `urls.py`
(mounted at `/time/`, `app_name = 'world_time'`; the shared event page is `public_urls.py`, `app_name = 'w'`,
mounted at the site root; the JWT API is `api/` + `schemas/`, mounted at `/api/time/`), `jobs.py`.

- **Models** (migration `0001_initial`). `WorldTimeSettings` (a `SingletonSettingsAdmin` singleton,
  `/admin/world_time/worldtimesettings/`: `max_tabs_per_user` 10, `max_locations_per_tab` 20).
  `WorldTimeAccount` (pk = the user, created lazily by `services.accounts.get_account`): **its row is the
  lock** every write that counts tabs or locations, or moves the home row, takes first
  (`accounts.lock_account`). `Tab` (UUID, `user` with `related_name='world_time_tabs'`, `name` up to 50,
  unique per user ignoring case by `wt_tab_name_user`, `position`). `Location` (UUID, `tab`, `geoname_id`
  null for a bare time zone, `name`, `region`, `country`, `country_code`, `timezone`, the user's `label` up
  to 60, `is_home`, `position`; partial unique constraints: one home per tab, a city once per tab, a bare
  zone once per tab). **A location keeps its own copy of what it shows and has no foreign key to a city**,
  so re-seeding the city tables can never change or delete a user's rows. `Location.title` is the label,
  else the name. The city tables are reference data: `City` (pk = the GeoNames id; `name`, `search_name`
  indexed, `country_code`, `country`, `region`, `timezone`, `population`), `CityName` (another name a city
  is known by, `search_name` indexed) and `CityData` (one row: the SHA-256 of the file the tables were
  seeded from, the counts, when).
- **City data** (`services/cities.py`, whose docstring is the long version; README "World Time: the city
  list" is the operator's). `apps/world_time/data/cities.tsv.gz` (about 0.7 MB, in the repository and the
  image) is a GeoNames extract (CC BY 4.0, credited on the page): about 32,000 cities of 15,000 people or
  more, one per line, tab-separated (id, name, country code, country, region, zone, population, other names
  joined by `|`). **It lives in the database, not in memory** (the owner's decision: tens of MB per process
  across five processes for a little-used feature, against a few MB of Postgres disk).
  `./manage.py world_time_build_cities` (a maintainer's tool, stdlib only) rebuilds it from the GeoNames dump
  (`cities15000.zip`, `countryInfo.txt`, `admin1CodesASCII.txt`; downloaded, or `--source <folder>`): other
  names only for cities of 100,000 or more, Latin script, at most 60 characters and 80 per city, airport
  codes dropped, names with no capital anywhere dropped (romanisations of another script: `li si ben`, and `porto` for
  Bordeaux; `'s-Gravenhage` stays), spellings that differ only by accents all kept (`Roma` and `Róma`: the file has no language
  to choose by), sections of a city (feature code `PPLX`) left out; deterministic
  (`mtime=0`), so an unchanged rebuild is no diff. `./manage.py world_time_seed_cities [--file] [--force]`
  (`cities.seed`) is **idempotent and a one-query no-op when `CityData.sha256` equals the file's**; otherwise,
  in one transaction under a lock on the `CityData` row (created first, so two containers starting at once
  take turns), it leaves out (and logs) a city whose zone this runtime's tz database lacks, deletes the other
  names, upserts every city (`bulk_create(update_conflicts=True)`), deletes the ones no longer in
  the file (found in Python, deleted 500 at a time: one `NOT IN` of 32,000 ids is more parameters than SQLite
  takes) and inserts the other names. About 3 s. **`docker-entrypoint.sh` runs it after `migrate`**
  (`RUN_MIGRATIONS=1`; the script is `set -e`, so the line swallows its own failure with `|| echo WARNING`:
  a failed seed must never stop the site, it only feeds one search box), and `tests_e2e/ai/serve.py` after its own; `cities.is_seeded()` (a non-empty hash) is
  what the search's "the city list has not been loaded yet" line reads. Under pytest the tables are empty:
  tests build cities with `tests/factories.py` (`make_city`, `write_city_file`), and
  `test_cities.py::TestTheRepositoryFile` reads the committed file (every zone known to `zoneinfo`, ids
  unique and sorted, names within the columns).
- **Search** (`services/search.py`, `cities.search_cities`, `services/zones.py`). `normalize` is
  `apps.core.markdown.normalize_for_search` (no accents, lower case, punctuation as spaces), applied to the
  stored names and to the query. Cities whose name, or a later word of it, starts with the query, **together
  with** cities known by another name that starts with it (`CityMatch.matched_name`, shown as "(also Lisboa)";
  of two spellings the one typed): both sets are read before the cut, then a city whose **own** name is
  the query comes first (those are read on their own, an equality on the indexed column, so a small city
  whose whole name is a common prefix -- Pau, Man, Bo -- is found however many bigger ones start with it),
  then one known by exactly that name, then the rest, the most populous first in each:
  `roma` offers Rome ahead of the smaller places that merely start with it, and `porto` offers Porto ahead
  of a bigger city that some list also calls Porto. Three queries (the exact names, an indexed prefix lookup over the other names, and a scan of the
  32,000 short city rows, since a later-word match has no btree index), none under 2 characters.
  **Time zones**: the zones a user can add are the account page's list (`timezone_choices()`: UTC and the
  canonical `Area/City` names), matched by a word of their name. **Abbreviations**
  (`zones.ABBREVIATIONS`: `PST`, `CET`, `IST` ...) are **only search aliases for real zones** -- `PST` offers
  Los Angeles ("Pacific Time (PST)"), which is on PDT half the year, so there is never a fixed-offset row --
  and an ambiguous one offers every meaning (`IST`: Kolkata, Dublin, Jerusalem). `search()` orders:
  abbreviation matches, cities (8), zones by name (4).
- **Services** (refusals are `ValidationError`s keyed by field). `tabs.py`: `list_tabs(user)` (**a user with
  none gets one, `My times`, whose only row is the account's time zone**, UTC when it is unset or not an
  addable zone, as the home), `create_tab` (a home row likewise; cap `You have too many tabs. Delete one
  first.`; `You already have a tab with this name.`), `rename_tab`, `delete_tab` (`Keep at least one tab.`).
  An account zone saved under an old name (`US/Pacific`, `Asia/Calcutta`) is read as its canonical zone
  (`zones.LEGACY_ZONES`, `addable_zone_for`).
  `locations.py`: `add_city(tab, geoname_id)` / `add_zone(tab, zone)` (`Choose a place from the
  suggestions.`, `Unknown time zone.`, `This location is already in the tab.`, `This tab is full. Remove a
  location first.`; the first row of an empty tab is its home), `set_label`, `set_home` (moves the flag),
  `remove_location` (idempotent; removing the home makes the first remaining row the home),
  `reorder_locations` (the rows named swap the positions they already hold, so a list from a stale page
  can't tie two rows; tied positions are renumbered first).
- **The grid** (`services/grid.py`, pure functions, no queries; `build_grid(locations, day, now=, formats=)`).
  The day shown is the **home row's calendar day**, local midnight to local midnight (23 or 25 tiles on a day
  its clocks change), one tile per hour; every row shows the same instants on its own clock, with the
  daylight-saving rules **of the date shown**. A `Tile` is the hour in the account's clock (`3` + `pm`, `15`,
  `5:45` and `tight` in a zone off the hour; the weekday over a short date on the tile where a local day
  starts, which is the first tile whose local date differs from the hour before -- not "hour 0", which
  happens twice or never where the clocks change at midnight -- and, off the hour, the weekday over the
  time), a `band` (`day` 8 to 18, `night` 22 to 6, else `edge`), `weekend`, and a `title` with the full local
  date and time. A `Row` adds `offsets` (UTC offset in minutes at each tile's start plus one for the end), `steps`
  (`[minute, offset]` pairs **exact to the minute**, `offset_steps`: what the script reads, so a clock change
  that falls inside a tile -- a row under a home zone off the hour -- is on the right side of it), a
  screen-reader `summary`, `now_offset`, the zone's abbreviation, `utc_text`, `diff_text` (hours from home), the clock and date now, and
  `dst_note` (`Clocks go back 1 hour on Sun 10/25/2026` when the zone's clocks change within 7 days, found by
  walking the hours ahead, `next_change`). `Grid.minutes` is the real length of the day (1,470 on Lord Howe
  Island's 24.5-hour day, whose 25th tile runs past it: a selection is clamped to it) and `Grid.refresh_at`
  when a page left open reloads itself (the end of a day shown as today, or a row's next clock change; not
  while a range is selected or a field is focused). `Grid.payload` (the first instant in ms, the number of
  tiles, `minutes`, `refreshAt`, each row's id, title, `steps`, `nowOffset`, `home`) is what the script gets: **the browser only does arithmetic with the server's
  offsets**, so the page can't disagree with the server about a zone. `parse_day` reads `?date=` (an ISO date
  within ten years of today, else today on the home row's clock, `home_today`). A stored zone that no longer
  loads is shown as UTC (`zones.tz`).
- **Pages and URLs** (`urls.py`, `views/`; every view `@login_required`; another user's tab, or a location of
  another tab, is a **404**): `world_time:home` `/time/` (the first tab), `tab` `/time/<uuid>/` (`?date=`),
  `tab-create`, `tab-rename`, `tab-delete`, `search` `/time/search/?q=&tab=` (htmx partial; a direct GET
  redirects), `location-add` (`city=<GeoNames id>` or `zone=<IANA name>`), `location-label`, `location-home`,
  `location-remove`, `location-reorder` (`ids[]`, 204). A change to the rows answers the re-rendered
  `partials/grid.html` into `#wt-grid` for htmx (with the message slots and the suggestions cleared out of
  band), a redirect to the tab (keeping the `date` every form posts) otherwise; a refusal is a 422 into
  `#wt-msg`, `#wt-search-msg` (adding) or `#wt-tab-msg` (tabs). Deleting a tab and removing a row go through the
  shared confirmation modal (plain POSTs).
- **The page** (`tab.html`, `partials/`). Tabs (`data-tabs`) with **New tab**, a pencil (rename) and a delete
  button (hidden for a lone tab). **Add a location** is a form whose suggestions
  (`partials/search_results.html`, fetched by the input's `hx-get`) are its submit buttons; Enter picks the
  first (only of the text as typed now: `data-wt-query`), the arrows walk them, Escape or a click elsewhere
  closes them, and a screen reader hears only their number (`#wt-search-status`). The day picker (core's date field; `world_time.js` opens the
  chosen day) sits between previous / next links. The grid is a horizontally scrolling list (the location
  column sticky on the left; the tiles grow to fill the row, so a whole day fits a desktop page) of sortable
  rows: handle, house icon or offset from home (tooltip: zone, abbreviation, UTC offset), the title, a live
  clock, the amber daylight-saving note, and a three-dots button that opens **Make home**, **Rename** (the
  label) and **Remove** under the name (inline, since a dropdown would be clipped by the scroller). **A row's
  Alpine state is `menu`, never `open`**: the confirmation modal around the page has its own `open`, which a
  row's would shadow (the modal then never opens). After a row's own action the grid is replaced and the
  script puts the focus back on that row's Actions button. Colours are `world_time.css` (scheme variables only, no hex).
- **Picking a time range** (`static/world_time/js/world_time.js`, the Alpine `worldTimeGrid`, one per rendered
  grid; a classic script so its `alpine:init` listener exists before Alpine starts). A selection is two
  numbers, minutes from the first instant. A click selects the hour from the half hour clicked; a mouse or
  pen drag selects a range snapped to 30 minutes (touch scrolls the grid; a tap selects); the focused hours
  take Enter (select an hour), Left / Right (move), Shift + Left / Right (longer / shorter) and Escape, with a
  polite announcement; the **Start** and **End** fields (core's time field, bound with `x_model`) set an exact
  minute on the home row's clock within the day shown. The **Selected time** card lists the range in every
  location's local time (`Thu 12/10/2026, 9:00 AM – 10:00 AM`, both dates when it crosses a midnight) in the
  account's formats (`ZTDateTime`), and **Copy times** copies those lines (the shared `copyText`). The
  selection survives a re-render of the grid (kept on `window` as two instants). Also there: the "now" line and
  the clocks (every 20 s), and reordering through core's `initSortableList` (the list gets
  `data-sortable-ready` once wired, which the browser test waits for; only a 204 counts as saved, an
  `HX-Redirect` answer -- a session that ended -- is followed, and only a 422 or 429 body is shown as it is).
- **Rate limits** (`WT_VIEW_IP` for the public event page is under "Shared events"): `WT_EDIT_USER`
  (240/min, every change; the form is validated first, so a malformed
  request spends nothing, while a refusal only the service can make -- a duplicate, a full tab -- is charged,
  as in the other products' tag and label views) and
  `WT_SEARCH_USER` (120/min; over it the search answers 204 and the last suggestions stay).
- **Admin**: the settings singleton, and read-only `TabAdmin` (locations inline), `EventAdmin`,
  `WorldTimeAccountAdmin`, `CityAdmin` and `CityDataAdmin`. `world_time` is in `CASCADE_WITH_USER_APP_LABELS`.
- **Shared events** (PR 2; `models/event.py`, `services/events.py`, `views/events.py`, `views/public.py`,
  `forms/events.py`, migration `0002_events`). An `Event` (UUID, `user` with
  `related_name='world_time_events'`, `code` unique, `secrets.token_urlsafe(16)` = 22 characters, never
  reused or edited, case-sensitive; `title` up to 120, plain text; `starts_at`, `ends_at`; `locations`, a JSON
  **snapshot** of the tab it was made from: `{name, detail, timezone, home}` per row, the name being the
  user's label when there is one) is a time range with a public link. The snapshot is the point: renaming
  rows, adding one or deleting the tab never changes what a link shows. `WorldTimeSettings` gained
  `max_events_per_user` (50, ended ones count until deleted) and `event_purge_days` (30), both with a
  `db_default` (the #102 lesson).
  - *Services.* `create_event(user, tab, *, title, starts_at, ends_at)` (account lock; `Give the event a
    title.`, `The end must be after the start.`, `An event can last at most 7 days.`, `That time has already
    passed. Choose one that has not ended yet.` (a range that has ended would be purged at once, with nobody
    told), `Choose a date within ten years of today.`, `You have too many events. Delete one first.`, `Add a
    location to the tab first.`). **`clean_times` converts both instants to UTC before it judges them**: two
    datetimes that share one `ZoneInfo` are compared and subtracted by Python on the wall clock, ignoring the
    offset, so across a clock change an end could pass as after a start it precedes (found by the review of
    #300). Titles, tab names and labels go through `services/text.clean_line` (control and format characters
    dropped: a zero-width or bidi-override text would look empty or backwards on a public page).
    `update_event` (title and/or both instants; the link and the locations stay), `delete_event`
    (idempotent), `list_events` (those not ended first, soonest first, then the ended ones; each gets
    `.ended`), `get_available(code)` (the event or `None`), `event_url` (`BASE_URL` + `/w/<code>`, never from
    a request), `qr_data_uri` (core's `qr_image.render_png` as a `data:` PNG, cached per address, stored
    nowhere), `purge_ended()` (the daily `world_time.purge_events` job: events that ended more than
    `event_purge_days` ago, in batches). `event_rows(event, formats)` is the event's time in each snapshot
    location (`Thu 12/10/2026, 9:00 AM – 10:30 AM`, both dates across a midnight, and `WET · UTC+0`), tolerant
    of a damaged snapshot; `status_text` is `Starts in 3 h 20 min` / `Happening now: ends in 40 min` / `Ended`;
    `local_range(zone, date, start, end)` turns the edit form's fields into two UTC instants (an end that is
    not after the start, as instants, is the next day's; a wall time the clocks skip that day is refused,
    `That time doesn't exist on that day: ...`; one that happens twice is its first occurrence). The zone
    label names both offsets when a location's clocks change during the event, and only `UTC+4` for a zone
    with no abbreviation.
  - *Owner pages.* The **Selected time** card of the grid ends with a "Share this time as an event" form (a
    title; the script writes the two instants into hidden `start` / `end` inputs) posting
    `world_time:event-create` (`/time/<tab>/events/`), which redirects to the event's page with a flash.
    `world_time:events` `/time/events/` (linked from the tab bar: title, the time on the event's home clock,
    the link with a copy button, an **Ended** pill, Edit, Delete; "An event is deleted N days after it ends"),
    `world_time:event` `/time/events/<uuid>/` (the link with **Copy link**, **QR code**
    (`partials/qr_popup.html`, a copy of the Notes one: products may not share templates by import, and it is
    self-contained) and **Open**; the time in each location, in the account's formats; the edit form: title,
    date, start and end **on the clock of the snapshot's home location**; Delete through the confirmation
    modal), `event-edit`, `event-delete`. Another user's event is a 404; a refusal is a 422 into
    `#wt-event-msg` / `#wt-event-edit-msg`; the form is validated before `WT_EDIT_USER` is charged, and
    **deleting is never rate limited** (it only takes something off the web). **An edit whose date and times
    are as the page showed them saves only the title**: the form has one date and whole minutes, so
    recomputing the instants would shrink an event longer than a day (the API will make those), drop its
    seconds, or stretch one in the hour a clock repeats to 25 hours. The page tells the owner what is public
    ("the title, the time and the places below (with the names you gave them)") and marks the home row; the
    public page does **not** mark it (it would say where the owner is).
  - *The public page* (`/w/<code>`, `w:event`; `/w/` is in `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`, so it is
    never terms-gated and renders the **public wording** for everyone, a signed-in owner included). GET only,
    no form. The title, the status line (kept current by `static/world_time/js/event.js`, with the server's
    sentence as the no-JavaScript fallback), **In your time zone** (Starts / Ends as `{% local_time %}`, so
    the browser's zone; UTC without JavaScript), **Around the world** (each snapshot location), a QR code.
    Nothing about the owner. Every answer is `Cache-Control: no-store, private`, `Referrer-Policy:
    strict-origin`, `X-Robots-Tag: noindex, nofollow` (the Notes reasoning), with a `noindex` meta. **Every
    link that doesn't work** (unknown, deleted, purged) is the same standalone `world_time/unavailable.html`,
    404, rendered from no context. `WT_VIEW_IP` (120/min) is charged before the lookup; over it a plain 429
    page. A code is in access logs, as `/n/<code>` is.
  - *No report form and no takedown* (the owner's decision; the owner deletes the link). What an event
    publishes is its title, its time and the snapshot's places **under the user's own labels** (free text),
    so the only way staff can remove one today is deleting the user: an admin delete was suggested by the
    review of #300 and left for the owner to decide. nginx counts `/w/` in its main zone (nothing changed in
    the `infra` repo). Staff can still see events in the read-only `EventAdmin`, which shows only
    a code's first 6 characters and refuses any `code` lookup from the query string.
  - *Privacy Policy* gained the shared-event lines (`TERMS_VERSION` bumped to `2026-11-14`, #302).
- **API and CLI** (PR 3; `api/`, `schemas/`, `admin/worldtime.py`; no migration). `/api/time/` is JWT-only
  like the other products' (router-level `auth=JWTAuth()` in `api/router.py`, tag `World Time` in `TAGS`;
  endpoint modules `tabs.py`, `locations.py`, `grid.py`, `events.py`, `settings.py` share that one `Router`;
  helpers and the status codes in `api/common.py`) and calls the same `apps.world_time.services` the web
  does, adding no rule of its own. Every body schema is `extra='forbid'` and **every schema class is prefixed
  `WorldTime`** (the spec keys a component by class name alone). Paths are relative to the mount:
  - `GET|POST /tabs` (a first `GET` makes the first tab, as the website does; each with `location_count`),
    `GET|PATCH|DELETE /tabs/{id}` (`GET` and the writes answer the tab with its `locations`; `DELETE` is a
    204, a 400 for the last tab).
  - `GET /search?q=` (`{kind, value, city_id, name, detail, hint}`; send `city_id` back as `city`, or
    `value` as `zone`; a `q` under 2 characters answers `[]` and spends nothing),
    `POST /tabs/{id}/locations` (`city` **or** `zone`: neither is a 400 `Send city or zone.`, both `Send
    either city or zone, not both.`; an optional `label`; the row and its label are one transaction), `PATCH
    /tabs/{id}/locations/{location_id}` (`label`, `null` or empty clears it; `home: true` makes it the home,
    `false` is a 400; a body that changes nothing spends nothing), `DELETE` (204), `POST
    /tabs/{id}/locations/reorder` (`{ids}`, at most 500; answers every row in order).
  - `GET /tabs/{id}/grid?date=` (the home row's day, default today on its clock; a malformed date, or one
    more than ten years away, is a 400): `{date, today, start, hours, minutes, rows}`, each row with its
    location, `zone_name`, `utc_offset_minutes`, `minutes_from_home`, `now_offset_minutes`, `steps` (the
    `[minute, offset]` pairs the website's script uses), `dst_note` and one tile per hour (`local` wall clock,
    `band`, `weekend`, `day_start`). `GET /tabs/{id}/times?at=` is every location at one instant (default
    now; `at` without an offset is read on the home row's wall clock, where a time its clocks skip is a 400
    and a repeated one its first occurrence; more than ten years from now is a 400, which also keeps the
    conversions inside the calendar; the answer's `at` is always UTC): what the CLI's `now` prints. Neither is
    rate limited (no query beyond loading the rows).
  - `GET|POST /events` (`{tab, title, starts_at, ends_at}`; the list is not paged: the cap bounds it),
    `GET|PATCH|DELETE /events/{id}` (`PATCH`: title and/or both instants, an explicit `null` is "not sent";
    `DELETE` is never rate limited). An event is `{id, title, starts_at, ends_at, url, ended, locations,
    created_at, updated_at}`, each location with its wall clocks (`starts_local`, `ends_local`) and its offset at the start and at
    the end (`utc_offset_minutes`, `ends_utc_offset_minutes`).
    `GET /settings` is the caps, the caller's counts and `cities_loaded`.
  - *Status codes*: **400** a service `ValidationError` (`field: message`, a message that belongs to no field
    plain) or a hand-read query parameter (`date`, `at`); a `tab` in the body of `POST /events` that isn't the caller's
    (`tab: Choose one of your tabs.`, like the other products' body references); **404** another user's tab,
    location or event in the path (also a row of another tab under the caller's own tab); **422** ninja's own; **429** the site handler. No 402: the app is
    free. *Rate limits* are the web's (`WT_EDIT_USER`, `WT_SEARCH_USER`, which the API answers with a 429
    where the website's search answers 204), charged after the checks that need no write (`clean_name`,
    `clean_label`, `clean_title`, `clean_times`, "both ends of a new time", `locations.check_city` /
    `check_zone`, `tabs.check_deletable`, a one-letter search, an empty reorder), so those refusals spend
    nothing; what only the locked write can refuse (a duplicate, a full tab, the cap) is charged.
  - *Wall clocks and text.* Instants are ISO 8601; a location's local time is a wall clock,
    `YYYY-MM-DDTHH:MM` with no offset (`common.wall_clock`), never an instant in disguise. The one sentence
    the API returns, `dst_note`, is the **public wording** whatever the account's formats.
  - *OpenAPI*: `docs/openapi.yml` is at **2.6.1** (2.6.0 added 11 paths and 18 schemas, nothing existing
    changed; 2.6.1 is the review's wording and the two added fields).
  - *CLI* (`admin/worldtime.py`, `inv worldtime ...`; `WORLDTIME_PASSWORD`, token
    `~/.worldtime_token.<env>`; on `admin/utils.py`'s shared plumbing; the commands are in the "Commands"
    block). A tab is named by its name (ignoring case) or id, the first tab when `--tab` is left out; a
    location by what its row is called, its place name or its id (a name that fits two rows asks for the
    id). `now` prints a table of every location's time, date, offset from home and zone, for now or `--at`;
    `add` searches and, when several places match, lists them and asks which (no default: a bare Enter
    adds nothing, 0 cancels; `--first` takes the first;
    `--city` / `--zone` name one exactly); `tab-delete` and `remove` ask first (`--yes` skips). Names are
    printed escaped or as `Text` (Rich markup in a tab's name shows as typed, table titles included). **Events are in the API but not in the
    CLI** (the owner's choice). Tests: `admin/tests/test_worldtime.py` (HTTP mocked, no Django).
- **Not done**: reordering tabs, an add-to-calendar export, events in the CLI, a staff delete for events.
- **Tests**: `apps/world_time/tests/` (`test_cities.py`: the file, seeding, search; `test_zones.py`;
  `test_tabs_locations.py` (with a lock spy); `test_grid.py`: zones, clock changes inside a tile and at
  midnight, formats, shading, the note;
  `test_views.py`; `test_wiring.py`; `test_events.py`: the event rules, the owner's pages, the public page
  and its headers, the purge, the admin), the Playwright `tests_e2e/test_world_time.py` (on the shared
  `receipts_server`: the grid, a clock change inside a tile, sharing an event and opening it from a second
  context in another time zone) and the AI plan `tests_e2e/ai/world_time.md` (WT-01 to WT-14) with ADM-62
  and ADM-63 in `admin.md`; `test_api.py` (over the real `/api/time/` URLs: wiring and tokens, every
  endpoint, refusals that spend no budget, the grid's query count) and `admin/tests/test_worldtime.py`.
  **Locally, pytest uses the database of `.env.local` when that file is present**
  (Postgres, with `--reuse-db`): after a new migration run it once with `--create-db`.

### W-9 Tracker

`apps.w9` (issue #360, **phases 3a, 3b, 4, 5a, 5b and 5c**; app label `w9`; mounted at `/w9/`, `app_name = 'w9'`) keeps the W-9 forms vendors
send the user so that they can go to accounting, who decide whether each vendor gets a 1099. A product (same layer
as `receipts`, `ProductApp(label='w9', name='W-9 Tracker', icon='fas fa-file-signature', costs=...)`, registered after
World Time in `INSTALLED_APPS`) that **uses the shared vendors** (`apps.vendors`, see "Vendors"): a W-9 is filed under
a vendor Receipts uses too. **3a** built the pages, the storage and the fields typed in; **3b** reads an uploaded W-9
with the AI (below, "Reading a W-9"): 1 credit a reading (`W9Settings.price_per_file`), plus the daily storage. Without
the AI configured (`services.ai.is_configured()`: no key or no model) it is exactly 3a: an upload completes to
`needs_review`, nothing is charged and the user types the fields. **Phase 4** sends W-9s to accounting (below,
"Sending W-9s to accounting"): free, an emailed link that opens only with a code. **Phase 5a** receives W-9s by email (below,
"Receiving W-9s by email"). **Phase 5b** asks a vendor for a W-9 with a link (below, "Requesting a W-9 from a vendor"). **Phase 5c** downloads W-9s as zip files and a CSV (below, "Exports"). Not built: the JWT API and CLI (the rest of phase 5): there is no API (`docs/openapi.yml` is unchanged) and no `inv w9` command. Layout like
Receipts: `models/`, `services/`, `views/`, `forms/`, `templates/w9/`, `static/w9/js/`, `templatetags/w9_ui.py`,
`admin.py`, `checks.py`, `jobs.py`, `urls.py`.

- **Models** (`migrations/0001_initial`; every new column has a `db_default` as well as `default`, the #102
  lesson, and a test inserts rows naming only the old columns). `W9Settings` (singleton, superusers,
  `/admin/w9/w9settings/`): `price_per_file` (1, credits per reading), `ai_reading_enabled` (on: the switch, see "Reading a W-9"), `max_pdf_pages_to_ai` (3), `max_ai_attempts` (3),
  `max_file_bytes` (15 MB), `allowed_types` (PDF,
  JPEG, PNG, HEIC, WebP; validated in `clean()` like Receipts'), `trash_days` (30), `share_days` (14, phase 4).
  `W9Account` (pk = the user; created lazily by `services.accounts.get_account`, **the lock row**; storage billing
  columns `stored_bytes`, `last_billed_at`, `accrued`, `billed_days`, `frozen_at`, like `ReceiptsAccount`). `W9Form`
  (UUID; `user`; `vendor` FK to `vendors.Vendor`, **`RESTRICT`**, null, `related_name='w9_forms'`; `file_key`,
  `original_filename`, `size_bytes`, `content_type` (sniffed), `sha256`, `upload_checksum_sha256`, `uploaded`;
  `status` `received` / `processing` / `waiting_for_credits` / `ready` / `needs_review` / `failed` (without the AI an upload
  completes to `needs_review` and saving it with a vendor **and** a legal name makes it `ready`; with it an upload is
  `received` and the reading moves it on, "Reading a W-9"); `failure_reason` (`not_a_w9`, `multiple_forms`,
  `unreadable`, `too_large`, `extraction_error`) and the reading's bookkeeping, Receipts' columns (`attempt_id` (nullable: a
  row written before reading existed), `attempts`, `next_attempt_at`, `processing_started_at`, `charged_attempt_id`,
  `credits_charged`, `refunded_at`, `last_error`, `ai_confidence`), `preview_key` / `preview_size_bytes` (the JPEG of a
  HEIC), all with a `db_default` (migration `0002_reading_the_form`); the
  fields read from the form `legal_name`, `business_name`, `tax_classification` (individual, C corp, S corp,
  partnership, trust, LLC with `llc_tax_class` C/S/P, other with `other_classification`), `exempt_payee_code`,
  `fatca_code`, `address` (one multi-line text), `tin_type` (`ssn`/`ein`/`''`), `tin_last4`, `signed_on`,
  `form_revision`; `notes` (the user's, 5,000), `user_edited_fields` (what a reading never overwrites), `sent_at` + `sent_note`,
  `deleted_at` (Trash), `created_at`, `updated_at`; indexes `(user, deleted_at, uploaded, -created_at)`,
  `(user, vendor)`, `(user, status, sent_at)`). `W9Decision` (`user`, `vendor` **`RESTRICT`**, `tax_year`, `decision`
  `undecided`/`needed`/`not_needed`, `note`, `decided_at`; unique `(user, vendor, tax_year)`): **per vendor per tax
  year, not per form**, so a newer W-9 keeps the earlier decisions.
- **The full taxpayer ID is never stored, shown, logged or echoed.** `tin_last4` takes exactly four digits
  (`services.actions.clean_tin_last4`: `4417`, and the masks people copy, `••4417`, `xx4417`, `***-4417`); a number
  with **more than four digits** is refused with "Only the last 4 digits are kept." (and anything else not four
  digits with "Enter the last 4 digits of the number.") before anything is written, and the typed value is not put
  back in the error. **Every free-text field refuses a whole number too** -- the names, "other", the two codes, the address,
  the form revision, the notes (`clean_fields`), the sent note and a decision's note -- (`contains_full_tin`: nine digits in
  a row, or the `NNN-NN-NNNN` / `NN-NNNNNNN` shapes with a separator between the groups, never across a line) with "Only
  the last 4 digits are kept. Remove the full number." keyed to the field and never echoing the value. **There is one
  definition of the shape and of the separators**, `services/tin.py`, shared by the typed path and the AI path (review of #369:
  the AI's own copy used to miss `123–45–6789` with en dashes and so did the typed path in the names): whitespace of every
  kind (no-break and the other Unicode spaces too), every hyphen and dash (`-`, U+2010 to U+2015, the minus sign and its
  look-alikes) and `.`, `/`, `_`, `,` and the middle dots. A ZIP or ZIP+4
  (`12345-6789`, `78701–1234`), a ten digit phone number and the common phone formats pass. A save that is refused writes nothing, and the
  detail view is `@sensitive_post_parameters('tin_last4')`, so a typed number never reaches an error report. The rest of the
  number stays only inside the file. The admin shows `EIN ••4417` and never a
  file key, preview key, SHA-256 or checksum (`W9FormAdmin.exclude`). **The AI is held to the same rule** ("Reading a W-9").
- **Storage** (`services/storage.py`): the shared app bucket, keys `w9/users/<user_id>/files/<form_id>` (id only, never the
  name; everything of a user under one prefix, so deleting an account is one `delete_prefix`), `signature_version='s3v4'`.
  **Optional, unlike every other product's**: settings `W9_S3_BUCKET`, `W9_S3_REGION` (defaults to `AWS_REGION`),
  `W9_S3_ENDPOINT_URL`, `W9_AWS_ACCESS_KEY_ID`, `W9_AWS_SECRET_ACCESS_KEY`, **not in `config/secret_checks.py`**
  (the IAM scope for `w9/*` is the infra repo's and was not there; `.env.example` documents them, blank).
  `storage.is_configured()` is true when a storage instance was installed (tests, the e2e server) or the bucket and
  both keys are set. **While it is false** every page says "W-9 uploads aren't set up on this site yet." (a
  notice, `partials/unconfigured_banner.html`, from `render_page`), the upload page disables its buttons, `start` and
  `complete` answer **503** `{error, unavailable: true}` (`StorageNotConfiguredError`, a `ValidationError`), downloads and previews are
  refused with a message and the purge and cleanup jobs do nothing; the lists, decisions, the vendor pages and Trash
  restore all work. `apps.w9.checks` warns `w9.W001` about a *partial* configuration (a Warning, never an Error:
  `migrate` runs the checks). Tests install `FakeW9Storage` (Receipts' fake) in an autouse fixture, which turns it on;
  the e2e server swaps in `W9E2EStorage` at `/__e2e__/w9-s3/` and, in real-services mode, points the `W9_*` settings at
  the shared Floci bucket (`tests_e2e/real_services.py` checks it in the preflight).
- **Uploads** (`services/uploads.py`, Receipts' pattern; JSON endpoints in `views/uploads.py`): `start_upload` (not
  configured -> `StorageNotConfiguredError`; frozen -> `AccountFrozenError` 402; size 1 byte to `max_file_bytes`; the
  claimed type normalised, falling back to the extension; a base64 SHA-256; an optional `vendor` of the user's,
  `?vendor=<id>` on the page / `vendor_id` in the body, which files the new W-9 under it from the start, though nothing
  vets the vendor until the form is saved; a presigned single PUT with `Content-Length` and the checksum signed in) and
  `complete_upload` (HEAD size, read back, compare the SHA-256 **unconditionally**, `services/sniff.py` reads the
  **magic bytes** (a copy of Receipts' sniffer: PDF, JPEG, PNG, WebP, HEIC), the contents must match the claimed type;
  **a rejected upload deletes the object and the row** and raises, since there is nothing to review; success is one
  conditional `UPDATE ... WHERE uploaded=false`, `stored_bytes` + the size, status `needs_review`). `abandon_upload`
  and the hourly `w9.cleanup_uploads` job remove uploads not completed within 24 h. `POST /w9/upload/start/` (422
  rejected or an unknown / foreign vendor, 402 frozen, 503 not configured, 429; **validated first, charged after**:
  `uploads.check_upload` makes every refusal -- storage, frozen, vendor, size, type, checksum -- with no writes before
  `W9_UPLOAD_USER` is spent, so a refused request spends none of it) and `POST /w9/upload/<id>/complete/`
  (422, 503, 429, 404 another user's); `whole_number` for the size. Rate limits `W9_UPLOAD_USER` (60/hour),
  `W9_UPLOAD_COMPLETE_USER` (240/min, charged **first**, like Receipts') and `W9_DOWNLOAD_USER` (60/min).
  `static/w9/js/upload.js` is Receipts' script with the vendor id and W-9 wording (products can't share a static
  file); `core`'s `initDropZone` and `initClipboardPaste` are shared.
- **Filling a W-9 in** (`services/actions.py`, `forms/w9.py`, `views/detail.py`). `clean_fields` validates what is typed
  (only the keys present; keyed `ValidationError`s; text collapsed, codes upper-cased, an address's lines kept, a
  classification clears the LLC class / "other" text that doesn't belong to it). `update_w9(form, data)` saves
  them and the vendor: `vendor` (the typed name) with the picked `vendor_id` counting **only while the text still is that
  vendor's name** (`resolve_vendor`, which only reads; an unknown or foreign id is `vendor_id: Unknown vendor.`); a
  name no vendor has **creates one, vetted** (the user confirmed it, `create_with_alias`), an existing one found by name
  or key is used and vetted; an empty `vendor` takes it off; a key that isn't sent leaves the field alone. **The legal and
  business names become aliases of the vendor** (`VendorAliasSource.W9`) with `ensure_alias`, **never `point_alias`**: a
  key another vendor holds is not taken. The status is `ready` with a vendor **and** a legal name, else `needs_review`
  (a W-9 being read, `received`/`processing`, keeps its status). The vendor it leaves goes through `drop_if_orphan`. The
  fields the user changed are added to `user_edited_fields`. **Lock order**: the vendor first (`lock_vendor`,
  `FOR NO KEY UPDATE`), then the W-9 row (`select_for_update(of=('self',))`), as everywhere vendors are involved. **The vendor
  is read again under its lock** (`lock_vendor` now returns the row, or `None` when it is gone): one merged away or deleted in
  another tab since it was looked up is `vendor_id: That vendor no longer exists. Reload the page and try again.` (a 422), never
  a foreign key to a deleted row. A save with **no `vendor` key** still locks the W-9's own vendor first (the aliases are written
  for it), reading its id just before and checking under the W-9's lock that it did not change (a merge in between: "This W-9 was
  changed in another tab. ..."). A trashed
  W-9 ("Restore the W-9 before changing it.") and an unfinished upload cannot be saved. `forms.W9Form` is the page's
  form (Receipts' `ReceiptForm` shape: it runs the services' checks to report every problem at once; the date is ISO
  only, what the date field sends). The view (`POST /w9/<id>/`, htmx or plain) answers a 422 with `Label: message` lines
  into `#w9-form-msg` (field errors under the fields, `apps.core.field_errors`) or, on success, a flash "Saved." and a
  redirect; a typed spelling of an existing vendor adds "Filed under your vendor X. ...". **No rate limit and no
  charge** on a save (one owner-only write, like Receipts' form).
- **The vendor is offered, never filed silently.** For a W-9 with no vendor whose names match one of the user's
  (`vendors.lookup_vendor`, the **business name first, then the legal name**, read-only: a GET creates nothing) the page
  prefills the vendor field with it (and its id) and says "The name on this W-9 matches your vendor **X**. It is filled
  in above: save to file the W-9 under it, or change the vendor."; nothing is filed until the user saves. The field is the
  shared `vendorCombobox` (`static/vendors/js/vendor_combobox.js`, suggestions from `vendors:suggest`) in
  `partials/vendor_field.html` (a simpler cousin of Receipts', with no "teaching" hint).
- **The W-9 page** (`/w9/<id>/`, `views/detail.py`, `detail.html`): the file on the left (a presigned **inline** URL for a
  PDF or a JPEG/PNG/WebP image; **HEIC has no preview** here, Receipts' conversion child is not copied: "There is no
  preview for this kind of file. Download it to open it."; **Download original** is `GET /w9/<id>/download/`, a
  `private, no-store` redirect to a fresh attachment URL, `W9_DOWNLOAD_USER`; a frozen account sees "Previews and downloads
  are paused until you add credits." and a site with no storage "W-9 files can't be shown until the site's storage is set
  up."), "Earlier W-9s from this vendor", and on the right the form and the **Accounting** box: **Mark as sent** (an
  optional note, `POST /w9/<id>/sent/`, stamps `sent_at` with a conditional `UPDATE`, never twice; `Mark as not sent` clears it;
  both refused on a trashed W-9; **marking needs a ready W-9** (a vendor and a legal name): otherwise "Finish the W-9 (vendor
  and legal name) before marking it as sent." as a 422 / flash, the button is replaced by that line, and the bulk action
  ignores W-9s that aren't ready; the "Sent <date>" pill converts the datetime to the user's zone like the page's date). The
  page is `Cache-Control: private, no-store` (it embeds a presigned URL), and the **1099 decision for the current tax year** (see below). **Move to trash**
  (confirmation modal, `POST /w9/<id>/trash/`) and a trashed W-9 opens read-only (`<fieldset disabled>`) with **Restore**.
  Another user's W-9, or one with `uploaded=False`, is a **404** on every endpoint.
- **1099 decisions** (`services/decisions.py`, `views/decisions.py`, `POST /w9/decisions/`: `vendor`, `tax_year`, `decision`,
  `note`, `ctx` = `page` or `vendor`). A year with no row is "not decided"; setting it back to "not decided" **deletes the
  row unless it has a note**; the years that can be set are the current one **by the user's own calendar**
  (`current_tax_year`, `user_today`) and the four before it (`decision_years`); `set_decision` takes the vendor lock first
  (and reads the vendor again under it: one that is gone is `UnknownVendorError`, a 404 in the view)
  and uses `update_or_create`. htmx answers `partials/decision_box.html` (the W-9's page, this year only, the radios
  save on `change`) or `partials/vendor_section.html` (the vendor page's card, five years of radios); a refusal is a 422
  into `#w9-decision-msg` / `#w9-vendor-msg`; without htmx a flash and a redirect to the same-site `next` (else the vendor's
  page). Another user's vendor is a 404. No rate limit and no charge.
- **The dashboard** (`/w9/`, `views/dashboard.py`, `services/listing.py`, `forms/filters.py`; `w9:list` is its htmx partial
  with `HX-Push-Url`, a direct GET redirects). Tabs with counts, in this order: **To send** (the default: `ready` and not
  sent), **Sent**, **Missing W-9** (amber badge) and **All** (also the ones that `needs_review`, with a pill); a search over
  the names on the form, the vendor's name and the file's name; 50 per page; header links **Vendors**
  (`/vendors/?from=w9`), **Trash** and **Upload W-9**. A row: the legal name (link), classification, `EIN ••4417`, the vendor
  (link to `vendors:detail?from=w9`), the signing date, **this year's receipts total from the other apps**
  (`registry.activity_of` for the page's vendors, one query per app that has the hook: "no receipts" when none) and the
  status pill (**To send** / **Sent <date>** / **Needs review**) plus the pill of this year's decision. The **bulk
  "Mark as sent"** is on To send only: the checkboxes belong to a hidden `#w9-bulk` form through their `form` attribute (the
  Vendors page's trick, so the filter form never sends them), `POST /w9/sent/` (at most 200 ids; foreign, trashed, unfinished
  and already-sent ones ignored, one `UPDATE`), answered with the list as the user was looking at it (`HX-Current-URL`).
  **Missing W-9** (`listing.missing_vendors(user, year, vetted_only=True)`): the vendors with **activity in the year in
  any app** and **no live W-9** (finished upload, not in the Trash), by name, with the count, the totals **by currency (never
  added)**, the last date and **Upload W-9** (`?vendor=<id>`); the year select offers this year and the four before, "Vetted
  vendors only" is ticked by default (`filters_posted` marks a submitted form so an unticked box means "off"; the URL
  carries `vetted=0` only then), and the select and the box refresh the list with their own `hx-get` + `hx-include`
  (inside the swapped partial, so the usual `from:` listeners would be lost). Three queries however many vendors. **The rows
  are built only on the Missing tab**: the other tabs' number is `listing.missing_count` (the apps' activity, the heavy part,
  and one `COUNT`, no vendor rows, totals or sort).
- **On the shared Vendors pages** (`services/vendors.py`, registered from `W9Config.ready()` as `VENDOR_USE`, label
  `w9`, `noun='W-9 records'`, `singular='W-9 record'`: a W-9, a decision or (5b) a request for a W-9, any blocks a delete): `count` / `exists` (the guards: **W-9s of any state, the Trash and unfinished uploads included,
  decisions and requests**), `annotate` (`w9_count`, the display number: finished uploads not in the Trash, so a vendor with only a trashed
  W-9 or a decision still can't be deleted and the refusal says "still has W-9 records"), `reassign` (a merge moves the W-9s, the requests and the remembered request address; a
  **decision clash** on one tax year keeps the kept vendor's unless it is "not decided" and the other one is decided, then
  the decided one is taken; among several merged vendors the one updated last wins; the rest are dropped; **the dropped row's
  note is joined to the winner's** (`join_notes`, a blank line between, not repeated, cut to the note's limit), never lost), no `renamed` or
  `merged` (the legal name is the form's own), `column` (**W-9**: "On file, sent" / "On file, to send" / "On file, needs review"
  linking to the current W-9 (the live one **signed last**, undated last), **Missing** (amber, links to
  `/w9/upload/?vendor=<id>`) for a vendor with no W-9 and activity this year, else a dash; one query for the forms plus the
  activity of this year), `section` (the card: the current W-9, **1099 decisions** for five years, each with radios that
  post to `w9:decision` with `ctx=vendor`, and **Earlier W-9s**; the header link reads "Upload a new one" or "Upload a W-9") and
  `tabs` (**No W-9**, key `no_w9`: `without_live_form`, an `Exists`). A switched-off W-9 Tracker keeps its column and card, and
  the account menu's **Vendors** item shows while Receipts *or* W-9 Tracker is on.
- **Trash** (`views/trash.py`, `/w9/trash/`): trashed W-9s with the days left (`W9Settings.trash_days`); **Restore** and
  **Delete forever** (a confirmation modal, plain POSTs with flash messages). `lifecycle.purge_form(form, trashed_before=)`
  decides from the row as it is now under its lock (still trashed, trashed before the cutoff), deletes the object from S3 **under
  that lock with the row** (a failure leaves everything for the next run), subtracts the bytes and `drop_if_orphan`s the
  vendor. The daily `w9.purge_trash` job (`lifecycle.purge_trash`, per-row `try/except` + `logger.exception`, paged, doing
  nothing without storage). A `pre_delete(User)` receiver queues `lifecycle.delete_user_storage` (one `delete_prefix`, retried
  after 5 min, 30 min, 2 h, 6 h like Receipts').
- **Storage billing** (`services/metering.py`, Receipts' twin; `W9Account`): the daily `w9.meter_storage` job (the
  shared `BillingSettings` price through `billing.storage_charge`, `last_billed_at` advanced one period at a time, ledger line
  "W-9 Tracker storage, day N", `source='w9'`), `InsufficientCreditsError` **freezes** the account (`frozen_at`, the email
  `Your W-9 Tracker storage is paused`, **one** in-app notice, key `w9_account:frozen`, source `w9`, url the dashboard, both in
  the freeze's transaction and a savepoint of their own). Frozen: uploads, previews and downloads are refused, **nothing is
  deleted**, the lists, forms and decisions keep working, the frozen days are never billed. The `credits_added` receiver
  (`weak=False`, never raising, queues only for an account that is frozen) queues `resume_account`, which unfreezes once the
  balance covers a day (`daily_storage_cost`, at least 1) with `last_billed_at = now` and deletes the notice; the daily job
  also resumes the accounts that were **already frozen before its own metering pass** (the snapshot rule). The
  tasks run on the **`default` queue** (the reading's own task is on `receipts`, below: no worker or compose change either
  way). The `credits_added` receiver also acts for a user whose W-9s are `waiting_for_credits` (see "Reading a W-9"). The email goes to a
  confirmed address of an active account only, its HTML autoescaped, nothing user-controlled in the subject.
- **Costs page** (`services/costs.py`): the reading line says it is charged on upload or on an email from an accepted sender, "Read a W-9 again" also covers "Read it" on an emailed W-9 nobody vouched for, "Store W-9s" at the shared storage rate, and a free line; the usage lines say what is stored
  (`storage_usage`) and whether storage is paused; it creates no account. It also lists "Read a W-9 with AI" (per file,
  charged on upload, refunded when unreadable) and "Read a W-9 again" (per run, "You confirm the cost first"), both from
  `W9Settings.price_per_file`, **always shown**; the first line's note says reading is not switched on when it is off.
- **Admin** (`admin.py`): `W9SettingsAdmin` (superusers), and read-only `W9FormAdmin` (filters status (the reading's
  statuses included), failure reason, classification, in the Trash, sent; search by the legal and business names, the vendor and the owner's email; the **Taxpayer ID** column is
  `EIN ••4417`), `W9DecisionAdmin`, `W9AccountAdmin`; none with add, change or delete. `w9` is in
  `CASCADE_WITH_USER_APP_LABELS`, so deleting a user works (a W-9's S3 objects go through the receiver above).
- **Privacy Policy and Terms**: `privacy.md` has the **W-9 Tracker** bullet (files containing taxpayer ids stored as they are,
  what is typed in, **only the last 4 digits**, decisions, the filing under a vendor and the aliases it adds), the retention
  line (kept until deleted, the Trash period, decisions kept until the vendor is deleted, storage billed) and "W-9s" in the
  list of what the user can delete; `terms.md` names the product. Phase 3b's lines (W-9 files, pages and text are sent to the
  AI model, which sees the whole form; only the last 4 digits are asked for and kept, the reply is not kept) are in the
  AI paragraph of section 2 of `privacy.md`. `TERMS_VERSION` and `EFFECTIVE_DATE` are **`2026-11-30`** (every signed-in
  user is asked to accept again): 3a bumped them to `2026-11-29`, 3b did not, and phase 4 (accounting contacts, shares, the
  download log) bumped them again.
- **Reading a W-9** (phase 3b; `services/processing.py`, `ai.py`, `documents.py`; migration `0002_reading_the_form`). Receipts'
  pipeline (see "Receipts" > Processing, which has the long reasoning) applied to a W-9, **copied, not imported** (products may not
  import each other; promoting the runner to `core` is a follow-up).
  - **On or off** (`services.ai.reading_enabled()`, **the one answer every place asks**): the admin's switch
    `W9Settings.ai_reading_enabled` (default on, `db_default` too, on the singleton page) **and** `ai.is_configured()` (a client was
    installed -- tests, the e2e server -- or `OPENAI_API_KEY` **and** `OPENAI_W9_MODEL`, falling back to `OPENAI_RECEIPTS_MODEL`, are
    set; since that fallback is required in prod, reading is on by default at deploy and the switch is how staff turn it off).
    Off: `complete_upload` leaves `needs_review`, nothing is queued or charged, the "Read again" button is absent (and refused:
    "Reading W-9s is switched off on this site. Fill in the details yourself."), the upload page and the Costs page say reading is
    off. On: `complete_upload` sets `received` with a new `attempt_id` and `enqueue_processing`s it on commit.
    **Nothing is stranded when it goes off** (`processing.give_up_reading`): a task that runs while off (`process`) and the
    `retry_due` job move every `received` and `waiting_for_credits` W-9, and every `processing` one older than 30 minutes (its
    worker is gone), to `needs_review` (`ready` when it already has a vendor and a legal name), with conditional writes keyed on the
    status and `attempt_id` it read under the row lock, and **return what the attempt was charged, once** (the `refunded_at`
    compare-and-swap, "W-9 reading cancelled"); and `update_w9` accepts the owner's edit of such a W-9 (`actions.may_take_over`: a
    `waiting_for_credits` one always; `received`, or a stale `processing`, while reading is off) -- a W-9 a worker is on is still
    refused until it settles. Settings `W9_AI_TIMEOUT_SECONDS` (60) and
    `W9_AI_MAX_RETRIES` (1) (the call is on a worker, not a request); `w9.W002` warns about a key with no model (a Warning, never an Error).
  - **Queue.** `process_w9(form_id)` is `@task(queue_name='receipts')`: **the `receipts` queue and its worker are the queue for slow
    document work** (Receipts' reading, W-9s), so no worker, supervisor or compose change. The worker plus `W9_DOCUMENT_MEMORY_MB` is the
    memory a container must have room for (the same child, one at a time per worker).
  - **The claim and the charge** (`processing.claim`): one conditional `UPDATE` moves `received` / `waiting_for_credits` to `processing`
    (not before `next_attempt_at`, uploaded, not in the Trash), then in the same transaction `spend_credits(price_per_file, source='w9',
    description='W-9 Tracker: reading: <file name cut to 60>')` **once per `attempt_id`** (`charged_attempt_id`; a price of 0 skips it; a
    row with no `attempt_id` gets one). A frozen account or too few credits parks it in `waiting_for_credits`, nothing charged.
  - **Preparing and asking** (outside any transaction): the object is read, `documents.prepare_input` (a copy of Receipts' child runner:
    `python -I documents.py`, `RLIMIT_AS`/`RLIMIT_CPU`, a wall-clock timeout, own session, minimal environment, an unprivileged child
    user, `oom_score_adj`, the `#started` marker; `W9_DOCUMENT_SANDBOX` (off under pytest), `_MEMORY_MB` 1024, `_CPU_SECONDS` 25,
    `_TIMEOUT_SECONDS` 60, `_CHILD_USER` `nobody`; `apps.w9.checks`: `w9.E001`/`E002` only for a memory or timeout that cannot work,
    `W003`-`W005` warnings, `W006` the child self-test on a tiny PNG, skipped with the sandbox off or under `DEBUG`) turns an image
    into one JPEG and a PDF into its text **plus its first `max_pdf_pages_to_ai` pages as images** (a W-9's checkboxes and signatures
    are not text); HEIC becomes JPEG. The two kinds of failure are Receipts': over the budget is `too_large` (refunded, not re-run-able),
    anything that says nothing about the file (`DocumentChildError`) is retried. **A HEIC's JPEG is stored as the preview**
    (`preview_key` `w9/users/<user>/previews/<form id>.jpg`, `preview_size_bytes` counted in `stored_bytes`, deleted with the W-9;
    deleted again when the write after it matches nothing), and the page previews a HEIC through it (`files.preview_url`).
  - **The AI call** (`services/ai.py`): `apps.core.services.ai`'s client factory and `unwrap_json`, `get_client()`/`set_client()`,
    strict `json_schema` with every property required (`is_w9`, `form_count`, the fields, `tin_type`, **`tin_last4`**, `signed_on`,
    `form_revision`, `confidence`). **The prompt asks for the last 4 digits only and never the whole number, and the validation
    guarantees it** (`ExtractedW9`, `extra='ignore'`): `tin_last4` is kept only as exactly 4 digits (a whole 9-digit number sent anyway is
    cut to its last 4; anything else is dropped); every free-text field has a run of 5 or more digits (joined by the separators of `services/tin.py`: whitespace,
    any dash, dots, slashes, underscores, commas, middle dots) masked to `••` + its last 4 (`mask_digit_runs`), and a code that held
    such a run is dropped; the **address and the form revision keep their own numbers** (a ZIP, `Rev.
    3-2024`) and only text *shaped like* a taxpayer ID is masked there (`redact_full_tin`: 9 digits, `NNN-NN-NNNN`, `NN-NNNNNNN`, with
    any of those separators); then `processing.read_values` runs the values through `actions.clean_fields` (the rules a typed value
    follows) and **a value it refuses is left empty rather than failing the reading**. **The raw reply is not stored** (no `ai_result`):
    only these validated fields and the confidence. A reply that doesn't parse is logged by its **length and a short SHA-256 prefix, never
    its text**, and the error raised carries no values. Bad enum values (a classification that is no choice, a TIN type, an LLC class) and
    an unusable date (before 1990, after 2100) become "missing". **An `is_w9` that is not a boolean is an invalid reply** (a
    transient failure, retried), never a W-9 that gets charged and filled in.
  - **The result** (`_apply_result`, under the row lock, only while `processing` for the same `attempt_id`): `form_count > 1` ->
    `failed`/`multiple_forms`; not a W-9 (or none) -> `failed`/`not_a_w9` (**both stay charged**: the AI answered); otherwise the fields
    are filled **except `user_edited_fields` and `notes`**, the classification the user chose decides what goes with it (an LLC class
    only for an LLC, "other" text only for Other), and the W-9 is `ready` when it has a vendor **and** a legal name and the confidence is
    at least `LOW_CONFIDENCE_THRESHOLD` (0.5, or the user typed the legal name), else `needs_review`. **The vendor is never filled in**:
    the page keeps *offering* a match (`lookup_vendor`), the user saves to confirm; an upload made for a vendor (`?vendor=`) keeps it. A
    W-9 trashed while read still gets its result. **A re-read never blanks**: a field the reading missed (empty) keeps what the W-9
    already holds (`_fill_fields`; the user's typed fields were already left alone), and a new classification still clears the LLC
    class / "other" text that doesn't belong to it. **A re-read of a W-9 that was already in order is not downgraded on this
    reading's confidence alone**: with a vendor and a legal name before, and it was sent, or the earlier reading was confident, or
    the user typed the legal name, it stays `ready` (`sent_at` and the sent note are kept). A *failed* reading (not a W-9, several
    forms, an error) never touches the fields at all.
  - **Failures and refunds**: `failed`/`unreadable` (`too_large` for an over-budget file) and `extraction_error` for a permanent AI error
    refund via `add_credits(tx_type=REFUND, source='w9')` guarded by a compare-and-swap on `refunded_at`, **once**; a transient error
    (timeout, 5xx, 429, a reply that isn't JSON, a child that failed in a way that says nothing about the file, an unexpected exception)
    puts it back to `received` with `next_attempt_at` (5 min / 30 min / 2 h) and `attempts + 1`; at `max_ai_attempts` it fails
    `extraction_error`, refunded. Neither `django.tasks` retries nor `run_after` are used. **Purge and delete forever refund a
    reading that never came** (`processing.refund_unread_locked`, called by `lifecycle.purge_form` under the row lock before the
    row goes, so an S3 failure rolls the refund back too): a W-9 charged for its attempt and still `received` /
    `waiting_for_credits`, or `failed` as `unreadable` / `too_large` / `extraction_error` and never refunded, gets its credits back
    once (the same `refunded_at` compare-and-swap); one the AI answered about keeps its charge.
  - **Jobs**: `w9.retry_due` (every 5 minutes, lease 10): queues `received` W-9s whose retry is due or that nobody queued for 15 minutes
    (`UNQUEUED_AFTER`), counts a W-9 `processing` for over 30 minutes (`STUCK_AFTER`) as a failed try, and sweeps
    `waiting_for_credits` (`queue_waiting` for each user who has such rows, skipping frozen accounts: the net under the top-up
    receiver); per-row `try/except` + `logger.exception`. **While reading is off it queues nothing and gives up the waiting W-9s
    instead** (see "On or off"). **The queue throttle**: `W9Form.queued_at` (migration `0003`) is set by `enqueue_processing` and
    cleared by the claim, and neither branch of `retry_due` nor `queue_waiting` queues a W-9 whose reading was queued less than
    `REQUEUE_AFTER` (5 minutes) ago and not yet claimed, so a backed-up `receipts` queue doesn't collect a task result per waiting
    W-9 every run (`queue_waiting` still counts such a W-9 against the balance). **Credits arriving**: the `credits_added` receiver also queues
    `resume_account` for a user with `waiting_for_credits` W-9s, and `metering.queue_waiting` queues them **oldest first, stopping at
    the first the balance can't cover** (one already paid for its attempt costs nothing); the daily storage job's resume fallback does it
    too. Restoring a trashed `received` W-9 queues it.
  - **"Read again"** (`actions.reprocess`, `POST /w9/<id>/reprocess/`, `w9:reprocess`): a new `attempt_id`, charged again, the fields the
    user typed and the notes kept. `check_reprocess` (no write, no lock) is every refusal -- Trash, already being read, a `too_large`
    file or nothing stored, reading off, storage not set up, frozen (`AccountFrozenError`), balance under the price
    (`InsufficientCreditsError`, with a Top up link) -- and the view runs it **before** charging `W9_REPROCESS_USER` (30/hour), so a
    refused request spends none of the budget; the action is repeated under the row lock. Offered on a `needs_review`, `ready` or `failed`
    W-9 through the confirmation modal that names the cost.
  - **While it is being read** the fields are the reading's: `update_w9` refuses any field but `notes` (and the vendor) for a W-9 in
    `received` or `processing` ("This W-9 is being read. Wait a moment, then edit it."), **except** where nothing is reading it (see
    "On or off"); a `waiting_for_credits` W-9 is the owner's to save at any time (it leaves the queue, a charge for the attempt, if
    any, is returned). **Delete forever** and the Trash purge skip one that is `processing`.
  - **"Fill it in yourself instead"** (`actions.fill_in_myself`, `POST /w9/<id>/fill-in/`, `w9:fill-in`, no rate limit: one
    owner-only write): on a W-9 *waiting for credits*, a conditional write (`waiting_for_credits` -> `needs_review`, or `ready` with a
    vendor and a legal name) under the row lock; a worker that claimed it meanwhile wins and the page says "This W-9 is no longer
    waiting for credits." Nothing was charged while it waited, so nothing is refunded (`release_locked` returns a charge for the
    attempt if there is one). A later top-up no longer reads it. The waiting panel shows the button **and the form below it**.
  - **Pages.** A W-9's page shows, in place of the form and the Accounting box *only while a worker may be reading it*, a progress
    panel (`Reading your W-9...`, `hx-get` of the page itself every 3 s, `polls` capped at 40, refreshing `#w9-panel`, the heading,
    `#w9-added` and, for a HEIC with no preview yet, the preview) or "Trying again shortly" (a retry is scheduled, no polling).
    **The form, the vendor field and the Accounting box stay below a banner, never replaced by it** (`show_form`), for a W-9
    *waiting for credits* ("Waiting for credits", a Top up link, **Fill it in yourself instead**, no polling), one **nothing is reading**
    ("Reading is switched off", no polling, so a poll never replaces what the user is typing) and one that **failed**: the reason
    and next step (`w9_ui.FAILURE_HELP`), "You can also fill in the details below yourself.", "Your credits for this attempt were
    returned." when refunded, **Read again** (unless `too_large`) and **Move to trash**, and the form below with every field, the
    vendor, "Mark as not sent" for a sent one and the 1099 decision (`can_mark_sent` is unchanged: a failed W-9 is not `ready`).
    Saving a failed W-9 moves it to `ready` / `needs_review` and clears the failure. The dashboard's statuses are the pills **Reading**, **Waiting for credits**,
    **Failed** (All tab only: To send lists `ready` ones), the row's second line says what is going on, and the list polls itself
    (`hx-trigger="load delay:3s"`, `?polls=`, capped at 40) while a W-9 on the page is being read. The upload page says "Reading each W-9
    costs N credit(s)" (or "is free"), read live from `price_per_file`, only while reading is on, and its rows say "Uploaded, now being
    read" with **Open it**.
  - **No notification and no email** for a reading's outcome (the page and the list say it); the Costs page and the Privacy Policy are above.
  - **Tests' fakes**: `apps/w9/tests/fakes.FakeW9Reader` (`reader` fixture: reading on; the autouse `_no_reading` turns it off and blanks
    the settings so the suite never reaches the network whatever `.env.local` holds); the e2e server installs `tests_e2e/w9_fakes.py`'s
    reader, scripted by the PDF's text (`READABLE W-9`, `NOT A W-9`, `TWO FORMS`, `BUSY`, `WHOLE TIN`; anything else is a blank reading).
- **Tests**: `apps/w9/tests/` (`test_ai.py` (the masks, the reply's validation, the client), `test_documents.py` (the child
  process and what it maps), `test_processing.py` (the claim and the charge once per attempt, applying the result, no whole
  taxpayer ID in any column, the preview, every failure and refund once, retries, `retry_due`, credits arriving, reading
  again), `test_views_reading.py` (the panels, "Read again", the dashboard's statuses and polling, the upload page),
  `test_uploads.py`, `test_actions.py` (the taxpayer-ID rules, the vendor rules, sent, trash),
  `test_decisions.py`, `test_listing.py` (tabs, the Missing query and its query count), `test_review_369.py` (the review of #369:
  one definition of a whole taxpayer ID with en dashes, underscores, commas and middle dots typed and read, refused in every
  free-text field; reading switched off; fill it in yourself; the form after a failure; the queue throttle and the waiting sweep;
  refunds on purge; a re-read that never blanks or downgrades; a non-boolean `is_w9`), `test_documents_drift.py` (the child
  runner of `documents.py` -- limits, `oom_score_adj`, the `#started` marker, the exit and signal classification, the reply
  protocol -- compared as syntax trees with Receipts' copy, so a fix in only one fails; add a name to `SHARED` only when it must not
  differ), `test_review_fixes.py` (the review of
  #367: a vendor gone before its lock, the lock order, the sent pill in a non-UTC zone, taxpayer IDs in free text, refusals that
  spend no upload budget, the cheap Missing count, notes through a merge, mark as sent needing a ready W-9), `test_vendor_hooks.py` (the guards, merge
  with a decision clash, the column states, the tab, the card, query counts), `test_vendor_pages.py` (the pages with the real
  registry), the `test_views_*` files (every view: 404s for another user's rows, 422s, 402/503, rate limits, htmx and plain),
  `test_metering.py`, `test_lifecycle.py`, `test_wiring.py` (product, checks, jobs, admin, costs, database defaults), with
  `conftest.py` (autouse `fake_storage` and `_no_reading`, `reader` (reading on, a `FakeW9Reader`), `unconfigured`, `make_w9`,
  `make_receipt`); plus `apps/vendors/tests/test_activity.py`
  and `test_lookup.py`, `apps/receipts/tests/test_vendor_activity.py`, `apps/core/tests/test_legal_pages.py`), the Playwright
  `tests_e2e/test_w9.py` (upload a PDF that is read, fix the form and file it under a new vendor, a whole taxpayer ID refused, a
  file that is not a W-9 (then typed in under its banner), a whole ID in the reading (an en-dash one too), mark as sent in bulk, the
  decision, the vendor's page and column, a vendor with a receipt in **Missing W-9**, Trash and restore) and the AI plan
  `tests_e2e/ai/w9.md` (W9-01 to W9-25) with VEND-14 to VEND-16, MAIL-32, NOTIF-37, ADM-71 and the costs line in BILL-35.
- **Sending W-9s to accounting** (phase 4; migration `0004_sharing_with_accounting`; `limits.py`, `models/contact.py`,
  `models/share.py`, `services/contacts.py`, `shares.py`, `share_public.py`, `share_zip.py`, `views/contacts.py`,
  `shares.py`, `public.py`, `public_urls.py`, templates `settings.html`, `shares.html`, `share.html`,
  `share_page.html`, `share_unavailable.html`, `partials/share_modal.html`, `share_zip.html`, `contact_list.html`,
  `emails/share*.{txt,html}`, `static/w9/js/contacts.js`). **Free** (no credits; the Costs page says so). The mock is screen 4.
  - **Accounting contacts** (`/w9/settings/`, `w9:settings`, linked from the dashboard header): `W9Contact` (UUID, `user`,
    `name` up to 100 cleaned with `services/text.clean_line`, `email` with its domain lower-cased and unique per user
    ignoring case by `w9_contact_email_user`, `position`); at most `MAX_CONTACTS_PER_USER` (20), decided under
    `lock_account`. Add, edit in place, delete (the confirmation modal, a plain POST with a flash), drag to reorder
    (core's `initSortableList` through `contacts.js`, `POST settings/contacts/reorder/`, 204): an htmx list in the
    notes Tags page's shape (a refusal is a 422 into `#w9-contact-msg`, the field errors under the inputs).
    `W9_EDIT_USER` (240/min) is charged after both fields were checked. A share keeps the addresses it was sent to
    (`W9ShareRecipient`), never a link to a contact: changing or deleting a contact changes nothing already sent.
  - **A share** (`W9Share`: UUID, `user`, `code` unique `secrets.token_urlsafe(16)`, never reused or edited, `message`,
    `expires_at` = made + `W9Settings.share_days` (14), `revoked_at`, `forms` M2M, the zip columns `zip_status`
    none/building/ready/failed, `zip_key` (the **current build's own key**), `zip_size_bytes`, `zip_build_started_at` and
    `zip_generation` (see "Verification" > step 2); `W9ShareRecipient` unique per share
    ignoring case with `last_sent_at`; `W9ShareDownload` with `form` `SET_NULL`, `is_zip`, a `label` copied at the time,
    the verified `email` and the visitor's `ip`). A share **works** (`shares.is_available`) while not revoked, not
    expired, its owner can sign in **and their email is confirmed** (one definition: a link whose email task would send
    nothing reads as unavailable like an inactive owner's; `require_resendable` still tells the owner "Confirm your email
    address ..."); a W-9 trashed or deleted afterwards just stops being listed.
  - **`shares.send_share(user, form_ids, addresses, message, charge=)`** makes **every refusal before `charge`** (a
    refused request spends no budget), in this order: the owner's email is confirmed (`Confirm your email address to
    send W-9s.`), storage is set up and the account is not paused, 1 to 200 W-9s that are the user's, finished, out of
    the Trash and **ready** (`Only W-9s that are filled in can be sent.`), 1 to 20 addresses (valid, de-duplicated
    ignoring case, first spelling kept, domain lower-cased), the message (cleaned like Notes', at most 2,000, **no whole
    taxpayer ID**). `charge(n)` (`shares.charge_share_emails`) spends one hit of **`W9_SEND_USER`** (30/hour) per email
    queued, peeked first so a request that does not fit spends nothing and emails nobody. Then one transaction locks
    the W-9s (pk order, no `lock_account`: a purge holds a form lock and then updates the account row), checks again,
    creates the share, its recipients, links the W-9s and stamps `sent_at` and `sent_note` (`Shared with a@x, b@y`, cut
    to 255) **only on W-9s that had none**, and queues one `send_share_email(share_id, email, claimed_at)` per person with
    `enqueue_after_commit`. The task sends nothing when the share is gone, revoked or expired, its owner can't sign in or
    has an unconfirmed email, the person is no longer on it, no W-9 of it is left, or `claimed_at` is no longer the
    person's `last_sent_at` (tasks run at least once). The email: a fixed subject (`W-9 forms were shared with you`),
    "<owner account name or Someone> shared N W-9 forms with you", the stored message, the vendor and legal names (never a
    taxpayer ID, not even the last 4), the absolute link and expiry in the public wording, and the line that a code is
    emailed first. **A link, never the files.** HTML autoescaped. `resend` (10 minute `RESEND_COOLDOWN`, a conditional
    `UPDATE` claim, the same budget, the share's message again) and `revoke_share` (final, idempotent, always allowed,
    **never rate limited**, deletes the zip) follow QR codes' share emails. **`remove_recipient`** takes one person off
    (a conditional delete, idempotent, always allowed, never rate limited; it retires their pending code): their verified
    sessions stop on the next request, because every request re-reads the recipients, and the download log keeps the
    address (a copy, not a link).
  - **Owner pages**: the To send tab's bulk bar and a ready W-9's Accounting box have **Send to accounting**, which
    `hx-get`s `w9:share-new` (`/w9/shares/new/?ids=...`) into `#w9-share-modal` (core's `fragmentModal`; outside the
    filter form, which would nest forms): the ready W-9s of the ids, the contacts ticked, an addresses box, a message and
    the "link, not the files" note; or the reason there is no form (unconfirmed email, paused or unset storage). A POST
    to the same URL sends: 422 lines into `#w9-share-msg` (`W-9s`, `Email addresses`, `Message`, `Contacts`; a foreign
    contact id is `Choose your own contacts.`), 429 with `Retry-After` over the budget, success a flash and
    `HX-Redirect` to the share. `w9:shares` (`/w9/shares/`: to whom, when, expires or revoked, W-9 and download
    counts, one query for the people of the page) and `w9:share` (`/w9/shares/<uuid>/`: the link with Copy, the people
    with **Resend** and **Remove** (`w9:share-recipient-remove`, the confirmation modal, an active share only), the W-9s
    (a trashed one is marked "In the Trash: not shown to recipients", a deleted one simply disappears), the download log
    **without IPs**, Revoke through the confirmation modal); resend, remove and revoke are plain POSTs that flash and
    redirect. Another user's share or recipient is a 404. A W-9's page lists the shares
    it was in.
  - **The public pages** (`public_urls.py`, `app_name = 'w9s'`, root-mounted: `/w9s/<code>`, `/code`, `/verify`, `/done`,
    `/files/<form id>`, `/zip`, `/zip/status`, `/zip/download`; `/w9s/` is in `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`: never
    terms-gated, UTC and the public wording). Every answer is `Cache-Control: no-store, private`, `Referrer-Policy:
    strict-origin` (not `no-referrer`: it makes browsers send `Origin: null` and CSRF refuses the form), `X-Robots-Tag:
    noindex, nofollow` and a `noindex` meta. **Every link that doesn't work** (unknown or over-long code, revoked,
    expired, owner can't sign in) is the same standalone `share_unavailable.html`, 404, byte for byte (a test pins it,
    for every endpoint). Per-IP limits are charged **before** the lookup: `W9_SHARE_VIEW_IP` (120/min, the pages),
    `W9_SHARE_CODE_IP` (30/hour, every request for a code), `W9_SHARE_VERIFY_IP` (20 per 10 min, every attempt),
    `W9_SHARE_DOWNLOAD_IP` (60/min, a file and the zip) and `W9_SHARE_ZIP_IP` (120/min, starting the zip and its 2 s poll);
    over any a plain 429 page. Opening the link shows the owner's account name and the number of W-9s to anyone who has
    it (the Privacy Policy says so); a share with **no W-9 left** asks for no address and queues no code: step 1 says
    "There are no W-9s left to download from this link."
  - **Verification** (`services/share_public.py`, the sign-in code's shape, see "Auth" > "Sign in by emailed code or
    link"): **the link alone opens nothing** (the files carry SSNs). Step 1 shows the owner's account name and how many
    W-9s, nothing else, and asks for the reader's address. `POST /w9s/<code>/code` queues `send_share_code_email` for
    **every valid address** and always answers the same redirect to the code page. **Only ids go into the task**: the
    request looks the address up among the share's recipients and queues `(share id, recipient row id)`, or, for an
    address that is not one, the same task with `recipient_id=None` (a no-op), so a stranger's typed address is never
    stored in `django_tasks_db` (it stays in the reader's own session, to prefill the code page). The task sends when the
    recipient is still on the share, the share works (so the owner's email is confirmed) and a W-9 is left, through
    `core.services.email_verification.start` with the recipient's stored address, purpose `w9.share:<share id>`, 30
    minutes and **`rate_limit_group` = the purpose too: the daily cap of codes per address is per share**, so one leaked
    link can't use up an accountant's budget for other owners' shares (a cooldown or cap is swallowed). Queued, not sent
    inline, so a recipient and a stranger cost the same time. The code email has a fixed subject, the code and the owner's name, **no link**. A typed
    code is checked with `confirm_latest_by_code` for the recipient's stored address (the request that queued the email
    never learned a row id): one neutral message for no recipient, no code, wrong, expired, burned (the row's own attempt
    limit), replaced, used **and a spent failure cap**. **Brute force** is bounded by the two failures-only caps per share
    (`W9_SHARE_VERIFY_SHARE_EMAIL_DAY`, `W9_SHARE_VERIFY_SHARE_DAY`): *peeked* before a code is checked (over either, the
    code is not even checked and the answer is the same neutral one, no hint which) and *hit* only on a failure, a stranger's
    address included, so they reveal nothing and a right code spends nothing. **On a verified code the session key is
    cycled** (`request.session.cycle_key()`, as `login()` does). A verified reader is remembered **in the session**
    (`w9s_verified`: share id -> address and expiry, at most 20) until the earlier of 12 hours and the share's expiry, and
    **every request re-checks** that the share works and the address is still a recipient. **Accepted:** someone holding
    a share's link can burn or supersede a recipient's pending code, and use up the share's failure budget with wrong
    guesses (its recipients then wait for the day's window, or the owner sends the W-9s again: a new share, a new
    budget); the recipient asks again (cooldown, daily cap, the per-IP limits bound it) and nothing else is touched.
  - **Step 2** (verified only): the W-9s still on file (vendor, legal name, classification, `EIN ••4417`, signed date;
    the owner's message), **Download** each (`/files/<id>`: a `W9ShareDownload` row with the address and IP, then a 302 to a
    presigned attachment URL named `<vendor> - <legal name>.<ext>`, never the stored file name, **valid 120 seconds
    (`SHARE_DOWNLOAD_URL_SECONDS`) and with `ResponseCacheControl: no-store, private`**: the redirect is followed at once, and
    a URL issued before a revoke or a trash must not keep working for long) and **Download
    all** (a zip built by `build_share_zip` on the `default` queue with `core.services.zip_stream`, claimed with a lease
    like file transfer's, polled by an htmx partial every 2 s up to 90 times, not billed, logged once per download).
    **Each build has its own object key** (`w9/users/<owner>/shares/<share id>/<random>.zip`, chosen by the claim and
    kept in `zip_key`): a build reclaimed after its lease and the one it replaced never write or delete the same object,
    one that finds it was replaced deletes only its own, the claim deletes the object of the stale build it replaces, and
    revoking or the purge delete **everything under the share's prefix** (orphans included). **While the owner's storage is paused or not set up** the page says
    `These files can't be downloaded right now.` and every download answers 503 (never why). **Staleness is a value,
    not a status**: `W9Share.zip_generation` goes up on every change to what the zip must hold -- a W-9 trashed, restored
    or deleted for good (`share_zip.invalidate_rows`, **in the same transaction as the change**, called by
    `actions.trash`, `restore` and `lifecycle.purge_form`) and a revoke (`discard_zip`) -- **whatever `zip_status` is**,
    `building` included, and a ready zip is dropped by the same transaction. A build reads the generation **before** it
    reads which W-9s are on file and turns `ready` only with `UPDATE ... WHERE zip_status = 'building' AND zip_key = <its
    key> AND zip_generation = <the one it read>`; when that matches nothing it deletes the object it wrote and puts the
    share back to `none` for a new build. So no request is handed a zip that holds a W-9 trashed before it was served. The
    **first download by each recipient** tells the owner in-app (`notify`, source `w9`, key `w9_share_downloaded:<share id>`,
    `<email> downloaded W-9s you shared`, one savepoint, skipped for an owner who can't sign in); no email.
  - **Jobs** (`jobs.py`): `w9.purge_shares` (daily: deletes the zip of every share that is over, forgets a stuck build,
    and deletes shares expired more than 90 days ago with their log) and `w9.purge_share_ips` (daily:
    `apps.core.services.ip_retention.clear_old_ips` on `W9ShareDownload.ip`, 90 days). Deleting a user cascades the rows and
    the zip is under their prefix (`delete_user_storage`).
  - **Admin**: read-only `W9ContactAdmin`, `W9ShareAdmin` (inlines for the people, the W-9s and the log **with the IP**,
    the first 6 characters of a code, no zip key) with the action **Revoke selected shares** behind the new permission
    `w9.revoke_share` (`W9Share.Meta.permissions`, `has_revoke_share_permission`, also checked inside the action since an
    action ignores `has_change_permission`): the same `shares.revoke_share` the owner's button calls (final, deletes the zip),
    one `admin_log.log_change` per share, shares already revoked skipped and said so, no email or notice to the owner. **Every W-9 Tracker admin refuses a lookup with a `code` part**
    (`ReadOnlyModelAdmin.lookup_allowed`, Notes' rule: `?code__startswith=` or `?shares__code=` would narrow a code down).
  - **Privacy Policy and Terms**: accounting contacts, shares, the addresses they were emailed to, the code emails, the
    download log with its IP kept 90 days, the zip, that the share email lists each W-9's vendor and legal name, that anyone
    with the link sees the owner's account name and the number of W-9s before verifying, that the code goes only to the
    recipients (a stranger's typed address is not stored), and a Terms line on sending W-9s; `TERMS_VERSION` and
    `EFFECTIVE_DATE` are **`2026-11-30`**.
  - **Tests**: `apps/w9/tests/test_review_370.py` (the review of phase 4: the failure caps, the per-share code budget,
    the generation and per-build keys with the trash-during-build race, the unconfirmed owner and the empty share, URL
    lifetimes, the session key, task arguments, removing a recipient, the admin action, the Trash marker),
    `apps/w9/tests/test_contacts.py`, `test_shares.py` (the order of checks and that a refusal spends nothing,
    the budget per email, the cooldown and its race, revoke, availability, the task's skip cases, the email's content),
    `test_views_shares.py`, `test_share_public.py` (every unavailable case identical, headers, the same answer for a
    stranger, the code flow, the session, files, logs, notices, paused storage), `test_share_zip.py` (building, names, the
    claim and lease, staleness, races, the endpoints), `test_share_jobs_admin.py`; helpers in `share_support.py` and
    `conftest.make_ready`; the Playwright `tests_e2e/test_w9.py` (the last test: send, the link in a second context, the
    code from `/__e2e__/mail/`, a download and the zip, the owner's log and notice, revoke) and the AI plan
    `tests_e2e/ai/w9.md` (W9-26 to W9-43) with MAIL-33, MAIL-34, NOTIF-38, ADM-72 and CORE-27.
- **Receiving W-9s by email** (phase 5a; `models/inbox.py`, `services/inbound.py`, `services/inbox.py`, `forms/inbox.py`,
  `views/inbox.py`, `management/commands/w9_ingest_eml.py`, migrations `0006_receive_by_email` and `0007_email_intake_cap`). A vendor emails their W-9 to
  `w9+<code>@ziptrigo.com`; each attachment that is a W-9 file becomes a `W9Form`. It is To-do's intake ("To-do" > "Email
  intake", itself Receipts' "Email intake": read those for the SES header shapes, the sender authentication, the parser
  limits, parking and the rows ceiling) reproduced for `w9/inbound/`, on the shared `apps.core.services.mail`.
  - **Settings and storage.** `W9_INBOUND_ADDRESS` (`w9@ziptrigo.com`, `w9-staging@ziptrigo.com` on staging; not a required
    secret). Objects: `w9/inbound/<message id>` (where SES drops them) and `w9/failed/<name>` (parked failures), in the same
    bucket and under the same optional `W9_*` credentials as the files (`storage.INBOUND_PREFIX`, `FAILED_PREFIX`,
    `failed_key_for`). **Everything is off while `storage.is_configured()` is false**: `w9.poll_inbound` and
    `w9.purge_inbound_messages` return at once, `ingest` returns without claiming, `w9_ingest_eml` refuses, and the Settings
    page says mail sent to the address is not read (the address itself still shows). `W9Settings.max_files_per_user_per_day`
    (50), `max_email_files_per_day` (20, the email sub-cap below) and `max_inbound_rows_per_day` (500).
  - **Models** (every column has a `db_default`, and `test_wiring.TestDatabaseDefaults` inserts rows naming only the old
    columns). `W9InboxCode` (per `W9Account`, `related_name='codes'`: 8 characters from To-do's alphabet without look-alikes,
    one active per account by the partial constraint, retired ones kept forever, unique across all rows),
    `W9Account.sender_allowlist` (JSON), `W9InboundMessage` (one row per S3 object: `s3_key`, `status`
    `pending`/`done`/`failed`, `attempts` as claim token, `next_attempt_at` lease/retry time, `queued_at`, `failed_key`,
    `last_error`) and `W9InboundEmail` (one per matched recipient, unique on `(message, recipient)`: `from_address`,
    `envelope_sender`, `sender_authenticated`, `subject`, `received_at`, `status` `accepted`/`rejected_sender`/`rejected_spam`/
    `rejected_virus`/`rejected_cap`/`rejected_too_large`/`no_attachment`, `note`; the W-9s it made are `forms`, the reverse
    of `W9Form.inbound_email`, `SET_NULL`: deleting a W-9 keeps the line). `W9Form` gained `source` (`upload` default,
    `email`), `inbound_email`, `email_from` and `email_from_authenticated` (whether SES authenticated that From address: the
    W-9 page says "Received by email from X" only then, else "Received by email, claiming to be from X"; shown for a trashed
    one too). `sender_authenticated` is recorded whatever the allowlist says (an empty one accepts anyone).
  - **The daily cap is shared with web uploads** (`accounts.take_intake_slot` / `intake_slots_remaining`, Receipts' shape:
    `W9Account.intake_count` over a 24-hour window from the first W-9, incremented under the account row lock, never given
    back by a delete, so up to twice the cap across a window boundary). `uploads.start_upload` takes a slot in the transaction
    that creates the form; `check_upload` (the view's lock-free pre-check) refuses with `DailyLimitExceededError`
    (`You can add up to 50 W-9s per day.`, a 422 before `W9_UPLOAD_USER` is charged). The email path plans from an unlocked read
    and takes the slots in its own transaction (a race with another upload plans again, up to 3 rounds).
  - **Ingest** (`services.inbound`; its docstring is the long version): `poll` (job `w9.poll_inbound`, every minute, lease
    2 min), `ingest_message` on the **`default`** queue (no worker change), claim/lease/retry (1 and 5 minutes, 3 attempts),
    failures parked under `w9/failed/` and retried from the admin (`reset_message_for_retry`), `purge_done_messages` and
    `purge_failed_messages` (both run by the daily job `w9.purge_inbound_messages`, which always runs both and raises the first
    error afterwards: see "Failed messages are not kept forever"). Per recipient (an
    *active* inbox code of an active user), the first that applies decides: SES spam or virus `FAIL`
    (`rejected_spam`/`rejected_virus`), the allowlist (empty accepts anyone; else `From` or the envelope sender must match **and**
    `Verdicts.vouches_for` must authenticate the matching address, the rule Receipts and To-do use) -> `rejected_sender`, then
    the attachments, then the cap. **Only attachments become W-9s, never the body** (`mime.analyze` without `html_to_text`
    chooses no body): eligible means the **sniffed** type is in `W9Settings.allowed_types` (W-9's own sniffer) and the file fits
    `max_file_bytes`, tiny `cid:` images (under 150 px) skipped; nothing eligible is `rejected_too_large` when something was over
    the size, else `no_attachment` (`No PDF, JPG, PNG, HEIC or WebP file attached.`). **A frozen account stores nothing**
    (the web refuses uploads then, and frozen days are never billed, so an abandoned account would otherwise keep collecting
    objects at our cost; To-do's rule): the email is `accepted` with **no W-9** and the note `files skipped: storage is paused`
    (`inbound.FROZEN_NOTE`; the Settings page calls it "nothing stored", not "W-9 received"; it is recorded through the rows
    ceiling like any email that makes nothing). Files beyond either cap are skipped and the
    `note` says `2 of 4 files skipped: daily limit of 50 W-9s reached.` or `... limit of 20 W-9s a day by email reached.` (also
    `N file(s) over the X MB limit skipped.` and `N file(s) of another type skipped.`); none fitting is `rejected_cap`
    (`Daily limit of 50 W-9s reached.` / `Limit of 20 W-9s a day by email reached.`). The objects are written first at the normal key
    (`w9/users/<user>/files/<form id>`, ids `uuid5` of message, recipient and part, so a retry overwrites), outside any
    transaction; then one transaction takes the slots, creates the `W9InboundEmail`, the forms (`uploaded`, the sniffed type, the
    SHA-256, `source='email'`, **`attempt_id=uuid4()` at creation** (what `complete_upload` sets, so `processing.claim` never
    needs its fallback for rows from before reading existed and charges once per attempt), adds `stored_bytes`; if it fails the
    objects are deleted again. **Reading is automatic only for a sender the user listed**: when the account's
    `sender_allowlist` is non-empty (so `_rejection` already required the sender to match **and** SES to authenticate it) and
    reading is on, the status is `received` and each reading is queued on commit (`processing.enqueue_processing`: charged per
    W-9 as usual; a balance that can't pay parks it in `waiting_for_credits`). **With "Anyone" (empty allowlist) nobody vouches
    for the sender and a reading costs credits, so the W-9 is stored `needs_review`, unread, nothing charged**, and the email's
    note says `Not read automatically: no accepted senders are set.` (`inbound.NOT_READ_NOTE`; only while reading is on).
    **"Read it"**: `W9Form.never_read` (`charged_attempt_id is None`: no reading was ever paid for) makes the W-9's page show
    the note "This W-9 arrived by email and has not been read ..." (`unread_email`, a `needs_review`/`ready` emailed W-9 while
    reading is on) and word the existing reprocess button and its confirmation "Read it (N credits)" / "Read this W-9?"
    instead of "Read again" (the flash says "Reading the W-9."); it is the unchanged `reprocess` flow (cost confirmed,
    `check_reprocess`, `W9_REPROCESS_USER`), and after the first reading the wording is "Read again". No vendor is chosen
    (the reading or the user files it, as for an upload). **No `.eml` copy and no body is stored**, and nothing about it is sent or notified to the owner
    (the Settings page lists it). An email that creates nothing gets its row only while the user has fewer than
    `max_inbound_rows_per_day` rows from the last 24 hours (accepted mail never dropped). **Cost exposure, closed in two ways**
    (the address is meant to be handed to vendors): an unlisted sender's W-9 is never read automatically (above), and **email
    has its own sub-cap**, `W9Settings.max_email_files_per_day` (20): `W9Account.email_intake_count` counts the emailed slots of
    the same 24-hour window (reset with it), `take_intake_slot(..., email_limit=)` refuses an email slot past it (a web upload
    passes none and is never limited by it), and `intake_slots_remaining(user, limit, email_limit)` plans with both, so a flood
    can use at most 20 of the 50 shared slots and uploads always keep 30 (**request links have a sub-cap of their own**,
    `max_request_files_per_day` / `request_intake_count`, the same shape: see "Requesting a W-9 from a vendor"). **Still accepted:** with "Anyone" a stranger can fill
    the 20 slots a day with stored files (about 15 MB each at most, billed as storage until the user trashes them and the Trash
    is purged); the allowlist and Regenerate are the controls.
  - **A lost race keeps its objects** (`_store`/`_store_round`): when another upload takes slots between the plan and the
    transaction, the plan is made again (up to 3 rounds) **without deleting and re-uploading** the objects whose keys (`uuid5`
    ids) are unchanged; only objects no longer in the plan are deleted (`_discard`), and everything written is deleted on any
    other failure (unless the recipient's email row exists: another worker finished it and the keys are the same).
  - **Failed messages are not kept forever** (`inbound.purge_failed_messages`, run by `w9.purge_inbound_messages` after
    `purge_done_messages`; `FAILED_MESSAGE_RETENTION` 30 days from `processed_at` (when it failed), else `created_at`): a failed
    message is a raw email with whatever full taxpayer IDs its attachments hold, parked outside `w9/users/<id>/`, so neither a
    user's deletion nor the infra lifecycle on `w9/inbound/` reaches it, and anyone can make a message fail. A batch's objects
    (`failed_key`, and `s3_key` in case the move never finished) are deleted **first**, then the rows (still `failed`: one
    retried meanwhile is left), which take the email lines the message had made before failing with them (the W-9s stay,
    `inbound_email` `SET_NULL`). A storage error propagates and keeps the rows. The two purges always both run, and the first
    error is raised afterwards, so one can't starve the other. **Infra: a lifecycle expiry on `w9/failed/` of 35 days** is the
    second guard (above the 30 so this job normally deletes first).
  - **The Settings page** (`/w9/settings/`, below the accounting contacts): "Receive W-9s by email" with the address and Copy,
    Regenerate (`POST /w9/settings/regenerate/`, the shared confirmation modal, `W9_REGENERATE_USER` 5/hour, a flash and
    `HX-Redirect`; the old code stays retired and mail to it is dropped), **Accepted senders** (`POST /w9/settings/inbox/`,
    Anyone / Only these over a textarea of addresses and `*@domain` through `parse_allowlist`, `W9_EDIT_USER` charged after the
    form validated, a 422 into `#inbox-settings-msg`) and the 20 most recent inbound emails (from, subject, time, outcome,
    note, links to up to 5 of the W-9s it made, two queries; **an unverified From reads "claiming to be from <address>"**, like the
    W-9 page, and an accepted email that stored nothing reads "nothing stored"). The section also says, with reading on, "With
    Anyone, emailed W-9s are kept for you to check and are not read automatically; add senders to have them read (N credits
    each). You can always choose Read it on a W-9's page." (or that reading is off), and the caps ("Up to 50 W-9s a day ...;
    email can take at most 20 of them"). The Missing W-9 list's help text points at it.
  - **Admin**: read-only `W9InboundMessageAdmin` (a **retry** action that needs `w9.change_w9inboundmessage`, an admin action
    ignoring `has_change_permission`; **never an S3 key**: `s3_key` and `failed_key` are excluded from the page, out of the list
    and the search, and refused as query-string lookups, since they locate raw emails that may hold taxpayer IDs; a row is
    "Message <n>" with status, attempts, last error and dates), `W9InboundEmailAdmin`, the account's
    codes inline on `W9AccountAdmin`; `W9FormAdmin` lists and filters `source` and searches `email_from`. **Command**:
    `./manage.py w9_ingest_eml file.eml --to w9+<code>@ziptrigo.com` runs the real ingest inline on a local file (uploaded to
    `w9/inbound/local-<uuid>`).
  - **Privacy Policy** gained the email lines: the sender's address as written, **the envelope sender (Return-Path)**, the subject,
    the time and what we did with the email are kept (the list on the Settings page, until the account is deleted); the message
    text and other attachments are not; the email is deleted from intake storage once processed and **one we could not process
    is kept up to 30 days (then deleted)**, which is what `purge_failed_messages` does; the emails are described as sent to the
    user's address by others (a vendor), not "you". `TERMS_VERSION` / `EFFECTIVE_DATE` stay `2026-11-30` (phase 4's bump is
    unreleased and these lines ship with it); a test pins it.
  - **Deploy checklist (the `infra` repo, not done; until the first three exist the poller finds nothing)**:
    1. `W9_INBOUND_ADDRESS` in each environment's env file: `w9@ziptrigo.com` in `.env.prod`, **`w9-staging@ziptrigo.com` in
       `.env.staging`** (the default is production's, so an unset staging would show users, and tell them to give vendors, an
       address SES routes to production).
    2. An SES receipt rule for `w9+*@ziptrigo.com` (and `w9-staging+*@...`) that writes to `w9/inbound/` of each environment's
       bucket.
    3. The IAM scope of the `W9_AWS_*` user for `w9/inbound/*` and `w9/failed/*` (it already needs `w9/*` for the files).
    4. A **lifecycle expiry on `w9/inbound/` of 14 days** (shorter than `DONE_MESSAGE_RETENTION`, 30 days, as for Receipts and
       To-do) and **on `w9/failed/` of 35 days** (above `FAILED_MESSAGE_RETENTION`, 30 days: the second guard for raw emails).
    5. Run `./manage.py migrate` (0006 and 0007 only add tables and columns with database defaults, so the previous release's
       container keeps working while they run).
    **The daily cap is new for web uploads** (50 W-9s per user per 24 hours, shared with email): before this, uploads had none.
    `start_upload` takes a slot when the upload *starts*, so **an abandoned, rejected (bad checksum, sniff mismatch) or never
    completed upload keeps its slot** (as in Receipts; deleting a W-9 never gives one back); a support question "You can add
    up to 50 W-9s per day" is this. Email can take at most 20 of the 50.
  - **Tests**: `apps/w9/tests/test_inbound.py` (the decision order, the allowlist with and without authentication, attachments
    stored/skipped/over-size/other types/inline logos, the shared cap with web uploads, **reading only for a listed sender
    (`TestReading`), "Read it" (`TestReadIt`), a frozen account storing nothing (`TestFrozenAccount`), the email sub-cap
    (`TestEmailCap`), a lost race keeping its objects**, the rows ceiling, retries/lease/parking, atomicity, poll, purge of `done`
    and of `failed` messages (`TestPurgeFailed`)) and `test_inbox_settings.py` (the address, the page and its endpoints, rate
    limits, the command, jobs, admin without keys, the privacy lines); the AI plan cases W9-46 to W9-56 with ADM-74.
- **Requesting a W-9 from a vendor** (phase 5b; `models/request.py`, `services/vendor_requests.py`, `views/requests.py`,
  `views/request_public.py`, `request_urls.py`, `static/w9/js/request_upload.js`, templates `requests.html`, `request.html`,
  `request_page.html`, `request_unavailable.html`, `partials/request_modal.html`, `request_qr.html`, `emails/request.{txt,html}`,
  migration `0008_requesting_a_w9`). A **request** is a link, `<BASE_URL>/w9r/<code>`, the owner emails (optional) or copies and a vendor
  opens **with no account** to upload **one** W-9 straight into the owner's W-9 Tracker. The module docstring of
  `services/vendor_requests.py` is the long version.
  - **Models.** `W9Request` (UUID; `user`; `vendor` -> `vendors.Vendor`, **`SET_NULL`** (review of #372: only an *open* request is a
    use of the vendor, see "Vendors registry"), null; `vendor_name` a copy of the name the owner
    used (at most 200; what the vendor's page says, whatever happens to the vendor row); `upload_starts` (uploads started through the
    link, in all, at most `MAX_STARTS_PER_REQUEST` = 5); `code` `secrets.token_urlsafe(16)`, unique,
    never reused or edited, case-sensitive; `email` (whom it was emailed to, `''` for none); `message` (at most 2,000); `expires_at`
    (`W9Settings.request_days`, 30, after it was made); `revoked_at`; `fulfilled_at`; `form` -> `W9Form` **`SET_NULL`** (the upload in
    flight and, once fulfilled, the W-9; reverse `W9Form.requests`); `last_sent_at` (the email claim); permission
    `w9.revoke_request`). State: `revoked` > `fulfilled` > `expired` > `open` (`W9Request.state`). `W9VendorEmail` (`user`, `vendor`
    **CASCADE**, `email`; unique per user and vendor): the address of the vendor's last request, prefilled next time. `W9Form.source`
    gained `request`; `W9Settings.request_days` is a column with a `db_default`. `W9RequestReport` (see "Reporting a request"). The review
    of #372 added migration `0009_request_reports_and_caps`: `W9Request.upload_starts`, `W9Account.request_intake_count`,
    `W9Settings.max_request_files_per_day` (20), `W9Request.vendor` -> `SET_NULL` and `W9RequestReport` (every new column has a `db_default`).
  - **Making one** (`create_request`, the dialog `POST /w9/requests/new/`; refusals **all before the budget is charged**, in this
    order): storage set up and not paused and the owner's **email confirmed, whether or not an address was typed** (`require_requestable`
    -> `UnconfirmedEmailError`, "Confirm your email address to request W-9s."; `is_available` needs a confirmed owner for the link to work
    at all, so a link-only request of an unconfirmed owner would be a dead link; the dialog says so with the resend-confirmation link
    and no form, the detail page offers the same link through a `needs_confirmation` flag, never by matching message text); the vendor (a picked
    one by `vendor_id`, the one the typed name matches by name or alias key (`actions.resolve_vendor`), else a **new vendor created
    vetted**, as saving a W-9 under a typed name does; a typed name that is only *near* a vendor (`lookup_vendor`) is a
    `NearVendorMatchError`: the dialog offers that vendor and a "this is a new vendor" checkbox (`confirm_new`, swapped in out of
    band into `#w9-request-confirm-new`)); the address and the message (cleaned; 2,000 characters; **no whole taxpayer ID**); **one
    open request per vendor** (`OpenRequestExistsError`: the existing one is offered with a link) and at most `MAX_OPEN_REQUESTS`
    (100) open ones. Then `W9_REQUEST_USER` (30 an hour per user) is charged: **one hit for the request plus one per email queued**,
    peeked first, so one that does not fit creates nothing. One transaction (**the vendor locked first, then the account**) creates
    the request, vets an existing vendor, remembers the address and queues `send_request_email(request_id, claimed_at)` on commit.
    Editing (`edit_request`: the address and the message of an *open* request, one hit when something changed, none for no change;
    **a changed address keeps `last_sent_at`**, so the 10-minute cooldown is the request's and an A -> B -> A edit can't skip it
    (a corrected address can be resent once it is over; an email still queued goes to the address as edited);
    **nothing is emailed by saving**), `resend` (the owner's account must be able to ask, the request open with an address, the
    `RESEND_COOLDOWN` of 10 minutes over: a conditional `UPDATE` claim, one hit) and `revoke_request` (**final, idempotent, always
    allowed, never rate limited**).
  - **The email**: fixed subject `A W-9 form was requested from you` (nothing the owner typed in it); the body (autoescaped HTML) has
    the owner's account name (`Someone` with none, **never an email**), the vendor's name, the message, the link, the expiry in the
    public wording (UTC) and `https://www.irs.gov/pub/irs-pdf/fw9.pdf` (`limits.IRS_W9_URL`). The task re-reads and sends nothing for
    a request that is gone, no longer open (revoked, fulfilled, expired), with no address, whose owner can't sign in, has an
    unconfirmed email or whose storage is off or paused, or when `claimed_at` is no longer the request's `last_sent_at`.
  - **The page shows only the owner's account name** (never an email, `Someone` with none) and what the owner typed: **no verified
    identity**, so a confirmed account can ask a stranger for a document that holds a taxpayer ID (`W9_REQUEST_USER` bounds it at 15
    requests with an address an hour). **Accepted, with two mitigations**: the **Report this request** form on the page and staff
    revoking from the admin (below). Not done: showing the owner's confirmed email domain.
  - **The public page** (`request_urls.py`, `app_name = 'w9r'`, root-mounted: `GET /w9r/<code>`, `POST /w9r/<code>/upload/start`
    and `/upload/complete`, paths spelled without a trailing slash, one is accepted; `/w9r/` is in
    `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES`: never terms-gated, UTC and the public wording). Every answer is `Cache-Control: no-store,
    private`, `Referrer-Policy: strict-origin`, `X-Robots-Tag: noindex, nofollow`, the page has a `noindex` meta. **Every link that
    doesn't work** (an unknown or over-long code, revoked, expired, an owner who can't sign in **or whose email is unconfirmed**,
    storage off or paused: `vendor_requests.get_available`) is **one standalone `w9/request_unavailable.html`, 404, byte for byte the
    same** (a made-up code costs one query), JSON `{"error": "This link is not available."}` for the endpoints. A *fulfilled*
    request still works: its page says "Thank you. <owner> has your W-9." The page shows the owner's account name, the vendor's name
    as the owner wrote it, the message, the IRS link and the upload zone (`request_upload.js`: one file, `initDropZone`,
    `initClipboardPaste`, Take photo). Rate limits per IP: `W9_REQUEST_VIEW_IP` (120/min) before the lookup on the page and both
    endpoints, `W9_REQUEST_UPLOAD_IP` (20/hour) on starting an upload, after the lookup and the file checks (a refused file spends
    none). The endpoints are CSRF protected (the page sets the cookie). The `complete` endpoint answers the neutral JSON 404 for a dead
    link unless the body names the very upload in flight (both ids present and equal): with none in flight and none named, a revoked or
    expired code answers byte for byte as an unknown one.
  - **The vendor's upload**: `start_request_upload` runs `uploads.check_upload` for the **owner** (their storage, frozen state, the
    shared daily cap `max_files_per_user_per_day` and **the request sub-cap**; **the email sub-cap does not apply**; a refusal for a cap,
    storage or a paused account reads the same neutral "This W-9 can't be accepted right now. Try again later."), then, under the
    **request row lock**, takes a daily slot, saves the owner's `W9Form` (`source='request'`, filed under the vendor **of the locked
    request row**, **not confirmed** until the owner saves the form) and links it as `request.form`, bumping `upload_starts`.
    **What a link can use of the owner's daily cap is bounded twice** (review of #372: anyone holding a link could otherwise start
    uploads until the owner's 50 daily slots were gone): the link allows `MAX_STARTS_PER_REQUEST` (5) starts in all, a replacement
    included (past it "This link has been used too many times. Ask <owner name> for a new one.", refused before `W9_REQUEST_UPLOAD_IP`
    is charged and decided again under the lock), and all request links together take at most `W9Settings.max_request_files_per_day`
    (20) of the shared slots in the 24-hour window (`W9Account.request_intake_count`, `take_intake_slot(..., request_limit=)`,
    `intake_slots_remaining(user, limit, email_limit, request_limit)`; web uploads and email are never limited by it, and it is
    reset with the window). The Settings page and the admin's singleton show it.
    **A replaced upload is detached, not deleted**: its row stays (`uploaded=False`) and so does its object, because its presigned PUT
    stays valid for a while and deleting at once could leave an object nothing finds. The hourly `w9.cleanup_uploads` removes both
    after 24 hours, and a PUT that lands later is collected the same way (the row is what lets it find the object). A late
    `complete` of a replaced upload is refused (`REPLACED_MESSAGE`) and touches nothing. `complete_request_upload` runs `uploads.verify_upload` (the whole check of any
    upload: size, checksum, read back, magic bytes) and then **one transaction, the request row locked first** (lock order: request,
    W-9 rows, account) in which `uploads.mark_uploaded` flips the W-9 and the request is marked `fulfilled_at`; a request fulfilled,
    revoked, expired or unusable meanwhile, or an upload replaced by a newer one, is refused ("This request already has a W-9.
    Thank you.", "This link isn't accepting a W-9 right now.", "This upload was replaced by a newer one. Upload the file again.")
    and **its object and row deleted**. `uploads.complete_upload` was split into `verify_upload` and `mark_uploaded` for this (its
    behaviour is unchanged; `reject_upload` is the public `_reject`). The W-9 is **read automatically and charged to the owner** like
    any upload (waiting for credits when they can't pay, "Needs review" when reading is off). One in-app notice to the owner
    (source `w9`, key `w9_request_fulfilled:<request id>`, url the W-9, own savepoint, not for an owner who can't sign in); no email.
  - **Owner pages**: the dialog (`partials/request_modal.html`, fetched with core's `fragmentModal` into `#w9-request-modal` on the
    dashboard and the Requests page and into `#vendor-modal` on a vendor's page; a preset vendor (`?vendor=<id>`) is fixed, else the
    vendor box is the shared `vendorCombobox`), from the dashboard header's **Request a W-9**, each **Missing W-9** row (**Request
    W-9**, or **Requested <date>** linking to the open request, from `MissingRow.open_request`: one more query for the page), and
    a vendor's page card (`vendor_section` context: `open_request`, `request_new_url`); `/w9/requests/` (open first, then the
    rest; `w9:requests`) and `/w9/requests/<uuid>/` (`w9:request`: Copy link, the QR code popup (`partials/request_qr.html`, a copy of
    Notes'), the edit form, **Resend**, **Revoke** through the confirmation modal; `request-edit`, `request-resend`,
    `request-revoke`); another user's request is a 404. A W-9 that came through a request says so on its page.
  - **Vendors registry** (`services/vendors.py`): only an **open** request is **a use of its vendor** (`count_by_vendor` /
    `exists_for_vendor` use `vendor_requests.open_filter`: it blocks deleting the vendor, the noun stays "W-9 records"); a revoked, expired
    or fulfilled one is not (`W9Request.vendor` is `SET_NULL`, `vendor_name` keeps the wording, the pages cope with no vendor; a
    fulfilled request's W-9 keeps its own `RESTRICT` link, so the vendor of an answered request is still held by the W-9); a merge
    moves the requests of every state (`vendor_name` keeps the wording; **two vendors that each have an open request leave the kept
    one with both**, allowed: `open_request_for_vendor` answers the newest) **before** the W-9 rows (lock order: request, then W-9
    rows, the order of a vendor's upload; a test records it) and the remembered address (the kept vendor's stays, else the most recent of the merged ones'
    moves); the address itself is **not** counted and goes with the vendor.
  - **Purge**: the daily `w9.purge_requests` job deletes requests revoked or expired more than 90 days ago that never got a W-9, and
    requests **answered more than 90 days ago whose W-9 has been deleted for good** (counted from when the request was answered, not
    from the deletion: such a request goes at the next run after its W-9 does; the Privacy Policy and the job's description say the
    same); one with its W-9 stays.
  - **Reporting a request** (review of #372; `models/request_report.py`, `services/request_reports.py`, `forms/request_report.py`,
    `views/request_public.report_request`, `partials/request_report_box.html`; a copy of QR code sharing's reports). The page of an
    **open** request ends with a collapsed **Report this request** (reason: phishing, spam or other; details up to 2,000; an optional
    email), `POST /w9r/<code>/report` (`w9r:report`, no login, CSRF protected; htmx gets the box back, a plain POST the whole page, 422
    with the errors). `W9RequestReport` (UUID; `request` CASCADE, `reason`, `details`, `reporter_email`, `reporter_ip` kept 90 days,
    `status` pending / actioned / dismissed, `reviewed_by` / `reviewed_at` / `resolution_note`, `created_at`). Rate limits:
    `W9_REQUEST_REPORT_IP` (5 an hour per IP, every submission, charged first) and `W9_REQUEST_REPORT_CODE` (20 an hour per request,
    *peeked*, *hit* only once a report was created; a made-up code creates no key). `create_report` locks the request row, answers
    `ReportUnavailableError` for a link that no longer works (the neutral page; htmx: `HX-Refresh`) and refuses a repeat from the
    same **normalised** IP against the same request within 10 minutes. **The owner is never told** (no notice, no email). The daily
    `w9.purge_share_ips` job also nulls `reporter_ip` after 90 days (`clear_old_ips`, both purges always run). Admin:
    read-only `W9RequestReportAdmin` (the request's first 6 code characters only, no `code` lookup, also through the request) with
    **Dismiss selected report(s)** and **Revoke the reported request(s)** (once per request however many reports; its pending
    reports become `actioned`; one already revoked is skipped and said so), both behind `w9.revoke_request` and logged; the request
    admin has a **Pending reports** column. The remedy is staff revoking: final, no email or notice to the owner.
  - **Admin**: read-only `W9RequestAdmin` (**the code as its first 6 characters only, no lookup on a code**, the owner's message
    never shown; **Revoke selected requests** behind `w9.revoke_request`, logged; pending reports) and `W9VendorEmailAdmin`;
    `W9Settings.request_days` and `max_request_files_per_day`.
  - **Privacy Policy**: `privacy.md` names requests (what is kept, that a vendor's upload becomes the owner's W-9, read and billed
    to them, the retention, that a request outlives its deleted vendor, and that a report stores its reason, details, the reporter's
    IP address for 90 days and an optional email); `TERMS_VERSION` stayed `2026-11-30` (the owner decides).
  - **Tests**: `apps/w9/tests/test_requests.py` (every refusal and that it spends nothing, the vendor rules, the budget per email,
    the cooldown and its race, availability, the email task, the purge), `test_request_public.py` (the page, every unavailable case
    byte for byte, the headers, the budgets, the upload flow against the fake storage, the one-file rule and its races, the daily
    cap, the reading charged to the owner, the notice, CSRF), `test_views_requests.py` (the dialog, making, the list, the page,
    edit/resend/revoke, the buttons on the dashboard, the Missing row and the vendor page, query counts),
    `test_requests_vendors_admin.py` (the vendors' guards and merge, the admin and its permission, the job, the settings),
    `test_review_372.py` (the merge and upload lock order, an unconfirmed owner, starts per link and the request sub-cap, the
    replaced upload and its cleanup, ended requests and deleting the vendor, the neutral dead-link completion, the retention
    rule, the report form, its limits and its admin); the
    Playwright `tests_e2e/test_w9.py` (request with an email, the vendor uploads from a second context, the owner finds it read, a
    revoked request is the neutral page, a report from the vendor's page); AI cases W9-57 to W9-65 and the review's
    W9-66 to W9-69, MAIL-35, NOTIF-39, ADM-75 and ADM-76, VEND-17 and VEND-18.
- **Exports** (phase 5c; `models/export.py`, `services/exports.py`, `export_plan.py`, `export_range.py`, `export_csv.py`,
  `views/exports.py`, `forms/export.py`, `services/account_actions.py`, migration `0010_exports`; templates `exports.html`,
  `export.html`, `partials/export_{modal,form,panel}.html`, `partials/account_actions.html`, `emails/export_ready.{txt,html}`).
  **Download files** packs the user's W-9 files into independent zip files and **Export CSV** is the list on its own. The twin of
  To-do's export (see "To-do" > "Exports", which has the long version; the lifecycle is the shared engine,
  `apps.core.services.exports`, see "Receipts" > "Exports" > *Shared engine*): everything below is what is W-9 Tracker's own.
  - **What is exported**: the user's live W-9s (`uploaded`, a stored file, not in the Trash), **whatever their status**, **added**
    (`created_at`) in a date range (`export_range.ExportRange`, the account page's **Date added** select, the same ranges as the
    other apps' through `apps.core.date_ranges`, read in the user's zone; default `any`). Never an upload in flight, a W-9 in the
    Trash or a HEIC's preview. One W-9 = one file = one price.
  - **Settings** (`W9Settings`, all `db_default`ed): `export_price_per_file` (verbose name **"Export per W-9"**, default **3**,
    0 = free; nothing hard-codes the number), `export_retention_days` (30), `export_part_bytes` (100 MB, 10 MB to 1 GB).
  - **Models**: `W9Export` (the shared `BaseExport` columns, `user`, `filters` = `{summary, params, start, end}`),
    `W9ExportPart` (key `w9/users/<user>/exports/<export>/part-NN.zip`, under the user's prefix so deleting the account deletes
    them and the IAM scope covers them) and `W9ExportItem` (the plan: `form_id` a **plain UUID, no foreign key**, `file_key`,
    `path`, `part_number`, `skipped`). The partial unique constraint `w9_export_one_building_per_user` is "one export being
    prepared per user". Exports are not part of `stored_bytes`.
  - **Zip layout** (`export_plan.plan_export`, pure): `<Vendor>/<legal name, else business name, else "W-9"> - <signed date or
    "undated"><ext>` (`No vendor/` for a W-9 filed under none; the extension is what the file really is, from `content_type`,
    else the uploaded name's), names cleaned and made unique ignoring case across every part by `apps.core.services.export_names`
    (the name is cut to 80 characters before the date and extension are added, so they survive), order deterministic (vendor,
    signing date, added, id), packed by size. Zips are `w9s-2026-11-16-part-01-of-05.zip`, dated in the owner's zone. **The path
    is final and safe as the planner writes it**, because it is both the zip entry and the CSV's `file` column and the two must be
    the same string: anything shaped like a whole taxpayer ID in the vendor or the name is masked (`tin.redact_full_tin`, vendor
    names come from emails and the AI), a component never starts with `=`, `+`, `-` or `@` (dropped, after format characters and
    leading spaces and dots; nothing left means the default name), and digits that join across the `/` or the ` - ` into an ID
    (`12/3456789`, `123/45 - 2026`) are masked, in the last resort every digit of the folder and name becomes `#`.
  - **The CSVs** (`export_csv.py`), written into **part 1** when it is built (last), from the database as of then, for the items
    that went into the zips: `w9s.csv` (vendor, legal name, business name, tax classification, LLC tax class, other classification,
    exempt payee code, FATCA code, address, taxpayer ID type, **taxpayer ID last 4**, signed on, form revision, status, source,
    sent at, sent note, added on, then **file** (the path in the zips) and **part**) and `1099_decisions.csv` (vendor, tax year,
    decision, note, decided at: every decision of the user for the vendors of those W-9s). **Never more than the last four digits
    of a taxpayer ID**: `tin_last4` is cut to its last four ASCII digits again at write time (`last4_of`), and every text cell goes
    through `tin.redact_full_tin` (a whole SSN or EIN typed into a name, address or note is masked) and the formula guard
    `export_names.cell_text`; the **file** cell is the planner's path untouched (never an apostrophe), and **taxpayer ID last 4** is
    written as `="0012"` so Excel keeps the leading zeros -- the one deliberate exception to the formula guard (`tin_cell`: only a
    value of exactly four ASCII digits, which `last4_of` guarantees, takes that branch; anything else is plain digits), in both
    CSVs. `\r\n` endings, UTF-8. A W-9 trashed after the export was asked for keeps its file and its line (the
    plan was made then); one whose row is gone is listed by its path alone; a skipped file is left out of the CSV.
  - **Creating** is To-do's: `prepare_export` (no lock), `check_export` (**not configured** -> `StorageNotConfiguredError`, frozen
    -> `AccountFrozenError`, one at a time, nothing to export -> "No W-9s in this range; use Export CSV for the list.", a changed
    cost -> `ExportCostChangedError`, the balance), `create_export` (re-checks only what can have changed, **no lock on `W9Account`**,
    the charge last: `spend_credits(source='w9', description='W-9 export: N files')`). W-9 Tracker's `AccountFrozenError` is **not**
    a `ValidationError` (unlike To-do's): the views catch it by name and read `.message`. `build_part` is a `@task` on the `default`
    queue (no worker change); refunds go through `add_credits(REFUND, source='w9')`. **While W-9 storage isn't set up** (an
    operator removed it mid-build) the 5-minute `w9.retry_exports` **fails and refunds every export still `building`**
    (`fail_without_storage`: `fail_export` once, the notice; `discard` tolerates the missing storage and leaves the rows for the
    daily job) instead of leaving it charged and stuck, and the daily `w9.purge_exports` only marks the `ready` exports past
    `expires_at` as `expired` (`expire_without_storage`, a status change, so the Download buttons go; the files and rows are
    deleted by `expire_exports` once storage is back). The not-configured refusal of the dialog and of the confirm is one wording,
    `ExportStorageNotConfiguredError` ("W-9 files aren't set up on this site yet, ...").
  - **Free Export CSV** (`GET /w9/export.csv`, `w9:export-csv`): `w9s.csv` for the range, without the two file columns,
    `w9s-<date>.csv` (the user's day), `private, no-store`, `W9_EXPORT_CSV_USER` charged after the range is parsed and before any
    byte is streamed; it is a `StreamingHttpResponse` over `export_csv.stream_w9s` (a line at a time, constant memory); it reads
    no file, so it works while storage is paused and where it isn't set up.
  - **Web**: W-9 Tracker's block of the account page's **App actions** (`ProductApp(actions=account_actions)`, shown for a user who
    switched the app off too, creating no account; query fields prefixed `w9_`, ids `w9-export-*`, dialog host `#w9-export-modal`):
    a **Date added** select, **Download files** (fetches `GET /w9/exports/new/` into the host; the dialog states the W-9s, size,
    zip files, the range, the cost and the balance, a Top up link when short, and posts `confirm_cost`; a refusal is a 422 that
    re-renders in place; success is `HX-Redirect` to the export's page), **Export CSV** and **Your exports**. `/w9/exports/`
    (not the deleted), `/w9/exports/<id>/` (polls `exports/<id>/panel/` every 3 s while building, capped), `exports/<id>/parts/<n>/download/`
    (a redirect to a presigned attachment URL) and `exports/<id>/delete/`; another user's export is a 404; the dashboard header has
    an **Exports** link. A site with no W-9 storage says so in the dialog and disables the button.
  - **Rate limits** (validated first, charged after; a refused request spends none): `W9_EXPORT_FILES_USER` (5/hour, peeked before the
    W-9s are read, hit after `check_export`), `W9_EXPORT_DIALOG_USER` (30/min, the dialog's GET; the confirm peeks it and hits it when
    `check_export` refuses after reading), `W9_EXPORT_DOWNLOAD_USER` (60/min), `W9_EXPORT_CSV_USER` (10/min).
  - **Notices**: in-app `Your W-9 export is ready` / `could not be prepared` (key `w9_export:<id>`, source `w9`, url the export's page)
    and the email `send_export_ready_email` (fixed subject, confirmed address of an active account only, a link to the page, never
    to a file).
  - **Also**: the Costs page line "Download all W-9s as zip" (3 credits per W-9, read live; the free line mentions the CSV),
    read-only `W9ExportAdmin` (parts inline, **no object key shown**, filter by status; `last_error` is neither shown nor searched,
    only its exception's type (`error_type`), since an S3 error's text can name keys) and the three settings on the singleton, and
    a retention line in `privacy.md` (`TERMS_VERSION` stayed `2026-11-30`: the owner decides).
  - **Tests**: `apps/w9/tests/test_export_plan.py`, `test_export_csv.py` (the columns, never more than four TIN digits, the formula
    guard), `test_exports.py` (selection and the range across zones, quote, create and every refusal, building against the fake
    storage, both CSVs, skipped files and both refunds, failure, resuming, notice and email, download, ending and the jobs),
    `test_views_exports.py` (the account block next to the others, the dialog, confirm, every rate limit, the CSV, the pages, 404s,
    costs, admin), `exports_support.py`; the Playwright `tests_e2e/test_w9_exports.py`; AI cases W9-70 to W9-76, ACC-55, MAIL-36,
    NOTIF-40, NOTIF-41, ADM-77 and BILL-35.
- **Not done / follow-ups**: the JWT API and CLI (the rest of phase 5);
  `docs/ui-design/mocks/w9-tracker-vendors.html` screens 1 to 5 and 6 are built; the document runner is a copy of
  Receipts' (promoting it to `core` is a follow-up); no notification or email when a reading fails (the page and the
  list say so); a failed W-9 has no form to type into (it is read again, trashed or replaced); no JWT API or CLI.

### Queue and scheduler

Two background-work mechanisms, both used by `file_transfer` (spec issue #55) and available to any
future app:

- **Queue**: Django 6's built-in `django.tasks`, backed by `django_tasks_db` (an ORM-based backend
  -- Django core only ships Immediate/Dummy backends). `TASKS` in `config/settings.py` selects
  `django_tasks_db.DatabaseBackend` normally and `ImmediateBackend` under pytest, so tests never
  need a worker. A function decorated `@task` (see `apps/file_transfer/services/emails.py`) is
  queued with `.enqueue(...)`, never called directly, and its arguments must be plain
  strings/ids/etc (never model instances) since the backend serializes them. There are two queues,
  `default` and `receipts` (`TASKS[...]['QUEUES']`): Receipts' AI/PDF/image work is slow and must
  not delay file transfer's emails and zip builds, so it has its own queue and its own worker
  process. **It is the queue for slow document work**: W-9 Tracker's reading of a W-9
  (`apps.w9.services.processing.process_w9`, issue #360 phase 3b) runs there too, so it needed no
  worker of its own. In the deployed image `supervise.py` runs `./manage.py db_worker` (the `default` queue)
  *and* `./manage.py db_worker --queue-name receipts` as extra processes next to gunicorn (they
  install signal handlers, so they can't be threads); locally the `worker` and `worker-receipts`
  compose services run them. A task whose queue has no worker is never executed, so a new queue
  needs a worker added in both places.
  Each `process_receipt` also starts one short-lived child process to read the file (see
  "Receipts" > Processing): the `receipts` worker plus that child (up to
  `RECEIPTS_DOCUMENT_MEMORY_MB` of address space, one at a time) is the memory the container must
  have room for (the child asks the OOM killer to pick it first, `oom_score_adj` 1000; set the
  container's memory limit in the `infra` compose to at least worker + that budget, or a legitimate
  big photo is OOM-killed and retried), and an over-budget child fails the receipt, never the
  worker; a child that merely breaks (including one the OOM killer took) is retried.
- **Scheduler**: `apps.core.scheduler` -- a `JobSpec` registry (name, callable, interval, lease)
  filled by each app's `AppConfig.ready()` (`core` can't import a product, so it never discovers
  jobs itself), a `ScheduledJob` row per job whose claim is one conditional `UPDATE` guarded by the
  database's own clock throughout (`try_claim` in `apps/core/scheduler/runner.py` -- both the lease
  and the due-by-interval check use the database's `Now()`, not the calling process's clock, so
  two runners whose clocks disagree can't disagree about whether a job is due), and a
  `SchedulerRunner` that ticks every `SCHEDULER_TICK_SECONDS` running whatever's due. At-least-once,
  so every job must be idempotent. In the deployed image it runs as a daemon thread inside each
  gunicorn worker (`gunicorn.conf.py`'s `post_worker_init` calls
  `apps.core.scheduler.start_scheduler_thread()`, a no-op unless `SCHEDULER_ENABLED`), which is
  safe with N workers because the claim is atomic, so only one thread wins each job per interval;
  never start it from `AppConfig.ready()`, which also runs for `migrate`/`collectstatic`/shell.
  `gunicorn.conf.py` imports the scheduler inside the hook (gunicorn loads that file in the master
  before Django is configured), and `settings.LOGGING` routes everything under the `apps` logger
  (INFO, console, `propagate: False`) to the container logs, so "Scheduler thread started", the
  file_transfer job logs and the ratelimit "over limit" lines all show up. `django` (INFO) goes to
  the same handler, also `propagate: False`: Django's default config only prints with DEBUG=True and
  mails `ADMINS` (empty), and since that logger has handlers the last-resort stderr handler never
  fires, so every production 500 and `django.security` warning used to vanish. The root logger
  (WARNING) covers everything else (`django_tasks`, `authlib`, `botocore`); `django_tasks_db`'s
  `db_worker` therefore logs through root's console handler on stderr (it only adds its own stdout
  handler when its logger has none). `django.request` is held at ERROR (Django logs every 4xx there
  at WARNING; gunicorn's access log has them), `django.security.DisallowedHost` is dropped (scanner
  noise) and `django.server` is re-declared with Django's own formatter. `conftest.py` re-enables
  propagation of `apps` and `django` under pytest so `caplog` still works;
  `apps/core/tests/test_logging.py` checks the real config in a subprocess.
  Jobs therefore run inside web workers, and **an interrupted job keeps its lease until the lease
  expires**: a deploy, a SIGHUP reload or a worker timeout kill that lands mid-job leaves that
  job's `locked_until` set, so no runner picks it up before then (up to the job's lease, e.g. 1 h
  for the daily jobs), and a deploy can delay a daily job by up to that long. Correct, because
  every job is idempotent and runs at-least-once; leases are deliberately not cleared on exit.
  A job that *finishes* (successfully or not) does release its lease (`runner._run_job`), so it is
  due again after its `interval` even when its `lease` is longer (`receipts.retry_due`: 5 min
  interval, 10 min lease) -- before that fix every job ran every max(interval, lease). The release
  only applies while no later claim exists (`last_started_at` below this claim's plus 1 ms --
  not `<=`: SQLite stores `Now()` with milliseconds but renders a whole-second read-back without a
  fraction, so a text `<=` missed one claim in a thousand and left the lease held), so a run that
  outlived its lease can't free the lease of the runner that took over.
  `gunicorn.conf.py`'s `worker_exit` stops the runner and joins `runner.thread` for up to 5 s, which
  only covers a thread idle between jobs. `SchedulerRunner.run_forever` calls
  `close_old_connections()` every tick; with `DATABASE_URL` (prod/staging: `conn_max_age=600`,
  `conn_health_checks`) each scheduler thread keeps one health-checked persistent connection, which
  is what recovers it from a database restart, and it means **each gunicorn worker holds one extra
  Postgres connection** when the scheduler is enabled (3 by default).
  `./manage.py run_scheduler` remains for local development (the `scheduler` compose service) or a
  dedicated container; job status is a read-only `ScheduledJob` admin.
  Every `JobSpec` carries a `description` (plain words for staff), which that admin shows at the
  top of the job's page (`admin/core/scheduledjob/change_form.html`; a row whose job is no longer
  registered says so); `apps/core/tests/test_scheduled_job_admin.py` fails on a job without one.

`core`'s jobs (`apps/core/jobs.py`) let exceptions propagate (the runner records them in
`ScheduledJob.last_error`; a swallowed one would show as a success). Besides the email-verification and
rate-limit purges, two daily ones keep tables from growing forever (audit #18):
`core.purge_old_task_results` (finished `DBTaskResult` rows past `TASK_RESULT_RETENTION`, 14 days,
succeeded and failed alike, in batches; ready/running rows never) and `core.clear_expired_sessions` (`SESSION_ENGINE`'s
`SessionStore.clear_expired()`; nothing else purges `django_session`). A third daily one,
`core.purge_old_notifications` (90 days, see "Notifications"), does the same for in-app notifications.

`file_transfer`'s six jobs (`apps/file_transfer/jobs.py`; `send_request_notices` is under "File requests" and `purge_previews`, daily, under "File previews"): `meter_transfers` (daily -- charges at
the shared `BillingSettings` storage price, suspends, re-enables as a fallback -- only transfers
already suspended when the run started, never one it suspended itself --, deletes files past the
suspension grace period),
`expire_transfers` (every 5 min -- also finishes the deferred file deletion described above),
`cleanup_drafts` (hourly; deletes a draft or unconfirmed transfer idle for 24 h, i.e.
`Transfer.last_activity_at`, which `uploads.touch_draft` bumps on add/presign/resume/complete/remove
file -- a column with a `db_default`, so an old container keeps inserting; `abort_draft`'s claim
re-checks the idleness via `only_if`, so a draft touched after the job's snapshot is kept; it also deletes the
abandoned unfinished uploads of file requests -- 2 hours with no part in S3, a day otherwise --,
`requests.cleanup_abandoned_files`),
`purge_download_ips` (daily; also nulls a file request's `TransferFile.uploader_ip` after 90 days) and
`send_request_notices` (every minute). Each wraps its
per-transfer work in
`try`/`except Exception: logger.exception(...)` so one bad row can't abort the rest of that run's
batch the way an uncaught exception would (which, since `last_started_at` is already stamped by
the time the job's `func` runs, would otherwise leave every other transfer waiting a full extra
interval too).

### Templates and static files

Always namespaced: `apps/<app>/templates/<app>/…` and `apps/<app>/static/<app>/…`. Every page
extends `core/base.html`, which loads Tailwind (Play CDN pinned to 3.4.17, configured inline with the
sage palette, `brand-*` aliases, a sage-tinted `gray` scale that replaces Tailwind's and the `font-sans`
/ `font-mono` stacks), htmx, Alpine.js, Font Awesome and `core/css/site.css` (issue #214: the
self-hosted Figtree and IBM Plex Mono `@font-face`s under `core/static/core/fonts/`, the motion tokens
and keyframes, the opt-in htmx hooks `row-enter` / `row-leave`, the `btn` press
and the `:focus-visible` ring, and the `prefers-reduced-motion` switch-off). Templates carry no
`focus:ring-*` classes: `site.css` draws the keyboard ring for buttons and links and a sage halo for
fields. Four small shared scripts sit next to the Alpine components: `core/js/tabs.js` (the sliding
underline of `<nav data-tabs>`), `core/js/skeleton.js` (skeleton rows after 250 ms for a `data-list`
container that htmx refreshes), `core/js/sortable_list.js` (`initSortableList(container, {handle, item,
onReorder, label, liveRegion, horizontalKeys, debounceMs})`: SortableJS by a handle, arrow keys on a
focused handle that move the item and keep the focus, polite announcements including "already first/last",
one `onReorder` per burst of key presses, idempotent per container so it can be re-run from `htmx.onLoad`;
a page includes `core/partials/sortable_script.html`, SortableJS 1.15.6 with its integrity hash plus the
helper, before the script that calls it; used by To-do's lists and the account page's Apps form) and the
badge/copy pops in `components.js`. **Themed select** (`core/components/select.html` + `core/js/select.js`, an Alpine `themedSelect`): the site's dropdown instead of the OS's, taking `options` (`{value, label, hint}` dicts), `name`, `id` (for a `<label for>`), `value`, `describedby`, `aria_label`, `root_class`, `compact`, `disabled`; it submits one hidden input that fires bubbling `input`/`change`, so `hx-trigger="change"` works as with a native select, and shows a native `<select>` inside `<noscript>`; tests `apps/core/tests/test_select_component.py`, `tests_e2e/test_select.py`. Statuses, chips, counts and
tags are one tinted pill from `apps/core/templatetags/core_ui.py` (`{% pill %}`, `pill_html`), which the
products' own tags (`status_pill`, `link_status_pill`, `due_badge`, ...) wrap; an empty list is
`core/partials/empty_state.html`. The only un-namespaced templates are core's `admin/` overrides.

**Paste an image to upload it** (issue #313; `core/js/clipboard_paste.js`, `core/partials/paste_hint.html`; tests
`tests_e2e/test_clipboard_paste.py`, the page tests of each product, AI cases FT-70, RCPT-62, TODO-62). One more way to add a
file next to the picker and `initDropZone`: `initClipboardPaste(onFiles, {within, enabled, hint, keep, accept, skipEditable})` (a classic script loaded
before the page script, like `drop_zone.js`) hands `File[]` to **the very callback the drop zone uses**, so a pasted image is
checked, hashed and uploaded exactly like a picked one (same limits, same progress row, same error line). It is used by file
transfer's send, anonymous send and file request pages (`handleFileSelection`), Receipts' upload page (`addFiles`) and To-do's task
attachments and comment forms (`TodoUploader.addFiles`).
- *Only an image is taken.* A `file` item of `clipboardData` whose type is `image/*`. Without one the paste is ignored entirely
  (`preventDefault` is not called, so text pasted into a field still works): text, HTML, a file's path as text and a non-image file
  (a PDF copied in Finder) are all "no image". In an input, textarea or contenteditable **the text wins**: an image together with
  text (copying spreadsheet cells does that) is left to the field; an image alone is taken even there.
- *Name and format.* The local time of the paste, `YYYY-MM-DD-HH-mm-SS.<ext>`, `-2`, `-3` for more in the same second (a
  per-page counter, assigned before the async re-encode so the order is stable). The issue says "if the original format is
  available keep it, otherwise WebP at 85%", so there are two kinds of clipboard image (`isRealFile`: the browser's generic
  placeholder names, `image.png`, `image.jpg`, ... or no name, mean a bitmap; any other name means a file):
  1. **A real file** (copied in Finder or Explorer; Chrome and Firefox hand over its bytes and its own name) **is the original**:
     bytes and type are kept untouched, only the name becomes the timestamp with the original extension (`.png`, `.jpg`; the
     real name is not kept, as the issue asks for timestamp names). `options.accept` (a list of MIME types; default: anything) is
     for a page that cannot take every type as it is: other types are converted like a bitmap. Receipts passes JPEG, PNG, WebP and
     HEIC, so a copied GIF becomes WebP (its first frame) while a copied PNG stays a PNG.
  2. **An anonymous bitmap** (a screenshot, "Copy image": always a re-encoded PNG, the original format is not known) is
     re-encoded as **WebP at 85% quality** with a canvas (`createImageBitmap` + `toBlob('image/webp', 0.85)`; alpha is kept; the
     result is always WebP, even when a tiny PNG would be smaller). A browser that cannot write WebP (`toBlob` answers a PNG, as Safari
     did) or cannot decode the image keeps the original with its own extension. **JPEG, WebP and GIF bitmaps are kept as they are**
     (a GIF keeps its animation); `options.keep` changes that list: Receipts passes JPEG and WebP only, since it cannot read a GIF.
  No server change: Receipts accepts WebP (`DEFAULT_ALLOWED_TYPES`, sniffed by magic bytes), file transfer and To-do accept anything.
  The re-encode runs on the main thread (a very large screenshot can stall the tab for a moment; `OffscreenCanvas.convertToBlob`
  or a "Preparing..." row state is a possible follow-up, not done). **Safari is unverified**: whether WebKit dispatches `paste`
  with the focus on a non-editable element, and what it hands over, was not tested.
- *`skipEditable`.* The page-level registration of the file transfer send pages, the file request page, the Receipts upload page
  and the To-do task page passes `skipEditable: true`: a paste whose target is a text field outside every `within` registration
  (a message or recipients box, the To-do description or title editor, the subtask or reminder fields) is left to the browser, so
  an image pasted there is never uploaded (or billed, for To-do) behind the user's back. A comment form's own `within`
  registration still takes an image pasted into its text box.
- *A paused pasted upload* (file transfer: `resumable_upload.js`): the pasted `File` is kept in memory (`handleFileSelection(files,
  {retain: true})`, `entry.retained`), so the paused row offers **Retry** (resumes with the same `File`) instead of "Choose the
  file", which a pasted image (it has no file on disk) could never satisfy. After a page reload the row is hydrated from the
  server without the `File`, so it shows "Choose the file" as any paused row does (the way out is Remove).
- *Housekeeping.* The polite `role="status"` line is created at the first registration (not on the first paste, which many
  screen readers do not announce), registrations whose `within` left the page are pruned at each registration and each paste (htmx
  swaps `#task-comments`), and a failure in the re-encode or the callback is logged and announced as "Could not paste the image."
- *Permissions: none.* The `paste` event gives the page `clipboardData` because the user pressed Ctrl+V / ⌘V (or used the browser's
  Paste menu), with no prompt. Only the async `navigator.clipboard.read()` asks for permission, and **nothing here uses it** (no
  "Paste" button): a page cannot read the clipboard unprompted, so nothing is uploaded unless the user pastes.
- *Where a paste goes.* One document-level listener serves every registration. `within` (an element: a To-do comment form) takes a
  paste whose target is inside it (the innermost wins; a registration whose element left the page is dropped, since htmx swaps the
  comments); without `within` it is the page-level target (with `skipEditable`, not for a text field); `enabled()` is asked at paste time. **To-do task page: a paste with the
  focus anywhere in a comment form (the text box included) is a file of that comment (a draft, `for_comment`); a paste anywhere else
  is an attachment of the task.** No registration where the drop zone isn't rendered or wired: not on a completed or trashed task
  (comment forms of a completed task still take one), not while storage is paused (`frozen`), not on a file request that is Done.
- *Hint.* `core/partials/paste_hint.html` ("You can also paste an image: Ctrl+V", `hidden`, `data-paste-hint`) sits in each drop zone
  and in the comment form; the script reveals it when it registers, so it never shows where pasting does not work, nor on a
  touch-only device (`(any-pointer: fine)` false), and it reads **⌘V** on Apple platforms. A polite `role="status"` line says
  "Pasted <name> from the clipboard." (the rows themselves are in each page's own list).

**Colour schemes** (`apps/core/color_schemes.py`, the source of truth: a frozen `ColorScheme` per
scheme with a 10-step accent scale and an 11-step tinted neutral scale, `DEFAULT = 'sage'`,
`CHOICES`, `get_scheme` / `scheme_for(user)`, which read `user.color_scheme` with `getattr` since
`core` can't import `accounts` and fall back to Sage for a visitor or a stale value). The Tailwind
config in `base.html` no longer holds hex values: `sage-*`, `brand-primary` / `brand-dark` and
`gray-*` are `rgb(var(--c-brand-<step>) / <alpha-value>)` and `rgb(var(--c-gray-<step>) / ...)`, and
`core/css/color_schemes.css` (loaded before `site.css`, which uses the same variables) gives them
values per `<html data-scheme="<id>">`, with Sage also on `:root`. So the class names keep saying
`sage` and mean "the accent". `base.html` renders `data-scheme`, the `theme-color` meta, and the
favicon and header logo of the scheme through `{% load color_schemes %}{% active_color_scheme as
scheme %}`; elements marked `data-scheme-logo="<size>"` are swapped by the `themeChanged` listener.
`accent-*` is the same scale under its proper name, for new markup. **High contrast**
(`<html data-contrast="high">`, rendered from `user.high_contrast`) is computed by
`color_schemes.palette(scheme, dark=, high_contrast=)`: the ends are pinned (gray 50 and accent 50
white, gray 900/950 and accent 900 black; in dark also gray 100 white) and the rest moves one step
away from the page: in light, gray 100 to 800 and accent 600 to 800 take their darker neighbour's
value and `--c-surface` becomes the old gray 100; in dark, gray 200 to 700 and accent 100 to 300
take their lighter neighbour's (gray 800, the cards, is kept). The stylesheet has one block of the
changed variables per scheme and mode (`html[data-scheme][data-contrast="high"]:not(.dark)` /
`.dark`). **`bg-white` is `rgb(var(--c-surface))`** (Tailwind `backgroundColor.white`; only the
background, `text-white` stays white): white, except in light high contrast, where cards, fields
and menus are a step darker than the page. The page and the header are **`bg-page`** (always
white), so never put `bg-white` on a page-level wrapper. Tests check that high contrast keeps every
text pair at 4.5:1, body text at 7:1, and never lowers a contrast. **The primary button has its own
variables** (`--c-primary`, `--c-primary-hover`, `--c-on-primary`; Tailwind `bg-primary`,
`hover:bg-primary-hover`, `text-primary-on`, and `bg-brand-primary` is `bg-primary`): accent 300,
accent 400 and gray 900, set on `:root`, which the `solid` schemes (Midnight, Graphite) override
with accent 600, accent 700 and white under `html[data-scheme=...]:not(.dark)` (light mode only:
white on the mid accent fails 4.5:1 in dark). The stylesheet holds variables only; two rules in
`site.css` make `:is(a, button, input[type=submit]).bg-brand-primary` take the label and hover
variables, so the templates' `bg-brand-primary text-gray-900 hover:bg-sage-400` recipe needs no
edit and a `bg-brand-primary` progress bar is left alone. Things selected like the primary button
(the date picker's day, the theme option) use `bg-primary text-primary-on`.
**`./manage.py build_color_schemes` writes the stylesheet, the recoloured logos**
(`core/images/schemes/<id>/logo_{32,128}.png`, a brightness-to-scale mapping of the sage logo with
Pillow) **and `docs/ui-design/reference/assets/color-schemes.js`** (the data of the reference page
`color-schemes.html`); `test_color_schemes.py` fails while the committed stylesheet or that file
differs from what the module generates, when `reference.js` differs from Sage, when a logo is
missing, or when a scheme's text pairs fall under 4.5:1. That contrast test covers the recipes and
every `text-sage-<step>` / `text-accent-<step>` class the templates use (a guard test fails on a
step it doesn't know): words use 600 to 800 with `dark:` 300 or 100; 300 to 500 without `dark:` are
icon-only, enforced per tag. The live switch is covered by Playwright
(`tests_e2e/test_color_scheme.py`). Not themed, on purpose:
emails, the web manifest and app icons, the push icon, `qr_code/unavailable.html`, To-do's default
label colour and the admin (jazzmin). **Never write a brand or neutral hex in a template, script
or `site.css`**; use the classes or `rgb(var(--c-brand-300))`.

**Date and time wording, and zones** (issue #245). Three independent things decide what a date or time
on a page looks like; keep them apart:

- **The zone** (`TIME_ZONE` is UTC and the database holds UTC; a signed-in user may also have a saved
  time zone, `User.timezone`, issue #177, see "Auth" > "Time zone", which `TimezoneMiddleware`
  activates for the request). With it active, `localtime()`, `localdate()`, `make_aware()` and
  `{% now %}` use the user's zone, and so does the formatting below (an aware datetime is converted
  with `timezone.localtime` first). Code that has to compute with the zone calls
  `apps.accounts.services.timezones` (`user_tz`, `user_today`, `local_datetime`).
- **The wording** (`apps.core.datetime_format`, `User.date_format` / `time_format`, see "Auth" >
  "Date and time format"). **A page never formats a date itself**: it uses `{% load datetime_format
  %}` with `|fdate`, `|ftime`, `|fdatetime` (each takes a style), or `{% local_time %}`.
  `DisplayFormats(date_order, clock)` is a frozen dataclass; `date_order` is `mdy`, `dmy` or `public`.
  **`PUBLIC`** is the fixed wording of everything public: `Nov 5, 2026` (month as three letters,
  English, written by hand so the process locale never changes it) and `Nov 5, 2026, 9:05 PM`. A context
  variable holds the formats active for the request (`activate`, `deactivate`, `get_active`, default
  `PUBLIC`, and the `override(formats)` context manager). `TimezoneMiddleware` activates the signed-in
  user's (`formats_for(user)`, duck-typed on `date_format` / `time_format`) and deactivates after the
  response; it skips `TIMEZONE_MIDDLEWARE_SKIP_PREFIXES` (`/go/`, `/s/`, `/t/`, `/n/`, `/w/`, `/q/`, `/w9s/`, `/w9r/`, `/static/`, `/api/`), so
  **public pages and the API render `PUBLIC` for everyone**, a signed-in owner included. Any other
  page an anonymous visitor reaches renders `PUBLIC` too. **Messages are always public**: an email, a
  notification or a push is written by a job or for someone who may have no account, so it passes
  `PUBLIC` explicitly (`format_date(..., PUBLIC)`) or uses `format_utc(value)` /
  `utc_date_time(value)` (UTC, public wording; the email says "UTC" next to it): the file transfer
  emails (`This link expires on Nov 5, 2026, 9:05 PM UTC.`), Receipts' attention email, the feedback,
  email-changed and password-changed emails, and To-do's reminders (`due_label`: `Due Nov 5, 2026,
  9:05 PM`, `Due today`; `snoozed_label`: `9:05 PM`, `Thu Nov 5, 9:05 AM`). Never rely on whatever was
  last active in a thread.
  Styles (`format_date(value, style, formats=None, today=None)`): `full` (`11/05/2026`), `compact`
  (`11/05`, the year added when it is not the current one in the active zone: `11/05/2027`; `Nov 5`),
  `weekday` (`Thu 11/05/2026`) and `heading` (`Thursday, 11/05`); `format_time` (`9:05 PM`, `21:05`) and
  `format_datetime` (`date, time`); `month_day_words(month, day)` (`March 3`, `3 March` for `dmy`) for
  the repeat sentences, which keep words. **Where words stay words:** To-do's `Today`, `Tomorrow` and the
  weekday for the next 6 days (`Today 10:00 PM`, `Thursday 9:05 PM`, then `11/05` or `11/05/2027, 9:05
  PM`), the calendar header (`November 2026`) and Short URL stats' month buckets (`Nov 2026`); the
  Short URL day and week buckets follow the setting (`compact`). Where the year was already left out
  (row badges, "added ...", due chips) `compact` drops it; everywhere else it is `full`. Inputs and
  `data-*` attributes stay ISO (`Y-m-d`, `H:i`): **`apps/core/tests/test_date_format_guard.py` fails on any
  template that formats a date with Django's `|date` / `|time`** other than those machine values (a
  line with `value="`, `min="`, `max="`, `data-` or an include of the date or time field), so a new
  template cannot bring a fixed format back; a second test in that file does the same for non-test Python
  (`strftime` / f-string formats with month or weekday names, `%I %p`, locale directives, `%H:%M`, `%d/%m`;
  machine values, the admin and `__str__` are in a per-entry, reasoned allow-list, and a stale entry fails).
  **The API writes the public wording in every text field** (its dates are ISO values), the CSV export, the
  admin and the CLI tables are unchanged. The `|fdate` / `|ftime` / `|fdatetime` filters return `''` for a
  value that isn't a date or time (and log a warning once per process and filter, never the value), as
  Django's `|date` does, while the Python functions stay strict. `<html>` carries `data-date-format="mdy|dmy|public"` and `data-time-format=
  "12h|24h"` (`{% format_data_attrs %}`) for the browser scripts.
- **The visitor's own zone in the browser.** `core/js/local_time.js`, loaded on every page by
  `core/base.html` and re-run on whatever htmx swaps in (`htmx:load`), shows times in **the browser's
  zone, not the saved one** (normally the same place; when they aren't, a `{% local_time %}` shows
  where the visitor is, while `|fdatetime` shows where the account says they live). The *wording* is
  the site's, not the browser's locale: `core/js/datetime_format.js` (`window.ZTDateTime`, the twin of
  the Python module: `formatDate`, `formatTime`, `parseDate`, `parseTime`, `monthDayWords`) reads
  `<html data-date-format data-time-format>` (or the element's own). The script is independent of the
  middleware: the tag always renders the UTC value and the UTC fallback in the active wording
  (`11/05/2026, 9:05 PM UTC`), and the inputs always submit UTC.

The browser-side pieces:

- **Showing**: `{% load local_time %}{% local_time value %}` (`core/templatetags/local_time.py`)
  renders `<time datetime="<UTC ISO>" data-local-time="long" data-date-format="mdy" data-time-format=
  "12h">10/27/2026, 1:51 PM UTC</time>`, the UTC fallback marked "UTC" for a visitor without JavaScript,
  which the script rewrites locally. Styles: `long` (default, the `full` date and the time), `short` (the
  `compact` date: no year this year), `iso` (`2026-10-27 1:51 PM`, for tables; the date stays ISO, the
  time follows the clock); `title=True` renders only the attributes for an element of your own and
  localizes its tooltip instead of its text (the notification list's relative "3 hours ago"). Used by
  file transfer (dashboard row, download and manage pages), billing history, the receipt page,
  notifications, Short URLs and To-do's comment times.
- **Date and time fields.** **No native `<input type="date|time|datetime-local">` anywhere** (their look
  and order follow the browser's locale, not the account's). `core/components/date_picker.html` +
  `core/js/date_picker.js` (`DatePickerWidget`, a `forms.DateField` widget, or an `{% include %}`) is a
  text box showing the date in the user's order (`11/05/2026`; placeholder `mm/dd/yyyy` or `dd/mm/yyyy`;
  a field on a public page is typed month first), a calendar button and a hidden input carrying the
  ISO value that is submitted. Typing accepts the user's order with `/`, `-` or `.`, 1- or 2-digit day
  and month, a 2- or 4-digit year and ISO (`2026-11-05`), parsed on blur and on Enter; a bad or
  out-of-range (`min` / `max`) date shows a message under the box, sets `aria-invalid` and leaves the
  hidden value at its previous date (a typo never clears a saved one). `core/components/time_field.html`
  + `core/js/time_field.js` (`TimeFieldWidget`) is the same for a time: a text box showing `10:00 PM` or
  `22:00` that accepts `22:00`, `2200`, `10pm`, `10:30 p`, `10.30pm`, `9`, and an ARIA combobox listbox of
  half-hour suggestions (arrows, Enter, Escape); `required` refuses an empty box. **The hidden input
  fires bubbling `input` and `change` events when the value changes**, and the text box's own `change` is
  stopped (`@change.stop`), so an htmx form refreshing on `change` hears only the finished value
  (Receipts' filters listen with `from:#date_from_value`, the id the `hidden_id` argument puts on the
  hidden input; To-do search's `hx-trigger="submit, change"` needs nothing), and `field_errors.js` shows
  server messages under the visible box (a hidden input stands for the first visible control next to it;
  a click inside `data-field-wrap`, but not in its text box, counts as editing). Other scripts write a
  value with a `field-set` event on the hidden input (`detail.value`; To-do's AI chip does) and a parent
  Alpine scope binds one with `x_model='until'` (`x-modelable`; the repeat control's last date). A
  disabled field is `disabled` or an Alpine `disabled_expr` (To-do search's custom range). Arguments:
  `name` (empty for a field that only feeds a script), `id` (on the text box), `value`, `min`, `max`,
  `aria_label`, `describedby`, `root_class`, `compact`, `amber`, `required`, `disabled`.
  **A typed value that was refused is never silently dropped on save**: every field's root carries
  `data-commit-field`, and `datetime_format.js` listens for `submit` (capture, on the document, so before
  htmx's own listener) and, for a non-GET htmx request carrying a form's values without a submit,
  `htmx:confirm`; it asks each *visible, enabled* field of the form to `commit()` and, if one refuses,
  cancels the request, keeps the message under the box and focuses it. `required` refuses an empty box
  (`Enter a date.` / `Enter a time.`) and hides the date calendar's Clear (To-do's Postpone date is required).
  **The calendar is built only while open** (`built` flag, dropped 300 ms after closing so the fade-out
  finishes): a closed picker, one per To-do row, is just the text box and the button. `place()` keeps the
  open calendar inside the viewport (shifts it left of the field when it would overflow). Escape closes
  only the calendar while it is open (propagation stopped), so a Postpone menu around it stays. The error
  line is an always-present `aria-live="polite"` paragraph.
- **Entering an instant** (`data-utc-pair`): Short URLs' Expires is a date field and a time field
  (no `name`) wrapped in `data-pair-date` / `data-pair-time` inside `<div data-utc-pair
  data-utc-target="<id>">`, next to a hidden input `<id>` that carries the field's `name` and is
  prefilled in UTC with an offset (`2026-10-27T13:51Z`); `local_time.js` splits it into the browser's
  local date and time on load and writes the UTC value (`2026-10-27T13:51:00.000Z`) back whenever
  either changes (a date alone means the end of that day, `23:59`), which Django's `DateTimeField`
  parses as aware. Without JavaScript the field is not sent. File transfer's expiry is a date field.

### Docker

One `Dockerfile` (multi-stage: `uv sync --frozen --no-dev` in a builder, so no dev tools ship;
venv copied to `python:3.14-slim`), shared by every service in `docker-compose.yml`: `web`,
`worker`, `worker-receipts`, `scheduler` and `db` (that split is the local-development layout
only; a deployment runs one container, below). The build runs `collectstatic` so WhiteNoise can
serve static files with `DEBUG=False`. `.env.local` is mounted into `web`, `worker`,
`worker-receipts` and `scheduler` because settings require an env file.

- The image's `CMD` is `python supervise.py` (stdlib only, PID 1 after the entrypoint's `migrate`).
  It starts gunicorn (`config.wsgi`, `-c gunicorn.conf.py`, which starts the scheduler thread in
  each worker when `SCHEDULER_ENABLED`) and, unless `RUN_TASK_WORKER` is `0`/`false` (default on),
  two queue workers, `manage.py db_worker` (the `default` queue) and `manage.py db_worker
  --queue-name receipts` (issue #98). It forwards SIGTERM/SIGINT to all its children, gives them 30
  s to exit before SIGKILL, and exits as soon as any child exits (non-zero if one died on its own) so
  `restart: unless-stopped` recovers the whole container. This is how a deployment runs web,
  scheduler and queue worker in one container; the queue worker can't start before migrations
  because the entrypoint finishes them first. Exit status: a child killed by a signal maps to
  `128 + signum`, and a child that had to be SIGKILLed after the grace period makes it 137. With
  `ENVIRONMENT=prod` and `SCHEDULER_ENABLED` unset it logs a prominent warning at start.
- **Coupling, deliberately**: because the supervisor exits when *any* child exits, a `db_worker`
  crash (an OOM kill, an `OperationalError` during a database restart) restarts the whole container,
  i.e. web downtime and dropped in-flight requests, and a crash-looping queue worker is a
  crash-looping site. This was chosen over restarting `db_worker` in place because it is simple and
  leaves Docker's restart policy as the single recovery mechanism; revisit it if the queue worker
  proves flaky.
- **Shutdown timing**: three values must keep this order, each strictly below the next:
  gunicorn's `graceful_timeout` (25 s, `gunicorn.conf.py`) < `supervise.py`'s grace (30 s, then
  SIGKILL) < the container's stop grace period (40 s, `stop_grace_period` in the infra compose,
  joaonc/infra#370). Docker's default is 10 s, which would cut all of it short.
- Locally, `web` is overridden with `runserver` (so neither the scheduler thread nor the
  supervisor runs) and has a TCP healthcheck on port 8000 that the other two services key their
  startup off of.
- Local compose only: `worker` runs `./manage.py db_worker`, `worker-receipts` runs `./manage.py
  db_worker --queue-name receipts` and `scheduler` runs `./manage.py run_scheduler`, each its own
  service/container. (A shell script backgrounding both
  with `&` was tried and never worked: `/bin/sh` in `python:3.14-slim` is dash, which has no
  `wait -n`, and `sh` as PID 1 doesn't forward `SIGTERM`; hence the Python supervisor above.)
- `db` is this stack's own Postgres (`postgres:18-alpine`), separate from the shared
  `docker-compose.postgres.yml` used across repos for local dev tooling (see that file's header) --
  `db` is part of the deployable stack the other services depend on.

Only `web` runs `docker-entrypoint.sh`'s `migrate` step (followed by `world_time_seed_cities`, see "World Time") (`RUN_MIGRATIONS=1`; `worker`,
`worker-receipts` and `scheduler` explicitly set `RUN_MIGRATIONS=0`) -- the others `depends_on: web:
condition: service_healthy`, and `web`'s healthcheck can only pass once gunicorn/`runserver` is
actually listening, which the entrypoint only starts after `migrate` finishes, so this also rules
out the migration race two concurrently-starting containers would otherwise hit. The database is
`DATABASE_URL` (Postgres, via `dj-database-url`; compose points it at `db`) when set, SQLite
otherwise; `ENVIRONMENT=prod` refuses to start without it -- a separate `worker`/`scheduler`
container can't share a SQLite file with `web`, which is why Postgres was a prerequisite for this
issue -- it's also what backs `apps.core.ratelimit`'s DB storage path by default (see "Rate
limiting" above), so no extra compose service is needed for that either. Behind nginx,
`SECURE_PROXY_SSL_HEADER` and `CSRF_TRUSTED_ORIGINS` (from `BASE_URL`) keep HTTPS form posts
passing the CSRF check, and nginx must also set `X-Real-IP` from the real client address for
`file_transfer`'s download-IP logging and every per-IP rate limit to be trustworthy -- **and
gunicorn must only ever be reachable from nginx's own private Docker bridge address, never
published on a public interface directly**, since `settings.TRUSTED_PROXIES`' default trust list is
exactly that private range (see "File transfer specifics" and "Rate limiting" above's "Trusted
proxy"). A coarse per-IP `limit_req` in nginx itself is configured in the `infra` repo
(`apps/ziptrigo-apps/nginx.conf`, issue #119; main zone plus a looser short link zone for
`/go/<code>` and the `/s/` short link shapes (#170), see "Rate limiting" above).

## State of the test suites

Run everything with `inv test unit`: 0 failures, gated by CI (`.github/workflows/ci.yml`, `inv lint
all --check` then `inv test unit`). CI runs the tests only when the push or PR changes a file
under `apps/` (lint always runs), so a change elsewhere that tests depend on -- `admin/`'s CLI
tests, `config/`, `conftest.py`, `pyproject.toml`, `uv.lock` -- is not tested by CI: run
`inv test unit` locally for those. Two contracts are worth knowing since they aren't obvious from
the code alone:

- `JWTAuth`/`AsyncJWTAuth` (`apps/accounts/auth.py`) catch ninja_jwt's `InvalidToken`/
  `AuthenticationFailed` and return `None` rather than let it escape -- Django Ninja's own auth
  contract is "`None` means 401"; letting the exception propagate instead is a 500 in production on
  any malformed/expired/unknown-user `Authorization` header.
- An async test that touches the ORM directly wraps each call in `sync_to_async` and runs under
  `pytest.mark.django_db(transaction=True)` (see `apps/qr_code/tests/test_services.py`) --
  `sync_to_async`'s executor runs on a different thread than the one pytest-django's default,
  non-transactional `django_db` fixture opens its connection on, and a second SQLite connection
  touching the same file while that transaction is open deadlocks.

See issue #51 for the history of how the rest of the suite (a stale DRF-era test client, an
admin-redirect-vs-403 expectation, an unconfirmed-email test fixture) got to green.

## Known gaps

- The admin credits API (`POST /api/billing/users/{id}/credits`) now refuses to take a balance
  below zero (`CreditAccount.balance` is unsigned); it used to allow it.
- `file_transfer` phases 1 through 3 (issue #55) are built: logged-in *and* anonymous sending (email
  confirmation, per-IP-per-day caps, the anonymous manage link, claim on login), the download page
  with per-file and "download all" (zip) downloads, dashboard with all actions and a per-download
  log, metering, all emails, settings, queue and scheduler, resumable uploads, a JWT `/api/ft/`
  router and `admin/filetransfer.py` (see "API" above for all three). **Anonymous sending is gated
  off by default** (`FileTransferSettings.anonymous_enabled = False`); rate limiting (#53) no longer
  blocks turning it on, see "Rate limiting" above and "File transfer specifics"' anonymous-sending
  paragraph -- flipping it on is now a rollout decision, not a known gap. Abuse reports, admin
  takedown, a sender block list and an optional per-transfer auto-hold (originally phase 3, spec
  section 16, deferred to issue #59) are built -- see "File transfer specifics" above. No
  staff-notification email on an auto-hold: skipped rather than invented, since this project has no
  `ADMINS`/admin-email setting to send one to.
- Receipts (#98) is fully built (phases 1 to 4: backend, email intake, the web pages, the JWT API
  and CLI; see "Receipts" and "API" above). The email-header shapes in `services.mime` were
  confirmed on staging by the infra spike (see "Email intake"), except a BCC and a Gmail
  auto-forward, which have not been seen on real mail yet. Its prerequisites live elsewhere: the infra
  bucket policy, IAM user, SES rules and `receipts_env` (the `infra` repo), and the owner putting
  `receipts_env` plus `OPENAI_*` into `.env.prod`/`.env.staging` before the first deploy that
  contains Receipts (prod refuses to start without them).
- Receipts sender authentication (#98 / #108): how real SES accepts and renders a *crafted* MAIL FROM
  or EHLO (a quoted local part holding `;`, an address-literal EHLO) is **untested on real SES**. The
  parser in `services.mime` is built to be safe whatever SES does (strict structure, value grammars
  and the `Return-Path` / `Received` cross-checks; see "Email intake"), but a `swaks` test against
  staging (`--from '"x;dkim=pass header.i=@victim.com;dmarc=pass header.from=victim.com"@attacker.test'`,
  `--ehlo 'x;dkim=pass,header.i=@victim.com'`, then look at the stored `Authentication-Results`,
  `Return-Path` and `Received`) is recommended to confirm what SES writes, and that a legitimate
  EHLO or MAIL FROM it renders differently from what the grammars expect is not being rejected.
- Short URLs (#162) is fully built (phases 1 to 4: links and billing, analytics, password and
  preview, abuse tooling, the JWT API and CLI; see "Short URLs" above). Destinations are checked
  against Google Safe Browsing (#163) once `SAFE_BROWSING_API_KEY` is set in the env files; until
  then (`short_url.W002`) the only defences are the blocked-domain list, reports and takedown. One
  infra follow-up remains: the
  GeoLite2-Country database plus `GEOIP_PATH` have to be provided to the containers (#171: until
  then every click's country is unknown and `short_url.W001` shows at every deploy). nginx's coarse
  `limit_req` is designed to count `/s/<code>`, `/s/<code>+` and `/s/<code>/unlock` in the looser
  short link zone (#170), sized well above what a crowd behind one shared address produces.
  `admin/shorturl.py` is the first CLI on `admin/utils.py`'s shared `api_request`;
  `receipts.py` and `filetransfer.py` still carry their own copies of it.
- To-do projects (#314) are built (three parts). The Android app, which is built from
  `docs/openapi.yml`, does not use the new endpoints and fields yet.
- To-do (#161) is built in waves. Only the foundation (#178: tasks, subtasks, labels, numbering, task
  billing, the web pages) and repeating tasks (#179) exist; comments, search, reminders, attachments,
  AI date parsing, email intake and the JWT API/CLI are their own sub-issues. Completing a repeating
  task whose next occurrence the balance can't cover is what creates an *unpaid* task (and sets
  `creation_blocked_at`). The AI plan `tests_e2e/ai/todo.md` has not been run end to end by an agent
  yet.
- Notes (#260) is built in six PRs; the foundation (models, services, the web pages, the admin and the
  Trash purge), renewals (the yearly charge, the lock, resuming on a top-up, the warnings), sharing
  (links, the public pages, editing through a link, reports and takedown) and search with saved
  filters exist, with the JWT API (`/api/notes/`) and the `inv notes` CLI. Renewals run in the daily
  `notes.renew` job inside the web workers, like the other daily jobs; the first deploy after the
  foundation charges every paid note whose `paid_through` has already passed. The additions
  to the Privacy Policy for Notes and World Time (and the matching Terms text) were released with the
  bump of `TERMS_VERSION` to `2026-11-14` (#302).
- W-9 Tracker (#360) is built up to phase 5c (see "W-9 Tracker"): uploads, reading with the AI (1 credit, refunded when it
  can't be read) or typed-in details, vendors, mark as sent, 1099 decisions, Missing W-9, the Trash, storage billing, accounting contacts, sending W-9s to accounting by a link opened with a code and asking a vendor for a W-9 with a link (5b) and downloading the W-9s as zip files or a CSV (5c). **Its storage settings are optional and the infra side (IAM
  scope for `w9/*`, the env files) is not in place:** until `W9_S3_BUCKET` and the two keys are set on each deployment W-9
  uploads are off and the pages say so. Reading needs `OPENAI_API_KEY` and a model (`OPENAI_W9_MODEL` or `OPENAI_RECEIPTS_MODEL`) in each environment's env file, and the
  `receipts` worker; without them W-9s are typed in. W-9s can be received by email (5a) once the infra side lands (the SES rule
  for `w9+*@`, the IAM scope for `w9/inbound/*` and `w9/failed/*`, a lifecycle expiry on `w9/inbound/`); the API is not built.
- Welcome credits (#160) are built and **on by default** (1,000 credits; set `BillingSettings.
  welcome_credits` to 0 to turn them off). Limits worth knowing: the remembered addresses start with
  the confirmed accounts that exist when `accounts.0006` runs, so an address an existing account has
  already left is new again; rotating `SECRET_KEY` has the same effect (see "Welcome credits");
  someone with several mailboxes (not aliases of one) can still get the credits once per mailbox.
- Rate limiting (#53) is in place site-wide (see "Rate limiting" above) using an in-house limiter
  on a dedicated DB-backed model (or Redis, when `CACHE_URL` is set); the coarse nginx `limit_req`
  that backs it up as defense-in-depth is configured in the separate `infra` repo (#119), not
  yet deployed when this was written.

## Conventions

- **The API spec** (`docs/openapi.yml`): **a change that touches the API -- an endpoint, a path or
  query parameter, a request or response schema or field (its description too), a status code, the
  auth, a router mounted in `config/api.py` -- runs `inv api generate` and commits
  `docs/openapi.yml` and `config/api_version.py` in the same PR.** Choose the bump: `--bump major`
  for a breaking change (an endpoint or field removed or renamed, a type narrowed, a new required
  input, a status code a client relies on changed), `--bump patch` for wording only (summaries,
  descriptions), the default minor for anything added. Never edit either file by hand. CI fails
  while the file is stale (`apps/core/tests/test_openapi_doc.py`). Two PRs that both bumped
  conflict on those two files: take main's versions and run `inv api generate` again.
- **AI-agent test plans** (`tests_e2e/ai/*.md`, one per area plus `preflight.md`, `emails.md` and
  `notifications.md`): **a change that adds, removes or changes something a user or an admin can
  see or do updates the plan of its area in the same PR**, like unit tests -- new cases for a new
  feature (happy path, every refusal with its message quoted from the code, permissions, its emails
  in `emails.md`, its notifications in `notifications.md`, its admin in `admin.md`), edited cases for
  a changed one, and a preflight check in `tests_e2e/real_services.py` for a new external service.
  The rules are in `tests_e2e/ai/README.md`, "Keeping the plans current". The plans run on demand
  (not in CI) against `python tests_e2e/ai/serve.py`, which uses the local services in docker:
  Postgres (`docker-compose.postgres.yml`, its own `ziptrigo_e2e_ai` database, recreated per start),
  Floci (one `ziptrigo-e2e-ai` bucket for every product, emptied per start; endpoint and keys are
  forced to Floci's, so a run can never reach real AWS) and email over SMTP read back over IMAP
  with the credentials in `tests_e2e/ai/emails.yaml` (gitignored; `emails.example.yaml` documents
  it). Every email is *delivered* to that one mailbox, with the site's recipient in `To:` and
  `X-E2E-Run` / `X-E2E-Original-To` headers, and `/__e2e__/mail/` lists the run's emails
  (`tests_e2e/real_services.py`; nothing in `apps/` changed for it). Before serving, `serve.py` runs
  the preflight checks (database, each product's S3 storage incl. CORS and presigned PUT/GET, the
  SMTP/IMAP round trip; `tests_e2e/ai/preflight.py`, also at `/__e2e__/preflight/`) and refuses to
  start on a failure. Shell steps of the plans go through `tests_e2e/ai/manage.py [--port N]`,
  which runs `manage.py` with the environment `serve.py` recorded in `tests_e2e/ai/.run/<port>.json`.
- Python 3.14 (pinned by `.python-version`; the Dockerfile builds on `python:3.14-slim`),
  100-column lines, PEP 8. Ruff lint set is `E,F,W,I` with `E266,E501,E701,F811` ignored;
  migrations are excluded.
- **`ruff check .` and `ruff format --check .` both pass.** Keep them that way — run
  `inv lint ruff .` before committing.
- **Single-quoted strings** (`ruff format --quote-style single`); triple-double-quoted docstrings.
- Modern type syntax: `str | None`, not `Optional[str]`. Type-checked with `ty` over `apps/`,
  `config/` and `admin/`, which gates `inv lint all` / CI. Django model/queryset attributes that
  only exist via metaclass magic (`.objects`, `.DoesNotExist`, a `ForeignKey`'s auto `_id`
  companion attribute, reverse accessors) or descriptor-based field typing that `ty` can't infer
  without a django-stubs-equivalent plugin are handled at the point of declaration with an
  explicit annotation or `cast(...)`, or -- where that's not practical -- suppressed at the point
  of use with a targeted `# ty: ignore[rule-name]` and a comment.
- Models, schemas, forms, routers/api, services and views are packages with one domain per file,
  re-exported from `__init__.py`. Follow this when adding to any app.
- Every app namespaces its URLs with `app_name` (its label): `'accounts:login'`,
  `'qr_code:dashboard'`, `'core:home'`, … The `/go/<code>` short links are `'go:redirect'`.
- Admin CLIs: typer apps with `no_args_is_help=True`, a module docstring as `help`, and a `--dry`
  option threaded through `admin.utils.run`.

### GitHub issues

Label every issue with the app(s) it applies to: `Users` (accounts), `Billing`, `Core`, `QR Code`,
`File Transfer`, `Url` (short_url), `Todo`, `Notes` (notes), `World Time` (world_time), `W-9` (w9; a new label, create it when it is first needed). Work that happens in the separate `infra` repository is tracked here under
`Infra`. An issue that touches several apps gets several labels.

### Adding an app

1. `apps/<name>/` with the layout above; `AppConfig` with `name = 'apps.<name>'`,
   `label = '<name>'`.
2. For a product: register a `ProductApp` in `AppConfig.ready()` (see `apps/qr_code/apps.py`).
3. Add to `INSTALLED_APPS`, mount URLs in `config/urls.py`, add its API router in `config/api.py`.
4. Add it to the products layer of the import-linter contract in `pyproject.toml`.

## Design system

**`docs/ui-design/README.md` is the source of truth for every web page** (principles, colour, type,
shape, motion, each component with its markup, and the checklist in section 16), with live pages in
`docs/ui-design/reference/`. A PR that adds or changes UI is reviewed against that checklist; its
"Known deviations" table lists what existing templates still do differently. Text is Figtree
(`font-sans`), codes and addresses IBM Plex Mono (`font-mono`); motion answers an action, uses the
tokens in `core/css/site.css` and is off under reduced motion. The look refresh is issue #214.

Sage green palette derived from the logos. Use it for any new web interface.

| Token | Hex | Use |
|---|---|---|
| Sage Green | `#8FA89E` | brand, buttons/CTAs |
| Dark Slate | `#3B4A47` | headers, hover states |
| Light Sage | `#B5C7BE` | borders, subtle fills |
| Deep Charcoal | `#2C3432` | primary text, dark-mode bg |
| Soft Mint | `#D4E0DA` | light backgrounds, dividers |

Tailwind scale: `50 #f4f7f6 · 100 #d4e0da · 200 #b5c7be · 300 #8fa89e · 400 #728e84 · 500 #5a736a ·
600 #475a53 · 700 #3b4a47 · 800 #2c3432 · 900 #1e2422`.

Neutrals are the `gray` scale, overridden in the Tailwind config with sage-tinted values (`50 #f6f8f7 ·
100 #eef1f0 · 200 #dfe4e2 · 300 #c6cecb · 400 #98a39f · 500 #66716d · 600 #4f5956 · 700 #3c4441 ·
800 #282e2c · 900 #1a1f1d · 950 #111514`); keep using `gray-*`, not `slate`/`zinc`/`neutral`.

The admin uses django-jazzmin, themed via `JAZZMIN_SETTINGS` in `config/settings.py` with
`core/css/jazzmin_custom.css` and a `core/js/admin_theme_toggle.js` light/dark toggle.
