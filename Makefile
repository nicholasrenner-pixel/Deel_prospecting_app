# Each recipe is one `uv run` line so it works from cmd.exe (Windows make) and sh alike.
APP := deel_signal/app/streamlit_app.py

.PHONY: setup demo run test lint seed-json maintenance

setup:  ## install Python 3.13 + all dependencies into .venv
	uv sync

demo:  ## reset the DB and load the fictional demo dataset
	uv run python -m deel_signal.seed

run:  ## start the app at http://localhost:8501
	uv run streamlit run $(APP)

test:
	uv run pytest -q -n 6  # more workers time out the AppTest page runs on a busy machine

lint:  ## ruff everywhere, mypy --strict on core/ and ai/
	uv run ruff check . && uv run mypy deel_signal/core deel_signal/ai

seed-json:  ## regenerate deel_signal/data/demo_seed.json from scripts/build_demo_seed.py
	uv run python scripts/build_demo_seed.py

maintenance:  ## daily retention sweep + re-score (schedule with cron / Task Scheduler)
	uv run python -m deel_signal.maintenance
