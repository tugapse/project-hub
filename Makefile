# Makefile for ProjectHub

.PHONY: test

# Run backend tests using the local virtual environment
test:
	PYTHONPATH=. .venv/bin/pytest tests/test_main.py
	PYTHONPATH=src .venv/bin/pytest src/server/tests

# Default target
all: test