# Deel Signal

An SDR's morning, automated: which accounts to call today, who to call there, and what to say.

**The problem.** Prospecting for global-hiring software is mostly research. You have to work out
which companies are hiring in countries where they have no entity, who owns HR and payroll
there, and what changed recently enough to make a call worth it. That takes an hour per
account, and most of it is spent on accounts that were never a fit.

**What it does**

- **Finds the accounts worth calling.** It reads each company's own website, job boards and
  news, then scores fit and timing out of 100, with a reason for every point. Hot accounts rise
  to the top; ones locked into a contract go to nurture with a follow-up date.
- **Finds the right people, honestly.** Contacts come from licensed data providers or the
  company's own team page. Every email and phone number shows where it came from, and a field
  with no licensed source stays empty.
- **Writes the first touch.** It drafts a "why now" brief, talk tracks and a 3-touch sequence
  that cite the signals they use and the Deel facts they quote. Nothing is ever sent: you edit
  and copy.

![Pipeline overview](docs/screenshots/home.png)

**Live demo:** not deployed yet. It runs on your own machine in about a minute, with no API
keys: see the quick start below.

> A demo project built for an interview. It is not a Deel product and uses no Deel brand
> assets. Every Deel claim it makes comes from [config/deel_facts.yaml](config/deel_facts.yaml),
> with the deel.com page it was checked against.

## Quick start

