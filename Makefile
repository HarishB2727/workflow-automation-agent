.PHONY: install dev up down api test lint eval migrate clean

install:
	python -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -e .

dev:
	.venv/bin/pip install -r requirements-dev.txt && .venv/bin/pip install -e .

up:
	docker compose up --build

down:
	docker compose down -v

api:
	.venv/bin/uvicorn wfa.api.main:app --reload --app-dir src

migrate:
	.venv/bin/alembic upgrade head

test:
	.venv/bin/pytest -q

eval:
	.venv/bin/python eval/run_eval.py

lint:
	.venv/bin/ruff check src eval tests

clean:
	rm -rf .pytest_cache .ruff_cache **/__pycache__ *.db
