from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Avg, Max, Sum
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from .activity_energy import ACTIVITY_METS, REFERENCE_WEIGHT_KG
from .forms import ActivityForm, DayForm, EntryForm, HabitForm, HabitSelectionForm, ProfileForm, RegisterForm
from .goals import weight_details
from .models import ActivityType, DailyEntry, Habit, Profile, Workout


@login_required
def index(request):
    today = timezone.localdate()
    entries = DailyEntry.objects.filter(user=request.user)
    today_entry = entries.annotate(activity_minutes=Sum('workouts__duration_min')).filter(date=today).first()
    sleep = entries.filter(date__range=(today - timedelta(days=6), today)).aggregate(average=Avg('sleep_hours'))
    current_weight, goal = weight_details(request.user, today)
    habits = Habit.objects.filter(user=request.user)
    return render(request, 'diary/index.html', {
        'today_date': today,
        'today_entry': today_entry,
        'today_activity_minutes': today_entry.activity_minutes if today_entry else None,
        'average_sleep_hours': sleep['average'],
        'current_weight_kg': current_weight,
        'weight_remaining_kg': goal['remaining_kg'] if goal else None,
        'habits_completed': habits.filter(completed_days=today_entry).count() if today_entry else 0,
        'habits_total': habits.count(),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def profile(request):
    existing = Profile.objects.filter(user=request.user).first()
    form = ProfileForm(request.POST if request.method == 'POST' else None, instance=existing)
    if form.is_valid():
        Profile.objects.update_or_create(user=request.user, defaults={'height_cm': form.cleaned_data['height_cm']})
        return redirect('profile')

    current_weight, goal = weight_details(request.user, timezone.localdate())
    return render(request, 'diary/profile.html', {
        'form': form,
        'current_weight_kg': current_weight,
        'target_weight_kg': goal['target_kg'] if goal else None,
        'weight_remaining_kg': goal['remaining_kg'] if goal else None,
    })


@login_required
@require_GET
def history(request):
    entries = (DailyEntry.objects.filter(user=request.user)
               .annotate(activity_minutes=Sum('workouts__duration_min'))
               .order_by('-date'))
    return render(request, 'diary/history.html', {'entries': entries})


@login_required
@require_http_methods(['GET', 'POST'])
def delete_day(request, pk):
    entry = get_object_or_404(DailyEntry, pk=pk, user=request.user)
    if request.method == 'POST':
        entry.delete()
        return redirect('history')
    return render(request, 'diary/history.html', {'entry': entry})


def register(request):
    if request.user.is_authenticated:
        return redirect("index")

    if request.method == "POST":
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            Profile.objects.create(user=user)
            login(request, user)
            return redirect("index")
    else:
        form = RegisterForm()

    return render(request, "registration/register.html", {"form": form})


def save_workout(entry, form):
    values = form.cleaned_data
    minutes = values['duration_min']
    if minutes is None:
        return

    workout_id = values['workout_id']
    submission_id = values['submission_id']
    workouts = entry.workouts.all()
    if workout_id is not None:
        workout = workouts.filter(pk=workout_id).first()
        if workout is None:
            form.add_error('workout_id', 'Тренировка за этот день не найдена.')
            return
    else:
        if submission_id and workouts.filter(submission_id=submission_id).exists():
            return
        workout = Workout(entry=entry, submission_id=submission_id)

    total = workouts.exclude(pk=workout.pk).aggregate(minutes=Sum('duration_min', default=0))['minutes']
    if total + minutes > 1440:
        form.add_error('duration_min', 'Суммарная активность за день превышает 1440 минут.')
        return

    workout.activity_type, _ = ActivityType.objects.get_or_create(name=values['activity'] or 'Активность')
    workout.duration_min = minutes
    if values['intensity']:
        workout.intensity = values['intensity']
    workout.save()


@login_required
@require_http_methods(['GET', 'POST'])
def save_day(request):
    html = request.method == 'GET' or 'browser_form' in request.POST
    data = request.POST if request.method == 'POST' else None
    today = timezone.localdate()
    selected_date = request.GET.get('date')
    if html and data is not None and selected_date is None:
        selected_date = data.get('date')
    day_picker = DayForm({'date': selected_date} if selected_date is not None else None, initial={'date': today})
    day = day_picker.cleaned_data['date'] if day_picker.is_valid() else today
    if html and data is not None:
        data = data.copy()
        data['date'] = selected_date if selected_date is not None else day.isoformat()
    entry = DailyEntry.objects.filter(user=request.user, date=day).first()
    form = EntryForm(data, instance=entry, initial={'date': day})
    initial_activity = {}
    if data is None:
        initial_activity['submission_id'] = uuid4()
        if 'workout' in request.GET:
            try:
                workout_id = int(request.GET['workout'])
            except ValueError:
                raise Http404 from None
            workout = get_object_or_404(Workout.objects.select_related('activity_type'), pk=workout_id, entry=entry)
            initial_activity.update(workout_id=workout.pk, activity=workout.activity_type.name,
                                    duration_min=workout.duration_min, intensity=workout.intensity)
    activity = ActivityForm(data, initial=initial_activity)
    marks = HabitSelectionForm(data, user=request.user, initial={
        'date': day, 'habits': entry.completed_habits.all() if entry else [],
    })
    update_marks = bool(request.POST.get('habit_snapshot')) or 'habits' in request.POST
    if data is not None:
        errors = {**form.errors, **activity.errors}
        if update_marks:
            errors.update(marks.errors)
        if not errors:
            day = form.cleaned_data['date']
            defaults = {k: v for k, v in form.cleaned_data.items() if k != 'date' and k in data}
            with transaction.atomic():
                entry, created = DailyEntry.objects.update_or_create(user=request.user, date=day, defaults=defaults)
                save_workout(entry, activity)
                if activity.errors:
                    transaction.set_rollback(True)
                elif update_marks:
                    marks.save_marks(entry)
            if not activity.errors:
                if html:
                    return redirect(f"{reverse('save_day')}?date={day.isoformat()}&saved=1")
                return JsonResponse({'id': entry.pk, 'date': day}, status=201 if created else 200)
            errors.update(activity.errors)
        if not html:
            return JsonResponse({'errors': errors}, status=400)
    recent_activities = (Workout.objects.filter(entry__user=request.user, entry__date__lte=day)
                         .values('activity_type__name').annotate(last_used=Max('entry__date'))
                         .order_by('-last_used', 'activity_type__name').values_list('activity_type__name', flat=True)[:5])
    return render(request, 'diary/day.html', {
        'form': form, 'activity': activity, 'marks': marks, 'picker': day_picker, 'day': day, 'entry': entry,
        'saved': request.GET.get('saved') and data is None,
        'activity_options': list(dict.fromkeys((*recent_activities, *ACTIVITY_METS))),
        'workouts': entry.workouts.select_related('activity_type') if entry else (),
        'activity_reference_weight_kg': REFERENCE_WEIGHT_KG,
    })


@login_required
def habits(request):
    today = timezone.localdate()
    selector = DayForm(request.GET if request.GET else None, initial={'date': today})
    day = selector.cleaned_data['date'] if selector.is_valid() else today
    personal = Habit.objects.filter(user=request.user)
    action = request.POST.get('action')
    if action == 'delete':
        get_object_or_404(personal, pk=request.POST.get('habit_id')).delete()
        return redirect('habits')
    new_habit = HabitForm(request.POST if action == 'add' else None)
    marks = HabitSelectionForm(request.POST if action == 'mark' else None, user=request.user, initial={
        'date': day, 'habits': personal.filter(completed_days__date=day),
    })
    if new_habit.is_valid():
        _, created = personal.get_or_create(user=request.user, name=new_habit.cleaned_data['name'])
        if created:
            return redirect(request.get_full_path())
        new_habit.add_error('name', 'Такая привычка уже есть.')
    if marks.is_valid():
        day = marks.cleaned_data['date']
        with transaction.atomic():
            entry, _ = DailyEntry.objects.select_for_update().get_or_create(user=request.user, date=day)
            marks.save_marks(entry)
        return redirect(f"{reverse('habits')}?date={day.isoformat()}")
    return render(request, 'diary/habits.html', {'selector': selector, 'new_habit': new_habit,
                  'marks': marks, 'personal': personal})
