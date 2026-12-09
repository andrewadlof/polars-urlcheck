# Performance

Checking URLs is almost entirely waiting. What matters is how many requests wait at the same time, not how fast the code
runs.

## Where the time goes

Each request to a new host waits for two different servers:

1. **The DNS server** turns the hostname into an address. It never sees the URL or sends the page.
2. **The website** accepts a connection at that address, then answers the request. This is often the longer wait.

The plugin cannot make either one faster, so it waits for many URLs at once. Which wait matters most, and which option
helps, depends on the column:

| Column                   | What you mostly wait for                        | Option to change          |
| ------------------------ | ----------------------------------------------- | ------------------------- |
| Many different hosts     | A DNS lookup, a connection and an answer each   | `max_concurrent_requests` |
| Many URLs on one host    | Answers, since open connections skip the lookup | `max_requests_per_host`   |
| Many dead hosts          | Lookups and connections that time out           | `connect_timeout`         |

A redirect is another request, and one that leads to a new host needs another lookup. See
[choosing limits](#choosing-limits) before changing these options.

## Measurements

These are 200 distinct URLs on one local server that takes 0.1 seconds to answer, so they show scheduling and not the
speed of an internet connection. Reproduce them with `just bench`.

| Approach                                         | Time   | URLs per second |
| ------------------------------------------------ | ------ | --------------- |
| `map_elements` with `urllib`, one at a time      | 20.2 s | 10              |
| `uc.resolves("url")`, default limits             | 5.1 s  | 39              |
| `uc.resolves("url", max_requests_per_host=16)`   | 1.3 s  | 150             |
| `uc.resolves("url", max_requests_per_host=64)`   | 0.5 s  | 390             |

One host is the worst case for the defaults, which allow it only four requests at a time. When URLs are spread over many
hosts, `max_concurrent_requests` is the limit that counts.

## Estimating a run

Divide the number of requests by how many run at once, and multiply by how long each takes:

```text
seconds = requests * seconds_per_request / requests_at_once
```

`requests_at_once` is the smaller of `max_concurrent_requests` and `max_requests_per_host` times the number of hosts. For
example, 100,000 URLs on many hosts, at 0.5 seconds each with the default limit of 64, take about 13 minutes. Redirects
and GET fallbacks add requests, and dead hosts cost up to `connect_timeout` each. A host that accepts the connection and then
never answers costs `timeout` for HEAD, again for the GET fallback, and a third time with `retry_as_browser`. With `method="get"` or
`"head"` there is no fallback, so one fewer.

## Choosing limits

**`max_requests_per_host`** protects other people's servers. The default of 4 is a little below the six connections that
browsers commonly open to one host. Raise it for servers you run. Lower it if you see 429 in `status`.

**`max_concurrent_requests`** protects your machine and network. Raising it to a few hundred is usually fine when URLs
are spread over many hosts. Watch for these signs of going too far:

- `too_many_open_files` errors, which mean the socket limit was reached
- `timeout` and `dns` errors that disappear when you check the same rows again, which mean your router or DNS server
  cannot keep up

**`connect_timeout`** matters most for columns with many dead hosts. Each one can hold a slot for the full time. It
covers the DNS lookup as well as the connection, so setting it too low makes slow but working sites time out.

## What the plugin does for you

- Rows with the same URL share one check. The [architecture page](architecture/overview.md#sharing-work-between-threads)
  describes the rare exception.
- URLs are taken from each host in turn, so a sorted column does not get stuck behind one slow site.
- Connections are reused for URLs on the same host, and closed after half a second without use.
- Bodies are never downloaded.

## When not to use it

For a handful of URLs in a script that does not use Polars, any HTTP library will do. If you need page content, rendering,
or JavaScript, use a crawler or a browser automation tool.
