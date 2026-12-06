(() => {
    const editor = document.querySelector('#edit-day');
    const editorValues = () => new URLSearchParams(new FormData(editor)).toString();
    const initialValues = editorValues();
    const status = document.querySelector('#day-quick-status');
    const number = new Intl.NumberFormat('ru-RU');
    const tabList = editor.querySelector('.day-tabs');
    const tabs = Array.from(tabList.querySelectorAll('a'));
    const panes = tabs.map(tab => document.getElementById(tab.getAttribute('aria-controls')));
    const continueButton = editor.querySelector('#day-continue');
    const saveButton = editor.querySelector('#day-action');
    const lastIndex = tabs.length - 1;
    let activeIndex = 0;

    function showPane(nextIndex) {
        activeIndex = nextIndex;
        tabs.forEach((tab, index) => {
            const active = index === activeIndex;
            tab.setAttribute('aria-selected', String(active));
            tab.tabIndex = active ? 0 : -1;
            panes[index].hidden = !active;
        });
        continueButton.hidden = activeIndex === lastIndex;
        saveButton.hidden = activeIndex !== lastIndex;
    }

    tabList.setAttribute('role', 'tablist');
    panes.forEach(pane => pane.setAttribute('role', 'tabpanel'));
    tabs.forEach((tab, index) => {
        tab.setAttribute('role', 'tab');
        tab.addEventListener('click', event => {
            event.preventDefault();
            showPane(index);
        });
        tab.addEventListener('keydown', event => {
            const keyTargets = {
                ' ': index,
                ArrowLeft: (index + tabs.length - 1) % tabs.length,
                ArrowRight: (index + 1) % tabs.length,
                Home: 0,
                End: tabs.length - 1,
            };
            if (!Object.hasOwn(keyTargets, event.key)) return;
            event.preventDefault();
            const next = keyTargets[event.key];
            showPane(next);
            tabs[next].focus();
        });
    });
    const errorIndex = panes.findIndex(pane => pane.hasAttribute('data-errors'));
    const linkedIndex = tabs.findIndex(tab => tab.hash === window.location.hash);
    showPane(errorIndex >= 0 ? errorIndex : Math.max(0, linkedIndex));

    function advanceStep() {
        showPane(activeIndex + 1);
        tabs[activeIndex].focus({ preventScroll: true });
        tabList.scrollIntoView({ block: 'nearest' });
    }

    continueButton.addEventListener('click', advanceStep);
    editor.addEventListener('submit', event => {
        if (activeIndex === lastIndex) return;
        event.preventDefault();
        advanceStep();
    });

    editor.addEventListener('invalid', event => {
        if (editor.querySelector(':invalid') !== event.target) return;
        const index = panes.indexOf(event.target.closest('.day-pane'));
        if (index >= 0) showPane(index);
        const details = event.target.closest('details');
        if (details) details.open = true;
    }, true);

    function confirmDiscard(event) {
        const unsaved = editor.hasAttribute('data-unsaved') || editorValues() !== initialValues;
        if (unsaved && !window.confirm('Открыть день без сохранения изменений?')) {
            event.preventDefault();
        }
    }

    document.querySelector('#open-day').addEventListener('submit', confirmDiscard);
    editor.querySelectorAll('.workout-edit').forEach(link => {
        link.addEventListener('click', confirmDiscard);
    });

    const activityOptions = editor.querySelector('#activity-options');
    const activityName = editor.querySelector('#activity-name');
    const activityInput = activityName.querySelector('input');
    const customOption = activityOptions.querySelector('[data-custom]');
    const selectedOption = Array.from(activityOptions.options).find(option =>
        option !== customOption && option.value === activityInput.value
    );
    let customName = selectedOption ? '' : activityInput.value;
    activityOptions.selectedIndex = (selectedOption ?? customOption).index;
    activityName.hidden = Boolean(selectedOption);
    editor.querySelector('#activity-selection').hidden = false;

    activityOptions.addEventListener('change', () => {
        const isCustom = activityOptions.selectedOptions[0] === customOption;
        activityInput.value = isCustom ? customName : activityOptions.value;
        activityName.hidden = !isCustom;
        if (isCustom) activityInput.focus();
    });
    activityInput.addEventListener('input', () => { customName = activityInput.value; });

    editor.querySelectorAll('.day-quick, .day-stepper').forEach(group => {
        const field = group.closest('.diary-field').querySelector('input');
        const numeric = field.type === 'number';
        const presets = group.querySelectorAll('[data-value]');
        const steps = group.querySelectorAll('[data-step]');
        const minimum = Number(field.min || 0);
        const needsStartingValue = minimum > 0;
        const syncButtons = () => {
            presets.forEach(button => {
                const selected = numeric ? field.valueAsNumber === Number(button.dataset.value)
                    : field.value === button.dataset.value;
                button.setAttribute('aria-pressed', String(selected));
            });
            steps.forEach(button => {
                button.disabled = needsStartingValue && !Number.isFinite(field.valueAsNumber);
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
                const limit = Number(max ?? group.dataset.max ?? (field.max || Number.MAX_SAFE_INTEGER));
                const adjusted = Number((current + Number(step)).toFixed(1));
                field.value = String(Math.max(minimum, Math.min(limit, adjusted)));
            }
            field.dispatchEvent(new Event('input', { bubbles: true }));
            const label = field.labels[0].textContent.trim().replace(/:$/, '');
            status.textContent = `${label}: ${numeric ? number.format(field.valueAsNumber) : field.value}`;
        });

        field.addEventListener('input', syncButtons);
        syncButtons();
        group.hidden = false;
        group.querySelectorAll('button[hidden]').forEach(button => { button.hidden = false; });
    });
})();
