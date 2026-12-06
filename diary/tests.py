import json
import os
import re
from datetime import timedelta
from decimal import Decimal
from http.client import IncompleteRead
from io import BytesIO, StringIO
from unittest.mock import patch
from urllib.error import URLError

from django.contrib.auth.models import User
from django.core.management import call_command
from django.template.defaultfilters import floatformat
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import ActivityType, DailyEntry, Goal, Habit, Profile, StatisticsExplanationUsage, Workout
from .summary import EXPLANATION_COOLDOWN_SECONDS, EXPLANATION_NOTES_LIMIT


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
                self.assertEqual(data['series']['activity_min'][-7:], [None, None, None, None, None, None, 30])
                payload = re.search(r'<script id="chart-data" type="application/json">(.*?)</script>',
                                    response.content.decode())
                self.assertIsNotNone(payload)
                self.assertEqual(json.loads(payload[1]), data)

        summary = self.client.get(reverse('stats_summary')).json()
        self.assertEqual(summary['activity_minutes'], 30)
        self.assertEqual(summary['averages']['activity_min'], 30)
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
        self.assertContains(reopened, '<script async src="/static/diary/day.js?v=sections-7"></script>')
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

    def test_workouts_of_same_type_can_be_added_and_edited_by_id(self):
        url = f"{reverse('save_day')}?date={self.today.isoformat()}"
        new_ids = []
        for minutes in (20, 35):
            page = self.client.get(url)
            submission = page.context['activity']['submission_id'].value()
            payload = {'browser_form': '1', 'activity': 'Бег', 'duration_min': minutes, 'submission_id': submission}
            self.assertRedirects(self.client.post(url, payload), f'{url}&saved=1')
            self.assertRedirects(self.client.post(url, payload), f'{url}&saved=1')
            new_ids.append(self.entry.workouts.get(submission_id=submission).pk)

        edit = self.client.get(f'{url}&workout={new_ids[0]}')
        self.assertEqual(edit.context['activity']['duration_min'].value(), 20)
        self.assertContains(edit, 'Редактировать активность')
        payload = {'browser_form': '1', 'workout_id': new_ids[0], 'activity': 'Бег', 'duration_min': 25}
        self.assertRedirects(self.client.post(url, payload), f'{url}&saved=1')
        self.assertEqual(
            list(self.entry.workouts.filter(activity_type__name='Бег').order_by('pk').values_list('duration_min', flat=True)),
            [25, 35],
        )
        wrong_day = f"{reverse('save_day')}?date={self.previous.date.isoformat()}"
        self.assertEqual(self.client.get(f'{wrong_day}&workout={new_ids[0]}').status_code, 404)
        invalid = self.client.post(wrong_day, {**payload, 'note': 'Не должна сохраниться'})
        self.assertIn('workout_id', invalid.context['activity'].errors)
        self.previous.refresh_from_db()
        self.assertEqual(self.previous.note, '')

    def test_stale_day_form_preserves_marks_changed_elsewhere(self):
        date = self.today.isoformat()
        day_url = f"{reverse('save_day')}?date={date}"
        habits_url = f"{reverse('habits')}?date={date}"
        original = self.entry.completed_habits.get()
        added = Habit.objects.get(user=self.user, name='Прогулка')
        day_snapshot = self.client.get(day_url).context['marks']['habit_snapshot'].value()
        habits_snapshot = self.client.get(habits_url).context['marks']['habit_snapshot'].value()

        self.assertRedirects(self.client.post(habits_url, {
            'action': 'mark', 'date': date, 'habit_snapshot': habits_snapshot, 'habits': [original.pk, added.pk],
        }), habits_url)
        self.assertRedirects(self.client.post(day_url, {
            'browser_form': '1', 'habit_snapshot': day_snapshot, 'habits': [original.pk], 'note': 'Сохранено в старой вкладке',
        }), f'{day_url}&saved=1')
        self.assertCountEqual(self.entry.completed_habits.all(), [original, added])

        self.assertRedirects(self.client.post(day_url, {
            'browser_form': '1', 'habit_snapshot': day_snapshot,
        }), f'{day_url}&saved=1')
        self.assertCountEqual(self.entry.completed_habits.all(), [added])
        self.entry.refresh_from_db()
        self.assertEqual(self.entry.note, 'Сохранено в старой вкладке')

    def test_activity_statistics_distinguish_zero_and_missing(self):
        start = self.today - timedelta(days=6)
        for offset in range(7):
            DailyEntry.objects.update_or_create(
                user=self.user, date=start + timedelta(days=offset), defaults={'sleep_hours': 4 + offset},
            )
        url = f"{reverse('save_day')}?date={start.isoformat()}"
        self.assertRedirects(self.client.post(url, {'browser_form': '1', 'duration_min': '0'}), f'{url}&saved=1')
        statistics = self.client.get(reverse('statistics'))
        self.assertEqual(statistics.context['data']['series']['activity_min'], [0, None, None, None, None, None, 30])
        self.assertEqual(statistics.context['averages']['activity_min'], 15)
        self.assertEqual(statistics.context['observations'], [])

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
                         [(self.entry.pk, 30), (self.previous.pk, None), (self.older.pk, None)])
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

    def test_history_marks_only_dates_with_a_nonblank_note(self):
        DailyEntry.objects.filter(pk=self.entry.pk).update(note='Личная заметка')
        DailyEntry.objects.filter(pk=self.previous.pk).update(note=' \n ')
        DailyEntry.objects.filter(pk=self.other_entry.pk).update(note='Чужая заметка')

        response = self.client.get(reverse('history'))

        self.assertContains(response, 'aria-label="Есть заметка"', count=1)
        self.assertContains(response, f'''
            <h2>
                <time datetime="{self.today:%Y-%m-%d}">{self.today:%d.%m.%Y}</time>
                <span role="img" aria-label="Есть заметка" title="Есть заметка">📝</span>
            </h2>
        ''', html=True)
        self.assertNotContains(response, 'Личная заметка')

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

    def test_weight_goal_is_reached_when_weight_passes_target(self):
        goal = Goal.active_weight_for(self.user, self.today)
        for start, weight in ((80, 71), (70, 74)):
            with self.subTest(start=start):
                Goal.objects.filter(pk=goal.pk).update(start_value=start)
                DailyEntry.objects.filter(pk=self.entry.pk).update(weight_kg=weight)
                for page in ('index', 'profile'):
                    response = self.client.get(reverse(page))
                    self.assertEqual(response.context['weight_remaining_kg'], 0)
                    self.assertContains(response, 'Цель достигнута')
                self.assertEqual(self.client.get(reverse('stats_summary')).json()['weight_goal']['percent'], 100)


