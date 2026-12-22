# WealthLens 무료 테스트 배포 준비 패키지
기준: WealthLens main PR #39·#40 반영. 기존 Sites와 무관한 별도 무료 테스트 서비스. 실금융·개인정보 입력 금지. 초대 테스트 계정만 가상 데이터로 체험.

## 왜 Render + Neon인가
- [GitHub Pages](https://docs.github.com/en/pages/getting-started-with-github-pages/creating-a-github-pages-site)는 정적 파일만 제공한다.
- [Render 무료 Web Service](https://render.com/docs/free)는 15분 유휴 시 잠들며 별도 무료 백그라운드 워커와 영구 운영 DB를 전제로 할 수 없다. 이 구성은 하나의 무료 웹 컨테이너에서 기존 Python 웹과 전망 워커를 함께 실행한다.
- 기존 코드의 원격 PostgreSQL은 sslmode=verify-full 필수다. [Render 내부 DB](https://render.com/docs/postgresql-creating-connecting#internal-connections)는 자체 서명 인증서로 verify-full을 지원하지 않는다. 검증을 약화시키지 않기 위해 [Neon 무료 PostgreSQL](https://neon.com/docs/introduction/plans)과 [서버 인증서·호스트 검증](https://neon.com/docs/connect/connect-securely)을 후보로 잡았다. 최초 배포에서 verify-full 연결과 마이그레이션을 확인했다.
- Neon 무료 사용량은 바뀔 수 있다. 서비스가 깨어 있는 동안 전망 워커가 DB를 폴링하므로 테스트만 짧게 하고 항상 켜두는 ping/heartbeat를 금지한다. 무료 요금제와 자동 업그레이드/초과 이용 설정을 먼저 확인한다. 과금이나 유료 변경은 사용자의 별도 승인 없이는 하지 않는다.

## 적용 (새 테스트 브랜치에서만)
1. 저장소의 최신 HEAD를 확인하고 이 패키지의 Dockerfile.free-test, Dockerfile.free-test.dockerignore, render-free-test.yaml, deploy/ 파일을 별도 브랜치에 복사한다. 기존 Sites 소스, D1, 운영 DB, main에는 쓰지 말 것.
2. 무료 DB 프로젝트를 별도로 생성할 수 있는지 확인한다. 데이터베이스 이름을 `wealthlens_synthetic_preview`로 지정하고 전용 강력한 자격증명을 사용한다. 기존 DB 연결 문자열 사용 금지. Neon의 직접 연결 문자열을 사용하며 `sslmode=verify-full`을 지정한다. 표준 CA를 인식하지 못하거나 인증서 검증이 실패하면 배포를 중지한다. sslmode=require/disable 등으로 약화하지 않는다.
3. Render Blueprint 등록 시 이 브랜치와 커스텀 경로 `render-free-test.yaml`을 다르게 지정하고 무료 플랜만 선택한다. GitHub/Neon/Render 계정 연결은 사용자 승인 단계. 자동 배포는 꺼진다. 서비스 URL은 공개 인터넷에서 라우팅될 수 있지만 접속은 별도 공통 암호 웹 페이지(HTTPS 전용 서명 쿠키, 8시간) + WealthLens 초대 가입으로 제한한다. 기존 HTTP Basic은 명시적으로 인증하는 API 테스트에서만 사용할 수 있다. 무초대 상태에서 /demo·API·파일 화면 접근을 막는다.
4. Render 대시보드 비밀 환경변수 세 곳에 직접 입력한다.
   - WEALTHLENS_HOSTED_DATABASE_URL: 위 합성 전용 DB의 verify-full DSN
   - WEALTHLENS_TEST_GATE_PASSWORD: 독립적으로 생성한 24자 이상 무작위 비밀
   - WEALTHLENS_TEST_INVITE_CODE: 독립적으로 생성한 정확히 43자 URL-safe 일회용 코드 (`secrets.token_urlsafe(32)`)
   비밀값을 코드·채팅·스크린샷·로그·GitHub에 넣지 않는다. 로컬 Python에서 `python -c 'import secrets; print(secrets.token_urlsafe(32))'`를 각각 별도로 실행하여 비밀값 두 개를 직접 생성할 수 있다. 안전한 비밀번호 관리자에 보관한다.
5. 최초 시작 시 마이그레이션은 위 이름의 새 DB만 대상으로 하며 가상 이메일 preview@example.org에 한해 초대 코드의 해시(24시간)를 저장한다. 시작 스크립트가 기존 계정을 덮어쓰지 않는다. 첫 화면에서 공통 접근 암호만 입력한 뒤 앱의 초대 코드 사용으로 가상 계정 암호를 설정한다. 실사용자의 메일·계좌·재무 데이터 금지. 첫 활성화 후 기존 계정이 있으면 시작 스크립트는 초대 코드 비밀을 요구하지 않는다. 만료한 초대 코드는 재사용하지 않으며 새 발급을 명시적으로 진행한다.
6. 공식 배포 검증: 첫 화면 HTTPS, 인증 없는 브라우저 /·/demo는 접근 암호 화면으로 이동, API는 401 또는 내장 브라우저용 403 (Basic 팝업 방지), gate 통과 후 초대 없는 계정 거절, 합성 계정만 가입, 장부 저장/다시 열기, 2,000경로 전망 완료, 서비스 재시작 후 작업과 장부 재조회, 비밀이 로그에 남지 않음, 다른 계정 데이터 접근 거절, 실제 렌더 메모리·DB 사용량 확인. 사용량 한도에 접근하거나 무료 플랜이 바뀌면 중단한다.

## 검증 범위
- Gate 단위 테스트 14개(잘못된 암호·만료·변조·중복·교차 출처 차단, 보안 플래그와 전달 제거, 브라우저 팝업 방지). 실제 앱에서 첫 인증만으로 장부 접근이 401로 차단되는 것도 검증했다.
- Python 파일 구문 컴파일, YAML 파싱/무료 플랜 및 수동 배포 설정 확인.
- 기존 동일 기준 코드의 합성 로컬 프리뷰에서 초대 로그인, 전체 메뉴, 2,000 경로 전망 결과까지 확인함.
- 최초 무료 배포 및 DB 연결·합성 장부 저장·다자산 전망을 확인했다. 변경된 버전은 재배포 후 새로 검증하며 운영 보안 인증을 주장하지 않는다. 이 테스트를 실제 데이터 저장이나 일반 가입 용도로 전환하려면 별도의 암호화·백업·프록시·계정 정책 보안 검증과 승인이 필요하다.

## 2026-12-22 합성 세제 검토
기본은 2024년 합성 ISA·연금 예제 또는 `WEALTHLENS_VERIFIED_TAX_REVIEW=1`로 2026년 12월 3~31일의 공식 근거 확인된 일반형 ISA·연금저축/IRP 독립 검토 예제를 사용할 수 있다. 어느 모드에서도 실제 재무 자료를 입력하지 않는다. 검증된 예제는 적용 범위 확인을 요구하고 다른 연도나 특례는 계산하지 않는다. 통합 전망 워커와 실제 운영 세제 카탈로그에는 전달하지 않는다.

## 관리자 계정
`WEALTHLENS_HOSTED_INVITE_ADMIN_ACCOUNT_ID`는 운영자가 확인한 기존 계정 UUID에만 설정한다. 계정 이메일을 변경해도 UID와 데이터는 유지된다. 설정 후 기존 가상 초대 코드로 신규 계정을 자동 발행하지 않는다. 관리자 화면에서 필요한 사람에게만 일회용 초대 또는 이메일 변경 코드를 직접 전달한다.

## 내장 브라우저의 로그인 응답 시간
브라우저는 공통 접근 암호 화면을 사용하고, 앱 계정 로그인·초대·복구·초기 세션 확인은 35초까지 기다린다. 그 밖의 요청은 기존 12초이며 쓰기 요청을 자동 재실행하지 않는다.
