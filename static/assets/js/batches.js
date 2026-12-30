(() => {
    const normalize = value => value.trim().toLowerCase().replace(/ё/g, 'е');
    const picker = document.getElementById('project-picker');
    const select = document.querySelector('select[name="multiple_projects"]');
    if (picker && select && !select.disabled) {
        const search = picker.querySelector('input[type="search"]');
        const selectedOnly = picker.querySelector('[data-selected]');
        const results = picker.querySelector('.batch-options');
        const count = picker.querySelector('[role=status]');
        const add = picker.querySelector('[data-select]');
        const remove = picker.querySelector('[data-deselect]');
        const options = Array.from(select.options).filter(option => !option.disabled && option.value);
        let matches = [];

        function updateCount() {
            count.textContent = 'Выбрано — ' + select.selectedOptions.length + ' · Найдено — ' + matches.length;
            add.disabled = !matches.some(option => !option.selected);
            remove.disabled = !matches.some(option => option.selected);
        }

        function render() {
            const query = normalize(search.value);
            matches = options.filter(option =>
                (!selectedOnly.checked || option.selected) && normalize(option.text).includes(query)
            );
            const fragment = document.createDocumentFragment();
            for (const option of matches) {
                const label = document.createElement('label');
                const box = document.createElement('input');
                box.type = 'checkbox';
                box.className = 'form-check-input';
                box.checked = option.selected;
                box.addEventListener('change', () => {
                    option.selected = box.checked;
                    if (selectedOnly.checked) {
                        matches = matches.filter(item => item.selected);
                        const next = label.nextElementSibling || label.previousElementSibling;
                        label.remove();
                        (next?.querySelector('input') || search).focus();
                    }
                    updateCount();
                });
                label.append(box, option.text);
                fragment.append(label);
            }
            if (!matches.length) fragment.append('Нет подходящих проектов');
            results.replaceChildren(fragment);
            updateCount();
        }

        for (const button of [add, remove]) {
            button.addEventListener('click', () => {
                for (const option of matches) option.selected = button === add;
                render();
            });
        }
        search.addEventListener('input', render);
        selectedOnly.addEventListener('change', render);
        // Keep the original multiple select as the only submitted field.
        select.hidden = true;
        search.id = 'batch-project-search';
        select.labels[0]?.setAttribute('for', search.id);
        document.getElementById('multiProjectHelp').hidden = true;
        picker.hidden = false;
        render();
        window.addEventListener('pageshow', render);
    }

    function bindFilter(root, rows, status, predicate, afterFilter) {
        const search = root.querySelector('input[type="search"]');
        const toggle = root.querySelector('input[type="checkbox"]');
        function apply() {
            const query = normalize(search.value);
            let visible = 0;
            const items = rows();
            for (const item of items) {
                item.hidden = !predicate(item, query, toggle.checked);
                if (!item.hidden) visible++;
            }
            afterFilter?.();
            status.textContent = visible ? (afterFilter ? 'Найдено ' : 'Показано ') + visible + ' из ' + items.length : 'Нет совпадений';
        }
        search.addEventListener('input', apply);
        toggle.addEventListener('change', apply);
        apply();
        return apply;
    }

    const filter = document.getElementById('project-filter');
    if (filter) {
        bindFilter(filter, () => document.querySelectorAll('[data-code][data-reviewed]'),
            filter.querySelector('[role=status]'), (item, query, pending) =>
                normalize(item.dataset.code).includes(query) && (!pending || item.dataset.reviewed === 'no'));
    }

    const content = document.getElementById('project-review-content');
    if (content) {
        const apply = bindFilter(document.getElementById('reviewSearch').parentElement,
            () => content.querySelectorAll('.project-review-table > tbody > tr[id]'),
            document.getElementById('reviewCount'), (row, query, notes) =>
                (!notes || row.querySelector('.project-review-notes')) &&
                normalize(row.cells[1].textContent).includes(query), () => {
                // A matching appendix must retain its parent even if the АОСР itself did not match.
                for (const group of content.querySelectorAll('.project-review-table > tbody')) {
                    const parent = group.querySelector('.project-review-row-act');
                    if (parent && group.querySelector(':scope > tr:not([hidden])')) parent.hidden = false;
                }
            });
        new MutationObserver(apply).observe(content, {childList: true});
    }

    document.querySelectorAll('.batch-tools input[type="search"], #project-picker input[type="search"], #actSearch')
        .forEach(search => search.addEventListener('keydown', event => {
            if (event.key === 'Enter') event.preventDefault();
        }));
})();
