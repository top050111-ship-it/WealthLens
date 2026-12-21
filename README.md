# WealthLens

한국어 · [English](README.en.md)

WealthLens는 자산 장부와 은퇴·다자산 전망을 검토하는 웹 앱이다. 초대 계정용 FastAPI·PostgreSQL 경로에서 계좌·자산·버킷·부채·예적금·저널, 다자산 전망 작업, 규칙 기반 세제 검토를 제공한다. 기존 Sites·D1 은퇴 시험판도 별도 경로로 유지한다. [호스팅 실행 안내](docs/hosted.md)

장부 v2는 자산군·계좌·목적을 분리하고 간편/상세 입력·분류 확인 큐·매트릭스·버전 가정과 기존 전망 연결을 지원한다. [P1 구현·계산 제한](docs/p1-stage3.md). 가구·은퇴 소득원은 [P2 입력·제약·브릿지](docs/p2-income-model.md)를 지원하며 미확인 제도 수치는 needs_rule로 구분한다. 은퇴 지출은 [P3 생활비·의료요양·주거·이벤트·부채/비상금](docs/p3-validation.md)을 연도별 실질·명목 곡선으로 산출한다. 장부는 CSV/JSON 미리보기·검증·복원, 리비전 충돌 확인과 저널 병합을 지원한다. 탭을 바꿔도 초안이 유지되며 세션 만료 시 같은 계정으로 재로그인할 수 있다. 세제 계산 엔진과 ISA 계좌 정보 연결은 구현됐으나 **운영 규칙 데이터는 제공하지 않는다**. 규칙이 없으면 확인 필요로 표시한다. [현재 구현 대조](docs/reference/planning-v2-review.md)

[P5 서버 이력](docs/p5-stage1.md) · [불변 월말 스냅샷·추이](docs/p5-stage2.md) · [근거 기반 점검·대시보드](docs/p5-stage3.md)를 제공한다. 저장본/초안 내보내기를 구분하며 모든 정정 스냅샷과 점검 설정은 계정 삭제 범위에 포함한다. 미확인 제도 값은 needs_rule로 표시한다.

**저장 경계:** 장부·거래·예산·공유 투영/수신자 참조·최소 감사·이력·월말 스냅샷·점검 설정과 다자산 전망의 입력·결과는 서버 PostgreSQL에 평문 JSONB로 저장한다. 은퇴 계획 보관함만 별도 암호 문구로 브라우저에서 암호화한다. 공개 가입 전에 장부 암호화 방식과 운영 조건을 결정해야 한다. Sites 경로는 외부 인증 헤더를 제거·재설정하는 인증 계층과 Worker 직접 접근 차단을 전제하며 실제 운영 배포에서는 미검증이다. [공개 전 단일 체크리스트](docs/pre-public-checklist.md)

[P6 거래·원가·CSV 복원](docs/p6-stage3.md) · [P7 예산·실제 현금흐름](docs/p7-stage1.md) · [초대 계정 읽기 공유·최소 감사](docs/p7-sharing-threat-model.md)를 지원한다. 공유 토큰은 최초 반환 후 해시만 보관하며 금액 숨김은 자유 이름도 저장 전에 제거한다.

## EquityLens에서 은퇴 생활비까지

EquityLens가 평가한 종목과 현금 비중을 바탕으로 산술 기대값과 몬테카를로 2,000개 경로의 분포를 계산한다. 은퇴 나이를 바꿀 때마다 생활비를 끝까지 충당한 경로의 비율과 월 지출 한도를 비교할 수 있다.

![합성 포트폴리오를 연결한 은퇴 설계](docs/images/retirement.png)

[연동 설계와 재현 방법](docs/portfolio.md) · [데스크톱](docs/images/portfolio-1280.png) · [모바일](docs/images/portfolio-360.png) · [합성 수기 파일](frontend/fixtures/synthetic-manual.json)

**내 포트폴리오**에서 **예시 포트폴리오 불러오기**를 누르면 파일 없이 체험할 수 있다. EquityLens 파일을 쓸 때는 **EquityLens JSON 선택**에서 기준 시각과 종목을 확인하고 **보유 내역 교체**를 누른다. 현금과 종목별 연 수익률·변동성 가정을 검토한 뒤 **은퇴 설계에 반영**한다. 개인 파일을 저장소에 올리지 않는다.

**과거 위험 미리보기**에서 별도의 월별 총수익률 JSON을 선택하면 현재 위험 가정 옆에 종목별 과거 변동성과 같은 월을 공유하는 종목 쌍의 상관계수를 볼 수 있다. [입력 규격·합성 예제·화면 재현](docs/historical-risk.md)

## 은퇴 설계 비공개 시험판

