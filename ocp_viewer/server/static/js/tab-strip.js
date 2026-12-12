/*
 * The standalone page's tab strip: one tab per scene the server keeps
 * (server/tabs.py), drawn from the server's `tabs` message.
 *
 * Click a tab to put it on screen, `×` to close it, `+` to open a 3D file: one
 * of the recent files, or a path typed in. The strip only asks; the server
 * switches and sends the scene, then a new `tabs` message, which redraws the
 * strip. The page title follows the tab on screen, so Copy for agent, which
 * puts the title in front of its line, names the tab or file.
 */

/**
 * @param element  the strip's element, above the viewer's container
 * @param send     (message) => void, a `U` status message to the server
 * @param onResize () => void, called when the strip's height changed
 * @returns {handle(message)}: takes a decoded `tabs` message
 */
export function createTabStrip({ element, send, onResize }) {
    let lastHeight = element.offsetHeight;
    let menu = null;

    function act(action, fields) {
        send({ command: "tab", text: { action, ...fields } });
    }

    function button(className, text, title, onClick) {
        const b = document.createElement("button");
        b.className = className;
        b.textContent = text;
        if (title) b.title = title;
        b.addEventListener("click", (event) => {
            event.stopPropagation();
            onClick(event);
        });
        return b;
    }

    function closeMenu() {
        if (menu !== null) {
            menu.remove();
            menu = null;
        }
    }

    function openMenu(anchor, recent) {
        closeMenu();
        menu = document.createElement("div");
        menu.className = "ocp-tab-menu";
        const form = document.createElement("form");
        const input = document.createElement("input");
        input.type = "text";
        input.placeholder = "Path to a STEP, STL, GLB or 3MF file";
        input.spellcheck = false;
        form.append(input);
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            const path = input.value.trim();
            if (path !== "") {
                act("open", { path });
                closeMenu();
            }
        });
        menu.append(form);
        if (recent.length > 0) {
            const list = document.createElement("div");
            list.className = "ocp-tab-recent";
            for (const path of recent) {
                const item = button("ocp-tab-recent-item", path.split("/").pop(), path, () => {
                    act("open", { path });
                    closeMenu();
                });
                const dir = document.createElement("span");
                dir.className = "ocp-tab-recent-dir";
                dir.textContent = path.slice(0, path.lastIndexOf("/") + 1);
                item.append(dir);
                list.append(item);
            }
            menu.append(list);
        }
        menu.addEventListener("click", (event) => event.stopPropagation());
        menu.addEventListener("keydown", (event) => {
            if (event.key === "Escape") closeMenu();
            event.stopPropagation(); // the viewer's shortcuts are not for the path field
        });
        const box = anchor.getBoundingClientRect();
        menu.style.left = `${box.left}px`;
        menu.style.top = `${box.bottom + 2}px`;
        document.body.append(menu);
        input.focus();
    }

    document.addEventListener("click", closeMenu);

    function handle(message) {
        element.replaceChildren();
        for (const tab of message.tabs) {
            const item = document.createElement("div");
            item.className = "ocp-tab" + (tab.id === message.active ? " ocp-tab-active" : "");
            if (tab.error) item.classList.add("ocp-tab-error");
            item.title = tab.error ? `${tab.title}\n${tab.error}` : tab.title;
            const label = document.createElement("span");
            label.className = "ocp-tab-label";
            label.textContent = tab.label;
            item.append(label);
            item.append(button("ocp-tab-close", "×", "Close", () => act("close", { id: tab.id })));
            item.addEventListener("click", () => act("select", { id: tab.id }));
            // Middle click closes, as in a browser
            item.addEventListener("auxclick", (event) => {
                if (event.button === 1) act("close", { id: tab.id });
            });
            element.append(item);
        }
        if (message.notice) {
            // Why a file did not open; gone with the next strip
            const notice = document.createElement("span");
            notice.className = "ocp-tab-notice";
            notice.textContent = message.notice;
            notice.title = message.notice;
            element.append(notice);
        }
        const recent = message.recent ?? [];
        element.append(button("ocp-tab-add", "+", "Open a 3D file", (event) => openMenu(event.currentTarget, recent)));
        document.title = message.title;
        if (element.offsetHeight !== lastHeight) {
            lastHeight = element.offsetHeight;
            onResize();
        }
    }

    return { handle };
}
