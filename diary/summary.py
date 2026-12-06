import os
from datetime import timedelta
from decimal import Decimal
from http.client import HTTPException

from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .ai import summarize_observations
from .analysis import analyze
from .goals import weight_details
from .models import DailyEntry, Habit, HabitMark, StatisticsExplanationUsage


CHART_METRICS = {
    'weight_kg': ('Вес', 'кг'),
    'sleep_hours': ('Сон', 'ч'),
    'calories': ('Калории', 'ккал'),
    'activity_min': ('Активность', 'мин'),
}
PERIOD_DAYS = {'week': 7, 'month': 30}
EXPLANATION_COOLDOWN_SECONDS = 30
EXPLANATION_NOTES_LIMIT = 6000


def period_range(days):
    end = timezone.localdate()
    return end - timedelta(days=days - 1), end


def chart_data(entries, start, days):
    # Each day has a slot, including dates with no journal entry.
    fields = tuple(CHART_METRICS)
    rows = (entries.annotate(activity_min=Sum('workouts__duration_min'))
            .values_list('date', *fields))
    by_date = {date: values for date, *values in rows}
    dates = [start + timedelta(days=offset) for offset in range(days)]
    series = {field: [] for field in fields}
    for date in dates:
        values = by_date.get(date, (None,) * len(fields))
        for field, value in zip(fields, values):
            series[field].append(float(value) if isinstance(value, Decimal) else value)
    return {'dates': [date.isoformat() for date in dates], 'series': series}


@login_required
@require_GET
def summary(request):
    period = request.GET.get('period', 'week')
    days = PERIOD_DAYS.get(period)
    if days is None:
        return JsonResponse({'error': 'Выберите week или month.'}, status=400)

    start, end = period_range(days)
    diary = DailyEntry.objects.filter(user=request.user)
    entries = diary.filter(date__range=(start, end))
    averages = entries.aggregate(**{
        field: Avg(field) for field in ('weight_kg', 'sleep_hours', 'calories', 'water_ml', 'mood')
    })
    count = entries.count()
    activity = entries.annotate(activity_min=Sum('workouts__duration_min')).aggregate(
        total=Sum('activity_min', default=0), average=Avg('activity_min'),
    )
    averages['activity_min'] = activity['average']
    averages = {key: round(float(value), 2) if value is not None else None for key, value in averages.items()}

    _, goal = weight_details(request.user, end)
    progress = None
    if goal:
        progress = {key: float(value) if isinstance(value, Decimal) else value
                    for key, value in goal.items() if key != 'remaining_kg'}
    habits = Habit.objects.filter(user=request.user)
    possible = habits.count() * days
    completed = HabitMark.objects.filter(habit__in=habits, entry__in=entries).count()
    context = {'start': start, 'end': end, 'recorded_days': count, 'averages': averages,
               'weight_goal': progress, 'activity_minutes': activity['total'], 'completed_marks': completed,
               'possible_marks': possible, 'habit_percent': round(100 * completed / possible, 1) if possible else None}
    if request.resolver_match.url_name == 'statistics':
        context.update(analyze(request.user, start, end))
        metric = request.GET.get('metric', 'weight_kg')
        if metric not in CHART_METRICS:
            metric = 'weight_kg'
        label, unit = CHART_METRICS[metric]
        context.update(period=period, metric=metric, chart_label=label, chart_unit=unit,
                       chart_metrics=CHART_METRICS)
        if count:
            context['data'] = chart_data(entries, start, days)
        return render(request, 'diary/statistics.html', context)
    return JsonResponse(context)


def claim_explanation_request(user):
    now = timezone.now()
    next_request_at = now + timedelta(seconds=EXPLANATION_COOLDOWN_SECONDS)
    usage, created = StatisticsExplanationUsage.objects.get_or_create(
        user=user, defaults={'next_request_at': next_request_at},
    )
    return created or StatisticsExplanationUsage.objects.filter(
        pk=usage.pk, next_request_at__lte=now,
    ).update(next_request_at=next_request_at) == 1


def explanation_notes(user, start, end):
    texts = (DailyEntry.objects.filter(user=user, date__range=(start, end))
             .exclude(note='').order_by('-date').values_list('note', flat=True))
    notes = []
    budget = EXPLANATION_NOTES_LIMIT
    for raw_text in texts.iterator():
        note = raw_text.strip()
        if not note:
            continue
        if len(note) > budget:
            if budget:
                notes.append(note[:budget])
            return notes[::-1], True
        notes.append(note)
        budget -= len(note)
    return notes[::-1], False


@login_required
@require_POST
def statistics_explanation(request):
    period = request.POST.get('period')
    days = PERIOD_DAYS.get(period)
    if days is None:
        return JsonResponse({'error': 'Выберите week или month.'}, status=400)

    start, end = period_range(days)
    displayed_end = request.POST.get('period_end')
    if not displayed_end:
        return JsonResponse({'error': 'Обновите страницу, чтобы выбрать период.'}, status=400)
    if displayed_end != end.isoformat():
        return JsonResponse({'error': 'Период изменился. Обновите страницу и повторите запрос.'}, status=409)
    result = analyze(request.user, start, end)
    if not result['observations']:
        message = ('Для поиска связей нужны оба показателя за семь общих дней.'
                   if result['missing'] else 'За этот период заметных связей не обнаружено.')
        return JsonResponse({'error': message}, status=422)

    api_key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not api_key:
        return JsonResponse({'error': 'ИИ пока не настроен.'}, status=503)
    if not claim_explanation_request(request.user):
        return JsonResponse(
            {'error': f'Подождите до {EXPLANATION_COOLDOWN_SECONDS} секунд перед следующим запросом.'},
            status=429, headers={'Retry-After': str(EXPLANATION_COOLDOWN_SECONDS)},
        )

    include_notes = request.POST.get('include_notes') == '1'
    notes, notes_truncated = explanation_notes(request.user, start, end) if include_notes else ([], False)

    try:
        summary = summarize_observations(api_key, period, result['observations'], notes)
    except (OSError, HTTPException, ValueError, KeyError, TypeError, AttributeError):
        summary = {}
    if not summary.get('explanation'):
        return JsonResponse({'error': 'Не удалось подвести итог. Попробуйте ещё раз.'}, status=502)
    if include_notes and not notes:
        summary['no_notes'] = True
    if notes_truncated:
        summary['notes_truncated'] = True
    return JsonResponse(summary)
