.PHONY: up down demo demo-reset test lint
up: ; docker compose up --build
demo: ; ./demo/start.sh
demo-reset: ; ./demo/start.sh reset
down: ; docker compose down
test: ; uv run pytest -q
lint: ; uv run ruff check . && uv run ruff format --check .
