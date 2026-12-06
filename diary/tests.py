import json
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import ActivityType, DailyEntry, Goal, Habit, Profile, Workout


class FrontendIntegrationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='diary-user')
        cls.other_user = User.objects.create_user(username='other-user')
        cls.today = timezone.localdate()
        cls.older = DailyEntry.objects.create(user=cls.user, date=cls.today - timedelta(days=7), sleep_hours=2)
        cls.previous = DailyEntry.objects.create(user=cls.user, date=cls.today - timedelta(days=6),
                                                 sleep_hours=6, calories=1900)
        cls.entry = DailyEntry.objects.create(user=cls.user, date=cls.today, sleep_hours=8, weight_kg=72.5)
        cls.other_entry = DailyEntry.objects.create(user=cls.other_user, date=cls.today, weight_kg=100)
        walk = ActivityType.objects.create(name='Ходьба')
        Workout.objects.create(entry=cls.entry, activity_type=walk, duration_min=12)
        Workout.objects.create(entry=cls.entry, activity_type=walk, duration_min=18)
        habit = Habit.objects.create(user=cls.user, name='Чтение')
        Habit.objects.create(user=cls.user, name='Прогулка')
        cls.entry.completed_habits.add(habit)
        Goal.objects.create(user=cls.user, metric=Goal.Metric.WEIGHT, start_value=80, target_value=72.5,
                            start_date=cls.today, deadline=cls.today + timedelta(days=30))

    def setUp(self):
        self.client.force_login(self.user)

    def test_home_displays_current_day_and_weekly_summary(self):
        response = self.client.get(reverse('index'))
        context = response.context
        self.assertEqual(context['today_date'], self.today)
        self.assertEqual(context['today_entry'], self.entry)
        self.assertEqual(context['today_activity_minutes'], 30)
        self.assertEqual(context['average_sleep_hours'], Decimal('7'))
        self.assertEqual(context['current_weight_kg'], Decimal('72.5'))
        self.assertEqual(context['weight_remaining_kg'], 0)
        self.assertEqual((context['habits_completed'], context['habits_total']), (1, 2))
        self.assertContains(response, 'Редактировать запись')
        self.assertContains(response, 'Цель достигнута')

    def test_home_with_no_entries(self):
        DailyEntry.objects.filter(user=self.user).delete()
        response = self.client.get(reverse('index'))
        for field in ('today_entry', 'today_activity_minutes', 'average_sleep_hours',
                      'current_weight_kg', 'weight_remaining_kg'):
            self.assertIsNone(response.context[field])
        self.assertContains(response, 'Заполнить день')

    def test_home_displays_record_saved_through_day_form(self):
        date = self.today.isoformat()
        saved = self.client.post(reverse('save_day'), {
            'browser_form': '1',
            'date': date,
            'sleep_hours': '9',
            'weight_kg': '74.5',
            'activity': 'Бег',
            'duration_min': '20',
            'note': 'Запись из формы дня',
        })
        self.assertRedirects(saved, f"{reverse('save_day')}?date={date}&saved=1")
        response = self.client.get(reverse('index'))
        self.assertContains(response, 'Запись из формы дня')
        self.assertEqual(response.context['today_activity_minutes'], 50)
        self.assertEqual(response.context['average_sleep_hours'], Decimal('7.5'))
        self.assertEqual(response.context['weight_remaining_kg'], Decimal('2'))

    def test_day_form_saves_only_to_the_open_date(self):
        date = self.previous.date.isoformat()
        url = f"{reverse('save_day')}?date={date}"
        opened = self.client.get(url)
        self.assertEqual(opened.context['entry'], self.previous)
        self.assertContains(opened, 'type="date"', count=1)
        self.assertContains(opened, f'action="{url}"')
        self.assertContains(opened, f'Сохранить за {self.previous.date:%d.%m.%Y}')

        invalid = self.client.post(url, {'browser_form': '1', 'sleep_hours': '25'})
        self.assertEqual(invalid.context['day'], self.previous.date)
        self.assertIn('sleep_hours', invalid.context['form'].errors)
        self.assertContains(invalid, f'action="{url}"')

        saved = self.client.post(url, {'browser_form': '1', 'sleep_hours': '7'})
        self.assertRedirects(saved, f'{url}&saved=1')
        self.previous.refresh_from_db()
        self.entry.refresh_from_db()
        self.assertEqual(self.previous.sleep_hours, Decimal('7'))
        self.assertEqual(self.entry.sleep_hours, Decimal('8'))

    def test_day_form_cannot_save_using_a_conflicting_posted_date(self):
        date = self.previous.date.isoformat()
        url = f"{reverse('save_day')}?date={date}"
        saved = self.client.post(url, {
            'browser_form': '1', 'date': self.today.isoformat(), 'sleep_hours': '7',
        })
        self.assertRedirects(saved, f'{url}&saved=1')
        self.previous.refresh_from_db()
        self.entry.refresh_from_db()
        self.assertEqual(self.previous.sleep_hours, Decimal('7'))
        self.assertEqual(self.entry.sleep_hours, Decimal('8'))

    def test_statistics_serializes_ordered_aligned_series(self):
        for period, days in (('week', 7), ('month', 30)):
            with self.subTest(period=period):
                response = self.client.get(reverse('statistics'), {'period': period})
                data = response.context['data']
                self.assertEqual(data['dates'], [(self.today - timedelta(days=offset)).isoformat()
                                                 for offset in range(days - 1, -1, -1)])
                self.assertEqual(data['series']['weight_kg'], [None] * (days - 1) + [72.5])
                self.assertEqual(data['series']['sleep_hours'][-7:], [6, None, None, None, None, None, 8])
                self.assertEqual(data['series']['calories'], [None] * (days - 7) + [1900] + [None] * 6)
                self.assertEqual(data['series']['activity_min'][-7:], [0, None, None, None, None, None, 30])
                payload = re.search(r'<script id="chart-data" type="application/json">(.*?)</script>',
                                    response.content.decode())
                self.assertIsNotNone(payload)
                self.assertEqual(json.loads(payload[1]), data)

        summary = self.client.get(reverse('stats_summary')).json()
        self.assertEqual(summary['activity_minutes'], 30)
        self.assertNotIn('data', summary)

    def test_statistics_switches_the_only_visible_chart_without_resetting_period(self):
        response = self.client.get(reverse('statistics'), {'period': 'month', 'metric': 'sleep_hours'})
        self.assertContains(response, '<canvas', count=1)
        self.assertContains(response, 'data-series="sleep_hours"')
        self.assertContains(response, '?period=month&amp;metric=activity_min#dynamics')
        self.assertContains(response, '?period=week&amp;metric=sleep_hours')
        fallback = self.client.get(reverse('statistics'), {'metric': 'unknown'})
        self.assertContains(fallback, 'data-series="weight_kg"')

    def test_create_reopen_and_include_day_in_all_supported_observations(self):
        DailyEntry.objects.filter(user=self.user).delete()
        start = self.today - timedelta(days=7)
        activity = ActivityType.objects.get(name='Ходьба')
        for offset in range(7):
            entry = DailyEntry.objects.create(
                user=self.user, date=start + timedelta(days=offset),
                weight_kg=80 + Decimal(offset ** 2) / 10,
                sleep_hours=5 + Decimal(offset) / 2, calories=2600 - offset * 100,
            )
            Workout.objects.create(entry=entry, activity_type=activity, duration_min=offset * 10)

        url = f"{reverse('save_day')}?date={self.today.isoformat()}"
        self.assertIsNone(self.client.get(url).context['entry'])
        saved = self.client.post(url, {
            'browser_form': '1', 'sleep_hours': '8.5', 'weight_kg': '84.9', 'calories': '1900',
            'water_ml': '1400', 'mood': '4', 'note': 'Новая запись',
            'activity': 'Ходьба', 'duration_min': '70', 'intensity': '2',
        })
        self.assertRedirects(saved, f'{url}&saved=1')
        reopened = self.client.get(url)
        entry = reopened.context['entry']
        self.assertEqual((entry.mood, entry.note, entry.water_ml), (4, 'Новая запись', 1400))
        self.assertEqual(entry.workouts.get().intensity, 2)
        self.assertContains(reopened, 'type="radio"', count=10)
        self.assertContains(reopened, '<summary>Другой день</summary>')
        self.assertContains(reopened, 'aria-controls="day-note"')
        self.assertContains(reopened, '<nav class="day-tabs" aria-label="Разделы записи">')
        self.assertContains(reopened, '<script async src="/static/diary/day.js?v=sections-6"></script>')
        self.assertContains(reopened, '<button id="day-continue" class="primary-link" type="button" hidden>Продолжить</button>')
        self.assertContains(reopened, 'id="day-note" class="diary-panel day-pane" aria-labelledby="tab-note"')

        statistics = self.client.get(reverse('statistics'))
        self.assertEqual(statistics.context['data']['series']['sleep_hours'][-1], 8.5)
        observations = statistics.context['observations']
        self.assertEqual(len(observations), 6)
        self.assertTrue(all(item['count'] == 7 for item in observations))
        comparison = next(item for item in observations if 'sleep_groups' in item)
        self.assertEqual([(group['count'], group['average']) for group in comparison['sleep_groups']],
                         [(5, 2300), (2, 1950)])
        self.assertContains(statistics, 'В дни со сном меньше 8 часов среднее число калорий было выше.')
        self.assertContains(statistics, 'Коэффициент корреляции (r)', count=6)
        self.assertContains(statistics, '<summary>Все наблюдения и расчёты (6)</summary>')

    def test_activity_validation_reopens_optional_fields(self):
        url = f"{reverse('save_day')}?date={self.today.isoformat()}"
        response = self.client.post(url, {'browser_form': '1', 'activity': 'Бег', 'mood': ''})
        self.assertContains(response, 'id="day-activity" aria-labelledby="tab-activity" data-errors')
        self.assertContains(response, '<details class="day-details" open>\n                        <summary>Добавить активность</summary>')
        self.assertContains(response, 'Укажите длительность в минутах.')
        self.assertFalse(self.entry.workouts.filter(activity_type__name='Бег').exists())

    def test_activity_calories_use_separate_rates_and_leave_food_calories_intact(self):
        url = f"{reverse('save_day')}?date={self.today.isoformat()}"
        for name in ('Прогулка', 'Велосипед'):
            self.assertRedirects(self.client.post(url, {
                'browser_form': '1', 'activity': name, 'duration_min': '30', 'calories': '1900',
            }), f'{url}&saved=1')

        response = self.client.get(url)
        estimates = {workout.activity_type.name: workout.estimated_kcal for workout in response.context['workouts']}
        self.assertEqual(estimates['Прогулка'], 127)
        self.assertEqual(estimates['Велосипед'], 254)
        self.assertContains(response, '≈ 127 ккал')
        self.assertContains(response, '≈ 254 ккал')
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.calories, 1900)

    def test_activity_calories_without_weight_and_for_custom_rates(self):
        walk = ActivityType.objects.get(name='Ходьба')
        custom = ActivityType.objects.create(name='Своя тренировка', kcal_per_hour=200)
        unknown = ActivityType.objects.create(name='Другая тренировка')
        for kind in (walk, custom, unknown):
            Workout.objects.create(entry=self.previous, activity_type=kind, duration_min=30)
        response = self.client.get(reverse('save_day'), {'date': self.previous.date.isoformat()})
        self.assertContains(response, '≈ 123 ккал при 70 кг')
        self.assertContains(response, '≈ 100 ккал')
        self.assertContains(response, 'расход не оценён')

    def test_day_form_has_weight_steps_and_only_own_recent_activities(self):
        self.older.weight_kg = Decimal('73.4')
        self.older.save(update_fields=['weight_kg'])
        activity = ActivityType.objects.create(name='Скалолазание')
        Workout.objects.create(entry=self.other_entry, activity_type=activity, duration_min=30)

        response = self.client.get(reverse('save_day'))
        self.assertEqual(response.context['activity_options'][0], 'Ходьба')
        self.assertNotContains(response, 'Скалолазание')
        self.assertContains(response, '<select id="activity-options">')
        self.assertContains(response, '<option value="Плавание">Плавание</option>')
        self.assertContains(response, '<option value="" data-custom>Другое</option>')
        self.assertNotContains(response, '73.4')
        self.assertContains(response, 'data-step="-0.1"')
        self.assertContains(response, 'data-step="0.1"')
        self.assertContains(response, 'data-step="250"')
        self.assertContains(response, 'data-value="30"')

    def test_history_only_shows_own_entries_and_requires_post_to_delete(self):
        response = self.client.get(reverse('history'))
        self.assertEqual([(entry.pk, entry.activity_minutes) for entry in response.context['entries']],
                         [(self.entry.pk, 30), (self.previous.pk, 0), (self.older.pk, 0)])
        url = reverse('delete_day', args=[self.entry.pk])
        self.assertEqual(self.client.get(url).context['entry'], self.entry)
        self.assertTrue(DailyEntry.objects.filter(pk=self.entry.pk).exists())
        other_url = reverse('delete_day', args=[self.other_entry.pk])
        self.assertEqual(self.client.get(other_url).status_code, 404)
        self.assertEqual(self.client.post(other_url).status_code, 404)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(url).status_code, 403)
        self.assertRedirects(self.client.post(url), reverse('history'))
        self.assertFalse(DailyEntry.objects.filter(pk=self.entry.pk).exists())
        self.assertTrue(DailyEntry.objects.filter(pk=self.other_entry.pk).exists())

    def test_profile_displays_weight_and_validates_height(self):
        url = reverse('profile')
        response = self.client.get(url)
        self.assertEqual(response.context['current_weight_kg'], Decimal('72.5'))
        self.assertEqual(response.context['target_weight_kg'], Decimal('72.5'))
        self.assertFalse(Profile.objects.filter(user=self.user).exists())
        self.assertRedirects(self.client.post(url, {'height_cm': 180}), url)
        self.assertRedirects(self.client.post(url, {'height_cm': 181}), url)
        response = self.client.post(url, {'height_cm': -5})
        self.assertIn('height_cm', response.context['form'].errors)
        self.assertEqual(Profile.objects.get(user=self.user).height_cm, 181)
