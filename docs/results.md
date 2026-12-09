# Reading the results

{% include-markdown "../README.md" start="<!--results-start-->" end="<!--results-end-->" heading-offset=-1 %}

## How an answer is reached

```mermaid
flowchart TD
    start(["One value"]) --> isurl{"An http(s) URL?"}
    isurl -->|no| invalid["invalid_url"]
    isurl -->|yes| lookup{"Host found?"}
    lookup -->|"no such host"| dns["dns"]
    lookup -->|"only private addresses,<br/>with public_only"| private["private_address"]
    lookup -->|"DNS servers silent"| silent["dns_server_unreachable"]
    lookup -->|yes| answer{"Server answered?"}
    answer -->|no| transport["connect, tls<br/>or protocol"]
    answer -->|"not in time"| late["timeout"]
    answer -->|yes| status{"Which status?"}
    status -->|"redirect"| follow{"Can it be followed?"}
    follow -->|yes| lookup
    follow -->|no| redirect["bad_redirect or<br/>too_many_redirects"]
    status -->|"401, 403, 429,<br/>451, 999"| blocked["blocked"]
    status -->|"other 400 and up"| http["http_error"]
    status -->|"below 400"| fine["no error"]

    classDef yes fill:#1b7f4b33,stroke:#1b7f4b,stroke-width:2px
    classDef no fill:#b3261e33,stroke:#b3261e,stroke-width:2px
    classDef unknown fill:#8a610033,stroke:#8a6100,stroke-width:2px
    class fine yes
    class invalid,dns,private,transport,redirect,http no
    class blocked,silent,late unknown
```

Green means `resolves` is true, red means false, and amber means null. `too_many_open_files` is also null. It can
interrupt any step that opens a connection.

With `retry_as_browser`, a value that ends at `blocked` or `timeout` goes through the same steps once more as a browser.
See [Asking again as a browser](options.md#asking-again-as-a-browser).

## Redirects

`redirected` compares where the chain ended with where it started. It is not the same as `redirect_count > 0`: a site
that sets a cookie and sends the visitor back to the same page has a count of 1, but `redirected` is false.

Any difference counts, including `http` becoming `https`, `www.` being added, and a trailing slash. To keep only the
redirects that lead somewhere else, see [Ignore trivial redirects](recipes.md#ignore-trivial-redirects).

When a chain fails partway, `final_url` is the URL that failed. A redirect from a live site to a dead one therefore has
`redirected` true, `resolves` false, and the dead URL in `final_url`.

Only HTTP redirects are followed. Pages that redirect using JavaScript or a `<meta>` refresh tag look like ordinary
pages, because bodies are never downloaded.

## What counts as a URL

| Value                           | Valid | Why                                                 |
| ------------------------------- | ----- | --------------------------------------------------- |
| `https://example.com/a?b=c#d`   | yes   |                                                     |
| `example.com`                   | yes   | Requested as `https://example.com/`                 |
| `example.com:8080/path`         | yes   | Requested over `https`                              |
| `//example.com/path`            | yes   | Requested over `https`                              |
| `localhost:3000`                | yes   | The one bare name accepted without a dot            |
| `bücher.de`                     | yes   | Requested as `https://xn--bcher-kva.de/`            |
| `N/A`, `none`, an empty string  | no    | Not a hostname                                      |
| `jane@example.com`, `mailto:`   | no    | An email address                                    |
| `ftp://example.com`             | no    | Only `http` and `https`                             |
| `/about.html`                   | no    | Relative, with no page to be relative to            |

Space around a value is ignored. `default_scheme="http"` changes how values without a scheme are requested, and
`default_scheme=None` makes them invalid.

`valid` is only about syntax. `https://surely-not-a-real-host.com` is valid, and does not resolve.

## A page can answer and still be wrong

A status of 200 says the server sent a page. It does not say it was the right page. Some sites answer 200 with a "not
found" message, or send every old link to the home page. The plugin cannot see the first kind. For the second, see
[Find links that fall back to the home page](recipes.md#find-links-that-fall-back-to-the-home-page).
