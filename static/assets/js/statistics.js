(() => {
    const project = document.querySelector('.st-filters select[data-remote="projects"]');
    if (project && window.jQuery?.fn.select2) {
        window.jQuery(project).select2({
            placeholder: 'Все проекты',
            allowClear: true,
            width: '100%',
            language: {
                noResults: () => 'Нет проектов',
                searching: () => 'Поиск…',
                loadingMore: () => 'Загрузка…',
                errorLoading: () => 'Не удалось загрузить проекты'
            },
            ajax: {
                url: location.pathname,
                dataType: 'json',
                delay: 250,
                data: params => ({lookup: 'projects', q: params.term || '', page: params.page || 1})
            }
        });
    }
    const options = document.querySelector('.st-options');
    if (options && !options.querySelector('.errorlist') && matchMedia('(max-width: 767px)').matches) {
        options.open = false;
    }
    const canvas = document.getElementById('activity-chart');
    if (!canvas || !window.Chart) return;
    const data = JSON.parse(document.getElementById('activity-data').textContent);
    const colors = ['#155fc0', '#00877f', '#7b60bd', '#d07a19', '#308fbb', '#a54876', '#5b7f31', '#75879d'];
    const links = document.querySelectorAll('.st-periods tbody a');
    data.datasets.forEach((series, i) => {
        series.backgroundColor = colors[i];
        series.maxBarThickness = 46;
        series.borderRadius = 3;
    });
    new Chart(canvas, {
        type: 'bar',
        data,
        options: {
            maintainAspectRatio: false,
            animation: false,
            interaction: {mode: 'index', intersect: false},
            onClick(event, bars) {
                if (bars.length) links[bars[0].index].click();
            },
            plugins: {
                legend: {position: 'bottom', labels: {usePointStyle: true, pointStyle: 'circle', boxHeight: 8}},
                tooltip: {callbacks: {
                    footer: items => 'Всего показано: ' + items.reduce((sum, item) => sum + item.parsed.y, 0)
                }}
            },
            scales: {
                x: {stacked: true, grid: {display: false}, ticks: {maxRotation: 0, maxTicksLimit: 7}},
                y: {stacked: true, beginAtZero: true, ticks: {precision: 0}, grid: {color: '#e4ebf3'}}
            }
        }
    });
})();
