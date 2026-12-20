.PHONY: install test lint format demo serve clean

install:
	pip install -e ".[dev]"

test:
	pytest --cov=tradeflow --cov-report=term-missing

lint:
	ruff check src tests
	ruff format --check src tests

format:
	ruff check --fix src tests
	ruff format src tests

demo:
	tradeflow demo

serve:
	tradeflow serve --seed

clean:
	rm -rf .pytest_cache .ruff_cache .coverage htmlcov *.db build dist src/*.egg-info
