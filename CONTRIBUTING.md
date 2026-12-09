# Contributing to polars-urlcheck

By contributing you agree that your work is dual licensed under MIT and Apache-2.0, matching the project.

## Getting set up

You need [Rust](https://rustup.rs/) (the toolchain pinned in `rust-toolchain.toml` installs automatically),
[uv](https://docs.astral.sh/uv/), and [just](https://github.com/casey/just). `wreq` compiles BoringSSL, which also needs
CMake 3.22, Clang with libclang, a C++17 compiler, Git, and NASM on Windows. On Debian and Ubuntu that is
`apt install build-essential clang libclang-dev cmake git`.

```bash
uv sync          # creates .venv, installs dev tools, builds the extension
just dev         # rebuild the extension after Rust changes
just check       # fmt, clippy, cargo test, ruff, pytest
just precommit   # every pre-commit hook, including ty and pydoclint
just bench       # throughput against one request per row
just docs-serve  # the documentation site, with live reload
```

**Any time you touch Rust, re-run `just dev`**, or a bare `pytest` will silently exercise the previous build.

## Layout

| Path                     | What lives there                                                                 |
| ------------------------ | -------------------------------------------------------------------------------- |
| `src/target.rs`          | Deciding whether a cell is a URL. No network.                                    |
| `src/check.rs`           | Requests, redirects, limits, error classification                                |
| `src/dns.rs`             | The system resolver, chosen DNS servers, public addresses                        |
| `src/lib.rs`             | Polars kernels and the scalar Python function                                    |
| `python/polars_urlcheck` | Expression wrappers, option validation, the `.url` namespace                     |
| `tests/conftest.py`      | The local web server the suite runs against                                      |
| `tests/test_check.py`    | What one URL reports                                                             |
| `tests/test_browser.py`  | Asking again as a browser                                                        |
| `tests/test_dns.py`      | Choosing DNS servers and `public_only`                                           |
| `tests/test_expr.py`     | Polars-level behavior: nulls, dtypes, engines, request sharing, concurrency caps |
| `tests/test_bench.py`    | The benchmark behind the performance page                                        |
| `docs/`                  | The documentation site                                                           |

The [architecture page](https://andrewadlof.github.io/polars-urlcheck/architecture/overview/) explains how these fit
together. Read it before changing `src/check.rs` or `src/dns.rs`.

## Documentation

Sections that appear both in the README and on the site live in `README.md`, between markers such as
`<!--options-start-->`. The pages in `docs/` include them, so edit the README and the site follows. The API reference is
generated from docstrings. `just docs` fails on a broken link or a missing marker.

## Rules worth knowing

- **Tests do not use the internet.** Add a route to the server in `tests/conftest.py` instead.
- **`error` is null exactly when `resolves` is true.** A new failure mode needs a new `error` value, listed in the
  `check` docstring and the README.
- **Polars calls the plugin from several threads at once**, each with part of the column. Anything meant to hold for the
  whole column, such as a limit, belongs in the shared `Session` in `src/check.rs`.

## Pull requests and releases

Branch from `development` and target it. Add a bullet under `## [Unreleased]` in `CHANGELOG.md` for anything
user-visible. `main` is released state: a release is a promotion PR from `development`, followed by `just tag` on
`main`, which triggers the publishing workflow. Run `just bump` and date the changelog heading first. Running the
`Release` workflow by hand builds every wheel without publishing.