You need [uv](https://docs.astral.sh/uv/) and GNU make. On Windows: `winget install astral-sh.uv`
and `winget install ezwinports.make`.

```sh
make setup   # Python 3.13 + dependencies into .venv
make demo    # load the fictional dataset
make run     # http://localhost:8501
```

Without make: `uv sync`, then `uv run python -m deel_signal.seed`, then
`uv run streamlit run deel_signal/app/streamlit_app.py`.

To use real data, copy `.env.example` to `.env` and add what you have. Each key turns on one
part:

| Key | Turns on |
|---|---|
| `ANTHROPIC_API_KEY` | Claude writes the briefs, talk tracks and sequences (otherwise template drafts built from the same signals), and the ICP tab finds real companies with Claude's web search |
| `ANTHROPIC_ADVISOR_MODEL` | Default `claude-opus-5-5`: the web search can ask Opus once for a search plan ([advisor tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/advisor-tool)). Empty turns it off |
| `ONLY_HQ_COUNTRY` | Default `US`: only companies headquartered there are prospected; their hiring abroad still counts. Empty for every country |
| `APOLLO_API_KEY`, `HUNTER_API_KEY`, `PDL_API_KEY` | Licensed contact data for real domains, in the waterfall order set on the Data providers page |
| `CRAWLER_CONTACT_EMAIL` | Crawling real company websites (it goes in the User-Agent so site owners can reach you) |

Without a contact provider, a real company's contacts are the leaders it names on its own team
or about page: name and title, with the page as the source. Email and phone stay empty.

## What's in it

| Page | What it does |
|---|---|
| Pipeline | Red Hot accounts, a heat map, follow-ups due today, a US map, the top 10 to call, and look-alikes of your top 5 |
| Account discovery | Paste domains, or search by ICP (Claude web search with a key: each hit with why it fits and an evidence link); runs the collectors and shows each stage as it goes |
| Account detail | Score ring with every reason, the product route, a competitor battlecard, a "why now" brief, talk tracks per persona, the AE handoff, research notes, the touch log, and a signal timeline linking each signal to its source |
| Contacts | The buying committee with a badge for every field's source, retrieval date and confidence; CSV / HubSpot / Salesforce export |
| Call mode | One person at a time in call-window order; log each call with one key, and the cadence schedules itself |
| Sequences | Email, call opener, voicemail and LinkedIn note per contact. Copy only: the app never sends anything |
| Exports | The account list as CSV and a one-page PDF brief per account |
| Analytics | Activity against daily goals, and which signals, personas, routes and steps book meetings |
| Scoring settings | Weight sliders with live re-ranking |
| Data providers | Demo-mode toggle, Apollo key test, restore or delete the sample data, API key status, waterfall order and spend |
| Compliance | Region rules, suppression list, data subject requests, retention, audit log, crawler rules |

| | |
|---|---|
| ![Account detail](docs/screenshots/account.png) | ![Contacts](docs/screenshots/contacts.png) |
| ![Sequences](docs/screenshots/sequences.png) | ![Compliance](docs/screenshots/compliance.png) |
| ![Call mode](docs/screenshots/call_mode.png) | ![Analytics](docs/screenshots/analytics.png) |

## Architecture

```mermaid
flowchart LR
    subgraph Public sources
        W[Company website<br/>robots.txt, 1 req / 2 s]
        ATS[Greenhouse · Lever · Ashby<br/>job boards]
        N[News RSS]
    end
    subgraph Licensed providers
        P[Apollo · Hunter · PDL<br/>mock in demo mode]
    end
    W & ATS & N --> C[Collectors] --> S[(Signals)]
    S --> SC[Scoring<br/>ICP 0-50 + decayed intent 0-50]
    P --> WF[Waterfall enrichment<br/>stops when each field is confident] --> V[Email + phone checks] --> CT[(Contacts<br/>provenance on every field)]
    SUP{{Suppression list}} -. blocks .-> WF
    SUP -. blocks .-> EX
    S & CT --> AI[Claude drafts<br/>every claim cites a signal_id]
    SC & CT & AI --> UI[Streamlit app]
    UI --> EX[CSV / HubSpot / Salesforce export]
    H[HTTP layer<br/>refuses linkedin.com] --- C & P
    DB[(SQLite + audit log)] --- S & CT & AI
    M[Daily job<br/>retention sweep + re-score] --> DB
```

| Folder | Holds |
|---|---|
| `deel_signal/core` | Pydantic models, SQLite (JSON documents behind a few indexed columns), scoring, compliance, the HTTP client |
| `deel_signal/collectors` | Website crawler, ATS job boards, news, tech stack |
| `deel_signal/providers` | Apollo, Hunter, PDL adapters and the mock provider |
| `deel_signal/enrichment` | Waterfall, persona matching, email and phone checks |
| `deel_signal/ai` | Briefs, talk tracks, sequences, look-alikes; versioned Jinja prompts in `ai/prompts` |
| `deel_signal/exports` | CSV exports (BOM, formula guard), the HubSpot / Salesforce field mappings, the PDF brief |
| `deel_signal/app` | The Streamlit pages |
| `config/` | Scoring weights and provider waterfall defaults (the app saves your changes to `var/`) |

### Scoring

`total = ICP fit (0-50) + intent (0-50)`. ICP fit comes from company size (50-2,000
employees), hiring in 3 or more countries, remote-first language and a target industry. Each signal is worth its weight on the day it was
seen and fades by `exp(-days / decay)`; the strongest signal of each type counts toward intent.
Every point shows up as a reason on the Account detail page. Weights live in
`config/scoring.yaml` and change live from Scoring settings.

### AI drafting

Claude (`claude-sonnet-5-5` by default) returns structured JSON validated with Pydantic. Before
a draft is shown, the app checks that every claim cites a `signal_id` that was in the input and
that every number appears in the input data. If either check fails, it retries once with the
problems listed, then falls back to a template draft. Drafts are cached by a hash of the
prompt, so re-opening a page costs nothing; tokens and cost are shown under each draft.
Refusals and API errors fall back to the template with a note. Without a key, every draft is a
template built from the same signals, and it passes the same checks.

ICP search with a key runs Claude's web search (up to 8 searches, LinkedIn blocked, located in
the market) with an Opus advisor, and returns companies through a strict tool schema that has
no field for people. Its list is treated as a lead: only a company's own domain in the market
survives, and discovery then checks the HQ on the company's own site. A search costs roughly
$0.10–0.50 (tokens, advisor tokens at Opus rates, and $0.01 per search), shown on the page and
written to the audit log.

