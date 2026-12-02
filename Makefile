# Makefile for ProjectHub

.PHONY: test

# Run tests using the local virtual environment and setting the project root in PYTHONPATH
test:
	PYTHONPATH=. .venv/bin/pytest tests/test_main.py

# Default target
all: test