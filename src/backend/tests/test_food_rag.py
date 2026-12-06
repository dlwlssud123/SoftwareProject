import copy
import logging
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from agetech_data.rag.search import Hit, format_context

from app.core.errors import AppError
from app.schemas.welfare_chat import WelfareGroundedAnswer
from app.services import food_rag, nvidia_ai, rag_embedding


def hit(rank, similarity, source_type="recipe", source_id="28", title="고등어된장구이"):
    return Hit(
        rank,
        similarity,
        {
            "chunk_id": f"{source_type}:{source_id}:all:1",
            "source_type": source_type,
            "source_id": source_id,
            "title": title,
            "content": f"{title} 재료와 만드는 법",
            "source_url": "https://www.nics.go.kr/food"
            if source_type == "seasonal"
            else None,
            "source_checked_at": None,
        },
    )


@pytest.fixture
def food(monkeypatch):
    state = {"hits": [hit(1, 0.62)], "answer": None, "allergies": []}

    def retrieve(db, vector, allergies=()):
        state["allergies"].append(set(allergies))
        return state["hits"]

    monkeypatch.setattr(rag_embedding, "embed_query", lambda message: [0.0] * 1024)
    monkeypatch.setattr(food_rag, "retrieve", retrieve)
    call = Mock(side_effect=lambda message, context: state["answer"])
    monkeypatch.setattr(nvidia_ai, "food_chat", call)
    state["call"] = call
    return state


def test_strong_food_match_answers_from_cited_sources(food):
    food["hits"] = [hit(1, 0.62), hit(2, 0.58, "seasonal", "11-배추", "11월 배추")]
    food["answer"] = WelfareGroundedAnswer(
        answer="고등어된장구이를 해 보세요 [1]. 배추는 속이 꽉 찬 것을 고르세요 [2].",
        citations=[1, 2],
    )
    result = food_rag.answer(Mock(), "고등어로 뭘 해 먹지")
    assert result.answer.endswith("[2].")
    assert [
        (s.number, s.source_type, s.source_id, s.title) for s in result.sources
    ] == [
        (1, "recipe", "28", "고등어된장구이"),
        (2, "seasonal", "11-배추", "11월 배추"),
    ]
    assert result.sources[1].url == "https://www.nics.go.kr/food"
    context = food["call"].call_args.args[1]
    assert "[1] 고등어된장구이 재료와 만드는 법" in context


@pytest.mark.parametrize("similarity", [0.30, 0.45, 0.52])
def test_weak_or_no_food_match_leaves_the_plain_assistant(food, similarity):
    food["hits"] = [hit(1, similarity)]
    assert food_rag.answer(Mock(), "글자 크기는 어디서 바꿔요") is None
    food["call"].assert_not_called()


def test_retrieval_off_leaves_the_plain_assistant(food, monkeypatch):
    def off(message):
        raise rag_embedding.unavailable("RAG_NOT_CONFIGURED")

    monkeypatch.setattr(rag_embedding, "embed_query", off)
    assert food_rag.answer(Mock(), "고등어 요리") is None
    food["call"].assert_not_called()


@pytest.mark.parametrize(
    ("answer", "citations", "expected"),
    [
        # the model found no matching source and answered generally
        (
            "생선은 비린내를 잡으려면 생강을 쓰면 좋아요.",
            [],
            "생선은 비린내를 잡으려면 생강을 쓰면 좋아요.",
        ),
        # a number that opens no retrieved source, or one it did not list
        ("고등어된장구이를 추천해요 [3].", [3], "고등어된장구이를 추천해요."),
        ("고등어된장구이를 추천해요 [1].", [], "고등어된장구이를 추천해요."),
        # model URLs are never shown
        ("자세한 건 https://example.test 를 보세요 [1].", [1], "자세한 건 를 보세요."),
    ],
)
def test_unverifiable_numbers_keep_the_text_without_sources(
    food, answer, citations, expected
):
    food["answer"] = WelfareGroundedAnswer(answer=answer, citations=citations)
    result = food_rag.answer(Mock(), "고등어 요리")
    assert result.answer == expected
    assert result.sources == []


@pytest.mark.parametrize(
    ("answer", "citations", "reason"),
    [
        ("생선은 생강으로 비린내를 잡아요.", [], "reason=no_citations"),
        ("고등어된장구이를 추천해요 [3].", [3], "reason=citations shown=[3]"),
    ],
)
def test_plain_fallback_logs_only_a_reason_code(
    food, caplog, answer, citations, reason
):
    food["answer"] = WelfareGroundedAnswer(answer=answer, citations=citations)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        result = food_rag.answer(Mock(), "private-question 고등어 요리")
    assert result.sources == []
    assert "Food answer used without sources " + reason in caplog.text
    assert "private" not in caplog.text and "고등어" not in caplog.text
    assert "생강" not in caplog.text


def test_provider_errors_surface_without_a_second_model_call(food, monkeypatch):
    plain = Mock()
    monkeypatch.setattr(nvidia_ai, "chat", plain)
    food["call"].side_effect = nvidia_ai.unavailable()
    with pytest.raises(AppError):
        food_rag.answer(Mock(), "고등어 요리")
    plain.assert_not_called()


