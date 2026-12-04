ifeq ($(OS),Windows_NT)
PY := $(CURDIR)/.venv/Scripts/python.exe
else
PY := $(CURDIR)/.venv/bin/python
endif
# Is file ka kaam: Common project commands ko shortcuts mein convert karna.
#  here -v means → Detailed test output show karo.
.PHONY: setup up down test lint migrate db-test bot

setup:
	"$(PY)" -m pip install -r api/requirements-dev.txt
up:
	docker compose up -d --build
down:
	docker compose down
test:
	cd api && "$(PY)" -m pytest
	cd voice && "$(PY)" -m pytest
lint:
	"$(PY)" -m ruff check api voice
	"$(PY)" -m ruff format --check api voice
migrate:
	cd api && "$(PY)" -m alembic upgrade head
db-test: export RUN_DB_TESTS = 1
db-test:
	cd api && "$(PY)" -m pytest tests -v
bot:
	cd voice && uv run --no-project --python 3.12 --with-requirements requirements-agent.txt bot.py
format:
	"$(PY)" -m ruff format api voice
# Demo salon ka data database mein daalta hai (do baar chalao toh bhi safe hai).
seed:
	docker compose exec -T postgres psql -U salon -d salonvoice < infra/seed.sql
