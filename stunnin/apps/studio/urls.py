from django.urls import path

from . import team_views, views

app_name = "studio"

urlpatterns = [
    path("", views.overview, name="overview"),
    path("profile/", views.profile, name="profile"),
    path("profile/payout/", views.payout_details, name="payout_details"),
    path("tracks/", views.tracks, name="tracks"),
    path("tracks/upload/", views.track_upload, name="track_upload"),
    path("tracks/<int:pk>/edit/", views.track_edit, name="track_edit"),
    path("tracks/<int:pk>/submit/", views.track_submit, name="track_submit"),
    path("tracks/<int:pk>/delete/", views.track_delete, name="track_delete"),
    path("videos/", views.videos, name="videos"),
    path("videos/new/", views.video_form, name="video_new"),
    path("videos/<int:pk>/edit/", views.video_form, name="video_edit"),
    path("videos/<int:pk>/submit/", views.video_submit, name="video_submit"),
    path("videos/<int:pk>/delete/", views.video_delete, name="video_delete"),
    path("earnings/", views.earnings, name="earnings"),
    path("bookings/", views.bookings, name="bookings"),
    path("bookings/<int:pk>/status/", views.booking_status, name="booking_status"),
]

team_patterns = (
    [
        path("", team_views.review_queue, name="review"),
        path("review/<str:kind>/<int:pk>/", team_views.review_decide, name="review_decide"),
        path("reports/", team_views.reports, name="reports"),
        path("reports/<int:pk>/", team_views.report_action, name="report_action"),
        path("payouts/", team_views.payouts, name="payouts"),
        path("payouts/<int:pk>/", team_views.payout_action, name="payout_action"),
        path("sales/", team_views.sales, name="sales"),
        path("sales/orders.csv", team_views.orders_csv, name="orders_csv"),
        path("settings/", team_views.site_settings, name="settings"),
        path("check-in/", team_views.check_in_events, name="check_in_events"),
        path("check-in/<slug:slug>/", team_views.check_in_page, name="check_in"),
        path("check-in/<slug:slug>/scan/", team_views.check_in_scan, name="check_in_scan"),
    ],
    "team",
)
