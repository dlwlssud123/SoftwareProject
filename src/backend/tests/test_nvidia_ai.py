import base64
import io
import json
import logging
from unittest.mock import Mock
from urllib.error import HTTPError, URLError

import pytest
from PIL import Image, PngImagePlugin
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.schemas.ai import (
    ChatAnswer,
    ChatRequest,
    DocumentText,
    FoodInference,
    IngredientInference,
    PhotoRequest,
)
from app.services import nvidia_ai


def picture(*, size=(64, 64), metadata=False):
    output = io.BytesIO()
    info = PngImagePlugin.PngInfo()
    if metadata:
        info.add_text("Author", "private-person")
    Image.new("RGB", size, "green").save(output, format="PNG", pnginfo=info)
    return output.getvalue()


@pytest.fixture
def configured(monkeypatch):
    settings = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://test@localhost/test",
        nvidia_ai_enabled=True,
        nvidia_api_key=SecretStr("fixture"),
    )
    monkeypatch.setattr(nvidia_ai, "get_settings", lambda: settings)
    return settings


def test_preprocessing_removes_metadata_and_resizes_without_writing_files():
    clean = nvidia_ai.sanitize_photo(
        base64.b64encode(picture(size=(1500, 1200), metadata=True))
    )
    with Image.open(io.BytesIO(clean)) as decoded:
        assert decoded.format == "JPEG" and decoded.size == (1024, 819)
        assert not decoded.getexif() and "Author" not in decoded.info
    assert b"private-person" not in clean


def test_document_transcription_uses_image_and_copies_only_text(
    configured, monkeypatch
):
    clean = nvidia_ai.sanitize_photo(
        base64.b64encode(picture(size=(1500, 1200), metadata=True)), max_side=1600
    )
    with Image.open(io.BytesIO(clean)) as decoded:
        assert decoded.size == (1500, 1200)
        assert "Author" not in decoded.info
    opener = Mock()
    opener.open.return_value = reply(
        json.dumps({"text": "주민센터 안내\n[읽기 어려움]"})
    )
    monkeypatch.setattr(nvidia_ai, "build_opener", lambda *_: opener)
    assert nvidia_ai.transcribe_document(clean).text == "주민센터 안내\n[읽기 어려움]"
    body = json.loads(opener.open.call_args.args[0].data)
    parts = body["messages"][1]["content"]
    assert [part["type"] for part in parts] == ["text", "image_url"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert DocumentText(text=None).text is None
    with pytest.raises(ValidationError):
        DocumentText.model_validate({"text": "  "})


@pytest.mark.parametrize(
    "raw", [b"not an image", b"", b"x" * (nvidia_ai.MAX_IMAGE_BYTES + 1)]
)
def test_invalid_images_never_reach_provider(raw, monkeypatch):
    provider = Mock()
    monkeypatch.setattr(nvidia_ai, "build_opener", provider)
    with pytest.raises(AppError) as error:
        nvidia_ai.sanitize_photo(base64.b64encode(raw))
    assert error.value.status_code == 422
    provider.assert_not_called()


def test_oversized_dimensions_and_animated_images_are_rejected():
    for raw in [picture(size=(4097, 1))]:
        with pytest.raises(AppError):
            nvidia_ai.sanitize_photo(base64.b64encode(raw))
    output = io.BytesIO()
    Image.new("RGB", (10, 10), "red").save(
        output,
        format="PNG",
        save_all=True,
        append_images=[Image.new("RGB", (10, 10), "blue")],
    )
    with pytest.raises(AppError):
        nvidia_ai.sanitize_photo(base64.b64encode(output.getvalue()))


def reply(content, *, finish="stop"):
    response = Mock()
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.read.return_value = json.dumps(
        {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
    ).encode()
    return response


def test_ingredient_provider_uses_bounded_text_reference_not_photo_or_profile(
    configured, monkeypatch
):
    opener = Mock()
    opener.open.return_value = reply('{"ingredients":[{"name":"양파","amount_g":50}]}')
    monkeypatch.setattr(nvidia_ai, "build_opener", lambda *_: opener)
    reference = {"name": "양파요리", "ingredients_text": "양파 50g, 기름 5g"}
    result = nvidia_ai.estimate_ingredients("양파요리", 200, reference)
    assert result.ingredients[0].amount_g == 50
    body = json.loads(opener.open.call_args.args[0].data)
    payload = json.loads(body["messages"][1]["content"])
    assert payload == {
        "dish_name": "양파요리",
        "suggested_cooked_serving_grams": 200,
        "reference_recipe": reference,
    }
    assert "image_url" not in json.dumps(body) and "profile" not in payload


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"name": "양파", "amount_g": 0}],
        [{"name": "양파", "amount_g": "50"}],
        [{"name": "양파", "amount_g": 50, "energy_kcal": 20}],
        [{"name": "양파", "amount_g": 50}, {"name": "양파", "amount_g": 50}],
        [{"name": f"재료{i}", "amount_g": 10} for i in range(9)],
        [{"name": "재료1", "amount_g": 1400}, {"name": "재료2", "amount_g": 1400}],
    ],
)
def test_ingredient_model_rejects_unbounded_guessed_nutrients_or_duplicates(rows):
    with pytest.raises(ValidationError):
        IngredientInference.model_validate({"ingredients": rows})


