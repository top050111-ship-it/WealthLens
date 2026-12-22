# WealthLens 합성 데이터 백업·복구 훈련

**실제 금융정보, 실계정, 연결형 서비스(Neon·Render 포함)는 이 절차에 사용하지 않습니다.** 이 도구는 로컬 합성 PostgreSQL에 한하며 운영 백업, 시점 복구, 사용자별 삭제 보장이나 장애 복구 체계를 대신하지 않습니다. 데이터베이스 이름과 표시는 운영자의 지정일 뿐 데이터에 실제 정보가 없는지를 검사하지 않습니다.

Linux, 비루트 운영자, 백엔드 Python 환경의 `cryptography`, 그리고 같은 PostgreSQL 메이저 버전의 `psql`, `pg_dump`, `pg_restore`, `initdb`, `pg_ctl`, `postgres`가 필요합니다. 복구에는 `/dev/shm` tmpfs와 충분한 빈 공간이 필요합니다. 복구 결과는 폐기되므로 보안 통제된 합성 테스트 머신, 코어 덤프 비활성화 및 스왑 미사용 또는 암호화 환경에서 실행하세요. 외부 호스트 및 임의 복구 대상은 지정할 수 없습니다. PostgreSQL 17.12에서 검증했습니다.

현재 WealthLens 마이그레이션을 적용한 합성 클러스터와 테스트 데이터를 먼저 준비합니다. **실제 데이터베이스를 이름 변경하거나 표시하지 마세요.** 아래 이름과 경로는 예시이고, 클러스터의 실제 *합성 전용* Unix 소켓과 역할로 바꿉니다.

```bash
umask 077
# These two directories must already exist and be private (0700).
# Keep the key and archive on separate protected storage.
PY=backend/.venv/bin/python
TOOL=scripts/synthetic_db_backup.py
KEY=/your/protected-key-directory/wealthlens-drill.key
ARCHIVE=/your/separate-backup-directory/wealthlens-drill.fernet
SOCKET=/your/local-synthetic-postgres-socket

psql -X -w -h "$SOCKET" -U wl_synthetic -d wealthlens_synthetic_lab \
  -v ON_ERROR_STOP=1 \
  -c "COMMENT ON DATABASE wealthlens_synthetic_lab IS 'wealthlens:synthetic-only:v1';"
"$PY" "$TOOL" keygen "$KEY"
"$PY" "$TOOL" backup --synthetic-only --socket-dir "$SOCKET" \
  --user wl_synthetic --database wealthlens_synthetic_lab --key "$KEY" --archive "$ARCHIVE"
"$PY" "$TOOL" verify --key "$KEY" --archive "$ARCHIVE"
"$PY" "$TOOL" restore-drill --key "$KEY" --archive "$ARCHIVE"
```

- `backup`은 읽기 전용 `pg_dump`를 최대 16 MiB 메모리로 읽고, 표준 Fernet 인증 암호화가 완료된 뒤 0600 파일을 신규 생성합니다. 평문 덤프 파일, 표준 출력, 셸 환경 변수로 키나 데이터가 전달되지 않습니다. 아카이브는 인증된 내부 형식 버전을 포함하고 키 없이 무결성을 검증할 수 없습니다. Fernet 토큰에는 생성 시각이 평문 메타데이터로 들어갑니다.
- `verify`는 암호문 인증과 아카이브 목록 해석을 확인합니다. `restore-drill`은 여기에 더해 매번 기본적으로 Unix 소켓만 사용하는 별도 PostgreSQL 클러스터를 tmpfs에 만들고, 비슈퍼유저로 데이터를 복원하여 WealthLens의 스키마 버전·계정·작업공간 테이블과 작업공간 소유자 연결을 확인하며 정상 종료 후 제거합니다. 암호문을 인증하기 전에는 PostgreSQL을 실행하지 않습니다. 외부에서 받은 덤프는 받아들이지 말고, 직접 생성한 드릴 키로 인증한 신뢰된 아카이브만 사용하세요.
- 참고: 클러스터 전체 역할, 권한, 배포 설정, application-level 암호화 키는 이 백업에 포함되지 않습니다. 특별한 역할·확장·DB 버전이 필요한 선택 기능을 쓰는 경우 자동 검증이 실패할 수 있으며, 스키마 호환성·행 수·업무 기능과 별도 애플리케이션 키는 운영 복구 전에 별도 검증해야 합니다.
- 키와 아카이브를 같은 디렉터리·계정·Git 저장소·채팅에 두지 마세요. 분리 보관, 접근제어, 암호화된 별도 복사본과 키 복구 확인이 필요합니다. 키를 잃으면 복구할 수 없고, 유출되면 해당 키로 보호한 과거 아카이브까지 노출될 수 있습니다.
- 새 파일명으로 생성하고 보존 만료 아카이브는 수동 삭제하세요. 파일을 삭제해도 클라우드 스냅샷·복제본, OS 스왑, CoW, 기기 백업에 있는 복사본의 즉시 삭제를 보장하지 않습니다. 중단된 드릴은 남은 `/dev/shm/wl-restore-*` 클러스터 프로세스와 데이터가 없는지 운영자가 확인해야 합니다.
- 운영 전 남은 항목: 소스/복구 대상 분리, 복구 가능한 독립 백업과 키 접근 감사, 운영자 승인·삭제와 보존 정책, 실제 복구 시간/허용 데이터 손실 목표, 정기 복구 훈련, 호스팅 제공자의 시점 복구 및 스냅샷 보존 조건 검증, 암호화 키 회전과 SaaS 운영 접근 설정.

## Unix 소켓을 차단하는 격리 환경

전용 합성 테스트 머신에서만 `backup --loopback --port <local-port> --pgpass-file <owner-only-pgpass>`로 소켓 옵션을 대체할 수 있습니다. Pgpass에는 해당 합성 데이터베이스 전용 자격증명만 담고(0600), 소스 인증은 SCRAM을 요구합니다. `restore-drill --loopback`은 새 무작위 인증정보로 127.0.0.1에만 잠시 열리는 새 클러스터를 사용하며 기존 주소를 받지 않습니다. 외부에서 포트로 접속할 수 있도록 포워딩하지 마세요. 이 호환 경로의 재현 테스트는 `WEALTHLENS_SYNTHETIC_BACKUP_INTEGRATION=1 WEALTHLENS_SYNTHETIC_BACKUP_LOOPBACK=1 backend/.venv/bin/python -m pytest -q tests/test_synthetic_db_backup.py`입니다.
