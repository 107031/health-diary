from datetime import timedelta
from itertools import combinations
from statistics import correlation, mean

from django.db.models import Sum

from .models import DailyEntry


METRICS = {'sleep_hours': 'Сон', 'activity': 'Активность', 'calories': 'Калории', 'delta': 'Изменение веса'}


def analyze(user, start, end):
    rows = list(DailyEntry.objects.filter(user=user, date__range=(start - timedelta(days=1), end))
                .annotate(activity=Sum('workouts__duration_min', default=0))
                .values('date', 'weight_kg', 'sleep_hours', 'activity', 'calories').order_by('date'))
    weights = {r['date']: r['weight_kg'] for r in rows}
    rows = [r for r in rows if r['date'] >= start]
    for row in rows:
        previous = weights.get(row['date'] - timedelta(days=1))
        row['delta'] = row['weight_kg'] - previous if previous is not None and row['weight_kg'] is not None else None
    observations = []
    best_count = 0
    for a, b in combinations(METRICS, 2):
        values = [(float(r[a]), float(r[b])) for r in rows if r[a] is not None and r[b] is not None]
        best_count = max(best_count, len(values))
        if len(values) < 7:
            continue
        x, y = zip(*values)
        if len(set(x)) == 1 or len(set(y)) == 1:
            continue
        coef = correlation(x, y)
        if abs(coef) < 0.3:
            continue
        comparison = 'выше' if coef > 0 else 'ниже'
        observation = {
            'first': METRICS[a], 'second': METRICS[b], 'r': coef, 'count': len(values),
            'conclusion': f'В дни, когда показатель «{METRICS[a]}» был выше, '
                          f'показатель «{METRICS[b]}» обычно был {comparison}.'
        }
        if (a, b) == ('sleep_hours', 'calories'):
            long_sleep = [calories for sleep, calories in values if sleep >= 8]
            short_sleep = [calories for sleep, calories in values if sleep < 8]
            if long_sleep and short_sleep:
                long_average, short_average = mean(long_sleep), mean(short_sleep)
                if abs(short_average - long_average) >= 1:
                    direction = 'выше' if short_average > long_average else 'ниже'
                    observation['conclusion'] = f'В дни со сном меньше 8 часов среднее число калорий было {direction}.'
                else:
                    observation['conclusion'] = 'Среднее число калорий было почти одинаковым при сне меньше и от 8 часов.'
                observation['sleep_groups'] = [
                    {'label': 'Сон меньше 8 ч', 'count': len(short_sleep), 'average': short_average},
                    {'label': 'Сон от 8 ч', 'count': len(long_sleep), 'average': long_average},
                ]
        observations.append(observation)
    observations.sort(key=lambda item: abs(item['r']), reverse=True)
    return {'observations': observations, 'missing': max(0, 7 - best_count)}
