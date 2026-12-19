/*
 * The models the page keeps, so a version step or a tab switch back draws from
 * memory instead of receiving, parsing and decoding the model again (about 1 s
 * for a 70 MB assembly).
 *
 * The server names every model by a key (server/scene.py). It sends a model
 * whole after `{"type": "model_key", "key": K}`, which the page keeps it
 * under, and a model the page may have as `{"type": "model_ref", "key": K,
 * "config": {...}}`: drawn from memory with that config (the camera the step
 * keeps), or asked for by its key when the page has not got it. The server
 * answers with `model_key` and the model, or `{"type": "model_gone"}` when it
 * no longer has it either.
 *
 * Order is the server's: while a model is asked for, the messages after its
 * ref wait, and go on in order once it is drawn (a `ui` config is for the
 * model before it, not for the one on screen meanwhile).
 *
 * A kept model loses its base64 once the renderer has decoded it (`compact`):
 * a page holds each model once, as typed arrays, and does not decode it again.
 *
 * `deliver` is told whether a model is a replay: drawn for a `model_ref` (a
 * version step, a tab switch, a reload), from memory or asked for, rather than
 * arriving as a new show. The Joints panel applies a show's `pose=` to new
 * shows only (js/joints-panel.js), so a version step keeps Felix's pose.
 */

/**
 * @param size    how many models to keep, the least recently drawn dropped first
 * @param request (key) => void: ask the server for the model `key`
 * @param deliver (message, {replay}) => void: one message for the page to
 *                handle, parsed; `replay` is true for a model drawn for a ref
 * @param compact (message) => void: called after a model was delivered, to
 *                drop what the renderer no longer needs from it
 * @returns {receive(message), reset(), keys()}
 */
export function createModelCache({ size, request, deliver, compact = () => {} }) {
    const models = new Map();
    // The key a `model_key` named: the next message is its model.
    let expecting = null;
    // A ref whose model was asked for: {key, config}, and what came after it.
    let waiting = null;
    let queue = [];

    function keep(key, message) {
        models.delete(key);
        models.set(key, message);
        while (models.size > size) models.delete(models.keys().next().value);
    }

    function show(message, replay = false) {
        deliver(message, { replay });
        compact(message);
    }

    function handle(message) {
        if (message.type !== "model_ref") {
            show(message);
            return;
        }
        const kept = models.get(message.key);
        if (kept !== undefined) {
            keep(message.key, kept);
            show({ ...kept, config: message.config }, true);
        } else {
            waiting = { key: message.key, config: message.config };
            request(message.key);
        }
    }

    function drain() {
        while (waiting === null && queue.length > 0) handle(queue.shift());
    }

    /** One message from the server, parsed; `tabs` messages are not for here. */
    function receive(message) {
        if (message.type === "model_key") {
            expecting = message.key;
            return;
        }
        if (expecting !== null) {
            const key = expecting;
            expecting = null;
            if (message.type === "data") {
                keep(key, message);
                if (waiting !== null && waiting.key === key) {
                    const config = waiting.config;
                    waiting = null;
                    show({ ...message, config }, true);
                    drain();
                    return;
                }
            }
        }
        if (message.type === "model_gone") {
            if (waiting !== null && waiting.key === message.key) {
                waiting = null;
                drain();
            }
            return;
        }
        if (waiting !== null) {
            queue.push(message);
            return;
        }
        handle(message);
    }

    /** A new connection: what was asked for on the old one will not come. */
    function reset() {
        expecting = null;
        waiting = null;
        queue = [];
    }

    return { receive, reset, keys: () => [...models.keys()] };
}
