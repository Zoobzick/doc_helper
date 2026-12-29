// DataTables 1.13 tracks window resizes, but the sidebar changes the container.
jQuery(document).on('init.dt', function (event, settings) {
  const table = settings.nTable;
  const container = table.closest('.table-responsive');
  if (!container || !window.ResizeObserver) return;

  const api = new jQuery.fn.dataTable.Api(settings);
  let width = container.clientWidth;
  let timer;
  const observer = new ResizeObserver(() => {
    const next = container.clientWidth;
    if (next === width) return;
    width = next;
    clearTimeout(timer);
    // Wait for the sidebar transition to settle. No redraw or data request.
    if (width) timer = setTimeout(() => api.columns.adjust(), 90);
  });
  observer.observe(container);
  jQuery(table).one('destroy.dt', () => {
    clearTimeout(timer);
    observer.disconnect();
  });
});
