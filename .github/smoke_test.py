"""Run real checks through an installed wheel, using only the local machine."""

import polars_urlcheck as uc

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import polars as pl


class BrowsersOnlyHandler(BaseHTTPRequestHandler):
    """Has one page for everybody, and one that only browsers may see."""

    def do_GET(self) -> None:
        """Answer according to the path and the `User-Agent`."""
        is_browser = "Mozilla" in self.headers["User-Agent"]
        browsers_only_status = 200 if is_browser else 403
        pages = {"/": 200, "/browsers-only": browsers_only_status}
        self.send_response(pages.get(self.path, 404))
        self.end_headers()

    do_HEAD = do_GET  # ruff: ignore[mixed-case-variable-in-class-scope]


server = ThreadingHTTPServer(("127.0.0.1", 0), BrowsersOnlyHandler)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}"

values = [f"{url}/", f"{url}/nope", f"{url}/browsers-only", "N/A", None]
urls = pl.DataFrame({"url": values})
found = urls.select(uc.resolves("url"))["resolves"].to_list()
assert found == [True, False, None, False, None], found

# Builds the second client, which has a TLS library of its own.
found = urls.select(uc.resolves("url", retry_as_browser=True))
assert found["resolves"].to_list() == [True, False, True, False, None], found

# Loads the TLS stack and the trust store, then fails the handshake.
assert uc.check_url(url.replace("http", "https"))["error"] == "tls"
print("ok")
