"""The HTTP side of the server: the page, the files it loads, `/` and `/go`.

`websockets` serves websocket connections and offers one hook for everything
else: `process_request`, which may answer a request itself instead of handing
it on to the opening handshake. Four answers are needed - the page, the files
under `static/`, a redirect from `/` to the page, and the tab links of `/go` -
so this module is the whole web server, and there is no framework in front of
it.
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
from urllib.parse import parse_qs, urlsplit

from websockets.datastructures import Headers
from websockets.http11 import Response

from .machines import CannotReach, NoModels, gzipped
from .recipes import BUILDING, CannotBuild, Recipe
from .scene import model_by_key
from .sockets import go_to
from .tabs import file_tab_name, tab_id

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


def respond(viewer, request, peer=None):
    """Answer a plain HTTP request, or None to let the websocket handshake run.

    The `process_request` hook, with the viewer bound. A request that asks to
    upgrade is the browser's websocket (or Python's), and is not ours - unless
    it comes from a page this server did not serve, which is refused here.
    `peer` is the client's address, for what only this machine may ask.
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
    if path == "/go":
        return _go(viewer, request)
    if path == "/model":
        return _model(viewer, request, peer)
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


def asks_for_machines(ws):
    """What a websocket asks of other machines (machines.py): None nothing, "" the machine switch, else a machine's name.

    A request for either from anywhere but this machine is closed and is no
    longer anyone's to serve: a viewer started with a `--host` other than
    loopback shows its own models to its network, but it does not log in to
    other machines, as the user, for whoever is on it. The Host rule of
    `_upgrade_allowed` for a loopback viewer holds here for every viewer.
    """
    address = urlsplit(ws.request.path)
    asked = "" if address.path == "/machines" else parse_qs(address.query).get("machine", [None])[0]
    if asked is None:
        return None
    headers = ws.request.headers
    if not _from_here(ws.remote_address) or ("Origin" in headers and not _by_loopback_name(headers)):
        ws.close(1008, "only for pages on the viewer's own machine")
        return ""
    return asked


def _from_here(peer):
    """Whether the client at the address `peer` is on this machine (or behind an SSH forward to it)."""
    return peer is not None and peer[0].removeprefix("::ffff:") in LOOPBACK


def _by_loopback_name(headers):
    """Whether the request reached this server by a loopback name, which no foreign page's (DNS rebinding) does."""
    return _hostname(headers.get("Host", "").lower()) in LOOPBACK


def _hostname(host):
    """The name in a Host header, without the port; IPv6 without its brackets."""
    if host.startswith("["):
        return host[1:].partition("]")[0]
    return host.partition(":")[0]


# ==============================================================================
# Tab links
# ==============================================================================
#
# An agent tells Felix what it showed with a link that names the tab, and the
# link must get him there, open or closed (`sockets.go_to`), without leaving a
# new viewer page behind for every link he follows: the viewer page he has open
# is the one that shows it. So `/go` is a page of its own, which closes itself
# when a viewer page is connected, and becomes the viewer page when none is.
#
# The link: `/go?project=<project>&tab=<name>` for a shown tab (no `project`
# for the project None), `/go?file=<absolute path>` for a file tab. A shown
# tab's link may also say where its scene comes from (`&from=…`, recipes.py):
# a recipe link, whose tab is built when this viewer does not hold it.


class _Link:
    """What a tab link's query names: the tab's id, its file for a file tab, and how to call it on a page."""

    def __init__(self, request):
        query = parse_qs(urlsplit(request.path).query)

        def value(key):
            # parse_qs leaves out empty values.
            values = query.get(key)
            return values[0] if values else None

        file, tab, project = value("file"), value("tab"), value("project")
        self.path = None
        self.problem = None
        # How to build the tab, for a recipe link; and whether the viewer was
        # found not to hold the tab, which is when it is built.
        self.recipe = None
        self.gone = False
        if file is not None:
            self.path = Path(file).expanduser()
            self.name = file_tab_name(self.path)
            self.described = str(self.path)
            if not self.path.is_absolute():
                # Absolute to whom? Not to the server's working folder, which
                # the agent that wrote the link knows nothing about.
                self.problem = f"a file tab's link names its file by an absolute path, not {file!r}"
        elif tab is not None:
            self.name = tab_id(project, tab)
            self.described = f"“{tab}”" if project is None else f"“{tab}” in project {project}"
            # An option's empty value says something (`transparent=`: every part).
            self.recipe = Recipe.read(parse_qs(urlsplit(request.path).query, keep_blank_values=True), project, tab)
        else:
            # Names no tab: an error for `/go`, a plain page for `/viewer`.
            self.name = None
            self.described = None

    def follow(self, viewer):
        """Put the tab on screen; None, or (HTTP status, what to tell Felix instead), and then nothing changed on
        screen."""
        if self.name is None:
            return HTTPStatus.BAD_REQUEST, "a tab link names a tab (?project=…&tab=…) or a file (?file=…)"
        if self.problem is not None:
            return HTTPStatus.BAD_REQUEST, self.problem
        reason = go_to(viewer, self.name, self.path)
        if reason is None:
            return None
        if self.path is not None:
            # A file tab that is neither open nor closed was read from its
            # path, and `FileTabs.open` says why not with the path first,
            # which names the tab.
            return HTTPStatus.NOT_FOUND, f"Cannot show the file tab: {reason}"
        self.gone = True
        return HTTPStatus.NOT_FOUND, f"No tab {self.described}: {reason}"


