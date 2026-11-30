import logging
from time import perf_counter, time

from django.db import DatabaseError, transaction

from .models import ChatLog, ChatRequest, ChatUser


logger = logging.getLogger(__name__)

HUMAN_GAP_CAP_MS = 30 * 60 * 1000  # ignore idle gaps over 30 minutes
_LAST_RESPONSE_KEY = "chatlog_last_response"


def _human_gap_ms(request):
    """Return ms since this session's previous chat request, and stamp the session."""
    session = getattr(request, "session", None)
    if session is None:
        return None

    now = time()
    gap_ms = None
    last = session.get(_LAST_RESPONSE_KEY)
    if last is not None:
        candidate = (now - last) * 1000
        if 0 <= candidate <= HUMAN_GAP_CAP_MS:
            gap_ms = candidate
    session[_LAST_RESPONSE_KEY] = now
    return gap_ms


class ChatMetricsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        started = perf_counter()
        response = self.get_response(request)
        elapsed = (perf_counter() - started) * 1000

        match = request.resolver_match
        is_chat_request = (
            request.method == "POST"
            and match is not None
            and match.view_name == "chat:index"
        )

        if is_chat_request:
            error_type = getattr(request, "_chat_error_type", "")
            no_results = getattr(request, "_chat_no_results", False)

            if response.status_code >= 500 and not error_type:
                error_type = f"HTTP {response.status_code}"

            try:
                ChatRequest.objects.create(
                    response_ms=round(elapsed, 2),
                    status_code=response.status_code,
                    error_type=error_type,
                    no_results=no_results,
                )
            except DatabaseError:
                logger.exception("Could not save chat request metrics.")

            try:
                user = getattr(request, "user", None)
                is_logged_in = bool(user and user.is_authenticated)
                human_gap_ms = _human_gap_ms(request)

                # Atomic so a failed summary update can't leave a user
                # registered without having been counted.
                with transaction.atomic():
                    is_new_user = False
                    if is_logged_in:
                        _, is_new_user = ChatUser.objects.get_or_create(user=user)
                    ChatLog.record_request(
                        response_ms=round(elapsed, 2),
                        status_code=response.status_code,
                        is_new_user=is_new_user,
                        is_logged_in=is_logged_in,
                        human_gap_ms=human_gap_ms,
                        no_results=no_results,
                    )
            except DatabaseError:
                logger.exception("Could not update chat log summary.")

        return response

    def process_exception(self, request, exception):
        request._chat_error_type = type(exception).__name__
        return None