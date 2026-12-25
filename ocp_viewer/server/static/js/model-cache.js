/*
 * The models the page keeps, so a version step or a tab switch back draws from
 * memory instead of fetching, parsing and decoding the model again: 1 s for a
 * 70 MB assembly on this machine, half a minute from another one.
 *
 * The server names every model by a key (server/scene.py). A new show arrives
 * whole after `{"type": "model_key", "key": K}`, which the page keeps it
 * under; a model the page may have arrives as `{"type": "model_ref", "key": K,
 * "config": {...}}`: drawn from memory with that config (the camera the switch
 * decided), or requested when the page has not got it. What was requested
 * comes back through `arrived`, or `gone` when the server has it no more, or,
 * from a server without `/model`, as `model_key` and the model.
 *
 * **What waits, and what does not.** While a model is on its way, the messages
 * after its ref wait and go on in order once it is drawn (a `ui` config is for
 * that model, not for the one on screen meanwhile). The next picture does not
 * wait: a ref, a new show or a clear takes the place of the one waited for,
 * with everything that waited behind it. The model still arrives, and is kept
 * for a click back. (Until 2026-12-25 it waited its turn: a click back to a
 * tab in memory did nothing until the other tab's 186 MB had come, 22 s.)
 *
 * A kept model loses its base64 once the renderer has decoded it (`compact`):
 * a page holds each model once, as typed arrays, and does not decode it again.
 * A model that arrived for a tab since left keeps it until it is drawn.
 *
 * `deliver` is told whether a model is a replay: drawn for a `model_ref` (a
 * version step, a tab switch, a reload), from memory or requested, rather than
 * arriving as a new show. The Joints panel applies a show's `pose=` to new
 * shows only (js/joints-panel.js), so a version step keeps Felix's pose.
 */

/**
 * @param budget    how much to keep, in the units of `receive`'s and `arrived`'s `size`: the least recently drawn
 *                  go first, but never the one on screen
 * @param request   (key) => void: get the model `key`, for `arrived` or `gone`; asked again for a second ref to it
 * @param deliver   (message, {replay}) => void: one message for the page to
 *                  handle, parsed; `replay` is true for a model drawn for a ref
 * @param compact   (message) => void: called after a model was delivered, to
 *                  drop what the renderer no longer needs from it
 * @param onWaiting (waiting) => void: whether the model on its way is the picture the page owes, when that changes
 * @returns {receive(message, size), arrived(key, message, size, {spare}), gone(key), reset(), askedOnSocket(key), waiting(),
 *   current(), has(key), keys()}
 */
export function createModelCache({ budget, request, deliver, compact = () => {}, onWaiting = () => {} }) {
    // key -> {message, size}, the least recently drawn first.
    const models = new Map();
    // The key a `model_key` named: the next message is its model.
    let expecting = null;
    // A ref whose model was requested: {key, config}, and what came after it.
    let waiting = null;
    let queue = [];
    // The keys requested over the websocket, whose models come back there.
    const asked = new Set();
    // The key of the model drawn last, null when it had none.
    let current = null;

    function keep(key, message, size) {
        models.delete(key);
        models.set(key, { message, size });
        let total = 0;
        for (const model of models.values()) total += model.size;
        for (const [old, model] of models) {
            if (total <= budget) break;
            if (old === key || old === current) continue;
            models.delete(old);
            total -= model.size;
        }
    }

    function wait(next) {
        const before = waiting !== null;
        waiting = next;
        if (before !== (waiting !== null)) onWaiting(waiting !== null);
    }

    function show(message, replay = false) {
        deliver(message, { replay });
        compact(message);
    }

    /** Whether `message` puts another picture on screen, whatever was there or on its way. */
    function startsPicture(message) {
        return message.type === "model_ref" || message.type === "data" || message.type === "clear";
    }

    function handle(message) {
        if (message.type !== "model_ref") {
            if (startsPicture(message)) current = null;
            show(message);
            return;
        }
        const kept = models.get(message.key);
        if (kept !== undefined) {
            current = message.key;
            keep(message.key, kept.message, kept.size);
            show({ ...kept.message, config: message.config }, true);
        } else {
            wait({ key: message.key, config: message.config });
            request(message.key);
        }
    }

    function drain() {
        while (waiting === null && queue.length > 0) handle(queue.shift());
    }

    /**
     * The model `key` is here: kept, and drawn if it is the one waited for;
     * whether it was. A `spare` one (preloaded, js/preload.js) nobody waits
     * for is kept only where there is room: it takes no other's place.
     */
    function arrived(key, message, size = 1, { spare = false } = {}) {
        const wanted = waiting !== null && waiting.key === key;
        if (spare && !wanted) {
            let total = size;
            for (const model of models.values()) total += model.size;
            if (total > budget) return false;
        }
        if (wanted) current = key;
        keep(key, message, size);
        if (!wanted) return false;
        const config = waiting.config;
        wait(null);
        show({ ...message, config }, true);
        drain();
        return true;
    }

    /** The server has the model `key` no more: what replaced it is on its way. */
    function gone(key) {
        if (waiting === null || waiting.key !== key) return;
        wait(null);
        drain();
    }

    /** One message from the server, parsed, and its size; `tabs` messages are not for here. */
    function receive(message, size = 1) {
        if (message.type === "model_key") {
            expecting = message.key;
            return;
        }
        const key = expecting;
        expecting = null;
        if (message.type === "model_gone") {
            gone(message.key);
            return;
        }
        const named = key !== null && message.type === "data";
        // Requested over the websocket, and the picture it was for may be
        // another by now.
        if (named && asked.delete(key)) {
            arrived(key, message, size);
            return;
        }
        if (waiting !== null) {
            if (!startsPicture(message)) {
                queue.push(message);
                return;
            }
            // Python waits for a screenshot's answer: it gets the next picture's.
            queue = queue.filter((queued) => queued.type === "screenshot");
            wait(null);
        }
        if (named) {
            current = key;
            keep(key, message, size);
            show(message);
        } else {
            handle(message);
        }
        drain();
    }

    /** A new connection: what was requested on the old one will not come. */
    function reset() {
        expecting = null;
        asked.clear();
        queue = [];
        wait(null);
    }

    return {
        receive,
        arrived,
        gone,
        reset,
        /** `request` asked for `key` over the websocket: it comes through `receive`. */
        askedOnSocket: (key) => asked.add(key),
        waiting: () => waiting !== null,
        current: () => current,
        has: (key) => models.has(key),
        keys: () => [...models.keys()]
    };
}
