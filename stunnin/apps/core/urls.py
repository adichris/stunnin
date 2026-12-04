from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home, name="home"),
    path("discover/", views.discover, name="discover"),
    path("search/", views.search, name="search"),
    path("terms/", views.legal, {"page": "terms"}, name="terms"),
    path("privacy/", views.legal, {"page": "privacy"}, name="privacy"),
    path("artist-agreement/", views.legal, {"page": "artist-agreement"}, name="artist_agreement"),
    path("talent-hunt-rules/", views.legal, {"page": "talent-hunt-rules"}, name="hunt_rules"),
    path("stream/track/<int:pk>/<str:quality>/", views.stream_track, name="stream_track"),
    path("stream/video/<int:pk>/", views.stream_video, name="stream_video"),
    path("api/plays/", views.record_play, name="record_play"),
    path("api/tracks/<int:pk>/lyrics/", views.track_lyrics, name="track_lyrics"),
    path("robots.txt", views.robots, name="robots"),
]
