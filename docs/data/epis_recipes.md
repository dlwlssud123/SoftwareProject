# 농정원 레시피 도입

기존 식품안전나라 레시피를 유지하며 농림수산식품교육문화정보원 레시피를 별도 출처로 추가한다. 기본정보만 수집한 자료는 게시하지 않는다.

## 수집과 검증

세 API에 각각 활용승인이 필요하다. 인증키는 루트 `.env` 또는 실행 환경에 설정하며 명령행 인자나 버전 관리 파일에 넣지 않는다.

- 기본정보: `MAFRA_API_KEY`, 서비스 `Grid_20150827000000000226_1`
- 재료: `MAFRA_INGREDIENT_API_KEY` 또는 기본 키, 서비스 `Grid_20150827000000000227_1`
- 조리과정: `MAFRA_STEPS_API_KEY` 또는 기본 키, 서비스 `Grid_20150827000000000228_1`

신청 안내: [기본정보](https://www.data.go.kr/data/15057205/openapi.do), [재료](https://data.mafra.go.kr/opendata/data/indexOpenDataDetail.do?data_id=20150827000000000465), [조리과정](https://data.mafra.go.kr/opendata/data/indexOpenDataDetail.do?data_id=20150827000000000466).

```powershell
# 레포 루트: 세 테이블 전량을 수집한 뒤에만 최신본 교체
uv run --project src/backend --locked python -m agetech_data.refresh --source epis_recipes

# 기존 전체 수집본과 중복 후보 비교 (데이터 수정 없음)
uv run --project src/backend --locked python -m agetech_data.recipes.compare_epis

# 백엔드 디렉터리: 기본은 파일 검증·미리보기, DB 쓰기 없음
uv run --locked python -m app.jobs.import_epis_recipes
uv run --locked python -m app.jobs.import_epis_recipes --apply
uv run --locked python -m app.jobs.import_epis_recipes --verify
```

수집본은 `data/raw/recipes/epis_recipes.json`, 중복 검토 보고서는 `data/processed/epis_duplicate_review.json`에 둔다(모두 gitignore). 페이지 수·행 순번·식별자 중복·소유 관계·세 테이블의 건수와 해시를 검증한다. 하나라도 실패하면 부분 수집본을 게시하지 않는다. 레시피별 필수 재료·단계가 부족하면 기존 품질 검증의 `hold`로 조회에서 제외한다. 인분은 `N인분`이 명시된 경우만 사용한다. 원천 열량은 인분 기준을 확인하기 전까지 계산 영양값으로 전용하거나 나누지 않는다. 원문과 출처 메타데이터는 보관한다.

## 기존 데이터와 구분

DB 출처는 `epis:TI_RECIPE`, 공개 ID는 `epis:123`이다. 기존 숫자 ID `123`은 그대로 식품안전나라 레시피를 뜻한다. 내부 레시피·판본 UUID와 저장된 식단을 유지한다. 조회·추천·즐겨찾기·식단·장보기·영양 매핑·제철 연결에서 출처를 함께 구분한다. API `source.source_id`는 원천 숫자, `source.service`는 `EPIS_RECIPE`다. 앱 상세·공유는 해당 출처를 표시한다.

`preparation`은 원문에 있는 `cooking_minutes`, `difficulty`, `cuisine`만 제공하며 기존 레시피는 null이다. 명시된 시간이 30분을 넘거나 난이도가 어려움인 레시피는 간단한 식사로 분류하지 않는다. 원천 재료 분량은 자동으로 1인분으로 바꾸지 않는다.

중복 비교는 정규화한 이름, 주요 재료 교집합, 조리과정 유사도, 양쪽 원문에 인분과 같은 단위의 수량이 있는 경우의 인분당 분량을 보고한다. 이름이 같아도 분량·단계 근거가 부족하면 직접 확인한다. 강한 중복 후보도 자동 병합·삭제하지 않는다. 기존 식단과 출처를 보존한 상태에서 별도로 검토한다.

## 정기 갱신

기존 기본 자동갱신 대상은 바꾸지 않는다. 승인·실데이터 검토 후 운영 설정에서 기존 소스 목록에 `epis_recipes`를 명시해야 활성화된다. 예:

```powershell
uv run --locked python -m app.jobs.daily_refresh --source recipes nutrition welfare_central welfare_local meal_facilities seasonal_foods epis_recipes --verify
```

이 경우 농정원 가져오기는 기존 레시피 가져오기 이후, 제철 연결·영양 매핑 이전에 실행한다. 농정원 수집·검증 실패는 마지막 정상본을 유지하며 실패로 기록한다. 기본정보만으로 승인 오류를 우회하지 않는다. 데이터 가져오기는 한식만 대상으로 하며 같은 수집본 재실행은 멱등적이다. 농정원과 기존 레시피의 갱신 시각은 각각 비교하므로 오래된 농정원 수집본이 최신 농정원 판본을 덮어쓰지 못한다.

현재 레시피 RAG 청크 생성 경로는 기존 식품안전나라 수집본을 사용한다. 농정원은 레시피 목록·규칙 추천에서 사용하며 RAG 인덱스까지 추가됐다고 간주하지 않는다.
