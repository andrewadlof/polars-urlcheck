"""Polars-level behavior: nulls, dtypes, engines, sharing and limits."""

from __future__ import annotations

import polars_urlcheck as uc

import time
from typing import TYPE_CHECKING

import polars as pl
import pytest

if TYPE_CHECKING:
    from conftest import MisbehavingServer

    from polars._typing import EngineType

CHECK_DTYPE = pl.Struct({
    "valid": pl.Boolean,
    "resolves": pl.Boolean,
    "status": pl.UInt32,
    "redirected": pl.Boolean,
    "redirect_count": pl.UInt32,
    "final_url": pl.String,
    "dns_server": pl.String,
    "used_browser": pl.Boolean,
    "error": pl.String,
})


def test_rows_line_up(server: MisbehavingServer) -> None:
    """Each output row describes the input row beside it.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    df = pl.DataFrame({
        "url": [
            server.url("/ok"),
            None,
            "N/A",
            server.url("/moved/301"),
            server.url("/status/500"),
            server.url("/ok"),
        ]
    })
    out = df.select(uc.check("url")).unnest("url")
    assert out["valid"].to_list() == [True, None, False, True, True, True]
    assert out["resolves"].to_list() == [True, None, False, True, False, True]
    assert out["status"].to_list() == [200, None, None, 200, 500, 200]
    assert out["redirected"].to_list() == [
        False,
        None,
        None,
        True,
        False,
        False,
    ]
    assert out["error"].to_list() == [
        None,
        None,
        "invalid_url",
        None,
        "http_error",
        None,
    ]


@pytest.mark.parametrize("values", ([], [None, None], ["N/A"]))
def test_schema_matches_the_data(values: list[str | None]) -> None:
    """The lazy schema agrees with the collected data.

    Parameters
    ----------
    values : list[str | None]
        Column contents.
    """
    lf = pl.LazyFrame({"u": values}, schema={"u": pl.String}).select(
        uc.check("u")
    )
    assert lf.collect_schema() == {"u": CHECK_DTYPE}
    assert lf.collect().schema == {"u": CHECK_DTYPE}


def test_non_string_input_raises() -> None:
    """A column that is not strings raises."""
    with pytest.raises(pl.exceptions.PolarsError):
        pl.DataFrame({"u": [1]}).select(uc.check("u"))


def test_single_fields_share_one_round_of_requests(
    server: MisbehavingServer,
) -> None:
    """Several fields of one column cost one round of requests.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    df = pl.DataFrame({"u": [server.url("/moved/301")]})
    out = df.lazy().select(
        uc.resolves("u"), uc.status("u"), uc.redirected("u"), uc.final_url("u")
    )
    assert out.collect().to_dicts() == [
        {
            "resolves": True,
            "status": 200,
            "redirected": True,
            "final_url": server.url("/ok"),
        }
    ]
    assert server.request_counts == {
        ("HEAD", "/moved/301"): 1,
        ("HEAD", "/ok"): 1,
    }


def test_namespace_matches_functions(server: MisbehavingServer) -> None:
    """Namespace methods and functions return the same data.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    df = pl.DataFrame({"u": [server.url("/moved/301"), "N/A", None]})
    col = pl.col("u").url  # ty: ignore[missing-attribute]
    for name in ("check", "resolves", "status", "redirected", "final_url"):
        got = df.select(getattr(col, name)(timeout=5))
        assert got.equals(df.select(getattr(uc, name)("u", timeout=5)))
    assert df.select(col.is_valid()).equals(df.select(uc.is_valid("u")))


def test_is_valid_sends_nothing(server: MisbehavingServer) -> None:
    """Syntax checking never contacts the server.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    df = pl.DataFrame({"u": [server.url("/ok"), "example.com", "N/A", None]})
    assert df.select(uc.is_valid("u"))["u"].to_list() == [
        True,
        True,
        False,
        None,
    ]
    assert df.select(uc.is_valid("u", default_scheme=None))["u"].to_list() == [
        True,
        False,
        False,
        None,
    ]
    assert not server.request_counts


@pytest.mark.parametrize("engine", ("in-memory", "streaming"))
def test_limits_hold_however_polars_splits_the_column(
    server: MisbehavingServer, engine: EngineType
) -> None:
    """The per-host limit covers all the threads Polars uses.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    engine : EngineType
        Polars engine to collect with.
    """
    urls = [server.url(f"/slow/0.01/{i}") for i in range(400)]
    out = (
        pl
        .LazyFrame({"u": urls})
        .with_columns(uc.check("u", max_requests_per_host=5).alias("c"))
        .collect(engine=engine)
    )
    assert out["u"].to_list() == urls
    assert out["c"].struct.field("final_url").to_list() == urls
    assert out["c"].struct.field("resolves").all()
    assert 1 < server.peak_active_requests <= 5


def test_concurrency_bounds_the_total(server: MisbehavingServer) -> None:
    """The overall limit applies when the per-host one is higher.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    urls = [server.url(f"/slow/0.01/{i}") for i in range(100)]
    pl.DataFrame({"u": urls}).select(
        uc.check("u", max_concurrent_requests=3, max_requests_per_host=50)
    )
    assert 1 < server.peak_active_requests <= 3


def test_duplicates_are_requested_once(server: MisbehavingServer) -> None:
    """Repeated URLs in a column are requested once.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    df = pl.DataFrame({"u": [server.url("/slow/0.3")] * 5_000})
    assert df.select(uc.resolves("u"))["resolves"].all()
    assert server.request_counts == {("HEAD", "/slow/0.3"): 1}


def test_results_are_not_cached_between_queries(
    server: MisbehavingServer,
) -> None:
    """Running a query again sends its requests again.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    df = pl.DataFrame({"u": [server.url("/ok")]})
    df.select(uc.resolves("u"))
    df.select(uc.resolves("u"))
    assert server.request_counts == {("HEAD", "/ok"): 2}


def test_requests_overlap(server: MisbehavingServer) -> None:
    """Requests run at the same time rather than in turn.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    urls = [server.url(f"/slow/0.2/{i}") for i in range(40)]
    start = time.perf_counter()
    pl.DataFrame({"u": urls}).select(uc.check("u", max_requests_per_host=40))
    # 8 seconds one at a time.
    assert time.perf_counter() - start < 3


def test_head_only_checks_the_rows_it_needs(server: MisbehavingServer) -> None:
    """Polars can skip requests for rows it will discard.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    urls = [server.url(f"/{i}") for i in range(100)]
    pl.LazyFrame({"u": urls}).with_columns(uc.resolves("u")).head(3).collect()
    assert len(server.request_counts) == 3
