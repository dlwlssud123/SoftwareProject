# 농정원 레시피 도입

기존 식품안전나라 레시피를 유지하며 농림수산식품교육문화정보원 레시피를 별도 출처로 추가한다. 기본정보만 수집한 자료는 게시하지 않는다.

## 수집과 검증

세 API에 각각 활용승인이 필요하다. 인증키는 루트 `.env` 또는 실행 환경에 설정하며 명령행 인자나 버전 관리 파일에 넣지 않는다.

운영 서버 갱신 컨테이너는 서버 `.env`의 `MAFRA_API_KEY`와 선택적인 상세 API별 키를 사용한다. 값은 서버 `.env`에 별도로 설정하며 API 컨테이너의 상시 환경에는 전달하지 않는다. 키를 서버에 설치할 때는 GitHub Actions `Public Data Refresh`의 `epis_key_setup` 모드를 사용한다. 승인된 키를 `development` 환경의 임시 `MAFRA_API_KEY` 비밀로 전달하고, 전용 SSH 키와 엄격한 호스트 검증을 거쳐 서버 `.env`에 기록한다. 이 모드는 기존 `.env`를 `backups/`에 권한 600으로 백업하며 키를 로그나 명령행에 남기지 않는다. 설치가 끝나면 임시 GitHub 비밀을 삭제한다. 키 설정 후 `epis_only`를 수동 실행하면 DB 백업을 만든 뒤 EPIS만 수집·적재·검증한다. 일반 공개 데이터 import나 RAG 재색인은 실행하지 않는다. 기본 예약 실행에는 EPIS가 포함되지 않는다.

- 기본정보: `MAFRA_API_KEY`, 서비스 `Grid_20150827000000000226_1`
- 재료: `MAFRA_INGREDIENT_API_KEY` 또는 기본 키, 서비스 `Grid_20150827000000000227_1`
- 조리과정: `MAFRA_STEPS_API_KEY` 또는 기본 키, 서비스 `Grid_20150827000000000228_1`

