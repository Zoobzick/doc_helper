(() => {
    const trigger = document.querySelector('.dh-search-trigger');
    const dialog = document.getElementById('dh-search');
    if (!trigger || !dialog) return;
    const input = dialog.querySelector('input');
    const results = dialog.querySelector('#ds-results');
    const message = dialog.querySelector('.ds-message');
    const selection = dialog.querySelector('.ds-selection');
    const back = dialog.querySelector('.ds-back');
    const forget = dialog.querySelector('.ds-forget');
    const storageKey = 'doc-helper:search:' + dialog.dataset.user;
    const icons = {
        acts: 'file-earmark-text', aook: 'file-earmark-check', projects: 'layers',
        passports: 'file-earmark-richtext', approvals: 'check2-square', directives: 'person-badge',
        organizations: 'buildings', batches: 'folder2-open', protocols: 'clipboard-data'
    };
    let timer, controller, active, composing = false;
    const normalize = () => input.value.trim().replace(/\s+/g, ' ');

    function recent() {
        try {
            const values = JSON.parse(sessionStorage.getItem(storageKey) || '[]');
            return values.filter(q => typeof q === 'string').slice(0, 5);
        } catch { return []; }
    }

    function remember(query) {
        try {
            const values = [query, ...recent().filter(q => q.toLowerCase() !== query.toLowerCase())];
            sessionStorage.setItem(storageKey, JSON.stringify(values.slice(0, 5)));
        } catch { /* Хранилище браузера отключено. */ }
    }

    function node(tag, className, text) {
        const element = document.createElement(tag);
        element.className = className;
        if (text) element.textContent = text;
        return element;
    }

    function action(text, click, className = '') {
        const button = node('button', className, text);
        button.type = 'button';
        button.addEventListener('click', click);
        return button;
    }

    function highlight(tag, text, pattern) {
        const element = node(tag, '');
        // Даже в длинном описании оставляем в кадре первое совпадение.
        const index = text.search(pattern);
        const start = index > 95 ? index - 50 : 0;
        const snippet = (start ? '…' : '') + text.slice(start, start + 210) + (text.length > start + 210 ? '…' : '');
        snippet.split(pattern).forEach((part, i) => {
            element.append(i % 2 ? node('mark', '', part) : part);
        });
        return element;
    }

    function select(item, announce = false) {
        active?.classList.remove('ds-current');
        active = item;
        if (selection) {
            selection.textContent = announce && item
                ? (item.innerText || item.textContent).trim().replace(/\s+/g, ' ')
                : '';
        }
        if (active) {
            active.classList.add('ds-current');
            active.scrollIntoView({block: 'nearest'});
        }
    }

    function reset() {
        clearTimeout(timer);
        controller?.abort();
        select(null);
        results.replaceChildren();
        results.scrollTop = 0;
        forget.hidden = true;
        back.hidden = true;
    }

    function showHistory() {
        const queries = recent();
        message.textContent = queries.length ? 'Недавние запросы в этой вкладке' : 'Введите хотя бы два символа. Например, бетон В25.';
        forget.hidden = !queries.length;
        queries.forEach(query => {
            const item = action(query, () => {
                input.value = query;
                search();
            }, 'ds-recent');
            item.prepend(node('i', 'bi bi-clock-history'));
            results.append(item);
        });
    }

    function render(groups, query, scope, page) {
        if (!groups.length) {
            message.textContent = 'Совпадений нет. Попробуйте другое слово или часть номера.';
            return;
        }
        const total = groups.reduce((sum, group) => sum + group.total, 0);
        message.textContent = scope ? 'Страница ' + page : 'Найдено: ' + total;
        const words = query.split(/[№\s]+/).filter(Boolean).sort((a, b) => b.length - a.length)
            .map(word => word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
        const pattern = new RegExp('(' + words.join('|') + ')', 'gi');
        for (const group of groups) {
            const heading = node('div', 'ds-group', group.label);
            heading.append(node('b', '', String(group.total)));
            if (!scope && group.more) heading.append(action('Показать все', () => search(group.key)));
            results.append(heading);
            group.items.forEach(row => {
                const link = node('a', 'ds-result');
                link.href = row.url;
                link.target = '_blank';
                link.rel = 'noopener';
                link.addEventListener('click', () => remember(query));
                link.addEventListener('auxclick', () => remember(query));
                const content = node('span', '');
                content.append(highlight('strong', row.title, pattern));
                if (row.detail) content.append(highlight('small', row.detail, pattern));
                link.append(node('i', 'bi bi-' + icons[group.key]), content, node('i', 'bi bi-arrow-up-right'));
                results.append(link);
            });
            if (scope && (page > 1 || group.more)) {
                const pages = node('div', 'ds-pages');
                if (page > 1) pages.append(action('← Назад', () => search(scope, page - 1)));
                if (group.more) pages.append(action('Далее →', () => search(scope, page + 1)));
                results.append(pages);
            }
        }
        select(results.querySelector('a'));
        results.scrollTop = 0;
    }

    async function search(scope = '', page = 1) {
        reset();
        input.focus();
        const query = normalize();
        if (!query) return showHistory();
        if (query.length < 2) {
            message.textContent = 'Введите ещё один символ.';
            return;
        }
        back.hidden = !scope;
        message.textContent = 'Поиск…';
        controller = new AbortController();
        const signal = controller.signal;
        try {
            const params = new URLSearchParams({q: query, scope, page});
            const response = await fetch(dialog.dataset.url + '?' + params, {signal});
            if (signal.aborted) return;
            if (response.redirected) {
                message.textContent = 'Сеанс завершён. Войдите в систему заново.';
                return;
            }
            const data = await response.json();
            if (signal.aborted) return;
            if (!response.ok) {
                message.textContent = data.error || 'Поиск недоступен. Повторите попытку.';
                return;
            }
            render(data.groups, query, scope, page);
        } catch {
            if (signal.aborted) return;
            message.textContent = 'Не удалось получить результаты.';
            results.append(action('Повторить', () => search(scope, page)));
        }
    }

    function schedule() {
        reset();
        if (composing) return;
        if (normalize().length < 2) return search();
        message.textContent = 'Поиск…';
        timer = setTimeout(search, 260);
    }

    function open() {
        if (!dialog.open) dialog.showModal();
        input.focus();
        input.select();
        search();
    }
    trigger.addEventListener('click', open);
    document.addEventListener('keydown', event => {
        if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || event.code !== 'KeyK') return;
        if (trigger.inert || document.querySelector('.modal.show, dialog[open]:not(#dh-search)')) return;
        event.preventDefault();
        open();
    });
    input.addEventListener('input', schedule);
    input.addEventListener('compositionstart', () => { composing = true; });
    input.addEventListener('compositionend', () => { composing = false; schedule(); });
    input.addEventListener('keydown', event => {
        if (event.isComposing) return;
        if (event.key === 'Enter') {
            event.preventDefault();
            if (active) active.click();
            else search();
        } else if (['ArrowDown', 'ArrowUp'].includes(event.key)) {
            event.preventDefault();
            const items = [...results.querySelectorAll('a,button')];
            const index = items.indexOf(active);
            const next = event.key === 'ArrowDown' ? index + 1 : (index <= 0 ? items.length - 1 : index - 1);
            if (items.length) select(items[next % items.length], true);
        }
    });
    dialog.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !event.isComposing) {
            event.preventDefault();
            dialog.close();
        }
    });
    dialog.querySelector('.ds-close').addEventListener('click', () => dialog.close());
    dialog.addEventListener('click', event => {
        if (event.target !== dialog) return;
        const rect = dialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom)
            dialog.close();
    });
    dialog.addEventListener('close', () => {
        reset();
        input.value = '';
        composing = false;
    });
    back.addEventListener('click', () => search());
    forget.addEventListener('click', () => {
        try { sessionStorage.removeItem(storageKey); } catch {}
        search();
    });
})();
