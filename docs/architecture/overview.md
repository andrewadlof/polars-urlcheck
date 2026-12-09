# Architecture

This plugin turns a column of text into a column of answers: is this a URL, does it work, and where does it lead? This
page explains how, for anyone changing the code or wanting to know exactly what happens when a query runs.

Most Polars plugins are pure computation. This one talks to the network, which is slow, unreliable, and shared with
other people. Nearly every decision below follows from that.

## The whole picture

```mermaid
flowchart TD
    subgraph python["Python: polars_urlcheck"]
        expression["uc.check('url')<br/>pl.col('url').url.check()"]
        scalar["uc.check_url('...')"]
        options["Validate options"]
        expression --> options
        scalar --> options
    end

    polars["Polars engine<br/>may split the column across threads"]
    options -->|"register_plugin_function"| polars

    subgraph rust["Rust: one compiled library"]
        kernel["lib.rs<br/>Polars and Python entry points"]
        parse["target.rs<br/>Is each value a URL?"]
        dedupe["check.rs<br/>Remove duplicates, alternate hosts"]
        session["check.rs: Session<br/>Limits and checks in flight,<br/>shared by all threads"]
        follow["check.rs<br/>Send requests, follow redirects"]
        resolver["dns.rs<br/>Look up hosts"]
        outcome["check.rs: Outcome<br/>One result per distinct URL"]
        kernel --> parse --> dedupe --> session --> follow
        follow <-->|"host, addresses"| resolver
        follow --> outcome
    end

    polars --> kernel
    options -->|"one URL, no DataFrame"| kernel

    resolver <--> dns[("DNS servers")]
    follow <--> web[("Websites")]
    outcome --> result["Struct column, in the original row order<br/>valid, resolves, status, redirected,<br/>redirect_count, final_url, dns_server,<br/>used_browser, error"]
    parse -->|"not a URL, or null"| result
```

The expressions and `check_url` run the same Rust code, so they cannot disagree.

## Modules

| File                                   | Responsibility                                                          | Uses the network |
| -------------------------------------- | ----------------------------------------------------------------------- | ---------------- |
| `python/polars_urlcheck/_expr.py`      | Public functions, default options, validation                           | no               |
| `python/polars_urlcheck/_namespace.py` | The `.url` namespace, which calls `_expr.py`                            | no               |
| `src/lib.rs`                           | Converts between Polars columns, Python values and `Outcome`            | no               |
| `src/target.rs`                        | Decides whether text is a URL                                           | no               |
| `src/check.rs`                         | Scheduling, limits, requests, redirects and error classification        | yes              |
| `src/dns.rs`                           | The system resolver, chosen DNS servers, and which addresses are public | yes              |

Options are validated in Python so that mistakes raise where the expression is written, not later when the query runs.

## One URL, step by step

This is `http://example.com/old` with default options, where the page has moved and the new server rejects HEAD:

```mermaid
sequenceDiagram
    participant C as check.rs
    participant D as dns.rs
    participant O as example.com
    participant N as www.example.com

    C->>C: Wait for a free slot
    C->>D: example.com?
    D-->>C: addresses
    C->>O: HEAD /old
    O-->>C: 301, Location: https://www.example.com/new
    C->>C: Keep cookies, count one redirect, release the slot
    C->>C: Wait for a free slot
    C->>D: www.example.com?
    D-->>C: addresses
    C->>N: HEAD /new
    N-->>C: 405 Method Not Allowed
    C->>N: GET /new
    N-->>C: 200 OK (body not read)
    C->>C: resolves, redirected, final_url = https://www.example.com/new
```

Redirects are followed by the plugin and not by the HTTP library. This is what lets it report how many there were, name
the URL that failed partway along, refuse private addresses at each step, and apply the limits to each host in the
chain.

Cookies last for one chain only. Without them, a site that sets a cookie and redirects back to itself would look like an
endless loop. Nothing is carried from one URL to another.

## Asking again as a browser

With `retry_as_browser`, a URL that ends as `blocked` or `timeout` is followed a second time from the start:

```mermaid
flowchart TD
    first["Check as the plugin<br/>reqwest"] --> doubtful{"blocked or timeout,<br/>and not a 429?"}
    doubtful -->|no| keep["Report the first result"]
    doubtful -->|yes| second["Check as Chrome<br/>wreq"]
    second --> answered{"Working page<br/>or http_error?"}
    answered -->|no| keep
    answered -->|yes| replace["Report the second result<br/>used_browser is true"]
```

The plugin goes first because some sites answer it and refuse the imitation. Both clients share the code that follows
redirects, the limits, and the resolver, so `public_only` protects the second attempt exactly as it does the first.

The imitated version is `IMITATED_BROWSER` in `src/check.rs`. Sites grow suspicious of old browsers, so it needs
updating from time to time.

## Sharing work between threads

Polars treats the expression as elementwise: each output row depends only on its input row. That allows useful
optimizations. `.head(10)` after a check, for instance, sends requests for ten rows only. It also means Polars may cut
the column into pieces and call the plugin from several threads at once.

If each call managed its own limits, a limit of 4 on 16 threads would really be 64. So the calls share a `Session`:

