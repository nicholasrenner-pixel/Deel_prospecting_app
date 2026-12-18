# Deploying Deel Signal

## Streamlit Community Cloud (a free public link for the interview)

1. Push the branch to GitHub (already done: `v2`).
2. Go to https://share.streamlit.io, sign in with GitHub, click **Create app**.
3. Repository `nicholasrenner-pixel/Deel_prospecting_app`, branch `v2` (or `master` after the
   merge), main file `deel_signal/app/streamlit_app.py`.
4. **Advanced settings**: Python **3.13**. Under **Secrets** paste only:

   ```toml
   PUBLIC_DEMO = "true"
   DEMO_MODE = "true"
   ```

   Streamlit Cloud passes secrets to the app as environment variables.
5. Deploy. The first visit loads the fictional dataset; it reloads once a day, so whatever
   visitors change is gone by tomorrow. Visitors never see error details or stack traces.

**Do not put API keys in a public app's secrets.** Anyone with the link could spend your
Anthropic and Apollo credits and pull real contact data. The public demo needs no keys: briefs
fall back to templates, and the sample accounts use the mock providers. Run live prospecting
on your own machine, with keys in `.env`.

The Cloud filesystem is not persistent: the SQLite file is rebuilt on every restart, which is
fine for fictional data and the reason real data never goes there.

Dependencies come from `requirements.txt`, exported from `uv.lock`. After `uv add`, run
`uv export --no-dev --no-hashes -o requirements.txt`.

## Docker (your own server)

```sh
docker build -t deel-signal .
docker run -p 8501:8501 --env-file .env -v deel_var:/app/var deel-signal
```

The database lives on the `deel_var` volume. Back it up with
`sqlite3 var/deel_signal.db ".backup copy.db"`, not a file copy (the database runs in WAL mode).

## CI

`.github/workflows/ci.yml` runs ruff, mypy and the tests on every push, with no secrets.

## Logs

structlog writes JSON lines to stdout: Streamlit Cloud's "Manage app" log view, or
`docker logs`. Keys never appear in them (they are `SecretStr` in the settings).
