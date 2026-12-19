"""The viewer's tabs kept on disk, open and closed, so a restart comes back with them.

Decided with Felix on 2026-12-16 (`.scratch/viewer-tab-links/spec.md`): agents
link him to the tabs they showed, and a link must get him there even after he
closed the tab or the viewer restarted. So every tab is kept, per port, in
`$XDG_STATE_HOME/ocp_viewer/tabs-<port>/`, outside Syncthing:

- `messages/<digest>.json`: each message as Python sent it (a model, a
  backend model, an animation), named by its content, so it is written once
  however often an index names it;
- `index.json`: everything else, small: the tabs in the strip's order, each
  with its versions (the message files, the `ui` config, a time and a name),
  the version and the tab on screen, what each project remembers, the closed
  tabs, and the recent files.

A show is often a few MB, sometimes tens, and must not wait for the disk: the
request threads only mark the state changed (`save`), and a writer thread
takes a snapshot under the scene lock - references to the messages, which are
immutable strings, so no copying - and writes it outside the lock. It writes
the messages it has not written yet, then the index atomically (written
aside, then renamed over), then deletes the message files the index no longer
names (versions dropped, closed tabs expired). Saves that arrive while it
writes are folded into its next round.

A closed tab lives only on disk: its record keeps the Tab until the writer has
written it, then only its index entry and the tab's names, which frees the
tab's memory. It is dropped 14 days after it closed. `closed_tabs` and
`take_closed` are for bringing one back (`sockets.reopen`: the page's
"Recently closed" and its `u` key).

Not kept: pins and the comparison (compare.py), which live in memory only
(TODO: the tab-links spec leaves keeping them for later), and the diff
cache, which is computed again. A file tab keeps its file's signature at its
last load, and the watcher reloads it if the file changed meanwhile
(`FileTabs.mark_restored`).

The index records a format version on each tab; a tab of another format is
dropped when the viewer starts, not shown broken.
"""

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

import hashlib
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import orjson

from .scene import IDLE_S, OnDisk, Scene
from .tabs import FILE, OTHER, FileSignature, Tab, Version, copy_of_saved_pose

STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ocp_viewer"

# The format of a stored tab. A change to what a tab entry or a message file
# holds that an older viewer would misread raises it. Not raised for a key
# added that an older viewer ignores, such as `saved_poses`: raising it would
# drop every kept tab on the update. An entry without the key reads as none.
FORMAT = 1

# How long a closed tab is kept on disk.
CLOSED_KEPT_DAYS = 14
CLOSED_KEPT_S = CLOSED_KEPT_DAYS * 24 * 3600

# The longest the store waits before it looks for expired closed tabs again.
# The wait counts monotonic time, which stands still while the computer
# sleeps, and the epoch clock that dates a closed tab does not: an hour's look
# keeps a tab that expired during a night's sleep at most an hour too long.
EXPIRY_LOOK_S = 3600


@dataclass(eq=False)
class ClosedTab:
    """A tab Felix closed: what the page lists, and where it stood, for bringing it back."""

    # The tab, whole until the writer has written it. From then on its
    # index entry `entry` and the messages on disk are the way back to its
    # versions, and `tab` keeps only what names it (`_tab_named_by`): its
    # id, project, path, what the page lists.
    tab: Tab
    # When it was closed (seconds since the epoch).
    closed_at: float
    # Its place in its project's row when it was closed.
    row: int
    # A file tab's file at its last load (`FileTabs.signature`), so a
    # reopened one is read again only if the file changed meanwhile.
    signature: FileSignature | None = None
    entry: dict | None = None

    @property
    def name(self):
        """The tab's id (`tabs.tab_id`)."""
        return self.tab.name

    def describe(self):
        """What the page's "Recently closed" lists of it (viewer.py's `tabs` message)."""
        tab = self.tab
        return {
            "id": tab.name,
            "label": tab.label(),
            "project_label": OTHER if tab.project is None else tab.project,
            "path": None if tab.path is None else str(tab.path),
        }


