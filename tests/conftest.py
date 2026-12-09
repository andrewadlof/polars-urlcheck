"""A local web server that misbehaves on request.

The suite never leaves this machine: real sites get fixed, so they cannot
be relied on to have a redirect loop or to reject HEAD.
"""

from __future__ import annotations

import socket
import threading
import time
from collections import Counter
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import BaseRequestHandler, ThreadingUDPServer

import pytest


class MisbehavingServer(ThreadingHTTPServer):
    """Records what it was asked, and how much of it at once.

    Attributes
    ----------
    daemon_threads : bool
        Lets the tests exit while a slow reply is still pending.
    request_queue_size : int
        Connections the operating system may hold waiting.
    """

    daemon_threads: bool = True
    request_queue_size: int = 512

    def __init__(self) -> None:
        """Listen on a free loopback port with empty records."""
        super().__init__(("127.0.0.1", 0), MisbehavingHandler)
        self.base_url = f"http://127.0.0.1:{self.server_port}"
        self.lock = threading.Lock()
        self.request_counts: Counter[tuple[str, str]] = Counter()
        self.user_agents: set[str | None] = set()
        self.active_requests = 0
        self.peak_active_requests = 0

    def url(self, path: str) -> str:
        """Build the full URL for a path on this server.

        Parameters
        ----------
        path : str
            Path starting with a slash.

        Returns
        -------
        str
            The full URL.
        """
        return self.base_url + path


class MisbehavingHandler(BaseHTTPRequestHandler):
    """Answers each path with the behavior it is named after.

    Attributes
    ----------
    protocol_version : str
        HTTP version, which allows connections to be reused.
    server : MisbehavingServer
        The server that accepted the request.
    """

    protocol_version: str = "HTTP/1.1"
    server: MisbehavingServer  # ty: ignore[incompatible-mutable-override]

    def log_message(self, format: str, *args: object) -> None:
        """Keep the test output quiet.

        Parameters
        ----------
        format : str
            Ignored.
        *args : object
            Ignored.
        """

    def send_reply(self, status: int, **headers: str) -> None:
        """Send a response with no body.

        Parameters
        ----------
        status : int
            HTTP status.
        **headers : str
            Headers, with underscores in place of hyphens.
        """
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def is_browser(self) -> bool:
        """Tell whether the request claims to come from a browser.

        Returns
        -------
        bool
            Whether the `User-Agent` looks like a browser's.
        """
        return "Mozilla" in self.headers["User-Agent"]

    def handle_request(self) -> None:
        """Record the request, then answer it."""
        with self.server.lock:
            self.server.request_counts[self.command, self.path] += 1
            self.server.user_agents.add(self.headers["User-Agent"])
            self.server.active_requests += 1
            self.server.peak_active_requests = max(
                self.server.peak_active_requests, self.server.active_requests
            )
        try:
            self.respond_to_path(self.path.split("?")[0].strip("/").split("/"))
        finally:
            with self.server.lock:
                self.server.active_requests -= 1

    def respond_to_path(self, path_segments: list[str]) -> None:
        """Answer according to the requested path.

        Parameters
        ----------
        path_segments : list[str]
            The path, split on slashes.
        """
        match path_segments:
            case ["status", code]:
                self.send_reply(int(code))
            case ["hop", "0"]:
                self.send_reply(200)
            case ["hop", remaining]:
                self.send_reply(302, Location=f"/hop/{int(remaining) - 1}")
            case ["moved", code]:
                self.send_reply(int(code), Location="/ok")
            case ["to"]:
                self.send_reply(301, Location=self.path.split("?", 1)[1])
            case ["nowhere"]:
                self.send_reply(302)
            case ["loop"]:
                self.send_reply(302, Location="/loop")
            case ["cookie-wall"]:
                if "seen=1" in self.headers.get("Cookie", ""):
                    self.send_reply(200)
                else:
                    self.send_reply(
                        302, Location="/cookie-wall", Set_Cookie="seen=1"
                    )
            case ["get-only", code]:
                self.send_reply(int(code) if self.command == "HEAD" else 200)
            case ["head-hangs-up"]:
                if self.command == "HEAD":
                    self.close_connection = True
                else:
                    self.send_reply(200)
            case ["browsers-only", code, *rest]:
                answer = int(rest[0]) if rest else 200
                self.send_reply(answer if self.is_browser() else int(code))
            case ["ignores-bots"]:
                if not self.is_browser():
                    time.sleep(4)
                self.send_reply(200)
            case ["browser-cookie-wall"]:
                if not self.is_browser():
                    self.send_reply(403)
                elif "seen=1" in self.headers.get("Cookie", ""):
                    self.send_reply(200)
                else:
                    self.send_reply(
                        302, Location=self.path, Set_Cookie="seen=1"
                    )
            case ["slow", seconds, *_]:
                time.sleep(float(seconds))
                self.send_reply(200)
            case _:
                self.send_reply(200)

    do_GET = do_HEAD = handle_request  # ruff: ignore[mixed-case-variable-in-class-scope]


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep a developer's proxy from intercepting loopback requests.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Restores the environment afterwards.
    """
    for name in ("http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.upper(), raising=False)


@pytest.fixture()
def server() -> Iterator[MisbehavingServer]:
    """Run a fresh server for the duration of one test.

    Yields
    ------
    MisbehavingServer
        The running server.
    """
    with MisbehavingServer() as misbehaving_server:
        thread = threading.Thread(
            target=misbehaving_server.serve_forever,
            kwargs={"poll_interval": 0.01},
        )
        thread.start()
        yield misbehaving_server
        misbehaving_server.shutdown()
        thread.join()


class DnsHandler(BaseRequestHandler):
    """Answers DNS queries for a few names under `.example.test`."""

    def handle(self) -> None:
        """Answer one query according to the first label of its name.

        `local` is 127.0.0.1, `broken` is a server failure, `silent` gets no
        answer, and everything else does not exist.
        """
        query, reply_socket = self.request
        label_length = query[12]
        label = query[13 : 13 + label_length].lower()
        question_end = query.index(b"\0", 12) + 5
        question = query[12:question_end]
        record_type = question[-4:-2]
        if label == b"silent":
            return
        response_code = {b"local": 0, b"broken": 2}.get(label, 3)
        answer = b""
        if label == b"local" and record_type == b"\0\1":
            answer = b"\xc0\x0c\0\1\0\1\0\0\0\x3c\0\4\x7f\0\0\1"
        header = (
            query[:2]
            + bytes([0x81, 0x80 | response_code])
            + b"\0\1"
            + (b"\0\1" if answer else b"\0\0")
            + b"\0\0\0\0"
        )
        reply_socket.sendto(header + question + answer, self.client_address)


@pytest.fixture()
def dns_server() -> Iterator[str]:
    """Run a DNS server that knows names the system does not.

    Yields
    ------
    str
        Its address and port.
    """
    with ThreadingUDPServer(("127.0.0.1", 0), DnsHandler) as udp_server:
        thread = threading.Thread(
            target=udp_server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        yield f"127.0.0.1:{udp_server.server_address[1]}"
        udp_server.shutdown()
        thread.join()


@pytest.fixture()
def closed_port() -> int:
    """Find a port nothing is listening on.

    Returns
    -------
    int
        The port number.
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
