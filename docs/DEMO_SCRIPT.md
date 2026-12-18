# Demo script: 10 minutes

For the interview. Run it from a clean demo database: `make demo`, then `make run`.
`make demo` wipes the database, so on your own machine with real accounts, use **Restore
sample data** on Data providers instead. Every company and person in the demo is fictional.

## 1. The problem (30 seconds)

"An SDR at Deel spends the morning working out who to call and why. This app does that
research from public signals, scores every account in a way that explains itself, and turns it
into a call list, without scraping LinkedIn or sending anything on its own."

## 2. Pipeline (1 minute)

- **Red Hot**: the accounts to call first, each with its score, why now, and the product to lead
  with ("Lead with EOR, expand with Deel HR").
- **Follow-ups due today**, overdue in red: the cadence schedules itself.
- The US map and the heat map. Click a tile to open the account.
- Press **Ctrl+K** and type an account name.

## 3. One account: Quillstack (2 minutes)

- The **score ring** and every reason behind it, with points. Open a signal: it links to its
  source.
- **Routing**: why EOR leads (hiring in countries with no entity) and what to expand with.
- **Battlecard**: they use Oyster. One sourced claim, the questions to ask, and the reply to "we
  already have a vendor". Every competitor claim has a source link and the date it was checked.
- **AE handoff**: complete, which is the only way the status could reach "Meeting booked".
- **PDF brief** on Exports: the one page you'd send the AE.

## 4. Call mode (2 minutes)

- One person at a time, best call window first, with their local time.
- Phone numbers say where they came from, or "Not available from licensed sources".
- The opener is built from the account's own signals.
- Press **1** (no answer): logged, the next step is scheduled, and you're on the next person.
  Press **H** for the keys.

## 5. Analytics (1 minute)

- Dials, conversations and meetings against the daily goals.
- Meeting rate by signal, persona, product and step. Groups under 5 are grey and never
  compared, and each chart has one sentence built from its numbers. "I don't want a chart that
  tells a rep something five data points can't support."

## 6. Compliance (1.5 minutes)

- Every contact field has a source, a date and a confidence.
- The suppression list is checked before every export. Opt-outs from Hunter land on it
  automatically.
- Data subject requests: find, export and erase a person. Their call log is kept as counts.
- The audit log records every fetch by host and path, never names or emails.
- The crawler respects robots.txt, waits 2 seconds per domain, and refuses LinkedIn in code.

## 7. Close (1 minute)

"Built with Claude Code. Scores are deterministic and explained; Claude writes the
drafts, and a validator rejects any claim that isn't backed by a stored signal. Next I'd add
importers and multiple reps: it's in the roadmap."

## If something goes wrong

- A blank chart on first load: refresh the page.
- No key in `.env`: briefs and sequences use the templates, so the demo still works.
- `?slow=1` on any URL slows the loaders down so the room can see them.
