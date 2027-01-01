(() => {
    const button = document.querySelector(".dh-header .toggle-sidebar-btn");
    const nav = document.getElementById("sidebar");
    if (!button || !nav) return;

    // При смене режима переносим ту же кнопку вместе с обработчиками.
    const header = button.parentElement;
    const desktop = matchMedia("(min-width: 1200px)");
    const shade = document.querySelector(".dh-shade");
    const body = document.body;
    const key = "doc-helper:compact:" + button.dataset.user;
    const background = document.querySelectorAll(
        "#main, #footer, .dh-brand, .dh-search-trigger, .dh-header .dropdown, .dh-skip, .back-to-top"
    );
    let compact = false;
    let mobileOpen = false;
    try {
        compact = localStorage.getItem(key) === "1";
    } catch { /* Настройка останется доступна до конца просмотра страницы. */ }

    function sync() {
        const container = desktop.matches ? nav : header;
        if (button.parentElement !== container) {
            const focused = document.activeElement === button;
            container.prepend(button);
            if (focused) button.focus();
        }
        const small = desktop.matches && compact;
        const overlay = !desktop.matches && mobileOpen;
        const expanded = desktop.matches ? !small : overlay;
        body.classList.toggle("dh-compact", small);
        body.classList.toggle("dh-open", overlay);
        nav.inert = !desktop.matches && !overlay;
        shade.hidden = !overlay;
        background.forEach(node => { node.inert = overlay; });
        button.setAttribute("aria-expanded", String(expanded));
        const label = desktop.matches
            ? (small ? "Развернуть меню" : "Свернуть меню")
            : (overlay ? "Закрыть меню" : "Открыть меню");
        button.title = label;
        button.setAttribute("aria-label", label);
    }

    function setCompact(value) {
        compact = value;
        try { localStorage.setItem(key, value ? "1" : "0"); } catch {}
        sync();
    }

    function closeMobile() {
        if (!mobileOpen) return;
        mobileOpen = false;
        sync();
        button.focus();
    }

    button.addEventListener("click", () => {
        if (desktop.matches) return setCompact(!compact);
        if (mobileOpen) return closeMobile();
        mobileOpen = true;
        sync();
        nav.querySelector("a, summary")?.focus();
    });
    nav.addEventListener("click", event => {
        const summary = event.target.closest("summary");
        if (summary && desktop.matches && compact) {
            event.preventDefault();
            setCompact(false);
            summary.parentElement.open = true;
            summary.focus();
        }
    });
    shade.addEventListener("click", closeMobile);
    document.addEventListener("keydown", event => {
        if (event.key === "Escape" && mobileOpen) closeMobile();
    });
    desktop.addEventListener("change", () => {
        mobileOpen = false;
        const leavingMenu = !desktop.matches && nav.contains(document.activeElement);
        sync();
        if (leavingMenu) button.focus();
    });
    window.addEventListener("pageshow", () => {
        mobileOpen = false;
        try { compact = localStorage.getItem(key) === "1"; } catch {}
        sync();
    });
    sync();
})();
