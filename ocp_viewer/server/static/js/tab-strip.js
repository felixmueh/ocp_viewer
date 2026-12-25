/*
 * The standalone page's tab strip: one tab per scene the server keeps
 * (server/tabs.py), drawn from the server's `tabs` message in two rows: the
 * projects that have tabs on top, the tabs of the project on screen below.
 *
 * Click a project to return to the tab it last had on screen, a tab to put it
 * on screen, `×` to close it, `+` to open a 3D file: one of the recent files
 * (the project's own first), or a path typed in. A dot marks a tab, and its
 * project, that got a new scene while off screen. The strip only asks and
 * draws what it is told: which tab belongs to which project, and what the
 * project returns to, is the server's (`project` and `projects` in the
 * message), never read from labels. The server switches and sends the scene,
 * then a new `tabs` message, which redraws the strip. The page title follows
 * the tab on screen, so Copy for agent, which puts the title in front of its
 * line, names the tab or file.
 *
 * A tab can hold several versions of its model, kept when an agent showed
 * with `new_version`. The tab on screen then carries a stepper, `main ‹ 3/7 ›`,
 * and `[` / `]` step back and forward (free in the viewer's keymap). The
 * server sends the version's scene keeping the camera, so a step is a blink
 * between two versions; the title and the tooltip name the version.
 *
 * Drag a tab to move it within its project's row, or a project to move it in
 * the project row ("other" stays last, and is not dragged). The order is the
 * server's: the strip sends the new place and redraws from the `tabs` message
 * that answers, so every open page, a reload and (for file tabs) a restart show
 * the same order.
 *
 * Ctrl+click a tab (Cmd+click on macOS, where Ctrl+click is the right
 * click) to copy its pose and camera onto the tab on screen, without
 * switching (`onCopy`, done by the page: viewer.html). A Ctrl+click on a
 * project copies from the tab a click on it would select. Each tab keeps its
 * own pose and camera otherwise (server/tabs.py, js/joints-panel.js).
 *
 * Shift-click a tab to pin it, at the version it has on screen, into the
 * comparison (server/compare.py, js/compare-bar.js), shift-click again to
 * unpin it. A pinned tab carries its letter (B, C, ...), and its project the
 * letters of its pinned tabs, so a pin in a project off screen still shows.
 *
 * A closed tab is kept by the server (server/tab_store.py): the `+` menu lists
 * the last ten under "Recently closed", and `u` reopens the most recent one
 * (free in the viewer's keymap and the compare keys). The server puts it back
 * at its place in its project's row and on screen.
 *
 * Right-click a tab for its menu: Copy name (`project: scene`, or a file
 * tab's path) and Copy for agent, one line that names the tab with its
 * version, how to show into it, and its `/go` link (server/pages.py).
 *
 * A click moves the highlight at once, before the server answers, and the tab
 * on screen spins while its model is on its way (`setLoading`): seconds for a
 * large one, more from another machine.
 *
 * `preload all`, after the `+`, loads every tab's model before it is clicked
 * (js/preload.js): there while a tab is not loaded, counting while it runs,
 * when a click stops it.
 *
 * The machine switch (js/machines.js) sits at the right end of the project
 * row, which is there for it even when no tabs are. On a page that shows
 * another machine's viewer (`machine`), the title and Copy for agent say so.
 */

// How long the page's own notice (what a Ctrl+click copied) stays.
const PAGE_NOTICE_MS = 4000;

/** The tab's name: a file tab's absolute path, else `project: scene`, without the version. */
export function tabName(tab) {
    if (tab.path !== null) return tab.path;
    return tab.project === null ? tab.label : `${tab.project}: ${tab.label}`;
}

/**
 * One line for a coding agent: the tab as the page title names it (with the
 * version on screen), how to reach it from Python, and the link that puts it
 * on screen. `origin` is the server's, as the page reached it; `machine` the
 * one whose viewer holds the tab, null for the server's own.
 */
export function tabReference(tab, origin, machine = null) {
    const on = machine === null ? "" : ` on ${machine}`;
    const there = machine === null ? {} : { machine };
    if (tab.path !== null) {
        const link = `${origin}/go?${new URLSearchParams({ ...there, file: tab.path })}`;
        return `viewer file tab "${tab.title}"${on} | file ${tab.path} | ${link}`;
    }
    const query = tab.project === null ? { tab: tab.label } : { project: tab.project, tab: tab.label };
    const project = tab.project === null ? "" : `project="${tab.project}", `;
    return (
        `viewer tab "${tab.title}"${on} | show(..., ${project}scene="${tab.label}")` +
        ` | ${origin}/go?${new URLSearchParams({ ...there, ...query })}`
    );
}