1. **설계 조건**에서 현재 나이, 은퇴 및 종료 나이, 금융자산, 월 저축액과 은퇴 후 월 생활비를 지정한다. 연금·수익률·물가 가정도 조정할 수 있다. 초기값은 합성 예시다.
2. 은퇴 시점의 중앙값과 나이별 자산 범위, 생활비를 충당한 경로의 비율, 90% 기준 월 지출 가능액을 확인한다. **시나리오 비교**에서 다른 두 계획의 은퇴 나이와 생활비를 바꾸고 원하는 조건을 적용한다.
3. **계획 저장**에서 ChatGPT 로그인과 동의 후 WealthLens 프로필을 만든다. 별도의 암호 문구로 계획 한 개를 암호화해 저장한다. **내 계정**에서 불러오기, 로그아웃, 계정 삭제를 할 수 있다. 암호 문구를 잊으면 저장한 계획을 복구할 수 없다.

기존 Sites 시험판의 접근 범위는 소유자 전용이다. 인증은 Sites가 담당하며, 저장 시점에 암호화된 계획을 Worker가 사용자별로 D1에 기록한다. 호스팅 경로는 관리자가 발급한 초대 코드로만 계정을 활성화하고 같은 출처의 세션 쿠키를 사용한다. 화면을 새로 열면 은퇴 계획은 예시로 시작한다. 시나리오 비교의 임시 조건은 현재 계획에 적용한 뒤 저장할 수 있다.

기존 v1 삭제 후 Phase 0에서 새 저장소로 시작했다. 현재 장부·세제 검토·다자산 전망 엔진은 구현돼 있다. P4 통합 시뮬레이션은 장부·소득·지출 자동 연결, 인출 waterfall, 확인된 규칙 범위의 연간 정산과 장수·부족분·민감도 보고서를 지원한다. [P4 구현과 입력 필요 범위](docs/p4-stage3.md). 운영 제도 데이터 검증·공개 가입 개방은 별도 과제다. 금융계좌 자동 연동·스크래핑, 주문·매매, 상품 추천은 제품 범위 밖이다.

## 합성 데모 체험

`/demo`에서 가상의 자산군·버킷·저널·점검·소득/지출 브릿지와 결정적 미래 전망을 체험한다. 고정 DEMO 배너를 표시하며 실제 API·계정·금고와 연결하지 않는다. 초기화는 현재 창의 합성 프로필만 바꾼다. [데모 격리·계산 가정](docs/p7-demo-isolation.md). 일반 정보이며 개인 재무 자문·추천·수익 보장이 아니다. 공개 배포는 이 구현과 별도다.

## 화면 언어

상단 언어 선택에서 한국어(기본)·영어를 전환한다. 변경은 현재 창의 표시만 바꾸며 초안·사용자 이름/메모·원본 내보내기·계산 입력을 유지한다. 실제 데이터와 데모는 언어 설정을 브라우저 저장소에 공유하지 않는다. [영문 실행·설계·한계 안내](README.en.md)

## 로컬 실행

Node.js 24, Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/)를 사용한다. DB 연결을 확인할 때는 Docker와 Compose v2가 필요하다.

프런트엔드 작업 경로는 `frontend/`이며 개발 화면은 `http://localhost:5173/`에서 열린다. Vite 단독 개발 모드에서는 은퇴 계산과 시나리오 비교가 동작한다. 초대 계정·장부·세제·다자산 전망은 [호스팅 안내](docs/hosted.md)의 같은 출처 FastAPI 실행을 사용한다. Sites 계정 저장은 인증된 Sites 환경이 필요하다.

```sh
cd frontend
npm ci
npm run dev
```

별도의 Phase 0 상태 확인 API는 새 터미널에서 저장소 루트로 이동해 실행한다.

```sh
cd backend
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8010
```

| 경로 | 응답 |
| --- | --- |
| `GET http://127.0.0.1:8010/api/health` | API 프로세스 상태. DB 설정과 무관하게 `200 {"status":"ok"}`. |
| `GET http://127.0.0.1:8010/api/ready` | 로컬 DB에서 `SELECT 1`이 성공하면 `200 {"status":"ready"}`. 설정 누락 또는 연결·쿼리 실패는 `503 {"status":"not_ready"}`. |
| `GET http://127.0.0.1:8010/api/v1/ready` | 호스팅 설정과 현재 DB 마이그레이션 완료 여부. 운영 문서는 기본 비활성화. |

### 로컬 PostgreSQL과 함께 실행

저장소 루트에서 `.env`를 준비한다. 로컬 컨테이너에만 사용할 임시 값을 `WEALTHLENS_DB_PASSWORD`에 설정한다. DB 포트는 기본값 `54320`이며 필요하면 `WEALTHLENS_DB_PORT`에서 바꿀 수 있다. 두 프로세스가 같은 `.env`를 읽는다.

```sh
cp -n .env.example .env
# .env에 로컬 개발용 비밀번호를 설정한 다음 실행한다.
docker compose -f compose.dev.yaml up -d --wait db
```

