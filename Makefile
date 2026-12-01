.PHONY: up down logs eval test samples reset-ads

# Start everything: Postgres + pgvector, Phoenix, API (serves the UI) and the worker.
up: .env
	docker compose up --build -d
	@echo "App:    http://localhost:8000"
	@echo "Traces: http://localhost:6006"

.env:
	cp .env.example .env
	@echo "Created .env. Add your GOOGLE_API_KEY to it, then run make up again." && exit 1

down:
	docker compose down

logs:
	docker compose logs -f api worker

# Run the 10-question evaluation against the running app (uploads the samples if needed).
eval:
	docker compose exec api python -m eval.run_eval --pause 5

# Unit and integration tests (fake LLM, real Postgres from docker compose).
test:
	docker compose up -d db
	cd backend && uv run --group dev pytest -q

samples:
	cd backend && uv run python ../samples/make_samples.py

reset-ads:
	docker compose exec api python -m app.ads.seed --reset
