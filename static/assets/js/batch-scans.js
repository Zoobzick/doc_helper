(() => {
    "use strict";
    const root = document.getElementById("batch-scans");
    if (!root) return;
    const form = document.getElementById("scan-upload-form");
    const status = document.getElementById("scan-status");
    const csrf = root.querySelector("[name=csrfmiddlewaretoken]")?.value;
    let active = false, cancelled = false, xhr = null, scanId = null;
    const fileInput = document.getElementById("scan-file");
    const dropzone = document.getElementById("scan-dropzone");
    const byId = id => document.getElementById("scan-" + id);
    const queue = [];
    let current = null, stopped = false;
    const formatSize = bytes => {
        const units = ["Б", "КиБ", "МиБ", "ГиБ"];
        let index = 0;
        while (bytes >= 1024 && index < 3) { bytes /= 1024; index++; }
        return bytes.toLocaleString("ru", {maximumFractionDigits: 1}) + " " + units[index];
    };
    function validateFile(file) {
        if (!file || !/\.(pdf|zip|7z|rar|tar|gz)$/i.test(file.name)) {
            return "Выберите PDF или архив ZIP, 7Z, RAR, TAR, GZ.";
        }
        if (Array.from(file.name).length > 255 || /[\\/\x00-\x1f]/.test(file.name)) {
            return "Проверьте имя файла. Допустимо до 255 символов.";
        }
        if (!file.size || file.size > 5 * 1024 ** 3) {
            return "Выберите непустой файл размером до 5 ГиБ.";
        }
        return "";
    }
    function updateProgress() {
        const total = queue.reduce((n, item) => n + (item.state === "invalid" ? 0 : item.file.size), 0);
        const sent = queue.reduce((n, item) => n + item.sent, 0);
        progress.value = total ? 100 * sent / total : 0;
        const saved = queue.filter(item => item.state === "saved").length;
        if (byId("empty")) byId("empty").hidden = saved > 0;
        const valid = queue.filter(item => item.state !== "invalid").length;
        byId("summary").textContent = valid
            ? `Сохранено ${saved} из ${valid} · Передано ${formatSize(sent)} из ${formatSize(total)}`
            : "Нет подходящих файлов";
    }

    function controls() {
        byId("progress-wrap").hidden = !queue.length;
        const waiting = queue.filter(item => item.state === "waiting").length;
        byId("start").hidden = active || !waiting;
        byId("start").textContent = waiting > 1 ? `Загрузить (${waiting})` : "Загрузить скан ИД";
        byId("retry").hidden = active || !queue.some(item => item.state === "error");
        byId("clear").hidden = active;
        byId("clear").textContent = queue.some(item => item.state === "saved" || item.confirmId || item.cleanupId)
            ? "Обновить страницу" : "Очистить список";
        byId("cancel").hidden = !active || stopped;
        for (const item of queue) {
            item.button.disabled = active && item !== current;
            item.button.hidden = ["saved", "confirm", "cleaning"].includes(item.state);
        }
        updateProgress();
    }

    function setState(item, state, text, refresh = true) {
        item.state = state;
        item.label.textContent = text;
        item.label.className = ["invalid", "error"].includes(state) ? "text-danger" :
            state === "saved" ? "text-success" : "text-muted";
        item.bar.hidden = state !== "sending";
        item.button.textContent = ({sending: "Отменить", error: "Повторить", cancelled: "Вернуть"})[state] || "Убрать";
        item.button.setAttribute("aria-label", item.button.textContent + " — " + item.file.name);
        if (refresh) controls();
    }

    function enqueue(files) {
        if (active) return;
        status.textContent = "";
        for (const file of files) {
            const row = document.createElement("li");
            row.className = "border-top py-2 small text-break";
            const name = document.createElement("strong");
            name.textContent = file.name + " · " + formatSize(file.size);
            const label = document.createElement("div");
            const bar = document.createElement("progress");
            bar.className = "w-100";
            bar.max = 100;
            bar.setAttribute("aria-label", file.name);
            const button = document.createElement("button");
            button.type = "button";
            button.className = "btn btn-sm btn-link float-end py-0";
            row.append(button, name, label, bar);
            byId("queue").append(row);
            const item = {file, row, button, label, bar, sent: 0};
            const error = validateFile(file) || (queue.some(i => i.file.name === file.name &&
                i.file.size === file.size && i.file.lastModified === file.lastModified) ? "Уже в очереди" : "");
            queue.push(item);
            setState(item, error ? "invalid" : "waiting", error || "В очереди", false);
            button.onclick = () => {
                if (item === current && item.state === "sending") return cancelCurrent();
                if (active) return;
                if (item.state === "error") return run([item]);
                if (item.state === "cancelled") return setState(item, "waiting", "В очереди");
                row.remove();
                queue.splice(queue.indexOf(item), 1);
                controls();
            };
        }
        controls();
    }
    fileInput?.addEventListener("change", () => {
        enqueue(fileInput.files);
        fileInput.value = "";
    });
    for (const name of ["dragenter", "dragover"]) {
        dropzone?.addEventListener(name, event => {
            event.preventDefault();
            if (event.dataTransfer) event.dataTransfer.dropEffect = active ? "none" : "copy";
            if (!active) dropzone.classList.add("is-drag-over");
        });
    }
    dropzone?.addEventListener("dragleave", event => {
        if (!dropzone.contains(event.relatedTarget)) dropzone.classList.remove("is-drag-over");
    });
    dropzone?.addEventListener("drop", event => {
        event.preventDefault();
        dropzone.classList.remove("is-drag-over");
        if (active) return;
        enqueue(event.dataTransfer?.files || []);
    });
    const startUrl = root.dataset.startUrl;
    const actionUrl = action => startUrl.replace(/start\/$/, `${scanId}/${action}/`);

    async function api(url, data = {}) {
        const response = await fetch(url, {
            method: "POST", credentials: "same-origin",
            headers: {"Content-Type": "application/json", "X-CSRFToken": csrf},
            body: JSON.stringify(data),
        });
        const payload = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(payload.error || "Не удалось выполнить запрос. Проверьте подключение и вход в приложение.");
        const valid = url === startUrl
            ? payload?.id && Number.isSafeInteger(payload.part_size) && payload.part_size > 0
            : url.endsWith("/part/") ? payload?.url : payload?.ok === true;
        if (!valid) {
            throw new Error("Не удалось подтвердить ответ сервера. Проверьте вход в приложение.");
        }
        return payload;
    }
    const progress = document.getElementById("scan-progress");
    function uploadPart(url, blob, offset, total) {
        return new Promise((resolve, reject) => {
            xhr = new XMLHttpRequest();
            xhr.open("PUT", url);
            xhr.timeout = 30 * 60 * 1000;
            xhr.upload.onprogress = event => {
                const percent = Math.min(99, Math.floor((offset + event.loaded) / total * 100));
                current.sent = Math.min(total, offset + event.loaded);
                current.bar.value = percent;
                current.label.textContent = `Передача · ${percent}%`;
                updateProgress();
            };
            xhr.onload = () => xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error("S3 не принял часть файла."));
            xhr.onerror = () => reject(new Error("Не удалось связаться с хранилищем. Проверьте сеть; если ошибка повторяется, сообщите администратору."));
            xhr.ontimeout = () => reject(new Error("Превышено время загрузки части файла."));
            xhr.onabort = () => reject(new Error("Загрузка отменена."));
            xhr.send(blob);
        });
    }
    function busy(value) {
        active = value;
        dropzone?.classList.toggle("is-disabled", value);
        dropzone?.classList.remove("is-drag-over");
        root.querySelectorAll("button[type=submit], input[type=file], .js-scan-delete").forEach(el => el.disabled = value);
        document.getElementById("scan-cancel").hidden = !value;
    }
    window.addEventListener("beforeunload", event => {
        if (active) { event.preventDefault(); event.returnValue = ""; }
    });
    function cancelCurrent() {
        if (current?.state !== "sending") return;
        cancelled = true;
        xhr?.abort();
        status.textContent = "Отменяем загрузку…";
    }
    byId("cancel")?.addEventListener("click", () => {
        stopped = true;
        cancelCurrent();
        controls();
    });
    byId("clear")?.addEventListener("click", async () => {
        if (queue.some(item => item.state === "saved" || item.confirmId || item.cleanupId)) {
            if (queue.some(item => item.state === "waiting" || item.state === "error") &&
                !await window.docConfirm("Очередь сбросится. Сохранённые сканы останутся в комплекте. Обновить страницу?", "Обновить")) return;
            window.location.reload();
            return;
        }
        queue.length = 0;
        byId("queue").replaceChildren();
        status.textContent = "";
        controls();
    });
    byId("retry")?.addEventListener("click", () => run(queue.filter(item => item.state === "error")));
    form?.addEventListener("submit", event => {
        event.preventDefault();
        return run(queue.filter(item => item.state === "waiting"));
    });

    async function run(items) {
        if (active || !items.length) return;
        stopped = false;
        busy(true);
        try {
            for (const item of items) {
                if (stopped) break;
                current = item;
                await uploadItem(item);
                current = null;
            }
        } finally {
            busy(false);
            controls();
        }
        if (queue.every(item => item.state === "saved")) {
            window.location.reload();
        } else {
            status.textContent = stopped ? "Очередь остановлена." : "Проверьте результаты загрузки.";
        }
    }

    async function transfer(file) {
        const upload = await api(startUrl, {name: file.name, size: file.size});
        scanId = upload.id;
        for (let offset = 0, number = 1; offset < file.size; offset += upload.part_size, number++) {
            const blob = file.slice(offset, offset + upload.part_size);
            for (let attempt = 0; attempt < 3; attempt++) {
                if (cancelled) throw new Error("Загрузка отменена.");
                try {
                    const {url} = await api(actionUrl("part"), {number});
                    if (cancelled) throw new Error("Загрузка отменена.");
                    await uploadPart(url, blob, offset, file.size);
                    break;
                } catch (error) {
                    if (cancelled || attempt === 2) throw error;
                    status.textContent = "Соединение прервано. Повторяем загрузку части…";
                    await new Promise(resolve => setTimeout(resolve, 1000 * (attempt + 1)));
                }
            }
        }
        if (cancelled) throw new Error("Загрузка отменена.");
    }

    async function uploadItem(item) {
        cancelled = false;
        scanId = item.confirmId || item.cleanupId || null;
        status.textContent = "Не закрывайте страницу до завершения загрузки.";
        try {
            if (item.cleanupId) {
                setState(item, "cleaning", "Отменяем прошлую загрузку…");
                await api(actionUrl("delete"));
                item.cleanupId = scanId = null;
                if (stopped) return setState(item, "waiting", "В очереди");
            }
            if (!item.confirmId) {
                item.bar.value = 0;
                setState(item, "sending", "Подготовка…");
                await transfer(item.file);
                item.confirmId = scanId;
            }
            // Retry only the idempotent finalization when a response was lost.
            item.sent = item.file.size;
            setState(item, "confirm", "Проверка и сохранение…");
            for (let attempt = 0; ; attempt++) {
                try { await api(actionUrl("complete")); break; }
                catch (error) { if (attempt === 2) throw error; }
            }
            item.confirmId = null;
            setState(item, "saved", "Сохранено");
            const link = document.createElement("a");
            link.href = actionUrl("download");
            link.textContent = "Скачать";
            item.row.append(link);
        } catch (error) {
            if (item.confirmId) {
                setState(item, "error", "Сохранение не подтверждено. Повторите проверку.");
                return;
            }
            item.sent = 0;
            if (scanId && !item.cleanupId) {
                setState(item, "cleaning", "Отменяем загрузку…");
                try { await api(actionUrl("delete")); } catch (_) { item.cleanupId = scanId; }
            }
            if (item.cleanupId) {
                setState(item, "error", "Не удалось отменить загрузку. Повторите или проверьте список сканов.");
            } else if (cancelled) {
                setState(item, "cancelled", "Загрузка отменена.");
            } else {
                setState(item, "error", error.message);
            }
        } finally {
            xhr = null;
        }
    }
    root.querySelectorAll(".js-scan-delete").forEach(button => button.addEventListener("click", async () => {
        if (!await window.docConfirm("Удалить этот скан и его файл из хранилища?", "Удалить", true)) return;
        button.disabled = true;
        try { await api(button.dataset.url); window.location.reload(); }
        catch (error) { status.textContent = error.message; button.disabled = false; }
    }));
})();