```mermaid
flowchart TD
    subgraph calls["Plugin calls, one per piece of the column"]
        one["Rows 1 to 1000"]
        two["Rows 1001 to 2000"]
        three["Rows 2001 to 3000"]
    end
    subgraph session["Session, one per set of options"]
        flight["Checks in flight<br/>one per URL"]
        host["Limit per host<br/>max_requests_per_host"]
        total["Limit overall<br/>max_concurrent_requests"]
        client["HTTP clients<br/>with reusable connections"]
        flight --> host --> total --> client
    end
    one --> flight
    two --> flight
    three --> flight
    client --> web[("Websites")]
```

- **Finding the session.** Calls with equal options find each other through a global list. The list holds weak
  references, so a session disappears when the last call using it returns. That is why nothing is cached between
  queries.
- **Checks in flight.** If two pieces contain the same URL at the same time, the second waits for the first one's
  result. Within a single piece, duplicates are removed before anything is sent. If the first check has already finished
  and its call has moved on, the URL can be requested again.
- **Order of the limits.** A request waits for its host before it takes one of the overall slots. In the other order,
  requests queued behind one slow host could take every slot and leave the other hosts idle.
- **Alternating hosts.** Each call works through a window of URLs four times as large as `max_concurrent_requests`. The
  URLs are arranged to take one from each host in turn, so a sorted column does not fill the window with a single site.

Requests run on a small Tokio runtime owned by the plugin. The calling Polars thread blocks until its piece is finished,
which is why a query cannot be interrupted partway.

## Looking up hosts

```mermaid
flowchart TD
    host["Host from a URL"] --> chosen{"dns_servers or<br/>public_only set?"}
    chosen -->|no| dotted{"Contains a dot, and<br/>not in /etc/hosts?"}
    dotted -->|yes| absolute["System resolver,<br/>search domains off"]
    dotted -->|no| plain["System resolver"]
    chosen -->|yes| next["Ask the next server,<br/>starting with the last that worked"]
    next --> answered{"Answered?"}
    answered -->|"no, and more remain"| next
    answered -->|"no, and none remain"| unreachable["dns_server_unreachable"]
    answered -->|"no such host"| missing["dns"]
    answered -->|addresses| public{"public_only, and<br/>none are public?"}
    public -->|yes| private["private_address"]
    public -->|no| connect["Connect"]
    absolute --> found{"Found?"}
    plain --> found
    found -->|no| missing
    found -->|yes| connect
```

**Search domains.** Resolvers retry names they cannot find with a local suffix. If that suffix has a wildcard record,
every dead domain seems to exist and points at some local server. On Linux and macOS the plugin prevents this by adding
a trailing dot, which marks a name as complete. A trailing dot also bypasses `/etc/hosts`, so names listed there are
left alone. Windows does not add suffixes to names containing a dot.

**Chosen servers.** Each server has its own resolver, so the plugin knows which one answered and can report it in
`dns_server`. A server that reports its own failure (SERVFAIL) is treated as a "no" only if no other server does better.
The whole lookup is limited to 80% of `connect_timeout`, so that a silent DNS server is not mistaken for a silent
website.

**Private addresses.** Filtering happens on the addresses the connection will actually use. A name cannot pass the check
with one address and then be contacted at another. IP addresses written in a URL never reach the resolver, so `check.rs`
tests those itself.

**Proxies** are turned off when DNS servers are chosen, because a proxy would look up the host with its own DNS.

## Deciding what went wrong

HTTP libraries report failures as nested errors. `classify_error` walks down the chain looking for specific types: a
failed lookup, a TLS error, or an operating system error about open files. Only when there is none does it fall back to
the general categories `timeout`, `connect` and `protocol`.

Two rules hold for every result, and tests rely on them:

1. `error` is null exactly when `resolves` is true.
2. `resolves` is null, not false, when the failure says nothing about the URL. A silent DNS server, a site that blocks
   or ignores automated requests, and a shortage of sockets on this machine are all in this group.

[Reading the results](../results.md#how-an-answer-is-reached) has the full decision as a diagram.

## Dependencies

| Crate                   | Purpose                          | Notes                                                                                           |
| ----------------------- | -------------------------------- | ----------------------------------------------------------------------------------------------- |
| `polars`, `pyo3-polars` | The plugin interface             | What must match the installed Polars is the interface version, which `tests/test_abi.py` checks |
| `pyo3`                  | The Python module                | Built for the stable ABI, so one wheel covers Python 3.10 and later                             |
| `reqwest`               | HTTP                             | Its redirect handling is turned off                                                             |
| `rustls` with `ring`    | TLS                              | Chosen over `aws-lc-rs` because it is easier to cross-compile                                   |
| `wreq`, `wreq-util`     | Imitating a browser              | Only used with `retry_as_browser`. Contains BoringSSL, which is written in C++                  |
| `hickory-resolver`      | DNS servers chosen by the caller | Not used with the default options                                                               |
| `tokio`, `futures-util` | Running many requests at once    |                                                                                                 |

Certificates are verified against the operating system's trust store, for websites and for DNS over HTTPS alike. `wreq`
is the exception. It has its own copy of Mozilla's list.

## Testing

The tests never use the internet. `tests/conftest.py` runs a web server that misbehaves on request, with paths that
loop, hang, reject HEAD or redirect to nowhere, and a DNS server that knows names the system does not. Real sites would
be less reliable and could not reproduce most of these failures.

Some things cannot be covered this way. After changing `src/dns.rs`, check by hand a successful lookup over HTTPS, which
needs a certificate the system trusts, and a successful `public_only` check, which needs a public address. After
updating `wreq`, check that `retry_as_browser` still helps with a few real sites that block automated requests.
