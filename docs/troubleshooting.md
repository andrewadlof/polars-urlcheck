# Troubleshooting

## A site works in my browser but `resolves` is null

`error` is probably `blocked` or `timeout`. With `blocked`, the site answered 401, 403, 429, 451 or 999, which means it
declined to serve an automated request. With `timeout`, it may be slow, or it may be ignoring automated requests.

Try [`retry_as_browser=True`](options.md#asking-again-as-a-browser), or a longer `timeout` for slow sites. Treat rows that
are still null as unknown, and open the important ones yourself.

If `error` is `dns_server_unreachable`, see [below](#every-row-says-dns_server_unreachable).

## A site works in my browser but `resolves` is false

| `error`       | Likely reason                                                                                              |
| ------------- | ---------------------------------------------------------------------------------------------------------- |
| `http_error`  | Look at `status`. A 5xx may be temporary. Some sites use 404 or 503 to turn away automated requests         |
| `tls`         | The certificate is not trusted by your operating system, or the site omits part of its certificate chain   |
| `connect`     | The site may only offer `http`. Try `default_scheme="http"` if the value has no scheme                     |
| `dns`         | The browser may be using a search domain or its own DNS. Write internal names out in full                  |

## A dead domain resolves

Your DNS may be answering for names that do not exist, as some providers do to show advertising. Look at `final_url`,
then try `public_only=True`.

## Every row says `dns_server_unreachable`

The servers in `dns_servers`, or the ones `public_only` uses, cannot be reached from your network. Company networks often
block them. Ask which DNS over HTTPS server is allowed, or check from another network. The default settings use your
machine's own DNS and are not affected.

## Every row says `tls`

Your operating system may have no trusted certificates, which is common in minimal containers. On Debian and Ubuntu,
install the `ca-certificates` package. On a company network that inspects traffic, the company's own certificate must be
installed in the system's trust store. Python packages such as `certifi` are not used.

## Some rows say `too_many_open_files`

Each request in flight needs a socket, and the operating system limits how many a process may have. Lower
`max_concurrent_requests`, or raise the limit with `ulimit -n 4096` before starting Python.

## It is slow

Most likely the URLs share a few hosts, and `max_requests_per_host` is holding them back on purpose. See
[Performance](performance.md).

## Ctrl-C does nothing

Polars cannot interrupt a plugin, so the interrupt takes effect once the running requests finish. Use
[batches](recipes.md#save-progress-as-you-go) to keep each query short.

## Requests are sent more often than I expected

Results are not cached. Each `collect` of a lazy query sends its requests again, and so does using `check` in two separate
steps of one query. Collect once, then work from the result.

## `with_columns(uc.check("url"))` replaced my column

`check` keeps the name of its input, so it overwrites `url`. Add `.alias("check")`.

## The type checker rejects `pl.col("url").url`

Polars adds namespaces at run time, so type checkers cannot see them. Use the functions instead: `uc.check("url")` does
the same as `pl.col("url").url.check()`.
