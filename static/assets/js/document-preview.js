(() => {
    const panel = document.getElementById('pdfPreview');
    if (!panel) return;

    const frame = panel.querySelector('iframe');
    const heading = panel.querySelector('h2');
    const open = panel.querySelector('[data-open-pdf]');
    const message = panel.querySelector('.doc-preview-message');
    const status = message.querySelector('[role=status]');
    const retry = panel.querySelector('[data-retry-pdf]');
    const controls = document.querySelectorAll('[data-preview-url]');
    let current = null;
    let request = null;
    let objectURL = null;

    function clear() {
        request?.abort();
        frame.hidden = true;
        frame.removeAttribute('src');
        if (objectURL) URL.revokeObjectURL(objectURL);
        objectURL = null;
        current?.setAttribute('aria-expanded', 'false');
        current = null;
    }

    function close() {
        const trigger = current;
        clear();
        panel.hidden = true;
        trigger?.focus();
    }

    function report(text, failed = false) {
        frame.hidden = true;
        message.hidden = false;
        retry.hidden = !failed;
        status.textContent = text;
    }

    async function show(button) {
        clear();
        current = button;
        current.setAttribute('aria-expanded', 'true');
        frame.title = heading.textContent = button.dataset.previewTitle || button.textContent.trim();
        open.href = button.dataset.previewUrl;
        panel.hidden = false;
        heading.focus({preventScroll: true});


        // Keep native streaming for stored drawings, which can be very large.
        if (button.hasAttribute('data-stored-file')) {
            message.hidden = true;
            frame.src = open.href;
            frame.hidden = false;
            panel.scrollIntoView({block: 'nearest'});
            return;
        }

        // Generated documents can fail during conversion. Never embed an HTML error page.
        const controller = new AbortController();
        request = controller;
        report('Подготавливаем PDF…');
        panel.scrollIntoView({block: 'nearest'});
        try {
            const response = await fetch(open.href, {signal: controller.signal, cache: 'no-store'});
            if (controller.signal.aborted) return;
            if (response.status === 403 || response.status === 401) {
                report('Нет доступа к документу.', true);
                return;
            }
            if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== 'application/pdf') {
                throw new Error('PDF unavailable');
            }
            const file = await response.blob();
            if (controller.signal.aborted) return;
            if (!file.size) throw new Error('Empty PDF');
            objectURL = URL.createObjectURL(file);
            frame.src = objectURL;
            message.hidden = true;
            frame.hidden = false;
        } catch {
            if (!controller.signal.aborted) report('Не удалось получить PDF. Повторите попытку или откройте файл в новой вкладке.', true);
        }
    }

    controls.forEach(button => {
        button.setAttribute('aria-controls', panel.id);
        button.setAttribute('aria-expanded', 'false');
        button.addEventListener('click', () => current === button ? close() : show(button));
    });
    panel.querySelector('[data-close-pdf]')?.addEventListener('click', close);
    retry.addEventListener('click', () => show(current));
    panel.addEventListener('keydown', event => {
        if (event.key === 'Escape' && current) close();
    });
})();
