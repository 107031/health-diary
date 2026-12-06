from decimal import Decimal, ROUND_HALF_UP


REFERENCE_WEIGHT_KG = 70

# Representative activities in the 2024 Adult Compendium of Physical Activities.
# https://pacompendium.com/adult-compendium/
ACTIVITY_METS = {
    'Прогулка': Decimal('3.5'),  # 17160
    'Бег': Decimal('7.5'),  # 12020
    'Велосипед': Decimal('7.0'),  # 01014
    'Силовая тренировка': Decimal('3.5'),  # 02054
    'Плавание': Decimal('6.0'),  # 18310
    'Йога': Decimal('2.3'),  # 02150
    'Растяжка': Decimal('2.3'),  # 02101
    'Пилатес': Decimal('2.8'),  # 02105
    'Танцы': Decimal('3.8'),  # 03070
    'Футбол': Decimal('7.0'),  # 15610
    'Баскетбол': Decimal('7.5'),  # 15055
    'Лыжи': Decimal('7.0'),  # 19075
}


def estimate_kcal(activity_name, duration_min, weight_kg, kcal_per_hour=None):
    if kcal_per_hour is None:
        name = 'Прогулка' if activity_name == 'Ходьба' else activity_name
        met = ACTIVITY_METS.get(name)
        if met is None:
            return None
        kcal_per_hour = met * (weight_kg if weight_kg is not None else REFERENCE_WEIGHT_KG)

    energy = Decimal(kcal_per_hour) * duration_min / 60
    return int(energy.to_integral_value(rounding=ROUND_HALF_UP))
