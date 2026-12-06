const explanationForm = document.querySelector('#statistics-explanation');
const explanationButton = explanationForm.querySelector('button');
const explanationStatus = explanationForm.querySelector('#explanation-status');
const explanationError = 'Не удалось подвести итог. Попробуйте ещё раз.';

explanationForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (explanationButton.disabled) return;

    explanationButton.disabled = true;
    explanationStatus.textContent = 'ИИ подводит итог…';
    try {
        const response = await fetch(explanationForm.action, {
            method: 'POST',
            body: new FormData(explanationForm),
            headers: { Accept: 'application/json' },
        });
        const result = await response.json();
        if (response.ok && result.explanation) {
            explanationStatus.textContent = result.explanation;
            if (result.note_excerpt) {
                explanationStatus.append(` Фрагмент заметки: «${result.note_excerpt}»`);
            } else if (result.no_notes) {
                explanationStatus.append(' За этот период заметок нет.');
            }
            if (result.notes_truncated) {
                explanationStatus.append(' Заметки учтены частично из-за ограничения объёма.');
            }
            return;
        }
        explanationStatus.textContent = result.error || explanationError;
    } catch {
        explanationStatus.textContent = explanationError;
    } finally {
        explanationButton.disabled = false;
    }
});

explanationForm.hidden = false;