/**
 * Copy `text` from inside a click: the hidden-textarea copy first, which
 * needs no permission (a page reached by a LAN name is no secure context, so
 * it has no `navigator.clipboard`), else the Clipboard API.
 */
function copyText(text) {
    const previous = document.activeElement;
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.left = "-9999px";
    document.body.append(area);
    area.select();
    let copied = false;
    try {
        copied = document.execCommand("copy");
    } catch {
        copied = false;
    }
    area.remove();
    if (previous instanceof HTMLElement) previous.focus({ preventScroll: true });
    if (!copied) navigator.clipboard?.writeText(text).catch(() => {});
}

/**
 * @param element  the strip's element, above the viewer's container
 * @param send     (message) => void, a `U` status message to the server
 * @param onResize () => void, called when the strip's height changed
 * @param onCopy   (tab) => void, a Ctrl+click on `tab` (an entry of the `tabs` message's `tabs`)
 * @param machine  the machine whose viewer the page shows first, null for the one that served it
 * @param machines the machine switch's element, or null for none
 * @param preloader the tabs' preloader (js/preload.js), or null for none
 * @returns {handle(message), say(text), fit(), setLoading(loading), setMachine(name), redraw()}: takes a decoded `tabs`
 *   message; shows a notice for a few seconds; tells `onResize` of a new height after the machine switch changed;
 *   whether the tab on screen waits for its model; the machine whose tabs come next; what the preloader says changed
 */
