from .observations import observations
from .summary import summary
from django.urls import path
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.views.generic import TemplateView

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("register/", views.register, name="register"),
    path("profile/", login_required(TemplateView.as_view(template_name="diary/profile.html")), name="profile"),
]

urlpatterns += [
    path('habits/', views.habits, name='habits'),
    path('entries/save/', views.save_day, name='save_day'),
]

urlpatterns.append(path('stats/summary/', summary, name='stats_summary'))

urlpatterns.append(path('observations/', observations, name='observations'))

urlpatterns.append(path('stats/', summary, name='statistics'))
