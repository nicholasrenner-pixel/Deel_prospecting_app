# Roadmap

What comes after the interview. Each item was left out on purpose; `docs/CHANGELOG.md` (the
**Call:** lines) and the `shortcut:` comments in the code say why. Nothing here is promised or
dated.

## Next: getting accounts in

- **Importers.** Read accounts from the Prospecting Engine database and from a generic CSV.
  Today Account discovery takes a pasted list of domains, which covers one rep.

## Live data, checked against real accounts

- **Live provider checks.** Run Apollo, Hunter and PDL against a few real domains with real
  keys, and compare what comes back with what the adapters expect. The tests mock every call.
- **Real contract prices.** Credit costs are list-price estimates. Set them from your contracts.
- **Apollo phones.** Phone reveal needs a public webhook or polling, so Apollo gives no phones
  here yet. PDL and Hunter do.
- **Closed roles.** A company that closes every role keeps its old role counts until a provider
  or a snapshot diff says otherwise. Clear them when a crawl finds no open roles.
- **News with Claude.** News is classified by keywords. Claude can replace that classifier.
- **Place names.** "Georgia" and "Jersey" always mean the US state and New Jersey. Add context
  rules if a customer hires in Tbilisi or St Helier.

## When there is more than one rep

- **Postgres.** SQLite is enough for one rep on one machine. Several reps need a shared database,
  with the nested JSON fields split into real tables so they can be filtered in SQL.
- **The rep's time zone.** "Today" in the metrics and task due dates is a UTC day. Use each rep's
  zone once reps span zones.
- **Encrypted key store.** Keys live in `.env` on the rep's machine. A hosted, multi-user app
  needs keys encrypted per user, with the encryption key kept somewhere else.
- **Live prospecting on the hosted app.** The public demo has no API keys, so nobody with the
  link can spend credits. A hosted app for real reps needs sign-in first.

## Running it in production

- **Error tracking.** Add Sentry (or similar) once there are real users. It needs an account and
  sends error data to a third party, so the demo uses JSON logs instead.
- **Upload size cap.** Set `server.maxUploadSize` in `.streamlit/config.toml`. It is Streamlit's
  default today.
- **CI.** Build the Docker image and run the browser tests in GitHub Actions, as well as ruff,
  mypy and pytest.

## Testing and polish

- **End-to-end tests.** Drive the main flows with Playwright in a real browser: discovery, call
  mode, AE handoff and exports.
- **PDF preview.** Show the PDF brief inside the app. Streamlit's viewer needs another component
  package, so it downloads today.
