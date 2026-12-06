(() => {
    const editor = document.querySelector('#edit-day');
    const editorValues = () => new URLSearchParams(new FormData(editor)).toString();
    const initialValues = editorValues();
    const status = document.querySelector('#day-quick-status');
    const number = new Intl.NumberFormat('ru-RU');

    document.querySelector('#open-day').addEventListener('submit', event => {
        const unsaved = editor.hasAttribute('data-unsaved') || editorValues() !== initialValues;
        if (unsaved && !window.confirm('Открыть день без сохранения изменений?')) {
            event.preventDefault();
        }
    });

    editor.querySelectorAll('.day-quick').forEach(group => {
        const field = group.closest('.diary-field').querySelector('input');
        const numeric = field.type === 'number';
        const presets = group.querySelectorAll('[data-value]');
        const syncPresets = () => {
            presets.forEach(button => {
                const selected = numeric ? field.valueAsNumber === Number(button.dataset.value)
                    : field.value === button.dataset.value;
                button.setAttribute('aria-pressed', String(selected));
            });
        };

        group.addEventListener('click', event => {
            const button = event.target.closest('button');
            if (!button) return;

            const { value, step, max } = button.dataset;
            if (step === undefined) {
                field.value = value;
            } else {
                const current = Number.isFinite(field.valueAsNumber) ? field.valueAsNumber : 0;
                const limit = Number(max ?? (field.max || Number.MAX_SAFE_INTEGER));
                field.value = String(Math.max(0, Math.min(limit, current + Number(step))));
            }
            field.dispatchEvent(new Event('input', { bubbles: true }));
            const label = field.labels[0].textContent.trim().replace(/:$/, '');
            status.textContent = `${label}: ${numeric ? number.format(field.valueAsNumber) : field.value}`;
        });

        field.addEventListener('input', syncPresets);
        syncPresets();
        group.hidden = false;
    });
})();
