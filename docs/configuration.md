# Configuration

MathLLM reads Django settings from environment variables. `mathllm/settings.py`
contains the defaults and the logic that builds the database and Ollama
clients. `.env.example` is the key-level template; this page explains the
behavior and defaults of the settings that matter when running or changing the
app.

For model-specific behavior, see [Ollama](ollama.md). For first-run setup, see
[Getting started](getting-started.md).

## How configuration is loaded

- The development scripts `dev.ps1` and `dev.sh` load `.env` from the project
  root and run `manage.py` with the project virtual environment.
- A direct `python manage.py ...` or `uv run python manage.py ...` command does
  not load `.env`. Export the variables in your shell, or use the development
  scripts, so the app sees the same values.
- Environment variables take effect when the process reads them. Restart the
  server after changing model, database, or startup settings. Some settings are
  read per request, but restarting is the predictable way to pick up changes.
- `.env` is local and must not be committed. Only `.env.example` is tracked.
- This documentation covers local development. In a deployment, provide
  variables through the runtime environment or your platform's configuration
  mechanism.

## Database

By default, MathLLM stores accounts, sessions, and app data in a single SQLite
database at `db.sqlite3`. PDF files are media files under `media/`, separate
from the database.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DB_ENGINE` | `sqlite3` | Database backend: `sqlite3`/`sqlite` or `postgresql`/`postgres`. |
| `DB_NAME` | `db.sqlite3` for SQLite; required for PostgreSQL | SQLite file path relative to the project root or absolute; PostgreSQL database name. |
| `DB_USER` | empty | PostgreSQL user. |
| `DB_PASSWORD` | empty | PostgreSQL password. |
| `DB_HOST` | `localhost` | PostgreSQL host. |
| `DB_PORT` | `5432` | PostgreSQL port. |
| `DB_CONN_MAX_AGE` | `0` | Persistent connection age in seconds (PostgreSQL). |

### SQLite

SQLite needs no extra setup. The default file is `db.sqlite3` in the project
root. Set `DB_NAME` to another relative or absolute path if you want a
different file. The database holds accounts, sessions, and history rows; PDF
binary files live under `media/`.

### PostgreSQL

1. Create a database and role, for example with `psql`:

   ```sql
   CREATE ROLE mathllm LOGIN PASSWORD 'choose-a-strong-password';
   CREATE DATABASE mathllm OWNER mathllm;
   ```

2. Add the connection settings to `.env`:

   ```dotenv
   DB_ENGINE=postgresql
   DB_NAME=mathllm
   DB_USER=mathllm
   DB_PASSWORD=choose-a-strong-password
   DB_HOST=localhost
   DB_PORT=5432
   ```

3. Apply migrations. Django creates the auth, session, admin, and app tables in
   the selected database:

   ```powershell
   .\dev.ps1 migrate
   ```

4. Restart the server. The `psycopg` binary driver is installed as a project
   dependency.

Changing `DB_ENGINE` does not copy an existing SQLite database. Accounts and
history are not migrated automatically. For a small deployment, back up
`db.sqlite3` and `media/`, start with PostgreSQL, run migrations, then recreate
accounts and re-save history. To transfer existing records, use Django's
`dumpdata`/`loaddata` as a starting point, making sure content types and
permissions are present on both sides, then verify logins and history. Test the
transfer before relying on it.

SQLite is suitable for local development and low-traffic use. PostgreSQL is a
better fit for concurrent use. This documentation does not cover production
deployment or operations.

## Application limits

| Variable | Default | Purpose |
| --- | --- | --- |
| `GENERATOR_MAX_PROBLEMS` | `10` | Maximum problems in one generator request and export. |
| `GENERATOR_MAX_CONCEPTS` | `20` | Maximum concepts selected in one generator request. |
| `MAX_SOLVER_PROBLEM_CHARS` | `4000` | Maximum length of a typed solver problem. |
| `MAX_SOLVER_TECHNIQUES` | `5` | Maximum selected solving techniques. |
| `HISTORY_RETENTION_DAYS` | `30` | Entries older than this are deleted by `purge_old_history`; deletion is not automatic. |
| `HISTORY_PAGE_SIZE` | `25` | Number of history entries per page. |

The solver also enforces a minimum typed-problem length and rejects links and
HTML. Image uploads have their own limits, documented with the Solver in
[features](features.md).

Effective history save limits are implemented in the save path and history
service rather than only in settings:

- Solver saves cap content and reasoning at 1,500,000 characters each per
  request.
- History records cap the serialized JSON payload and checkpoint at 20,000,000
  bytes each.
- `MAX_HISTORY_PAYLOAD_CHARS` (default `2000000`) and
  `MAX_CHECKPOINT_CHARS` (default `1500000`) are defined in settings but are
  not currently read by the save path. Treat them as reserved values unless
  the code changes to use them.

Other input controls that are not environment settings include the 15 MB image
upload limit, the solver's 10-character minimum, the 500-character guidance
limit with four queued messages, and the per-process cap on active model runs.
See [features](features.md) and [architecture](architecture.md) for context.

## Debug and logging

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_DEBUG` | `True` | Sets Django `DEBUG`. The colored development console logs are emitted only when this is true. |
| `DJANGO_LOG_LEVEL` | `INFO` | Log level for Django, server, app, utility, and management loggers. |
| `DJANGO_SECRET_KEY` | insecure development default | Signs sessions and other security-sensitive tokens. Set a long random value. |
| `DJANGO_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated allowed request hosts. |
| `DJANGO_LANGUAGE_CODE` | `en-us` | Django language code. |
| `DJANGO_TIME_ZONE` | `UTC` | Django time zone. |

Logs include timestamps, severity, and logger names, with severity-based colors
in the console. They record workflow stages and sizes/counts, not uploaded
image contents or problem text. When `DJANGO_DEBUG` is false, the development
console handler is disabled, so console output may be silent even if the log
level allows it. Set `DJANGO_DEBUG=False` outside local development; this
documentation does not cover production hardening.

## Where settings live

- `mathllm/settings.py` builds the database and Ollama configuration.
- `.env.example` lists every key with short comments.
- `docs/getting-started.md` shows the minimum setup.
- `docs/ollama.md` covers model roles, context/output limits, and timeouts.
