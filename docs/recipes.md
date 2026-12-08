# Recipes

These all start from a checked frame:

```python
import polars as pl
import polars_urlcheck as uc

checked = links.with_columns(uc.check("url").alias("check")).unnest("check")
```

## Summarize a column

```python
checked.group_by("resolves", "error").len().sort("len", descending=True)
```

## Repair moved links

Replace a URL with its destination, but only when the destination works:

```python
repaired = checked.with_columns(
    pl
    .when(pl.col("resolves") & pl.col("redirected"))
    .then("final_url")
    .otherwise("url")
    .alias("repaired_url")
)
```

Review the changes before saving them. Some redirects are temporary, and some lead to a login or consent page.

## Ignore trivial redirects

Compare URLs without their scheme, a leading `www.`, or a trailing slash:

```python
def simplify(column: str) -> pl.Expr:
    return (
        pl
        .col(column)
        .str.strip_chars()
        .str.to_lowercase()
        .str.replace(r"^https?://", "")
        .str.replace(r"^www\.", "")
        .str.strip_chars_end("/")
    )


really_moved = checked.filter(
    pl.col("redirected") & (simplify("url") != simplify("final_url"))
)
```

## Find links that fall back to the home page

Some sites send removed pages to their home page instead of answering 404. Look for a link that had a path and lost it:

```python
def has_path(column: str) -> pl.Expr:
    without_scheme = pl.col(column).str.replace(r"^\s*https?://", "")
    return without_scheme.str.contains(r"^[^/?#]+/[^?#]")


suspicious = checked.filter(
    pl.col("redirected") & has_path("url") & ~has_path("final_url")
)
```

## Retry failures

Networks are unreliable, so one failure is weak evidence. Check only the doubtful rows again, with more patience:

```python
is_doubtful = (
    pl
    .col("error")
    .is_in(["timeout", "connect", "dns", "protocol"])
    .fill_null(False)
)

rechecked = (
    checked
    .filter(is_doubtful)
    .select(links.columns)
    .with_columns(
        uc.check("url", timeout=30, connect_timeout=15).alias("check")
    )
    .unnest("check")
)
final = pl.concat([checked.filter(~is_doubtful), rechecked])
```

`fill_null` matters here. Working rows have a null `error`, and without it neither filter would keep them.

## Save progress as you go

A query returns nothing until it has finished, and cannot be interrupted partway. For large columns, work in batches and
write each one:

```python
from pathlib import Path

output = Path("checked")
output.mkdir(exist_ok=True)

unique_links = links.unique("url", maintain_order=True)
for number, batch in enumerate(unique_links.iter_slices(5_000)):
    path = output / f"{number:05}.parquet"
    if path.exists():
        continue
    batch.with_columns(uc.check("url").alias("check")).unnest(
        "check"
    ).write_parquet(path)

checked = pl.read_parquet(output / "*.parquet")
```

Run it again after an interruption and it picks up where it stopped, as long as `links` has not changed. Duplicates are
removed first because the plugin only recognizes them within one query.

Shuffling the rows first, with `links.sample(fraction=1, shuffle=True, seed=0)`, spreads each host across batches. That
helps when the column is sorted by URL.

## Check links politely

For a site you do not run, or one that answers 429:

```python
uc.check("url", max_requests_per_host=1)
```
