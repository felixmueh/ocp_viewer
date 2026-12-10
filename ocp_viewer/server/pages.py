"""The HTTP side of the server: the page, the files it loads, and `/`.

`websockets` serves websocket connections and offers one hook for everything
else: `process_request`, which may answer a request itself instead of handing
it on to the opening handshake. Three answers are needed - the page, the files
under `static/`, and a redirect from `/` to the page - so this module is the
whole web server, and there is no framework in front of it.
"""

#
# Copyright 2026 Bernhard Walter
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#

import email.utils
import html
import json
import mimetypes
from http import HTTPStatus
from pathlib import Path
from string import Template
from urllib.parse import urlsplit

from websockets.datastructures import Headers
from websockets.http11 import Response

ROOT = Path(__file__).parent
TEMPLATE = ROOT / "templates" / "viewer.html"
STATIC = (ROOT / "static").resolve()

# The loopback names: as a `--host` they mean the server is reachable from this
# machine only, and in a Host header they are what a browser on this machine
# (or behind an SSH forward) uses to reach it.
LOOPBACK = ("127.0.0.1", "localhost", "::1")

# The files the page cannot do without and the package does not own: copied in
# from npm by `make assets`, gitignored, and therefore absent from a wheel
# built straight from a checkout that never ran it.
COPIED_IN = (
    "js/three-cad-viewer.esm.js",
    "css/three-cad-viewer.css",
    "js/ocp-viewer-core/index.js",
)


def missing_assets():
    """The copied-in files that are not there, so a server can say so at start."""
    return [name for name in COPIED_IN if not (STATIC / name).is_file()]


def respond(viewer, request):
    """Answer a plain HTTP request, or None to let the websocket handshake run.

    The `process_request` hook, with the viewer bound. A request that asks to
    upgrade is the browser's websocket (or Python's), and is not ours - unless
    it comes from a page this server did not serve, which is refused here.
    """
    if request.headers.get("Upgrade", "").lower() == "websocket":
        if _upgrade_allowed(viewer, request.headers):
            return None
        return _response(HTTPStatus.FORBIDDEN, b"Forbidden\n", "text/plain; charset=utf-8")

    path = request.path.partition("?")[0]
    if path == "/":
        return _response(HTTPStatus.FOUND, b"", "text/plain", {"Location": "/viewer"})
    if path == "/viewer":
        return _response(HTTPStatus.OK, _page(viewer, request), "text/html; charset=utf-8")
    if path.startswith("/static/"):
        return _asset(path[len("/static/") :])
    return _response(HTTPStatus.NOT_FOUND, b"Not found\n", "text/plain; charset=utf-8")


def _upgrade_allowed(viewer, headers):
    """Whether a websocket may be opened by whoever sent these headers.

    Browsers let any page open a websocket to any address, this one included,
    and say only in the Origin header whose page it is. Without this check a
    page from anywhere could take the viewer page's place and receive the
    user's models, or send screenshots to be written to disk.

    - No Origin: not a browser. The Python clients - the core's websocket
      client, in a user's script or the agent's MCP server - send none.
    - An Origin: allowed only for the page this server served, i.e. when the
      Origin names the address the request came to (the Host header). The
      browser sets both from the address it used, so the page passes also
      behind an SSH forward to another local port. A reverse proxy passes only
      if it forwards the Host header unchanged, and, by the next rule, only to
      a server started with a `--host` other than loopback.
    - Bound to loopback, an Origin is also allowed only with a loopback name in
      Host. Otherwise a name that resolves to 127.0.0.1 (DNS rebinding) would
      make a foreign page same-origin with itself. A server started with
      another `--host` was exposed on purpose, and any name may reach it.
    """
    origins = headers.get_all("Origin")
    if len(origins) == 0:
        return True
    if len(origins) > 1:
        return False

    host = headers.get("Host", "").lower()
    if host == "" or urlsplit(origins[0].lower()).netloc != host:
        return False

    if viewer.host in LOOPBACK:
        return _hostname(host) in LOOPBACK
    return True


def _hostname(host):
    """The name in a Host header, without the port; IPv6 without its brackets."""
    if host.startswith("["):
        return host[1:].partition("]")[0]
    return host.partition(":")[0]


def _page(viewer, request):
    """The page, with this viewer's settings and the address to dial back."""
    # The websocket address is taken from the request rather than from how this
    # server was started: a browser may have reached it by a hostname that is
    # routable from where it is, and that is the address it must dial back.
    #
    # partition rather than split, because the Host header carries no port when
    # the port is the scheme's default - behind a proxy, or on 80. An empty
    # port is what comms.js already treats as "the default one".
    address, _, port = request.headers.get("Host", "").partition(":")

    # Every placeholder is a JSON literal, so the page reads a value of the
    # right type and no quoting is done by hand. Two exceptions: the reconnect
    # limit, which absent is left to comms.js's own default rather than
    # repeated here, and the title, which is HTML text in <title> rather than
    # script, so it is escaped for HTML.
    attempts = viewer.max_reconnect_attempts
    values = {
        "title": html.escape(viewer.title),
        "ws_host": json.dumps(address),
        "ws_port": json.dumps(port),
        "max_retries": "undefined" if attempts is None else json.dumps(attempts),
        "theme": json.dumps(viewer.config["theme"]),
        "tree_width": json.dumps(viewer.config["tree_width"]),
        "glass": json.dumps(viewer.config["glass"]),
        "tools": json.dumps(viewer.config["tools"]),
        "up": json.dumps(viewer.config["up"]),
        "control": json.dumps(viewer.config["control"]),
        "modifier_keys": json.dumps(viewer.config["modifier_keys"]),
    }
    # `substitute`, not `safe_substitute`: a placeholder the page names and this
    # dict does not fill is a defect, and should fail here rather than reach a
    # browser as a literal dollar sign.
    with open(TEMPLATE, encoding="utf-8") as f:
        return Template(f.read()).substitute(values).encode("utf-8")


def _asset(name):
    """A file under static/, and nothing outside it."""
    file = (STATIC / name).resolve()
    if not file.is_relative_to(STATIC) or not file.is_file():
        return _response(HTTPStatus.NOT_FOUND, b"Not found\n", "text/plain; charset=utf-8")
    content_type = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    # no-cache: revalidate on every load, so a rebuilt renderer or a bumped core
    # is what the next reload shows. The files are local and small enough for
    # that to cost nothing noticeable.
    return _response(HTTPStatus.OK, file.read_bytes(), content_type, {"Cache-Control": "no-cache"})


def _response(status, body, content_type, extra=None):
    """One HTTP/1.1 response, closing the connection after it.

    The headers `websockets` itself puts on a rejection, plus ours: it serializes
    exactly what it is given, so Content-Length is this function's to write.
    """
    headers = Headers(
        [
            ("Date", email.utils.formatdate(usegmt=True)),
            ("Connection", "close"),
            ("Content-Length", str(len(body))),
            ("Content-Type", content_type),
        ]
    )
    for key, value in (extra or {}).items():
        headers[key] = value
    return Response(status.value, status.phrase, headers, body)
