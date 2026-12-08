# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-08

### Added

- `check`, which requests each URL in a column and reports whether it resolves, its status, where it redirects, which
  DNS server answered, and what went wrong.
- `resolves`, `status`, `redirected` and `final_url`, for one field of that at a time.
- `is_valid`, which checks syntax without sending requests.
- `check_url`, for a single URL outside a DataFrame.
- `public_only` and `dns_servers`, for checking URLs as the public sees them rather than through a home or company DNS.
- The `.url` expression namespace.