def _go(viewer, request):
    """`/go`: the tab on screen, then a page that closes itself, the viewer page, or why not."""
    query = urlsplit(request.path).query
    if "machine" in parse_qs(query):
        # A tab on another machine (`&machine=NAME`): the page finds it there.
        # TODO: use the page that is open already, as for a tab of this viewer.
        return _response(HTTPStatus.FOUND, b"", "text/plain", {"Location": f"/viewer?{query}"})
    link = _Link(request)
    refused = link.follow(viewer)
    if refused is not None and link.gone and link.recipe is not None:
        return _build(viewer, request, link)
    if refused is not None:
        status, why_not = refused
        return _response(status, _note_page("Not shown", why_not), "text/html; charset=utf-8")

    # A page that went away is forgotten when its socket closes (sockets.py),
    # and a send to one that did unnoticed forgets it too, which `go_to` just
    # tried: a browser still on record here is a page that shows the tab.
    if viewer.browser is None:
        return _response(HTTPStatus.FOUND, b"", "text/plain", {"Location": "/viewer"})

    # Browsers let a script close a tab it did not open only when the tab has
    # one page in its history (the HTML standard's "script-closable"): a link
    # opened in a new tab from outside the browser, as from a terminal. The
    # note is there either way: a tab that refuses to close keeps it.
    return _response(
        HTTPStatus.OK,
        _note_page("Shown", f"{link.described} is shown in your viewer; you can close this tab.", close=True),
        "text/html; charset=utf-8",
    )


# Building a tab runs a project's code, so it matters who asks. A link Felix
# follows from a document, a terminal or the address bar is his own doing, and
# builds at once. A link on another site's page could be followed by that page
# itself, without him: it gets a page with a button first, and the button is
# the same link on the viewer's own page. The browser says which it is
# (Sec-Fetch-Site: `none` for his own doing, `same-origin` for the button; a
# client that sends no such header is not a browser). A request that reached a
# loopback viewer under another host's name (DNS rebinding) builds nothing:
# to its page, the viewer is "the same origin".

# How often the page that waits for a build asks again, in seconds.
BUILD_POLL_S = 1


def _build(viewer, request, link):
    """`/go` for a recipe link whose tab the viewer does not hold: build it, say it is being built, or why not."""
    recipes, recipe = viewer.recipes, link.recipe
    state = recipes.state(link.name)
    if state is not None and state[0] != BUILDING:
        # Told once: following the link again builds again.
        recipes.forget(link.name)
        page = _note_page("Not built", f"Building {link.described} from {recipe.source} failed:", detail=state[1])
        return _response(HTTPStatus.INTERNAL_SERVER_ERROR, page, "text/html; charset=utf-8")
    if state is None:
        try:
            folder = recipes.folder(recipe)
        except CannotBuild as ex:
            status = HTTPStatus.BAD_REQUEST if ex.bad_link else HTTPStatus.NOT_FOUND
            return _response(status, _note_page("Not shown", f"No tab {link.described}: {ex}"), "text/html; charset=utf-8")
        host = request.headers.get("Host", "").lower()
        if viewer.host in LOOPBACK and _hostname(host) not in LOOPBACK:
            return _response(HTTPStatus.FORBIDDEN, b"Forbidden\n", "text/plain; charset=utf-8")
        if request.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
            page = _note_page(
                "Build?",
                f"The viewer does not hold the tab {link.described}. Its link builds it from {recipe.source}, "
                f"which runs that project's code.",
                button=("Build it", request.path),
            )
            return _response(HTTPStatus.OK, page, "text/html; charset=utf-8", {"X-Frame-Options": "DENY"})
        recipes.start(link.name, recipe, folder, show=lambda: go_to(viewer, link.name))
    page = _note_page(
        "Building",
        f"Building {link.described} from {recipe.source}. It appears in your viewer when it is built; "
        "this page follows.",
    )
    # A refresh replaces this page in the tab's history, so the page that
    # closes itself in the end is still the tab's only one (see `_go`).
    return _response(HTTPStatus.ACCEPTED, page, "text/html; charset=utf-8", {"Refresh": str(BUILD_POLL_S)})


