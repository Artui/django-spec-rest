.PHONY: help init test examples lint lint-fix format format-check type-check deps-bump docs-serve docs-build release-bump release-publish release-publish-prepare release-publish-finalize release-check-branch

help:
	@echo "Available targets:"
	@echo "  init             Sync deps (all groups) and install pre-commit hooks"
	@echo "  test             Run pytest with coverage (100% required)"
	@echo "  examples         Run the example project's test suite (examples/invoices)"
	@echo "  lint             Run ruff check, ty check and the import layers"
	@echo "  lint-fix         Auto-fix lint issues with ruff"
	@echo "  format           Format with ruff"
	@echo "  format-check     Verify formatting"
	@echo "  type-check       Run ty over the package"
	@echo "  deps-bump        Upgrade pinned dependencies"
	@echo "  docs-serve       Live-reload docs at http://localhost:8000 (needs mkdocs.yml)"
	@echo "  docs-build       Build docs into ./site (strict — fails on broken links)"
	@echo "  release-bump     Bump version files + CHANGELOG. Usage: make release-bump VERSION=X.Y.Z"
	@echo "  release-publish  Run the full release flow locally (prepare + uv publish + finalize)"
	@echo "  release-publish-prepare   CI: extract version, no-op if already released, test, build dist"
	@echo "  release-publish-finalize  CI: tag, push tag, create GitHub Release with dist attached"
	@echo "  release-check-branch      Check a release PR's bump. Usage: RELEASE_BRANCH=release/X.Y.Z[-suffix] make release-check-branch"

init:
	uv sync --all-groups
	uv run pre-commit install

test:
	uv run pytest

examples:
	cd examples && uv run python manage.py test invoices

lint:
	uv run ruff check .
	uv run ty check django_spec_rest
	uv run lint-imports

lint-fix:
	uv run ruff check --fix .

format:
	uv run ruff format .

format-check:
	uv run ruff format --check --diff .

type-check:
	uv run ty check django_spec_rest

deps-bump:
	uvx uv-upx upgrade run --profile with_pinned

docs-serve:
	uv run --group docs mkdocs serve

docs-build:
	uv run --group docs mkdocs build --strict

release-bump:
	@if [ -z "$(VERSION)" ]; then \
		echo "Usage: make release-bump VERSION=X.Y.Z"; exit 1; \
	fi
	uvx bump-my-version bump --new-version "$(VERSION)" patch
	uv lock
	@echo ""
	@echo "Bumped to $(VERSION). Edit CHANGELOG.md to fill the new section,"
	@echo "review with 'git diff', then run 'make release-publish'."

# Version source for scripts/release-publish.sh. `path|awk-pattern` selecting
# a `… = "X.Y.Z"` line. `pyproject.toml` declares `dynamic = ["version"]` and
# hatchling reads the value from `version.py` at build time, so there is one
# source of truth.
RELEASE_PACKAGE_NAME := django-spec-rest
RELEASE_VERSION_FILES := django_spec_rest/version.py|^__version__[^=]*= *

# `release-publish-prepare` runs on every push to main, and no-ops unless the version was
# bumped past the most recent vX.Y.Z tag, or this is a re-run on the tagged commit.
release-publish:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh all

release-publish-prepare:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh prepare

release-publish-finalize:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh finalize

# The branch reaches the script through RELEASE_BRANCH in the environment, never
# spliced into this recipe: a ref name may hold quotes, `$` or backticks.
release-check-branch:
	@PACKAGE_NAME='$(RELEASE_PACKAGE_NAME)' \
	VERSION_FILES="$$(printf '$(RELEASE_VERSION_FILES)')" \
		bash scripts/release-publish.sh check-branch