@pytest.mark.parametrize(
    "change",
    ["hidden", "content", "title", "source_url", "source_checked_at", "index_version"],
)
def test_source_change_during_model_call_never_returns_old_answer(
    food, monkeypatch, change
):
    before = [hit(1, 0.62)]
    after = copy.deepcopy(before)
    if change == "hidden":
        after = []
    else:
        after[0].chunk[change] = "changed"
    retrieval = Mock(side_effect=[before, after])
    monkeypatch.setattr(food_rag, "retrieve", retrieval)
    food["answer"] = WelfareGroundedAnswer(answer="고등어된장구이 [1].", citations=[1])
    with pytest.raises(AppError) as error:
        food_rag.answer(Mock(), "고등어 요리")
    assert error.value.code == "RAG_SOURCES_CHANGED"
    assert retrieval.call_count == 2
    food["call"].assert_called_once()


def database(rows, next_chunk=None):
    """A session answering the version, search and next-chunk queries of food_rag.retrieve."""
    calls = []

    def execute(statement, params=None):
        sql = str(statement)
        calls.append((sql, params))
        result = Mock()
        if ":chunk_id" in sql:
            result.mappings.return_value.one_or_none.return_value = next_chunk
        elif sql.lstrip().startswith("SELECT index_version"):
            result.mappings.return_value.one_or_none.return_value = {
                "index_version": "test-index",
                "embedding_model": food_rag.MODEL_ID,
            }
        else:
            result.mappings.return_value.all.return_value = rows
        return result

    db = Mock()
    db.execute.side_effect = execute
    return db, calls


def row(rank, similarity, *args, **cells):
    return dict(hit(rank, similarity, *args).chunk, similarity=similarity, **cells)


def test_food_retrieval_normalizes_postgres_timestamp_for_prompt():
    db, _ = database(
        [row(1, 0.62, source_checked_at=datetime(2026, 12, 4, tzinfo=UTC))]
    )
    hits = food_rag.retrieve(db, [0.0] * 1024)
    assert "확인 2026-12-04" in format_context(hits)


def test_best_source_also_brings_its_next_closest_chunk():
    # 2026-12-04: a spinach storage question matched the eating section first, so the
    # model never saw the storage section and used another food's storage advice.
    spinach = dict(
        row(1, 0.70, "seasonal", "m12-59", "12월 시금치"),
        chunk_id="seasonal:m12-59:intake:5",
        content="[제철 식재료] 12월 · 시금치\n먹는 법: 데쳐서 나물로",
    )
    other = row(2, 0.61, "seasonal", "m3-27", "3월 냉이")
    db, calls = database(
        [spinach, other],
        {
            "chunk_id": "seasonal:m12-59:store:4",
            "content": "[제철 식재료] 12월 · 시금치\n보관법: 키친타월에 싸서 세워 보관",
        },
    )
    hits = food_rag.retrieve(db, [0.0] * 1024)
    assert hits[0].chunk["content"] == (
        "[제철 식재료] 12월 · 시금치\n먹는 법: 데쳐서 나물로\n"
        "보관법: 키친타월에 싸서 세워 보관"
    )
    assert hits[0].chunk["next_chunk_id"] == "seasonal:m12-59:store:4"
    assert hits[1].chunk["content"] == other["content"]  # only the best source grows
    assert [h.rank for h in hits] == [1, 2]
    (params,) = [p for sql, p in calls if ":chunk_id" in sql]
    assert params["source_type"] == "seasonal" and params["source_id"] == "m12-59"
    assert params["chunk_id"] == "seasonal:m12-59:intake:5"
    assert params["embedding_model"] == food_rag.MODEL_ID


def test_single_chunk_source_is_unchanged():
    db, _ = database([row(1, 0.62)], next_chunk=None)
    (only,) = food_rag.retrieve(db, [0.0] * 1024)
    assert only.chunk["content"] == "고등어된장구이 재료와 만드는 법"
    assert "next_chunk_id" not in only.chunk


def test_no_food_match_skips_the_next_chunk_query():
    db, calls = database([])
    assert food_rag.retrieve(db, [0.0] * 1024) == []
    assert not [sql for sql, _ in calls if ":chunk_id" in sql]


@pytest.mark.parametrize(
    ("content", "extra", "expected"),
    [
        (
            "[레시피] 죽\n재료: 쌀",
            "[레시피] 죽\n만드는 법: 끓인다",
            "[레시피] 죽\n재료: 쌀\n만드는 법: 끓인다",
        ),
        (
            "[레시피] 죽\n재료: 쌀",
            "만드는 법: 끓인다",
            "[레시피] 죽\n재료: 쌀\n만드는 법: 끓인다",
        ),
        ("한 줄", "한 줄", "한 줄\n한 줄"),
    ],
)
def test_next_chunk_drops_only_a_repeated_heading(content, extra, expected):
    assert food_rag.with_next_chunk(content, extra) == expected


def test_user_allergies_limit_both_searches(food):
    # The re-check after the model call must search the same allergy-safe sources,
    # otherwise an unchanged answer would look like a changed source.
    food["answer"] = WelfareGroundedAnswer(answer="고등어된장구이 [1].", citations=[1])
    assert food_rag.answer(Mock(), "고등어 요리", {"대두", "밀"}).sources
    assert food["allergies"] == [{"대두", "밀"}, {"대두", "밀"}]


def test_retrieval_sends_allergies_to_the_search():
    db, calls = database([])
    food_rag.retrieve(db, [0.0] * 1024, {"새우", "대두"})
    (params,) = [p for sql, p in calls if p and "allergies" in p]
    assert params["allergies"] == ["대두", "새우"]
    db, calls = database([])
    food_rag.retrieve(db, [0.0] * 1024)
    (params,) = [p for sql, p in calls if p and "allergies" in p]
    assert params["allergies"] == []  # no allergies: no filter, as before
