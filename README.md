# WealthLens

WealthLens는 자산과 부채를 목적별로 정리하고, 적립·지출·배분 계획에 따른 미래 자산의 분포를 살펴보는 개인 재무 관리 도구다.

## 현재 단계

현재 작업은 **Phase 0 (T0+T1)**이다. 기존 소유자 전용 v1은 브라우저 저장, Equity Lens 로컬 파일 가져오기, 은퇴·몬테카를로 화면을 사용했다. 이번 작업은 빈 저장소에서 시작했으며, 현재 진입점은 개발용 빈 대시보드와 API 상태 확인이다. 기존 v1의 코드와 데이터는 이 작업 환경에서 제공되지 않았다.

목표는 계정별로 격리된 호스팅 서비스다. 사용자는 직접 데이터를 입력하거나 검증된 파일을 가져오고, 전망 화면에서 가정과 결과 분포를 확인한다. 공개 데모는 별도 환경에서 합성 데이터로만 운영한다. 금융계좌 자동 연동·스크래핑, 주문·매매, 상품 추천은 제품 범위 밖이다.

| Phase 0 제공 | 이후 단계 |
| --- | --- |
| React·TypeScript 개발 화면, FastAPI 상태 확인, 로컬 PostgreSQL 구성 | 인증·격리, 수동 입력·파일 가져오기, 장부와 미래 전망 |
| 의존성 잠금, 테스트·타입체크·빌드·비밀값 스캔용 CI 설정 | 호스팅·백업 운영, 검증된 세제 규칙, 별도 합성 공개 데모 |

## 로컬 실행

Node.js 24, Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/)를 사용한다. DB 연결을 확인할 때는 Docker와 Compose v2가 필요하다.

프런트엔드 작업 경로는 `frontend/`이며 개발 화면은 `http://127.0.0.1:5173/`에서 열린다.

```sh
cd frontend
npm ci
npm run dev
```

새 터미널에서 저장소 루트로 이동해 API를 실행한다. 프런트엔드와 API는 독립적으로 실행된다.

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

CI는 프런트엔드, 백엔드, 비밀값 스캔을 검증한다. `npm run build`의 결과물은 `frontend/dist/`에 생성된다. 호스팅 환경과 배포 진입점은 추후 결정한다.

## 설계와 참고 문서

- [ADR 0001 · 계정 기반 호스팅과 데이터 격리](docs/adr/ADR-0001-hosted-accounts-security.md)
- [구현 명세와 기획 원본 대조표](docs/reference/README.md)
- [합성 데모의 데이터 경계와 시드 초안](demo/README.md)