API가 이미 실행 중이면 종료한 뒤, 저장소 루트에서 다음 명령으로 `.env`를 읽어 다시 시작한다.

```sh
cd backend
uv run --locked --env-file ../.env uvicorn app.main:app --host 127.0.0.1 --port 8010
```

```sh
curl -i http://127.0.0.1:8010/api/health
curl -i http://127.0.0.1:8010/api/ready
```

DB는 `127.0.0.1`에 바인딩된다. 초기화 범위는 개발용 데이터베이스와 접속 역할까지다. PostgreSQL은 초기 볼륨을 만들 때만 비밀번호를 설정하므로, 이미 초기화한 볼륨에는 같은 개발용 비밀번호를 사용한다. 중지 명령은 저장소 루트에서 `docker compose -f compose.dev.yaml stop db`다.

## 검증

아래 명령은 저장소 루트에서 실행한다. 테스트에는 합성 입력만 사용한다.

```sh
npm --prefix tests/browser ci --ignore-scripts
(cd frontend && npm ci && npm test && npm run typecheck && npm run build)
# 먼저 합성 전용 PostgreSQL 관리자 DSN을 WEALTHLENS_TEST_DATABASE_URL에 지정한다.
(cd backend && WEALTHLENS_REQUIRE_INTEGRATION=1 uv run --locked python -m pytest)
(cd backend && uv run --locked ruff check app tests ../tests/run_hosted_e2e.py)
# API·전망 워커·임시 DB·초대 코드까지 자동 준비하고 끝나면 정리한다.
(cd backend && uv run --locked python ../tests/run_hosted_e2e.py)
(cd tests/browser && node --test retirement.test.mjs guards.test.mjs)
# Gitleaks CLI 8.30.1을 설치한 경우
gitleaks git --redact=100 --no-banner --log-opts='--all' .
```

CI는 프런트엔드, PostgreSQL 백엔드, 별도 호스팅 E2E와 비밀값 스캔을 검증한다. Worker·브라우저 테스트까지 TypeScript로 검사하고 Ruff, npm/pip 의존성 감사와 Dependabot을 적용한다. 웹 테스트에는 합성 두 계정 격리, 초안 보존, 저장 충돌·422, 서버 응답 계약, 암호화 저장, 계산 경계와 최대 규모 백업 왕복이 포함된다. [전체 실행과 필수 모드](docs/hosted.md#합성-호스팅-e2e와-ci)

브라우저 회귀 검증은 위 빌드 후 `tests/browser/`에서 `npm ci --ignore-scripts`, `node --test retirement.test.mjs` 순으로 실행한다. Chrome 경로는 기본값 `/usr/bin/google-chrome`이며 `CHROME_BIN`으로 지정할 수 있다. 빌드한 Worker를 루프백에서 실행하고 합성 사용자와 메모리 SQLite로 데스크톱 전망표, 모바일 가입·저장·복원, 파일 교체와 연결 후 세 화면의 금액 일치를 확인한다.

웹 빌드는 `frontend/dist/server/index.js`에 브라우저 자산을 포함한 Worker를 만든다. Sites 배포는 해당 프로젝트의 `frontend/.openai/hosting.json`과 D1 `DB` 바인딩이 필요하다. `WEALTHLENS_SITES_DEPLOY=1 npm run build`는 설정 파일이 없으면 실패한다. 로컬·FastAPI 빌드는 해당 파일 없이 가능하다. 스키마는 `frontend/drizzle/`의 SQL로 배포한다. Worker는 사용자 ID를 보장하는 Sites 인증 계층 뒤에서만 실행한다. 이 저장소의 합성 브라우저 검증은 실제 Sites 헤더 경계 검증을 대체하지 않는다.

## 설계와 참고 문서

- [ADR 0001 · 계정 기반 호스팅과 데이터 격리](docs/adr/ADR-0001-hosted-accounts-security.md)
- [ADR 0002 · 웹 시험판과 암호화 저장](docs/adr/ADR-0002-private-retirement-planner.md)
- [ADR 0003 · FastAPI·PostgreSQL 이전과 현재 저장 경계](docs/adr/ADR-0003-postgresql-migration-preparation.md)
- [EquityLens 파일 연동과 비중 기반 전망](docs/portfolio.md)
- [은퇴 전망 계산 기준과 한계](docs/calculations.md)
- [구현 명세와 기획 원본 대조표](docs/reference/README.md)
- [기획 패키지 v2와 현재 장부·세제·전망 구현 대조](docs/reference/planning-v2-review.md)
- [FastAPI·PostgreSQL 이전용 실행과 계획 복사](docs/hosted.md)
- [합성 데모의 데이터 경계와 시드 초안](demo/README.md)
- [공개 전 체크리스트와 결정 게이트](docs/pre-public-checklist.md)
- [문서 스키마 v2 착수 전 설계 메모](docs/schema-v2-design.md)
