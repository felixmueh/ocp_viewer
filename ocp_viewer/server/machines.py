"""The viewers on other machines, shown in this viewer's page.

Felix works on one machine while agents show models in the live viewer of
another. That viewer listens on its own loopback only, and should: whoever
reaches it can open its files and run its projects' recipes. SSH is what
already says who may, so this server fetches the other viewer over SSH, and
the machine at the other end needs nothing but its viewer and sshd.

The page stays this server's, and only its websocket goes elsewhere: a page
opened with `?machine=NAME` dials `/?machine=NAME` here, and `relay` hands the
messages on, both ways and unread. To the other viewer that is a page of its
own registering (the last page to register is the one it sends to).

One connection is one `ssh -W`, whose standard input and output *are* the
connection. No forwarded port is opened on this machine, so there is none to
choose, to find taken, or for another user of this machine to connect to.

The page's machine switch (js/machines.js) has a websocket of its own,
`/machines`, which says which machines there are and whether their viewers
answer, and takes `add` and `remove`. The machines are a list the user keeps,
one SSH name per line in `$XDG_CONFIG_HOME/ocp_viewer/machines`. The names in
`~/.ssh/config` are only offered for it, never tried on their own: a config
also names clusters and servers that a viewer has no business logging in to.

The other viewer's models are the exception to "nothing goes through here but
messages": the page fetches them from this server (`/model?machine=NAME`),
which fetches them compressed, half the time on a home network, and keeps them
on disk, so a reload or a restart does not send them over the network again.
"""

import gzip
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from http.client import HTTPException, HTTPResponse
from pathlib import Path

import orjson
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import connect

MACHINES_FILE = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "ocp_viewer" / "machines"
SSH_CONFIG = Path.home() / ".ssh" / "config"

# The port ocpview starts a machine's live viewer on. `NAME:PORT` names another.
DEFAULT_PORT = 3940

# An SSH name as `ssh` takes it, `user@` included, and the viewer's port. Not
# starting with a dash, which `ssh` would read as an option.
NAME = re.compile(r"(?P<host>[A-Za-z0-9_.@][A-Za-z0-9_.@-]*)(?::(?P<port>\d{1,5}))?")

# The other machines' models, by the keys their viewers gave them, which name a
# content and never change it. The least recently used go beyond MODELS_BYTES.
MODELS_DIR = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ocp_viewer" / "models"
MODELS_BYTES = 3_000_000_000
# A download without a byte for this long is given up. Compressing 600 MB takes
# the other viewer some 3 s, in which none comes.
STALLED_S = 20
MODEL_KEY = re.compile(r"[0-9a-f]{32,64}")

# How often an open page's machines are asked whether their viewers answer.
CHECK_S = 30

# What a page's websocket is closed with when the other viewer cannot be
# shown (js/comms.js): try again, or not until something was done about it.
TRY_AGAIN = 4000
GIVE_UP = 4001

# What `Machines.check` finds.
READY = "ready"
NO_VIEWER = "no_viewer"
UNREACHABLE = "unreachable"
REFUSED = "refused"


class CannotReach(Exception):
    """Why the viewer on a machine cannot be shown: a state above, and a sentence for the user."""

    def __init__(self, state, text):
        super().__init__(text)
        self.state = state


class NoModels(Exception):
    """The viewer on a machine is older than `/model`."""


# ==============================================================================
# Compressing a model
# ==============================================================================

# Each piece a gzip member of its own, on a thread of its own: 186 MB in a
# second instead of four. Together they are one gzip file, which Python reads;
# browsers disagree about such files, so this is between viewers only.
GZIP_PIECE = 8_000_000


def gzipped(data):
    """`data` compressed at the fastest level: a model shrinks to less than half, and higher levels gain little."""
    pieces = [memoryview(data)[start : start + GZIP_PIECE] for start in range(0, len(data), GZIP_PIECE)]
    with ThreadPoolExecutor(4) as pool:
        return b"".join(pool.map(lambda piece: gzip.compress(piece, 1), pieces))


# ==============================================================================
# One connection over SSH
# ==============================================================================


def ssh_command(host, port):
    """The `ssh` whose standard input and output are a connection to `port` on `host`'s loopback."""
    options = {
        # Nobody is there to type a password or to accept a host key.
        "BatchMode": "yes",
        "ConnectTimeout": "5",
        # A laptop that changed its network notices within 15 s.
        "ServerAliveInterval": "5",
        "ServerAliveCountMax": "3",
    }
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        # One login serves the checks and the pages (0.05 s instead of 0.3 s
        # each). A control path of the viewer's own, whatever the user's
        # config says: his terminals would otherwise share a login that ends
        # when the viewer is stopped.
        options |= {
            "ControlMaster": "auto",
            "ControlPath": f"{runtime}/ocp_viewer-%C",
            "ControlPersist": str(4 * CHECK_S),
        }
    else:
        options["ControlPath"] = "none"
    settings = [part for key, value in options.items() for part in ("-o", f"{key}={value}")]
    return [shutil.which("ssh") or "ssh", *settings, "-W", f"127.0.0.1:{port}", "--", host]


