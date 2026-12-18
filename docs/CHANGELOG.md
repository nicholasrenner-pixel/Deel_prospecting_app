# Changelog

Calls I made without asking are marked **Call:**. Tell me if you'd decide differently.

## v2, Phase 7: polish and proof (2026-12-18)

- **README screenshots** retaken from a clean demo database, with Call mode and Analytics added.
- **`docs/DEMO_SCRIPT.md`**: a 10-minute walkthrough for the interview, in the order to click.
- **`docs/ARCHITECTURE.md`**: the module map, the rules enforced in code, state and config.
- **`docs/ROADMAP.md`**: what comes next, from the deferred items above.
- Analytics bars no longer clip their labels at 100%; one demo cadence no longer sits weeks
  overdue on Pipeline.
- **Call:** no Playwright suite or GIFs before the deadline. Every page already has an AppTest,
  and the call-mode keys were checked in a real browser.

## v2, Phase 6: deployment (2026-12-18)

- **Streamlit Community Cloud**, step by step in `docs/DEPLOY.md`. `PUBLIC_DEMO=true` reseeds
  the fictional data once a day and hides error details from visitors. `requirements.txt` is
  exported from `uv.lock`.
- **Call:** the public app gets no API keys. Anyone with the link could otherwise spend your
  credits and pull real contact data. Live prospecting stays on your machine.
- **Docker** alternative: non-root user, health check, the database on a volume.
- **CI**: GitHub Actions runs ruff, mypy and the tests on every push, with no secrets.
- **Call:** no Sentry. It needs an account and sends error data to a third party; structlog's
  JSON logs on stdout cover a demo.

## v2, Phase 5: providers and compliance (2026-12-18)

- **Apollo key test** on Data providers: Apollo's free auth check, no credits spent. Put the key
  in `.env` as `APOLLO_API_KEY`; it never goes in the repo.
- **Audit log fix (B1).** Fetches are logged by host and path only. Provider queries carry
  names and emails, and those no longer reach the log.
- **Hunter opt-outs.** When Hunter answers HTTP 451 (the person asked it to stop processing
  their data), the person or email goes on our suppression list, so no export includes them.
- Already in place from v1: the Apollo, Hunter and PDL adapters, the waterfall with cost per
  job, retries that respect Retry-After, the response cache, and the no-LinkedIn guard.
- **Call:** keys stay in `.env` (gitignored) instead of a Fernet-encrypted store. Encrypting
  them with a key kept beside them on the same disk adds steps without adding protection.

## v2, Phase 4: exports (2026-12-18)

- **Exports page.** The account list as CSV (score, temperature, status, lead product, why now)
  and a one-page **PDF brief** per account (ReportLab): score and route, why now, the people,
  the AE handoff, research notes and the last touches. Fields with no licensed source print
  "Not available from licensed sources". Fictional accounts carry the demo label.
- **Safer CSVs.** Every CSV (contacts, HubSpot, Salesforce, accounts) is UTF-8 with a BOM, so
  Excel shows accented names, and any cell starting with = + - or @ is made text, so a
  scraped value can't run as a spreadsheet formula.
- Every download is written to the audit log. Tests read the PDF back with pypdf.
- **Call:** no in-app PDF preview: Streamlit's viewer needs another component package.

## v2, Phase 3: SDR features (2026-12-17)

- **Battlecards** for Remote, Oyster, Papaya Global, G-P, Multiplier, Rippling, Wise/PayPal,
  Gusto and "we built our own entity", in `config/battlecards.yaml`. Every competitor claim is
  a quote with its source URL and the date I checked it. Papaya Global and Multiplier blocked
  automated reads, so their claims are marked TODO instead of guessed. Account detail shows the
  card for the competitor detected.
- **Call mode.** One person at a time, best call window first (their local time and window
  shown), then score. Keys 1-5 and N log the outcome and move on, J/K step, H lists the keys.
  Checked in a real browser: typing in the note box never fires a key.
- **Cadence that schedules itself.** Logging the first touch on a person creates steps 2-5
  (days 3, 5, 8, 12, in `config/sdr.yaml`), moved past weekends and the person's public
  holidays. Each later touch ticks off the next step; a meeting, a reply or a no ends it.
  Booked, nurture and disqualified accounts close their open steps.
- **Follow-ups due today** on Pipeline, overdue in red.
- **AE handoff gate.** "Meeting booked" needs pain, impact, current process, timeline,
  decision process and a next-step date. The form shows how complete it is. Research notes and
  a touch log sit beside it on Account detail.
- **Analytics page.** Dials and conversations today and meetings this week against goals,
  connect rate, meetings per 100 dials, touches to a meeting; meeting and reply rate by
  signal, persona, product route and cadence step. Every chart shows n, greys out groups
  under 5, never compares them, and has one sentence built from its numbers.
