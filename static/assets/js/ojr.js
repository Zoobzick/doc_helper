(() => {
    const byId = id => document.getElementById(id);
    const entries = JSON.parse(byId("journal-data").textContent);
    const actions = byId("ojr-actions");
    const query = byId("query");
    const selected = new Set();
    const pageSize = 100;
    let page = 0, found = [];
    const dateText = day => day.split("-").reverse().join(".");
    const normalize = s => s.trim().toLowerCase().replace(/\s+/g, " ");
    const body = byId("ojr-table").tBodies[0];

    function filter() {
        const words = normalize(query.value).split(" ");
        found = entries.filter(row => {
            const text = normalize(row.name) + " " + dateText(row.day) + " " + row.day;
            return words.every(word => text.includes(word));
        });
        page = 0;
        selected.clear();
        render();
    }

    function selection() {
        const rows = found.filter(row => selected.has(row.id));
        const count = rows.length;
        const same = count && rows.every(row => normalize(row.name) === normalize(rows[0].name));
        byId("same").disabled = !same;
        byId("clear").disabled = !count;
        if (byId("create-act")) byId("create-act").disabled = !count;
        byId("summary").textContent = count
            ? "Выбрано " + count + " · " + dateText(rows[count - 1].day)
                + (rows[count - 1].day === rows[0].day ? "" : " — " + dateText(rows[0].day))
                + (same ? "" : " · Разные работы")
            : "";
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
        byId("empty").hidden = !!found.length;
        byId("empty").textContent = entries.length ? "Совпадений нет" : "В журнале пока нет записей";
        byId("results").textContent = found.length ? (offset + 1) + "–" + (offset + visible.length) + " из " + found.length : "";
        byId("ojr-pages").hidden = !found.length;
        for (const [id, disabled] of [["prev", page === 0], ["next", offset + pageSize >= found.length]]) {
            byId(id).disabled = disabled;
            byId(id).parentElement.classList.toggle("disabled", disabled);
        }
        byId("all").disabled = !found.length;
        selection();
    }

    query.oninput = filter;
    query.onkeydown = event => {
        if (event.key === "Enter") event.preventDefault();
    };
    byId("reset-query").onclick = () => {
        query.value = "";
        filter();
        query.focus();
    };
    byId("prev").onclick = () => { page--; render(); };
    byId("next").onclick = () => { page++; render(); };
    byId("all").onclick = () => { found.forEach(row => selected.add(row.id)); selection(); };
    byId("clear").onclick = () => { selected.clear(); selection(); };
    byId("same").onclick = () => {
        const name = normalize(found.find(row => selected.has(row.id)).name);
        found.filter(row => normalize(row.name) === name).forEach(row => selected.add(row.id));
        selection();
    };
    actions.onsubmit = event => {
        if (!selected.size || (byId("same").disabled &&
            !confirm("Выбраны разные работы. Указать общее наименование в форме акта?"))) {
            event.preventDefault();
            return;
        }
        actions.elements.journal_ids.value = JSON.stringify([...selected]);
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
            const count = entries.filter(item => item.group === row.group).length;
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
        if (!confirm("Удалить запись за " + dateText(row.day) + "?\n" + row.name)) return;
        try {
            await post(endpoint(row, "delete"), new FormData(actions));
            entries.splice(entries.indexOf(row), 1);
            filter();
        } catch (error) { alert(error.message); }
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
                query.value = "";
            }
            entries.sort((a, b) => b.day.localeCompare(a.day) || a.id - b.id);
            filter();
            const saved = new Set(editing ? [editing] : result.rows);
            const target = found.findIndex(row => saved.has(row));
            if (target >= pageSize) { page = Math.floor(target / pageSize); render(); }
            if (event.submitter === byId("again")) {
                const day = fields.start.value;
                form.inert = false;
                openEditor();
                fields.start.value = fields.end.value = day;
                sync();
            } else dialog.close();
        } catch (error) { byId("error").textContent = error.message; }
        finally { saving = false; form.inert = false; }
    };
    dialog.oncancel = event => { if (saving) event.preventDefault(); };
    byId("cancel").onclick = dialog.querySelector(".btn-close").onclick = () => dialog.close();
    if (byId("new-entry")) byId("new-entry").onclick = () => openEditor();
    filter();
})();