def _why(name, said):
    """What `ssh` said, as a `CannotReach`."""
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    last = lines[-1].removeprefix("ssh: ") if lines else "no answer"
    # The login worked and nothing listens on the port: the first is what a
    # shared login says, the second a login of its own.
    if "Session open refused" in said or "open failed: connect failed" in said:
        return CannotReach(NO_VIEWER, f"no viewer is running on {name}")
    if "Permission denied" in said or "Host key verification failed" in said:
        host = name.partition(":")[0]
        return CannotReach(REFUSED, f"{name}: {last} Run `ssh {host}` in a terminal once")
    return CannotReach(UNREACHABLE, f"{name} is not reachable: {last}")


@contextmanager
def _connection(name):
    """A socket connected to the viewer on the machine `name`; `CannotReach` for whatever goes wrong with it."""
    match = NAME.fullmatch(name)
    if match is None:
        raise CannotReach(REFUSED, f"{name!r} is not an SSH name")
    # A file rather than a pipe: the shared login outlives this `ssh` and may
    # hold its standard error open, so a pipe might never end.
    with tempfile.TemporaryFile() as said:
        ours, theirs = socket.socketpair()
        with ours:
            try:
                with theirs:
                    process = subprocess.Popen(
                        ssh_command(match["host"], int(match["port"] or DEFAULT_PORT)),
                        stdin=theirs.fileno(),
                        stdout=theirs.fileno(),
                        stderr=said,
                    )
            except OSError as ex:
                raise CannotReach(REFUSED, f"cannot run ssh: {ex}") from ex
            try:
                yield ours
            except (OSError, EOFError, HTTPException, WebSocketException) as ex:
                # `ssh` ends when it cannot connect, and has said why by then.
                _finish(process, ours)
                said.seek(0)
                raise _why(name, said.read().decode("utf-8", "replace")) from ex
            finally:
                _finish(process, ours)


def _finish(process, sock):
    """End an `ssh` whose connection is done with."""
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass  # closed already
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


# ==============================================================================
# The machines
# ==============================================================================


