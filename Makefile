.PHONY: bootstrap check lock

TEST_ARGS ?=
bootstrap:
	uv sync --locked

check:
	uv sync --locked
	.venv/bin/ruff check src tests
	.venv/bin/ruff format --check src tests
	.venv/bin/mypy src/wodup_mcp src/wodup_login
	.venv/bin/mcp-kit-lint --package-dir src/wodup_mcp --network-module site.py --network-module cli.py --forbid-import wodup_login --forbid-import patchright --allow-import-file cli.py --login-dir src/wodup_login
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o /tmp/wodup-requirements-runtime.lock
	diff -u requirements-runtime.lock /tmp/wodup-requirements-runtime.lock && rm -f /tmp/wodup-requirements-runtime.lock
	uv export --frozen --no-dev --extra login --no-emit-project --no-header --quiet -o /tmp/wodup-requirements-login.lock
	diff -u requirements-login.lock /tmp/wodup-requirements-login.lock && rm -f /tmp/wodup-requirements-login.lock
	.venv/bin/python -m pytest $(TEST_ARGS)

lock:
	uv lock
	uv export --frozen --no-dev --no-emit-project --no-header --quiet -o requirements-runtime.lock
	uv export --frozen --no-dev --extra login --no-emit-project --no-header --quiet -o requirements-login.lock
