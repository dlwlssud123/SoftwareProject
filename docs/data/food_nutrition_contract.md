# 식품 영양 데이터 필드 정의서 (데이터 → 서버·앱 인계)

| 항목 | 내용 |
|---|---|
| 작성 | 최재영 (데이터) |
| 대상 | 저장 구조·사진 분석·영양 계산 API(이진녕), 영양 표시 화면(김찬형), 품질 평가(김민찬) |
| 원천 | 식품의약품안전처_식품영양성분DB정보 Open API **03 판본** (`FoodNtrCpntDbInfo03`), `DB_CLASS_NM=품목대표` |
| 생성 명령 | `uv run python -m agetech_data.nutrition.client` → `uv run python -m agetech_data.nutrition.build` → `uv run python -m agetech_data.nutrition.sample`(사진·영양 API 표본, 7절) |
| 상태 | 초안. DB 스키마는 저장 구조 작업에서 확정하며, 이 문서는 필드 의미·단위·결측 규칙을 정한다 |

## 1. 꼭 지킬 규칙

1. **식별자는 `food_code`(원본 `FOOD_CD`)다.** 식품명은 중복된다. 같은 음식명이 식품코드 계열별로 여러 행 있고, 100g 기준 행과 100mL 기준 행이 섞여 있다(예: `기장밥` 5행).
2. **함량은 기준량(`basis_amount` `basis_unit`)당 값이다.** 기준량은 `100g` 또는 `100mL`다. 품목대표 8,807건 중 음식 3,142건이 100mL 기준이다. g 분량으로 계산하려면 단위를 반드시 확인한다.
3. **결측은 `null`이고 0이 아니다.** 합계를 낼 때 결측 성분은 "자료 없음"으로 표시하고 0으로 채우지 않는다.
4. **g ↔ mL는 식품 데이터에서 환산하지 않는다.** 식품 DB에는 밀도가 없다. 레시피 계산에서 부피로 적은 재료(큰술·작은술·컵·mL)는 매핑한 식품의 부피당 무게표(`unit_weights.json` `food_densities`, 3.3절)로 g을 구하고, 표에 없는 물 같은 액체(물·국물·탄산수)와 100 mL 기준 식품만 1mL≈1g으로 근사한다(`approx_ml`). mL 기준 식품에 g 분량을 쓴 경우는 `basis_ml_approx=true`로 표시한다.
5. **원문은 보존하고, 근거가 있는 원천 오류만 보정표로 고친다.** 수집 원본 파일은 바꾸지 않는다. 정제 단계에서 `src/data/agetech_data/resources/food_corrections.json`을 적용하고, 고친 레코드에는 원래 값(`corrections`)과 `corrected` 표시를 남긴다(2.1절). 근거가 없는 의심값은 고치지 않고 `quality_flags`로만 표시한다.
6. **AMT_NUM 번호는 판본마다 바뀐다.** 03 판본 기준은 `src/data/agetech_data/resources/foodntr_v03_fields.json`(공식 명세 추출본)이다. 예: 23=콜레스테롤, 24=포화지방산.

## 2. 정제 식품 — `data/processed/foods_v03.json`

최상위: `schema_version`, `input`(원본 경로·sha256·수집 메타), `nutrients`(성분 키 → 원본 필드·공식 항목명), `foods[]`

| 필드 | 형식 | 원본 | 설명 |
|---|---|---|---|
| `food_code` | 문자열 | `FOOD_CD` | 식별자 (예: `R106-191040001-0000`) |
| `name` | 문자열 | `FOOD_NM_KR` | 식품명. 원재료성은 `상위, 세부, 상태` 계층 (예: `파, 대파, 생것`), 음식은 `대표_세부` (예: `국밥_돼지머리`) |
| `db_group` | 문자열 | `DB_GRP_NM` | `음식` / `원재료성` / `가공식품` |
| `db_class` | 문자열 | `DB_CLASS_NM` | `품목대표` (현재 수집 범위) |
| `category1` | 문자열·null | `FOOD_CAT1_NM` | 식품대분류명 |
| `ref_name` | 문자열·null | `FOOD_REF_NM` | 대표식품명 |
| `basis_text` | 문자열·null | `SERVING_SIZE` | 영양성분함량기준량 원문 |
| `basis_amount`, `basis_unit` | 수·null, `g`/`mL`/null | 〃 | 파싱 결과. 형식이 다르면 null + `invalid_basis` |
| `food_weight_text` / `_amount` / `_unit` | | `Z10500` | 식품중량 원문·파싱 (예: `900.000g`). 의미는 명세의 "식품중량" 그대로이며 1회 섭취량으로 단정하지 않는다 |
| `serving_ref_text` | 문자열·null | `NUTRI_AMOUNT_SERVING` | 1회 섭취참고량 원문 (가공식품 950건에만 있음, 음식은 모두 비어 있음) |
| `dish_serving_text` | 문자열·null | `DISH_ONE_SERVING` | 1회분량 참고량 원문 (10/31 수집본은 모두 비어 있음). 인분 환산 근거로 쓴다(7절) |
| `source_name`, `create_method` | 문자열·null | `SUB_REF_NAME`, `CRT_MTH_NM` | 출처명, 데이터생성방법(분석/산출/수집) |
| `research_date`, `update_date` | 문자열·null | `RESEARCH_YMD`, `UPDATE_DATE` | 데이터생성일자, 수정일자 (갱신 감지에 사용) |
| `nutrients` | 객체 | `AMT_NUM*` | 아래 성분 키 → 기준량당 값 또는 null |
| `raw_sha256` | 문자열 | 원본 행 | `NUM`까지 포함한 전체 원본 행 해시 (원문 추적) |
| `source_sha256` | 문자열 | 원본 행 | 응답 번호 `NUM`만 제외한 내용 해시. 나머지 모든 필드는 포함 (보정 검증용) |
| `corrections` | 객체 배열 | | 보정 기록 `{field, from, to, reason, evidence, by, at, source_sha256?}`. 보정이 없으면 `[]`. `from`이 원래(원천) 값이다 (2.1절) |
| `quality_flags` | 문자열 배열 | | 아래 품질 표시 |

**성분 키** (단위는 키 이름 끝): `energy_kcal`, `water_g`, `protein_g`, `fat_g`, `ash_g`, `carbohydrate_g`, `sugars_g`, `fiber_g`, `calcium_mg`, `iron_mg`, `phosphorus_mg`, `potassium_mg`, `sodium_mg`, `vitamin_a_ug_rae`, `vitamin_b1_mg`, `vitamin_b2_mg`, `niacin_mg`, `vitamin_c_mg`, `vitamin_d_ug`, `cholesterol_mg`, `sat_fat_g`, `trans_fat_g`, `salt_equiv_g`, `refuse_pct`

**품질 표시** (`quality_flags`): `invalid_basis`, `suspicious_name`(예: `test` 행), `unparsed_value`, `missing_energy`, `missing_sodium`, `proximate_exceeds_basis`, `sat_fat_exceeds_fat`, `sugars_exceeds_carbohydrate`, `energy_macro_mismatch`(참고), `same_name_multiple_rows`, `corrected`(보정표로 고침), `correction_stale`(보정표 항목이 지금 원천과 맞지 않아 적용 안 함 — 다시 확인). 앱 노출에서 `invalid_basis`·`suspicious_name` 행은 제외를 권장한다.

### 2.1 원천 오류 보정 — `src/data/agetech_data/resources/food_corrections.json`

