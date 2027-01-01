(() => {
    const byId = id => document.getElementById(id);
    const entries = JSON.parse(byId("journal-data").textContent);
    const actions = byId("ojr-actions");
    const query = byId("query");
    const from = byId("ojr-from"), to = byId("ojr-to");
    const returnKey = "ojr-return:" + byId("ojr").dataset.user;
    const feedback = byId("ojr-feedback");
    const selected = new Set();
    const pageSize = 100;
    let page = 0, found = [];
    const dateText = day => day.split("-").reverse().join(".");
    const normalize = s => s.trim().toLowerCase().replace(/\s+/g, " ");
    const body = byId("ojr-table").tBodies[0];

    function filter(requestedPage = 0) {
        feedback.textContent = "";
        const invalid = !!(from.value && to.value && from.value > to.value);
        byId("ojr-period-error").hidden = !invalid;
        to.setAttribute("aria-invalid", String(invalid));
        const words = normalize(query.value).split(" ");
        found = entries.filter(row => {
            if ((from.value && row.day < from.value) || (to.value && row.day > to.value)) return false;
            const text = normalize(row.name) + " " + dateText(row.day) + " " + row.day;
            return words.every(word => text.includes(word));
        });
        page = Math.max(0, Math.min(requestedPage, Math.ceil(found.length / pageSize) - 1));
        selected.clear();
        render();
    }

    function selection() {
        const rows = found.filter(row => selected.has(row.id));
        const count = rows.length;
        const same = count && rows.every(row => normalize(row.name) === normalize(rows[0].name));
        actions.classList.toggle("has-selection", !!count);
        byId("same").disabled = !same;
        byId("clear").disabled = !count;
        if (byId("create-act")) byId("create-act").disabled = !count;
        byId("summary").textContent = count
            ? "Выбрано " + count + " · " + dateText(rows[count - 1].day)
                + (rows[count - 1].day === rows[0].day ? "" : " — " + dateText(rows[0].day))
                + (rows.every(row => row.name === rows[0].name) ? "" : " · Укажите общее название в акте")
                + " · Изменение фильтров снимет выбор"
            : "Отметьте строку, чтобы выбрать работы с таким же названием";
        for (const tr of body.rows) {
            const checked = selected.has(Number(tr.dataset.id));
            tr.classList.toggle("table-active", checked);
            tr.querySelector("input").checked = checked;
        }
    }

    function render() {
        body.replaceChildren();
        const offset = page * pageSize;
        const visible = found.slice(offset, offset + pageSize);
        for (const row of visible) {
            const tr = body.insertRow();
            tr.dataset.id = row.id;
            const date = tr.insertCell();
            date.className = "text-center";
            date.innerHTML = '<input class="form-check-input me-2" type="checkbox"><time></time>';
            date.querySelector("time").textContent = dateText(row.day);
            date.querySelector("input").setAttribute("aria-label", dateText(row.day) + " " + row.name);
            const cell = tr.insertCell();
            cell.innerHTML = '<div class="d-flex flex-wrap gap-2 align-items-center"><span class="work"></span><div class="ms-auto d-flex gap-2"></div></div>';
            cell.querySelector(".work").textContent = row.name;
            cell.firstChild.lastChild.append(byId("tools").content.cloneNode(true));
            tr.onclick = event => {
                const button = event.target.closest("button");
                if (button) {
                    if (button.dataset.action === "delete") remove(row);
                    else openEditor(row, button.dataset.action === "edit");
                    return;
                }
                if (selected.has(row.id)) selected.delete(row.id);
                else selected.add(row.id);
                selection();
            };
        }
        byId("ojr-total").textContent = entries.length;
        byId("ojr-found").textContent = "Найдено " + found.length + " из " + entries.length;
        byId("empty").hidden = !!found.length || !byId("ojr-period-error").hidden;
        byId("empty").textContent = entries.length ? "Совпадений нет. Измените период или сбросьте фильтры." : "В журнале пока нет записей";
        byId("results").textContent = found.length ? (offset + 1) + "–" + (offset + visible.length) + " из " + found.length : "";
        byId("ojr-pages").hidden = found.length <= pageSize;
        for (const [id, disabled] of [["prev", page === 0], ["next", offset + pageSize >= found.length]]) {
            byId(id).disabled = disabled;
            byId(id).parentElement.classList.toggle("disabled", disabled);
        }
        byId("all").disabled = !found.length;
        selection();
    }

    for (const input of [query, from, to]) {
        input.oninput = () => filter();
        input.onkeydown = event => {
            if (event.key === "Enter") event.preventDefault();
        };
    }
    byId("reset-query").onclick = () => {
        query.value = from.value = to.value = "";
        filter();
        query.focus();
    };
    function turnPage(delta) {
        page += delta;
        render();
        byId("ojr").scrollIntoView({block: "start"});
    }
    byId("prev").onclick = () => turnPage(-1);
    byId("next").onclick = () => turnPage(1);
    byId("all").onclick = () => { found.forEach(row => selected.add(row.id)); selection(); };
    byId("clear").onclick = () => { selected.clear(); selection(); };
    byId("same").onclick = () => {
        const name = normalize(found.find(row => selected.has(row.id)).name);
        found.filter(row => normalize(row.name) === name).forEach(row => selected.add(row.id));
        selection();
    };
    let accepted = false;
    actions.onsubmit = async event => {
        const rows = found.filter(row => selected.has(row.id));
        if (!rows.length) return event.preventDefault();
        if (!accepted && rows.some(row => row.name !== rows[0].name)) {
            event.preventDefault();
            if (await window.docConfirm("Выбраны разные работы. Указать общее наименование в форме акта?", "Продолжить")) {
                accepted = true;
                try { actions.requestSubmit(event.submitter || undefined); }
                finally { accepted = false; }
            }
            return;
        }
        actions.elements.journal_ids.value = JSON.stringify([...selected]);
        try {
            sessionStorage.setItem(returnKey, JSON.stringify({
                query: query.value, from: from.value, to: to.value, page,
                rows: rows.map(row => [row.id, row.day, row.name]),
            }));
        } catch { /* The form still works without browser storage. */ }
    };

    const dialog = byId("ojr-dialog");
    const form = byId("editor");
    const fields = form.elements;
    const work = byId("work");
    const steelName = fields["steel-name"];
    const first = fields["steel-start"], last = fields["steel-end"];
    const duration = byId("duration");
    const concrete = /^\s*бетонирование(?=\s|$)/i;
    const waterproofing = /^\s*(?:(?:устройство|защита|(?:[123](?:-?(?:ый|ой|й))?|дополнительный|доп\.?)\s+слой)\s+)?гидроизоляци[яию](?=\s|$)/i;
    const layers = Array.from(byId("layers").querySelectorAll("[name=layer]"), box => ({
        box,
        name: fields[box.value + "-name"],
        start: fields[box.value + "-start"],
        end: fields[box.value + "-end"],
    }));
    let editing, customName, saving = false;
    const days = (start, end) => (end.valueAsNumber - start.valueAsNumber) / 86400000 + 1;
    const shift = (field, n) => {
        if (!field.value || !Number.isInteger(n) || Math.abs(n) > 366) return "";
        return new Date(field.valueAsNumber + n * 86400000).toISOString().slice(0, 10);
    };

    function syncPeriod(start, end, changed) {
        if (changed === start && (!end.value || end.value < start.value || end.value === start.dataset.previous)) {
            end.value = start.value;
        }
        start.dataset.previous = start.value;
        end.min = start.value;
    }

    function syncLayers(changed) {
        const from = byId("ojr-from"), to = byId("ojr-to");
    const returnKey = "ojr-return:" + byId("ojr").dataset.user;
    const feedback = byId("ojr-feedback");
    const selected = layers.filter(layer => layer.box.checked);
        let total = 0;
        for (const {box, name, start, end} of layers) {
            const details = name.closest("fieldset");
            details.hidden = details.disabled = !box.checked;
            if (!box.checked) continue;
            if (changed === name) name.dataset.custom = "yes";
            if (!name.dataset.custom) name.value = work.value.replace(waterproofing, box.dataset.title);
            if (changed === box && selected.length === 1 && !start.value) {
                start.value = fields.start.value;
                end.value = fields.end.value;
            }
            syncPeriod(start, end, changed);
            total += end.validity.valid && start.validity.valid ? days(start, end) : NaN;
        }
        return total;
    }

    function sync(event) {
        const changed = event?.target;
        fields.day.disabled = fields.whole.checked;
        byId("ojr-whole-warning").hidden = !editing || !fields.whole.checked;
        if (editing) return;
        const layered = fields.waterproofing.checked;
        byId("water-option").hidden = !layered && !waterproofing.test(work.value);
        byId("layers").hidden = byId("layers").disabled = !layered;
        byId("main-period").hidden = byId("main-period").disabled = layered;
        const eligible = !layered && concrete.test(work.value);
        byId("steel-option").hidden = !eligible;
        if (!eligible) fields.reinforce.checked = false;
        const active = fields.reinforce.checked;
        byId("steel").hidden = byId("steel").disabled = !active;
        if (layered) {
            const total = syncLayers(changed);
            byId("count").textContent = total === 0 ? "Выберите хотя бы один вид работ" :
                total > 0 ? "Всего записей — " + total : "Укажите даты для каждой выбранной работы";
            return;
        }
        syncPeriod(fields.start, fields.end, changed);
        if (changed === steelName) customName = true;
        if (!customName) steelName.value = work.value.replace(concrete, "Армирование");
        if (active) {
            if (changed === fields.start || changed === fields.reinforce) last.value = shift(fields.start, -1);
            last.max = shift(fields.start, -1);
            if ([fields.start, fields.reinforce, duration].includes(changed)) {
                first.value = shift(last, 1 - duration.valueAsNumber);
            } else if (changed === first || changed === last) {
                duration.value = days(first, last) || "";
            }
            first.max = last.value;
        }
        const total = days(fields.start, fields.end) + (active ? days(first, last) : 0);
        byId("count").textContent = total > 0 ? "По одной записи на каждый календарный день. Всего — " + total : "Проверьте даты";
    }

    function openEditor(row, edit = false) {
        form.reset();
        byId("ojr-saved").textContent = "";
        for (const layer of layers) delete layer.name.dataset.custom;
        editing = edit ? row : null;
        customName = false;
        byId("error").textContent = "";
        byId("editor-title").textContent = edit ? "Изменить запись" : row ? "Создать на основании" : "Добавить записи в ОЖР";
        work.value = row?.name || "";
        byId("editing").hidden = byId("editing").disabled = !edit;
        byId("adding").hidden = byId("adding").disabled = edit;
        byId("again").hidden = byId("again").disabled = edit;
        const today = new Date();
        fields.day.value = fields.start.value = fields.end.value = row?.day ||
            new Date(today.getTime() - today.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
        if (edit) {
            const group = entries.filter(item => item.group === row.group);
            const count = group.length;
            byId("ojr-whole-warning").textContent = "Изменятся все записи группы с "
                + dateText(group[count - 1].day) + " по " + dateText(group[0].day)
                + ", включая записи вне поиска. Даты сохранятся.";
            byId("size").textContent = count;
            fields.whole.parentElement.hidden = count < 2;
        }
        sync();
        if (!dialog.open) dialog.showModal();
        work.focus();
    }

    async function post(url, data) {
        const response = await fetch(url, {method: "POST", body: data});
        const result = await response.json().catch(() => null);
        if (!response.ok || !result) throw new Error(result?.error || "Не удалось сохранить. Обновите страницу и проверьте доступ.");
        return result;
    }

    const endpoint = (row, action) => new URL("../" + row.id + "/" + action + "/", form.action);
    async function remove(row) {
        if (!await window.docConfirm("Удалить запись за " + dateText(row.day) + "?\n" + row.name, "Удалить", true)) return;
        try {
            await post(endpoint(row, "delete"), new FormData(actions));
            entries.splice(entries.indexOf(row), 1);
            filter(page);
            feedback.textContent = "Удалена запись за " + dateText(row.day) + ".";
        } catch (error) { window.showDocToast("Не удалось подтвердить удаление. Проверьте запись в журнале.", "error"); }
    }

    form.oninput = sync;
    form.onsubmit = async event => {
        event.preventDefault();
        if (saving) return;
        if (!editing && fields.waterproofing.checked && !layers.some(layer => layer.box.checked)) {
            byId("error").textContent = "Выберите хотя бы один вид работ по гидроизоляции.";
            return;
        }
        const data = new FormData(form);
        saving = true;
        form.inert = true;
        try {
            const result = await post(editing ? endpoint(editing, "edit") : form.action, data);
            if (editing) {
                for (const row of entries) {
                    if (row === editing || (fields.whole.checked && row.group === editing.group)) row.name = work.value.trim();
                }
                if (!fields.whole.checked) editing.day = fields.day.value;
            } else {
                entries.push(...result.rows);
                query.value = from.value = to.value = "";
            }
            entries.sort((a, b) => b.day.localeCompare(a.day) || a.id - b.id);
            filter(editing ? page : 0);
            const saved = new Set(editing ? [editing] : result.rows);
            const target = found.findIndex(row => saved.has(row));
            if (target >= 0 && Math.floor(target / pageSize) !== page) {
                page = Math.floor(target / pageSize);
                render();
            }
            feedback.textContent = editing
                ? (fields.whole.checked ? "Наименование изменено во всей группе." : "Запись изменена.")
                : "Добавлено записей — " + result.rows.length + ".";
            if (target < 0) feedback.textContent += " Запись вне текущего фильтра.";
            if (event.submitter === byId("again")) {
                const day = fields.start.value;
                form.inert = false;
                openEditor();
                byId("ojr-saved").textContent = feedback.textContent;
                fields.start.value = fields.end.value = day;
                sync();
            } else {
                dialog.close();
                if (target >= 0) body.rows[target % pageSize].scrollIntoView({block: "center"});
            }
        } catch (error) { byId("error").textContent = error.message; }
        finally { saving = false; form.inert = false; }
    };
    dialog.oncancel = event => { if (saving) event.preventDefault(); };
    byId("cancel").onclick = dialog.querySelector(".btn-close").onclick = () => dialog.close();
    if (byId("new-entry")) byId("new-entry").onclick = () => openEditor();
    function restoreSelection() {
        if (location.hash !== "#from-act") return false;
        try {
            const state = JSON.parse(sessionStorage.getItem(returnKey));
            if (!state) return false;
            sessionStorage.removeItem(returnKey);
            query.value = state.query;
            from.value = state.from;
            to.value = state.to;
            filter(state.page);
            const previous = new Map(state.rows.map(([id, day, name]) => [id, {day, name}]));
            for (const row of found) {
                const old = previous.get(row.id);
                if (old && old.day === row.day && old.name === row.name) selected.add(row.id);
            }
            selection();
            if (selected.size !== previous.size) {
                feedback.textContent = "Часть записей изменилась или удалена. Проверьте выбор.";
            }
            return true;
        } catch { return false; }
    }
    if (!restoreSelection()) filter();
})();
