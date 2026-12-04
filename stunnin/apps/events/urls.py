from django.urls import path

from . import views

app_name = "events"

urlpatterns = [
    path("events/", views.event_list, name="list"),
    path("events/<slug:slug>/", views.event_detail, name="detail"),
    path("events/<slug:slug>/checkout/", views.checkout, name="checkout"),
    path("orders/<str:token>/", views.order_detail, name="order"),
    path("orders/<str:token>/calendar.ics", views.order_calendar, name="order_calendar"),
]
