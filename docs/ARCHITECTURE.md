# Architecture

The README has the data-flow diagram. This is the module map and the rules that hold it
together.

## Layers

| Layer | Where | Rule |
|---|---|---|
| Pages | `deel_signal/app/app_pages/*.py` | Display and input only. They call `core`, `ai`, `exports`; no SQL and no HTTP. |
| Shell | `deel_signal/app/streamlit_app.py`, `ui.py`, `design.py` | Navigation, the demo banner, Ctrl+K search, design tokens and components. |
| Domain | `deel_signal/core` | Pure functions where possible: scoring, routing, cadence, metrics. State goes through `db.py` and `workflow.py`. |
| AI | `deel_signal/ai` | Claude drafts with Pydantic output. A validator rejects any claim whose `signal_id` isn't in the input, and any number that isn't in the facts. Templates when there's no key. |
| Collectors | `deel_signal/collectors` | Public sources only, through `core/http.py`. |
| Providers | `deel_signal/providers` | Licensed contact data (Apollo, Hunter, PDL, and a mock for `.example` domains). |
| Exports | `deel_signal/exports` | CSV with a BOM and a formula guard, CRM field maps, the PDF brief. |

## Rules enforced in code

- **No LinkedIn fetching**: `core/http.py` refuses the host before the request and on every
  redirect.
- **Politeness**: robots.txt and one request per 2 seconds per domain, in the HTTP client.
- **Nothing is sent**: there is no email, call or message API in the codebase. Logging a call
  records what the rep did.
- **Provenance**: every contact field is a `FieldValue` with a source, date and confidence.
  No licensed source means an empty field, shown as "Not available from licensed sources".
- **Suppression**: checked before every export; Hunter opt-outs (HTTP 451) are added to it.
- **Audit log**: fetches, enrichments, exports and deletions. URLs are logged without their
  query strings.

## State

SQLite in WAL mode (`var/deel_signal.db`). Each entity row has a few indexed columns and the
full Pydantic model as JSON, so a new field needs no migration. Tables: companies, contacts,
account states (status, notes, handoff), status history, touches, tasks, jobs, snapshots,
sequences, AI output cache, HTTP cache, suppression, audit.

`AccountState` (what the rep decides) is kept apart from `Company` (what discovery rebuilds
from public data), so a rerun never wipes the rep's work.

## Workflow

`core/workflow.py` is the only writer of account state. Every change goes through `_commit`:
save, sync the renewal task, close the cadence when the account stops being worked, audit,
re-score. `log_touch` numbers the step, schedules the cadence on a first touch and moves
New to Contacted to Working. "Meeting booked" needs a complete AE handoff.

## Config

| File | Holds |
|---|---|
| `config/scoring.yaml` | ICP and intent weights, decay, thresholds (sliders save an override in `var/`) |
| `config/sdr.yaml` | Cadence days and channels, call windows, activity goals |
| `config/deel_facts.yaml` | Deel's claims with sources: the only numbers drafts may use |
| `config/battlecards.yaml` | Competitor cards with sourced claims |
| `config/providers.yaml` | The enrichment waterfall |
| `.env` | Keys and settings; gitignored |

## Tests

`make test`: unit tests, property tests on scoring (hypothesis), provider mocks (respx), and a
Streamlit AppTest for every page. `make lint`: ruff, and mypy --strict on `core` and `ai`.