- **Seed.** 20 US accounts and 5 elsewhere, every status and temperature, 2-4 people each,
  six weeks of backdated touches, status history, notes and handoffs.
- **Sample-data buttons** on Data providers: restore or delete only the fictional accounts.
  Your real accounts are never touched.
- SQLite runs in WAL mode. Back the database up with `sqlite3 var/deel_signal.db ".backup
  copy.db"`, not a file copy.
- **Call:** I skipped the importers (Prospecting Engine database and a generic CSV). Account
  discovery already takes a pasted list of domains, and the deadline is tomorrow. Say so if
  you want them.
- **Call:** a "Nurture" status alone doesn't change the temperature; only a lock-in red flag
  makes an account NURTURE, as Phase 1 decided.

## v2, Phase 2: visual overhaul (2026-12-17)

- **Design system.** All tokens are in `deel_signal/app/design.py`. Light and dark themes have
  slate neutrals, one blue accent and a dark slate sidebar in both modes. Inter and JetBrains
  Mono are self-hosted. A test keeps `config.toml` equal to the tokens and checks WCAG AA
  contrast. The rules are in `docs/DESIGN.md`.
- **Dark mode.** Streamlit's own System / Light / Dark switch, remembered in the browser.
  - **Call:** I didn't build a second toggle. A custom one would mean a full rerun and a second
    place for the setting to live.
- **Hot accounts.**
  - A Red Hot strip of cards at the top of Pipeline. HOT cards get a slow light sweep.
  - A treemap heat map sized by score and colored by temperature. Click a tile to open the
    account; there's also a list below it for the keyboard. I tested the click in a real
    browser.
  - A toast and an ember burst when an account turns HOT.
  - Recent activity on Pipeline.
- **Ctrl+K search.** Jump to any account, contact or page.
- **Loaders.**
  - Radar and a stage waterfall during discovery, the globe during a web search, a skeleton
    while Claude writes, and a typewriter on the Styleguide.
  - Each has a screen-reader label. All motion stops under `prefers-reduced-motion`.
  - `?slow=1` slows them down for a demo.
- **Score ring** on Account detail and the cards, instead of the plotly gauge.
- **Styleguide page** with every component, state and token.
- Found on the way, and recorded in DESIGN.md: Streamlit's HTML sanitizer drops a whole style
  block if it contains a `<`, and strips SVG. A test guards the first.
- **Not done here, on purpose:**
  - The call-mode keys come with the Call mode page in Phase 3.
  - README screenshots are retaken in Phase 7 from a clean demo database. Your local one
    mixes in real companies.

## v2, Phase 1: credibility (2026-12-17)

- **Deel facts file.** `config/deel_facts.yaml` holds every Deel claim: product descriptions,
  pitches and figures, each with the deel.com page, the quoted text and the date it was
  checked. The system prompt, template drafts, routing and (in Phase 3) battlecards read from
  it. Drafts may quote those figures; any other number is rejected. A test fails on a fact
  without a source, or on a Deel figure hardcoded anywhere else.
  - **Call:** the figures follow deel.com, not the v2 prompt. EOR is in 130+ countries (150+ is
    the whole platform). Owned entities are "in 130+ countries", because Deel publishes no
    entity count. "Deel Shield" is now Contractor of Record. There is no "$50k+" figure.
- **README.** The top is rewritten for a sales reader. The old README had none of the phrases
  the prompt asked to remove, and no design rules to move. `docs/DESIGN.md` arrives with
  Phase 2.
- **Score 0-100.** It was already 0-100 by construction. It is now computed explicitly as
  `clamp(round_half_up(raw / 100 * 100), 0, 100)`, with the raw points kept. There are HOT 75+,
  WARM 45-74 and COLD temperatures, and thresholds are tunable on Scoring settings. A migration
  runner re-scores stored accounts once per database.
  - **Call:** half-up rounding, so 74.5 is HOT. Python's `round()` would make it 74.
- **Red flags, NURTURE, DISQUALIFIED.**
  - Each account has rep-owned state (status, red flags, renewal date, DQ reason) that
    discovery never overwrites, and every status change is recorded.
  - `domestic_only` costs -15. `hiring_freeze` costs -10: it is detected from layoff news,
    which fades, or set by the rep, which counts in full.
  - `legacy_lock_in` means NURTURE. It needs a renewal date and creates a follow-up 120 days
    before it.
  - DISQUALIFIED only for a manual DQ with a reason code, or domestic-only with no positive
    signal.
  - A hiring freeze turns the brief toward contractor conversion and hiring cost.
  - **Call:** layoff news never opens an email or a call.
- **Product routing.** Deterministic "Lead with X, expand with Y" from the same signals as the
  score, with the reasons, shown on Account detail. Briefs use the routed product, and Claude
  is checked against it.
- **Tests.** hypothesis property tests (score always in [0, 100], monotone in positive signals
  and red flags) plus edge cases. `make test` runs in parallel: 70 s instead of 200 s.
