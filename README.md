# WealthLens

WealthLens는 자산과 부채를 목적별로 정리하고, 적립·지출·배분 계획에 따른 미래 자산의 분포를 살펴보는 개인 재무 관리 도구다.

## 은퇴 설계 비공개 시험판

1. **설계 조건**에서 현재 나이, 은퇴 및 종료 나이, 금융자산, 월 저축액과 은퇴 후 월 생활비를 지정한다. 연금·수익률·물가 가정도 조정할 수 있다. 초기값은 합성 예시다.
2. 은퇴 시점의 중앙값과 나이별 자산 범위, 생활비를 충당한 경로의 비율, 90% 기준 월 지출 가능액을 확인한다. **시나리오 비교**에서 다른 두 계획의 은퇴 나이와 생활비를 바꾸고 원하는 조건을 적용한다.
3. **계획 저장**에서 ChatGPT 로그인과 동의 후 WealthLens 프로필을 만든다. 별도의 암호 문구로 계획 한 개를 암호화해 저장한다. **내 계정**에서 불러오기, 로그아웃, 계정 삭제를 할 수 있다. 암호 문구를 잊으면 저장한 계획을 복구할 수 없다.

웹 시험판의 접근 범위는 소유자 전용이다. 인증은 Sites가 담당하며, 저장 시점에 암호화된 계획을 Worker가 사용자별로 D1에 기록한다. 화면을 새로 열면 예시로 시작한다. 시나리오 비교의 임시 조건은 현재 계획에 적용한 뒤 저장할 수 있다.

기존 v1 삭제 후 Phase 0에서 새 저장소로 시작했다. 은퇴 설계는 이번 단계에서 새로 구현했다. 장부·가져오기·세후 계산과 일반 가입 개방은 후속 과제다. 금융계좌 자동 연동·스크래핑, 주문·매매, 상품 추천은 제품 범위 밖이다.

## 로컬 실행

Node.js 24, Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/)를 사용한다. DB 연결을 확인할 때는 Docker와 Compose v2가 필요하다.

프런트엔드 작업 경로는 `frontend/`이며 개발 화면은 `http://localhost:5173/`에서 열린다. Vite 개발 모드에서는 계산과 시나리오 비교가 동작한다. 계정과 영구 저장은 인증된 Sites 환경이 필요하다.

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
(cd frontend && npm ci && npm test && npm run typecheck && npm run build)
(cd backend && uv run --locked python -m pytest)
# Gitleaks CLI 8.30.1을 설치한 경우
gitleaks git --redact=100 --no-banner --log-opts='--all' .
```

CI는 프런트엔드, 백엔드, 비밀값 스캔을 검증한다. 웹 테스트에는 합성 두 계정의 조회·쓰기·삭제 격리, 동시 저장 충돌, 암호화, 지출 한도와 월말 정산 검증이 포함된다.

브라우저 회귀 검증은 위 빌드 후 `tests/browser/`에서 `npm ci --ignore-scripts`, `node --test retirement.test.mjs` 순으로 실행한다. Chrome 경로는 기본값 `/usr/bin/google-chrome`이며 `CHROME_BIN`으로 지정할 수 있다. 빌드한 Worker를 루프백에서 실행하고 합성 사용자와 메모리 SQLite로 데스크톱 전망표, 모바일 가입·저장·복원을 확인한다.

웹 빌드는 `frontend/dist/server/index.js`에 브라우저 자산을 포함한 Worker를 만든다. Sites 전용 소스에는 해당 프로젝트의 `.openai/hosting.json`이 있고 D1 바인딩 이름은 `DB`다. 스키마는 `frontend/drizzle/`의 SQL로 배포한다. Worker는 사용자 ID를 보장하는 Sites 인증 계층 뒤에서만 실행한다.

## 설계와 참고 문서

- [ADR 0001 · 계정 기반 호스팅과 데이터 격리](docs/adr/ADR-0001-hosted-accounts-security.md)
- [ADR 0002 · 웹 시험판과 암호화 저장](docs/adr/ADR-0002-private-retirement-planner.md)
- [은퇴 전망 계산 기준과 한계](docs/calculations.md)
- [구현 명세와 기획 원본 대조표](docs/reference/README.md)
- [합성 데모의 데이터 경계와 시드 초안](demo/README.md)
