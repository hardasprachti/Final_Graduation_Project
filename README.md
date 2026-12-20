# Groww support and feedback loop

A web app with two loops that feed each other:

- **Weekly loop:** Play Store reviews become a pulse of at most 250 words, plus a short explainer of the week's main fee confusion.
- **Response loop:** investor questions become cited reply drafts of at most three sentences, checked against scope and privacy rules.

Nothing is written to Google Docs or Gmail until someone approves that specific action. Emails are created as drafts and never sent.

Design: [docs/architecture.md](docs/architecture.md). Problem: [docs/problem_statement.md](docs/problem_statement.md).

## Before it can answer real questions

[config/sources.yaml](config/sources.yaml) is the list of pages the app may quote. It currently holds only the SEBI investor education page. Add the HDFC and Motilal Oswal scheme pages (more fund houses can be added the same way, optionally with a `fund_house:` name) and the AMC, AMFI, SEBI and KYC pages, check that each site's terms allow this use, then run:

```powershell
python scripts/fetch_check.py        # is the text we need on each page?
python -m backend.sources.refresh    # fetch, split and index
```

Until then, scheme and KYC questions answer "not covered".

## Run it locally

You need Python 3.13, Node 24 and Docker.

```powershell
docker compose up -d                 # Postgres with pgvector
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env          # then fill it in
alembic upgrade head
python -m backend.sources.refresh
cd frontend; npm ci; npm run build; cd ..
uvicorn backend.api.app:app --no-access-log
```

Open http://127.0.0.1:8000 and sign in with `APP_PASSWORD`. While changing the interface, run `npm run dev` in `frontend/` instead of building; it forwards API calls to port 8000.

`python scripts/seed_questions.py` puts 20 made-up investor questions in the queue.

## Settings

All of these go in `.env`, which is never committed.

| Name | What it is |
|---|---|
| `ANTHROPIC_API_KEY` | Claude API key. Locally you can instead sign in with `ant auth login` and leave it empty |
| `LLM_MODEL` | `claude-opus-5-5` (used when `LLM_PROVIDER` is `anthropic`) |
| `LLM_PROVIDER` | `anthropic` (default) or `gemini`. Picks which model answers; everything else is unchanged |
| `GEMINI_API_KEY` | Google AI Studio key, needed only when `LLM_PROVIDER=gemini`. Free-tier prompts may be used by Google to improve its products, so use a paid-tier key for anything beyond public data |
| `GEMINI_MODEL` | `gemini-3.6-flash` |
| `DATABASE_URL` | Must start `postgresql+psycopg://` |
| `APP_PASSWORD` | The shared sign-in password. Use a long one |
| `SESSION_SECRET` | A long random string that signs the session cookie |
| `CRON_TOKEN` | A long random string that lets the scheduled job start a run |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` | OAuth client of type "Desktop app", with the Google Docs and Gmail APIs enabled |
| `GOOGLE_REFRESH_TOKEN` | From the sign-in below |
| `GOOGLE_DOC_ID` | The document that pulses and explainers are appended to |
| `PULSE_RECIPIENT` | Who the Gmail draft is addressed to |
| `TRUST_PROXY` | `true` only behind a proxy that appends `x-forwarded-for`. The Docker image sets it |

Limits such as reply length and the repeated-question threshold are in [config/limits.yaml](config/limits.yaml).

## Google sign-in and renewal

With the client ID and secret in `.env`:

```powershell
python scripts/google_auth.py
```

A browser window asks for consent, and the terminal prints `GOOGLE_REFRESH_TOKEN=...`. Put it in `.env` (and in the host's settings if deployed).

While the OAuth consent screen is in "Testing" mode, Google expires this token after 7 days. Run the command again before a demo, or publish the consent screen.

## A week of use

1. **Runs:** upload the Play Console reviews CSV, then press "Run now". A failed run resumes from the failed step.
2. **Weekly pulse:** read it, open the reviews behind each theme, edit if needed, approve.
3. **Explainers:** approve the explainer. Matching questions are then answered from it.
4. **Approvals:** approve each write separately.
5. **Queue:** review each reply draft. Approving a reply does not send it.

## Tests and evaluations

```powershell
python -m pytest            # needs the database from docker compose; calls no model
ruff check .
lint-imports
cd frontend; npm test; npm run build
```

The evaluations assemble the whole system on their own database (`groww_eval`, which they drop and recreate) and call the real model, so each run costs money:

```powershell
python -m pytest evals -m live
```

They write `evals/results.md`, including 15 sampled claims to check by eye. While `config/sources.yaml` has no scheme page they use the made-up pages in `tests/fixtures`, and the report says so. A pass on those says nothing about the real pages.

## Deploy

The included [Render Blueprint](render.yaml) deploys the app as a free Docker web service. The database is hosted separately on Neon because the app requires pgvector.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/hardasprachti/Final_Graduation_Project)

1. Create a free Neon project and enable pgvector with `CREATE EXTENSION IF NOT EXISTS vector;`.
2. Copy the Neon connection string and change its prefix from `postgresql://` to `postgresql+psycopg://`.
3. Click the deploy button above and use the free plan. Enter the database URL, app password and Gemini API key when Render asks for them. Render generates the session and cron secrets. Add the Google settings later only if you need Docs or Gmail actions.
4. Wait for the first deploy. The container runs Alembic migrations at startup and the health check uses `/health`.
5. Fetch the sources once by running `python -m backend.sources.refresh` locally with `DATABASE_URL` set to the deployed database URL.
6. In the GitHub repository, add the secrets `APP_URL` and `CRON_TOKEN`. [The workflow](.github/workflows/weekly.yml) then starts a run every Monday at 09:00 IST.

Render's free web service sleeps after 15 minutes of inactivity and takes about one minute to wake. Free databases may also pause or expire according to the provider's limits.

To try the image locally:

```powershell
docker build -t groww-loop .
docker run --rm -p 8000:8000 --env-file .env -e TRUST_PROXY=false -e DATABASE_URL=postgresql+psycopg://groww:groww@host.docker.internal:5432/groww groww-loop
```

## Privacy and limits

- PAN, Aadhaar, account numbers, OTPs, phone numbers, emails and UPI IDs are removed before anything is stored, logged or sent to the model. The detection is pattern based: it cannot reliably catch personal names, or numbers written in unusual ways or unsupported languages.
- Unexplained 4 to 8 digit numbers are redacted by default, so a harmless figure is sometimes hidden.
- There is one shared password and no user accounts.
