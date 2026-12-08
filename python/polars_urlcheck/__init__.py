"""Check whether URLs resolve, and where they redirect, from Polars.

Examples
--------
>>> import polars as pl
>>> import polars_urlcheck as uc
>>> df = pl.DataFrame({"url": ["http://example.com", "N/A", None]})
>>> df.with_columns(uc.check("url").alias("check"))  # doctest: +SKIP
>>> df.with_columns(pl.col("url").url.resolves())  # doctest: +SKIP

The `.url` expression namespace is registered on import.
"""

from __future__ import annotations

from polars_urlcheck._expr import (
    DEFAULT_USER_AGENT,
    PUBLIC_DNS_SERVERS,
    CheckOptions,
    CheckResult,
    check,
    check_url,
    final_url,
    is_valid,
    redirected,
    resolves,
    status,
)
from polars_urlcheck._namespace import UrlNamespace

__all__ = [
    "DEFAULT_USER_AGENT",
    "PUBLIC_DNS_SERVERS",
    "CheckOptions",
    "CheckResult",
    "UrlNamespace",
    "check",
    "check_url",
    "final_url",
    "is_valid",
    "redirected",
    "resolves",
    "status",
]
