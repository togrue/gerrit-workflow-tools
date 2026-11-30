#! /bin/bash
set -euo pipefail

uv run ruff format .
uv run ruff check --fix .

uv run mypy src
uv run mypy tests
uv run vulture
# Again without the tests: code only tests keep alive (see tests/vulture_src_whitelist.py).
uv run vulture src scripts tests/vulture_src_whitelist.py
