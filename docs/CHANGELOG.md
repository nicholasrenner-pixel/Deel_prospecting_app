# Changelog

Calls I made without asking are marked **Call:**. Tell me if you'd decide differently.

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
