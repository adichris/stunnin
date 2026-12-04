from django.db import models


class SmsMessage(models.Model):
    class Status(models.TextChoices):
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"
        LOGGED = "logged", "Logged (no API key)"

    to = models.CharField(max_length=12)
    message = models.TextField()
    purpose = models.CharField(max_length=40, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices)
    provider_response = models.JSONField(default=dict, blank=True)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-sent_at"]
        verbose_name = "SMS message"

    def __str__(self):
        return f"{self.purpose} to {self.to} ({self.status})"
