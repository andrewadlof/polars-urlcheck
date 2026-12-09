# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-08

### Added

- `retry_as_browser`, which asks sites that block or ignore the plugin a second time, imitating Chrome. Off by default.
- A `used_browser` field in the `check` struct, which says whether the result came from that second request.

### Changed

- `resolves` is null instead of false when `error` is `timeout`. Some working sites never answer automated requests, so
  a timeout does not show that a link is dead.
- Building from source needs Rust 1.98, CMake, libclang and a C++17 compiler. The published wheels need none of these.

## [0.1.0] - 2026-12-08

### Added

- `check`, which requests each URL in a column and reports whether it resolves, its status, where it redirects, which
  DNS server answered, and what went wrong.
- `resolves`, `status`, `redirected` and `final_url`, for one field of that at a time.
- `is_valid`, which checks syntax without sending requests.
- `check_url`, for a single URL outside a DataFrame.
- `public_only` and `dns_servers`, for checking URLs as the public sees them rather than through a home or company DNS.
- The `.url` expression namespace.
