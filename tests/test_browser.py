"""Asking again as a browser when a site turns the plugin away."""

from __future__ import annotations

import polars_urlcheck as uc

from typing import TYPE_CHECKING

import polars as pl
import pytest

if TYPE_CHECKING:
    from conftest import MisbehavingServer


def test_off_by_default(server: MisbehavingServer) -> None:
    """Nothing pretends to be a browser unless asked to.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    checked = uc.check_url(server.url("/browsers-only/403"))
    assert (checked["resolves"], checked["error"]) == (None, "blocked")
    assert checked["used_browser"] is False
    assert server.user_agents == {uc.DEFAULT_USER_AGENT}


@pytest.mark.parametrize("code", (401, 403, 451, 999))
def test_blocked_sites_are_asked_again(
    server: MisbehavingServer, code: int
) -> None:
    """A site that only answers browsers is found to work.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    code : int
        Status the server gives to anything but a browser.
    """
    path = f"/browsers-only/{code}"
    checked = uc.check_url(server.url(path), retry_as_browser=True)
    assert (checked["resolves"], checked["status"]) == (True, 200)
    assert checked["used_browser"]
    # HEAD and GET as the plugin, then one GET as a browser.
    assert server.request_counts == {("HEAD", path): 1, ("GET", path): 2}


def test_silent_sites_are_asked_again(server: MisbehavingServer) -> None:
    """A site that leaves the plugin waiting may still answer a browser.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    url = server.url("/ignores-bots")
    ignored = uc.check_url(url, timeout=1)
    assert (ignored["resolves"], ignored["error"]) == (None, "timeout")
    checked = uc.check_url(url, timeout=1, retry_as_browser=True)
    assert (checked["resolves"], checked["used_browser"]) == (True, True)


def test_dead_pages_behind_a_block_are_found(
    server: MisbehavingServer,
) -> None:
    """An error the browser is shown replaces the refusal.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    url = server.url("/browsers-only/403/404")
    checked = uc.check_url(url, retry_as_browser=True)
    assert (checked["resolves"], checked["status"]) == (False, 404)
    assert (checked["error"], checked["used_browser"]) == ("http_error", True)


def test_first_result_stands_if_the_browser_fails_too(
    server: MisbehavingServer,
) -> None:
    """A site that refuses everybody is still reported as blocked.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    for path in ("/status/403", "/browsers-only/403/302"):
        checked = uc.check_url(server.url(path), retry_as_browser=True)
        assert (checked["status"], checked["error"]) == (403, "blocked")
        assert checked["used_browser"] is False


@pytest.mark.parametrize("code", (200, 404, 429, 500))
def test_other_answers_are_not_questioned(
    server: MisbehavingServer, code: int
) -> None:
    """Real answers are final, and so is a request to slow down.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    code : int
        Status the server answers with.
    """
    url = server.url(f"/status/{code}")
    assert uc.check_url(url, retry_as_browser=True)["used_browser"] is False
    assert server.user_agents == {uc.DEFAULT_USER_AGENT}


def test_browser_follows_redirects_with_cookies(
    server: MisbehavingServer,
) -> None:
    """The browser starts from the original URL and keeps cookies.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    url = server.url("/browser-cookie-wall")
    checked = uc.check_url(url, retry_as_browser=True)
    assert (checked["resolves"], checked["redirect_count"]) == (True, 1)
    assert checked["used_browser"]


def test_head_is_respected(server: MisbehavingServer) -> None:
    """The browser sends only HEAD if that is the chosen method.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    path = "/browsers-only/403"
    url = server.url(path)
    assert uc.check_url(url, method="head", retry_as_browser=True)["resolves"]
    assert server.request_counts == {("HEAD", path): 2}


def test_browser_uses_the_chosen_dns_servers(
    server: MisbehavingServer, dns_server: str
) -> None:
    """Names only the chosen DNS server knows work for the browser too.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    dns_server : str
        Address of the local DNS server.
    """
    url = f"http://local.example.test:{server.server_port}/browsers-only/403"
    checked = uc.check_url(
        url, dns_servers=[dns_server], retry_as_browser=True
    )
    assert (checked["resolves"], checked["used_browser"]) == (True, True)
    assert checked["dns_server"] == dns_server


def test_column(server: MisbehavingServer) -> None:
    """The struct says which rows needed the browser.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    urls = [server.url("/ok"), server.url("/browsers-only/403"), "N/A", None]
    checked = (
        pl
        .DataFrame({"url": urls})
        .select(uc.check("url", retry_as_browser=True).alias("check"))
        .unnest("check")
    )
    assert checked["resolves"].to_list() == [True, True, False, None]
    assert checked["used_browser"].to_list() == [False, True, None, None]