## Compliance by design

These rules are enforced in code, not left to the rep:

- **No LinkedIn scraping.** The HTTP layer refuses any request to `linkedin.com` (and
  `lnkd.in`, `licdn.com`, `linkedin.cn`), and the web search blocks them too. LinkedIn URLs
  come only from licensed providers or the company's own website, and each one is labelled with
  its source.
- **No personal data from scraping.** Phones come only from licensed providers, labelled
  direct dial / office / mobile as the provider labels them. A field with no compliant source
  stays empty and shows "Not available from licensed sources".
- **Polite crawler.** It respects robots.txt (a 401 or 403 on robots.txt counts as a bot wall),
  waits 2 seconds between requests to each domain, never logs in, never solves CAPTCHAs, and
  names a contact email in its User-Agent.
- **Suppression list** (email, domain or person). Suppressed people are never looked up, stored,
  drafted for or exported. It imports and exports as CSV.
- **Region rules.** Each contact is tagged GDPR / UK GDPR / CCPA / CASL / LGPD by country. EU and
  UK contacts get a legitimate-interest record naming the providers the data came from. Drafted
  emails carry the opt-out line their region needs.
- **Retention.** Contact data older than 90 days is deleted by a daily job (`make maintenance`
  runs it on demand; the app also runs it once a day).
- **Data subject requests.** Find a person, export everything held on them as JSON (GDPR Art.
  15), or erase them (Art. 17), which also adds them to the suppression list.
- **Audit log.** Every fetch, enrichment, AI draft, export and deletion is logged. Entries hold
  counts, not personal data.
- **Nothing is sent automatically.** Sequences are drafts to copy into your own tools.
- **Demo data is fictional.** Domains use the reserved `.example` TLD, phones use number ranges
  set aside for fiction, and a "DEMO MODE: fictional data" banner shows whenever that data is
  loaded. Fonts are self-hosted, so viewers' browsers make no third-party requests.

## Development

```sh
make test         # pytest: unit tests, provider mocks, Streamlit AppTest for every page
make lint         # ruff, plus mypy --strict on core/ and ai/
make seed-json    # regenerate the demo dataset (deterministic)
uv run python scripts/screenshots.py http://127.0.0.1:8501 docs/screenshots
```

The Apollo, Hunter and PDL adapters are built from their public API docs and tested against
mocks of those documented responses; they have not been run against the live APIs.

Walking someone through it in 10 minutes: [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md). Module map: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Next: [docs/ROADMAP.md](docs/ROADMAP.md).

Deploying (a public demo link on Streamlit Community Cloud, or Docker): [docs/DEPLOY.md](docs/DEPLOY.md).
Design rules: [docs/DESIGN.md](docs/DESIGN.md). What changed in v2: [docs/CHANGELOG.md](docs/CHANGELOG.md).

## How I'd scale this

- **Postgres instead of SQLite.** Keep the JSON documents (JSONB) for flexibility and promote
  the fields we filter on (country, persona, score, signal type) to real columns with indexes.
- **A job queue (Celery or Arq on Redis)** for discovery and enrichment, so a 500-domain list runs
  in the background with retries, per-provider concurrency limits and a circuit breaker on
  providers that keep failing.
- **Scheduled re-scoring and re-collection.** Intent decays daily, so re-score nightly and
  re-crawl job boards weekly; diff job snapshots to measure hiring velocity.
- **CRM sync** to HubSpot or Salesforce through their APIs instead of CSV: push accounts and
  contacts with their scores, pull back owner and stage so the pipeline skips accounts already
  being worked, and sync the suppression list both ways.
- **Multi-user.** SSO, per-rep territories and an audit log tied to the user.
- **AI at volume.** Batch API for overnight briefs at half price, and an eval set of graded
  drafts to tune prompts and effort level before changing models.