class TabStore:
    """The viewer's tabs on disk: restored once at start, written in the background on every change."""

    def __init__(self, viewer):
        self.viewer = viewer
        # Fixed when the viewer's port is known (`restore`), and kept: a
        # writer that outlives a test writes into the test's folder, not
        # into the STATE_DIR the test had redirected.
        self.folder = None
        # Seconds since the epoch; a test moves it on to expire closed tabs.
        self.clock = time.time
        # The closed tabs, oldest first. Under the scene lock.
        self._closed: list[ClosedTab] = []
        # The writer: whether something changed since its last snapshot, and
        # whether it runs. Under `_lock`, which `flush` waits on.
        self._lock = threading.Condition()
        self._dirty = False
        self._writer = None
        # Message digests by the message string's id, with the string held so
        # its id is not reused: hashing a 10 MB model once is enough. The
        # writer's, which `_read` fills too; an entry lost to the two at once
        # costs a hash, nothing else.
        self._digests: dict[int, tuple[str, str]] = {}
        # The message files on disk, by digest. Only the writer and `restore`.
        self._written: set[str] = set()
        # The timer that wakes the writer when the oldest closed tab expires
        # (`_expire_later`). Under `_lock`.
        self._expiry = None

    @property
    def _messages(self):
        assert self.folder is not None, "restore() first"
        return self.folder / "messages"

    @property
    def _index(self):
        assert self.folder is not None, "restore() first"
        return self.folder / "index.json"

    # ==========================================================================
    # Restoring, once when the viewer starts
    # ==========================================================================

    def restore(self):
        """Put the tabs of the last run on this port back into the viewer; before any page connects."""
        self.folder = STATE_DIR / f"tabs-{self.viewer.port}"
        try:
            index = orjson.loads(self._index.read_bytes())
        except FileNotFoundError:
            return
        except (OSError, orjson.JSONDecodeError) as ex:
            print(f"Warning: the tabs kept in {self.folder} cannot be read, starting without them: {ex}")
            return
        self._written = {path.stem for path in self._messages.glob("*.json")}
        for stray in self._messages.glob("*.tmp"):
            stray.unlink(missing_ok=True)  # a write a crash cut short

        tabs, signatures = [], {}
        for entry in index.get("tabs", []):
            tab = self._tab_from_entry(entry)
            if tab is not None:
                tabs.append(tab)
                signatures[tab.name] = entry.get("file")
        now = self.clock()
        for record in index.get("closed", []):
            entry = record.get("tab", {})
            if record.get("closed", 0) >= now - CLOSED_KEPT_S and entry.get("format") == FORMAT:
                self._closed.append(
                    ClosedTab(
                        _tab_named_by(entry),
                        record["closed"],
                        record.get("row", 0),
                        FileSignature.stored(entry.get("file")),
                        entry,
                    )
                )

        viewer = self.viewer
        with viewer.scene_lock:
            viewer.tabs.restore(
                tabs,
                index.get("active"),
                dict(index.get("project_tabs", [])),
                # Per tab since 2026-12-19; the per-project "cameras" of
                # older index files are left to lapse.
                dict(index.get("tab_cameras", [])),
            )
            viewer.recent = []
            for path, project in index.get("recent", []):
                viewer.recent.append(Path(path))
                viewer.files.projects[Path(path)] = project
            for tab in tabs:
                if tab.kind == FILE:
                    viewer.files.mark_restored(tab.path, FileSignature.stored(signatures[tab.name]))
        # Written again at once: the tabs dropped (another format, a lost
        # file) and the closed tabs expired leave the index, and their files
        # the folder.
        self.save()

    def _tab_from_entry(self, entry):
        """The Tab an index entry describes, its messages read back; None for another format or a lost file."""
        if entry.get("format") != FORMAT:
            print(f"Info: a kept tab of another format is dropped: {entry.get('id')!r}")
            return None
        try:
            versions = [
                Version(
                    scene=self._scene_from(version),
                    backend=self._read(version["backend"]),
                    time=version["time"],
                    name=version["name"],
                )
                for version in entry["versions"]
            ]
        except (OSError, KeyError, UnicodeDecodeError) as ex:
            print(f"Warning: the kept tab {entry.get('id')!r} cannot be read and is dropped: {ex!r}")
            return None
        return _tab_named_by(
            entry,
            versions=versions,
            version_index=min(max(entry["version"], 0), len(versions) - 1),
            changed=entry["changed"],
            updated=entry["updated"],
        )

    def _scene_from(self, version):
        """A version's Scene, its model left on disk until it is needed (`Scene._text`); a clear is read."""
        digest = version["model"]
        animation = self._read(version["animation"])
        annotations = self._read(version.get("annotations"))
        if not version["has_model"] or digest is None:
            return Scene.restored(self._read(digest), version["has_model"], version["ui"], animation)
        path = self._messages / f"{digest}.json"
        if not path.exists():
            raise FileNotFoundError(path)
        return Scene.restored(None, True, version["ui"], animation, file=(digest, path), annotations=annotations)

    def _read(self, digest):
        """The message stored under `digest`, or None for none."""
        if digest is None:
            return None
        message = (self._messages / f"{digest}.json").read_text("utf-8")
        # Known to be on disk under this digest: the next write need not hash it.
        self._digests[id(message)] = (message, digest)
        return message

    # ==========================================================================
    # Closed tabs
    # ==========================================================================

    def keep_closed(self, tab, row):
        """Keep `tab`, just closed at the place `row` in its project's row, on disk; under the scene lock.

        A tab that never drew anything (a file that could not be read) is
        not kept.
        """
        if all(version.scene.is_empty() for version in tab.versions):
            return
        signature = self.viewer.files.signature(tab.path) if tab.kind == FILE else None
        # A tab of this name closed before, then shown into afresh and closed
        # again before the writer dropped the old record (`_prune`): the old
        # one is gone for good.
        self._closed = [record for record in self._closed if record.name != tab.name]
        self._closed.append(ClosedTab(tab, self.clock(), row, signature))
        self.save()

    def closed_tabs(self):
        """The closed tabs still kept, most recently closed first; under the scene lock."""
        self._prune()
        return list(reversed(self._closed))

    def _prune(self):
        """Forget the closed tabs that expired, and those whose name an open tab has; under the scene lock.

        A show into a closed tab's name makes a fresh tab, and the closed one
        is dropped then, so the two never meet (the tab-links spec,
        2026-12-17); opening a closed file tab's file does the same. Dropped
        here, where every reader and the writer look, rather than at each
        place a tab is made. Their files go with the writer's next deletion.
        """
        horizon = self.clock() - CLOSED_KEPT_S
        open_tabs = self.viewer.tabs
        self._closed = [
            record for record in self._closed if record.closed_at >= horizon and record.name not in open_tabs
        ]

    def saved_poses_of_closed(self, name):
        """The configurations saved in the closed tab `name`, or None when no such tab is kept; under the scene lock."""
        self._prune()
        record = next((record for record in reversed(self._closed) if record.name == name), None)
        return None if record is None else record.tab.saved_poses

    def take_closed(self, name):
        """The closed tab `name` as a Tab again, and its old place in its project's row: (Tab, row), or None.

        Read back from disk unless the writer has not got to it yet, and
        forgotten as a closed tab. A file tab's file is watched again, as
        after a restart (`FileTabs.mark_restored`). Under the scene lock, and the
        caller puts the tab back into `Tabs` before letting go of it: until
        then its messages are named by no index, and a write would delete
        them.
        """
        self._prune()
        record = next((record for record in reversed(self._closed) if record.name == name), None)
        if record is None:
            return None
        self._closed.remove(record)
        tab = record.tab if record.entry is None else self._tab_from_entry(record.entry)
        self.save()
        if tab is not None and tab.kind == FILE:
            self.viewer.files.mark_restored(tab.path, record.signature)
        return (tab, record.row) if tab is not None else None

    # ==========================================================================
    # Writing, in the background
    # ==========================================================================

    def save(self):
        """Mark the tabs changed: the writer writes them soon, off the caller's thread."""
        with self._lock:
            self._dirty = True
            if self._writer is None:
                self._writer = threading.Thread(target=self._write_while_dirty, name="ocp-viewer-tab-store", daemon=True)
                self._writer.start()

    def flush(self, timeout=60):
        """Wait until every change saved so far is on disk; never under the scene lock, which the writer needs."""
        with self._lock:
            self._lock.wait_for(lambda: self._writer is None, timeout)

    def _write_while_dirty(self):
        # One thread per burst of changes, which ends when they are written:
        # an idle viewer has no writer thread waiting.
        while True:
            with self._lock:
                if not self._dirty or self.folder is None:
                    self._writer = None
                    self._lock.notify_all()
                    return
                self._dirty = False
            try:
                self._write(self._snapshot())
            except Exception as ex:  # noqa: BLE001 - a failed write must not stop the next one
                print(f"Warning: could not keep the tabs in {self.folder}: {ex!r}")
            self._expire_later()

    def _expire_later(self):
        """Wake the writer when the oldest closed tab expires, so that it leaves the disk then.

        The writer drops expired tabs whenever it writes, but a viewer left
        alone writes nothing: without this, a tab would stay on disk past its
        14 days until the next change.
        """
        with self.viewer.scene_lock:
            oldest = min((record.closed_at for record in self._closed), default=None)
        with self._lock:
            if self._expiry is not None:
                self._expiry.cancel()
                self._expiry = None
            if oldest is None:
                return
            due = oldest + CLOSED_KEPT_S - self.clock()
            self._expiry = threading.Timer(min(max(due, 0), EXPIRY_LOOK_S), self._expire)
            self._expiry.daemon = True
            self._expiry.start()

    def _expire(self):
        with self.viewer.scene_lock:
            horizon = self.clock() - CLOSED_KEPT_S
            expired = any(record.closed_at < horizon for record in self._closed)
        if expired:
            self.save()  # which prunes, deletes, and sets the next wake-up
        else:
            self._expire_later()  # woken early, by the hourly look

    def _snapshot(self):
        """The state to write, taken under the scene lock: index entries holding the message strings themselves."""
        viewer = self.viewer
        with viewer.scene_lock:
            tabs = viewer.tabs
            # Expired and superseded closed tabs go now; their files with the
            # next deletion.
            self._prune()
            project_tabs, cameras = tabs.remembered()
            return {
                "tabs": [_entry(tabs.get(name), viewer.files.signature(tabs.get(name).path)) for name in tabs.names()],
                "active": tabs.active,
                "project_tabs": list(project_tabs.items()),
                "tab_cameras": list(cameras.items()),
                # (record, entry): a closed tab not written yet has its entry made from its Tab now.
                "closed": [
                    (record, _entry(record.tab, record.signature) if record.entry is None else record.entry)
                    for record in self._closed
                ],
                "recent": [[str(path), viewer.files.projects.get(path)] for path in viewer.recent],
            }

    def _write(self, snapshot):
        self._messages.mkdir(parents=True, exist_ok=True)

        # The messages first, so that an index on disk never names a missing one.
        open_messages = {}
        for entry in snapshot["tabs"]:
            self._store_messages(entry, open_messages)
        newly_closed = [(record, entry) for record, entry in snapshot["closed"] if record.entry is None]
        for _record, entry in newly_closed:
            self._store_messages(entry, {})

        index = {
            "format": FORMAT,
            "tabs": snapshot["tabs"],
            "active": snapshot["active"],
            "project_tabs": snapshot["project_tabs"],
            "tab_cameras": snapshot["tab_cameras"],
            "closed": [
                {"closed": record.closed_at, "row": record.row, "tab": entry} for record, entry in snapshot["closed"]
            ],
            "recent": snapshot["recent"],
        }
        _write_file(self._index, orjson.dumps(index))

        # A closed tab written is on disk only from now on: its versions, and
        # with them its messages, are let go. An open tab's models are on disk
        # too, so they may leave memory while unused (`unload_idle`).
        with self.viewer.scene_lock:
            for record, entry in newly_closed:
                record.entry, record.tab = entry, _tab_named_by(entry)
            for scene in self._open_scenes():
                text = scene.stored()[0]
                known = open_messages.get(id(text))
                if known is not None and known[0] is text:
                    scene.on_disk(text, known[1], self._messages / f"{known[1]}.json")
        self._digests = open_messages

        # The message files this index names no more: dropped versions and
        # expired closed tabs. A closed tab taken back since the snapshot is
        # named by it still, and by the next index as an open tab.
        named = {digest for entry in index["tabs"] for digest in _digests_of(entry)}
        named |= {digest for record in index["closed"] for digest in _digests_of(record["tab"])}
        for digest in self._written - named:
            (self._messages / f"{digest}.json").unlink(missing_ok=True)
        self._written &= named

    def _open_scenes(self):
        """Every version's Scene of the open tabs; under the scene lock."""
        tabs = self.viewer.tabs
        return [version.scene for name in tabs.names() for version in tabs.get(name).versions]

    def unload_idle(self, idle_s=IDLE_S):
        """Let go of the models that are on disk and were not needed for `idle_s` seconds; how many.

        The writer's map of message strings holds them too, so a write follows,
        which leaves them out of it (they are `OnDisk` now); a model needed
        again is read back from its file (`Scene._text`).
        """
        since = time.monotonic() - idle_s
        with self.viewer.scene_lock:
            unloaded = sum(scene.unload(since) for scene in self._open_scenes())
        if unloaded:
            self.save()
        return unloaded

    def sweep_idle(self, every_s=60):
        """Call `unload_idle` every `every_s` seconds from now on, on a daemon timer."""

        def tick():
            try:
                self.unload_idle()
            except Exception as ex:  # noqa: BLE001 - the sweep must keep running
                print(f"Warning: could not unload idle models: {ex!r}")
            self.sweep_idle(every_s)

        timer = threading.Timer(every_s, tick)
        timer.daemon = True
        timer.start()

    def _store_messages(self, entry, digests):
        """Write the entry's messages not on disk yet and put their digests in their place.

        `digests` collects id -> (message, digest) of the messages seen.
        """
        for version in entry["versions"]:
            for key in MESSAGE_KEYS:
                message = version.get(key)
                if message is None:
                    continue
                if isinstance(message, OnDisk):
                    # Unloaded from memory (`Scene.unload`): on disk already.
                    version[key] = message.digest
                    continue
                known = self._digests.get(id(message))
                if known is not None and known[0] is message:
                    digest = known[1]
                else:
                    data = message.encode("utf-8")
                    digest = hashlib.blake2b(data, digest_size=16).hexdigest()
                    if digest not in self._written:
                        _write_file(self._messages / f"{digest}.json", data)
                        self._written.add(digest)
                digests[id(message)] = (message, digest)
                version[key] = digest


