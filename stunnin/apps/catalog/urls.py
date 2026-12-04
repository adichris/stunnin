from django.urls import path

from . import views

app_name = "catalog"

urlpatterns = [
    path("artists/", views.artist_list, name="artist_list"),
    path("artists/<slug:slug>/", views.artist_detail, name="artist_detail"),
    path("artists/<slug:slug>/follow/", views.toggle_follow, name="follow"),
    path("artists/<slug:slug>/book/", views.book_artist, name="book"),
    path("tracks/<slug:slug>/", views.track_detail, name="track_detail"),
    path("tracks/<slug:slug>/like/", views.toggle_like, name="like"),
    path("playlists/<slug:slug>/", views.playlist_detail, name="playlist_detail"),
    path("videos/", views.video_list, name="video_list"),
    path("videos/<slug:slug>/", views.video_detail, name="video_detail"),
    path("report/<str:kind>/<int:pk>/", views.report_content, name="report"),
]
