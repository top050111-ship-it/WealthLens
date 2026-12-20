# 기획 패키지 v2와 WealthLens 구현 대조

2026-12-20 수정 묶음의 현재 구현을 반영한다. 이전 비교의 기준 `2851150` 이후 PR #4의 위험 미리보기, #5의 FastAPI·PostgreSQL 장부·전망·세제, #6~#10의 초안/무결성/계산/세제/보안 보완과 이번 CI·문서 정리를 포함한다. 운영 전환이나 일반 가입 승인을 뜻하지 않는다.

첨부 전달 안내는 패키지 **v2**, 그 안의 07 본문은 **최종안 v3** 표기다. 07·06은 [기존 원본 해시](README.md)와 일치하며, 첨부 04는 다른 판본을 사용했던 비교다. 아래는 원본 해시 기록을 변경하지 않고 현재 코드와 결정 사항을 구분한다.

| 요구사항 | 현재 구현과 근거 | 상태·남은 범위 |
| --- | --- | --- |
| Phase 0 로컬 API·DB·CI | [FastAPI](../../backend/app/main.py) 상태 확인, [Compose](../../compose.dev.yaml) 루프백 PostgreSQL, [CI](../../.github/workflows/ci.yml) 프런트·PG·호스팅 E2E·비밀값/의존성 검사 | 구현. 운영 배포는 미검증 |
| 07 §7, 06 §2 FastAPI·PostgreSQL | [ADR 0003](../adr/ADR-0003-postgresql-migration-preparation.md), 같은 출처 UI·API, 초대 활성화·세션·장부·보관함. [실행 안내](../hosted.md) | 초대 경로 구현. 기존 Sites/D1 시험판도 유지하며 운영 이전은 별도 |
| 06 §1 가입·Argon2id·쿠키·세션·CSRF | [인증](../../backend/app/hosted_auth.py), Origin·전용 헤더·JSON 경계, `__Host-` HTTPS 쿠키, 세션 목록/개별 폐기·암호 변경 시 전 폐기·재인증 | 초대 계정 구현. 일반 가입·이메일 인증·TOTP는 게이트 |
| 06 §1.3 소유자 조건·격리 | 서버가 인증된 `owner_id`를 쿼리에 강제, 리비전 충돌·append-only 저널·참조 검증. [PG 테스트](../../backend/tests/test_hosted.py), [Sites 두 소유자 테스트](../../frontend/worker/account.test.mjs) | 합성 검증. 실제 Sites의 헤더 제거/재설정·직접 도달 차단은 미확인 |
| 장부·버킷·저널·예적금·부채 | [장부 계약](../../backend/app/ledger.py), [화면](../../frontend/src/HostedWorkspace.tsx), [복원·CSV·무결성](../data-integrity.md). 탭 초안 유지·공통 401·백업 검증·되돌리기·최대 규모 왕복·저널 분기 병합 | 구현. 문서 v1 유지. 서버 장부는 평문 JSONB |
| 07 §3·§7 은퇴 계산·비교 | [모델](../../frontend/src/model.ts), 2,000경로·시드·월초 성장/월말 현금흐름, [계산 규약](../calculations.md). 별도 은퇴 후 변동성·성공 정의·표본 오차 안내 | 구현. 기존 분위수 정의·암호문 형식 유지 |
| 자산군·이벤트·목표·캐시 | [다자산 엔진](../../backend/app/forecast.py), [워커](../../backend/app/forecast_jobs.py), 목표/현금흐름 배분·소유자 캐시·작업 상한·PSD 보정·실패 분류. [정확성 규약](../forecast-accuracy.md) | 구현. 입력/결과는 평문 JSONB. 은퇴 계산과 독립·세전 계산 |
| 06 §3~4 ISA·연금저축·IRP·규칙 버전 | [세제 엔진](../../backend/app/tax_rules.py), 검증일/시행 기간·규칙 격리·지방세 포함 bp·한도 초과·소득 기준, [운영 가이드](../tax-engine-ops.md). 저장한 ISA 계좌의 개설일/유형 연결 | 엔진·UI 구현. 실제 규칙 데이터 없음. 납입액 자동 산출·세후 전망·수령/해지/기타 세제 확장은 별도 |
| 07 §3.3 EquityLens·과거 자료 | [보유 내역 연결](../portfolio.md), [월별 총수익률 위험 미리보기](../historical-risk.md), 합성 파일·브라우저 검증 | 일부 구현. 실제 공급처·과거 경로 재생 스트레스·프리셋 근거 검토는 후속 |
| 실제 운영 인증·백업·파기 | [보안 운영 규약](../security-hardening.md), 재인증 내보내기·암호문 백업/브라우저 복원, 합성 PostgreSQL E2E | 도구 구현. 운영 백업/파기·정기 purge·약관·감사 로그는 미확정 |
| 문서 v2·공개 가입·제품 로드맵 | [스키마 설계 메모](../schema-v2-design.md), [단일 공개 전 목록](../pre-public-checklist.md) | 결정 게이트. 암호화 저장 선택, Sites 신뢰 검증, 전망-장부 연결·팬 차트·스냅샷·예산 등을 이번 수정에 추가하지 않음 |

현재 검증은 실제 PostgreSQL 17의 폐기 가능한 합성 DB, API·전망 워커·초대 코드의 Chromium E2E와 Sites Worker·메모리 SQLite를 포함한다. 실제 금융 데이터·계정·운영 DB·Sites/D1·인증 프록시는 사용하지 않았다. 장부·전망 클라이언트 암호화 전환 또는 DB 암호화·접근통제·감사 체계 수용은 공개 가입 전에 소유자가 결정해야 한다. Sites 합성 테스트의 신원 헤더 주입은 운영 인증의 증거가 아니다.