def test_real_request_contract_uses_fixed_host_json_and_no_redirect_policy(
    configured, monkeypatch
):
    opener = Mock()
    opener.open.return_value = reply('{"answer":"안녕하세요!"}')
    make = Mock(return_value=opener)
    monkeypatch.setattr(nvidia_ai, "build_opener", make)
    result = nvidia_ai.chat("안녕하세요")
    assert result.answer == "안녕하세요!"
    request = opener.open.call_args.args[0]
    assert request.full_url == nvidia_ai.ENDPOINT
    assert request.get_header("Authorization") == "Bearer fixture"
    body = json.loads(request.data)
    assert body["model"] == configured.nvidia_model and body["stream"] is False
    assert len(body["messages"]) == 2 and body["messages"][1]["content"] == "안녕하세요"
    assert (
        make.call_args.args[0].redirect_request(None, None, None, None, None, None)
        is None
    )
    assert opener.open.call_args.kwargs["timeout"] == 25
    assert "fixture" not in repr(configured)


@pytest.mark.parametrize(
    "content,finish",
    [
        ("not json", "stop"),
        ('{"answer":""}', "stop"),
        ('{"answer":"hello","private":"data"}', "stop"),
        ('{"answer":"truncated"}', "length"),
        ('{"answer":"하나"}\n\n{"answer":"둘"}', "stop"),
        ('{"answer":"hello"}\n추가 설명', "stop"),
        ('{"answer":"hello"}\n\n{"answer":"hello"', "stop"),
        ('생각 중\n{"answer":"hello"}\n추가 설명', "stop"),
        ('생각 {"answer":"a"},{"citations":[1]}', "stop"),
        ('{"answer":"a"},{"answer":"b"}', "stop"),
        ('{"answer":"a"},[1]', "stop"),
        ('생각 중\n{"answer":"hello"', "stop"),
    ],
)
def test_invalid_or_truncated_outputs_do_not_become_success(
    configured, monkeypatch, content, finish
):
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(open=Mock(return_value=reply(content, finish=finish))),
    )
    with pytest.raises(AppError) as error:
        nvidia_ai.chat("사용법")
    assert error.value.code == "AI_RESPONSE_INVALID"


@pytest.mark.parametrize(
    "failure,status",
    [
        (URLError("private-upstream-detail"), 503),
        (
            HTTPError(
                nvidia_ai.ENDPOINT,
                401,
                "private-upstream-detail",
                {},
                io.BytesIO(b"private error body"),
            ),
            503,
        ),
        (
            HTTPError(
                nvidia_ai.ENDPOINT, 429, "rate", {}, io.BytesIO(b"private error body")
            ),
            429,
        ),
    ],
)
def test_upstream_failures_hide_response_body_and_credentials(
    configured, monkeypatch, failure, status
):
    monkeypatch.setattr(
        nvidia_ai, "build_opener", lambda *_: Mock(open=Mock(side_effect=failure))
    )
    with pytest.raises(AppError) as error:
        nvidia_ai.chat("사용법")
    assert error.value.status_code == status
    assert "private" not in str(error.value) and "fixture" not in str(error.value)


