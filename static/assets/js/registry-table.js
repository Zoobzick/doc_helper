// Reuse Django's permission-aware markup on every page, including the first one.
document.addEventListener('DOMContentLoaded', () => {
    const table = document.querySelector('[data-registry-table]');
    if (!table) return;
    const directives = table.id === 'directivesTable';
    const endpoint = new URL(window.location.href);
    endpoint.searchParams.delete('page');
    endpoint.hash = '';
    $(table).DataTable({
        serverSide: true,
        processing: true,
        searchDelay: 320,
        pageLength: 10,
        scrollX: true,
        autoWidth: false,
        stateSave: directives,
        stateDuration: -1,
        order: directives ? [[2, 'desc']] : [[0, 'asc']],
        deferLoading: Number(table.dataset.total),
        stateLoaded(settings, state) {
            // A saved order, query or page can differ from the server-rendered first page.
            if (state.search.search || state.start || state.length !== 10 ||
                state.order[0]?.[0] !== 2 || state.order[0]?.[1] !== 'desc') {
                settings.bDeferLoading = false;
            }
        },
        columnDefs: [
            {targets: -1, orderable: false, className: 'text-center text-nowrap'},
            ...(directives ? [] : [{targets: 1, className: 'text-center text-nowrap'}])
        ],
        language: {url: table.dataset.language, emptyTable: directives ? 'Приказы не найдены' : 'Проекты не найдены'},
        ajax: {
            url: endpoint.href,
            dataSrc(response) {
                const body = document.createElement('tbody');
                body.innerHTML = response.html;
                return Array.from(body.rows, row => Array.from(row.cells, cell => cell.innerHTML));
            }
        }
    });
});
