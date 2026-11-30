from django.db import models
from django.db.models import ExpressionWrapper, F, FloatField
from django.db.models.functions import Cast
from django.conf import settings

class ChatUser(models.Model):
    """One row per logged-in user who has used chat; drives ChatLog.users."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="chat_user",
    )
    first_seen = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Chat user {self.user_id}"


class SingletonModel(models.Model):
    """Abstract base: exactly one row, always pk=1."""

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        return (0, {})  # the singleton cannot be deleted

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


def _float(field_name):
    return Cast(F(field_name), FloatField())


class ChatLog(SingletonModel):
    users = models.IntegerField(default=0)
    totalqueries = models.IntegerField(default=0)
    totalquerieslogin = models.IntegerField(default=0)
    avgresponsechat = models.FloatField(default=0, help_text="Mean server time per chat request (ms).")
    avgresponsehuman = models.FloatField(default=0, help_text="Mean gap between a reply and the user's next question (ms).")
    errorrate = models.FloatField(default=0, help_text="Percent of requests with status >= 500.")
    totalnoresults = models.IntegerField(default=0, help_text="Chat requests that found no matching sources.")
    # Helper counters needed for running averages / error rate
    totalerrors = models.IntegerField(default=0)
    humanresponsecount = models.IntegerField(default=0)

    def __str__(self):
        return "Chat log"

    @classmethod
    def record_request(
        cls,
        *,
        response_ms,
        status_code,
        is_new_user=False,
        is_logged_in=False,
        human_gap_ms=None,
        no_results=False,
    ):
        """Atomically fold one request into the singleton (single UPDATE, race-safe)."""
        is_error = int(status_code >= 500)

        # Dependent fields come FIRST: MySQL evaluates SET clauses left to right
        # using already-updated values; other databases use the old row values.
        updates = {
            "avgresponsechat": ExpressionWrapper(
                (F("avgresponsechat") * _float("totalqueries") + response_ms)
                / (_float("totalqueries") + 1),
                output_field=FloatField(),
            ),
            "errorrate": ExpressionWrapper(
                (_float("totalerrors") + is_error) * 100.0
                / (_float("totalqueries") + 1),
                output_field=FloatField(),
            ),
        }
        if human_gap_ms is not None:
            updates["avgresponsehuman"] = ExpressionWrapper(
                (F("avgresponsehuman") * _float("humanresponsecount") + human_gap_ms)
                / (_float("humanresponsecount") + 1),
                output_field=FloatField(),
            )
            updates["humanresponsecount"] = F("humanresponsecount") + 1

        updates["totalqueries"] = F("totalqueries") + 1
        updates["totalquerieslogin"] = F("totalquerieslogin") + int(is_logged_in)
        updates["totalerrors"] = F("totalerrors") + is_error
        updates["totalnoresults"] = F("totalnoresults") + int(no_results)
        if is_new_user:
            updates["users"] = F("users") + 1

        if not cls.objects.filter(pk=1).update(**updates):
            cls.load()  # row didn't exist yet
            cls.objects.filter(pk=1).update(**updates)



class ChatRequest(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    response_ms = models.FloatField()
    status_code = models.PositiveSmallIntegerField()
    error_type = models.CharField(max_length=100, blank=True)
    no_results = models.BooleanField(default=False)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.status_code} - {self.response_ms:.0f} ms"