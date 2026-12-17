# v2 audit: Deel Signal

Written 2026-12-17, before any v2 code. The v2 prompt was written for a different app
(Prospecting Engine: React + FastAPI). It is being applied to **Deel Signal**, this Streamlit app.
This file records what that changes.

## Baseline

- `make test`: 166 passed. `make lint`: ruff clean, `mypy --strict` clean on `core/` and `ai/`.
- `mypy --strict` on the whole package: 29 errors in 9 files, mostly in the Streamlit pages.
- Stack: Python 3.13, Streamlit 1.68, SQLite storing JSON documents (SQLModel), Pydantic v2, httpx,
  tenacity, structlog, Plotly. No JavaScript build.
- Already there:
  - A score of 0-100 with a reason for every point.
  - Licensed provider adapters (Apollo, Hunter, PDL) with a waterfall and field provenance.
  - Suppression list, region rules, data subject requests and retention.
  - Claude briefs, talk tracks and sequences, each grounded on cited signals.
  - CSV, HubSpot and Salesforce exports.
  - Demo mode with fictional `.example` data.
- Missing for an SDR's daily work: account status, call logging, cadence due dates, activity
  metrics, battlecards, AE handoff and PDF reports.

## What works and what's broken

Works: every page loads without errors. Live discovery works on real US domains (a robots-aware
crawl, ATS boards and news), and the Claude web search finds US companies. Template drafts work
with no key.

Broken or weak, fixed in v2:

1. **Personal data in the audit log.** Every request is logged with its full URL. Apollo's
   match and Hunter's email finder carry a person's name in the query string, and Hunter's
   verifier carries the email address, so these end up in the log. The "delete this person" tool
   doesn't clean the log. Fixed in Phase 5.
2. **No CSV formula-injection guard.** A cell starting with `=`, `+`, `-` or `@` is written
   as-is. Fixed in Phase 4.
3. **No circuit breaker** on provider calls. A dead provider is retried on every contact.
   Fixed in Phase 5.
4. **Hunter's 451 is treated as a generic error.** 451 means the person asked Hunter not to
   process their data, so they should go on the suppression list. Fixed in Phase 5.
5. **`make demo` wipes the whole database,** real companies included. v2 adds "Delete sample data"
   and "Restore sample data" buttons that touch only fictional `.example` companies.

## Facts the prompt gets wrong

I checked these on deel.com on 2026-12-17. `config/deel_facts.yaml` holds the quotes and URLs.

| Prompt says | Deel's own site says | Used |
|---|---|---|
| EOR in 150+ countries | EOR page: "Full legal employment in 130+ countries globally". Home page: "Hire, pay, and manage teams in 150+ countries" | EOR 130+, platform 150+ |
| 130+ owned entities | EOR page: "We own entities and payroll engine in 130+ countries". No entity count anywhere | "Owned entities in 130+ countries" |
| "Deel Shield" | deel.com/shield is titled "Contractor of Record"; the word "Shield" isn't on it | Contractor of Record |
| Immigration | Home page: "Deel Mobility: Visas handled in-house, end to end." | Deel Mobility |
| $50k+ entity setup | No such figure on deel.com. Blog estimates range from $3.5k (Mexico) to $128k (UK) | Not used |

## How each phase maps onto a Streamlit app

### Phase 1: credibility

| Item | Today | v2 plan |
|---|---|---|
| 1. Deel facts file | The system prompt hardcodes product descriptions and bans numbers | `config/deel_facts.yaml` with `source_url` and `last_verified`; prompts, template drafts, routing and battlecards read from it; a test fails on any fact without a source |
| 2. README | Already free of "zero hallucinations", "production-grade" and design rules | Rewrite the top for a sales reader; design rules go in `docs/DESIGN.md` (Phase 2) |
| 3. Score 0-100 | Already 0-100: ICP fit (max 50) + intent (max 50) | Make the formula explicit (`clamp(round(raw / max * 100))`), add HOT/WARM/COLD at 75/45, and add a migration that re-scores stored accounts |
| 4. NURTURE, red flags | No red flags, no temperatures | Red flags: `hiring_freeze` (-10; from news, or set by the rep), `domestic_only` and `legacy_lock_in` (set by the rep). Lock-in means NURTURE and needs a renewal date, which creates a follow-up task 120 days before. DISQUALIFIED only for domestic-only with no positive signal, or a manual DQ with a reason code |
| 5. Primary + secondary product | The brief picks one product | Deterministic routing: "Lead with EOR, expand with Contractor of Record", with the signals behind each |
| 6. Property tests | Example-based tests only | `hypothesis`: score stays in [0, 100], a positive signal never lowers it, a red flag never raises it, plus the edge cases |

