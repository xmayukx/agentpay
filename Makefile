up: ; docker compose up --build
down: ; docker compose down
test: ; uv run pytest -q
lint: ; uv run ruff check . && uv run ruff format --check .