export function createTabStrip({ element, send, onResize, onCopy = () => {}, machine = null, machines = null, preloader = null }) {
    let lastHeight = element.offsetHeight;
    // The last `tabs` message, drawn again when the page's own notice comes
    // or goes (`say`), and that notice: what a Ctrl+click copied.
    let lastMessage = null;
    let loading = false;
    let pageNotice = null;
    let pageNoticeTimer = null;
    let menu = null;
    // The tab on screen, as the last `tabs` message described it, for the keys.
    let activeTab = null;
    // The closed tabs the server keeps, most recent first, for `u`.
    let closedTabs = [];

    function act(action, fields) {
        send({ command: "tab", text: { action, ...fields } });
    }

    /** Put the tab `id` on screen, and on the strip already; the `tabs` message that answers has the last word. */
    function select(id) {
        act("select", { id });
        const tab = lastMessage.tabs.find((entry) => entry.id === id);
        if (tab === undefined || id === lastMessage.active) return;
        const projects = (lastMessage.projects ?? []).map((project) => ({
            ...project,
            active: project.id === tab.project
        }));
        handle({ ...lastMessage, active: id, projects, title: tab.title });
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

    function div(className) {
        const d = document.createElement("div");
        d.className = className;
        return d;
    }

    /**
     * A project in the project row: a button to the user, but a `div`, since
     * Firefox drags a draggable `<button>` only when it is grabbed by its text
     * (Mozilla bug 568313), and a project is dragged by any part of it.
     */
    function projectItem(label, onClick) {
        const item = div("ocp-project");
        item.textContent = label;
        item.role = "button";
        item.tabIndex = 0;
        item.addEventListener("click", (event) => {
            event.stopPropagation();
            onClick(event);
        });
        item.addEventListener("keydown", (event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            // A key a button would take is not for the viewer's shortcuts.
            event.preventDefault();
            event.stopPropagation();
            onClick(event);
        });
        return item;
    }

    function pinBadge(letters) {
        const badge = document.createElement("span");
        badge.className = "ocp-tab-pin";
        badge.textContent = letters;
        badge.title = `Compared as ${letters.split("").join(", ")}; shift-click the tab to unpin`;
        return badge;
    }

    function changedDot() {
        const dot = document.createElement("span");
        dot.className = "ocp-tab-changed-dot";
        dot.textContent = "•";
        dot.title = "Changed since you last looked";
        return dot;
    }

    /** Its name, else its time as 24 h `HH:MM:SS`, as the server writes it in the page title. */
    function versionName(version) {
        if (version.name !== null) return version.name;
        const time = new Date(version.time * 1000);
        return [time.getHours(), time.getMinutes(), time.getSeconds()]
            .map((part) => String(part).padStart(2, "0"))
            .join(":");
    }

    function stepVersion(tab, by) {
        const index = tab.version + by;
        if (index >= 0 && index < tab.versions.length) act("version", { id: tab.id, index });
    }

    /** `‹ 3/7 ›` for the tab on screen, when it has more than one version. */
    function stepper(tab) {
        const box = document.createElement("span");
        box.className = "ocp-tab-versions";
        const back = button("ocp-tab-step", "‹", "Earlier version  [", () => stepVersion(tab, -1));
        const forward = button("ocp-tab-step", "›", "Later version  ]", () => stepVersion(tab, 1));
        back.disabled = tab.version === 0;
        forward.disabled = tab.version === tab.versions.length - 1;
        const count = document.createElement("span");
        count.className = "ocp-tab-version";
        count.textContent = `${tab.version + 1}/${tab.versions.length}`;
        count.title = versionName(tab.versions[tab.version]);
        box.append(back, count, forward);
        return box;
    }

    // == Dragging ===============================================================
    //
    // HTML5 drag and drop on the tabs and projects. What is being dragged
    // is kept here, not in the drag's data, which the page cannot read until
    // the drop: `{ row, id }`, where `row` is the element of the row it came
    // from, so a tab is only dropped among the tabs of its own project and a
    // project among the projects. The strip is redrawn from every `tabs`
    // message, a drag included; the ids survive that, the elements do not.
    let dragging = null;

    /**
     * Make `item`, standing for `id` in the row `row`, draggable within that
     * row; `ids()` lists the row's ids in order, `move(index)` asks the server
     * to put `id` at `index` among the others.
     */
    function draggable(item, row, id, ids, move) {
        item.draggable = true;
        // A press on a button inside the item (the stepper, `×`) is a click
        // and never starts a drag of the item, however far the mouse slips.
        let pressedButton = false;
        item.addEventListener("pointerdown", (event) => {
            pressedButton = event.target.closest("button") !== null;
        });
        item.addEventListener("dragstart", (event) => {
            if (pressedButton) {
                event.preventDefault();
                return;
            }
            dragging = { row, id, ids, move };
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", id ?? ""); // without data Firefox drags nothing
            item.classList.add("ocp-dragging");
        });
        item.addEventListener("dragend", () => {
            item.classList.remove("ocp-dragging");
            dragging = null;
            clearDropMarks();
        });
    }

    /** Let `item`, standing for `id` in `row`, take a drop before or after itself. */
    function dropTarget(item, row, id) {
        function side(event) {
            const box = item.getBoundingClientRect();
            return event.clientX < box.left + box.width / 2 ? "before" : "after";
        }
        item.addEventListener("dragover", (event) => {
            if (dragging === null || dragging.row !== row || dragging.id === id) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "move";
            clearDropMarks();
            item.classList.add(`ocp-drop-${side(event)}`);
        });
        item.addEventListener("dragleave", () => item.classList.remove("ocp-drop-before", "ocp-drop-after"));
        item.addEventListener("drop", (event) => {
            if (dragging === null || dragging.row !== row || dragging.id === id) return;
            event.preventDefault();
            // The index among the row's other items, which is what the server
            // takes: the dragged item is out of the row while it moves.
            const others = dragging.ids().filter((other) => other !== dragging.id);
            const index = others.indexOf(id) + (side(event) === "after" ? 1 : 0);
            dragging.move(index);
            clearDropMarks();
        });
    }

    function clearDropMarks() {
        for (const marked of element.querySelectorAll(".ocp-drop-before, .ocp-drop-after")) {
            marked.classList.remove("ocp-drop-before", "ocp-drop-after");
        }
    }

    /**
     * Whether a key goes to a field being typed in, not to the strip's keys.
     * A button keeps the keys: a click on a toolbar button (an
     * `<input type="button">`) leaves the focus on it, and the next key is
     * still a shortcut (three-cad-viewer's isTextEntry, as compare-bar.js).
     */
    function typing(event) {
        const target = event.target;
        if (target instanceof HTMLInputElement && target.type !== "button" && target.type !== "checkbox") return true;
        return target instanceof HTMLElement && target.closest("textarea, select, [contenteditable]") !== null;
    }

    document.addEventListener("keydown", (event) => {
        if (event.ctrlKey || event.metaKey || event.altKey || typing(event)) return;
        if (event.key === "[" || event.key === "]") {
            if (activeTab === null || activeTab.versions.length < 2) return;
            event.preventDefault();
            stepVersion(activeTab, event.key === "[" ? -1 : 1);
        } else if (event.key === "u") {
            if (closedTabs.length === 0) return;
            event.preventDefault();
            // The server takes the most recently closed, which may have
            // changed since the last `tabs` message.
            act("reopen", {});
        }
    });

    function recentItem(entry) {
        const path = entry.path;
        const item = button("ocp-tab-recent-item", path.split("/").pop(), path, () => {
            act("open", { path });
            closeMenu();
        });
        const dir = document.createElement("span");
        dir.className = "ocp-tab-recent-dir";
        dir.textContent = path.slice(0, path.lastIndexOf("/") + 1);
        item.append(dir);
        return item;
    }

    function closedItem(entry) {
        const tooltip = entry.path ?? `${entry.project_label}: ${entry.label}`;
        const item = button("ocp-tab-recent-item", entry.label, tooltip, () => {
            act("reopen", { id: entry.id });
            closeMenu();
        });
        const where = document.createElement("span");
        where.className = "ocp-tab-recent-dir";
        where.textContent = entry.project_label;
        item.append(where);
        return item;
    }

    /**
     * `recent`: [{path, project}], most recent first; `project`: the id of the
     * project on screen; `closed`: the `tabs` message's closed tabs.
     */
    function openMenu(anchor, recent, project, closed) {
        closeMenu();
        menu = document.createElement("div");
        menu.className = "ocp-tab-menu";
        // On the body, outside the strip, so it takes the strip's theme itself
        menu.classList.toggle("ocp-tabs-dark", element.classList.contains("ocp-tabs-dark"));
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
        // The project's own files first, the others below a line: favoured
        // rather than filtered, so a file of another project stays one click
        // away.
        const own = recent.filter((entry) => entry.project === project);
        const others = recent.filter((entry) => entry.project !== project);
        if (recent.length > 0) {
            const list = div("ocp-tab-recent");
            list.append(...own.map(recentItem));
            if (own.length > 0 && others.length > 0) list.append(div("ocp-tab-recent-divider"));
            list.append(...others.map(recentItem));
            menu.append(list);
        }
        if (closed.length > 0) {
            const heading = div("ocp-tab-menu-heading");
            heading.textContent = "Recently closed";
            const key = document.createElement("span");
            key.className = "ocp-tab-menu-key";
            key.textContent = "u";
            key.title = "u reopens the most recently closed tab";
            heading.append(key);
            const list = div("ocp-tab-recent ocp-tab-closed");
            list.append(...closed.map(closedItem));
            menu.append(heading, list);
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

    /** The tab's right-click menu at the pointer: Copy for agent, Copy name. */
    function openContextMenu(event, tab) {
        closeMenu();
        menu = div("ocp-tab-menu ocp-tab-context");
        menu.classList.toggle("ocp-tabs-dark", element.classList.contains("ocp-tabs-dark"));
        const item = (text, title, copy) =>
            button("ocp-tab-recent-item", text, title, () => {
                copyText(copy());
                closeMenu();
            });
        menu.append(
            item("Copy for agent", "The tab, its version, how to show into it and its link", () =>
                tabReference(tab, window.location.origin, machine)
            ),
            item("Copy name", tabName(tab), () => tabName(tab))
        );
        menu.addEventListener("click", (e) => e.stopPropagation());
        menu.addEventListener("contextmenu", (e) => e.preventDefault());
        menu.style.left = `${event.clientX}px`;
        menu.style.top = `${event.clientY}px`;
        document.body.append(menu);
    }

    document.addEventListener("click", closeMenu);
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") closeMenu();
    });

    /** Whether a click copies from the tab rather than selecting it: Ctrl, or Cmd on macOS. */
    function copying(event) {
        return event.ctrlKey || event.metaKey;
    }

    /** Show `text` in the tab row for a few seconds, over the strip's redraws. */
    function say(text) {
        pageNotice = text;
        clearTimeout(pageNoticeTimer);
        pageNoticeTimer = setTimeout(() => {
            pageNotice = null;
            if (lastMessage !== null) handle(lastMessage);
        }, PAGE_NOTICE_MS);
        if (lastMessage !== null) handle(lastMessage);
    }

    function handle(message) {
        lastMessage = message;
        element.replaceChildren();
        activeTab = message.tabs.find((tab) => tab.id === message.active) ?? null;
        closedTabs = message.closed ?? [];
        const projects = message.projects ?? [];
        const current = projects.find((project) => project.active) ?? null;

        // Top row: the projects, and the machine switch. Hidden while there
        // are no tabs at all and no switch.
        if (projects.length > 0 || machines !== null) {
            const projectRow = div("ocp-project-row");
            // "other" (id null) stays last: it is no drag and takes no drop
            // before itself; a drop after the last project is the end.
            const named = () => projects.filter((project) => project.id !== null).map((project) => project.id);
            for (const project of projects) {
                const item = projectItem(project.label, (event) => {
                    if (copying(event)) {
                        const tab = message.tabs.find((entry) => entry.id === project.tab);
                        if (tab !== undefined) onCopy(tab);
                    } else if (!project.active) select(project.tab);
                });
                if (project.active) item.classList.add("ocp-project-active");
                if (project.pin) item.append(pinBadge(project.pin));
                if (project.changed) {
                    item.classList.add("ocp-project-changed");
                    item.append(changedDot());
                }
                if (project.id !== null) {
                    draggable(item, projectRow, project.id, named, (index) =>
                        act("move_project", { project: project.id, index })
                    );
                    dropTarget(item, projectRow, project.id);
                }
                projectRow.append(item);
            }
            if (machines !== null) projectRow.append(machines);
            element.append(projectRow);
        }

        // Bottom row: the tabs of the project on screen, then `+`.
        const tabRow = div("ocp-tab-row");
        const rowTabs = message.tabs.filter((tab) => current !== null && tab.project === current.id);
        const rowIds = () => rowTabs.map((tab) => tab.id);
        const preload = preloader?.state(machine, message.tabs) ?? null;
        for (const tab of rowTabs) {
            const item = document.createElement("div");
            item.className = "ocp-tab" + (tab.id === message.active ? " ocp-tab-active" : "");
            if (tab.error) item.classList.add("ocp-tab-error");
            const hint =
                "Shift-click: " +
                (tab.pin ? "unpin from the comparison" : "pin into the comparison") +
                "\nCtrl+click: copy its pose and view onto the tab on screen";
            item.title = (tab.error ? `${tab.title}\n${tab.error}` : tab.title) + `\n${hint}`;
            const preloading = preload !== null && preload.run !== null && tab.key === preload.run.key;
            if ((loading && tab.id === message.active) || preloading) {
                const spinner = document.createElement("span");
                spinner.className = "ocp-tab-loading";
                spinner.title = "Loading the model";
                item.append(spinner);
            }
            const label = document.createElement("span");
            label.className = "ocp-tab-label";
            label.textContent = tab.label;
            item.append(label);
            if (tab === activeTab && tab.versions.length > 1) item.append(stepper(tab));
            if (tab.pin) item.append(pinBadge(tab.pin));
            if (tab.changed) item.append(changedDot());
            item.append(button("ocp-tab-close", "×", "Close", () => act("close", { id: tab.id })));
            item.addEventListener("click", (event) => {
                if (copying(event)) onCopy(tab);
                else if (event.shiftKey) act("pin", { id: tab.id });
                else select(tab.id);
            });
            // Middle click closes, as in a browser
            item.addEventListener("auxclick", (event) => {
                if (event.button === 1) act("close", { id: tab.id });
            });
            item.addEventListener("contextmenu", (event) => {
                event.preventDefault();
                event.stopPropagation();
                openContextMenu(event, tab);
            });
            draggable(item, tabRow, tab.id, rowIds, (index) => act("move", { id: tab.id, index }));
            dropTarget(item, tabRow, tab.id);
            tabRow.append(item);
        }
        const noticeText = message.notice || pageNotice;
        if (noticeText) {
            // Why a file did not open, gone with the next strip; or what a
            // Ctrl+click copied, gone after a few seconds.
            const notice = document.createElement("span");
            notice.className = "ocp-tab-notice";
            notice.textContent = noticeText;
            notice.title = noticeText;
            tabRow.append(notice);
        }
        const recent = message.recent ?? [];
        const project = current === null ? null : current.id;
        tabRow.append(
            button("ocp-tab-add", "+", "Open a 3D file, or reopen a closed tab", (event) =>
                openMenu(event.currentTarget, recent, project, closedTabs)
            )
        );
        if (preload !== null && (preload.run !== null || preload.missing > 0)) {
            const { run, missing } = preload;
            const text = run === null ? "preload all" : `preloading ${run.done + 1}/${run.total}`;
            const title =
                run === null
                    ? `Load the models of all tabs now, in every project (${missing} not loaded yet)`
                    : "Click to stop after this one";
            tabRow.append(
                button("ocp-tab-preload", text, title, () => preloader.toggle(machine, message.tabs, project))
            );
        }
        element.append(tabRow);
        document.title = machine === null ? message.title : `${message.title} (on ${machine})`;
        fit();
    }

    function redraw() {
        if (lastMessage !== null) handle(lastMessage);
    }

    function setLoading(now) {
        loading = now;
        redraw();
    }

    function setMachine(name) {
        machine = name;
    }

    function fit() {
        if (element.offsetHeight !== lastHeight) {
            lastHeight = element.offsetHeight;
            onResize();
        }
    }

    // The switch is there before the first `tabs` message, which never comes
    // from a machine that does not answer.
    if (machines !== null) {
        const row = div("ocp-project-row");
        row.append(machines);
        element.append(row);
    }

    return { handle, say, fit, setLoading, setMachine, redraw };
}
