# P0 묶음 B 검증 기록

묶음 A PR #19를 `4237fe4`로 병합한 뒤 `fix/p0-b-followups`에서 B1~B19를 진행했다. 시작 시 미커밋 변경은 없었으며 `git status`와 최근 커밋 10개를 확인했다. 기준선은 PostgreSQL 포함 백엔드 **75 통과**, 프런트엔드 **91 통과**, skip 0이다. 검토 보고서 원문 두 개는 제공되지 않았으므로 첨부 지시서 항목과 현재 코드를 근거로 삼았다.

## 항목별 근거

| 항목 | 변경과 회귀 검증 |
| --- | --- |
| B1 | `HostedWorkspace.tsx`의 `invalidatePreviews`: 장부·폼·가져오기 계좌 입력 변경 시 JSON/CSV 미리보기를 취소하고 입력 변경됨 안내. 검증 후 루트 입력 변경 시 적용 버튼 소멸 테스트 |
| B2 | `HostedForecast.tsx`: 폴링 중복 요청을 막고 실패 후 자동 재조회 유지, 수동 새로고침 제공. 실패→정상 응답 전환 회귀 |
| B3 | `forecast_jobs.py`: 데드라인 격리 409에 작업 삭제 후 재제출 안내. 실제 실패 작업 재제출 응답 회귀 |
| B4 | `tax_rules.py`: 미래 확인일을 포함한 충돌 경고·활성화일·운영 로그. 활성화 전 유효본 유지 및 활성화일 전체 격리 회귀 |
| B5 | `HostedWorkspace.tsx`: 성공 저장 후 되돌리기 제거, JSON 백업/CSV 버튼·확인·안내 구분. 두 파일 경로의 저장 후 버튼 소멸 회귀 |
| B6 | `HostedWorkspace.tsx`: 입력 편집·문서 변경에서 fieldErrors 초기화. 편집 표시 해제와 첫 행 제거 후 다음 행에 422 표시가 이동하지 않는 회귀 |
| B7 | `workspace.py`·`ledgerDraft.ts`: restored_from과 분기 내용으로 기존 복원 분기 재사용. 동일 백업 재복원 멱등성 및 기존 분기 후속 버전 추가·미리보기 개수 회귀 |
| B8 | `ledgerBackup.ts`: UTF-8 fatal JSON 디코딩과 U+FFFD 거부. 한글 왕복·손상 바이트·대체 문자 회귀 |
| B9 | `ledgerDraft.ts`: 기준일·생활비·집중도·항목 수 상한 사전 검사. 잘못된 날짜·NaN·소수·초과값 및 네트워크 저장 차단 회귀 |
| B10 | `ledgerCsv.ts`·`HostedWorkspace.tsx`: 기대 헤더를 오류와 화면에 표시. 헤더 오류의 정확한 6열 안내 회귀 |
| B11 | `main.py`: 인증/전망/세제/장부 등 경로별 422 문맥. 실제 API 세 경로의 문구 회귀 |
| B12 | `HostedForecast.tsx`: 민감도 수익률을 API의 -9500~10000bp로 클램프하고 안내. 9950+100→10000bp 회귀 |
| B13 | `model.ts`·`HostedForecast.tsx`·`ledger.py`: 반올림으로 10,000억이 되는 경계는 조 단위로 승격, 비교 달성률 분자/분모 표시, 이자만 상환하는 부채 분류·안내. 세 경로 회귀 |
| B14 | `tax_rules.py`·`HostedTax.tsx`: 규칙 금액·세율 양수 및 상한, 부분연도 중복 연도 제거·기간 표시, 사용하지 않는 소득 입력 비활성화·경고 및 API 제외 필드 표시. 테스트 전용 합성 카탈로그 3개 규칙 추가. 0 규칙 거부·기간·제외 소득·기본 카탈로그 미설정 회귀 |
| B15 | `hosted_auth.py`·`workspace.py`: 재인증·암호 변경·계정 삭제의 레거시 암호 실패에 재로그인 안내. 세 경로 NFD 저장 암호 회귀. 기존 로그인 NFC 재해시 경로는 유지 |
| B16 | `hosted_db.py`: PGHOST/PGHOSTADDR/PGSSLMODE를 합친 실제 연결 설정 검증·명시 전달, service/PGSERVICE 거부. 환경변수로 숨은 원격/서비스 연결 차단 및 verify-full 전달 회귀 |
| B17 | `hosted_db.py`·`hosted_cli.py`: API 15초와 마이그레이션/purge 120초 statement_timeout 분리. 실제 SHOW 값과 두 유지보수 진입점 회귀 |
| B18 | `forecast_jobs.py`: 독립 워커에서도 공통 JSON 로거 사용. 별도 프로세스 로그에서 failure_reason JSON 파싱 회귀 |
| B19 | `tax-engine-ops.md`·`security-hardening.md`·ADR-0001: (id, version) 유일성·평문 내보내기 위협모델을 명시하고 구현 현황 정정. 문서 원문과 링크 대상을 읽어 확인 |

## 재현과 결과

- B1~B4: 수정 전 UI 2 실패/29 통과, 백엔드 2 실패. 수정 후 전체 **백엔드 77/프런트 93 통과** 상태로 첫 중간 커밋 `6f203d6`을 남겼다.
- B5~B10: 수정 전 UI 6 실패/36 통과, 백엔드 분기 멱등성 1 실패. 수정 후 전체 **백엔드 78/프런트 106 통과** 상태로 두 번째 중간 커밋 `bb38207`을 남겼다.
- B11~B19: 신규 백엔드 19개가 수정 전 모두 실패했고 수정 후 통과했다. 환경 설정 명시 전달 양성 사례 1개를 추가했다. UI 대상 회귀는 수정 전 4 실패/17 통과, 수정 후 21 통과다.
- 최종 전체 **백엔드 98 통과**, **프런트엔드 111 통과**, skip 0. 실제 PostgreSQL/API 응답 계약도 포함한다.
- TypeScript 두 프로젝트 검사, Vite/Worker 빌드, Ruff, `git diff --check` 통과. 마지막 장부 UI 문구·계좌 선택 보정 뒤 장부 테스트 **36 통과**를 추가 확인했다.
- 실제 PostgreSQL/API/워커/Chromium 호스팅 E2E **1 통과**, 기존 Worker 브라우저·필수 환경 가드 **4 통과**, skip 0. 요청 범위의 PostgreSQL·브라우저 테스트 중 미실행 항목은 없다.

합성 입력과 일회용 루프백 PostgreSQL 17만 사용했다. 실제 세제 운영 자료·금융 데이터·실계좌 연결을 추가하지 않았다. GitHub Actions 결과는 PR 체크에서 별도로 확인한다.

## 운영상 변경과 범위

PGSERVICE 사용 환경은 명시적인 DSN으로 전환해야 한다. 원격 연결은 verify-full을 유지한다. 0 한도·0 세율 규칙은 격리되며, 운영 카탈로그는 여전히 별도 법령 검토가 필요하다. 합성 카탈로그는 기본 설정에 연결하지 않는다. 기간·경고·제외 소득 필드는 API와 UI를 함께 배포한다.

지시서의 P0 A1~A10은 PR #19, B1~B19는 이 후속 PR로 구분한다. 범위 밖 P3·닫은 후보·P5 월간 스냅샷 및 파괴적 덮어쓰기 확인 절차는 추가하지 않았다. 평문 JSONB와 Sites 헤더 신뢰 결정 게이트, 공개 가입 차단, 기본 needs_rule는 유지한다.
