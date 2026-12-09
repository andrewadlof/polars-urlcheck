# polars-urlcheck

[![License: MIT OR Apache-2.0](https://img.shields.io/badge/license-MIT%20OR%20Apache--2.0-blue.svg)](#license)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

<!--intro-start-->

Check whether the URLs in a [Polars](https://pola.rs) column resolve, and where they redirect, as a native Rust
expression plugin. Requests run concurrently, rows with the same URL share one check, and a dead link is a row in your
results rather than an exception.

```python
import polars as pl
import polars_urlcheck as uc

df = pl.DataFrame({
    "url": [
        "http://github.com",
        "https://github.com/no/such/page",
        "nothing.invalid",
        "N/A",
        None,
    ]
})

df.with_columns(uc.check("url").alias("check")).unnest("check")
```

```text
┌─────────────────────────────────┬───────┬──────────┬────────┬────────────┬────────────────┬─────────────────────────────────┬────────────┬──────────────┬─────────────┐
│ url                             ┆ valid ┆ resolves ┆ status ┆ redirected ┆ redirect_count ┆ final_url                       ┆ dns_server ┆ used_browser ┆ error       │
╞═════════════════════════════════╪═══════╪══════════╪════════╪════════════╪════════════════╪═════════════════════════════════╪════════════╪══════════════╪═════════════╡
│ http://github.com               ┆ true  ┆ true     ┆ 200    ┆ true       ┆ 1              ┆ https://github.com/             ┆ system     ┆ false        ┆ null        │
│ https://github.com/no/such/page ┆ true  ┆ false    ┆ 404    ┆ false      ┆ 0              ┆ https://github.com/no/such/page ┆ system     ┆ false        ┆ http_error  │
│ nothing.invalid                 ┆ true  ┆ false    ┆ null   ┆ false      ┆ 0              ┆ https://nothing.invalid/        ┆ system     ┆ false        ┆ dns         │
│ N/A                             ┆ false ┆ false    ┆ null   ┆ null       ┆ null           ┆ null                            ┆ null       ┆ null         ┆ invalid_url │
│ null                            ┆ null  ┆ null     ┆ null   ┆ null       ┆ null           ┆ null                            ┆ null       ┆ null         ┆ null        │
└─────────────────────────────────┴───────┴──────────┴────────┴────────────┴────────────────┴─────────────────────────────────┴────────────┴──────────────┴─────────────┘
```

<!--intro-end-->

## Install

<!--install-start-->

```bash
uv add polars-urlcheck
```

Requires Python 3.10+ and Polars 1.37.1+.

<!--install-end-->

## Usage

<!--expressions-start-->

### Expressions

| Expression                  | Returns                                              | Sends requests |
| --------------------------- | ---------------------------------------------------- | -------------- |
| `uc.check("url")`           | Struct of everything below                           | yes            |
| `uc.resolves("url")`        | Boolean                                              | yes            |
| `uc.status("url")`          | UInt32, the last HTTP status                         | yes            |
| `uc.redirected("url")`      | Boolean                                              | yes            |
| `uc.final_url("url")`       | String                                               | yes            |
| `uc.is_valid("url")`        | Boolean, whether the text is an `http(s)` URL at all | no             |
| `uc.check_url("https://…")` | `dict`, for a single URL outside a DataFrame         | yes            |

All but the last are also available as `pl.col("url").url.check()` and so on.

`check` and `is_valid` name their output after the input column, as Polars expressions usually do, so `.alias()` them in
`with_columns` unless you mean to replace it. The single-field expressions are named after the field.

<!--expressions-end-->

<!--results-start-->

### What the fields mean

- **`valid`**: the value is an `http` or `https` URL. Bare hostnames such as `example.com` count, and are requested over
  `https`. Change that with `default_scheme`.
- **`resolves`**: after following redirects, the server answered with a status below 400. Null if the check could not
  tell.
- **`status`**: the last HTTP status. Null if the last request got no response.
- **`redirected`**: `final_url` is a different URL from the one requested. `http` to `https` counts.
- **`redirect_count`**: how many redirects there were.
- **`final_url`**: the last URL in the chain, even when that is the one that failed. It is normalized
  (`https://Example.com` becomes `https://example.com/`), so test `redirected` rather than comparing it to your input.
- **`dns_server`**: the DNS server that answered for the host in `final_url`, such as `https://1.1.1.1/dns-query` or
  `1.1.1.1:53`. It is `system` when your machine's own DNS settings were used. Null if no server answered, or if no
  lookup was made because the host is an IP address or a proxy handled it.
- **`used_browser`**: the result came from asking again as a browser. Only with `retry_as_browser`.
- **`error`**: null exactly when `resolves` is true.

| `error`                  | Meaning                                                                                 |
| ------------------------ | --------------------------------------------------------------------------------------- |
| `invalid_url`            | Not an `http(s)` URL, so nothing was requested                                          |
| `dns`                    | The hostname could not be looked up                                                     |
| `dns_server_unreachable` | The servers in `dns_servers` did not answer                                             |
| `private_address`        | Not reachable by the public. Only with `public_only`                                    |
| `connect`                | The host refused or dropped the connection                                              |
| `tls`                    | The certificate or handshake was bad                                                    |
| `timeout`                | No answer in time                                                                       |
| `protocol`               | The connection broke, or the answer was not HTTP                                        |
| `blocked`                | The server refused to say: 401, 403, 429, 451 or 999                                    |
| `http_error`             | Any other final status of 400 or above                                                  |
| `bad_redirect`           | A redirect with no target, or to something that is not `http(s)`                        |
| `too_many_redirects`     | More than `max_redirects`                                                               |
| `too_many_open_files`    | *This* machine ran out of sockets. Lower `max_concurrent_requests` or raise `ulimit -n` |

A null input gives null in every field.

### True, false and unknown

`resolves` is null when the check could not tell. Some sites refuse anything that is not a browser, so a 401, 403, 429,
451 or 999 is reported as `blocked` rather than as a dead link. Others never answer, so a `timeout` is unknown too.

```python
checked.filter(~pl.col("resolves"))  # dead links
checked.filter(pl.col("error").is_in(["blocked", "timeout"]))  # unknown
```

`retry_as_browser` asks those sites a second time, imitating Chrome:

```python
uc.check("url", retry_as_browser=True)
```

It settles some of them, not all. It is off by default because it hides that the request is automated, which some sites
forbid in their terms. Check that you are allowed to use it.

<!--results-end-->

<!--public-start-->

### Checking what the public sees

By default, hostnames are looked up the way the rest of your machine does it. On a home or company network that can
include names nobody else can reach. `public_only` checks from the public's point of view:

```python
uc.check("url", public_only=True)
```

It asks Cloudflare and Google for addresses instead of your own DNS, and reports `private_address` for anything that
leads to an address such as `192.168.1.10`, including by redirect. Requests still leave from your network, so a site
that is public but treats your address specially can look different to others.

To choose the DNS servers yourself, with or without `public_only`:

```python
uc.check("url", dns_servers=["https://9.9.9.9/dns-query"])  # DNS over HTTPS
uc.check(
    "url", dns_servers=["10.0.0.53"]
)  # ordinary DNS, for a server on your own network
```

Later servers in the list are asked only when earlier ones do not answer, and the `dns_server` column says which one
did.

Use the `https://` form for public servers. Many routers and company networks intercept ordinary DNS and answer it
themselves, whichever server it was addressed to. In that case `dns_server` names the server that was asked, not the
impostor. `public_only` uses HTTPS for that reason. If the servers cannot be reached, `error` is
`dns_server_unreachable` and `resolves` is null.

Either option ignores the system's DNS settings, `/etc/hosts` and proxies. The DNS servers see every hostname you check.

<!--public-end-->

<!--options-start-->

### Options

Every expression that sends requests takes these keywords:

| Keyword                   | Default                       |                                                                                |
| ------------------------- | ----------------------------- | ------------------------------------------------------------------------------ |
| `method`                  | `"auto"`                      | `"head"`, `"get"`, or HEAD with a fallback to GET. Bodies are never downloaded |
| `default_scheme`          | `"https"`                     | For values without a scheme. `None` makes them invalid                         |
| `timeout`                 | `10.0`                        | Seconds per request. A redirect chain is several requests                      |
| `connect_timeout`         | `5.0`                         | Seconds of that for DNS, TCP and TLS                                           |
| `max_redirects`           | `10`                          | `0` reports the first redirect without following it                            |
| `max_concurrent_requests` | `64`                          | Requests in flight at once                                                     |
| `max_requests_per_host`   | `4`                           | Requests in flight at once to any one host                                     |
| `user_agent`              | `"polars-urlcheck/<version>"` |                                                                                |
| `dns_servers`             | `None`                        | DNS servers to ask instead of the system's                                     |
| `public_only`             | `False`                       | Check what the public would see                                                |
| `retry_as_browser`        | `False`                       | When blocked or ignored, ask again while imitating Chrome                      |

`HTTP_PROXY`, `HTTPS_PROXY` and `NO_PROXY` are respected unless `dns_servers` or `public_only` is set. Certificates are
checked against the operating system's trust store, or against Mozilla's list when imitating a browser.

<!--options-end-->

<!--caveats-start-->

### Things to watch for

**Collect before you reuse.** Nothing is cached. A lazy query that mentions `check` is re-sent every time it is
collected, so collect once and work from the result:

```python
checked = df.with_columns(uc.check("url").alias("check")).unnest("check")

# Failures are sometimes transient. Try only those again, more patiently.
retry = checked.filter(pl.col("error").is_in(["timeout", "connect", "dns"]))
retry.select(uc.check("url", timeout=30, connect_timeout=15).alias("check"))
```

**Work through large columns in batches.** A query cannot be interrupted while requests are running, and its results
exist only once it finishes. For more than a few thousand URLs, loop over `df.iter_slices()` and save as you go.

**Search domains are ignored** for names containing a dot, so that a wildcard record on your own network cannot make
dead domains look alive. Spell internal names out in full. `/etc/hosts` is respected.

**Be careful with URLs you do not trust.** They are requested from your machine, redirects included, and can point at
`localhost` or at addresses only your network can reach. Set `public_only=True` to refuse those.

<!--caveats-end-->

## Documentation

The full documentation is at <https://andrewadlof.github.io/polars-urlcheck/>.

- [Getting started](https://andrewadlof.github.io/polars-urlcheck/getting-started/)
- [Recipes](https://andrewadlof.github.io/polars-urlcheck/recipes/): repairing moved links, retrying failures, saving
  progress
- [Troubleshooting](https://andrewadlof.github.io/polars-urlcheck/troubleshooting/)
- [Performance](https://andrewadlof.github.io/polars-urlcheck/performance/)
- [Architecture](https://andrewadlof.github.io/polars-urlcheck/architecture/overview/), with diagrams of how a column of
  URLs becomes a column of answers
- [API reference](https://andrewadlof.github.io/polars-urlcheck/reference/)

## License

Dual licensed under [MIT](https://github.com/andrewadlof/polars-urlcheck/blob/main/LICENSE-MIT) or
[Apache-2.0](https://github.com/andrewadlof/polars-urlcheck/blob/main/LICENSE-APACHE), at your option.
