.DEFAULT_GOAL := help

.PHONY: help setup install dev test lint benchmark docker-build docker-up docker-down clean

help: ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'

setup: ## First-time setup: create venv and install deps
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -r requirements.txt
	cp -n .env.example .env || true
	@echo "\n✅ Setup complete. Edit .env with your API keys, then run: make dev"

install: ## Install dependencies into active venv
	pip install -r requirements.txt

dev: ## Run development server with hot-reload
	uvicorn backend.main:app --host 0.0.0.0 --port 8000 --reload --log-level debug

start: ## Run production server
	uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1

test: ## Run test suite
	pytest tests/ -v --tb=short

test-cov: ## Run tests with coverage report
	pytest tests/ -v --tb=short --cov=backend --cov-report=term-missing

lint: ## Run linter (ruff)
	ruff check backend/ tests/ benchmarks/

benchmark: ## Run latency benchmark suite
	python -m benchmarks.benchmark_suite

benchmark-report: ## Run benchmarks and save results
	python -m benchmarks.benchmark_suite --output benchmarks/results/latest.json

client: ## Run CLI test client
	python scripts/test_client.py

docker-build: ## Build Docker image
	docker build -t voice-ai-pipeline:latest .

docker-up: ## Start with Docker Compose
	docker compose up --build

docker-down: ## Stop Docker Compose
	docker compose down

clean: ## Clean up pycache, test artifacts
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete
	rm -rf .pytest_cache .coverage htmlcov/