# The keys of a version's entry that name a message file.
MESSAGE_KEYS = ("model", "animation", "backend", "annotations")


def _entry(tab, signature):
    """The index entry of `tab`, with the message strings where their digests will go; under the scene lock."""
    versions = []
    for version in tab.versions:
        base, has_model, ui, animation = version.scene.stored()
        versions.append(
            {
                "model": base,
                "has_model": has_model,
                "ui": ui,
                "animation": animation,
                # The annotations an agent put in place of the model's own
                # (`ocp_viewer.annotate`); an index from before has none.
                "annotations": version.scene.annotations,
                "backend": version.backend,
                "time": version.time,
                "name": version.name,
            }
        )
    return {
        "format": FORMAT,
        "id": tab.name,
        "kind": tab.kind,
        "path": None if tab.path is None else str(tab.path),
        "project": tab.project,
        "shown_as": tab.shown_as,
        "versions": versions,
        "version": tab.version_index,
        "changed": tab.changed,
        "updated": tab.updated,
        # A file tab's file at its last load (a FileSignature, as a list),
        # which tells whether it changed while the viewer was not running.
        "file": None if signature is None else list(signature),
        # The configurations Felix saved (`Tab.saved_poses`), copied: the
        # writer encodes them outside the scene lock. The pose he left the
        # tab in (`Tab.current_pose`) is not kept: it is for a script that
        # follows him now.
        "saved_poses": [copy_of_saved_pose(pose) for pose in tab.saved_poses],
    }


def _digests_of(entry):
    return [version[key] for version in entry["versions"] for key in MESSAGE_KEYS if version.get(key) is not None]


def _tab_named_by(entry, **contents):
    """The Tab an index entry names, holding `contents` (its versions and the rest), or no model at all."""
    path = entry["path"]
    return Tab(
        entry["id"],
        kind=entry["kind"],
        path=Path(path) if path is not None else None,
        project=entry["project"],
        shown_as=entry["shown_as"],
        # Kept also on a closed tab's light record: a show into its name
        # takes them over (sockets.py, `_model`). Copied for the `choices`
        # that one written before there were choices lacks.
        saved_poses=[copy_of_saved_pose(pose) for pose in entry.get("saved_poses", [])],
        **contents,
    )


def _write_file(path, data):
    """Write `data` to `path` atomically: aside, then renamed over, so a crash leaves the old file or the new."""
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
