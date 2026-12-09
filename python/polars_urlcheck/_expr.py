"""Polars expression wrappers around the compiled plugin.

`check` does the work. The single-field expressions are `check` followed by a
struct field access, rather than plugin calls of their own, so that asking for
several fields of the same column lets Polars recognize the shared
subexpression and send the requests once.
"""

from __future__ import annotations

from polars_urlcheck._internal import __version__, check_single_url

import ipaddress
import math
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TypedDict
from urllib.parse import urlsplit

from polars.plugins import register_plugin_function

if TYPE_CHECKING:
    from collections.abc import Sequence

    import polars as pl
    from polars._typing import IntoExprColumn
    from typing_extensions import Unpack

# The compiled plugin lives alongside this module.
_PLUGIN_PATH = Path(__file__).parent

_LARGEST_COUNT = 2**32 - 1

#: Sent as `User-Agent` unless told otherwise.
DEFAULT_USER_AGENT = f"polars-urlcheck/{__version__}"


#: Asked by `public_only` unless `dns_servers` is given: Cloudflare and Google.
#: Over HTTPS, because many networks intercept ordinary DNS queries.
PUBLIC_DNS_SERVERS = (
    "https://1.1.1.1/dns-query",
    "https://8.8.8.8/dns-query",
)


class CheckOptions(TypedDict, total=False):
    """Keyword arguments of `check`, shared by everything built on it.

    Attributes
    ----------
    method : Literal["auto", "head", "get"]
        HTTP method to use.
    default_scheme : Literal["https", "http"] | None
        Scheme for values without one.
    timeout : float
        Seconds allowed for each request.
    connect_timeout : float
        Seconds allowed for connecting.
    max_redirects : int
        Redirects to follow before giving up.
    max_concurrent_requests : int
        Requests in flight at once.
    max_requests_per_host : int
        Requests in flight at once to one host.
    user_agent : str
        `User-Agent` header.
    dns_servers : Sequence[str] | None
        DNS servers to ask instead of the system's.
    public_only : bool
        Whether to accept only what the public internet can reach.
    retry_as_browser : bool
        Whether to ask again as a browser when a site turns the plugin away.
    """

    method: Literal["auto", "head", "get"]
    default_scheme: Literal["https", "http"] | None
    timeout: float
    connect_timeout: float
    max_redirects: int
    max_concurrent_requests: int
    max_requests_per_host: int
    user_agent: str
    dns_servers: Sequence[str] | None
    public_only: bool
    retry_as_browser: bool


class CheckResult(TypedDict):
    """What `check_url` returns, with the same fields as the `check` struct.

    Attributes
    ----------
    valid : bool
        Whether the value is an `http(s)` URL.
    resolves : bool | None
        Whether the chain ended in a status below 400, or `None` if the check
        could not tell.
    status : int | None
        The last HTTP status.
    redirected : bool | None
        Whether `final_url` differs from the URL requested.
    redirect_count : int | None
        Redirects encountered.
    final_url : str | None
        The last URL in the chain.
    dns_server : str | None
        The DNS server that answered for the host in `final_url`.
    used_browser : bool | None
        Whether the result came from asking again as a browser.
    error : str | None
        What went wrong, or `None` if the URL resolves.
    """

    valid: bool
    resolves: bool | None
    status: int | None
    redirected: bool | None
    redirect_count: int | None
    final_url: str | None
    dns_server: str | None
    used_browser: bool | None
    error: str | None


def _normalize_dns_server(server: str) -> str:
    """Validate a DNS server and write it the way the plugin expects.

    Parameters
    ----------
    server : str
        IP address with an optional port, or a DNS over HTTPS URL whose host
        is an IP address. An IPv6 address with a port needs brackets.

    Returns
    -------
    str
        `address:port`, or the URL unchanged.

    Raises
    ------
    ValueError
        If the server is neither of those.
    """
    uses_https = server.startswith("https://")
    try:
        # A bare IPv6 address is the one form whose colons are not a port.
        if server.count(":") > 1 and not uses_https and "[" not in server:
            server = f"[{server}]"
        parts = urlsplit(server if uses_https else f"//{server}")
        address = ipaddress.ip_address(parts.hostname or "")
        port = 53 if parts.port is None else parts.port
        if port == 0 or (parts.path and not uses_https):
            raise ValueError(server)
    except ValueError:
        raise ValueError(
            "dns_servers must look like '1.1.1.1', '127.0.0.1:5353' or "
            f"'https://1.1.1.1/dns-query', not {server!r}"
        ) from None
    if uses_https:
        return server
    host = f"[{address}]" if address.version == 6 else str(address)
    return f"{host}:{port}"


