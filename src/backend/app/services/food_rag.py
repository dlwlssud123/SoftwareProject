"""Ground the general assistant on published recipe / seasonal-food chunks when a question is about food.

The welfare answer (welfare_rag) always searches; the general assistant also covers app usage and
everyday questions, so it uses the evidence only when the best food chunk is a strong match
(evidence_status "ok", top similarity >= 0.53 — every recipe and seasonal evaluation question in
docs/data/rag_search_report.md scored above it, and off-topic questions below). Otherwise, or when the
embedding service / index is unavailable, it returns None and the caller answers as before, so the
assistant is never worse than without retrieval. One model call either way.
"""

import json
import logging
import re

from agetech_data.rag.embedder import MODEL_ID
from agetech_data.rag.search import FOOD_TYPES, Hit, evidence_status, format_context
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.errors import AppError
from app.schemas.ai import ChatResult, ChatSource
from app.services import nvidia_ai, rag_embedding
from app.services.welfare_rag import search_statement, shown_numbers

logger = logging.getLogger("uvicorn.error")
NUMBER = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")
URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
SPACES = re.compile(r"[ \t]{2,}")


def retrieve(db, vector) -> list[Hit]:
    """Top published food chunks (one per recipe / seasonal food) for the question vector."""
    try:
        db.execute(text("SET LOCAL TIME ZONE 'Asia/Seoul'"))
        version = (
            db.execute(
                text(
                    "SELECT index_version, embedding_model FROM rag_index_version WHERE status = 'active'"
                )
            )
            .mappings()
            .one_or_none()
        )
        if version is None or version["embedding_model"] != MODEL_ID:
            return []
        rows = (
            db.execute(
                search_statement(),
                {
                    "q": json.dumps(vector),
                    "embedding_model": MODEL_ID,
                    "source_types": list(FOOD_TYPES),
                    "ctpv": None,
                    "sgg": None,
                    "allergies": [],
                },
            )
            .mappings()
            .all()
        )
    except SQLAlchemyError:
        db.rollback()
        return []
    hits = []
    for rank, row in enumerate(rows, 1):
        chunk = dict(row)
        checked = chunk["source_checked_at"]
        chunk["source_checked_at"] = (
            checked.isoformat() if checked is not None else None
        )
        chunk["index_version"] = version["index_version"]
        hits.append(
            Hit(rank, round(max(-1, min(1, float(row["similarity"]))), 4), chunk)
        )
    return hits


def answer(db, message) -> ChatResult | None:
    """A grounded answer, or None when the plain assistant should answer instead."""
    try:
        vector = rag_embedding.embed_query(message)
    except AppError:
        return None  # retrieval is off or the embedding worker is down
    hits = retrieve(db, vector)
    if evidence_status(hits) != "ok":
        return None
    context = format_context(hits)
    # Freeze all evidence, including its active index, before releasing the read transaction.
    signature = [(h.rank, dict(h.chunk)) for h in hits]
    db.commit()  # release the read transaction while the model responds
    generated = nvidia_ai.food_chat(
        message, context
    )  # provider errors surface as before
    current = retrieve(db, vector)
    if [(h.rank, h.chunk) for h in current] != signature:
        # Never reuse a model answer after a source was hidden, revised or re-indexed.
        raise rag_embedding.unavailable("RAG_SOURCES_CHANGED")
    shown = shown_numbers(generated.answer)
    selected = [h for h in hits if h.rank in shown]
    has_url = re.search(r"https?://|www\.", generated.answer, re.I) is not None
    valid = (
        shown
        and not has_url
        and shown <= set(generated.citations)
        and len(selected) == len(shown)
    )
    if not valid:
        # Reason codes only: no question, answer or source text in logs.
        if shown or generated.citations or has_url:
            logger.warning(
                "Food answer used without sources reason=%s",
                "url"
                if has_url
                else f"citations shown={sorted(shown & {1, 2, 3, 4, 5})}",
            )
        else:
            # Strong evidence, but the model judged no source fits the question. Without this
            # line a plain answer here looks the same as a weak match in the logs.
            logger.info("Food answer used without sources reason=no_citations")
        # The model answered generally (no matching source) or its numbers do not match the
        # sources: keep the text without numbers or model URLs, attach nothing. No second call.
        plain = SPACES.sub(" ", NUMBER.sub("", URL.sub("", generated.answer))).strip()
        if not plain:
            raise nvidia_ai.unavailable("AI_RESPONSE_INVALID")
        return ChatResult(answer=plain, model=get_settings().nvidia_model)
    return ChatResult(
        answer=generated.answer,
        model=get_settings().nvidia_model,
        sources=[
            ChatSource(
                number=h.rank,
                source_type=h.chunk["source_type"],
                source_id=h.source_id,
                title=h.title,
                url=h.chunk["source_url"],
            )
            for h in selected
        ],
    )
