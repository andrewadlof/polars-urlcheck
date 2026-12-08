# Define project root
root := justfile_directory()

# Point pyo3 at the project venv's interpreter.
#
# The crate targets abi3-py310, so pyo3-build-config refuses to build against an
# older interpreter, and a bare `cargo` picks up whatever `python3` is on
# PATH, which can be older still. This lives here rather than in
# .cargo/config.toml on purpose: a repo-level cargo config would also apply
# inside the release workflow's cross-compilation containers, where `.venv`
# does not exist and cargo would fail with "failed to run the Python
# interpreter". CI sets PYO3_PYTHON itself, or lets maturin manage it.
export PYO3_PYTHON := justfile_directory() / ".venv/bin/python"

# List available recipes
default:
    @just --list

# ----------------------------------------------------------------------------
# dev: tests and quality checks
# ----------------------------------------------------------------------------

# Build the extension into the venv in-place (debug), so tests see it
[group('dev')]
dev:
    uv run maturin develop --uv

# Run the Rust unit tests and the Python suite
[group('dev')]
test *args: dev
    cargo test --lib
    uv run pytest {{args}}

# Run the test suite with coverage (branch + term-missing report)
[group('dev')]
test_cov *args: dev
    uv run pytest --cov=polars_urlcheck --cov-report=term-missing --cov-branch {{args}}

# Throughput: this plugin vs. one blocking request per row
[group('dev')]
bench: dev
    uv run pytest tests/test_bench.py -s -m bench

# ----------------------------------------------------------------------------
# docs: the MkDocs site
#
# The `docs` dependency group is not in `default-groups`, so these recipes ask
# for it explicitly rather than making every `uv sync` pay for the toolchain.
#
# mkdocstrings imports the package to read its docstrings, so the compiled
# extension has to be present. `uv sync` builds it, but after a Rust change
# run `just dev` first or the reference documents the previous build.
# ----------------------------------------------------------------------------

# Serve the docs with live reload at http://127.0.0.1:8000
[group('docs')]
docs-serve *args:
    DISABLE_MKDOCS_2_WARNING=true uv run --group docs mkdocs serve {{args}}

# Build the site into site/, failing on broken links or unresolved references
[group('docs')]
docs:
    DISABLE_MKDOCS_2_WARNING=true uv run --group docs mkdocs build --strict

# Lint with ruff and auto-fix what it safely can
[group('dev')]
lint *args:
    uv run ruff check --fix {{args}}

# Format the codebase with ruff
[group('dev')]
format *args:
    uv run ruff format {{args}}

# Lint (no fixes) + format check + tests, the full pre-commit gate
[group('dev')]
check: dev
    cargo fmt --check
    cargo clippy --all-targets -- -D warnings
    cargo test --lib
    uv run ruff check
    uv run ruff format --check
    uv run pytest

# Run all pre-commit hooks via prek (ruff, ty, pydoclint, cargo, mdformat, taplo)
[group('dev')]
precommit *args:
    uv run prek run --all-files --show-diff-on-failure {{args}}

# ----------------------------------------------------------------------------
# release: build & publish to PyPI
#
# Releases are normally cut by CI: push a v<version> tag and
# .github/workflows/release.yml builds and publishes via PyPI Trusted
# Publishing. The recipes below are the manual equivalent.
#
# NOTE: published versions are immutable. Run `just bump` before publishing.
# ----------------------------------------------------------------------------

# Print the current package version (from pyproject.toml)
[group('release')]
version:
    uv version --short