def test_food_output_does_not_accept_guessed_nutrients_or_inconsistent_results():
    for body in [
        {
            "is_food": False,
            "foods": [
                {"name": "밥", "confidence": "high", "standard_serving_grams": 200}
            ],
        },
        {"is_food": True, "foods": []},
        {
            "is_food": True,
            "foods": [
                {
                    "name": "밥",
                    "confidence": "high",
                    "standard_serving_grams": 200,
                    "energy_kcal": 300,
                }
            ],
        },
    ]:
        with pytest.raises(ValidationError):
            FoodInference.model_validate(body)


def test_external_processing_requires_explicit_boolean_and_bounded_payload():
    for consent in (False, 1, "true"):
        with pytest.raises(ValidationError):
            ChatRequest(message="사용법", allow_external_processing=consent)
    with pytest.raises(ValidationError):
        PhotoRequest(image_base64="x" * 2800001, allow_external_processing=True)
    with pytest.raises(ValidationError):
        ChatAnswer(answer="\ud800")


def test_welfare_provider_receives_only_question_and_public_evidence(
    configured, monkeypatch
):
    from app.schemas.welfare_chat import WelfareGroundedAnswer

    opener = Mock()
    opener.open.return_value = reply('{"answer":"공식 자료 안내 [1]","citations":[1]}')
    monkeypatch.setattr(nvidia_ai, "build_opener", lambda *_: opener)
    result = nvidia_ai.welfare_chat("난방비 지원", "[1] 공개 지원 안내")
    assert isinstance(result, WelfareGroundedAnswer) and result.citations == [1]
    request = opener.open.call_args.args[0]
    body = json.loads(request.data)
    assert request.full_url == nvidia_ai.ENDPOINT
    assert json.loads(body["messages"][1]["content"]) == {
        "question": "난방비 지원",
        "official_evidence": "[1] 공개 지원 안내",
    }
    assert len(body["messages"]) == 2


def test_food_provider_receives_only_question_and_app_sources(configured, monkeypatch):
    from app.schemas.welfare_chat import WelfareGroundedAnswer

    opener = Mock()
    opener.open.return_value = reply(
        '{"answer":"두부조림을 추천해요 [1]. 두부를 간장에 졸여요.","citations":[1]}'
    )
    monkeypatch.setattr(nvidia_ai, "build_opener", lambda *_: opener)
    result = nvidia_ai.food_chat("두부 반찬", "[1] 두부조림 재료와 만드는 법")
    assert isinstance(result, WelfareGroundedAnswer) and result.citations == [1]
    body = json.loads(opener.open.call_args.args[0].data)
    assert len(body["messages"]) == 2
    assert json.loads(body["messages"][1]["content"]) == {
        "question": "두부 반찬",
        "app_sources": "[1] 두부조림 재료와 만드는 법",
    }


@pytest.mark.parametrize("separator", ["\n\n", "\n", ""])
def test_identical_repeated_answer_is_one_answer(configured, monkeypatch, separator):
    # 2026-12-01 server: the model returned the same welfare JSON twice, which
    # turned every grounded answer into references_only.
    answer = (
        '{"answer":"자료에 따르면 식사배달 지원이 있어요 [1] '
        '실제 대상 여부는 담당 기관에서 확인해 주세요.","citations":[1]}'
    )
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(open=Mock(return_value=reply(answer + separator + answer))),
    )
    result = nvidia_ai.welfare_chat("도시락 배달", "[1] 식사배달")
    assert result.citations == [1] and result.answer.startswith("자료에 따르면")


