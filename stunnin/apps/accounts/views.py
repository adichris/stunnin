from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.core.mail import send_mail
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.catalog.models import Follow, TrackLike
from apps.core.models import config
from apps.core.ratelimit import client_ip, hit, ratelimit
from apps.notifications.arkesel import send_sms

from .backends import find_user
from .forms import DeleteAccountForm, LoginForm, ProfileForm, ResetConfirmForm, ResetRequestForm, SignupForm
from .models import PasswordResetCode, User

RESET_SESSION_KEY = "reset_user_id"


def _next_url(request, default="core:home"):
    nxt = request.POST.get("next") or request.GET.get("next")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return nxt
    return default


@ratelimit("signup", limit=5, period=3600)
def signup(request):
    if request.user.is_authenticated:
        return redirect("core:home")
    if not config().signups_open:
        return render(request, "accounts/signup_closed.html")
    form = SignupForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend="apps.accounts.backends.PhoneOrEmailBackend")
        messages.success(request, f"Welcome to Stunnin, {user.name}.")
        return redirect(_next_url(request))
    return render(request, "accounts/signup.html", {"form": form, "next": request.GET.get("next", "")})


def _login_key(request):
    return f"{client_ip(request)}:{(request.POST.get('identifier') or '').strip().lower()}"


@ratelimit("login", limit=10, period=900, key=_login_key)
def login_view(request):
    if request.user.is_authenticated:
        return redirect(_next_url(request))
    form = LoginForm(request, request.POST or None)
    if request.method == "POST" and form.is_valid():
        login(request, form.user)
        return redirect(_next_url(request))
    return render(request, "accounts/login.html", {"form": form, "next": request.GET.get("next", "")})


@require_POST
def logout_view(request):
    logout(request)
    messages.info(request, "You're logged out.")
    return redirect("core:home")


@ratelimit("reset", limit=5, period=3600)
def reset_request(request):
    form = ResetRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        identifier = form.cleaned_data["identifier"]
        user = find_user(identifier)
        if user and user.is_active and not hit(f"reset-user:{user.pk}", 3, 3600):
            _, code = PasswordResetCode.issue(user)
            text = f"Your Stunnin reset code is {code}. It expires in 10 minutes. Don't share it with anyone."
            if user.phone:
                send_sms(user.phone, text, "password_reset")
            if user.email:
                send_mail("Your Stunnin reset code", text, None, [user.email], fail_silently=True)
            request.session[RESET_SESSION_KEY] = user.pk
        else:
            request.session[RESET_SESSION_KEY] = None
        # Same answer whether or not the account exists.
        messages.info(request, "If that account exists, we've sent a 6-digit code to its phone (and email, if it has one).")
        return redirect("accounts:reset_confirm")
    return render(request, "accounts/reset_request.html", {"form": form})


@ratelimit("reset-confirm", limit=10, period=900)
def reset_confirm(request):
    user_id = request.session.get(RESET_SESSION_KEY)
    user = User.objects.filter(pk=user_id, is_active=True).first() if user_id else None
    form = ResetConfirmForm(user or User(), request.POST or None)
    if request.method == "POST" and form.is_valid():
        reset = user.reset_codes.filter(used_at__isnull=True).first() if user else None
        if reset and reset.verify(form.cleaned_data["code"]):
            user.set_password(form.cleaned_data["new_password"])
            user.save(update_fields=["password"])
            request.session.pop(RESET_SESSION_KEY, None)
            messages.success(request, "Your password has been changed. Log in with the new one.")
            return redirect("accounts:login")
        form.add_error("code", "That code is wrong or has expired. Check the SMS or ask for a new code.")
    return render(request, "accounts/reset_confirm.html", {"form": form})


@login_required
def library(request):
    user = request.user
    liked = (
        TrackLike.objects.filter(user=user, track__in=_public_tracks())
        .select_related("track__artist")
        .order_by("-created_at")
    )
    follows = Follow.objects.filter(user=user, artist__status="approved").select_related("artist").order_by("-created_at")
    orders = user.ticket_orders.filter(status="paid").select_related("event").order_by("-created_at")
    votes = user.vote_orders.filter(status="paid").select_related("hunt", "contestant__artist").order_by("-created_at")[:30]
    return render(request, "accounts/library.html", {
        "liked_tracks": [like.track for like in liked],
        "follows": follows,
        "orders": orders,
        "votes": votes,
    })


def _public_tracks():
    from apps.catalog.models import Track

    return Track.objects.public()


@login_required
def settings_view(request):
    profile_form = ProfileForm(instance=request.user, prefix="profile")
    password_form = PasswordChangeForm(request.user, prefix="pw")
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "profile":
            profile_form = ProfileForm(request.POST, instance=request.user, prefix="profile")
            if profile_form.is_valid():
                profile_form.save()
                messages.success(request, "Profile saved.")
                return redirect("accounts:settings")
        elif action == "lite":
            request.user.low_data_mode = request.POST.get("low_data_mode") == "on"
            request.user.save(update_fields=["low_data_mode"])
            messages.success(request, "Lite mode is on." if request.user.low_data_mode else "Lite mode is off.")
            return redirect("accounts:settings")
        elif action == "password":
            password_form = PasswordChangeForm(request.user, request.POST, prefix="pw")
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, "Password changed.")
                return redirect("accounts:settings")
    return render(request, "accounts/settings.html", {"profile_form": profile_form, "password_form": password_form})


@login_required
def delete_account(request):
    form = DeleteAccountForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = request.user
        artist = getattr(user, "artist", None)
        if artist:
            artist.status = artist.Status.SUSPENDED
            artist.payout_number = ""
            artist.guardian_phone = ""
            artist.review_note = "Account deleted by the artist."
            artist.save()
        logout(request)
        user.anonymise()
        messages.info(request, "Your account has been deleted.")
        return redirect("core:home")
    return render(request, "accounts/delete.html", {"form": form})


@require_POST
def lite_mode(request):
    """Player toggle: remember Lite mode on the account (localStorage keeps it for guests)."""
    enabled = request.POST.get("enabled") == "1"
    if request.user.is_authenticated:
        request.user.low_data_mode = enabled
        request.user.save(update_fields=["low_data_mode"])
    return JsonResponse({"lite": enabled})