신청 안내: [기본정보](https://www.data.go.kr/data/15057205/openapi.do), [재료](https://data.mafra.go.kr/opendata/data/indexOpenDataDetail.do?data_id=20150827000000000465), [조리과정](https://data.mafra.go.kr/opendata/data/indexOpenDataDetail.do?data_id=20150827000000000466).

## 실데이터 검토 — 2026-12-04

승인된 세 API를 실제 호출해 기본정보 537건, 재료 6,104행, 조리과정 3,022행을 받았다. 기본정보에 없는 상세 행은 재료 171행·38개 ID, 조리과정 152행·38개 ID였다. 이 행들은 수집본 메타데이터와 테이블 해시에 보존하고 레시피 후보에는 연결하지 않는다. 기본정보에서 한식 385건을 가져오기 미리보기로 검증했으며, 보류(`hold`)는 0건이다. 전부 `flagged`인 이유는 출처에 1인분 영양값·중량·이미지가 없기 때문이다. 원천 열량 문구도 기준량이 불명확해 앱 영양값으로 사용하지 않는다.

기존 식품안전나라 1,156건과 비교한 결과 174개 농정원 레시피에 수동 검토 후보가 있었고, 후보 관계는 312건이었다. 그중 48건은 이름 유사도가 0.8 이상(정규화한 이름이 같은 11건 포함), 126건은 0.65~0.8이었다. 이름이 같은 `나박김치`, `골뱅이무침`, `잡채` 등도 재료·조리과정 유사도가 낮거나 분량 근거가 없어 모두 수동 검토로 남겼다. 자동 병합 후보는 0건이다. 비교 후보가 없었던 211건에는 오곡밥, 약식, 흑임자죽, 감자수제비, 만둣국, 청국장찌개 등이 포함됐다. 이 결과는 [농림축산식품교육문화정보원 레시피 API](https://data.mafra.go.kr/opendata/data/indexOpenDataDetail.do?data_id=20150827000000000464)에서 2026-12-04에 받은 자료 기준이며, 실제 서비스 DB에는 아직 반영하지 않았다.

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

수집본은 `data/raw/recipes/epis_recipes.json`, 중복 검토 보고서는 `data/processed/epis_duplicate_review.json`에 둔다(모두 gitignore). 페이지 수·행 순번·식별자·세 테이블 전체의 건수와 해시를 검증한다. 기본정보에 없는 상세 행은 고아 행으로 분리해 원문·해시를 보존하되 레시피에 연결하거나 후보로 제공하지 않는다. 조리과정 순번이 중복된 레시피는 원천의 행 순서를 사용해 표시 순서를 만들고, 원천 순번은 수정하지 않은 채 보존한다. 페이지 누락·기본정보 중복 ID·중복 재료 순번·해시 불일치 등은 계속 수집 실패로 처리하며 마지막 정상 판본을 유지한다. 레시피별 필수 재료·단계가 부족하면 기존 품질 검증의 `hold`로 조회에서 제외한다. 인분은 `N인분`이 명시된 경우만 사용한다. 원천 열량은 인분 기준을 확인하기 전까지 계산 영양값으로 전용하거나 나누지 않는다. 원문과 출처 메타데이터는 보관한다.

## 기존 데이터와 구분

DB 출처는 `epis:TI_RECIPE`, 공개 ID는 `epis:123`이다. 기존 숫자 ID `123`은 그대로 식품안전나라 레시피를 뜻한다. 내부 레시피·판본 UUID와 저장된 식단을 유지한다. 조회·추천·즐겨찾기·식단·장보기·영양 매핑·제철 연결에서 출처를 함께 구분한다. API `source.source_id`는 원천 숫자, `source.service`는 `EPIS_RECIPE`다. 앱 상세·공유는 해당 출처를 표시한다.

`preparation`은 원문에 있는 `cooking_minutes`, `difficulty`, `cuisine`만 제공하며 기존 레시피는 null이다. 명시된 시간이 30분을 넘거나 난이도가 어려움인 레시피는 간단한 식사로 분류하지 않는다. 원천 재료 분량은 자동으로 1인분으로 바꾸지 않는다.

중복 비교는 정규화한 이름, 주요 재료 교집합, 조리과정 유사도, 양쪽 원문에 인분과 같은 단위의 수량이 있는 경우의 인분당 분량을 보고한다. 이름이 같아도 분량·단계 근거가 부족하면 직접 확인한다. 강한 중복 후보도 자동 병합·삭제하지 않는다. 기존 식단과 출처를 보존한 상태에서 별도로 검토한다.

## 정기 갱신

기존 기본 자동갱신 대상은 바꾸지 않는다. 승인·실데이터 검토 후 수동 실행에서 `epis_recipes`를 명시하거나 운영 설정의 기존 소스 목록에 추가해야 갱신된다. 예:

```powershell
uv run --locked python -m app.jobs.daily_refresh --source recipes nutrition welfare_central welfare_local meal_facilities seasonal_foods epis_recipes --verify
```

이 경우 농정원 가져오기는 기존 레시피 가져오기 이후, 제철 연결·영양 매핑 이전에 실행한다. 농정원 수집·검증 실패는 마지막 정상본을 유지하며 실패로 기록한다. 기본정보만으로 승인 오류를 우회하지 않는다. 데이터 가져오기는 한식만 대상으로 하며 같은 수집본 재실행은 멱등적이다. 농정원과 기존 레시피의 갱신 시각은 각각 비교하므로 오래된 농정원 수집본이 최신 농정원 판본을 덮어쓰지 못한다.

현재 레시피 RAG 청크 생성 경로는 기존 식품안전나라 수집본을 사용한다. 농정원은 레시피 목록·규칙 추천에서 사용하며 RAG 인덱스까지 추가됐다고 간주하지 않는다.
