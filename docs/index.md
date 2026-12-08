# polars-urlcheck

{% include-markdown "../README.md" start="<!--intro-start-->" end="<!--intro-end-->" %}

## How it works

```mermaid
flowchart TD
    A["Column of text"] --> B["Keep what is an http(s) URL"]
    B --> C["Look up the host"]
    C --> D["Send the request"]
    D -->|"redirect"| C
    D -->|"final answer"| E["Struct: resolves,<br/>final_url, error, ..."]
    B -->|"not a URL"| E
    C -->|"no such host"| E
```

Many URLs go through this at the same time, and rows with the same URL share one result. The [architecture page](architecture/overview.md)
covers every step in detail.

## Install

{% include-markdown "../README.md" start="<!--install-start-->" end="<!--install-end-->" %}

## Where to go next

<div class="grid cards" markdown>

- **[Getting started](getting-started.md)**: check a column and act on the results, in five minutes.
- **[Reading the results](results.md)**: what each field means, and why `resolves` can be null.
- **[Checking what the public sees](public-checks.md)**: rule out names that only work on your own network.
- **[Options](options.md)**: timeouts, limits, methods and DNS.
- **[Recipes](recipes.md)**: repair moved links, retry failures, save progress.
- **[Troubleshooting](troubleshooting.md)**: start from what you are seeing.
- **[Performance](performance.md)**: measurements, and how to choose limits.
- **[Architecture](architecture/overview.md)**: how the plugin works inside, with diagrams.
- **[API reference](reference.md)**: every public function.

</div>
