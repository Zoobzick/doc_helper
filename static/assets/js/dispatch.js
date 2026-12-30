(() => {
    const form = document.getElementById("dispatch");
    const list = document.getElementById("machines");
    const presets = JSON.parse(document.getElementById("dispatch-presets").textContent);
    const slingers = JSON.parse(document.getElementById("dispatch-slingers").textContent);
    const add = document.getElementById("add-machine");
    const total = form.elements["machines-TOTAL_FORMS"];
    const field = (row, key) => row.querySelector('[name$="-' + key + '"]');
    const rows = () => [...list.querySelectorAll(".machine")];
    const isCrane = value => /^(автокран|кран)(\s|$)/i.test(value.trim());
    for (const row of rows()) {
        const vehicle = field(row, "vehicle");
        if (isCrane(vehicle.value)) vehicle.dataset.autoCrane = "1";
    }

    function refresh() {
        const cards = rows();
        let cranes = false, units = 0;
        cards.forEach((card, index) => {
            const crane = field(card, "kind").value === "crane";
            cranes ||= crane;
            card.classList.toggle("is-crane", crane);
            card.querySelector("h3").textContent = "Позиция " + (index + 1);
            if (add) card.querySelector(".remove").disabled = cards.length === 1;
            for (const key of ["equipment", "route"]) {
                const input = field(card, key);
                input.disabled = input.closest(".dispatch-field").hidden = crane;
            }
            units += Number(field(card, "quantity").value) || 0;
            card.querySelectorAll(".duplicate").forEach(button => button.disabled = cards.length >= 30);
        });
        document.getElementById("dispatch-count").textContent = "Заявок — " + cards.length + " · Единиц техники — " + units;
        if (add) add.disabled = cards.length >= 30;
        const section = document.getElementById("crane");
        section.hidden = !cranes;
        section.querySelectorAll("input,textarea,select").forEach(input => input.disabled = !cranes);
    }

    function renumber() {
        const cards = rows();
        total.value = cards.length;
        cards.forEach((card, index) => {
            for (const el of card.querySelectorAll("[name], [id], [for]")) {
                for (const attr of ["name", "id", "for"]) {
                    if (el.hasAttribute(attr)) el.setAttribute(attr, el.getAttribute(attr).replace(/machines-\d+-/, "machines-" + index + "-"));
                }
            }
        });
        refresh();
    }

    function insert(source, duplicate) {
        const card = source.cloneNode(true);
        card.querySelectorAll(".errorlist").forEach(el => el.remove());
        card.querySelectorAll("input,select").forEach(input => {
            const key = input.name.split("-").pop();
            if (!duplicate) {
                delete input.dataset.autoCrane;
                delete input.dataset.suggested;
            }
            input.removeAttribute("aria-invalid");
            input.removeAttribute("aria-describedby");
            input.value = duplicate || ["start", "end", "hours"].includes(key)
                ? field(source, key).value : ({quantity: 1, kind: "dsm"}[key] || "");
        });
        source.after(card);
        renumber();
        field(card, "vehicle").focus();
    }
    add?.addEventListener("click", () => insert(list.lastElementChild, false));
    list.addEventListener("click", event => {
        const row = event.target.closest(".machine");
        if (event.target.closest(".duplicate")) insert(row, true);
        if (event.target.closest(".remove")) {
            row.remove();
            renumber();
        }
    });
    list.addEventListener("input", event => {
        const row = event.target.closest(".machine");
        const input = event.target;
        if (input === field(row, "vehicle")) {
            const name = input.value.trim().toLowerCase();
            const crane = isCrane(name);
            const preset = presets.find(([title]) => title.toLowerCase() === name);
            const kind = field(row, "kind");
            if (crane) {
                kind.value = "crane";
                input.dataset.autoCrane = "1";
            } else if (input.dataset.autoCrane || preset || /^газель(\s|$)/i.test(name)) {
                kind.value = "dsm";
                delete input.dataset.autoCrane;
            }
            const equipment = preset?.[1] || "";
            const work = crane ? "Монтаж опалубки" : preset?.[2] || "";
            for (const [key, value] of [["equipment", equipment], ["work", work]]) {
                const target = field(row, key);
                if (!target.value || target.value === target.dataset.suggested) {
                    target.value = target.dataset.suggested = value;
                }
            }
        }
        if (input === field(row, "start")) {
            const end = field(row, "end");
            if (!end.value || end.value === input.dataset.previous) end.value = input.value;
            input.dataset.previous = input.value;
        }
        refresh();
    });
    form.elements.slinger.addEventListener("input", event => {
        const match = slingers.find(row => row.name === event.target.value);
        form.elements.slinger_cert.value = match?.certificate || "";
        form.elements.slinger_date.value = match?.checked || "";
    });
    refresh();
})();
