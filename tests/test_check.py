"""What one URL reports: redirects, failures, and the HEAD/GET fallback."""

from __future__ import annotations

import polars_urlcheck as uc

from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from conftest import MisbehavingServer


def test_a_working_url(server: MisbehavingServer) -> None:
    """A URL that answers 200 resolves after a single HEAD request.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    assert uc.check_url(server.url("/ok")) == {
        "valid": True,
        "resolves": True,
        "status": 200,
        "redirected": False,
        "redirect_count": 0,
        "final_url": server.url("/ok"),
        "dns_server": None,
        "used_browser": False,
        "error": None,
    }
    assert server.request_counts == {("HEAD", "/ok"): 1}


@pytest.mark.parametrize("code", (301, 302, 303, 307, 308))
def test_redirects_are_followed(server: MisbehavingServer, code: int) -> None:
    """Every redirect status leads to the target URL.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    code : int
        Redirect status the server answers with.
    """
    got = uc.check_url(server.url(f"/moved/{code}"))
    assert got["resolves"]
    assert got["redirected"]
    assert got["redirect_count"] == 1
    assert got["status"] == 200
    assert got["final_url"] == server.url("/ok")


def test_redirect_to_an_error_page_does_not_resolve(
    server: MisbehavingServer,
) -> None:
    """A redirect that ends in a 404 does not resolve.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    got = uc.check_url(server.url("/to?/status/404"))
    assert got["redirected"]
    assert not got["resolves"]
    assert (got["status"], got["error"]) == (404, "http_error")


def test_redirect_to_a_dead_host_names_the_dead_host(
    server: MisbehavingServer, closed_port: int
) -> None:
    """A failure after a redirect reports the URL that failed.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    closed_port : int
        A port nothing is listening on.
    """
    dead = f"http://127.0.0.1:{closed_port}/"
    got = uc.check_url(server.url(f"/to?{dead}"))
    assert got["redirected"]
    assert got["final_url"] == dead
    assert (got["status"], got["error"]) == (None, "connect")


@pytest.mark.parametrize(
    ("limit", "resolves", "count", "final"),
    (
        (3, True, 3, "/hop/0"),
        (2, False, 3, "/hop/0"),
        (0, False, 1, "/hop/2"),
    ),
)
def test_max_redirects(
    server: MisbehavingServer,
    limit: int,
    resolves: bool,
    count: int,
    final: str,
) -> None:
    """Chains longer than `max_redirects` are abandoned and reported.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    limit : int
        Value for `max_redirects`.
    resolves : bool
        Whether the URL should resolve.
    count : int
        Expected `redirect_count`.
    final : str
        Expected path of `final_url`.
    """
    got = uc.check_url(server.url("/hop/3"), max_redirects=limit)
    assert got["resolves"] is resolves
    assert got["redirected"]
    assert got["redirect_count"] == count
    assert got["final_url"] == server.url(final)
    assert got["error"] == (None if resolves else "too_many_redirects")


def test_loops_end(server: MisbehavingServer) -> None:
    """A URL that redirects to itself forever is given up on.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    got = uc.check_url(server.url("/loop"))
    assert got["error"] == "too_many_redirects"
    assert not got["redirected"]


def test_cookie_walls_are_not_loops(server: MisbehavingServer) -> None:
    """Cookies set by a redirect are sent to the next URL.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    got = uc.check_url(server.url("/cookie-wall"))
    assert got["resolves"]
    assert got["redirect_count"] == 1
    # It came back to where it started, so it did not lead anywhere new.
    assert not got["redirected"]


@pytest.mark.parametrize("code", (401, 403, 429, 451, 999))
def test_refusals_are_not_dead_links(
    server: MisbehavingServer, code: int
) -> None:
    """A server that refuses to answer leaves `resolves` unknown.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    code : int
        Status the server answers with.
    """
    checked = uc.check_url(server.url(f"/status/{code}"))
    assert checked["resolves"] is None
    assert (checked["status"], checked["error"]) == (code, "blocked")


@pytest.mark.parametrize("path", ("/nowhere", "/to?mailto:a@example.com"))
def test_unfollowable_redirects(server: MisbehavingServer, path: str) -> None:
    """Redirects without an `http(s)` target do not resolve.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    path : str
        Path to request from the server.
    """
    got = uc.check_url(server.url(path))
    assert not got["resolves"]
    assert got["error"] == "bad_redirect"
    assert got["final_url"] == server.url(path)