def _validate_options(options: CheckOptions) -> CheckOptions:
    """Fill in defaults and reject values the plugin cannot use.

    Parameters
    ----------
    options : CheckOptions
        Options as the caller gave them.

    Returns
    -------
    CheckOptions
        A complete set of options.

    Raises
    ------
    TypeError
        If an option does not exist.
    ValueError
        If an option is out of range.
    """
    complete_options: CheckOptions = {
        "method": "auto",
        "default_scheme": "https",
        "timeout": 10.0,
        "connect_timeout": 5.0,
        "max_redirects": 10,
        "max_concurrent_requests": 64,
        "max_requests_per_host": 4,
        "user_agent": DEFAULT_USER_AGENT,
        "dns_servers": None,
        "public_only": False,
        "retry_as_browser": False,
    }
    if unknown_names := options.keys() - complete_options.keys():
        raise TypeError(f"unexpected options: {sorted(unknown_names)}")
    complete_options.update(options)

    if complete_options["method"] not in {"auto", "head", "get"}:
        raise ValueError(
            "method must be 'auto', 'head' or 'get', "
            f"not {complete_options['method']!r}"
        )
    if complete_options["default_scheme"] not in {"https", "http", None}:
        raise ValueError(
            "default_scheme must be 'https', 'http' or None, "
            f"not {complete_options['default_scheme']!r}"
        )
    for name in ("timeout", "connect_timeout"):
        if not (
            math.isfinite(complete_options[name])
            and complete_options[name] > 0
        ):
            raise ValueError(f"{name} must be a positive number of seconds")
        complete_options[name] = float(complete_options[name])
    for name, minimum in (
        ("max_redirects", 0),
        ("max_concurrent_requests", 1),
        ("max_requests_per_host", 1),
    ):
        if not minimum <= complete_options[name] <= _LARGEST_COUNT:
            raise ValueError(f"{name} must be at minimum {minimum}")

    dns_servers = complete_options["dns_servers"]
    if dns_servers is None and complete_options["public_only"]:
        dns_servers = PUBLIC_DNS_SERVERS
    if dns_servers is not None:
        if isinstance(dns_servers, str) or not dns_servers:
            raise ValueError("dns_servers must be a non-empty list")
        complete_options["dns_servers"] = [
            _normalize_dns_server(server) for server in dns_servers
        ]
    return complete_options


def check(expr: IntoExprColumn, **options: Unpack[CheckOptions]) -> pl.Expr:
    """Request each URL and report whether it resolves and where it leads.

    **This sends network requests**, one set per distinct URL each time the
    expression is evaluated. Collect the result before reusing it.

    Parameters
    ----------
    expr : IntoExprColumn
        String column of URLs.
    **options : Unpack[CheckOptions]
        Any of the following.

        - `method` (default `"auto"`): `"head"`, `"get"`, or `"auto"` to try
          HEAD and fall back to GET if it fails. Bodies are never downloaded.
        - `default_scheme` (default `"https"`): scheme for values without
          one, such as `example.com`. `None` makes those invalid.
        - `timeout` (default `10.0`): seconds allowed for each request. A
          redirect chain is several requests.
        - `connect_timeout` (default `5.0`): seconds of that allowed for DNS,
          TCP and TLS.
        - `max_redirects` (default `10`): redirects to follow before giving
          up. `0` reports the first redirect without following it.
        - `max_concurrent_requests` (default `64`): requests in flight at once.
        - `max_requests_per_host` (default `4`): requests in flight at once
          to one host.
        - `user_agent` (default `"polars-urlcheck/<version>"`): `User-Agent`
          header.
        - `dns_servers` (default `None`): DNS servers to ask, as IP addresses
          or DNS over HTTPS URLs such as `"https://9.9.9.9/dns-query"`. The
          system's DNS settings, hosts file and proxies are then ignored. Later
          servers are asked only when earlier ones do not answer.
        - `public_only` (default `False`): check what the public would see.
          Asks Cloudflare and Google over HTTPS unless `dns_servers` is
          given, and rejects private addresses.
        - `retry_as_browser` (default `False`): when `error` would be
          `blocked` or `timeout`, ask again while imitating Chrome, without
          `user_agent`. Never after a 429. Some sites forbid this.

    Returns
    -------
    pl.Expr
        Struct, all fields null where the input is null, of:

        - `valid` (Boolean): the value is an `http(s)` URL.
        - `resolves` (Boolean): the chain ended in a status below 400. Null
          if the check could not tell, which is when `error` is `blocked`,
          `timeout`, `dns_server_unreachable` or `too_many_open_files`.
        - `status` (UInt32): the last HTTP status, or null if the last
          request got no response.
        - `redirected` (Boolean): `final_url` differs from the URL requested.
        - `redirect_count` (UInt32): redirects encountered.
        - `final_url` (String): the last URL in the chain, even when that is
          the one that failed. Null if not `valid`.
        - `dns_server` (String): the entry of `dns_servers` that answered for
          the host in `final_url`, or `system`. Null if none answered or no
          lookup was needed.
        - `used_browser` (Boolean): the result came from `retry_as_browser`.
          Null if not `valid`.
        - `error` (String): null exactly when `resolves` is true, otherwise
          one of `invalid_url`, `dns`, `dns_server_unreachable`,
          `private_address`, `connect`, `tls`, `timeout`, `protocol`,
          `blocked`, `http_error`, `bad_redirect`, `too_many_redirects` or
          `too_many_open_files`.
    """
    return register_plugin_function(
        plugin_path=_PLUGIN_PATH,
        function_name="url_check",
        args=[expr],
        kwargs=dict(_validate_options(options)),
        is_elementwise=True,
    )


