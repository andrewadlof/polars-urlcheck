# Options

{% include-markdown "../README.md" start="<!--options-start-->" end="<!--options-end-->" heading-offset=-1 %}

Options are checked when the expression is created. A value that is out of range or misspelled raises immediately, before
any query runs.

## Method

`auto` sends HEAD first, which asks for a page's status without its content. If the answer is an error, or the connection
breaks, it asks again with GET, because many servers handle HEAD badly. There are two exceptions: a 429 means "slow down",
so it is not followed by another request, and a server that could not be reached at all is not asked twice.

- Use `"get"` if you see pages reported as working that do not, which can happen when a server answers HEAD without
  looking.
- Use `"head"` to send the fewest requests, accepting that some working pages will look broken.

With either method the plugin stops once it has the status and headers.

## Timeouts

`connect_timeout` covers looking up the host, connecting, and the TLS handshake. `timeout` covers the whole request,
including that. Both apply to each request rather than to each URL. Time spent waiting for a free slot does not count.

One URL can take several requests. A chain of three redirects is four URLs, each needing one request, or two if HEAD
fails. The slowest possible check takes about `2 * timeout * (max_redirects + 1)` seconds, though almost none come close.

`retry_as_browser` can add one more chain of requests for a URL that was blocked or timed out. A server that accepts the
connection and never answers can therefore hold a URL for `3 * timeout` with `"auto"`: HEAD, the GET fallback, and the
browser. With `"get"` or `"head"` there is no fallback, so it is `2 * timeout`.

## Limits

`max_concurrent_requests` applies to the whole query and `max_requests_per_host` to each host and port. Both hold however
many threads Polars uses. [Performance](performance.md) explains how to choose them.

Two expressions with different options have separate limits. So do two separate Python processes.

## User agent

The default identifies the plugin honestly. Some sites ask automated clients to include a contact address, which you can
do with `user_agent`:

```python
uc.check(
    "url", user_agent="example-link-audit/1.0 (+https://example.com/audit)"
)
```

## Asking again as a browser

Some sites look at more than the user agent. They recognize a browser by the details of how it connects, and refuse or
ignore everything else. `retry_as_browser=True` gives those sites a second request that copies Chrome in these details:

```python
uc.check("url", retry_as_browser=True)
```

- Every URL is still checked as the plugin first. Only `blocked` and `timeout` results are tried again.
- A 429 is never tried again, because it asks for fewer requests.
- The second result is used if the site gave a real answer, which is a working page or an `http_error`. `used_browser` is
  then true. Otherwise the first result stands.
- The second request uses GET, unless `method="head"`. It ignores `user_agent`. All limits, timeouts and DNS options
  still apply, including `public_only`.

Some sites will stay `blocked`, such as those that require JavaScript, a login or a puzzle. No browser is
started, so nothing needs to be installed.

!!! warning "Check that you are allowed to"

    This hides that the request is automated. Some sites forbid that in their terms. Leave it off for sites that have
    asked not to be checked automatically.
