from django.urls import path

from . import views

app_name = "contests"

urlpatterns = [
    path("hunts/", views.hunt_list, name="list"),
    path("hunts/<slug:slug>/", views.hunt_detail, name="detail"),
    path("hunts/<slug:slug>/tally/", views.tally, name="tally"),
    path("hunts/<slug:slug>/vote/<int:number>/", views.vote, name="vote"),
    path("hunts/<slug:slug>/voted/<str:reference>/", views.voted, name="voted"),
]
