"""The scene of one tab, kept for a page that connects or switches to it later.

The server used to relay and forget: a model shown while no page was connected
was dropped, and a page that connected afterwards - a first open, a reload, a
second tab - drew the logo until the next `show()`. A `Scene` is what such a
page is owed: the messages that put the current picture on screen, replayed to
it when it registers.

Only the last scene is kept, never a history, so memory stays at one model:

- a model (`D`, type `data`) starts a new scene and drops everything before it;
- a clear (`D`, type `clear`) is a scene of its own, so a cleared viewer stays
  cleared on reload instead of coming back with the logo;
- the `ui` configs (`S`) after the model are kept as one config, each key with
  its last value;
- an animation (`D`, type `animation`) after the model is kept, the last one.

Annotations (dims, labels, highlights, caption) travel inside the model message,
and so does the view the show asked for (camera, clipping, tab), so they need
nothing of their own here; except that an agent may replace them alone
(`ocp_viewer.annotate`), with an `annotations` message kept after the model,
the last one, as an animation is.

The messages are kept as the strings Python sent: the page gets exactly the
bytes it would have got, and nothing is re-encoded unless it has to change (see
`_for_a_new_page`). They are decoded once, to learn their type; a model's JSON
is mostly base64 strings, which decode at memory speed.

Not kept, deliberately: screenshots and the backend's answers, which are
questions and answers rather than scene, and the page's own changes (a camera
the user turned, a part hidden in the tree): those are the page's, and a replay
shows what the last `show()` would have shown, not what the last page showed.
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

import codecs
import time
import uuid
import weakref
from dataclasses import dataclass

import orjson

# The camera modes that carry the page's previous camera over to the new model.
# A page that connects later has no previous camera but the logo's.
CARRY_OVER_CAMERA = ("keep", "center")


# How long a model kept on disk stays in memory unused (`Scene.unload`).
IDLE_S = 300


@dataclass(frozen=True)
class OnDisk:
    """What `Scene.stored` gives for a model that is only on disk: the digest it is kept under (tab_store.py)."""

    digest: str


# Every scene with a model, by its key, for a page that asks for the model a
# `model_ref` named (`Scene.page_messages`, `model_by_key`). Weak: a scene a tab
# dropped is gone from here too, and the page is told so.
_by_key = weakref.WeakValueDictionary()


def model_by_key(key):
    """The model message of the scene whose model is `key`, or None when no such scene is left."""
    scene = _by_key.get(key) if isinstance(key, str) else None
    if scene is None or not scene._has_model or scene._key != key:
        return None
    # Escaped once: a model kept from before the server did it (on disk, from
    # an older viewer) would be escaped again on every send.
    return scene._text()


def keyed(key):
    """The message that says the next one is the model `key`: what the page caches it under."""
    return orjson.dumps({"type": "model_key", "key": key}).decode("utf-8")


class Scene:
    """What a page that connects now must be sent, as the messages that draw it."""

    def __init__(self):
        # The model message as a new page needs it, or the last clear; None
        # while nothing has been shown since the viewer started.
        self._base = None
        self._has_model = False
        # A name for the model in `_base`, new with every model, under which a
        # page keeps it (`page_messages`); and the model's config, decoded,
        # None until needed.
        self._key = None
        self._config = None
        # Where the model is on disk, once the tab store wrote it: (digest,
        # path). With it, `_base` may be None, the model unloaded while unused
        # (`unload`), and read back when it is needed (`_text`).
        self._file = None
        # When the model's text was last needed (time.monotonic()).
        self._used = time.monotonic()
        # Config keys set by `ui` messages since the model, in the order they
        # were last set, so a replay applies them in the order that won.
        self._ui = {}
        self._animation = None
        # The last `annotations` message since the model: they replace the
        # model's own, which stays as it was shown (and cached by the page).
        self._annotations = None

    def take_data(self, payload, message=None):
        """Keep a `D` message if it changes the scene; whether it was kept.

        `message` is the payload decoded, for a caller that already decoded it.
        """
        if message is None:
            message = _decode(payload)
        kind = message.get("type") if isinstance(message, dict) else None

        if kind == "data":
            # The page draws a model only when it has parts and ignores any
            # other `data` message, so such a message must not replace the
            # model the page still shows.
            data = message.get("data")
            shapes = data.get("shapes") if isinstance(data, dict) else None
            if not (isinstance(shapes, dict) and shapes.get("parts")):
                return False
            self._base = _for_a_new_page(payload, message)
            self._file = None
            self._used = time.monotonic()
            self._has_model = True
            self._new_key(_new_page_config(message.get("config")))
            self._ui = {}
            self._animation = None
            self._annotations = None
            return True

        if kind == "clear":
            self._base = payload
            self._file = None
            self._has_model = False
            self._key = self._config = None
            self._ui = {}
            self._animation = None
            self._annotations = None
            return True

        if kind == "animation" and self._has_model:
            self._animation = payload
            return True
        if kind == "annotations" and self._has_model:
            self._annotations = payload
            return True
        return False

    def take_config(self, payload, message=None):
        """Keep an `S` message's settings if there is a model to apply them to; whether it was kept.

        The page refuses a `ui` config while the logo or nothing is on screen,
        so one sent then has no part in the scene.
        """
        if message is None:
            message = _decode(payload)
        if not (self._has_model and isinstance(message, dict) and message.get("type") == "ui"):
            return False
        for key, value in (message.get("config") or {}).items():
            # Moved to the end, so a selection made after a clearSelection is
            # replayed after it too.
            self._ui.pop(key, None)
            self._ui[key] = value
        return True

    def _new_key(self, config=None, key=None):
        self._key = key or uuid.uuid4().hex
        self._config = config
        _by_key[self._key] = self

    def _text(self):
        """The model message, or the clear, read back from disk if it was unloaded; None for an empty scene."""
        if self._base is None and self._file is not None:
            # Escaped as a model that arrives now is: one kept by an older
            # viewer may hold raw characters beyond ASCII. Then it differs from
            # the file, which the store writes again, escaped.
            self._base = ascii_json(self._file[1].read_text("utf-8"))
        self._used = time.monotonic()
        return self._base

    def is_empty(self):
        """Whether nothing was ever shown in this scene: `messages()` is empty, without reading a model back."""
        return self._base is None and self._file is None

    def on_disk(self, text, digest, path):
        """The tab store wrote `text` under `digest` to `path`: if that is still this scene's model, it may be unloaded."""
        if self._base is text and self._has_model:
            self._file = (digest, path)

    def unload(self, idle_since):
        """Let go of the model's text if it is on disk and was not needed since `idle_since`; whether it did."""
        if self._base is None or self._file is None or self._used >= idle_since:
            return False
        self._base = None
        return True

    @property
    def key(self):
        """The name of the model on screen in this scene, None without a model."""
        return self._key if self._has_model else None

    @property
    def annotations(self):
        """The `annotations` message that replaced the model's own, or None; for the tab store."""
        return self._annotations

    def stored(self):
        """What the scene is made of, for keeping it on disk (tab_store.py): (model or clear, has_model, ui, animation).

        The messages as kept, the `ui` config as a copy; a model only on disk
        as `OnDisk`, so writing the tabs does not read it back.
        """
        base = OnDisk(self._file[0]) if self._base is None and self._file is not None else self._base
        return base, self._has_model, dict(self._ui), self._animation

    @classmethod
    def restored(cls, base, has_model, ui, animation, file=None, annotations=None):
        """The scene `stored` described, back from disk.

        `file`, (digest, path), is where the model is: it is then read when
        first needed, and `base` is None. `annotations`: the message that
        replaced the model's own (`annotations`).
        """
        scene = cls()
        scene._base, scene._has_model, scene._ui, scene._animation = base, has_model, dict(ui), animation
        scene._annotations = annotations if has_model else None
        if has_model and file is not None:
            scene._file = file
        if has_model and (base is not None or file is not None):
            # Named after its content, so pages and other machines that kept
            # it still have it after a restart; two scenes with the same
            # content need two names, since a name leads to one scene.
            digest = None if file is None else file[0]
            scene._new_key(key=None if digest in _by_key else digest)
        return scene

    def model(self):
        """The model message decoded, or None while the scene is cleared or empty.

        For the comparison (compare.py), which composes several tabs' models
        into one; decoded on each call, since it caches what it composes.
        """
        return orjson.loads(self._text()) if self._has_model and not self.is_empty() else None

    def page_messages(self, camera=None):
        """The messages that draw this scene for a page that keeps models (`messages` for `camera`).

        The model goes as a `model_ref`: its key and the config to draw it
        with, a few hundred bytes. A page that has the model draws it from
        memory, a version step in a fraction of the time; one that has not
        fetches it by its key (pages.py, `/model`; `model_by_key`).
        """
        if self.is_empty():
            return []
        if not self._has_model:
            return [self._base]
        config = self._model_config()
        if camera is not None:
            config = _camera_config(config, camera)
        replay = [orjson.dumps({"type": "model_ref", "key": self._key, "config": config}).decode("utf-8")]
        return replay + self._after_model()

    def _model_config(self):
        if self._config is None:
            self._config = orjson.loads(self._text()).get("config") or {}
        return self._config

    def _after_model(self):
        replay = []
        if self._ui:
            replay.append(orjson.dumps({"type": "ui", "config": self._ui}).decode("utf-8"))
        if self._animation is not None:
            replay.append(self._animation)
        if self._annotations is not None:
            replay.append(self._annotations)
        # TODO: a `set_relative_time` command after the animation is not kept,
        # so a replayed animation starts from its beginning.
        return replay

    def messages(self, camera=None):
        """The messages that draw this scene, in order.

        `camera` says where the page's camera goes:

        - None, for a page that has just registered, or that switches to a
          project it has not shown before: the camera the show asked for;
        - `KEEP`, for a page that switches from another tab of the same
          project: it keeps its camera, so flipping between two versions of a
          model shows what changed;
        - a camera (`CAMERA_KEYS` and their values), for a page returning to a
          project: the camera it had when it left.
        """
        if self.is_empty():
            return []
        base = self._text()
        if camera is not None and self._has_model:
            base = _with_camera(base, camera)
        return [base] + self._after_model()


