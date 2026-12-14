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
    // The tab on screen, as the last `tabs` message described it, for the keys.
    let activeTab = null;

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

    function div(className) {
        const d = document.createElement("div");
        d.className = className;
        return d;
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

    document.addEventListener("keydown", (event) => {
        if (event.key !== "[" && event.key !== "]") return;
        if (event.ctrlKey || event.metaKey || event.altKey) return;
        if (event.target instanceof HTMLElement && event.target.closest("input, textarea, [contenteditable]")) return;
        if (activeTab === null || activeTab.versions.length < 2) return;
        event.preventDefault();
        stepVersion(activeTab, event.key === "[" ? -1 : 1);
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

    /** `recent`: [{path, project}], most recent first; `project`: the id of the project on screen. */
    function openMenu(anchor, recent, project) {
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
        activeTab = message.tabs.find((tab) => tab.id === message.active) ?? null;
        const projects = message.projects ?? [];
        const current = projects.find((project) => project.active) ?? null;

        // Top row: the projects. Hidden while there are no tabs at all.
        if (projects.length > 0) {
            const projectRow = div("ocp-project-row");
            for (const project of projects) {
                const item = button("ocp-project", project.label, null, () => {
                    if (!project.active) act("select", { id: project.tab });
                });
                if (project.active) item.classList.add("ocp-project-active");
                if (project.changed) {
                    item.classList.add("ocp-project-changed");
                    item.append(changedDot());
                }
                projectRow.append(item);
            }
            element.append(projectRow);
        }

        // Bottom row: the tabs of the project on screen, then `+`.
        const tabRow = div("ocp-tab-row");
        for (const tab of message.tabs) {
            if (current === null || tab.project !== current.id) continue;
            const item = document.createElement("div");
            item.className = "ocp-tab" + (tab.id === message.active ? " ocp-tab-active" : "");
            if (tab.error) item.classList.add("ocp-tab-error");
            item.title = tab.error ? `${tab.title}\n${tab.error}` : tab.title;
            const label = document.createElement("span");
            label.className = "ocp-tab-label";
            label.textContent = tab.label;
            item.append(label);
            if (tab === activeTab && tab.versions.length > 1) item.append(stepper(tab));
            if (tab.changed) item.append(changedDot());
            item.append(button("ocp-tab-close", "×", "Close", () => act("close", { id: tab.id })));
            item.addEventListener("click", () => act("select", { id: tab.id }));
            // Middle click closes, as in a browser
            item.addEventListener("auxclick", (event) => {
                if (event.button === 1) act("close", { id: tab.id });
            });
            tabRow.append(item);
        }
        if (message.notice) {
            // Why a file did not open; gone with the next strip
            const notice = document.createElement("span");
            notice.className = "ocp-tab-notice";
            notice.textContent = message.notice;
            notice.title = message.notice;
            tabRow.append(notice);
        }
        const recent = message.recent ?? [];
        const project = current === null ? null : current.id;
        tabRow.append(
            button("ocp-tab-add", "+", "Open a 3D file", (event) => openMenu(event.currentTarget, recent, project))
        );
        element.append(tabRow);
        document.title = message.title;
        if (element.offsetHeight !== lastHeight) {
            lastHeight = element.offsetHeight;
            onResize();
        }
    }

    return { handle };
}
