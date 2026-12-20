# 합성 데모

이 경로는 향후 공개 데모의 안내를 위한 자리다. 공개 데모는 아직 배포하지 않았으며 별도 배포·저장소·접근 권한을 사용해야 한다. 현재 검증은 초대 계정용 FastAPI·PostgreSQL과 Sites Worker의 **합성 환경**에서 수행한다. 운영 Sites/D1, 실제 계정·금융 자료는 사용하지 않는다.

## 시드 초안

가상의 `데모 사용자 A`가 예시 현금성 자산을 `비상금` 버킷에, 예시 장기 자산을 `장기 목표` 버킷에 둔다. 저널에는 가상의 판단 근거와 변경 조건을 한 건 기록한다. 실제 종목·기관·계좌 식별자와 사용자 내보내기 파일은 시드에서 제외한다.

장부 v1 계약은 구현돼 있다. 합성 계좌·자산·부채·예적금·저널 예제는 [PostgreSQL 통합 테스트](../backend/tests/test_hosted.py), 최대 규모 백업은 [공유 브라우저 fixture](../tests/fixtures/maxLedger.mjs)와 [서버 크기 검증](../backend/tests/max_ledger.py)에 있다. 고정 기대값을 테스트에서 확인하며 별도의 공개 데모 시드 투입기는 아직 없다.

[은퇴 예시 포트폴리오](../frontend/fixtures/synthetic-manual.json)와 [월별 수익률 예제](../frontend/fixtures/synthetic-monthly-returns-v1.json)도 합성 자료다. 세제 테스트의 작은 숫자는 기능 검증용으로 실제 세율·법적 한도를 뜻하지 않는다. 실제 규칙 카탈로그는 별도 법령 대조가 필요하다.

[호스팅 E2E 한 명령 블록](../docs/hosted.md#합성-호스팅-e2e와-ci)은 새 임시 DB·API·전망 워커·초대 코드를 자동 준비하고 끝나면 정리한다. 장부·전망은 서버 평문 JSONB이며 은퇴 보관함만 브라우저 암호화한다. 공개 범위와 저장 암호화·Sites 헤더 신뢰·백업/파기는 [공개 전 체크리스트](../docs/pre-public-checklist.md)의 결정 게이트다.