def test_fragments_survive_redirects(server: MisbehavingServer) -> None:
    """The fragment carries over when the target has none.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    got = uc.check_url(server.url("/moved/301#part"))
    assert got["final_url"] == server.url("/ok#part")


@pytest.mark.parametrize(
    "path", ("/get-only/405", "/get-only/404", "/head-hangs-up")
)
def test_auto_falls_back_to_get(server: MisbehavingServer, path: str) -> None:
    """Pages that only work with GET resolve in `auto` mode.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    path : str
        Path to request from the server.
    """
    assert uc.check_url(server.url(path))["resolves"]
    assert not uc.check_url(server.url(path), method="head")["resolves"]


def test_auto_does_not_press_a_rate_limiter(server: MisbehavingServer) -> None:
    """A 429 answer to HEAD is not followed by a GET.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    assert uc.check_url(server.url("/status/429"))["status"] == 429
    assert server.request_counts == {("HEAD", "/status/429"): 1}


def test_get_never_sends_head(server: MisbehavingServer) -> None:
    """The `get` method sends only GET.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    assert uc.check_url(server.url("/ok"), method="get")["resolves"]
    assert server.request_counts == {("GET", "/ok"): 1}


def test_timeout(server: MisbehavingServer) -> None:
    """A server that answers too slowly may or may not work.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    got = uc.check_url(server.url("/slow/2"), timeout=0.2)
    assert (got["status"], got["error"]) == (None, "timeout")
    assert got["resolves"] is None


def test_connection_refused(closed_port: int) -> None:
    """A closed port is a connection error on a valid URL.

    Parameters
    ----------
    closed_port : int
        A port nothing is listening on.
    """
    got = uc.check_url(f"http://127.0.0.1:{closed_port}")
    assert got["valid"]
    assert not got["resolves"]
    assert got["error"] == "connect"


def test_unknown_host() -> None:
    """A hostname that does not exist is a DNS error."""
    # RFC 6761 reserves .invalid never to exist.
    assert uc.check_url("https://nothing.invalid")["error"] == "dns"


def test_tls_failure(server: MisbehavingServer) -> None:
    """A failed TLS handshake has its own error.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    # A plaintext server cannot complete a handshake.
    got = uc.check_url(server.url("/ok").replace("http:", "https:"))
    assert got["error"] == "tls"


def test_invalid_url() -> None:
    """Text that is not a URL is reported without a request."""
    assert uc.check_url("N/A") == {
        "valid": False,
        "resolves": False,
        "status": None,
        "redirected": None,
        "redirect_count": None,
        "final_url": None,
        "dns_server": None,
        "used_browser": None,
        "error": "invalid_url",
    }


def test_default_scheme(server: MisbehavingServer) -> None:
    """Values without a scheme use `default_scheme`.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    bare = server.url("/ok").removeprefix("http://")
    assert uc.check_url(bare, default_scheme="http")["resolves"]
    assert uc.check_url(bare, default_scheme=None)["error"] == "invalid_url"


def test_user_agent(server: MisbehavingServer) -> None:
    """The `User-Agent` header can be replaced.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    uc.check_url(server.url("/ok"))
    uc.check_url(server.url("/ok"), user_agent="custom/1")
    assert server.user_agents == {uc.DEFAULT_USER_AGENT, "custom/1"}


@pytest.mark.parametrize(
    "options",
    (
        {"method": "post"},
        {"default_scheme": "ftp"},
        {"timeout": 0},
        {"timeout": float("nan")},
        {"connect_timeout": float("inf")},
        {"max_redirects": -1},
        {"max_concurrent_requests": 0},
        {"max_requests_per_host": 0},
    ),
)
def test_bad_options_are_rejected_up_front(options: dict[str, Any]) -> None:
    """Out of range options raise before any query runs.

    Parameters
    ----------
    options : dict[str, Any]
        The one option to get wrong.
    """
    with pytest.raises(ValueError, match=next(iter(options))):
        uc.check("url", **options)


def test_unknown_options_are_rejected() -> None:
    """A misspelled or unsupported option raises."""
    with pytest.raises(TypeError, match="retries"):
        uc.check("url", retries=3)


def test_an_unusable_client_raises(server: MisbehavingServer) -> None:
    """A header value that HTTP cannot carry raises.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    with pytest.raises(RuntimeError, match="could not start"):
        uc.check_url(server.url("/ok"), user_agent="new\nline")
