"""품질 점검 결과 공통 형식과 점검 항목 정의.

수준(severity)
- error   : 서비스 노출 보류(hold) 후보. 원문 보완 전에는 앱에 노출하지 않는다.
- warning : 노출하되 이상을 표시(flagged)하고 원문 보완 요청 목록에 올린다.
- info    : 집계만 한다. 가공 결과에는 원문과 함께 남는다.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

Severity = Literal["error", "warning", "info"]

# code: (수준, 보고서용 설명)
ISSUE_RULES: dict[str, tuple[Severity, str]] = {
    # 기본 필드
    "name_missing": ("error", "메뉴명(RCP_NM) 없음"),
    "image_missing": ("info", "대표 이미지(ATT_FILE_NO_MAIN·MK) 없음"),
    # 영양·기준량
    "nutrition_value_invalid": ("warning", "영양 값(열량·탄수화물·단백질·지방·나트륨)이 비었거나 숫자가 아님"),
    "nutrition_energy_mismatch": ("warning", "탄수화물·단백질·지방으로 계산한 열량이 원문 열량과 2배 이상 차이(원문 영양값 이상 의심)"),
    "serving_weight_missing": ("info", "1인분 중량(INFO_WGT) 없음 — 영양값의 기준 중량 확인 불가"),
    "ingredient_servings_stated": ("info", "재료 원문에 'N인분' 표기([2인분]·2인분 기준) — 재료 분량의 기준"),
    # 조리 단계
    "steps_none": ("error", "조리 단계 문장이 하나도 없음"),
    "step_first_missing": ("error", "1단계(준비 과정) 누락"),
    "step_gap": ("warning", "마지막 단계 이전 번호가 비어 있음(중간 누락)"),
    "step_number_mismatch": ("warning", "원본 칸 번호(MANUALnn)와 문장 앞 번호가 다름"),
    "step_number_duplicate": ("warning", "문장 앞 번호가 중복됨"),
    "step_image_without_text": ("warning", "단계 이미지만 있고 문장이 없음"),
    "step_unnumbered": ("info", "문장 앞 번호 없음(칸 번호로 대체)"),
    "step_trailing_marker": ("info", "문장 끝 이미지 표식 문자(a/b/c 등)"),
    "step_text_without_image": ("info", "단계 문장은 있으나 이미지 없음"),
    # 재료
    "ingredients_none": ("error", "재료 원문(RCP_PARTS_DTLS) 없음"),
    "ingredients_unparsed": ("error", "재료 항목을 하나도 분리하지 못함"),
    "ingredients_other_dish": ("error", "재료 목록이 조리 단계와 다른 요리의 것(공식 상세도 같음, `recipe_ingredient_mismatch.json`) — 재료·영양 계산 불가"),
    "ingredient_unclosed_paren": ("warning", "괄호가 닫히지 않음"),
    "ingredient_unmatched_close_paren": ("warning", "여는 괄호 없이 닫는 괄호가 있음"),
    "ingredient_amount_missing": ("warning", "분량 표기 없음"),
    "ingredient_unit_missing": ("warning", "숫자 분량에 단위가 없음"),
    "ingredient_qualitative_amount": ("info", "정성 분량(약간·적당량 등)"),
    "ingredient_no_space_after_comma": ("info", "쉼표 뒤 공백 없음"),
    "ingredient_trailing_period": ("info", "재료 원문 끝 마침표"),
    "ingredient_section_mid_line": ("info", "쉼표·줄바꿈 없이 줄 중간에서 구획 시작(`… 9g [소스소개] 소스:…`) — 그 자리에서 나눔"),
    "ingredient_comma_missing": ("info", "재료 사이 쉼표 빠짐(`떡볶이떡 40g 고추장 8g`·`새우(4마리) 고추기름(1Ts)`) 또는 '+'로 이음(`요거트(2Ts) + 꿀(1Ts)`) — 분량 뒤에서 나눔"),
    "ingredient_section_amount": ("info", "구획 머리말에 분량(`- 육수(100g) : 조개(30g)`) — 구획으로 보고 분량은 머리말에 남김"),
    "ingredient_item_in_amount": ("warning", "분량 글자 안에 다른 재료가 붙어 있음(`마늘(20g)m 적양배추(20g)`) — 붙은 재료가 계산에서 빠짐, 원문 확인 필요"),
    "ingredient_mixed_format": ("info", "한 레시피 안에 분량 표기 형식이 섞여 있음"),
}


@dataclass
class Issue:
    code: str
    detail: dict = field(default_factory=dict)

    @property
    def severity(self) -> Severity:
        return ISSUE_RULES[self.code][0]

    @property
    def label(self) -> str:
        return ISSUE_RULES[self.code][1]

    def to_dict(self) -> dict:
        return {"code": self.code, "severity": self.severity, "label": self.label, **asdict(self)}
