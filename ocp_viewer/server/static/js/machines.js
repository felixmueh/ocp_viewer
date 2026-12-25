/*
 * The machine switch: which machine's viewer the page shows, at the right end
 * of the tab strip's project row. This machine first, then the ones on the
 * user's list, each with a dot that says whether its viewer answers; `+` adds
 * one by its SSH name, a right-click removes it.
 *
 * A click shows the other machine's tabs in the same page (`onSelect`,
 * viewer.html), which keeps the models of both, so a switch back is as quick
 * as one between two tabs. The address follows, `/viewer?machine=NAME`, so it
 * can be reloaded and kept, and Back goes back.
 *
 * The list and the states come from the server that served the page, over a
 * websocket of their own (server/machines.py `switch`), whichever machine the
 * page shows. The server asks the machines for as long as the socket is open,
 * so a page nobody sees closes it.
 */

const RECONNECT_MS = 5000;

/** The page's address with `name`'s viewer, null for this machine's own. */
export function machineAddress(href, name) {
    const address = new URL(href);
    address.pathname = "/viewer";
    if (name === null) address.searchParams.delete("machine");
    else address.searchParams.set("machine", name);
    return address.href;
}

/**
 * @param machine  the machine whose viewer the page shows first, null for this one
 * @param dark     whether the page is dark, for the menus, which are outside the strip
 * @param onChange () => void, called when the switch was drawn anew
 * @param onSelect (name) => void, a click on another machine, null for this one
 * @returns {element, setMachine(name)}
 */
export function createMachineSwitch({ machine, dark, onChange = () => {}, onSelect }) {
    const element = document.createElement("div");
    element.className = "ocp-machines";
    let socket = null;
    // The server's last message; null until one came, and then nothing is
    // drawn: a server that knows no machines never sends one.
    let state = null;
    let menu = null;

    // == The socket =============================================================

    function connect() {
        if (socket !== null || document.hidden) return;
        const scheme = location.protocol === "https:" ? "wss" : "ws";
        const opened = new WebSocket(`${scheme}://${location.host}/machines`);
        socket = opened;
        opened.onmessage = (event) => {
            state = JSON.parse(event.data);
            draw();
        };
        opened.onclose = (event) => {
            if (socket !== opened) return;
            socket = null;
            // 1008: not for a page from another machine (server/pages.py).
            if (event.code !== 1008) setTimeout(connect, RECONNECT_MS);
        };
    }

    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) connect();
        else if (socket !== null) {
            const closing = socket;
            socket = null;
            closing.close();
        }
    });

    function ask(action, name) {
        if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({ action, name }));
    }

    // == The row ================================================================

    function button(className, text, title, onClick) {
        const b = document.createElement("button");
        b.className = className;
        b.textContent = text;
        b.title = title;
        b.addEventListener("click", (event) => {
            event.stopPropagation();
            onClick(event);
        });
        return b;
    }

    function item(name, label, status, title) {
        const shown = name === machine;
        const b = button("ocp-machine", label, title, () => {
            if (!shown) onSelect(name);
        });
        b.classList.toggle("ocp-machine-shown", shown);
        const dot = document.createElement("span");
        dot.className = `ocp-machine-dot ocp-machine-${status}`;
        b.prepend(dot);
        return b;
    }

    function draw() {
        element.replaceChildren();
        const { here, machines, notice } = state;
        // Nothing to switch between: only the way to add a machine.
        if (machines.length > 0 || machine !== null) {
            element.append(item(null, here, "ready", `${here}: this machine's viewer`));
        }
        for (const { name, state: status, text } of machines) {
            const b = item(name, name, status, `${text}\nRight-click: remove from the list`);
            b.addEventListener("contextmenu", (event) => {
                event.preventDefault();
                event.stopPropagation();
                openMenu(event.clientX, event.clientY, [
                    button("ocp-tab-recent-item", `Remove ${name}`, `Take ${name} off the list`, () => {
                        closeMenu();
                        ask("remove", name);
                        if (name === machine) onSelect(null);
                    })
                ]);
            });
            element.append(b);
        }
        const add = button(
            "ocp-machine-add",
            machines.length > 0 ? "+" : "+ machine",
            "Show the viewer of another machine, over SSH",
            () => openAdd(add)
        );
        element.append(add);
        if (notice) {
            const said = document.createElement("span");
            said.className = "ocp-tab-notice";
            said.textContent = notice;
            element.prepend(said);
        }
        onChange();
    }

    // == The menus ==============================================================

    function closeMenu() {
        menu?.remove();
        menu = null;
    }

    function openMenu(left, top, items) {
        closeMenu();
        menu = document.createElement("div");
        menu.className = "ocp-tab-menu ocp-tab-context";
        menu.classList.toggle("ocp-tabs-dark", dark);
        menu.append(...items);
        menu.addEventListener("click", (event) => event.stopPropagation());
        menu.addEventListener("keydown", (event) => {
            if (event.key === "Escape") closeMenu();
            event.stopPropagation(); // the viewer's shortcuts are not for the name field
        });
        document.body.append(menu);
        // The switch is at the window's right edge, so the menu opens leftwards.
        menu.style.left = `${Math.max(0, Math.min(left, window.innerWidth - menu.offsetWidth - 4))}px`;
        menu.style.top = `${top}px`;
    }

    function openAdd(anchor) {
        const add = (name) => {
            closeMenu();
            if (name !== "") ask("add", name);
        };
        const form = document.createElement("form");
        const input = document.createElement("input");
        input.type = "text";
        input.placeholder = "SSH name";
        input.title = "As you would type it after ssh; NAME:PORT for a viewer on another port than 3940";
        input.spellcheck = false;
        form.append(input);
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            add(input.value.trim());
        });
        const box = anchor.getBoundingClientRect();
        openMenu(box.left, box.bottom + 2, [
            form,
            ...state.offered.map((name) =>
                button("ocp-tab-recent-item", name, `${name}, from your SSH config`, () => add(name))
            )
        ]);
        input.focus();
    }

    document.addEventListener("click", closeMenu);

    /** The page shows `name`'s viewer now. */
    function setMachine(name) {
        machine = name;
        if (state !== null) draw();
    }

    connect();
    return { element, setMachine };
}
