from django.urls import path

from .views import ChatView, chat_stats

app_name = "chat"

urlpatterns = [
    path("", ChatView.as_view(), name="index"),
    path("stats/", chat_stats, name="stats"),
]
