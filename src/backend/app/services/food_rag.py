"""Ground the general assistant on published recipe / seasonal-food chunks when a question is about food.

The welfare answer (welfare_rag) always searches; the general assistant also covers app usage and
everyday questions, so it uses the evidence only when the best food chunk is a strong match
(evidence_status "ok", top similarity >= 0.53 — every recipe and seasonal evaluation question in
docs/data/rag_search_report.md scored above it, and off-topic questions below). Otherwise, or when the
embedding service / index is unavailable, it returns None and the caller answers as before, so the
assistant is never worse than without retrieval. One model call either way.

The search keeps one chunk per source, so the best source also brings its next-closest chunk. On
2026-12-04 a spinach storage question matched the eating section of the seasonal food first, so the
model never saw the storage text and answered with another food's storage advice. Seasonal foods are
now split into origin / efficacy / buying / storage / eating sections (agetech_data.rag.chunks), and the
next chunk still covers a question that spans two of them.
"""

import json
import logging
import re
from collections.abc import Iterable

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
# The next-closest chunk of one source, visible under the same rules as docs/data/sql/rag_search.sql
# (active index, published source row, same embedding model, not ended).
NEXT_CHUNK = text(
    """
SELECT c.chunk_id, c.content
FROM rag_chunk c
JOIN rag_index_version v ON v.index_version = c.index_version AND v.status = 'active'
JOIN rag_source_active s ON s.source_type = c.source_type AND s.source_id = c.source_id
                        AND s.record_sha256 = c.source_record_sha256
WHERE c.status = 'active'
  AND c.embedding_model = :embedding_model
  AND c.source_type = :source_type
  AND c.source_id = :source_id
  AND c.chunk_id <> :chunk_id
  AND (c.period_end IS NULL OR c.period_end >= current_date)
ORDER BY c.embedding <=> CAST(:q AS vector), c.chunk_id
LIMIT 1
"""
)


def with_next_chunk(content: str, extra: str) -> str:
    """Append another chunk of the same source, without repeating its heading line."""
    head, newline, rest = extra.partition("\n")
    if newline and head == content.partition("\n")[0]:
        extra = rest
    return content + "\n" + extra


def retrieve(db, vector, allergies: Iterable[str] = ()) -> list[Hit]:
    """Top published food chunks (one per recipe / seasonal food) for the question vector.

    With allergies, only chunks whose allergen check is complete and lists none of them are
    searched (docs/data/sql/rag_search.sql, the same rule as the recipe list's filter).
    The first source also carries its next-closest chunk under the same number.
    """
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
                    "allergies": sorted(set(allergies)),
                },
            )
            .mappings()
            .all()
        )
        extra = None
        if rows:
            extra = (
                db.execute(
                    NEXT_CHUNK,
                    {
                        "q": json.dumps(vector),
                        "embedding_model": MODEL_ID,
                        "source_type": rows[0]["source_type"],
                        "source_id": rows[0]["source_id"],
                        "chunk_id": rows[0]["chunk_id"],
                    },
                )
                .mappings()
                .one_or_none()
            )
    except SQLAlchemyError:
        db.rollback()
        return []
    hits = []
    for rank, row in enumerate(rows, 1):
        chunk = dict(row)
        if rank == 1 and extra is not None:
            chunk["content"] = with_next_chunk(chunk["content"], extra["content"])
            chunk["next_chunk_id"] = extra["chunk_id"]
        checked = chunk["source_checked_at"]
        chunk["source_checked_at"] = (
            checked.isoformat() if checked is not None else None
        )
        chunk["index_version"] = version["index_version"]
        hits.append(
            Hit(rank, round(max(-1, min(1, float(row["similarity"]))), 4), chunk)
        )
    return hits


def answer(db, message, allergies: Iterable[str] = ()) -> ChatResult | None:
    """A grounded answer, or None when the plain assistant should answer instead.

    allergies: the user's avoided allergens — recipes and seasonal foods that may contain
    one (or were not fully checked) are never given to the model as sources.
    """
    allergies = frozenset(allergies)
    try:
        vector = rag_embedding.embed_query(message)
    except AppError:
        return None  # retrieval is off or the embedding worker is down
    hits = retrieve(db, vector, allergies)
    if evidence_status(hits) != "ok":
        return None
    context = format_context(hits)
    # Freeze all evidence, including its active index, before releasing the read transaction.
    signature = [(h.rank, dict(h.chunk)) for h in hits]
    db.commit()  # release the read transaction while the model responds
    generated = nvidia_ai.food_chat(
        message, context
    )  # provider errors surface as before
    current = retrieve(db, vector, allergies)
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