def _note_page(title, text, close=False, detail=None, button=None):
    """A page of one sentence for Felix; `close` adds the script that closes the tab, `detail` a block of output
    under the sentence, `button` (its text, where it leads) a link to follow."""
    script = "<script>window.close();</script>" if close else ""
    more = "" if detail is None else f'<pre style="white-space: pre-wrap">{html.escape(detail)}</pre>'
    if button is not None:
        more += f'<p><a href="{html.escape(button[1], quote=True)}">{html.escape(button[0])}</a></p>'
    page = (
        "<!doctype html>\n"
        '<html><head><meta charset="utf-8"><link rel="icon" type="image/png" href="/static/icon/ocp-eye.png">'
        f"<title>{html.escape(title)}</title></head>\n"
        '<body style="font: 16px sans-serif; margin: 2em">'
        f"<p>{html.escape(text)}</p>{more}{script}</body></html>\n"
    )
    return page.encode("utf-8")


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

    # A page opened with a tab link's query goes to the tab as `/go` does
    # (minus the closing), before the page is served: it registers to find
    # the tab on screen already, and draws it once. What it cannot show, the
    # strip says (`linkNotice`).
    # A link to another machine's tab is the page's to follow, once it has that
    # machine's tabs (viewer.html).
    link = _Link(request)
    elsewhere = "machine" in parse_qs(urlsplit(request.path).query)
    refused = link.follow(viewer) if link.name is not None and not elsewhere else None
    notice = refused[1] if refused is not None else None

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
        # The tab's name comes from the address, and a `</script>` in it would
        # end the script: `<` is written as its JSON escape.
        "link_notice": json.dumps(notice).replace("<", "\\u003c"),
    }
    # `substitute`, not `safe_substitute`: a placeholder the page names and this
    # dict does not fill is a defect, and should fail here rather than reach a
    # browser as a literal dollar sign.
    with open(TEMPLATE, encoding="utf-8") as f:
        return Template(f.read()).substitute(values).encode("utf-8")


# A model by its key. The page fetches the models it does not have rather than
# getting them over its websocket: a large one takes seconds to arrive, over a
# network tens of seconds, and everything behind it on the websocket, the next
# click's answer included, would wait that long.


def _model(viewer, request, peer):
    """`/model?key=KEY`: a model's message as the page keeps it, 410 when it is gone; `&machine=NAME`: another
    machine's; `&gzip=1`: compressed, for another viewer (machines.py)."""
    query = parse_qs(urlsplit(request.path).query)
    key, machine = query.get("key", [""])[0], query.get("machine", [None])[0]
    json_type = "application/json; charset=utf-8"
    if machine is not None:
        # As `asks_for_machines`. The page's own request has no Origin.
        if not _from_here(peer) or not _by_loopback_name(request.headers):
            return _response(HTTPStatus.FORBIDDEN, b"Forbidden\n", "text/plain; charset=utf-8")
        try:
            model = viewer.machines.model(machine, key)
        except NoModels as ex:
            # Its viewer has no `/model` yet: the page asks over the websocket.
            return _response(HTTPStatus.NOT_FOUND, f"{ex}\n".encode(), "text/plain; charset=utf-8")
        except CannotReach as ex:
            return _response(HTTPStatus.BAD_GATEWAY, f"{ex}\n".encode(), "text/plain; charset=utf-8")
        if model is None:
            return _response(HTTPStatus.GONE, b"Gone\n", "text/plain; charset=utf-8")
        return _response(HTTPStatus.OK, model, json_type)
    if viewer.host in LOOPBACK and not _by_loopback_name(request.headers):
        return _response(HTTPStatus.FORBIDDEN, b"Forbidden\n", "text/plain; charset=utf-8")
    with viewer.scene_lock:
        text = model_by_key(key)
    if text is None:
        return _response(HTTPStatus.GONE, b"Gone\n", "text/plain; charset=utf-8")
    if "gzip" in query:
        return _response(HTTPStatus.OK, gzipped(text.encode("ascii")), "application/gzip")
    return _response(HTTPStatus.OK, text.encode("ascii"), json_type)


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