# Shapes the welfare model returned on the 2026-12-02 server runs (texts shortened).
KNEE = "본인부담 검사·진료·수술비 중 120만원 한도로 실비 지원됩니다. [1]"
BARBER = "대구광역시 남구 경로우대사업으로 할인된 가격으로 이용할 수 있습니다 [1]"
HEATING = "저소득층 등에게는 지역난방 열요금이 지원됩니다. [1]"
CATARACT = "만 60세 이상 수급권자 등에게 백내장 수술비 지원이 제공됩니다. [1]"
PENSION = "65세 이상 차상위계층에 속한 경우 월 8만원을 받을 수 있습니다. [1]"
MODEL_SHAPES = [
    (  # reasoning leaked into the answer field after the budget, JSON last
        ' says "수술비 지원 범위 : 본인부담금에 해당하는 검사비, 진료비 및 수술비를 120만원 한도로 실비 지원합니다." '
        "That's short.\n\nAdd [1] after.\n\nThus final JSON.\n\n"
        f'{{"answer":"{KNEE}","citations":[1]}}',
        KNEE,
    ),
    (  # a template draft inside the reasoning, the real answer last
        f'"{BARBER}" Need to follow format: {{"answer":"... [1] ...","citations":[1]}} '
        f'Ensure answer includes [1].\n\n{{"answer":"{BARBER}","citations":[1]}}',
        BARBER,
    ),
    (  # one object split in two parts
        f'{{"answer":"{HEATING}"}},{{"citations":[1]}}',
        HEATING,
    ),
    (  # split parts, then the whole object again
        f'{{"answer":"{CATARACT}"}},{{"citations":[1]}}\n\n'
        f'{{"answer":"{CATARACT}","citations":[1]}}',
        CATARACT,
    ),
    (  # the answer as plain text, then the JSON on the same line
        f'{PENSION} {{"answer":"{PENSION}","citations":[1]}}',
        PENSION,
    ),
    (  # split parts on separate lines, no comma
        f'{{"answer":"{CATARACT}"}} \n{{"citations":[1]}}',
        CATARACT,
    ),
    (  # the whole object again inside a ```json fence
        f'{{"answer":"{HEATING}","citations":[1]}}\n```json\n'
        f'{{"answer":"{HEATING}","citations":[1]}}\n```',
        HEATING,
    ),
]


@pytest.mark.parametrize("content,answer", MODEL_SHAPES)
def test_server_seen_output_shapes_keep_the_final_answer(
    configured, monkeypatch, content, answer
):
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(open=Mock(return_value=reply(content))),
    )
    result = nvidia_ai.welfare_chat("수술비", "[1] 수술비 지원")
    assert result.answer == answer and result.citations == [1]


def test_welfare_model_may_report_no_matching_source(configured, monkeypatch):
    # 2026-12-02 server: a weather question got this answer, which the old schema
    # (at least one citation) rejected and showed five unrelated sources instead.
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(
            open=Mock(return_value=reply('{"answer":"확인되지 않음","citations":[]}'))
        ),
    )
    assert nvidia_ai.welfare_chat("오늘 날씨", "[1] 식사배달").citations == []


@pytest.mark.parametrize(
    "content,reason",
    [
        ("생각만 쓰고 끝난 private-output", "reason=json"),
        (
            '{"answer":"private-output","extra":1}',
            "reason=schema extra:extra_forbidden",
        ),
        ('{"answer":"private-output"}\n\n{"answer":"다른 답"}', "reason=More than one"),
    ],
)
def test_rejected_output_logs_only_the_reason(
    configured, monkeypatch, caplog, content, reason
):
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(open=Mock(return_value=reply(content))),
    )
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        with pytest.raises(AppError):
            nvidia_ai.chat("private-question")
    assert "result=ChatAnswer " + reason in caplog.text
    assert "private" not in caplog.text


@pytest.mark.parametrize("nested", [False, True])
def test_model_controlled_extra_field_names_never_enter_logs(
    configured, monkeypatch, caplog, nested
):
    marker = "private-question-and-health-sentinel"
    value = (
        {
            "is_food": True,
            "foods": [
                {
                    "name": "밥",
                    "confidence": "high",
                    "standard_serving_grams": 100,
                    marker: "private-value",
                }
            ],
        }
        if nested
        else {"answer": "정상 답변", marker: "private-value"}
    )
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(open=Mock(return_value=reply(json.dumps(value)))),
    )
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        with pytest.raises(AppError):
            nvidia_ai._generate(
                "fixture", "private-question", FoodInference if nested else ChatAnswer
            )
    assert "extra_forbidden" in caplog.text
    assert "private" not in caplog.text


def test_provider_controlled_finish_reason_is_not_logged(
    configured, monkeypatch, caplog
):
    monkeypatch.setattr(
        nvidia_ai,
        "build_opener",
        lambda *_: Mock(open=Mock(return_value=reply("{}", finish="private-response"))),
    )
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        with pytest.raises(AppError):
            nvidia_ai.chat("private-question")
    assert "Incomplete response" in caplog.text
    assert "private" not in caplog.text
