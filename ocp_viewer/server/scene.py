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
nothing of their own here.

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

import orjson

# The camera modes that carry the page's previous camera over to the new model.
# A page that connects later has no previous camera but the logo's.
CARRY_OVER_CAMERA = ("keep", "center")


class Scene:
    """What a page that connects now must be sent, as the messages that draw it."""

    def __init__(self):
        # The model message as a new page needs it, or the last clear; None
        # while nothing has been shown since the viewer started.
        self._base = None
        self._has_model = False
        # Config keys set by `ui` messages since the model, in the order they
        # were last set, so a replay applies them in the order that won.
        self._ui = {}
        self._animation = None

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
            self._has_model = True
            self._ui = {}
            self._animation = None
            return True

        if kind == "clear":
            self._base = payload
            self._has_model = False
            self._ui = {}
            self._animation = None
            return True

        if kind == "animation" and self._has_model:
            self._animation = payload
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

    def stored(self):
        """What the scene is made of, for keeping it on disk (tab_store.py): (model or clear, has_model, ui, animation).

        The messages as kept, the `ui` config as a copy.
        """
        return self._base, self._has_model, dict(self._ui), self._animation

    @classmethod
    def restored(cls, base, has_model, ui, animation):
        """The scene `stored` described, back from disk."""
        scene = cls()
        scene._base, scene._has_model, scene._ui, scene._animation = base, has_model, dict(ui), animation
        return scene

    def model(self):
        """The model message decoded, or None while the scene is cleared or empty.

        For the comparison (compare.py), which composes several tabs' models
        into one; decoded on each call, since it caches what it composes.
        """
        return orjson.loads(self._base) if self._has_model and self._base is not None else None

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
        if self._base is None:
            return []
        base = self._base
        if camera is not None and self._has_model:
            base = _with_camera(base, camera)
        replay = [base]
        if self._ui:
            replay.append(orjson.dumps({"type": "ui", "config": self._ui}).decode("utf-8"))
        if self._animation is not None:
            replay.append(self._animation)
        # TODO: a `set_relative_time` command after the animation is not kept,
        # so a replayed animation starts from its beginning.
        return replay


# The model config's camera keys: where a show put the camera. A switch drops
# them along with the mode, so the page's camera stays where it is or goes
# where it was.
CAMERA_KEYS = ("position", "quaternion", "target", "zoom")

# `Scene.messages(camera=KEEP)`: the page keeps the camera it has.
KEEP = "keep"


def _with_camera(payload, camera):
    """The model message with `camera` in place of the one the show set: `KEEP`, or a camera to go to."""
    message = orjson.loads(payload)
    config = {key: value for key, value in message.get("config", {}).items() if key not in CAMERA_KEYS}
    if camera == KEEP:
        config["resetCamera"] = "keep"
    else:
        # A reset with the camera given: the renderer takes it as it is,
        # rather than carrying over the direction of the camera before.
        config.update({key: camera[key] for key in CAMERA_KEYS if key in camera})
        config["resetCamera"] = "reset"
    return orjson.dumps({**message, "config": config}).decode("utf-8")


def _decode(payload):
    try:
        return orjson.loads(payload)
    except orjson.JSONDecodeError:
        return None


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