@patch.dict(os.environ, {'DEEPSEEK_API_KEY': 'mock-key'})
@patch('diary.ai.urlopen')
class StatisticsExplanationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command('seed_demo', stdout=StringIO())
        cls.user = User.objects.get(username='health_diary_demo')
        cls.user.email = 'private@example.test'
        cls.user.save(update_fields=['email'])
        DailyEntry.objects.filter(user=cls.user).update(note='Личная заметка')
        cls.sparse_user = User.objects.create_user(username='sparse-diary')
        DailyEntry.objects.create(user=cls.sparse_user, date=timezone.localdate(), sleep_hours=8, calories=1900)

    def setUp(self):
        self.client.force_login(self.user)
        self.url = reverse('statistics_explanation')

    def post_explanation(self, data):
        return self.client.post(self.url, {'period_end': timezone.localdate().isoformat(), **data})

    def test_week_and_month_send_all_observations_on_post(self, urlopen):
        previous_calls = 0
        for period, days in (('week', 7), ('month', 30)):
            with self.subTest(period=period):
                StatisticsExplanationUsage.objects.filter(user=self.user).delete()
                page = self.client.get(reverse('statistics'), {'period': period})
                self.assertContains(page, 'Подвести итог за период')
                self.assertContains(page, 'Учесть заметки')
                self.assertNotContains(page, 'Личная заметка')
                self.assertContains(page, f'name="period" value="{period}"')
                self.assertContains(page, f'name="period_end" value="{timezone.localdate().isoformat()}"')
                self.assertEqual(urlopen.call_count, previous_calls)
                observations = page.context['observations']
                urlopen.return_value = BytesIO(json.dumps({
                    'status': 'completed',
                    'output': [{'type': 'message', 'content': [
                        {'type': 'output_text', 'text': 'Это совпадение в записях за выбранный период.'},
                    ]}],
                }).encode())

                response = self.post_explanation({'period': period, 'r': 'untrusted-value',
                                                  'user': self.sparse_user.pk})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'explanation': 'Это совпадение в записях за выбранный период.'})
                previous_calls += 1
                self.assertEqual(urlopen.call_count, previous_calls)
                request = urlopen.call_args.args[0]
                self.assertEqual(request.full_url, 'https://api.deepseek.com/responses')
                self.assertEqual(request.get_header('Authorization'), 'Bearer mock-key')
                payload = json.loads(request.data)
                self.assertEqual(payload['model'], 'deepseek-flash')
                self.assertEqual(payload['reasoning'], {'effort': 'none'})
                evidence = json.loads(payload['input'])
                self.assertEqual(set(evidence), {'period', 'main_observation', 'other_observations'})
                self.assertEqual(evidence['period'], period)
                self.assertTrue(evidence['other_observations'])
                sent_observations = [evidence['main_observation'], *evidence['other_observations']]
                self.assertEqual(len(sent_observations), len(observations))
                for sent, observation in zip(sent_observations, observations):
                    self.assertEqual(sent.pop('sleep_groups', []), [
                        {'label': group['label'], 'days': group['count'],
                         'average_kcal': int(floatformat(group['average'], '0u'))}
                        for group in observation.get('sleep_groups', [])
                    ])
                    self.assertEqual(sent, {
                        'first': observation['first'], 'second': observation['second'],
                        'r': float(floatformat(observation['r'], '2u')), 'days': observation['count'],
                    })
                self.assertEqual(page.context['recorded_days'], days)
                for private_value in (self.user.username, self.user.email, 'Личная заметка', 'untrusted-value'):
                    self.assertNotIn(private_value, request.data.decode())

    def test_opt_in_sends_only_current_users_note_texts_for_selected_period(self, urlopen):
        today = timezone.localdate()
        diary = DailyEntry.objects.filter(user=self.user)
        diary.update(note='')
        diary.filter(date=today).update(note='  Сегодня была прогулка.  ')
        diary.filter(date=today - timedelta(days=6)).update(note='Заметка с начала недели.')
        diary.filter(date=today - timedelta(days=7)).update(note='Заметка до начала недели.')
        diary.filter(date=today - timedelta(days=29)).update(note='Заметка с начала месяца.')
        diary.filter(date=today - timedelta(days=3)).update(note=' \n ')
        DailyEntry.objects.create(user=self.user, date=today - timedelta(days=30), note='За рамками месяца.')
        DailyEntry.objects.create(user=self.user, date=today + timedelta(days=1), note='Будущая заметка.')
        DailyEntry.objects.filter(user=self.sparse_user).update(note='Чужая заметка.')
        week_notes = ['Заметка с начала недели.', 'Сегодня была прогулка.']
        month_notes = ['Заметка с начала месяца.', 'Заметка до начала недели.', *week_notes]
        for period, consent, expected_notes, excerpt in (
            ('week', '1', week_notes, 'Сегодня была прогулка.'),
            ('month', '1', month_notes, 'По заметкам выделяется тема питания.'),
            ('week', '0', None, ''),
        ):
            with self.subTest(period=period, consent=consent):
                StatisticsExplanationUsage.objects.filter(user=self.user).delete()
                answer = {'explanation': 'Итог.'}
                text = (json.dumps({**answer, 'note_excerpt': excerpt}, ensure_ascii=False)
                        if expected_notes else answer['explanation'])
                urlopen.return_value = BytesIO(json.dumps({
                    'status': 'completed',
                    'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': text}]}],
                }).encode())

                response = self.post_explanation({'period': period, 'include_notes': consent,
                                                  'notes': 'Подставленная заметка.'})

                self.assertEqual(response.status_code, 200)
                request = urlopen.call_args.args[0]
                payload = json.loads(request.data)
                evidence = json.loads(payload['input'])
                self.assertEqual(evidence.get('notes'), expected_notes)
                self.assertEqual(set(evidence) - {'notes'}, {'period', 'main_observation', 'other_observations'})
                if expected_notes:
                    self.assertEqual(payload['text']['format']['type'], 'json_schema')
                if period == 'week' and consent == '1':
                    answer['note_excerpt'] = excerpt
                self.assertEqual(response.json(), answer)
                for private_value in (self.user.username, self.user.email, 'Подставленная заметка.'):
                    self.assertNotIn(private_value, request.data.decode())

    def test_opt_in_with_blank_notes_reports_no_notes_and_requests_only_statistics(self, urlopen):
        DailyEntry.objects.filter(user=self.user).update(note=' \n ')
        urlopen.return_value = BytesIO(json.dumps({
            'status': 'completed',
            'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'Итог по расчётам.'}]}],
        }).encode())

        response = self.post_explanation({'period': 'week', 'include_notes': '1'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'explanation': 'Итог по расчётам.', 'no_notes': True})
        payload = json.loads(urlopen.call_args.args[0].data)
        self.assertNotIn('text', payload)
        self.assertNotIn('notes', json.loads(payload['input']))

    def test_too_few_days_show_message_without_calling_deepseek(self, urlopen):
        self.client.force_login(self.sparse_user)
        page = self.client.get(reverse('statistics'))
        self.assertNotContains(page, 'Подвести итог за период')
        response = self.post_explanation({'period': 'week', 'include_notes': '1'})
        self.assertEqual(response.status_code, 422)
        self.assertContains(page, response.json()['error'])
        urlopen.assert_not_called()

    def test_single_observation_can_be_summarized(self, urlopen):
        today = timezone.localdate()
        for days_ago in range(1, 7):
            DailyEntry.objects.create(user=self.sparse_user, date=today - timedelta(days=days_ago),
                                      sleep_hours=8 - Decimal(days_ago) / 2, calories=1900 + days_ago * 100)
        self.client.force_login(self.sparse_user)
        answer = 'За последние 7 дней сон и калории менялись в противоположных направлениях по 7 записям.'
        urlopen.return_value = BytesIO(json.dumps({
            'status': 'completed',
            'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': answer}]}],
        }).encode())

        response = self.post_explanation({'period': 'week'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'explanation': answer})
        request = urlopen.call_args.args[0]
        evidence = json.loads(json.loads(request.data)['input'])
        self.assertEqual(evidence['main_observation']['days'], 7)
        self.assertEqual(evidence['other_observations'], [])

    def test_missing_api_key_keeps_statistics_available(self, urlopen):
        with patch.dict(os.environ, {'DEEPSEEK_API_KEY': ''}):
            response = self.post_explanation({'period': 'month'})
            self.assertEqual(response.status_code, 503)
            self.assertContains(self.client.get(reverse('statistics')), 'Главное наблюдение')
        urlopen.assert_not_called()

    def test_api_error_keeps_statistics_available(self, urlopen):
        urlopen.side_effect = URLError('private upstream details')
        response = self.post_explanation({'period': 'week'})
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('private upstream details', response.json()['error'])
        self.assertContains(self.client.get(reverse('statistics')), 'Все наблюдения и расчёты')
        urlopen.assert_called_once()

    def test_incomplete_response_returns_json_error(self, urlopen):
        urlopen.return_value.__enter__.return_value.read.side_effect = IncompleteRead(b'{')
        response = self.post_explanation({'period': 'week'})
        self.assertEqual(response.status_code, 502)
        self.assertIn('error', response.json())

    def test_stale_period_does_not_send_notes_or_consume_limit(self, urlopen):
        opened_on = timezone.localdate()
        with patch('diary.summary.timezone.localdate', return_value=opened_on + timedelta(days=1)):
            response = self.post_explanation({
                'period': 'week', 'period_end': opened_on.isoformat(), 'include_notes': '1',
            })
        self.assertEqual(response.status_code, 409)
        self.assertFalse(StatisticsExplanationUsage.objects.filter(user=self.user).exists())
        urlopen.assert_not_called()

    def test_notes_are_limited_starting_with_most_recent(self, urlopen):
        today = timezone.localdate()
        diary = DailyEntry.objects.filter(user=self.user)
        diary.filter(date=today).update(note='Новая заметка')
        diary.filter(date=today - timedelta(days=1)).update(note='Я' * EXPLANATION_NOTES_LIMIT)
        reply = json.dumps({'explanation': 'Итог.', 'note_excerpt': 'Новая заметка'})
        urlopen.return_value = BytesIO(json.dumps({
            'status': 'completed',
            'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': reply}]}],
        }).encode())

        response = self.post_explanation({'period': 'week', 'include_notes': '1'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['notes_truncated'])
        evidence = json.loads(json.loads(urlopen.call_args.args[0].data)['input'])
        self.assertEqual(evidence['notes'], ['Я' * (EXPLANATION_NOTES_LIMIT - len('Новая заметка')), 'Новая заметка'])

    def test_cooldown_is_shared_across_tabs_and_expires(self, urlopen):
        urlopen.side_effect = URLError('upstream unavailable')
        self.assertEqual(self.post_explanation({'period': 'week'}).status_code, 502)
        second_tab = Client()
        second_tab.force_login(self.user)
        blocked = second_tab.post(self.url, {'period': 'month', 'period_end': timezone.localdate().isoformat()})
        self.assertEqual(blocked.status_code, 429)
        self.assertEqual(blocked['Retry-After'], str(EXPLANATION_COOLDOWN_SECONDS))
        urlopen.assert_called_once()

        StatisticsExplanationUsage.objects.filter(user=self.user).update(next_request_at=timezone.now())
        self.assertEqual(self.post_explanation({'period': 'month'}).status_code, 502)
        self.assertEqual(urlopen.call_count, 2)

    def test_explanation_requires_login_csrf_post_and_valid_period(self, urlopen):
        self.assertEqual(Client().post(self.url, {'period': 'week'}).status_code, 302)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(self.url, {'period': 'week'}).status_code, 403)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.client.post(self.url, {'period': 'year'}).status_code, 400)
        self.assertEqual(self.client.post(self.url, {'period': 'week'}).status_code, 400)
        urlopen.assert_not_called()