### Phase 2: visual overhaul (Streamlit equivalents)

| Prompt asks for | In this app |
|---|---|
| `tokens.ts` + Tailwind | `deel_signal/app/design.py` tokens, `.streamlit/config.toml` theme, one CSS file |
| Dark mode toggle, saved per user | Streamlit's built-in System / Light / Dark switch (saved in the browser), with both themes defined |
| Inter + JetBrains Mono, self-hosted | Self-hosted woff2 files (OFL), replacing Geist |
| Radix component library + Storybook | Streamlit is the component library. A small `ui.py` (badges, KPI tiles, empty states, cards, loaders) and a **Styleguide** page that shows every component and state |
| Framer Motion | CSS transitions and keyframes; all disabled under `prefers-reduced-motion` |
| cmdk palette (Ctrl+K) | A sidebar Search button with the `Ctrl+K` shortcut, opening a dialog that jumps to any account, contact, page or action |
| Call-mode keys `1`-`5`, `N`, `J`/`K`, `?` | `st.button(shortcut=...)`. Streamlit doesn't allow punctuation shortcuts, so the cheatsheet key is `H`, not `?` |
| Loaders (radar, globe, score ring, typewriter, skeleton, waterfall) | All six, as SVG and CSS under 15 KB each. The globe is a CSS dot globe rather than `cobe`/WebGL. The typewriter uses `st.write_stream`. `?slow=1` adds latency for demos |
| HOT shimmer, Red Hot strip, ember burst, heat map | Shimmer on HTML cards (a table row inside `st.dataframe` can't animate, so the temperature cell is colored instead). Red Hot strip on Pipeline. CSS ember burst plus a toast. Treemap heat map that opens accounts on click |
| JS bundle < 300 KB, Lighthouse 90+ | Doesn't apply: Streamlit ships its own frontend bundle, which I can't shrink. Phase 7 measures and reports Lighthouse honestly |
| TypeScript strict | No TypeScript. `mypy --strict` is extended from `core/` + `ai/` to the whole package |

### Phase 3: SDR features

| Item | Plan |
|---|---|
| 1. Battlecards | `config/battlecards.yaml`: Remote, Oyster, Papaya Global, G-P, Multiplier, Rippling, Wise/PayPal, Gusto, "we'll set up our own entity". Competitor claims carry their own sources; Papaya's and Multiplier's sites blocked the fetch, so those carry `TODO: verify`. A detected competitor surfaces its card in call mode and on the account |
| 2. Signals that book meetings | Analytics page: meeting and reply rate by signal, persona, product route and cadence step, with n shown and bars greyed when n < 5, plus one data-driven sentence per chart |
| 3. Activity metrics | Dials/day, connect rate, conversations, meetings, meetings per 100 dials, reply rate by step, touches to meeting; daily and weekly goals with progress bars |
| 4. Call windows | Time zone per contact (US state, else country). Live local time, green 8-10am and 4-5:30pm, amber in business hours, red outside. A call queue sorted by window, then score |
| 5. Auto cadence | Logging step 1 sets due dates for steps 2-5 (days 3, 5, 8, 12, configurable), skipping weekends and the prospect's public holidays (`holidays`). Overdue is red; "Follow-ups due today" fills itself |
| 6. Seed | 20 fictional US accounts across every status and temperature, 2-4 contacts each, research notes, 6 weeks of backdated touches and status history. Your local database keeps the 5 examples you asked to keep; Restore and Delete sample data buttons only touch `.example` companies |
| 7. "Deel Signal import" | This *is* Deel Signal, so it becomes an import from your other app, Prospecting Engine (its accounts and contacts tables, or a CSV/JSON export), plus any CSV with column mapping, preview, dedupe by domain and a summary. In `deel_signal/importers/` with tests |
| 8. AE handoff | Pain, impact, current vendor/process, timeline, decision process, stakeholders, next-step date; a completeness meter; "Meeting booked" is blocked until the required fields are filled |

### Phase 4: exports

An Exports page with filters: date range, status (default: contacted, meaning at least one logged
touch), temperature, product route and owner.
- **CSV:** UTF-8 with BOM, a formula-injection guard, and one row per contact or per account.
- **PDF:** built with ReportLab: cover and KPIs, vector charts, an account table with a heat bar,
  and an optional appendix with a brief for each HOT account. Tested with `pypdf`.
- **Preview:** `st.pdf` instead of `react-pdf`.
- **Logging and checks:** every export goes to an `ExportLog` table (no personal data), and
  exports check the suppression list first.

### Phase 5: Apollo + Hunter

The adapters already exist. Today's official docs confirm the endpoints and the auth headers
(`x-api-key`, `X-API-KEY`). v2 adds:
- **Keys in the app:** entered on the Data providers page and encrypted with Fernet using
  `APP_SECRET_KEY`. The page shows only the last 4 characters; `.env` keys keep working.
- **Connection test:** shows plan and credits, from Apollo `usage_stats` and Hunter `/v2/account`.
- **Monthly budgets:** a credit budget per provider, enforced by the waterfall.
- **Reliability:** a circuit breaker after 5 consecutive failures, `Retry-After` honored, and
  per-provider rate limits taken from the docs.
- **Cache:** a 7-day response cache.
- **Tests:** respx tests for 401, 402, 403, 429, timeouts and malformed JSON.
- **Smoke test:** `make smoke DOMAIN=...`, skipped when keys are missing.
- **Public demo:** keys disabled.

### Phase 6: deployment

The prompt says Streamlit Community Cloud can't run the app. That was true of Prospecting Engine;
it isn't true of this app.
- **Host:** Community Cloud, with `DEMO_MODE` on and no provider or Anthropic keys.
- **Database:** an ephemeral SQLite file, reseeded on boot and daily. That gives the nightly
  reset without Postgres, Alembic, Vercel or Render.
- **Docker:** a `Dockerfile` for self-hosting.
- **Rate limits:** live crawls are rate-limited per session on the public demo.
- **Production settings:** error details hidden, upload size capped, inputs validated.
- **CI:** GitHub Actions runs ruff, mypy, pytest, a browser test and the Docker build.
- **Observability:** JSON logs with session IDs, and Sentry only if `SENTRY_DSN` is set.
- **What needs you:** I can't create the deployment, because it needs your Streamlit login. The
  steps go in `docs/DEPLOY.md`.

### Phase 7: proof

- **End-to-end tests:** Playwright drives the installed Edge or Chrome, so there's no browser
  download.
- **Accessibility:** axe checks, plus a test that every token pair meets WCAG AA contrast.
- **GIFs:** recorded with Playwright and Pillow.
- **Docs:** `DEMO_SCRIPT.md`, `ARCHITECTURE.md` (Mermaid), `ROADMAP.md` and `CHANGELOG.md`.

## Calls I made (tell me if you disagree)

1. v2 goes into Deel Signal, not Prospecting Engine. Prospecting Engine is untouched.
2. Deel's own wording replaces the prompt's numbers (see the table above).
3. No Postgres or Alembic. The only host-side need is a demo that resets, and a seeded SQLite file
   does that. Real use stays local.
4. The `?` cheatsheet key is `H`, because Streamlit doesn't support punctuation shortcuts.
5. The seed file has 20 accounts for the demo. Your local database keeps your 5 examples plus your
   real companies.
6. "Owner" is a field on each account, defaulting to `REP_NAME` from `.env`. It's a one-rep app,
   but the export filter has something to filter on.