def resolves(expr: IntoExprColumn, **options: Unpack[CheckOptions]) -> pl.Expr:
    """Whether each URL resolves.

    Sends requests, as described in `check`.

    Parameters
    ----------
    expr : IntoExprColumn
        String column of URLs.
    **options : Unpack[CheckOptions]
        As for `check`.

    Returns
    -------
    pl.Expr
        Boolean column named `resolves`.
    """
    return check(expr, **options).struct.field("resolves")


def status(expr: IntoExprColumn, **options: Unpack[CheckOptions]) -> pl.Expr:
    """Get the last HTTP status for each URL.

    Sends requests, as described in `check`.

    Parameters
    ----------
    expr : IntoExprColumn
        String column of URLs.
    **options : Unpack[CheckOptions]
        As for `check`.

    Returns
    -------
    pl.Expr
        UInt32 column named `status`.
    """
    return check(expr, **options).struct.field("status")


def redirected(
    expr: IntoExprColumn, **options: Unpack[CheckOptions]
) -> pl.Expr:
    """Whether each URL leads to a different one.

    Sends requests, as described in `check`.

    Parameters
    ----------
    expr : IntoExprColumn
        String column of URLs.
    **options : Unpack[CheckOptions]
        As for `check`.

    Returns
    -------
    pl.Expr
        Boolean column named `redirected`.
    """
    return check(expr, **options).struct.field("redirected")


def final_url(
    expr: IntoExprColumn, **options: Unpack[CheckOptions]
) -> pl.Expr:
    """Where each URL ends up.

    Sends requests, as described in `check`.

    Parameters
    ----------
    expr : IntoExprColumn
        String column of URLs.
    **options : Unpack[CheckOptions]
        As for `check`.

    Returns
    -------
    pl.Expr
        String column named `final_url`.
    """
    return check(expr, **options).struct.field("final_url")


def is_valid(
    expr: IntoExprColumn,
    *,
    default_scheme: Literal["https", "http"] | None = "https",
) -> pl.Expr:
    """Whether each value is an `http(s)` URL, without requesting it.

    Parameters
    ----------
    expr : IntoExprColumn
        String column of URLs.
    default_scheme : Literal["https", "http"] | None, default "https"
        Scheme for values without one. `None` makes those invalid.

    Returns
    -------
    pl.Expr
        Boolean column, named after the input.
    """
    options = _validate_options({"default_scheme": default_scheme})
    return register_plugin_function(
        plugin_path=_PLUGIN_PATH,
        function_name="url_is_valid",
        args=[expr],
        kwargs={"default_scheme": options["default_scheme"]},
        is_elementwise=True,
    )


def check_url(url: str, **options: Unpack[CheckOptions]) -> CheckResult:
    """Check a single URL, outside a DataFrame.

    Parameters
    ----------
    url : str
        The URL.
    **options : Unpack[CheckOptions]
        As for `check`.

    Returns
    -------
    CheckResult
        Dictionary with the same fields as the `check` struct.
    """
    return check_single_url(url, **_validate_options(options))
