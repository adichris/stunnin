from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("signup/", views.signup, name="signup"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("password/reset/", views.reset_request, name="reset_request"),
    path("password/reset/code/", views.reset_confirm, name="reset_confirm"),
    path("library/", views.library, name="library"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/delete/", views.delete_account, name="delete"),
    path("account/lite-mode/", views.lite_mode, name="lite_mode"),
]