# The model config's camera keys: where a show put the camera. A switch drops
# them along with the mode, so the page's camera stays where it is or goes
# where it was.
CAMERA_KEYS = ("position", "quaternion", "target", "zoom")

# `Scene.messages(camera=KEEP)`: the page keeps the camera it has.
KEEP = "keep"


def _with_camera(payload, camera):
    """The model message with `camera` in place of the one the show set: `KEEP`, or a camera to go to."""
    message = orjson.loads(payload)
    return orjson.dumps({**message, "config": _camera_config(message.get("config", {}), camera)}).decode("utf-8")


def _camera_config(config, camera):
    """`config` with `camera` in place of the one the show set: `KEEP`, or a camera to go to."""
    config = {key: value for key, value in config.items() if key not in CAMERA_KEYS}
    if camera == KEEP:
        config["resetCamera"] = "keep"
    else:
        # A reset with the camera given: the renderer takes it as it is,
        # rather than carrying over the direction of the camera before.
        config.update({key: camera[key] for key in CAMERA_KEYS if key in camera})
        config["resetCamera"] = "reset"
    return config


def _json_escape(error):
    """A codec error handler: the characters ASCII cannot encode, as JSON's `\\uXXXX` escapes."""
    escaped = []
    for char in error.object[error.start : error.end]:
        code = ord(char)
        if code > 0xFFFF:
            code -= 0x10000
            escaped.append(f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}")
        else:
            escaped.append(f"\\u{code:04x}")
    return "".join(escaped), error.end


