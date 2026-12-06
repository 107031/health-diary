import os
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Avg, Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from .ai import summarize_observations
from .analysis import analyze
from .models import DailyEntry, Goal, Habit, HabitMark, Workout


CHART_METRICS = {
    'weight_kg': ('Вес', 'кг'),
    'sleep_hours': ('Сон', 'ч'),
    'calories': ('Калории', 'ккал'),
    'activity_min': ('Активность', 'мин'),
}
PERIOD_DAYS = {'week': 7, 'month': 30}


def period_range(days):
    end = timezone.localdate()
    return end - timedelta(days=days - 1), end


def chart_data(entries, start, days):
    # Each day has a slot, including dates with no journal entry.
    fields = tuple(CHART_METRICS)
    rows = (entries.annotate(activity_min=Sum('workouts__duration_min', default=0))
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
    minutes = Workout.objects.filter(entry__in=entries).aggregate(total=Sum('duration_min'))['total'] or 0
    averages['activity_min'] = minutes / count if count else None
    averages = {key: round(float(value), 2) if value is not None else None for key, value in averages.items()}

    goal = Goal.active_weight_for(request.user, end)
    progress = None
    if goal:
        weight = diary.filter(date__range=(goal.start_date, end), weight_kg__isnull=False).values_list('weight_kg', flat=True).first()
        percent = None
        if weight is not None:
            distance = goal.target_value - goal.start_value
            if distance:
                percent = round(float(max(0, min(100, 100 * (weight - goal.start_value) / distance))), 1)
            else:
                percent = 100 if weight == goal.target_value else 0
        progress = {'start_kg': float(goal.start_value), 'target_kg': float(goal.target_value),
                    'current_kg': float(weight) if weight is not None else None, 'percent': percent}
    habits = Habit.objects.filter(user=request.user)
    possible = habits.count() * days
    completed = HabitMark.objects.filter(habit__in=habits, entry__in=entries).count()
    context = {'start': start, 'end': end, 'recorded_days': count, 'averages': averages,
               'weight_goal': progress, 'activity_minutes': minutes, 'completed_marks': completed,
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


@login_required
@require_POST
def statistics_explanation(request):
    period = request.POST.get('period')
    days = PERIOD_DAYS.get(period)
    if days is None:
        return JsonResponse({'error': 'Выберите week или month.'}, status=400)

    start, end = period_range(days)
    result = analyze(request.user, start, end)
    if not result['observations']:
        message = ('Для поиска связей нужны оба показателя за семь общих дней.'
                   if result['missing'] else 'За этот период заметных связей не обнаружено.')
        return JsonResponse({'error': message}, status=422)

    api_key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not api_key:
        return JsonResponse({'error': 'ИИ пока не настроен.'}, status=503)

    include_notes = request.POST.get('include_notes') == '1'
    notes = []
    if include_notes:
        texts = (DailyEntry.objects.filter(user=request.user, date__range=(start, end))
                 .exclude(note='').order_by('date').values_list('note', flat=True))
        notes = [text for note in texts if (text := note.strip())]

    try:
        summary = summarize_observations(api_key, period, result['observations'], notes)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        summary = {}
    if not summary.get('explanation'):
        return JsonResponse({'error': 'Не удалось подвести итог. Попробуйте ещё раз.'}, status=502)
    if include_notes and not notes:
        summary['no_notes'] = True
    return JsonResponse(summary)
