from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.core import signing
from django.utils import timezone

from .models import DailyEntry, Habit, Profile, Workout


class RegisterForm(UserCreationForm):
    email = forms.EmailField(label="Электронная почта")

    class Meta:
        model = User
        fields = ("username", "email")

    def clean_email(self):
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("Пользователь с такой почтой уже зарегистрирован.")
        return email


class ProfileForm(forms.ModelForm):
    class Meta:
        model = Profile
        fields = ['height_cm']


class DayForm(forms.Form):
    date = forms.DateField(label='Дата', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    def clean_date(self):
        day = self.cleaned_data['date']
        if day > timezone.localdate():
            raise forms.ValidationError('Выберите сегодня или дату в прошлом.')
        return day


class EntryForm(DayForm, forms.ModelForm):
    weight_kg = forms.DecimalField(label='Вес, кг', min_value=20, max_value=300, decimal_places=1, required=False)
    calories = forms.IntegerField(label='Калории, ккал', min_value=0, max_value=10000, required=False)
    mood = forms.TypedChoiceField(
        label='Самочувствие', choices=[*((level, str(level)) for level in range(1, 6)), ('', 'Не указано')],
        coerce=int, empty_value=None, required=False, widget=forms.RadioSelect,
        help_text='1 — очень плохое, 5 — отличное.',
    )

    class Meta:
        model = DailyEntry
        fields = ['date', 'sleep_hours', 'weight_kg', 'calories', 'water_ml', 'mood', 'note']
        widgets = {'sleep_hours': forms.NumberInput(attrs={'min': 0, 'max': 24})}


class ActivityForm(forms.Form):
    activity = forms.CharField(label='Вид активности', max_length=50, required=False)
    duration_min = forms.IntegerField(
        label='Активность, мин', min_value=0, max_value=1440, required=False,
        help_text='Укажите 0, если активности не было. Оставьте поле пустым, если не отслеживали активность.',
    )
    intensity = forms.TypedChoiceField(
        label='Интенсивность', choices=[*Workout.Intensity.choices, ('', 'Не указана')],
        coerce=int, required=False, widget=forms.RadioSelect,
    )
    workout_id = forms.IntegerField(min_value=1, required=False, widget=forms.HiddenInput)
    submission_id = forms.UUIDField(required=False, widget=forms.HiddenInput)

    def clean(self):
        values = super().clean()
        needs_duration = any(values.get(field) for field in ('activity', 'intensity', 'workout_id'))
        if needs_duration and 'duration_min' not in self.errors and values['duration_min'] is None:
            self.add_error('duration_min', 'Укажите длительность в минутах.')
        return values


class HabitForm(forms.ModelForm):
    class Meta:
        model = Habit
        fields = ['name']


class HabitSelectionForm(DayForm):
    habits = forms.ModelMultipleChoiceField(label='Выполненные привычки', queryset=Habit.objects.none(), required=False, widget=forms.CheckboxSelectMultiple)
    habit_snapshot = forms.CharField(required=False, widget=forms.HiddenInput)
    snapshot_salt = 'diary.habit-selection'

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields['habits'].queryset = Habit.objects.filter(user=user)
        if not self.is_bound:
            habit_ids = [habit.pk for habit in self.initial['habits']]
            self.initial['habits'] = habit_ids
            self.initial['habit_snapshot'] = signing.dumps(
                [user.pk, self.initial['date'].isoformat(), habit_ids], salt=self.snapshot_salt,
            )

    def clean(self):
        values = super().clean()
        token, day = values.get('habit_snapshot'), values.get('date')
        if token and day:
            try:
                user_id, selected_date, habit_ids = signing.loads(token, salt=self.snapshot_salt)
            except signing.BadSignature:
                raise forms.ValidationError('Обновите страницу, чтобы сохранить отметки.')
            if user_id != self.user.pk or selected_date != day.isoformat():
                raise forms.ValidationError('Обновите страницу, чтобы сохранить отметки за выбранный день.')
            values['original_habits'] = set(habit_ids)
        return values

    def save_marks(self, entry):
        selected = self.cleaned_data['habits']
        original = self.cleaned_data.get('original_habits')
        if original is None:
            entry.completed_habits.set(selected)
            return
        # Apply only edits made in this form so a stale tab preserves other changes.
        selected_ids = {habit.pk for habit in selected}
        entry.completed_habits.remove(*(original - selected_ids))
        entry.completed_habits.add(*(selected_ids - original))