| 항목 | 내용 |
|---|---|
| 형식 | `corrections[]` = `{food_code, food_name, field, from, to, reason, evidence, raw_sha256, by, at, source_sha256?}`. `field`는 `basis_text`(기준량 — `basis_amount`·`basis_unit`도 다시 읽음) 또는 `nutrients.<성분 키>` |
| 적용 조건 | `source_sha256`가 있으면 내용 해시와 원래 값(`from`)이 **둘 다** 일치해야 한다. 구형 항목은 기존 `raw_sha256`와 `from`으로 검증한다. 원본 해시는 계속 보존한다 |
| 원천이 바뀌면 | 응답 번호 `NUM`만 달라진 경우는 같은 내용으로 본다. 영양값·식품명·기준량 등 다른 필드나 응답 스키마가 달라지면 적용하지 않고 `correction_stale`을 붙인다. 보고서 6절에 "다시 확인 필요"로 나온다 |
| 품질 표시 | 보정한 값으로 다시 계산한다(예: 기준량을 고치면 `invalid_basis`·`proximate_exceeds_basis` 다시 판정) |
| 넣는 기준 | 데이터 자체로 오류가 확실하거나(물리적으로 불가능한 값, 같은 값의 다른 공식 행) 외부 공식 근거가 있을 때만 넣는다. `evidence`에 근거를 적는다 |

**현재 보정 (10/31 수집본)**: 분말 9건(커피믹스·커피가루 2종·디카페인커피·녹차라떼·쌍화차·율무차·인삼차·홍차복숭아분말)의 기준량 `100mL` → `100g`. 기준량이 100mL인데 수분 1~4g·열량 350~470kcal로 액체에서는 나올 수 없는 값이고, 고친 뒤 수분·단백질·지방·회분·탄수화물의 합이 9건 모두 100.0g으로 맞는다. 커피믹스는 같은 값의 원재료성 행(100g 기준)도 있다.

**11/09 해시 재검증**: 로컬 11/05 수집본에서 9건 모두 `NUM`만 기존 보정 원본보다 1 작았다. `NUM`만 +1한 행의 전체 해시가 기존 `raw_sha256`와 모두 정확히 일치하여 다른 필드가 그대로임을 확인했다. 기존 원본 해시는 유지하고 `NUM`만 제외한 `source_sha256`를 추가했다. 재검증 기준·시각은 보정표의 `hash_validation`에 기록했다.

DB 적재는 정제 레코드까지 판본 지문에 포함한다. 원본이 같고 보정표만 바뀌어도 새 식품 판본이 생성되며, 원본·보정 내역을 함께 보관한다. 보정하지 않은 성분은 원본의 소수 정밀도를 유지하고, 보정한 성분만 해당 `to` 값을 저장한다. 이 변경은 스키마 마이그레이션이 필요 없으며 기존 DB 갱신은 명시적인 적재 명령으로 실행한다.

