/*
 * The page's websocket to the server. Each message goes to `onMessage` as the
 * text that arrived, and `onOpen` runs on every (re)connection.
 *
 * Upstream re-posted every message to the window (`window.postMessage`), for
 * the core's window listener: a copy of the whole text, 0.35-1 s for a 70 MB
 * model, and a log line holding a slice of it. The page hands it on itself.
 */
class Comms {
    constructor(host, port, maxRetries = 300, { onMessage, onOpen = () => {} } = {}) {
        this.host = host;
        this.port = port;
        this.maxRetries = maxRetries;
        this.onMessage = onMessage;
        this.onOpen = onOpen;
        this.retry = 0;
        this.createWebsocket();
    }

    createWebsocket() {
        const isSecure = window.location.protocol === "https:";
        const scheme = isSecure ? "wss" : "ws";
        const portStr = String(this.port ?? "");
        const isDefaultPort =
        (isSecure && (portStr === "443" || portStr === "")) ||
        (!isSecure && (portStr === "80" || portStr === ""));
        const hostPort = isDefaultPort ? this.host : `${this.host}:${this.port}`;

        this.socket = new WebSocket(`${scheme}://${hostPort}`);
        this.ready = false;
        this.retry++;

        this.socket.onopen = (event) => {
            console.log("WebSocket connection established");
            this.ready = true;
            this.retry = 0;
            const warning = document.getElementById("connection-warning");
            if (warning) warning.remove();
            this.onOpen();
            this.register();
        };

        this.socket.onmessage = (event) => {
            this.onMessage(event.data);
        };

        this.socket.onerror = (error) => {
            console.error("WebSocket error:", error);
        };

        this.socket.onclose = (event) => {
            console.log("WebSocket connection closed");
            this.ready = false;
            if (!document.getElementById("connection-warning")) {
                const warning = document.createElement("div");
                warning.id = "connection-warning";
                warning.textContent = `=== Connection closed ===`;
                warning.style.cssText =
                    "position:fixed;bottom:0;left:0;width:100%;text-align:center;padding:10px;color:#c00;font-weight:bold;font-family:monospace;z-index:10000;";
                document.body.appendChild(warning);
            }
            console.log(`Attempt #${this.retry} to reconnect in 1s`);
            if (this.maxRetries >= 0) {
                if (this.retry < this.maxRetries) {
                    document.getElementById("connection-warning").textContent = `=== Connection closed, trying ${this.maxRetries - this.retry} times to reconnect ... ===`;
                    setTimeout(() => {
                        this.createWebsocket();
                    }, 1000);
                } else {
                    console.log(`Max reconnection attempts reached, giving up.`);
                    document.getElementById("connection-warning").textContent = `=== Connection closed, manually refresh browser to reconnect ===`;
                }
            } else {
                document.getElementById("connection-warning").textContent = `=== Connection closed, trying to reconnect ... ===`;
                setTimeout(() => {
                    this.createWebsocket();
                }, 1000);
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
