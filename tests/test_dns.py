"""Choosing DNS servers, and checking what the public would see."""

from __future__ import annotations

import polars_urlcheck as uc
from polars_urlcheck._expr import _normalize_dns_server

from typing import TYPE_CHECKING, Any

import polars as pl
import pytest

if TYPE_CHECKING:
    from conftest import MisbehavingServer


def test_chosen_servers_are_asked(
    server: MisbehavingServer, dns_server: str
) -> None:
    """A name only the chosen server knows resolves through it alone.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    dns_server : str
        Address of the local DNS server.
    """
    url = f"http://local.example.test:{server.server_port}/ok"
    assert uc.check_url(url)["error"] == "dns"
    assert uc.check_url(url, dns_servers=[dns_server])["resolves"]
    checked = pl.DataFrame({"u": [url]}).select(
        uc.resolves("u", dns_servers=[dns_server])
    )
    assert checked["resolves"].to_list() == [True]


@pytest.mark.parametrize(
    ("label", "resolves", "error"),
    (
        ("missing", False, "dns"),
        ("broken", False, "dns"),
        ("silent", None, "dns_server_unreachable"),
    ),
)
def test_no_is_told_from_no_answer(
    dns_server: str, label: str, resolves: bool | None, error: str
) -> None:
    """Silence from a DNS server is not evidence that a URL is dead.

    Parameters
    ----------
    dns_server : str
        Address of the local DNS server.
    label : str
        First label of the name, which decides the server's behavior.
    resolves : bool | None
        Expected `resolves`.
    error : str
        Expected `error`.
    """
    checked = uc.check_url(
        f"http://{label}.example.test",
        dns_servers=[dns_server],
        connect_timeout=1,
    )
    assert checked["resolves"] is resolves
    assert checked["error"] == error


def test_unreachable_dns_server(closed_port: int) -> None:
    """A DNS server that is not running is reported as such.

    Parameters
    ----------
    closed_port : int
        A port nothing is listening on.
    """
    checked = uc.check_url(
        "http://local.example.test",
        dns_servers=[f"127.0.0.1:{closed_port}"],
        connect_timeout=1,
    )
    assert checked["resolves"] is None
    assert checked["error"] == "dns_server_unreachable"


def test_the_answering_server_is_named(
    server: MisbehavingServer, dns_server: str, closed_port: int
) -> None:
    """The server that answered is reported, not the first one listed.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    dns_server : str
        Address of the local DNS server.
    closed_port : int
        Where the dead DNS server is said to be.
    """
    dead_server = f"127.0.0.1:{closed_port}"
    found = f"http://local.example.test:{server.server_port}/ok"
    urls = [found, found + "/2", "http://missing.example.test", "N/A", None]
    checked = (
        pl
        .DataFrame({"u": urls})
        .select(uc.check("u", dns_servers=[dead_server, dns_server]))
        .unnest("u")
    )
    assert checked["resolves"].to_list() == [True, True, False, False, None]
    assert checked["dns_server"].to_list() == [
        dns_server,
        dns_server,
        dns_server,
        None,
        None,
    ]


def test_the_named_server_is_for_the_final_host(
    server: MisbehavingServer, dns_server: str
) -> None:
    """After a redirect, the lookup that counts is the last one.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    dns_server : str
        Address of the local DNS server.
    """
    named = f"http://local.example.test:{server.server_port}"
    to_name = uc.check_url(
        server.url(f"/to?{named}/ok"), dns_servers=[dns_server]
    )
    to_address = uc.check_url(
        f"{named}/to?{server.url('/ok')}", dns_servers=[dns_server]
    )
    assert to_name["dns_server"] == dns_server
    assert to_address["dns_server"] is None


def test_the_system_resolver_is_named(server: MisbehavingServer) -> None:
    """Without `dns_servers`, lookups are credited to the system.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    """
    url = f"http://localhost:{server.server_port}/ok"
    assert uc.check_url(url)["dns_server"] == "system"


def test_https_dns_servers_must_prove_who_they_are(
    server: MisbehavingServer,
) -> None:
    """A server that cannot complete a TLS handshake is not believed.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server, which has no certificate.
    """
    checked = uc.check_url(
        "http://local.example.test",
        dns_servers=[f"https://127.0.0.1:{server.server_port}/dns-query"],
        connect_timeout=1,
    )
    assert checked["resolves"] is None
    assert checked["dns_server"] is None
    assert checked["error"] == "dns_server_unreachable"
    assert not server.request_counts


@pytest.mark.parametrize(
    ("written", "normalized"),
    (
        ("1.1.1.1", "1.1.1.1:53"),
        ("127.0.0.1:5353", "127.0.0.1:5353"),
        ("2606:4700::1111", "[2606:4700::1111]:53"),
        ("[::1]:5353", "[::1]:5353"),
        ("https://1.1.1.1/dns-query", "https://1.1.1.1/dns-query"),
    ),
)
def test_dns_server_forms(written: str, normalized: str) -> None:
    """Every documented way to write a server is understood.

    Parameters
    ----------
    written : str
        The server as a caller would write it.
    normalized : str
        The server as the plugin expects it.
    """
    assert _normalize_dns_server(written) == normalized


def test_proxies_are_bypassed(
    server: MisbehavingServer,
    dns_server: str,
    closed_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A proxy would use its own DNS, so it is not used.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    dns_server : str
        Address of the local DNS server.
    closed_port : int
        Where the dead proxy is said to be.
    monkeypatch : pytest.MonkeyPatch
        Sets the proxy variable.
    """
    monkeypatch.setenv("http_proxy", f"http://127.0.0.1:{closed_port}")
    url = f"http://local.example.test:{server.server_port}/ok"
    assert uc.check_url(url, dns_servers=[dns_server])["resolves"]


def test_public_only_rejects_private_addresses(
    server: MisbehavingServer, dns_server: str
) -> None:
    """Private addresses are refused whether looked up or written out.

    Parameters
    ----------
    server : MisbehavingServer
        The local test server.
    dns_server : str
        Address of the local DNS server.
    """
    for url in (
        f"http://local.example.test:{server.server_port}/ok",
        server.url("/ok"),
        "http://[::1]/",
        "http://localhost/",
    ):
        checked = uc.check_url(url, public_only=True, dns_servers=[dns_server])
        assert checked["resolves"] is False, url
        assert checked["error"] == "private_address", url
    assert not server.request_counts


@pytest.mark.parametrize(
    "dns_servers",
    (
        [],
        "1.1.1.1",
        ["dns.google"],
        ["1.1.1.1:0"],
        ["1.1.1.1:x"],
        [""],
        ["1.1.1.1/x"],
        ["https://dns.google/dns-query"],
    ),
)
def test_bad_dns_servers_are_rejected(dns_servers: Any) -> None:
    """Anything but a list of addresses raises before a query runs.

    Parameters
    ----------
    dns_servers : Any
        The bad value.
    """
    with pytest.raises(ValueError, match="dns_servers"):
        uc.check("url", dns_servers=dns_servers)