codecs.register_error("ocp_viewer.json_escape", _json_escape)


def ascii_json(payload):
    """`payload`, JSON text, with every character beyond ASCII written as a `\\uXXXX` escape.

    The same JSON. A browser keeps a string with any character beyond Latin-1
    as two bytes a character, and one beyond ASCII slows its websocket's
    decoding: a model of 78 MB whose version name had a `°` took 2.5x as long
    to arrive and twice as long to parse. Python's own names travel in the
    model (`new_version="up-light -70°"`), and orjson writes them raw. Outside
    JSON's strings there are no such characters, so escaping them all is safe.
    `str.isascii` is constant time, so an ASCII payload costs nothing; the
    encoder runs over ASCII in C (78 MB: 150 ms, where a regex took 1.1 s).
    """
    if payload.isascii():
        return payload
    return payload.encode("ascii", "ocp_viewer.json_escape").decode("ascii")


def _decode(payload):
    try:
        return orjson.loads(payload)
    except orjson.JSONDecodeError:
        return None


def _new_page_config(config):
    """The config of the model `_for_a_new_page` keeps: a carried-over camera reset."""
    if not isinstance(config, dict):
        return {}
    if config.get("resetCamera") in CARRY_OVER_CAMERA:
        return {**config, "resetCamera": "reset"}
    return config


def _for_a_new_page(payload, message):
    """The model message as a page that connects later needs it.

    Unchanged, except for one key. A show that keeps the camera (`keep`, the
    default for every show after the first, or `center`) means the camera of the
    page it was sent to. A page that connects later has only the logo's camera,
    and keeping that turns the model to the logo's odd angle; it gets a reset
    instead, the view a first show gets. A camera the show set explicitly
    (position, target, ...) is in the config either way and still applies.
    """
    config = message.get("config")
    if not (isinstance(config, dict) and config.get("resetCamera") in CARRY_OVER_CAMERA):
        return payload
    return orjson.dumps({**message, "config": {**config, "resetCamera": "reset"}}).decode("utf-8")
