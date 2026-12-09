# Getting started

This page takes a small column of URLs, checks it, and sorts the results into links to keep, fix and remove.

## Install

{% include-markdown "../README.md" start="<!--install-start-->" end="<!--install-end-->" %}

## Check a column

```python
import polars as pl
import polars_urlcheck as uc

links = pl.DataFrame({
    "url": [
        "http://github.com",
        "https://github.com/no/such/page",
        "python.org",
        "nothing.invalid",
        "N/A",
    ]
})

checked = links.with_columns(uc.check("url").alias("check")).unnest("check")
```

`uc.check` returns one struct per row. `unnest` spreads it into ordinary columns: `valid`, `resolves`, `status`,
`redirected`, `redirect_count`, `final_url`, `dns_server`, `used_browser` and `error`.

!!! note "Nothing raises for a bad URL"

    A dead link, a typo or `N/A` is a row with an `error`, never an exception. One bad value cannot stop a query.

## Act on the results

```python
working = checked.filter("resolves")
dead = checked.filter(~pl.col("resolves"))
unknown = checked.filter(pl.col("valid") & pl.col("resolves").is_null())
moved = checked.filter(pl.col("resolves") & pl.col("redirected"))
```

`resolves` has three values. It is null when the check could not tell, usually because the site refuses automated
requests. Those rows are in neither `working` nor `dead`. See [Reading the results](results.md).

## Ask for one field

When one answer is enough, there is an expression for it:

```python
links.with_columns(uc.resolves("url"), uc.final_url("url"))
```

In a single `select` or `with_columns`, Polars recognizes that these share the same work, so each URL is still
requested once.

The same expressions are available as a namespace:

```python
links.with_columns(pl.col("url").url.resolves())
```

## Clean up before you check

`uc.is_valid` sends nothing, so it is a cheap way to see how much of a column is worth checking:

```python
links.select(uc.is_valid("url").mean())
```

## Check one URL

```python
uc.check_url("https://github.com")
```

This returns a plain `dict` with the same fields.

## Next steps

- Checking more than a few thousand URLs? Read [Save progress as you go](recipes.md#save-progress-as-you-go) first.
- On a home or company network? Read [Checking what the public sees](public-checks.md).

## All expressions

{% include-markdown "../README.md" start="<!--expressions-start-->" end="<!--expressions-end-->" %}
