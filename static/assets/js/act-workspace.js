(() => {
    const form = document.getElementById("act-form");
    const submit = document.getElementById("act-submit");
    const draft = form.elements.namedItem("is_draft");
    const normalText = submit.textContent.trim();
    function updateSubmit() {
        submit.textContent = draft.checked ? "Сохранить черновик" : normalText;
    }
    if (draft) {
        draft.setAttribute("aria-describedby", "draft-help");
        draft.addEventListener("change", updateSubmit);
        updateSubmit();
    }

    const links = [...form.querySelectorAll(".act-sections a")];
    let scheduled = false;
    function updateSection() {
        if (scheduled) return;
        scheduled = true;
        requestAnimationFrame(() => {
            scheduled = false;
            const bottom = window.scrollY + innerHeight >= document.documentElement.scrollHeight - 2;
            let current = links[0];
            for (const link of links) {
                const section = document.querySelector(link.hash);
                if (!section) continue;
                const top = section.getBoundingClientRect().top;
                if (bottom || top <= 175) current = link;
                // Several short sections may share the same final scroll position.
                if (bottom && link.hash === location.hash && top >= 110 && top < innerHeight) break;
            }
            if (current.hasAttribute("aria-current")) return;
            links.forEach(link => link.removeAttribute("aria-current"));
            current.setAttribute("aria-current", "location");
        });
    }
    window.addEventListener("scroll", updateSection, {passive: true});
    window.addEventListener("resize", updateSection);
    window.addEventListener("hashchange", updateSection);
    new ResizeObserver(updateSection).observe(form);

    for (const [id, selector, name] of [
        ["approvalsTable", "tr[data-approval-id]", "approvals"],
        ["materials-table", "tr.material-row", "materials"],
        ["attachments-table", "tr.attachment-row", "documents"],
    ]) {
        const table = document.getElementById(id);
        const count = form.querySelector('[data-count="' + name + '"]');
        const headings = [...table.tHead.rows[0].cells].map(cell => cell.textContent.trim());
        function refreshRows() {
            const rows = [...table.tBodies[0].querySelectorAll(selector)]
                .filter(row => !row.hidden && row.style.display !== "none");
            count.textContent = rows.length;
            for (const row of rows) {
                for (const cell of row.cells) {
                    const title = headings[cell.cellIndex];
                    if (!title) continue;
                    cell.dataset.field = title;
                    for (const field of cell.querySelectorAll('input:not([type="hidden"]), textarea, select')) {
                        if (field.labels?.length || field.hasAttribute("aria-label")) continue;
                        field.setAttribute("aria-label", field.name.endsWith("doc_date_to") ? "Дата окончания" : title);
                    }
                }
            }
        }
        refreshRows();
        new MutationObserver(refreshRows).observe(table.tBodies[0], {
            childList: true, subtree: true, attributes: true, attributeFilter: ["style", "hidden"],
        });
    }
})();
