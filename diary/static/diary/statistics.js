(() => {
    if (!window.Chart) return;

    const { dates, series } = JSON.parse(document.getElementById('chart-data').textContent);
    const goal = JSON.parse(document.getElementById('chart-weight-goal').textContent);
    const dayLabels = dates.map(date => [date.slice(8, 10), date.slice(5, 7)].join('.'));
    const colors = {
        weight_kg: '#267181',
        sleep_hours: '#278364',
        calories: '#93632e',
        activity_min: '#527a43',
    };
    const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });

    document.querySelectorAll('.stats-chart').forEach(figure => {
        const { series: key, unit } = figure.dataset;
        const values = series[key].map(value => value === null ? null : Number(value));
        const status = figure.querySelector('.chart-status');
        if (values.every(value => value === null)) {
            status.textContent = 'За этот период данных нет.';
            return;
        }

        const isWeight = key === 'weight_kg';
        const hasGoal = isWeight && goal !== null && goal !== '';
        const datasets = [{
            label: figure.querySelector('figcaption').textContent,
            data: values,
            backgroundColor: colors[key],
            borderColor: colors[key],
            spanGaps: true,
        }];
        if (hasGoal) {
            datasets.push({
                label: 'Цель',
                data: dates.map(() => Number(goal)),
                borderColor: '#a45a30',
                borderDash: [6, 4],
                pointRadius: 0,
            });
        }

        const plot = figure.querySelector('.chart-plot');
        plot.hidden = false;
        new Chart(plot.querySelector('canvas'), {
            type: isWeight ? 'line' : 'bar',
            data: { labels: dayLabels, datasets },
            options: {
                locale: 'ru-RU',
                responsive: true,
                maintainAspectRatio: false,
                animation: false,
                interaction: { mode: 'index', intersect: false },
                scales: {
                    x: { title: { display: true, text: 'Дата' }, ticks: { maxTicksLimit: 7, maxRotation: 0 } },
                    y: { title: { display: true, text: unit }, beginAtZero: !isWeight },
                },
                plugins: {
                    legend: { display: hasGoal },
                    tooltip: {
                        callbacks: {
                            label: item => item.dataset.label + ': ' + number.format(item.parsed.y) + ' ' + unit,
                        },
                    },
                },
            },
        });
        status.hidden = true;
    });
})();
