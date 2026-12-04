from django.urls import path

from . import views

app_name = "payments"

urlpatterns = [
    path("payments/callback/", views.callback, name="callback"),
    path("payments/paystack/webhook/", views.webhook, name="webhook"),
    path("payments/simulate/<str:reference>/", views.simulate_view, name="simulate"),
    path("payments/pending/<str:reference>/", views.pending, name="pending"),
    path("payments/pending/<str:reference>/check/", views.pending_check, name="pending_check"),
    path("artists/<slug:slug>/support/", views.support, name="support"),
    path("support/thanks/<str:reference>/", views.support_thanks, name="support_thanks"),
]
