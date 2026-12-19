# 기획 패키지 v2와 WealthLens 구현 대조

기준은 GitHub `main`의 [`2851150`](https://github.com/top050111-ship-it/WealthLens/commit/2851150741a90888d6c0738b4ccd9132f0eac959)이다. PR #1의 개발 기반, #2의 은퇴 시나리오 비교·계정별 저장, #3의 보유 내역 연결을 포함한다. 첨부 전달 안내는 패키지 **v2**, 그 안의 07 본문은 **최종안 v3**로 표기한다. 07과 06은 저장소의 [기존 원본 해시](README.md)와 일치한다. 첨부 04는 기존 해시와 다른 판본이며 이번 검토에는 첨부본을 사용했다. 테스트 기준은 02 §7과 04 §6을 대조했다.

| 요구사항 | 현재 구현과 근거 | 상태 | 이번 변경 |
| --- | --- | --- | --- |
| Phase 0 로컬 API·DB·CI | [FastAPI](../../backend/app/main.py) liveness/readiness, [Compose](../../compose.dev.yaml) PostgreSQL 루프백 `SELECT 1`, [CI](../../.github/workflows/ci.yml) | 구현 | 기존 pytest와 프런트엔드 경로 재검증 |
| 07 §7, 06 §2의 FastAPI·PostgreSQL 호스팅 | [ADR 0001](../adr/ADR-0001-hosted-accounts-security.md)은 장기 방향. [ADR 0002](../adr/ADR-0002-private-retirement-planner.md)의 시험판은 소유자 전용 Sites 인증·Worker·D1이며, [D1 스키마](../../frontend/drizzle)는 사용자당 한 슬롯 | 의도적 차이 | 장기 호스팅과 DB 선택은 제품 결정으로 보류 |
| 06 §1의 자체 가입·Argon2id·쿠키·세션·CSRF 토큰 | Sites가 로그인·세션·로그아웃을 담당하고 앱 가입은 동의 후 프로필 생성이다. [Worker](../../frontend/worker/account.mjs)는 동일 Origin, 전용 헤더, JSON·본문 크기, 갱신·삭제 리비전을 검사한다. 별도 암호 문구는 [계획 보관함](../../frontend/src/vault.ts)에 사용한다. | 의도적 차이 | 자체 인증 도입과 공개 개방 전 운영 조건은 별도 결정 |
| 06 §1.3의 서버 소유자 조건과 계정 격리 | 인증 계층이 제공한 ID로 조회·변경·삭제의 `owner_id`를 제한한다. [합성 두 계정 테스트](../../frontend/worker/account.test.mjs)는 조회·수정·삭제 격리와 충돌·호환을 검증한다. [브라우저](../../tests/browser/retirement.test.mjs)는 합성 ID와 메모리 SQLite로 저장·복원 경로를 확인한다. | 구현 | 현재 프로필·계획의 격리와 복원 테스트 재실행 |
| 실제 Sites 세션·D1·백업·파기 | ADR 0002에 인증 계층 가정과 공개 전 검증 항목이 있다. 실제 세션·인증 헤더 재설정, 운영 복원과 파기는 로컬 합성 환경 바깥이다. | 미확인 | 로컬 합성 환경만 사용 |
| 07 §3·§7의 몬테카를로·시나리오 및 버전 | [모델 v1](../../frontend/src/model.ts)·시드 714091·2,000경로, 월초 성장·월말 저축 또는 연금/지출. [계산 기준](../calculations.md)·[단위 테스트](../../frontend/src/model.test.ts). 시험판은 [브라우저 Worker](../../frontend/src/projection.worker.ts)와 단일 로그정규 포트폴리오 근사를 사용한다. | 일부 구현 | 화면 버전을 코드 상수와 연결하고 연금 개시 문구 정리. 서버 캐시·자산군별 경로·이벤트·프리셋은 후속 |
| 06 §3~4의 ISA·연금저축·IRP와 버전 관리 | 계산 문서는 세금 제외를 명시한다. [기존 명세 §6](WealthLens_Codex_Spec.md#6-계정보안한국-세제)은 기간·연도·계좌 유형·법적 근거·출처·확인일을 가진 규칙 레코드와 버전 재현을 제안한다. | 미구현 | 법령 원문 대조 및 규칙·세후 계산은 후속 |
| 07 §3.3의 과거 자료 및 EquityLens 연계 | [평가 스냅샷 연계](../portfolio.md)는 #3에서 구현. EquityLens의 [보고서 계약](https://github.com/top050111-ship-it/equity-lens-local/blob/df37601dbde527012080ba7fcf50179df172fdf6/backend/portfolio_scenarios.py)은 기간·출처와 1·5·10년 집계 통계를 제공한다. | 일부 구현 | [월별 총수익률 위험 미리보기](../historical-risk.md). 과거 경로를 재생하는 스트레스 테스트는 후속 |
| 07의 장부·버킷·저널·예적금·부채·세제 화면 | [README](../../README.md)의 제공 범위는 금융자산 평가액·보유 비중·은퇴 비교·계정 저장이다. | 미구현 | 해당 모듈은 후속 |

장기 호스팅 구조와 공개 가입 조건, 다자산·세후 전망으로의 모델 전환은 소유자 결정 사항이다. 이번 미리보기의 적용 범위는 검증한 입력의 과거 통계와 현재 가정의 비교다.

합성 검증은 FastAPI 모의 DB, Worker와 SQLite의 두 사용자, 루프백 Chromium의 저장·복원 및 계산을 포함한다. 실제 PostgreSQL 컨테이너, Sites 로그인·세션·운영 D1·백업 복원, 실제 수익률 공급처는 이 비교에서 미검증이다.
