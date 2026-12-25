/*
 * The page's websocket to the server. Each message goes to `onMessage` as the
 * text that arrived, and `onOpen` runs on every (re)connection.
 *
 * Upstream re-posted every message to the window (`window.postMessage`), for
 * the core's window listener: a copy of the whole text, 0.35-1 s for a 70 MB
 * model, and a log line holding a slice of it. The page hands it on itself.
 *
 * `path` is the address on the server: `/`, or `/?machine=NAME` for the viewer
 * on another machine, which the server connects the page to
 * (server/machines.py). It closes the socket with the reason when it cannot.
 * `connect` leaves one for another; nothing of the one left arrives any more.
 */

// The server's close code for a machine that takes the user to put right,
// such as an SSH key it does not know: no use trying again (machines.py).
const GIVE_UP = 4001;
// Between attempts, in ms; more to another machine, where each is a login.
const RETRY_MS = 1000;
const RETRY_MACHINE_MS = 5000;

class Comms {
    constructor(host, port, maxRetries = 300, { onMessage, onOpen = () => {}, path = "/" } = {}) {
        this.host = host;
        this.port = port;
        this.maxRetries = maxRetries;
        this.onMessage = onMessage;
        this.onOpen = onOpen;
        this.connect(path);
    }

    connect(path) {
        this.path = path;
        this.retry = 0;
        clearTimeout(this.retryTimer);
        document.getElementById("connection-warning")?.remove();
        const left = this.socket;
        this.createWebsocket();
        left?.close();
    }

    createWebsocket() {
        const isSecure = window.location.protocol === "https:";
        const scheme = isSecure ? "wss" : "ws";
        const portStr = String(this.port ?? "");
        const isDefaultPort =
        (isSecure && (portStr === "443" || portStr === "")) ||
        (!isSecure && (portStr === "80" || portStr === ""));
        const hostPort = isDefaultPort ? this.host : `${this.host}:${this.port}`;

        const socket = new WebSocket(`${scheme}://${hostPort}${this.path}`);
        this.socket = socket;
        this.ready = false;
        this.retry++;

        this.socket.onopen = (event) => {
            if (this.socket !== socket) return;
            console.log("WebSocket connection established");
            this.ready = true;
            this.onOpen();
            this.register();
        };

        this.socket.onmessage = (event) => {
            if (this.socket !== socket) return;
            // Connected once something arrives, which registering brings at
            // once: the server takes a page's socket before it knows whether
            // the other machine's viewer answers.
            this.retry = 0;
            document.getElementById("connection-warning")?.remove();
            this.onMessage(event.data);
        };

        this.socket.onerror = (error) => {
            console.error("WebSocket error:", error);
        };

        this.socket.onclose = (event) => {
            if (this.socket !== socket) return;
            console.log("WebSocket connection closed");
            this.ready = false;
            const why = event.reason || "Connection closed";
            if (!document.getElementById("connection-warning")) {
                const warning = document.createElement("div");
                warning.id = "connection-warning";
                warning.style.cssText =
                    "position:fixed;bottom:0;left:0;width:100%;text-align:center;padding:10px;color:#c00;font-weight:bold;font-family:monospace;z-index:10000;";
                document.body.appendChild(warning);
            }
            const warning = document.getElementById("connection-warning");
            if (event.code === GIVE_UP) {
                warning.textContent = `=== ${why} (reload this page to try again) ===`;
                return;
            }
            const wait = this.path === "/" ? RETRY_MS : RETRY_MACHINE_MS;
            console.log(`Attempt #${this.retry} to reconnect in ${wait} ms`);
            if (this.maxRetries >= 0) {
                if (this.retry < this.maxRetries) {
                    warning.textContent = `=== ${why}, trying ${this.maxRetries - this.retry} times to reconnect ... ===`;
                    this.retryTimer = setTimeout(() => {
                        this.createWebsocket();
                    }, wait);
                } else {
                    console.log(`Max reconnection attempts reached, giving up.`);
                    warning.textContent = `=== ${why}, manually refresh browser to reconnect ===`;
                }
            } else {
                warning.textContent = `=== ${why}, trying to reconnect ... ===`;
                this.retryTimer = setTimeout(() => {
                    this.createWebsocket();
                }, wait);
            }
        };
    }

    register() {
        // This page keeps models: the server sends a model it may have as a
        // `model_ref` (js/model-cache.js).
        this.socket.send(`L:${JSON.stringify({ model_refs: true })}`);
    }

    sendStatus(status) {
        if (this.ready) {
            const msg = `U:${JSON.stringify(status)}`;
            this.socket.send(msg);
        }
    }
}

export { Comms };
