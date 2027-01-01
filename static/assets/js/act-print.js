(() => {
    const form = document.getElementById("act-print");
    const button = form.querySelector("button");
    const status = document.getElementById("act-print-status");
    let frame, url;

    form.addEventListener("submit", async event => {
        event.preventDefault();
        if (button.disabled) return;
        button.disabled = true;
        frame?.remove();
        if (url) URL.revokeObjectURL(url);
        status.textContent = "Собираем комплект для двусторонней печати…";
        const data = new FormData(form);
        try {
            const send = () => fetch(form.action, {method: "POST", body: data});
            let response = await send();
            let missing = [];
            if (response.status === 409) {
                missing = (await response.json()).missing;
                const message = "Нет доступного PDF для следующих позиций\n\n" +
                    missing.join("\n") + "\n\nПечатать без них?";
                if (!await window.docConfirm(message, "Печатать без них")) {
                    status.textContent = "Печать отменена.";
                    return;
                }
                missing.forEach(label => data.append("missing", label));
                response = await send();
            }
            const type = response.headers.get("Content-Type") || "";
            if (!response.ok || !type.startsWith("application/pdf")) {
                const result = type.includes("application/json") ? await response.json() : {};
                status.textContent = result.error || "Комплект не готов. Обновите карточку и повторите попытку.";
                return;
            }
            url = URL.createObjectURL(await response.blob());
            const link = document.createElement("a");
            link.href = url;
            link.target = "_blank";
            link.rel = "noopener";
            link.textContent = "Открыть PDF";
            const sheets = response.headers.get("X-Print-Sheets");
            status.textContent = (missing.length ? "Пропущено позиций — " + missing.length + ". " : "") +
                "Листов — " + sheets + ". Выберите двустороннюю печать по длинному краю и 1 копию. ";
            status.append(link);
            frame = document.createElement("iframe");
            frame.title = "Печать АОСР";
            frame.style.cssText = "position:fixed;left:-10000px;width:1px;height:1px;border:0";
            frame.addEventListener("load", () => {
                try {
                    frame.contentWindow.print();
                } catch {
                    status.append(" Для печати откройте PDF.");
                }
            }, {once: true});
            frame.src = url;
            document.body.append(frame);
        } catch {
            status.textContent = "Не удалось получить комплект. Проверьте соединение и повторите попытку.";
        } finally {
            button.disabled = false;
        }
    });
})();