**빈 값 채우기 (`kind = "fill_missing"`, 11/17)**: 오류 보정이 아니라 원천에 **측정값이 없는**(`from = null`) 성분을 근거를 대고 채우는 **추정**이다. 품질 표시는 `corrected`가 아니라 **`filled`**, 레시피에서는 그 식품을 쓴 재료가 `coverage.filled_items`에 남아 화면이 '추정 포함'을 알린다(3절). 원천이 나중에 값을 내면 `from`이 맞지 않아 적용하지 않는다(`correction_stale` — 원천 값이 우선). 근거는 아래 순서로 찾고, 종류를 `reason` 앞에 `[같은 식품]`/`[가까운 식품]`으로 적는다.
1. **[같은 식품]** 같은 DB(품목대표)의 같은 식품 다른 행 — 100 g당 값을 고형분(100 − 수분)으로 맞추고 여러 행이면 중앙값(다른 표본, 생것을 말린것의 수분으로 환산 — 말리면 물만 빠짐, 구운것을 생것으로). 없으면 같은 식품의 미국 농무부(USDA FoodData Central SR Legacy) 값(같은 고형분 환산), 가공품은 같은 DB 상용제품 영양표시(#45 제품 규격 표기와 같은 방식)의 중앙값.
2. **[가까운 식품]** 1이 없을 때만 — 같은 DB의 같은 과·같은 종류·같은 가공 방식 식품(고형분 환산).
- 11/17 나트륨 25종(레시피에 쓰는 식품 중 나트륨이 빈 것 전부): [같은 식품] 대구 생것 106(표본 5행) · 소라 283 · 꼬막 169 · 다슬기 224 · 눈볼대 43 · 매생이 말린것 677 · 참취 말린것 27 · 키조개 패주 351(키조개 전체) · 참돔 생것 31(구운것) · 톳 생것 461('톳/말린것') · 과메기 177(꽁치 생것) · 멸치젓 6,067 · 전복 생것 270 · 아귀 17 · 한천 89(USDA, 고형분 환산) · 조미 명태포 940(상용제품 14개) · 클로렐라 50(상용제품) / [가까운 식품] 왕우렁 71(논우렁이) · 곰피 2,753(대황) · 보리된장 5,608(재래 된장) · 밴댕이 삶아서 말린것 2,649(멸치) · 보리새우 103(대하) · 전복 내장 350(전복, USDA 고형분 환산) · 미더덕 1,186(멍게) · 뱅어 131(뱅어포) mg/100 g.
- 그 결과 전체 1,156건 중 앱 영양 화면의 다섯 성분(열량·탄수화물·단백질·지방·나트륨)이 빈 재료가 든 레시피는 0건(시험), 채운 값을 쓴 레시피 63건(나트륨만 바뀜, 다른 성분 그대로). 나트륨이 바뀐 예: 240 간장아귀찜 202 → 229 mg(아귀는 원래 싱거움), 410 전복내장밥 150 → 451 mg, 431 미역전복죽 233 → 534 mg, 161 유자 대구조림 9 → 136 mg, 266 대구지리탕 119 → 278 mg, 762 키조개샤브샤브 315 → 525 mg. USDA 사이트는 이 PC에서 열리지 않아 같은 값을 싣는 자료 2곳 이상으로 대조했다(`evidence`에 자료 이름).

**고치지 않고 표시만 하는 것** (원인을 확인했지만 일괄 보정 근거가 없음):
- `sat_fat_exceeds_fat` 144건: 142건이 제품 표시에서 옮긴 수집값(대부분 빵·과자)이고 포화지방/지방 배율이 제각각(1.2배 이하 9건, 1.2~10배 111건, 10배 초과 20건, 지방 0 4건)이라 단위 실수 하나로 설명되지 않는다. 화면에서 이 행의 포화지방은 "자료 확인 필요"로 보여 주기를 권장한다.
- `sugars_exceeds_carbohydrate` 22건: 대부분 측정 오차 수준(예: 탄수화물 3.37g, 당류 3.42g)이다.
- `proximate_exceeds_basis` 42건: 수집 빵류가 대부분이며 108~154%로 제각각이다.
- 레시피 계산에 쓰는 식품 중 위에 걸리는 것은 가공식품 `통조림햄` 1건이었고, 매핑을 원재료성 분석 행으로 바꿨다(PR #16).
- 값 자체가 의심되는 것은 외부 공식 근거(제품 영양표시, 같은 DB의 상용제품 값 등)와 맞춰 보고, 근거가 있을 때만 보정한다.
  - **확인했지만 정상인 것 — 가공식품 `간장/저염`**(P112-005000400-F002-001, 나트륨 4,530mg/100mL): 같은 DB 상용제품을 식품명으로 조회(2026-11-09)한 결과 저염간장 5개 중앙값 4,520mg/100mL, 일반 진간장·양조간장 221개 중앙값 6,000mg/100mL로, 저염 제품과 같고 일반 간장보다 약 25% 낮다. 처음에 의심한 이유(일반 간장보다 5%만 낮아 보임)는 100g 기준(원재료성 `간장, 개량, 양조` 4,783mg/100g)과 100mL 기준을 단위를 맞추지 않고 비교한 착오였다. **비교할 때는 기준량 단위를 먼저 맞춘다.**

## 3. 레시피 재료 영양 — `data/processed/recipe_ingredient_nutrition.json`

최상위: `schema_version`, `input`(영양 원본·레시피 원본 경로와 sha256), `summary`, `recipes[]`

`recipes[]`: `source_id`(RCP_SEQ), `name`, `quality_status`(레시피 품질 검증의 ok/flagged/hold), `raw_sha256`, `ingredients[]`, `computed`(계산 합계), `computed_missing`(성분별 결측 재료 수), `density`(분량과 상관없는 비교 값, 3.2), `coverage`, `source_values`(원문 `INFO_*` 문자열 그대로)

`ingredients[]`:

| 필드 | 설명 |
|---|---|
| `order_no`, `line_no`, `section`, `raw_item`, `name`, `amount_text` | 레시피 원문 보존 필드 (레시피 품질 검증과 같은 값) |
| `grams.grams` | g 환산값 또는 null |
| `grams.status` | `direct`(원문 g) / `direct_paren`(원문 괄호 g) / `approx_ml`(mL 또는 계량 단위 큰술 15·작은술 5·`Ts`·`ts`·컵 200 mL → 1mL≈1g — 부피당 무게표에 없는 물·국물·탄산수와 100 mL 기준 식품만) / `unit_weight`(출처 있는 개당 중량, 예: 달걀 1개 60 g, 또는 부피 × 매핑 식품의 부피당 무게, 예: 올리브유 1큰술 12.7 g — 3.3) / `estimated`(출처 있는 무게가 없어 추정한 g — 근거는 `basis`, 아래 3.1) / `count_unit` / `qualitative` / `missing` / `unparsed` |
| `grams.basis` | 환산 근거 문장 |
| `match.status` | `reviewed` / `curated` / `exact` / `water` / `excluded` / `candidate` / `unmapped`. `excluded` = 먹지 않거나(건져 내는 월계수잎·국물 우리는 약재) 같은 레시피에서 이미 계산된 재료 — 매핑표 `exclude`로 정하고, 물처럼 0으로 취급 |
| `match.food_code`, `match.food_name` | 매핑된 식품 (`candidate`·`unmapped`이면 null) |
| `match.rule`, `match.rationale` | 매핑 규칙(`raw`, `variety`, `manual` 등)과 근거. 손질 표기만 다른 이름은 앞에 `손질+`(예: `양파채썬것` → `손질+raw`), 기본 재료의 매핑표 결정을 따른 `다진 ○○`은 `다진+manual`(확인자·확인일도 그 항목 것) — `recipe_food_map_db.md` 4.5 |
| `match.candidates[]` | `candidate`일 때 상위 후보 `{food_code, name, db_group, score}` |
| `contribution` | 성분별 기여량 = g ÷ 기준량 × 기준량당 함량. 매핑 상태가 `reviewed`/`curated`/`exact`이고 g 환산된 경우만 값, 아니면 null |
| `basis_ml_approx` | mL 기준 식품을 g 분량으로 계산했으면 true |

`coverage`: `items`, `items_used`, `grams_converted`(물·`excluded` 제외), `grams_used`, `grams_used_pct`, `complete`(물·`excluded`를 뺀 모든 재료가 계산에 들어갔는지), `complete_except_qualitative`(분량이 '약간·적당량'인 재료만 빼면 모두 계산됐는지), `qualitative_items`(그 재료 `[{name, amount_text, food_code}]` — `food_code`는 매핑이 됐을 때만), `missing_items`(정성 분량 말고 계산에서 빠진 재료 `[{name, amount_text, reason, note}]` — `reason`: `no_food` 매핑표에서 '매핑하지 않음'(DB에 없음·먹는 양 모름 등, `note` = 근거) / `food_undecided` 식품을 아직 못 정함 / `grams_unknown` 식품은 정했지만 g을 모름(`note` = 환산 근거)), `excluded_items`(0으로 친 재료 `[{name, amount_text, note}]`, 완전 판정에 영향 없음), `estimated_items`(g을 추정해 계산에 넣은 재료 `[{name, amount_text, grams, basis}]`), `filled_items`(원천에 없던 성분을 채운 식품을 쓴 재료 `[{name, food_name, nutrients}]`, 2.1 빈 값 채우기). 빠진 재료 = `qualitative_items` + `missing_items`

**화면 표시 권장**: `complete=false`인 레시피의 `computed`는 "일부 재료 기준"이라고 표시한다. 레시피 원문 `INFO_*`와 섞어 쓰지 않는다. `complete=false`라도 `complete_except_qualitative=true`면 "소금(적당량)·후추(약간)는 계산에 넣지 않았어요"처럼 `qualitative_items`의 이름을 함께 보여 준다. 그 밖에 빠진 재료는 `missing_items`로 "○○은 양을 몰라 계산에 넣지 않았어요"처럼 이름과 이유를 보여 줄 수 있다. `estimated_items`가 있으면 "일부 재료(레몬 1/4개 ≈ 14.5 g …)는 양을 추정했어요"처럼 **추정 포함**을 표시한다 — 추정 값은 원문 분량이 아니다. `filled_items`에 그 성분이 있으면 같은 식으로 "전복의 나트륨은 다른 자료로 채운 값이에요"처럼 그 성분에 **추정 포함**을 표시한다. 추정표에도 없어 남은 '약간·적당량'은 g을 지어 넣지 않고 `qualitative_items`로 남으며, 소금·간장류가 빠지면 나트륨이 실제보다 낮게 잡히므로 `food_code`의 식품 나트륨이 높으면 "나트륨은 더 높을 수 있어요"를 붙인다.

### 3.1 g 추정 (`grams.status = estimated`, 계산기 `recipe-food-map-v5`)

출처 있는 환산(원문 g·괄호 g·계량 단위·`unit_weights.json`)이 없을 때만 쓴다. 근거는 `grams.basis`에 문장으로 남는다.

| 경우 | 추정 방법 | 근거 자료 |
|---|---|---|
| 개수 단위(레몬 1개·새우 1마리·나물 1줌 …) | 1단위 무게 × 개수. 재료명이 달라도 같은 식품으로 매핑되면 같은 무게('생표고버섯 5개' → '표고버섯' 1개) | `resources/estimated_amounts.json` `count_units` — USDA FoodData Central 분량, 한국보건산업진흥원 눈대중량 DB, 레시피 원문에 개수(줌·장·cm 포함)와 g이 함께 적힌 줄의 중앙값(`recipe_pairs`), 제품 규격 표기(`product_label`, URL·확인일), 논문 측정값(`literature`). 11/17부터 출처를 찾지 못한 어림값(`estimate`)은 정향 1개·타임 1줄기·건두부 1장 3개뿐(근거 문장에 찾아본 자료) |
| '약간·조금·한꼬집' / '적당량·기호에 따라' / 분량 표기 없음 | 같은 재료(없으면 같은 식품, 그것도 모자라면 같은 식품군)를 g으로 적은 레시피 줄 분포의 25% 지점(중앙값 절반과 비교해 작은 값) / 중앙값 / 중앙값 | 같은 레시피 DB(COOKRCP01) — `qualitative`·`qualitative_by_food`, `python -m agetech_data.nutrition.estimates --write`로 다시 만듦 |
| 튀김기름 | 먹는 양 = 같은 레시피의 다른 재료(물·먹지 않는 재료·기름 빼고) 무게 × 0.09, 원문 기름 양을 넘지 않음. 레시피당 한 번 — 튀김기름이 여럿이면 원문 양 비율로 나눔. 대상: 매핑표 `frying_oil`, 유지류 100 g 이상이면서 조리방법 '튀기기'거나 다른 재료 무게의 18%를 넘는 기름, 조리방법 '튀기기'의 식용유류(콩기름·포도씨유 등, 양 상관없이 — 참기름·들기름·올리브유는 빼고) | 식품영양성분DB 원재료성 '생것'↔'튀긴것' 10쌍의 100 g당 지방 증가 중앙값 8.95 g |
| 단위 없는 숫자('소금 0.2', '돼지등갈비 200(갈비살 70)') | 숫자만 적은 줄이 3개 이상이거나 나머지 줄 절반 이상이 g이면 g으로 봄(괄호 '○○살 N'은 먹는 살 N g). 나머지가 g인 레시피의 '달걀 2'처럼 개당 무게가 있는 재료의 정수는 개수 — 단, 개수로 보면 다른 재료 g 합의 3배를 넘으면('양파 15' → 15개 2.7 kg, 907) g이 빠진 것으로 보고 g | 같은 레시피 원문 |
| 괄호의 먹는 살 무게('꽃게 70g(꽃게살 30g)', '토막 낸 닭 170g(닭고기살 무게 90g)') | 괄호의 살 무게(`direct_paren`, 추정 아님) | 같은 레시피 원문 |
| 쉼표·줄바꿈으로 갈라진 분량('포도씨유, 12g', '강력분60g') | 떨어진 g을 앞 재료의 양으로, 떨어진 항목은 `excluded`(`counted_elsewhere`). 앞 재료에 이미 양이 있으면('케찹 5g,10g') 어느 재료인지 몰라 0(`split_amount:stray`) | 같은 레시피 원문 |
| 갈라진 꾸밈말('미니
양배추(5개)', '미니,버거빵 12g') | 뒤 재료를 '미니 양배추'로 찾고(원문 조각은 그대로) 앞말은 `excluded`(`fragment:counted_elsewhere`) | 같은 레시피 원문 |
| 레시피에서 끓이는 육수('다시마국물(건다시마 2, 물 450)') | 육수 양 = 괄호의 물 양 | 같은 레시피 원문 |

g 대신 0으로 치는 구획 규칙(`excluded`): 구획 이름에 '선택'이 있고 양이 없는 재료(`section:optional` — '[장식재료선택] 멜론, 자두'), 육수 구획에 양 없이 적은 건더기(`section:broth_solid` — '멸치육수 : …, 표고버섯 기둥').

매핑표 `food_factor`(재료 1 g = 매핑 식품 몇 g)는 대응 식품이 수분만 다를 때 쓴다: '말린 토마토' → '토마토, 생것' × 14.7(수분 94.2%→14.6%), '시금치가루' → 생시금치 × 9.1, '녹말물' → 감자 전분 × 0.5. 계산식과 근거는 그 항목의 `rationale`에 있다.

**DB 적재**: 같은 계산을 DB 활성 판본(레시피 재료 × 식품)으로 돌려 `recipe_ingredient_foods`(재료 하나)·`recipe_computed_nutrition`(레시피 판본 하나)에 넣는다 — `python -m app.jobs.map_recipe_foods`, 칸 대응·규칙은 [`recipe_food_map_db.md`](recipe_food_map_db.md).


### 3.2 분량과 상관없는 비교 값 (`density`, 계산기 `recipe-food-map-v6`)

`computed`는 **재료 목록 전체의 합**이다. 그런데 재료 목록이 몇 인분인지는 원천에 거의 없다 — 1,156건 중 'N인분'을 적은 것은 62건이고, 우리 계산 열량 ÷ 원천 1인분 열량으로 보면 1인분 근처는 45%뿐이고 2인분·5인분이 넘는 목록(빵 한 판, 양갱 한 틀)도 많다. 원천 `INFO_*`는 1인분이라 적혀 있어도 그 1인분이 몇 g인지 대부분 없다(`INFO_WGT` 285건). 그래서 **레시피끼리 '나트륨이 낮은 편'을 비교할 때 합계나 원천 표기값을 쓰면 분량 차이가 그대로 섞인다**(원천 표기와 우리 계산의 '중앙값보다 낮음' 판정이 나트륨 32%·탄수화물 25%에서 갈림, 11/17). 1인분 무게를 지어내지 않고(1절 규칙), 분량에 따라 변하지 않는 값을 같이 낸다.

| 키 | 뜻 | 계산 |
|---|---|---|
| `sodium_mg_per_1000kcal` | 나트륨 밀도 — 1,000 kcal를 먹을 때 따라오는 나트륨 | `sodium_mg` × 1000 ÷ `energy_kcal` |
| `carbohydrate_energy_pct` | 탄수화물 에너지 비율 (%) | `carbohydrate_g` × 4 ÷ `energy_kcal` × 100 |
| `protein_energy_pct` | 단백질 에너지 비율 (%) | `protein_g` × 4 ÷ `energy_kcal` × 100 |
| `fat_energy_pct` | 지방 에너지 비율 (%) | `fat_g` × 9 ÷ `energy_kcal` × 100 |

- 소수 첫째 자리. 열량은 DB 값(`energy_kcal`), 다량 영양소는 4·4·9 kcal/g라 세 비율의 합이 100%와 조금 다를 수 있다(전체 중간 50%가 98~104%, 알코올이 든 와인배숙 54%·열량이 아주 적은 국 149% 같은 끝값 있음).
- **비우는 경우(null)**: `coverage.complete`가 아니거나, 열량이 없거나 0이거나, 그 성분 값이 DB에 없는 재료가 있을 때(`computed_missing`에 그 성분 — 합계가 부분값). 부분값으로 순위를 매기지 않으려는 것이다. 11/17 파일 기준 1,156건 중 완전 계산 1,152건 모두 네 값이 다 있다(나트륨이 빈 식품 25종을 채운 뒤 — 2.1 빈 값 채우기, 채운 값이 들어간 레시피는 `coverage.filled_items`로 '추정 포함').
- 열량 기준이라 국처럼 물이 많은 음식도 묽어지지 않는다(100 g당이면 국은 오히려 싱겁게 나옴). 분류별 나트륨 밀도 중앙값: 국·찌개 약 3,000 · 반찬 약 1,150 · 밥·일품 약 990 · 후식 약 280 mg/1,000 kcal. 열량이 아주 적은 음식(나물·김치·국 — 60 kcal 미만 71건)은 값이 크게 나온다(최대 약 75,000). 실제로 열량에 비해 나트륨이 많은 음식이라 순위로는 맞다.
- **기준값은 데이터가 정하지 않는다.** 몇 이하를 '낮다'로 볼지는 쓰는 쪽(추천·화면)이 최신 한국인 영양소 섭취기준으로 정한다. 예: 탄수화물 에너지적정비율 55~65%(2020 기준), 나트륨은 하루 목표량 ÷ 하루 에너지 필요량으로 1,000 kcal당 값을 만들어 비교.
- **식단 추천에서 쓰는 곳(2026-11-18 `meal-rules-5`부터)**: 고혈압은 `sodium_mg_per_1000kcal`, 당뇨는 `carbohydrate_energy_pct`가 게시 레시피 전체 중앙값보다 낮은 메뉴에 가산하고 '적은 편'·'낮은 편' 이유를 붙인다(값이 null인 레시피는 비교에서 뺌). `meal-rules-7`~`9`(12/05)는 끼니 적합성으로 먼저 거른 후보의 중앙값과 비교해, 후식만 후보인 간식에서 탄수화물 열량 비율 59.8%(게시 레시피 전체 중앙 45.3%)인 후식에도 '낮은 편'이 붙었다 → `meal-rules-10`에서 전체 기준으로 되돌림. 그전(`meal-rules-4`)에는 원천 1인분 표기값(`INFO_NA`·`INFO_CAR`)을 비교했다.
- 레시피 하나의 영양을 보여 줄 때는 여전히 `computed`(재료 목록 전체 합)와 `complete`를 쓴다. `density`는 **비교·정렬용**이다.

### 3.3 부피로 적은 재료의 무게 (`unit_weight`, 계산기 `recipe-food-map-v8`)

큰술·작은술·컵·mL로 적은 재료는 계량 단위로 mL를 구한 뒤(큰술 15·작은술 5·컵 200 mL), **매핑한 식품의 부피 1 mL 무게**를 곱한다 — `unit_weights.json`의 `food_densities`(식품코드별 93개, 11/17). 큰술·작은술은 실제로 떠서 잰 숟가락 값(`spoon_g_per_ml`), 컵·mL는 컵 값(`cup_g_per_ml`)을 쓴다. 가루는 숟가락에 공기가 많아 같은 식품도 두 값이 다르다. 근거 순서는 2.1과 같다:

1. **[같은 식품]** 한국보건산업진흥원 2007 「눈대중량 DB」 별첨 1의 1큰술·1작은술·1/4컵 가식부 중량(국내 제품을 계량스푼·컵으로 떠서 잰 값) — 기름·간장·고추장·된장·쌈장·설탕·꿀·식초·맛술·마요네즈·고춧가루·다진 마늘·후추·들깨·참깨·잣·전분·부침가루·새우젓 등. 없으면 미국 농무부 FoodData Central SR Legacy의 가정용 계량 무게(1 cup 236.6 mL·1 tbsp 14.79 mL) — 우유·생크림·치즈·견과·향신료 가루·채소 다진 것 등.
2. **[가까운 식품]** 1이 없을 때만 — 같은 종류의 값(아보카도유 → 올리브유, 튀김가루 → 부침가루, 유자청·매실청 → 시럽, 다시마가루·버섯가루 → 카레가루처럼 말린 가루).

행마다 `evidence`에 [같은 식품]/[가까운 식품], 자료의 식품 코드·원문 값·쪽(또는 FDC 번호)을 적는다. 예: 올리브유 1큰술 12.7 g(0.847 g/mL), 고춧가루 1큰술 6.5 g, 꿀 1큰술 22.8 g, 우유 1컵 206 g, 슈레드 모차렐라 1컵 95 g, 건새우 1컵 29 g. 표에 없는 물·국물·탄산수와 영양 기준이 100 mL인 식품(요구르트·저염간장 등)은 부피 그대로(`approx_ml`)이고, 매핑표 `food_factor`가 이미 부피당 양을 정하는 재료(골뱅이 국물 → 소금 농도)도 그대로 둔다. 전체 1,156건에서 부피 재료 285줄(72건)이 바뀌었고 1mL≈1g으로 남은 줄은 84줄(물 60·먹지 않는 재료 8·100 mL 기준 식품 9·탄산수·다시마 육수·녹차 5·`food_factor`로 양을 정하는 골뱅이 국물·바질페스토 2)이다.

### 3.4 앱 API 응답 블록 (`computed_nutrition`, 2026-11-17)

레시피 응답의 `nutrition`(레시피 정의서 2.3)은 **원천이 적은 1인분 값**(기준량 근거 없음, `per_serving_unverified`)이다. 이 블록은 **재료 목록 전체를 식품 DB로 계산한 값**(`whole_recipe`)이라 둘을 섞지 않고 따로 싣는다. 예를 들어 3282 어린잎채소 건두부말이는 원문 1인분이 233.8 kcal인데, 재료로 계산하면 2인분 합계가 1,244 kcal(1인분 622 kcal)이다.

- **읽는 곳**: DB 뷰 `recipe_nutrition_active`(Alembic `20261117_02`). 게시 중인 레시피(보류 제외)마다 **지금 판본의 계산 영양 한 줄**이다. `recipe_computed_nutrition`에는 옛 판본 행도 남아 있으므로(식단표가 가리킬 수 있음), 지금 화면에 보여 줄 값은 이 뷰에서 읽는다. 앱 다섯 성분은 숫자 칸으로 따로 있어 거르기·정렬에 쓸 수 있다(`energy_kcal`·`carbohydrate_g`·`protein_g`·`fat_g`·`sodium_mg`, 비교 값 칸 4개도 함께).
- **바꾸는 함수**: `agetech_data.nutrition.api.computed_nutrition_block(row, servings)`. `row`는 뷰 한 행이고, 파일(`recipe_ingredient_nutrition.json`)의 레시피 레코드도 받는다. `servings`는 레시피 응답의 `nutrition.ingredient_servings`(재료 원문 'N인분', 전체 62건)를 넘긴다.
- 뷰에 행이 없는 레시피(아직 매핑 전)는 블록을 `null`로 둔다.

| 키 | 타입 | 설명 |
|---|---|---|
| `basis` | `"whole_recipe"` | 재료 목록 전체 합계. 1인분이 아님 |
| `servings` | 숫자 \| null | 재료 원문 'N인분'. 없으면 null — 몇 인분인지 모름 |
| `total` | 객체 | 성분 11개 합계(소수 첫째 자리): `energy_kcal`·`carbohydrate_g`·`protein_g`·`fat_g`·`sodium_mg`(앱 다섯 성분, 빈 값 없음 — 2.1) + `sugars_g`·`fiber_g`·`sat_fat_g`·`cholesterol_mg`·`potassium_mg`·`calcium_mg` |
| `per_serving` | 객체 \| null | `servings`가 있을 때만 `total` ÷ `servings`. **없으면 null — 1인분을 지어내지 않는다** |
| `partial_nutrients` | 문자열 배열 | 값이 없는 재료가 있어 일부 재료 합계인 성분(예: `sugars_g` — 당류는 원재료 DB에 빈 값이 많음). 이 성분은 비교·판정에 쓰지 않는다 |
| `complete` | 불리언 | 먹는 재료가 모두 계산에 들어갔는지(3절 `coverage.complete`) |
| `density` | 객체 | 분량과 상관없는 비교 값 4개(3.2). 레시피끼리 비교·추천의 '낮은 편' 판정은 이 값으로 한다 |
| `notices` | 배열 | 화면 안내 `{code, label, items}` — 해당하는 것만 들어감(아래) |
| `version` | 문자열 \| null | 계산기 판본(`recipe-food-map-v8`) |

| `code` | `label`(화면에 그대로 써도 됨) | `items` 원소 |
|---|---|---|
| `partial` | 일부 재료만 계산한 값이에요 | 없음(아래 둘에 이름) |
| `qualitative_not_counted` | '약간·적당량'이라 양을 모르는 재료는 계산에 넣지 않았어요 | `{name, amount_text}` |
| `amount_unknown` | 양을 몰라 계산에 넣지 않은 재료가 있어요 | `{name, amount_text, reason}` (`reason`은 3절 `missing_items`) |
| `estimated_amount` | 일부 재료는 양을 추정했어요 | `{name, amount_text, grams}` |
| `filled_value` | 일부 식품의 성분은 다른 자료로 채운 값이에요 | `{name, food_name, nutrients}` |

화면에는 `per_serving`이 있으면 1인분 값을, 없으면 "레시피 전체(재료 기준)"로 `total`을 보여 주고, `notices`의 `label`을 붙인다(3절 '화면 표시 권장'과 같은 내용). 원천 1인분 값(`nutrition`)을 함께 보여 줄 때는 "원문 표기"로 구분한다.

```json
{
  "basis": "whole_recipe",
  "servings": 2.0,
  "total": {"energy_kcal": 1244.0, "carbohydrate_g": 73.0, "protein_g": 63.6, "fat_g": 78.1, "sodium_mg": 752.8,
            "sugars_g": 42.2, "fiber_g": 5.3, "sat_fat_g": 23.5, "cholesterol_mg": 59.2, "potassium_mg": 750.6, "calcium_mg": 1102.9},
  "per_serving": {"energy_kcal": 622.0, "carbohydrate_g": 36.5, "protein_g": 31.8, "fat_g": 39.0, "sodium_mg": 376.4, "…": "…"},
  "partial_nutrients": ["cholesterol_mg", "potassium_mg"],
  "complete": true,
  "density": {"sodium_mg_per_1000kcal": 605.1, "carbohydrate_energy_pct": 23.5, "protein_energy_pct": 20.5, "fat_energy_pct": 56.5},
  "notices": [{"code": "estimated_amount", "label": "일부 재료는 양을 추정했어요",
               "items": [{"name": "건두부", "amount_text": "(10장)", "grams": 130.0}, {"name": "후춧가루", "amount_text": "(약간)", "grams": 0.02}]}],
  "version": "recipe-food-map-v8"
}
```

**서버 연결(2026-11-18)**: 레시피 목록·상세·식단 추천 응답의 `RecipeRecord.computed_nutrition`(응답 모델 `ComputedNutrition`, `app/schemas/catalog.py`). `app/api/recipes.py`의 `active_recipes()`가 지금 판본의 `recipe_computed_nutrition` 행을 LEFT JOIN하고(뷰와 같은 행 — 시험에서 뷰 행으로 만든 블록과 같음을 확인), `recipe_record()`가 `computed_nutrition_block(행, nutrition.ingredient_servings)`로 바꾼다. 새 판본이 들어와 아직 매핑 전이면 옛 판본 값을 보여 주지 않고 `null`이다. 키·안내 코드가 이 표와 어긋나면 백엔드 시험(`test_computed_nutrition_schema_matches_the_data_block`)이 실패한다. 식단 추천의 건강 조건 비교는 이 블록의 `density`를 쓴다(3.2, API 명세서 '식단 추천').

## 4. 코드에서 쓰는 함수 (서버 연동용)

```python
from agetech_data.nutrition.dish_eval import meal_search_indexes
from agetech_data.nutrition.foods import clean_foods
from agetech_data.nutrition.match import FoodIndex, match_ingredient, search_dishes
from agetech_data.nutrition.portion import meal_total, portion_nutrients

foods = clean_foods(raw["items"])                    # 원본 행 → 정제 레코드
by_code = {f.food_code: f for f in foods}
dish_index, raw_index = meal_search_indexes(foods)   # 사진 분석 음식명 검색용 (음식 DB군, 원재료성)
search_dishes("계란말이", dish_index, limit=5, raw_index=raw_index)
#   → [{food_code, name, db_group, basis_unit, score, match}, …] 사용자 확인용 후보 (7절)
p = portion_nutrients(by_code["D109-416000000-0001"], 60, "g")   # 사용자가 확인한 식품·분량 → Portion (7절)
meal_total([p, ...])                                 # 한 끼 합계
ingredient_index = FoodIndex(foods)                  # 원재료성·가공식품 (레시피 재료 매핑용)
match_ingredient("다진 마늘", ingredient_index)       # → MatchResult(status, food_code, food_name, rule, rationale, candidates)
from agetech_data.nutrition.build import nutrient_density
nutrient_density(computed, computed_missing, complete)  # 레시피 비교 값 (3.2, DB 칸과 같은 함수)
from agetech_data.nutrition.api import computed_nutrition_block
computed_nutrition_block(row, servings)             # 뷰 recipe_nutrition_active 한 행 → 앱 API 블록 (3.4)
```

- `search_dishes`는 **후보 목록**이다. 최종 음식·분량은 사용자 확인 후 확정한다(기획서 CORE-04). 점수가 같으면 100g 기준 행이 앞에 온다.
- 영양 계산은 서버에서 확정한 `food_code`와 분량으로 한다. 외부 AI가 말한 영양값은 쓰지 않는다.

## 5. 수집·갱신과 오류 동작

| 상황 | 동작 |
|---|---|
| 키 없음 | `client` 종료 코드 1, 기존 원본 유지. 키 이름은 `.env.example` 참고 (`DATA_GO_KR_SERVICE_KEY`) |
| API 간헐 오류(HTTP 500 등) | 페이지마다 최대 5회 재시도(대기 2·4·6·8초) |
| 키 미등록·기한 만료(결과코드 30 등) | 재시도하지 않고 실패, 기존 원본 유지 |
| 건수가 totalCount와 다름 / 식품코드 중복 | 실패, 기존 원본 유지 |
| 성공 | 원본을 통째로 교체(임시 파일 → 이름 바꾸기). 이후 `build`로 정제·매핑 재생성 |

출력·로그·파일에 키와 키가 들어간 URL을 남기지 않는다. 자동 갱신 일정·실패 시 캐시 유지 정책은 "공공데이터 자동 갱신" 작업에서 정한다.

## 6. DB 적재

- **식품 — 적재됨** (`src/backend/app/jobs/import_public_data.py`, 이진녕): 정제 식품을 `foods`(`provider`, `food_code`)와 판본 표 `food_revisions`로 넣는다. 판본은 `fingerprint`(원문 해시·정제 결과·파서 버전)로 구분하고, 기준량(`basis_*`)·성분은 2.1절 보정을 적용한 값이다. 레코드 전체는 `normalized`에 들어가서 보정의 원래 값·근거(`corrections`)도 함께 남고, 수집 원본은 `raw`·`raw_sha256`에 있다.
- **레시피 재료 매핑**: `recipe_ingredients`에 원문 재료를 유지하고, 판본별 식품 매핑과 계산 영양을 별도 테이블에 저장한다. [DB 구조와 계산·적재 절차](./recipe_food_map_db.md)를 따른다.
- 수동 매핑표 원본은 `src/data/agetech_data/resources/ingredient_food_map.json`(커밋 대상)이며, 관리자 화면에서 검수하게 되면 이 파일 형식을 기준으로 옮긴다.

## 7. 사진·영양 API — 음식명 → 후보 → 사용자 확인 → 영양값

사진 분석·영양 계산 백엔드(이진녕)와 식사 기록 화면(김찬형)에 넘기는 입력 형식이다. 실제 수집본으로 만든 표본은 `docs/data/samples/nutrition_api_sample.json`(단일 음식 17건 + 한 끼 2건, `uv run python -m agetech_data.nutrition.sample`로 재생성, 같은 수집본이면 같은 출력).

### 7.1 흐름

| 단계 | 하는 쪽 | 표본 필드 |
|---|---|---|
| 1. 사진 → 음식명 문자열 | 사진 분석 모델 | `recognized_name` |
| 2. 음식명 → 식품 후보 | 서버, `search_dishes(name, dish_index, limit=5, raw_index=raw_index)` | `search.candidates[]` |
| 3. 음식·분량 확인·수정 | 사용자(앱) | `confirm` = {`food_code`, `amount`, `unit`} |
| 4. 영양값 계산 | 서버, `food_code`로 식품 행 조회 → `portion_nutrients(food, amount, unit)` | `food`, `result` |
| 5. 한 끼 합계 | 서버, `meal_total([...])` | `meals[].total` |

### 7.2 후보 — `search.candidates[]`

| 필드 | 설명 |
|---|---|
| `food_code`, `name`, `db_group`, `basis_unit` | 식품 행 (2절). `db_group`은 보통 `음식`, 보조 후보는 `원재료성` |
| `score` | 0~1. 정렬용이며 같은 `match` 안에서만 비교할 것 |
| `match` | 찾은 방식: `name` 음식명 일치 · `alias_code` 별칭표가 식품을 직접 지정(예: 배추김치 → 원재료성 `김치, 배추 김치`) · `family` 대표 음식명만 일치, 세부 종류 확인 필요(예: 순두부찌개 → `순두부찌개_김치`) · `partial` 일부 일치(예: 불고기 → `소불고기`) · `ingredient` 음식 DB군에 맞는 이름이 없어 원재료성에서 찾음(예: 사과 → `사과, 생것`) · `category` 이름이 너무 넓어 종류를 골라야 함(예: 떡 → 가래떡·백설기·절편·인절미·송편·시루떡) |

- 표본에는 화면 설명용으로 `basis_text`·`create_method`·`food_weight_text`·`quality_flags`를 덧붙였다. 서버는 `food_code`로 2절 레코드를 조회하면 된다.
- 화면 권장: `name`·`alias_code`이면 1순위를 미리 선택하고, `family`·`partial`·`ingredient`이면 "이 음식이 맞나요?" 확인을 강조한다. 후보가 없으면 음식명을 직접 고치게 한다.
- **넓은 이름(`category`)**: 떡·전(부침개)·생선구이(생선)·생선조림·나물·죽·수육은 사진만으로 종류를 정할 수 없어 자주 먹는 종류를 **목록 순서대로 모두** 돌려준다(`limit`과 상관없음). 화면은 `dish_choice_question(name)`이 돌려주는 질문(예: "어떤 떡인가요?", 표본의 `search.ask`)과 함께 종류를 버튼으로 보여 주고, 고른 행으로 3단계를 이어 간다. 종류마다 100g 기준 행이 있으면 그 행을 쓴다.
- 별칭표는 `src/data/agetech_data/resources/dish_aliases.json`: `aliases`(맞춤법·다른 이름, `food_code` 직접 지정. 예: 보쌈 → `제육(돼지고기 수육)`, 믹스커피 → `커피, 커피가루, 설탕, 크림, 물에 탄것(중량 12g)`, 대구식 찜갈비 → `갈비찜_고춧가루`, 대구식 뭉티기 → `소고기, 한우(1등급), 우둔, 생것`)와 `broad`(넓은 이름과 종류 목록). `name`에는 DB 음식명을 그대로 적는다(`_` 포함).
  - 뭉티기를 `육회`로 잡지 않은 이유: 육회(음식)는 양념·배 등이 섞여 100g당 단백질 9.9g·나트륨 418mg이고, 생 살코기(우둔)는 23.0g·50mg이다. 육회로 잡으면 단백질이 절반 이하로 잡힌다. 찍어 먹는 장은 계산에 넣지 않는다(필요하면 한 끼에 양념장을 따로 추가).
- 검색 품질은 정답 표본 93건(`resources/dish_search_gold.json`)으로 확인하며 결과는 `nutrition_mapping_report.md` 7절에 있다. 1순위 일치 93건, 알려진 미해결 0건. 이 중 2건(탕후루, "알 수 없는 음식")은 후보가 없어야 맞는 항목이다(DB에 없는 음식·인식 실패 문구 → 화면에서 음식명 직접 수정).
- 한 글자 검색어(귤·김 등)는 원재료성 보조 후보를 첫 이름이 같은 식품만 낸다(떡 → 떡조개 같은 오답 방지).

### 7.3 사용자 확인 값 — `confirm` (서버 입력)

| 필드 | 형식 | 설명 |
|---|---|---|
| `food_code` | 문자열 | 후보 중 사용자가 고른 식품 |
| `amount` | 수 | 0보다 커야 한다. 숫자 문자열(`"150"`)도 받는다 |
| `unit` | 문자열 | `g` `kg` `mL` `ml` `cc` `L` → 계산 / `인분` `그릇` `공기` `접시` `대접` `회분` → 원천의 1인분 중량이 있을 때만 계산 / 그 밖(`개`·`조각`·`마리` 등) → 계산 안 함 |

### 7.4 계산 결과 — `result` (`Portion`)

| `status` | 뜻 | `nutrients` |
|---|---|---|
| `computed` | 분량 단위(g·mL)가 기준량 단위와 같아 그대로 계산 | 값 |
| `approx_ml` | g↔mL가 달라 **1mL≈1g 근사**로 계산(밀도 근거 없음). 화면에 "근사" 표시 | 값 |
| `unconvertible` | 인분인데 원천 1인분 중량이 없음 / 개수 단위 / 단위 없음 → g·mL로 다시 입력받기 | null |
| `invalid` | 분량이 0 이하·숫자 아님·숫자 범위 초과, 식품 기준량 오류, 환산량·성분 계산이 비유한 값인 경우 | null |

| 필드 | 설명 |
|---|---|
| `input` | 사용자가 확인한 `{amount, unit}` 그대로 |
| `amount`, `amount_unit` | g 또는 mL로 바꾼 분량 (계산 안 했으면 null) |
| `serving` | 인분을 환산했으면 근거 `{field, label, text}` (예: `DISH_ONE_SERVING`, 1회분량 참고량, `250g`) |
| `basis` | 식품 기준량 `{amount, unit, text}` |
| `factor` | 분량 ÷ 기준량 |
| `approx_ml` | 1mL≈1g 근사 여부 |
| `nutrients` | `energy_kcal`·`protein_g`·`fat_g`·`carbohydrate_g`·`sugars_g`·`fiber_g`·`sodium_mg`·`potassium_mg`·`calcium_mg`·`cholesterol_mg`·`sat_fat_g` (소수 둘째 자리). **null = 원천에 값 없음(0 아님)** |
| `missing` | 값이 없는 성분 키 목록 |
| `note` | 화면·로그용 설명 |

### 7.5 한 끼 합계 — `total` (`meal_total`)

| 필드 | 설명 |
|---|---|
| `items`, `items_calculated` | 음식 수, 계산된(`computed`·`approx_ml`) 음식 수 |
| `excluded[]` | 계산에서 빠진 음식 `{index, food_code, status, note}` |
| `complete` | 모든 음식이 계산됐는지. false면 합계 옆에 "일부 음식 제외" 표시 |
| `approx_ml_items` | 1mL≈1g 근사로 계산된 음식 수 |
| `nutrients` | 성분별 합계. 값이 있는 음식만 더하며, 모든 음식에 값이 없으면 null |
| `missing_items` | 성분별로 값이 없어 합계에서 빠진 음식 수 (예: `{"sugars_g": 1}`) |

인분 근거는 올바른 숫자 형식의 유한한 양수만 사용한다. 앞선 근거가 `0g`·잘못된 쉼표·범위 초과이면 다음 근거를 확인하고, 모두 유효하지 않으면 `unconvertible`이다. 분량과 개별 영양값의 범위 초과는 `invalid`이며, 개별 음식은 유한해도 한 끼 합계가 표현 범위를 넘으면 `meal_total`이 명시적인 `ValueError`를 반환하므로 API에서 입력 오류로 처리한다.

### 7.6 데이터에서 확인한 주의점 (10/31 수집본)

- **1인분 중량 근거가 없다.** 음식 4,048건 모두 1회분량 참고량(`DISH_ONE_SERVING`)·1회 섭취참고량(`NUTRI_AMOUNT_SERVING`)이 비어 있어 지금은 인분·그릇 입력이 모두 `unconvertible`이다. 식품중량(`Z10500`, 예: 김치찌개 400g·쌀밥 100g)은 값이 있지만 명세 항목명이 '식품중량'일 뿐 1인분이라는 근거가 없어 계산에 쓰지 않는다. 데이터는 식품중량을 `food_weight_text`·`_amount`·`_unit`(2절)으로 원문 그대로 넘긴다. 화면에 보인다면 "참고 중량(식품중량)"으로만 쓰고, 인분 계산·"1인분 = ○g" 안내에는 쓰지 않는다. 보일지 말지는 화면에서 정한다.
- **같은 음식명이 기준량·생성 방법이 다른 여러 행이다.** 식품기원코드 1·3은 분석값이며 대부분 100g 기준(906건, 100mL 2건), 4~7은 100mL 기준·산출(3,140건)이다. 원천에 식품기원명이 비어 있어 4~7의 차이는 알 수 없다. 같은 음식이라도 값 차이가 크다(김치찌개 열량 61kcal/100g 분석 vs 19kcal/100mL 산출, 미역국 나트륨 168mg/100g vs 339mg/100mL). 검색은 100g 분석 행을 앞에 둔다.
- **100mL 기준 행만 있는 음식이 있다.** 고등어구이·제육볶음·도라지나물·달걀찜 등. g으로 입력하면 `approx_ml`이다.
- **원재료성 식품은 결측이 많다.** 당류·포화지방산·식이섬유·콜레스테롤(보고서 6절). 과일 등 `ingredient` 후보는 `missing`이 자주 있다. 음식 100g 기준 행은 906건 중 2건만 합산 성분(7.4절 11개)에 결측이 있다.
- **기준량 표기가 잘못된 행이 있었다.** 가공식품 `커피믹스`(P109-202020000-0081)는 기준량이 100mL로 적혀 있었지만 값이 커피믹스 가루(원재료성, 100g)와 똑같다(426kcal, 수분 1.7g). 2.1절 보정표로 기준량을 100g으로 고쳤다(수집 원본은 그대로, 원래 값은 `corrections`에 남음). 마시는 믹스커피는 가루가 아니라 원재료성 '물에 탄것(중량 12g)'(51kcal/100g)으로 연결한다.
- **개수·계량 단위 환산표** (`src/data/agetech_data/resources/unit_weights.json`, 2026-11-13): 출처가 단위와 무게를 함께 적은 것만 둔다. 개수 단위 = 식약처 「건강·식생활 향상을 위한 노인 영양지수 교육자료」(1회 분량, 출처 표기 한국인 영양소 섭취기준)의 달걀(계란) 1개 60 g·사과 1/2개 100 g·귤(중) 1개 100 g·참외 1/2개 150 g·포도 1/3송이 100 g·밥 1공기 210 g. 계량 단위 = 1큰술 15 mL·1작은술 5 mL(영문 `Ts`·`T`·`Tbsp`·`ts`·`t`·`tsp` 포함, 미국 FDA 가정용 계량 지침·농진청 「한식 재료 정보」의 물 1큰술 14~15 g과 맞음), 1컵 200 mL(국내 계량컵 — 종이컵 180 mL·미국 240 mL와 달라 근사). 그 밖의 개수 단위 = 한국보건산업진흥원 「식품별 영양성분 DB 구축사업 — 눈대중량의 부피 및 중량 환산 DB 구축」(2007, 보건복지부 과제, KISTI ScienceON TRKO201100002804) 별첨 1 「식품의 눈대중량 DB」의 **가식부 중량**: 크기 미기재는 '중'(여러 행이면 평균), '중'이 없으면 대·소 평균(깻잎·당근) 또는 있는 크기만(오렌지 대·피망 소), 오이는 껍질째 먹어 전체 중량. 가지·고추·깻잎·당근·마늘(쪽)·브로콜리·양파·오이·토마토·방울토마토·대파(대)·단호박·피망·애호박·호박잎·새송이·양송이·표고·대추·바나나·배·오렌지·고구마·메추리알·전복 27종. 행마다 코드·원문 값·쪽을 `evidence`에 적었다. 새우 '마리'는 표에 있지만(대하 대 1마리 가식부 47 g ~ 중하 소 12 g) 레시피 원천 예가 1마리 3~4 g이라 크기 폭이 넓어 넣지 않았다. 레몬·아보카도·아스파라거스·청양고추는 표에 없다. **11/14 추가**(추정표 어림값 중 같은 표에 있는 것을 옮김): 닭·닭고기 1마리(통닭 대·소 평균 607.9 g)·닭날개·닭다리·고등어·오징어·가자미 1마리, 식빵 1장(제품 3종 중앙값 39 g), 곶감·홍시(연시)·인삼·수삼(중 1뿌리 37.8 g), 잣·은행 1알, 알배추 1통, 상추·청상추·양상추 1장, 쪽파 1대(실파 5뿌리 평균), 꽈리고추 1개, 생강 1톨(1알로 봄), 바지락 1개, 팽이버섯 1봉(1송이), 김 1장(2.4 g) — 28행. 여러 개를 함께 잰 행이 있으면 그 평균을 쓴다(잣 10알·쪽파 5뿌리). 현미밥 1공기는 식약처 자료의 '밥 1공기(210 g)'. 광어 1마리는 같은 표의 광어회 '판매하는 1접시' 가식부 615.2 g(폐기부 418.4 g). 공공 자료에 없는 포장 식품은 **제품 규격 표기**(`product_label`, 식자재 몰 제품명의 낱개 무게·개수 — URL·확인일을 `evidence`에): 슬라이스 치즈 1장 18 g, 춘권피 1장 18 g(10인치). 농진청 국가표준식품성분 DB의 계량단위 칸은 비어 있다(달걀도). 커피믹스 1봉 = 12g은 위 식품명 자체가 근거다.

## 8. 알려진 제한

- 개수 단위(개·장·알·뿌리 등)는 환산표에 출처 있는 1단위 무게가 있는 것(7.6절 끝: 식약처 자료의 달걀·사과·귤·참외·포도·밥, 한국보건산업진흥원 눈대중량 DB의 27종 + 11/14 추가 28행)이 `unit_weight`, 제품 규격 표기의 슬라이스 치즈·춘권피도 `unit_weight`. 나머지(레몬·새우 '마리'·아스파라거스·김치 1포기·라이스페이퍼 등)는 추정표로 `estimated`(3.1절). 원문 괄호에 g이 있으면 그 값이 먼저다. 크기를 모르면 '중'·흔한 크기로 보므로 개별 레시피에서는 실제와 차이가 날 수 있다.
- `estimated`는 사람이 잰 양이 아니다. 특히 '약간'·분량 없음(같은 재료를 g으로 적은 다른 레시피의 분포)과 출처 없는 어림값(`count_units`의 `source: estimate`)은 레시피마다 실제와 다를 수 있다. 화면은 추정 포함을 표시한다(3절).
- 수동 매핑표 중 2026-11-09·11-13에 확인한 것은 `reviewed`(확인자 최재영)다. 11/14에 전체 레시피(1,156건) 남은 재료를 정하며 넣거나 바꾼 것 중 영향이 큰 30개는 11/14 확인(`reviewed`), 나머지 893개도 같은 날 전체 레시피 열량 영향 순으로 검수해 고칠 것을 고친 뒤 모두 `reviewed`로 바꿨다(`curated` 0개, 매핑 문서 4.8). 추정표(`estimated_amounts.json`)의 개수 단위 어림값 중 확인한 행에는 `reviewed_by`가 있다.
- DB에 없는 재료는 가장 가까운 항목으로 근사한 것이 있다(육수 → 닭 육수, 어린잎 → 비타민채 어린잎, 새싹 → 무순, 어간장·맛간장 → 양조간장 등). 불린 쌀·현미·찹쌀은 생쌀에 수침 뒤 무게로 정한 `food_factor`를 곱한다(백미 × 0.78·현미 × 0.80 — 박지혜·신말식 2016, 찹쌀·젖은 찹쌀가루 × 0.71 — 김관·이용현·박양균(1995, 한국식품과학회지 27(2)) — 불린 찹쌀(6~30시간)을 빻은 가루 수분 38.7%, 마른 찹쌀 13.3%). 깨소금은 볶은 참깨로 계산해 소금이 든 제품이면 나트륨이 낮게 잡힌다(근거는 매핑표 `rationale`). 통째 쓰는 닭('닭'·'삼계탕용 닭'·'닭고기(1마리)')은 껍질째인 넓적다리로 근사한다. 레시피 하나에만 맞는 예외는 `resources/recipe_item_overrides.json`(레시피 번호·구획·원문 줄이 정확히 같을 때만, 원문이 바뀌면 적용 안 됨): 조리 단계에서 국물을 내고 건져 내는 건더기는 0(`recipe:not_eaten`, 근거 단계를 함께), 원문 g이 손질 전(뼈 포함) 무게인 통닭·생선은 눈대중량 DB 가식부 비율을 곱한다(매핑 문서 4.9).
- 튀김기름(원문이 튀길 때 쓰는 기름 전체)은 먹는 양을 알 수 없어 계산하지 않는다(`missing_items`, `reason = no_food`). 그래서 튀김기름이 든 레시피는 `complete = false`다. 흡유율 근거가 생기면 g 환산 쪽에서 다룬다.
- 완전 계산(`complete`) 판정은 재료 파서가 나눈 재료만 본다. 원문 표기 오류로 한 재료가 앞 재료의 분량 글자에 붙으면 그 재료는 목록에도 계산에도 없다 — 11/17에 찾은 6건(452·485·523·781·3265·3298)은 파서 규칙과 보완표로 고쳤고(매핑 문서 4.10), 새로 생기면 레시피 품질 경고 `ingredient_item_in_amount`·`ingredient_unclosed_paren`으로 드러난다(`quality.status = flagged`).
- 월계수잎·오가피·가시오가피·당귀(건져 냄)와 같은 레시피에서 이미 계산되는 소스는 `excluded`로 0으로 친다. 이 재료 때문에 `complete = false`가 되지는 않는다.
- 부위·품종이 적히지 않은 재료는 매핑표의 기본값으로 계산한다(돼지고기·소고기 → 앞다리, 새우 → 대하 등, 이유는 매핑표 `rationale`). 저염 제품 항목이 없는 저염된장·저염소금은 일반 제품으로 근사해 나트륨이 실제보다 많게 잡힌다.
- 먹지 않는 약재(오가피·당귀), 같은 레시피에서 이미 계산되는 소스, DB에 없는 재료는 '매핑하지 않음'(`unmapped`, `rule=manual:no_match`)으로 정했다. 쌀뜨물은 물로 취급한다.
- 가공식품 상용제품(약 33만 건)은 수집하지 않았다. 필요하면 `--db-class 상용제품`으로 별도 수집한다.
