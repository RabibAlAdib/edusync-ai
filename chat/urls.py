from django.urls import path

from . import views

app_name = "chat"

urlpatterns = [
    path("", views.StudentChatHomeView.as_view(), name="home"),
    path("start/", views.StartConversationView.as_view(), name="start"),
    path("<int:pk>/", views.ConversationDetailView.as_view(), name="conversation"),
    path("<int:pk>/send/", views.SendMessageView.as_view(), name="send"),
    path("stream/<int:pk>/", views.StreamReplyView.as_view(), name="stream"),
]
