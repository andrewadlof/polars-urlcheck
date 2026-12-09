"""Run real checks through an installed wheel."""

import polars_urlcheck as uc
from polars_urlcheck import _internal

import http.server
import threading

import polars as pl

server = http.server.ThreadingHTTPServer(
    ("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler
)
threading.Thread(target=server.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{server.server_port}/"
urls = pl.DataFrame({"url": [url, url + "nope", "N/A", None]})
found = urls.select(uc.resolves("url"))["resolves"].to_list()
assert found == [True, False, False, None], found
# Loads the TLS stack and the trust store, then fails the handshake.
assert uc.check_url(url.replace("http", "https"))["error"] == "tls"
# Temporary: proves that BoringSSL loads, and completes a real handshake.
assert _internal.probe_browser_status(url) == 200
assert _internal.probe_browser_status("https://pypi.org/") < 500
print("ok")
