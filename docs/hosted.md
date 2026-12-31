# FastAPI·PostgreSQL 이전용 실행 경로

새 환경은 초대 계정, 장부, 기존 은퇴 계산기와 암호화 보관함을 같은 출처에서 제공한다. Sites 프로젝트의 Worker 경로와 기존 계획 형식은 별도로 유지한다. [이전 결정](adr/ADR-0003-postgresql-migration-preparation.md)

## 합성 로컬 실행

저장소 루트에서 기존 [Compose 안내](../README.md#로컬-postgresql과-함께-실행)로 PostgreSQL을 준비하고 프런트엔드를 빌드한다. 기존 Phase 0 변수를 적용한 뒤 새 API 설정을 같은 셸 세션에서 내보낸다. 아래 DB 접속 문자열의 암호는 로컬 테스트용 값으로 대체한다.

```sh
(cd frontend && npm ci && npm run build)
export WEALTHLENS_HOSTED_ORIGIN=http://127.0.0.1:8010
export WEALTHLENS_HOSTED_DATABASE_URL='postgresql://wealthlens_dev:LOCAL_TEST_PASSWORD@127.0.0.1:54320/wealthlens_dev'
cd backend
uv run --locked python -m app.hosted_cli migrate
uv run --locked python -m app.hosted_cli invite example@example.org
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8010 --no-proxy-headers --no-access-log --limit-concurrency 16
```

브라우저에서 `http://127.0.0.1:8010/`을 열어 **초대 코드 사용**을 누른다. 운영 초대나 복구 코드의 발급 출력은 비밀번호처럼 보호한다. `hosted_cli reset`은 기존 계정의 복구 코드를 만들고, 코드 적용 시 기존 세션을 지운다. `hosted_cli purge-expired`는 만료한 세션·코드·오래된 제한 레코드·30일이 지난 장부 이력을 정리한다.

**서버 장부 복구**에서 재인증 후 현재/이전 원본을 내려받거나 이전 기록으로 복원할 수 있다. 덮어쓰기 직전 원본은 서버에 최대 10개, 보관 시각부터 30일간 유지한다(`workspace.py`의 보존 상수). 복원은 현재 리비전이 일치할 때만 새 리비전으로 저장하며 기존 유효 저널은 보존·분기 병합한다. 기본 모드의 이력도 평문 JSONB이며 계정 삭제 시 함께 삭제된다. [버전·복구 구조](schema-v2-design.md)를 참고한다.

호스팅 API의 보호된 요청은 세션 쿠키와 함께 `X-WealthLens-Owner`에 해당 탭의 소유자 UUID를 반드시 보내야 한다. 로그인·활성화·복구 성공 응답의 `owner_id`를 사용해 후속 세션 조회를 고정하거나, 새 탭에서 최초 `GET /api/v1/auth/session`을 헤더 없이 호출해 UUID를 얻는다. 이후 헤더 누락·불일치·중복은 401로 거부되어 다른 탭에서 계정이 변경돼도 기존 초안을 다른 계정에 저장할 수 없다. 기존 API 호출자는 헤더를 추가해야 하며 이미 열린 구버전 화면은 새로고침한 후 사용한다. 독립 Sites 보관함의 인증 정책은 변하지 않는다.

새 배포의 준비 확인 경로는 `GET /api/v1/ready`다. PostgreSQL에 연결되어 현재 빌드의 스키마 버전이 모두 있는 경우 200을 반환한다. 실제 DB 접속과 별개인 프로세스 상태는 `GET /api/health`로 확인한다.

다자산 전망을 사용할 때는 같은 환경으로 별도 터미널에서 `uv run --locked python -m app.forecast_jobs`를 실행한다. API만 실행하면 전망은 대기 상태에 머문다. 아래 E2E 실행기는 두 프로세스를 자동 기동한다.

장부에서는 먼저 계좌를 추가하면 원화·달러 자산을 연결할 수 있다. 버킷은 선택이며 예적금 계약은 별도의 원화 예금성 자산에 연결한다. 수정을 초안에 반영한 뒤 **장부 저장**을 누르면 PostgreSQL에 한 번에 저장한다. 기본 모드의 장부·다자산 전망 입력/결과는 평문 JSONB이며 기존 은퇴 보관함의 클라이언트 암호화와 다른 경계다. 장부 파일을 내보낼 때 평문에 평가액과 기록이 포함된다. [공개 전 결정](pre-public-checklist.md)

계정 화면에서 세션 목록·개별 종료·암호 변경을 사용할 수 있다. 암호 변경은 모든 기기를 로그아웃시킨다. 장부 내보내기와 호스팅 보관함 삭제는 계정 암호 재확인을 요구한다. [보안·연결·제한 상세](security-hardening.md)

웹 초대 발급은 기본 비활성이고, 운영자가 서버에 지정한 기존 계정 UUID에만 허용된다. 이메일 변경은 관리자 코드 발급과 사용자 암호 확인의 두 단계다. 새 이메일로의 코드 전달은 수동이며 변경 시 모든 기존 세션이 해제된다. [관리자 설정·이메일 변경 안내](hosted-invite-admin.md).

별도 무료 테스트는 공통 게이트를 통과한 뒤 초대 계정이 필요한 합성 전용 환경이다. 대상 URL·접근 암호·초대 코드는 공개 문서나 로그에 게시하지 않는다. 그 환경의 장부·다운로드·세제 탭에 실제 개인·재무 자료를 사용하지 않는다.

## 프록시와 TLS 신뢰 경계

API의 속도 제한 키는 ASGI `request.client.host`만 사용하며 원시 `X-Forwarded-For`를 읽지 않는다. 다음 중 실제 배포 형태에 맞는 하나를 고정한다. 운영 배포에서 실제 검증한 설정은 아니다.

- **직접 접속 / 합성 로컬:** `uvicorn app.main:app --host 127.0.0.1 --port 8010 --no-proxy-headers --no-access-log --limit-concurrency 16`으로 전달 헤더를 무시한다. 공개 직접 접속이면 애플리케이션 앞에 TLS 종단을 준비하고 HTTPS Origin을 설정한다.
- **동일 호스트 역방향 프록시:** API는 `127.0.0.1:8010`에만 바인딩한다. 프록시가 클라이언트가 보낸 전달 헤더를 제거하고 `X-Forwarded-For`를 실제 직접 접속 IP 하나로 **덮어쓴다**. nginx 예시는 `proxy_set_header X-Forwarded-For $remote_addr; proxy_set_header X-Forwarded-Proto $scheme; proxy_set_header Forwarded "";`이다. API는 `FORWARDED_ALLOW_IPS=127.0.0.1 uvicorn app.main:app --host 127.0.0.1 --port 8010 --proxy-headers --no-access-log --limit-concurrency 16`으로 실행한다. `*`를 쓰지 않는다. IPv6로 프록시가 접속하면 해당 실제 주소만 추가한다.
- **분리 호스트 / 관리형 TLS 종단:** 방화벽·서비스 네트워크로 지정 프록시만 API에 연결되게 하고 `FORWARDED_ALLOW_IPS`에 그 프록시의 실제 IP/CIDR만 넣는다. 외부가 보낸 XFF/Forwarded를 마지막 신뢰 프록시에서 제거·재설정한다. 프록시 체인의 클라이언트 IP 판정은 제공자 규약과 실제 합성 요청으로 확인해야 한다.

배포 확인은 서로 다른 합성 클라이언트의 제한 키가 분리되는지, 임의 XFF를 바꿔도 직접 연결 키가 바뀌지 않는지, 프록시를 우회한 API 접근이 차단되는지로 수행한다. 헤더를 전달하는 프록시 자체의 설정 검증 없이 `--proxy-headers`만 켜지 않는다. TLS 종단은 API·정적 파일·오류 응답 모두에 HSTS와 Permissions-Policy를 설정하고 HTTPS Origin·Secure 쿠키를 확인한다. 원격 PostgreSQL은 `sslmode=verify-full`과 신뢰 CA가 필요하다.

자산 CSV는 `asset_code,name,type,currency,minor_value,valuation_date` 머리글을 사용한다. 예를 들어 `CASH-01,합성 현금,cash,KRW,100000,2026-12-18`을 한 행으로 추가한다. 통화별 최소 단위는 원 또는 센트다. 선택한 계좌에서 같은 코드를 다시 읽으면 기존 행을 교체한다. 달러 자산 환율은 장부에서 확인해 입력한다. 장부 JSON 백업은 인증된 서버의 저장 없는 드라이런으로 스키마·참조를 검증한 뒤 현재 초안으로 가져온다. 기존 저널 버전은 서버의 저장본과 일치해야 하며, 적용 전에 차이를 경고한다. JSON은 최대 16MiB, CSV는 256,000B이며, [현재 무결성·복원·크기 안내](data-integrity.md)를 참고한다.

## 계획 복사

1. Sites에서 **내 계정 → 암호화한 백업 내려받기**를 누른다.
2. 새 계정의 **은퇴 계산기**에서 프로필을 만든 뒤 **내 계정 → 암호화한 백업 열기**를 누른다.
3. 백업과 기존 암호 문구를 선택해 계획을 열고, 화면의 보유 내역과 전망을 확인한다.
4. 복사를 원할 때만 **계획 저장**을 누르고 사용할 암호 문구를 입력한다.

백업은 기존 두 암호문과 버전만 담는다. 계획을 열 때 브라우저에서 복호화 및 입력 검증을 수행한다. 새 계정의 로그인 암호와 계획 암호 문구는 별개다.

## 현재 계산 및 검증 범위

- 장부 순자산은 확인한 원화 평가액 합계에서 부채 잔액을 뺀다. 달러 환율이 누락되면 확인된 자산 합계와 전체 순자산의 계산 불가를 구분한다. 버킷 달성률은 평가액 ÷ 목표액, 집중도는 종목 평가액 ÷ 양수인 순자산이다. 환율과 목표액이 충분한 경우에만 표시한다.
- 예적금 이자는 고정 입력 금리와 실제 일수 / 365의 단리 예시로 계산한다. 적금은 월별 예정 납입일별로 이자를 계산한다. 만기 시뮬레이션의 이자는 현재 자산 합계에 더하지 않는다. 이자 과세율은 직접 확인한 입력을 쓰고, 비어 있으면 세후 금액을 비워 둔다.
- PostgreSQL 통합 테스트는 `WEALTHLENS_TEST_DATABASE_URL`을 합성 전용 PostgreSQL 접속 문자열로 설정하면 임시 DB를 만들어 실행한다. 테스트에는 DB 생성 권한이 필요하다. 선택적인 로컬 실행에서만 환경 변수 없이 PG 테스트를 건너뛸 수 있다. `CI=true` 또는 `WEALTHLENS_REQUIRE_INTEGRATION=1`이면 DSN 누락과 모든 pytest skip을 실패로 처리한다. CI에는 전용 PostgreSQL 17 서비스가 있다.
- 기존 Chromium 테스트는 Sites Worker와 메모리 SQLite에서 돈다. 실제 Sites/D1·인증 프록시는 사용하지 않는다.

## 합성 호스팅 E2E와 CI

Node 24·uv·Python 3.12·Chrome/Chromium과 합성 전용 PostgreSQL이 필요하다. 아래는 저장소 루트에서 한 번에 실행하는 블록이다. DSN의 사용자·암호·포트는 직접 준비한 폐기 가능한 루프백 서버의 값으로 바꾸고 운영 DB를 지정하지 않는다. URL 암호는 URL 인코딩한다.

```sh
export WEALTHLENS_TEST_DATABASE_URL='postgresql://wealthlens_dev:REPLACE_WITH_SYNTHETIC_LOCAL_PASSWORD@127.0.0.1:54320/wealthlens_dev'
export CHROME_BIN=/usr/bin/google-chrome # Chromium 환경에서는 /usr/bin/chromium
export WEALTHLENS_REQUIRE_INTEGRATION=1
npm --prefix tests/browser ci --ignore-scripts
(cd frontend && npm ci && npm test && npm run typecheck && npm run build)
(cd backend && uv run --locked python -m pytest)
(cd tests/browser && node --test retirement.test.mjs guards.test.mjs)
(cd backend && uv run --locked python ../tests/run_hosted_e2e.py)
```

실행기는 무작위 이름의 임시 DB를 생성하고 마이그레이션한 뒤 합성 초대를 발급한다. 빈 루프백 포트의 FastAPI와 전망 워커를 시작하고 준비 확인 후 코드·Origin을 브라우저 프로세스 환경으로만 전달한다. 테스트는 최대 한글 장부 저장→재인증 내보내기→복원과 은퇴 암호문 백업, 워커의 전망 완료를 확인한다. 성공/실패 후 프로세스를 종료하고 실행기가 만든 DB만 삭제한다. 전제 조건 누락은 오류이며 운영 서비스의 설정·세제 파일을 상속하지 않는다.

수동으로 `node --test hosted.test.mjs`를 실행할 때는 합성 `WEALTHLENS_HOSTED_E2E_ORIGIN`, `WEALTHLENS_HOSTED_E2E_CODE`, `WEALTHLENS_SIMULATION_E2E_CODE`, `WEALTHLENS_TAB_A_E2E_CODE`, `WEALTHLENS_TAB_B_E2E_CODE`가 필요하다. 전용 실행기(`tests/run_hosted_e2e.py`)는 합성 초대 코드를 자동 발급한다. 필수 모드/CI에서 하나라도 누락되면 skip 대신 실패한다. `guards.test.mjs`와 백엔드 `test_ci_guards.py`는 누락·강제 skip의 실제 실패 종료 코드를 회귀 검증한다. 프런트의 배포 빌드도 `WEALTHLENS_SITES_DEPLOY=1`일 때 hosting.json이 없으면 실패한다.

실제 API 응답은 합성 PostgreSQL 테스트에서 프런트의 순수 TypeScript 응답 검사 함수에 전달한다. 정상 응답은 수용하고 같은 응답의 필수 필드 누락은 거부해야 한다. 따라서 계약 테스트에도 Node 24가 필요하다. 응답을 전부 복제한 mock만으로 검증하지 않는다. CI는 npm audit(프런트·브라우저), 잠긴 전체 Python 의존성의 pip-audit, Ruff와 Worker/브라우저 JS의 checkJs를 실행한다. 취약점 조회 서비스 오류도 CI 실패이며 예외 무시는 등록하지 않았다.

## 다자산 전망 작업

FastAPI와 같은 설정을 사용해 별도 프로세스에서 `uv run --locked python -m app.forecast_jobs`를 실행한다. **다자산 전망** 탭에서 가상 프리셋으로 시작하거나 장기 가정·상관 행렬·일회/반복 현금흐름을 지정한다. 작업은 PostgreSQL 대기열에서 하나씩 가져오며, 재실행·취소·결과 조회 범위는 현재 소유자로 제한한다. 같은 소유자의 동일 요청은 완료된 결과를 재사용한다.

연 산술 수익률·로그 변동성을 원화 월 실질 로그정규 성장으로 환산한다. 월초 성장 후 자산군별 월말 적립을 먼저 하고, 해당 월의 생애 이벤트를 순액으로 더하거나 차감한다. 양의 이벤트는 지정한 배분 비중을 사용하고 미지정 시 첫 자산군으로 들어간다. 필요 지출은 현 잔액 비중으로 차감한다. 연말 재배분은 별도 목표 비중을 사용하고 미지정 시 초기 잔액 비중을 사용한다. 화면에서 두 기본 동작을 안내한다. 작업량 상한과 PSD 보정·실패 분류는 [계산 규약](forecast-accuracy.md)을 따른다. 각 연차의 P10·P25·P50·P75·P90과 목표 달성·전 기간 지출 충당 비율을 구분한다. 민감도는 선택한 작업의 원래 입력에서 위험 자산 수익률을 ±1%p 바꾸며 시드와 경로 수를 유지한다. 입력 변경 시 기존 결과가 옛 입력임을 표시한다. 기존 은퇴 계산기와 독립인 세전·수수료 차감 전 계산이다.

## 세제 규칙 파일

규칙 격리·활성화·지방소득세 포함 bp·소득 기준은 [세제 운영 규약](tax-engine-ops.md)을 따른다.

`WEALTHLENS_TAX_CATALOG`에 검토를 마친 JSON 파일 경로를 지정하면 **세제 검토** 탭에서 해당 연도의 ISA 납입 한도·의무기간·예상 세액, 연금저축·IRP·DC의 납입 한도와 예상 공제액을 별도로 계산한다. 규칙이 없거나 기준일에 적용되는 버전이 없으면 확인 필요로 표시한다. 실제 운영용 세율을 기본값으로 제공하지 않는다.

선택형 `WEALTHLENS_VERIFIED_TAX_REVIEW=1`은 **독립 세제 검토 탭에만** 공식 근거를 확인한 2026-12-03~31 및 2027-01-01~12-31 일반 ISA·개인 연금 납입 규칙을 제공한다. 생산적금융 ISA·청년 특례는 미확정 항목이 있어 제공하지 않는다. 테스트 구성의 2024년 합성 카탈로그와 동시에 선택되지는 않으며, 통합 엔진에는 전달되지 않는다. [적용 범위·제외 항목·공식 근거](tax-engine-ops.md#검증된-한국-규칙-세제-검토-탭).

파일은 규칙 배열이다. 각 규칙에 `id`, `version`, `kind`, `year`, `effective_from`, `effective_to`, `official_source`, `legal_basis`, `verified_at`를 기록한다. 시행 기간은 같은 과세연도에 있고 해당 유형의 다른 버전과 겹치지 않아야 한다. 공식 HTTPS 정부 원문을 확인한 뒤 금액은 원 단위, 세율은 bp(100bp는 1%)로 기록한다.

| 유형 | 숫자 데이터 필드 |
| --- | --- |
| `isa` | `annual_limit_krw`, `lifetime_limit_krw`, `term_years`, `standard_exempt_krw`, `reduced_exempt_krw`, `excess_tax_bps` |
| `pension` | `contribution_limit_krw`, `pension_credit_ceiling_krw`, `combined_credit_ceiling_krw`, `lower_income_threshold_krw`, `lower_comprehensive_income_threshold_krw`, `lower_income_credit_bps`, `regular_credit_bps` |

세율·공제율 bp는 지방소득세를 포함하며 공통 `includes_local_income_tax=true`를 명시한다. 기존 파일은 기본 true로 해석한다. 이월 한도·소득·ISA 가입 유형은 확인한 입력을 사용한다. 장부의 저장한 ISA 계좌에서 개설일·유형을 가져올 수 있지만 납입액은 자동 산출하지 않는다. 손익통산 범위, 소득 요건, 퇴직연금 수령·해지 및 ISA 연금 전환, 기타 계좌별 공제·세금은 현재 평가 적용 범위 밖이다.

## 별도 보안 실험 (기본 비활성)

운영용 전환을 준비하는 별도 장부 [RLS 실험](ledger-rls-pilot.md)과 [AES-256-GCM 장부·이력 암호화 전환 절차](operations/ledger-encryption.md)를 폐기 가능한 합성 DB에서만 시험한다. 기본 호스팅 설정과 기존 무료 시험판에는 적용되지 않는다. 별도 [소득·지출 및 점검 설정 암호화](operations/plans-encryption.md)도 별도 키로 시험한다. 이 기능들은 제한된 범위의 개선이며 [실제 정보 처리 전 추가 검증 조건](production-security-gates.md)이 남아 있다.
