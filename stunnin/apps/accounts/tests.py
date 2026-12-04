from django.contrib.auth import get_user_model

from apps.accounts.models import PasswordResetCode
from apps.core.testing import StunninTestCase, make_user
from apps.notifications.models import SmsMessage

User = get_user_model()


class SignupLoginTests(StunninTestCase):
    def test_signup_normalises_phone_and_logs_in(self):
        response = self.client.post("/signup/", {"display_name": "Kojo", "phone": "024 123 4567",
                                                 "email": "Kojo@Example.com", "password": "harmattan-2026"})
        self.assertEqual(response.status_code, 302)
        user = User.objects.get()
        self.assertEqual(user.phone, "233241234567")
        self.assertEqual(user.email, "kojo@example.com")
        self.assertEqual(int(self.client.session["_auth_user_id"]), user.pk)

    def test_duplicate_phone_rejected(self):
        make_user(phone="233241234567")
        response = self.client.post("/signup/", {"display_name": "K", "phone": "+233 24 123 4567", "password": "harmattan-2026"})
        self.assertContains(response, "already an account with this number")

    def test_login_with_phone_in_any_format_or_email(self):
        make_user(phone="233241234567", email="ama@example.com", password="pass-word-99")
        for identifier in ["0241234567", "+233 24 123 4567", "AMA@example.com"]:
            with self.subTest(identifier=identifier):
                self.client.logout()
                response = self.client.post("/login/", {"identifier": identifier, "password": "pass-word-99"})
                self.assertEqual(response.status_code, 302)
        self.client.logout()
        response = self.client.post("/login/", {"identifier": "0241234567", "password": "wrong"})
        self.assertEqual(response.status_code, 200)

    def test_login_rate_limited(self):
        make_user(phone="233241234567")
        for _ in range(10):
            self.client.post("/login/", {"identifier": "0241234567", "password": "wrong"})
        response = self.client.post("/login/", {"identifier": "0241234567", "password": "wrong"})
        self.assertEqual(response.status_code, 429)


class ResetTests(StunninTestCase):
    def test_reset_by_sms_code(self):
        user = make_user(phone="233241234567")
        response = self.client.post("/password/reset/", {"identifier": "0241234567"})
        self.assertRedirects(response, "/password/reset/code/", fetch_redirect_response=False)
        sms = SmsMessage.objects.get(purpose="password_reset")
        code = sms.message.split("code is ")[1][:6]
        wrong = "111111" if code == "000000" else "000000"
        self.assertEqual(self.client.post("/password/reset/code/", {"code": wrong, "new_password": "new-pass-word-1"}).status_code, 200)
        ok = self.client.post("/password/reset/code/", {"code": code, "new_password": "new-pass-word-1"})
        self.assertEqual(ok.status_code, 302)
        user.refresh_from_db()
        self.assertTrue(user.check_password("new-pass-word-1"))
        self.assertFalse(PasswordResetCode.objects.get().is_usable)  # one use only

    def test_unknown_account_gets_same_answer(self):
        response = self.client.post("/password/reset/", {"identifier": "0559999999"})
        self.assertRedirects(response, "/password/reset/code/", fetch_redirect_response=False)
        self.assertFalse(SmsMessage.objects.exists())

    def test_code_attempts_are_limited(self):
        user = make_user()
        reset, code = PasswordResetCode.issue(user)
        for _ in range(PasswordResetCode.MAX_ATTEMPTS):
            reset.verify("bad")
        self.assertFalse(reset.verify(code))


class AccountTests(StunninTestCase):
    def test_delete_account_anonymises(self):
        user = make_user(phone="233241234567", email="x@example.com")
        self.client.force_login(user)
        response = self.client.post("/settings/delete/", {"password": "a-strong-pass-123", "confirm": "on"})
        self.assertEqual(response.status_code, 302)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertIsNone(user.phone)
        self.assertIsNone(user.email)
        self.assertIsNotNone(user.deleted_at)
