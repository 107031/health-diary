from decimal import Decimal

from .models import DailyEntry, Goal


def weight_details(user, today):
    latest = (DailyEntry.objects.filter(user=user, date__lte=today, weight_kg__isnull=False)
              .values_list('date', 'weight_kg').first())
    current_weight = latest[1] if latest else None
    goal = Goal.active_weight_for(user, today)
    if not goal:
        return current_weight, None

    weight = current_weight if latest and latest[0] >= goal.start_date else None
    remaining = percent = None
    if weight is not None:
        distance = goal.target_value - goal.start_value
        difference = goal.target_value - weight
        if distance:
            remaining = max(Decimal(0), difference if distance > 0 else -difference)
            progress = 100 * (weight - goal.start_value) / distance
            percent = min(99.9, round(float(max(0, progress)), 1)) if remaining else 100.0
        else:
            remaining = abs(difference)
            percent = 0 if remaining else 100

    return current_weight, {
        'start_kg': goal.start_value, 'target_kg': goal.target_value,
        'current_kg': weight, 'percent': percent, 'remaining_kg': remaining,
    }
