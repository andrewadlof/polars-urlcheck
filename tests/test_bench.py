"""Throughput against one blocking request per row.

Deselected by default. Run it with `just bench`. The server adds a fixed delay
to every reply, so the result reflects how requests are scheduled and not how
fast anybody's internet connection is.
"""

from __future__ import annotations

import polars_urlcheck as uc

import time
import urllib.request
from typing import TYPE_CHECKING

import polars as pl
import pytest

if TYPE_CHECKING:
    from conftest import MisbehavingServer

REPLY_DELAY = 0.1
ROW_COUNT = 200


def resolves_with_urllib(url: str) -> bool:
    """Check one URL the way a `map_elements` callback would.

    Parameters
    ----------
    url : str
        The URL.

    Returns
    -------
    bool
        Whether the request succeeded.
    """
    request = urllib.request.Request(url, method="HEAD")
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status < 400


@pytest.mark.bench()
def test_throughput(server: MisbehavingServer) -> None:
    """Print the time taken by each approach and limit.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    urls = [
        server.url(f"/slow/{REPLY_DELAY}/{row}") for row in range(ROW_COUNT)
    ]
    frame = pl.DataFrame({"url": urls})
    approaches = {
        "map_elements with urllib": pl.col("url").map_elements(
            resolves_with_urllib, return_dtype=pl.Boolean
        )
    }
    for limit in (4, 16, 64):
        approaches[f"uc.resolves, max_requests_per_host={limit}"] = (
            uc.resolves("url", max_requests_per_host=limit)
        )
    print(f"\n{ROW_COUNT} URLs on one host, {REPLY_DELAY:.1f} s per reply")
    for name, expression in approaches.items():
        start = time.perf_counter()
        result = frame.select(expression.alias("resolves"))
        elapsed = time.perf_counter() - start
        assert result["resolves"].all()
        print(f"{name:42} {elapsed:6.2f} s {ROW_COUNT / elapsed:7.0f} URLs/s")
