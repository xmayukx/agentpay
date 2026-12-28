.PHONY: up down demo demo-reset test test-live lint
up: ; docker compose up --build
demo: ; ./demo/start.sh
demo-reset: ; ./demo/start.sh reset
down: ; docker compose down
test: ; uv run pytest -q
test-live: ; ./tests/live/run.sh
lint: ; uv run ruff check . && uv run ruff format --check .
