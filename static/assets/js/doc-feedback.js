(() => {
    "use strict";
    const dialog = document.getElementById("doc-confirm");
    const [cancel, accept] = dialog.querySelectorAll("button");
    let pending = false;
    window.docConfirm = (message, action = "Продолжить", danger = false) => {
        if (pending) return Promise.resolve(false);
        pending = true;
        // Keep focus inside an existing Bootstrap focus trap, if present.
        const container = document.querySelector(".modal.show, .offcanvas.show") ||
            document.activeElement?.closest("dialog[open]") || document.body;
        container.append(dialog);
        dialog.querySelector("h2").textContent = danger ? "Подтвердите удаление" : "Подтвердите действие";
        dialog.querySelector("p").textContent = message;
        accept.className = danger ? "btn btn-danger" : "btn btn-primary";
        accept.textContent = action;
        dialog.returnValue = "";
        cancel.onclick = () => dialog.close("cancel");
        accept.onclick = () => dialog.close("accept");
        return new Promise(resolve => {
            dialog.addEventListener("close", () => {
                pending = false;
                document.body.append(dialog);
                resolve(dialog.returnValue === "accept");
            }, {once: true});
            dialog.showModal();
        });
    };

    document.addEventListener("htmx:confirm", async event => {
        const {question, issueRequest, elt} = event.detail;
        if (!question) return;
        event.preventDefault();
        if (await window.docConfirm(question, "Удалить", true) && elt.isConnected) issueRequest(true);
    });
    for (const name of ["htmx:sendError", "htmx:responseError", "htmx:timeout"]) {
        document.addEventListener(name, event => {
            const status = event.detail.xhr?.status;
            const reason = status === 403 ? "Проверьте права доступа и срок действия сеанса."
                : status === 404 ? "Запись не найдена. Проверьте, доступна ли она в реестре."
                : "Нет подтверждения от сервера. Проверьте результат перед повтором.";
            window.showDocToast(reason, "error");
        });
    }

    const approved = new WeakSet();
    const busy = new Map();
    document.addEventListener("submit", async event => {
        const form = event.target;
        if (busy.has(form)) {
            event.preventDefault();
            event.stopImmediatePropagation();
            return;
        }
        if (approved.has(form) || !form.dataset.confirm || event.defaultPrevented) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        const button = event.submitter;
        const danger = /^(Удалить|Убрать)/.test(form.dataset.confirm);
        const action = form.dataset.confirm.startsWith("Убрать") ? "Убрать" : danger ? "Удалить" : "Перевести";
        const ok = await window.docConfirm(form.dataset.confirm, action, danger);
        if (!ok || !form.isConnected || (button && (button.form !== form || button.disabled))) return;
        approved.add(form);
        try { form.requestSubmit(button || undefined); }
        finally { approved.delete(form); }
    }, true);

    function unlock(form) {
        const entry = busy.get(form);
        if (!entry) return;
        clearTimeout(entry.timer);
        form.removeAttribute("aria-busy");
        entry.button?.removeAttribute("data-doc-busy");
        busy.delete(form);
    }
    // Only ordinary navigation posts. AJAX and downloads manage their own lifecycle.
    window.addEventListener("submit", event => {
        const form = event.target;
        if (event.defaultPrevented || !form.matches("form[data-save],form[data-confirm]") ||
            form.method !== "post" || form.target || event.submitter?.formTarget) return;
        const button = event.submitter;
        form.setAttribute("aria-busy", "true");
        // Disabling the submitter would discard its name/value in the request.
        button?.setAttribute("data-doc-busy", "");
        const timer = setTimeout(() => {
            unlock(form);
            window.showDocToast("Нет подтверждения от сервера. Проверьте результат в реестре перед повторной отправкой.", "warning");
        }, 90000);
        busy.set(form, {button, timer});
    });
    window.addEventListener("pageshow", () => { for (const form of busy.keys()) unlock(form); });
    document.addEventListener("invalid", event => {
        const field = event.target;
        if (!field.form?.hasAttribute("data-save")) return;
        field.classList.add("doc-invalid");
        field.addEventListener("input", () => field.classList.remove("doc-invalid"), {once: true});
    }, true);
})();
