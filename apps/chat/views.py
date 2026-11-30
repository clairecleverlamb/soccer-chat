from django.http import JsonResponse
from apps.core.views import SectionView
from apps.knowledge.services import active_chunks
from .prompts import build_prompt, render_grounded_answer
from .retrieval import top_chunks
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .models import ChatLog, ChatRequest

def serialize_source(chunk, score):
    release = chunk.release
    return {
        "chunk_id": chunk.pk,
        "source_id": chunk.source_id,   
        "title": chunk.title,
        "ordinal": chunk.ordinal,
        "snippet": chunk.text,
        "metadata": chunk.metadata,
        "score": score,
        "release_id": release.pk,
        "published_at": release.published_at.isoformat(),
    }


class ChatView(SectionView):
    template_name = "chat/index.html"
    title = "Ask in chat"
    summary = (
        "Ask about player stats and soccer concepts using the published soccer "
        "knowledge base."
    )

    def post(self, request, *args, **kwargs):
        user_question = request.POST.get("question", "").strip()

        if not user_question:
            return JsonResponse({"error": "No question provided."}, status=400)

        hits = top_chunks(user_question, active_chunks("soccer"), k=4)
        request._chat_no_results = not hits
        sources = [serialize_source(c, s) for c, s in hits]
        prompt = build_prompt(user_question, hits)

        return JsonResponse({
            "question": user_question,
            "answer": render_grounded_answer(prompt),
            "intent": prompt.intent.value,
            "sources": sources,
            "sources_count": len(sources),
        })

def _parse_timestamp(raw):
    """Turn a datetime-local string into an aware datetime (None if blank)."""
    raw = raw.strip()
    if not raw:
        return None
    value = parse_datetime(raw)
    if value is None:
        raise ValueError(raw)
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return value


@login_required
def chat_stats(request):
    if not request.user.is_superuser:
        raise PermissionDenied

    log = ChatLog.load()
    queries_per_user = (
        log.totalquerieslogin / log.users if log.users else 0
    )
    no_results_rate = (
        log.totalnoresults / log.totalqueries * 100 if log.totalqueries else 0
    )

    start_raw = request.GET.get("start", "")
    end_raw = request.GET.get("end", "")
    search = None
    search_error = None

    if start_raw.strip() or end_raw.strip():
        try:
            start = _parse_timestamp(start_raw)
            end = _parse_timestamp(end_raw)
        except ValueError:
            search_error = "That timestamp isn't valid."
        else:
            if start and end and start > end:
                search_error = "The start must be before the end."
            else:
                qs = ChatRequest.objects.all()
                if start:
                    qs = qs.filter(created_at__gte=start)
                if end:
                    qs = qs.filter(created_at__lte=end)
                search = qs.aggregate(
                    total=Count("pk"),
                    successful=Count("pk", filter=Q(status_code__gte=200, status_code__lt=400)),
                    rejected=Count("pk", filter=Q(status_code__gte=400, status_code__lt=500)),
                    failed=Count("pk", filter=Q(status_code__gte=500)),
                    no_results=Count("pk", filter=Q(no_results=True)),
                )
                search["start"] = start
                search["end"] = end

    return render(request, "chat/stats.html", {
        "log": log,
        "queries_per_user": queries_per_user,
        "start_raw": start_raw,
        "end_raw": end_raw,
        "search": search,
        "search_error": search_error,
        "no_results_rate": no_results_rate,
    })