class Machines:
    """The machines of one running viewer, and the pages that show them."""

    def __init__(self):
        # Adding and removing read and write the file.
        self._lock = threading.Lock()
        # The pages' websockets served here, for `stop`.
        self._pages = set()
        # One lock per model being fetched: whoever asks for it meanwhile
        # waits, and finds it on disk. Never emptied: a lock is a few bytes.
        self._fetching = {}

    # -- the list ---------------------------------------------------------------

    def names(self):
        """The machines in the user's file, read anew each time: he may edit it, and it is short."""
        try:
            lines = MACHINES_FILE.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        names = [line.strip() for line in lines]
        return list(dict.fromkeys(name for name in names if name and not name.startswith("#")))

    def add(self, name):
        if NAME.fullmatch(name) is None:
            raise ValueError(f"{name!r} is not an SSH name, or NAME:PORT")
        with self._lock:
            if name not in self.names():
                MACHINES_FILE.parent.mkdir(parents=True, exist_ok=True)
                text = MACHINES_FILE.read_text(encoding="utf-8") if MACHINES_FILE.exists() else ""
                if text and not text.endswith("\n"):
                    text += "\n"
                MACHINES_FILE.write_text(f"{text}{name}\n", encoding="utf-8")

    def remove(self, name):
        """Take `name` out of the file, which keeps its other lines, comments too."""
        with self._lock:
            if name in self.names():
                lines = MACHINES_FILE.read_text(encoding="utf-8").splitlines(keepends=True)
                MACHINES_FILE.write_text("".join(x for x in lines if x.strip() != name), encoding="utf-8")

    def offered(self):
        """The hosts `~/.ssh/config` names and the list does not. TODO: follow `Include`."""
        try:
            text = SSH_CONFIG.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        hosts = [
            host
            for line in text.splitlines()
            if (words := line.replace("=", " ", 1).split()) and words[0].lower() == "host"
            for host in words[1:]
            if NAME.fullmatch(host)  # no patterns: they name no machine
        ]
        names = self.names()
        return [host for host in dict.fromkeys(hosts) if host not in names]

    @staticmethod
    def _get(name, path, timeout):
        """(status, body) of a GET to the viewer on the machine `name`; `timeout` is for each piece, not the whole."""
        with _connection(name) as sock:
            sock.settimeout(timeout)
            sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii"))
            response = HTTPResponse(sock)
            response.begin()
            return response.status, response.read()

    def check(self, name):
        """(state, what to tell the user) of the viewer on the machine `name`."""
        try:
            status, page = self._get(name, "/viewer", 10)
        except CannotReach as ex:
            return ex.state, str(ex)
        if status != 200 or b'id="cad_viewer"' not in page:
            return NO_VIEWER, f"what answers on {name} is not a viewer"
        return READY, f"the viewer on {name}"

    # -- the models -------------------------------------------------------------

    def model(self, name, key):
        """The model `key` of the viewer on the machine `name`, from disk or from there; None when it has it no more."""
        if name not in self.names():
            raise CannotReach(REFUSED, f"{name} is not among your machines")
        if MODEL_KEY.fullmatch(key) is None:
            return None
        file = MODELS_DIR / f"{key}.json"
        with self._lock:
            fetching = self._fetching.setdefault(key, threading.Lock())
        with fetching:
            try:
                kept = file.read_bytes()
                file.touch()  # used now, for `_forget_models`
                return kept
            except OSError:
                pass
            path = f"/model?key={key}&gzip=1"
            try:
                status, body = self._get(name, path, STALLED_S)
            except CannotReach as ex:
                if ex.state != UNREACHABLE:
                    raise
                # Once in some ten downloads over Wi-Fi nothing came for 40 s
                # (2026-12-25, cause not found), and the next one was fine.
                status, body = self._get(name, path, STALLED_S)
            if status == 404:
                raise NoModels(f"the viewer on {name} is an older one")
            if status != 200:
                return None
            model = gzip.decompress(body)
            try:
                MODELS_DIR.mkdir(parents=True, exist_ok=True)
                part = file.with_suffix(f".{os.getpid()}.part")
                part.write_bytes(model)
                part.replace(file)
                self._forget_models()
            except OSError as ex:
                # Kept or not, the page gets it.
                print(f"Warning: cannot keep a model in {MODELS_DIR}: {ex}")
        return model

    @staticmethod
    def _forget_models():
        """Delete the least recently used models beyond `MODELS_BYTES`."""
        files = sorted(((f.stat(), f) for f in MODELS_DIR.iterdir()), key=lambda entry: entry[0].st_mtime, reverse=True)
        total = 0
        for stat, file in files:
            total += stat.st_size
            if total > MODELS_BYTES:
                file.unlink(missing_ok=True)

    # -- the page's websockets --------------------------------------------------

    @contextmanager
    def _serving(self, page):
        self._pages.add(page)
        try:
            yield
        finally:
            self._pages.discard(page)

    def stop(self):
        """Close the pages served here, whose threads would hold up the exit."""
        for page in list(self._pages):
            page.close()

    def switch(self, page):
        """Serve a page's machine switch until it closes: the machines, their states as they are found, the changes."""
        states = {}

        def tell(notice=None):
            machines = []
            for name in self.names():
                state, text = states.get(name, ("checking", f"asking {name} for its viewer"))
                machines.append({"name": name, "state": state, "text": text})
            message = {"here": socket.gethostname(), "machines": machines, "offered": self.offered(), "notice": notice}
            page.send(orjson.dumps(message).decode("utf-8"))

        def check_all():
            names = self.names()
            if not names:
                return
            # Each is told as it is found: a machine that is switched off
            # takes seconds to say so, and the others need not wait.
            with ThreadPoolExecutor(len(names)) as pool:
                checks = {pool.submit(self.check, name): name for name in names}
                for done in as_completed(checks):
                    states[checks[done]] = done.result()
                    tell()

        with self._serving(page):
            try:
                tell()
                while True:
                    check_all()
                    try:
                        message = orjson.loads(page.recv(timeout=CHECK_S))
                    except TimeoutError:
                        continue
                    notice = None
                    try:
                        if message.get("action") == "add":
                            self.add(str(message.get("name", "")).strip())
                        elif message.get("action") == "remove":
                            self.remove(message.get("name"))
                    except (ValueError, OSError) as ex:
                        notice = str(ex)
                    tell(notice)
            except ConnectionClosed:
                pass

    def relay(self, page, name):
        """Connect a page to the viewer on the machine `name` until either end closes."""
        with self._serving(page):
            if name not in self.names():
                # Only machines the user put on the list are logged in to,
                # whatever a link's address says.
                page.close(GIVE_UP, _reason(f"{name} is not among your machines"))
                return
            try:
                with _connection(name) as sock:
                    # As the server this mirrors (`create_server`): no
                    # deflating, no size limit. No ping timeout either: an
                    # answer waits behind a large model on a slow link, and
                    # `ssh` itself notices a link that is gone.
                    remote = connect(
                        "ws://127.0.0.1", sock=sock, compression=None, max_size=None, proxy=None, ping_timeout=None
                    )
                    with remote:

                        def from_page():
                            _pump(page, remote)
                            remote.close()

                        thread = threading.Thread(target=from_page, daemon=True)
                        thread.start()
                        _pump(remote, page)
                        # Does nothing when it is the page that went away.
                        page.close(TRY_AGAIN, _reason(f"the connection to {name} was closed"))
                        thread.join()
            except CannotReach as ex:
                page.close(GIVE_UP if ex.state == REFUSED else TRY_AGAIN, _reason(str(ex)))


def _pump(source, target):
    """Hand on the messages of `source` until one end is closed."""
    try:
        for message in source:
            target.send(message)
    except ConnectionClosed:
        pass


def _reason(text):
    """`text` as a websocket's close reason, which holds 123 bytes."""
    return text.encode("utf-8")[:120].decode("utf-8", "ignore")