# Bump the version everywhere it is recorded: `just bump patch` | minor | major
#
# Three files have to agree, and nothing checks them at build time: maturin
# stamps the wheel from pyproject.toml, the crate reports Cargo.toml, and
# Cargo.lock carries its own entry for this package. `uv version` only knows
# about the first, so 0.1.1 was cut with Cargo.toml still reading 0.1.0 and
# needed fixing by hand. `just version-check` is the guard. This keeps them
# in step in the first place.
#
# Bump the version: `just bump patch` | minor | major
[group('release')]
bump level="patch":
    #!/usr/bin/env bash
    set -euo pipefail
    uv version --bump {{level}}
    version="$(uv version --short)"
    # Only the [package] table: dependency tables carry versions of their own,
    # so a blanket substitution would rewrite the wrong lines.
    awk -v v="$version" '
        /^\[/ { in_package = ($0 == "[package]") }
        in_package && /^version = / { print "version = \"" v "\""; next }
        { print }
    ' Cargo.toml > Cargo.toml.bump && mv Cargo.toml.bump Cargo.toml
    # Refresh this package's own entry in Cargo.lock. --offline because a
    # version bump is a local edit and should not need the network. The crate
    # name is read rather than hardcoded because it has changed once already.
    package="$(awk '/^\[/ { in_package = ($0 == "[package]") }
                    in_package && /^name = / { gsub(/"/, "", $3); print $3; exit }' Cargo.toml)"
    cargo update --offline --package "$package" >/dev/null
    just version-check

# Fail unless pyproject.toml, Cargo.toml, and Cargo.lock all report the same
# version. Cheap enough to run before tagging, and the only thing standing
# between a mismatch and an immutable upload.
#
# Check pyproject.toml, Cargo.toml, and Cargo.lock all agree
[group('release')]
version-check:
    #!/usr/bin/env bash
    set -euo pipefail
    pyproject="$(uv version --short)"
    package="$(awk '/^\[/ { in_package = ($0 == "[package]") }
                    in_package && /^name = / { gsub(/"/, "", $3); print $3; exit }' Cargo.toml)"
    cargo_toml="$(awk '/^\[/ { in_package = ($0 == "[package]") }
                       in_package && /^version = / { gsub(/"/, "", $3); print $3; exit }' Cargo.toml)"
    cargo_lock="$(awk -v pkg="$package" '$0 == "name = \"" pkg "\"" { found = 1; next }
                       found && /^version = / { gsub(/"/, "", $3); print $3; exit }' Cargo.lock)"
    printf 'pyproject.toml  %s\nCargo.toml      %s\nCargo.lock      %s\n' \
        "$pyproject" "$cargo_toml" "$cargo_lock"
    if [ "$pyproject" != "$cargo_toml" ] || [ "$pyproject" != "$cargo_lock" ]; then
        echo "error: versions disagree, fix before tagging." >&2
        exit 1
    fi
    echo "versions agree: $pyproject"

# Remove build artifacts
[group('release')]
clean:
    rm -rf {{root}}/dist

# --zig links against an old glibc so the wheel runs on manylinux2014 hosts
# without needing a container. Drop it for a host-native build. Note `uv run`,
# not the bare binary: maturin finds zig via `python -m ziglang`, which only
# resolves with the project venv on PATH.
#
# Build the release wheel + sdist into dist/
[group('release')]
build: clean
    uv run maturin build --release --out {{root}}/dist --zig --compatibility manylinux2014
    uv run maturin sdist --out {{root}}/dist

# Prefer the tag-triggered CI release. This is the manual fallback, and needs
# UV_PUBLISH_TOKEN set to a PyPI API token.
#
# Build and publish to PyPI
[group('release')]
publish: build
    uv publish

# Guard: refuse to tag a release from anywhere but `main`
[private]
_require-main:
    #!/usr/bin/env bash
    set -euo pipefail
    branch="$(git rev-parse --abbrev-ref HEAD)"
    if [ "$branch" != "main" ]; then
        echo "error: release tags are cut from 'main', but you are on '$branch'." >&2
        exit 1
    fi

# Tag the current version and push it, which triggers the release workflow
[group('release')]
tag: _require-main version-check
    #!/usr/bin/env bash
    set -euo pipefail
    version="$(uv version --short)"
    echo "Tagging v$version"
    git tag "v$version"
    git push origin "v$version"
