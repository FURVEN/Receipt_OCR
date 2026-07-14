# Security / Design Change Gate

소형 Private Beta의 큰 변경(인증·업로드·Provider·DB·배포·화면)을 시작할 때와 끝낼 때 확인한다. 체크되지 않은 항목은 PR을 Draft로 유지하고 이유를 기록한다.

## 변경 전

- [ ] 변경 범위와 Phase 티켓을 한 문장으로 정의했다.
- [ ] 입력 경계, 권한 주체, 저장 위치, 외부 호출, 실패 시 상태를 그렸다.
- [ ] 개인정보·API 키·원문·base64가 로그와 오류 화면으로 새지 않는지 확인했다.
- [ ] DB 스키마 변경이면 backward-compatible Alembic 계획이 있다.
- [ ] 모바일 360px, 데스크톱 1440px, 키보드만 사용하는 흐름을 영향 범위로 잡았다.

## 구현 후 보안

- [ ] 인증·소유권·CSRF가 모든 상태 변경 요청에 적용된다.
- [ ] 업로드는 허용 확장자, 크기, 파일 시그니처, 인코딩을 검증한다.
- [ ] 외부 Provider URL·timeout·자격증명이 설정에서만 오고 사용자 입력으로 결정되지 않는다.
- [ ] 실패 응답은 안전한 공통 메시지이며 내부 예외·원문·키를 포함하지 않는다.
- [ ] 보안 헤더, Secure/HttpOnly/SameSite 세션, 운영 설정 fail-fast를 확인했다.
- [ ] 삭제 실패 시 DB와 Storage의 상태가 추적 가능하고 고아 개인정보를 숨기지 않는다.
- [ ] 승인 대상은 불변 Revision hash에 결합되고 요청자 본인 승인이 차단된다.
- [ ] 외부 전송은 승인·검증·누락·fallback gate와 멱등키를 통과하며 결과 불명은 reconciliation 상태로 남는다.
- [ ] 감사 이벤트는 append-only이며 원문·전표 전체 JSON·이미지·비밀정보를 포함하지 않는다.

## 구현 후 디자인/접근성

- [ ] Provider 상태와 Mock/실서비스 여부를 사실대로 표시한다.
- [ ] 완료·처리 중·실패·확인 필요·빈 상태·한도 초과 화면이 모두 있다.
- [ ] 핵심 결과는 카드/표로 먼저 보여주고 원문/JSON은 접을 수 있다.
- [ ] `<main>` skip link, 명시적 label, `aria-live`, focus-visible, 표 caption/scope가 있다.
- [ ] 표·헤더·폼이 360/390/768/1024/1440px에서 넘치지 않는다.
- [ ] 삭제·비활성화·외부 전송은 사용자가 의도를 확인할 수 있다.

## 검증 및 버전 관리

- [ ] `pytest -q`, `compileall`, `git diff --check`가 통과한다.
- [ ] 네트워크 없는 Provider fake 테스트와 Alembic head 테스트가 통과한다.
- [ ] Docker build와 `/health`·`/ready`를 확인했다.
- [ ] 보안·디자인 검토를 별도 커밋 또는 PR 본문에 요약했다.
- [ ] 큰 작업마다 의미 있는 커밋을 만들고 Draft PR로 푸시했다.

## 2026-07-14 Phase 3–4 변경 기록

- [x] 승인 Snapshot 전체 해시, 요청자/승인자/관리자 역할 분리, self-approval 및 reviewer 범위 제한
- [x] 승인 요청·원본 다운로드·모의 검증 직전 Storage 원본 digest 재검증과 LocalStorage atomic replace
- [x] CSRF·소유권·404 은닉·승인 Job 삭제 차단·durable 삭제 tombstone 회귀 테스트
- [x] Dashboard·승인 목록 GET 읽기 전용 보장, stale 복구는 CSRF 보호 관리자 POST/운영 CLI로만 실행
- [x] ORM + SQLite/Postgres trigger append-only 보호와 safe audit metadata
- [x] stale Job/Dispatch/Delete 수동 복구, late result overwrite 차단, 외부 자동 재전송 금지
- [x] dry-run을 `앱 내부 모의 검증·외부 시스템 미전송`으로 명확히 표시하고 차단 사유를 선제 노출
- [x] 정적 UX/접근성 감사: 승인 검토 동선, 반복 동작 accessible name, 모바일 overflow, 제출 중복 방지 반영
- [x] SQLite 전체 회귀·compileall·diff check 및 CI Postgres/컨테이너 gate 구성
- [x] 실제 브라우저 360/1440 회귀: 가입→분석→승인 요청→권한 부여→승인→dry-run 완주, 본문 overflow·표 내부 스크롤·44px 확인 라벨·콘솔 오류 0건 확인
- [x] 로컬 Docker Desktop daemon은 미실행이었으나 PR #5 GitHub Actions container gate에서 실제 image build·migration·`/health`·`/ready` 통과

## 2026-07-15 Phase 5 변경 기록

- [x] 삭제 불변 사용량 원장, 동일 Job unique, ORM+SQLite/Postgres append-only trigger와 기존 Job backfill
- [x] 관리자 운영 Snapshot과 감사 조회는 고정 집계·50건 id cursor·허용 메타데이터만 사용하고 GET에서 상태를 변경하지 않음
- [x] 공개 `/ready`는 내부 Runtime을 숨기고 상세 상태는 관리자 화면과 안전한 preflight code로 분리
- [x] 보존 정리는 기본 비활성, 관리자+CSRF+정확한 확인 문구, 서버 정책 재조회, Job lock 안 Revision 재검증 적용
- [x] Storage 부분 실패 tombstone·후속 복구, batch 상한, 승인 Revision 영구 제외, actor/reason 감사 기록 검증
- [x] DB pool/connect timeout과 S3 작업당 45초 retry 예산, UUID readiness probe와 bucket readiness+Storage R/W/D preflight 적용
- [x] `/ready` Storage probe 전에 DB connection 반환, Content-Length 없는 실제 ASGI body도 누적 크기 제한
- [x] SQLite/Postgres migration drift·deep preflight와 실제 컨테이너 `/health`·`/ready` CI gate 구성
- [x] 운영과 동일 이미지·DB·Storage Secret을 쓰는 제한시간 5분 Cloud Run preflight Job 절차 문서화
- [x] 실제 브라우저 360/1440 관리자 운영·감사·보존 화면 회귀: 본문 overflow 없음, 조치 지표 모바일 우선 배치, 위험/경고·잔존 메타데이터 안내 확인
- [x] CP949 `.txt`도 저장 원본 bytes digest로 다운로드·승인 무결성을 검증하고 승인함 50건 렌더를 고정 수 DB 조회로 제한
- [x] preflight에서 Job 대비 UsageEvent 누락과 origin/always 이외 Postgres trigger를 fail 처리해 구버전 롤백·trigger 오설정을 차단
- [x] 런타임 이미지는 app/alembic/scripts/samples allowlist만 복사하고 비루트 `/app/data` 쓰기와 개발 대화·지침 파일 미포함을 CI에서 검증
- [x] GitHub Actions, Python base image, Postgres CI image를 검증한 commit/digest로 고정
- [x] 실제 Provider와 동일한 preflight 설정·숫자 Secret 버전, 전용 서비스 계정, 동일 image digest, no-traffic candidate 확인 후 traffic 전환 절차 문서화
- [x] 로컬 Docker Desktop daemon은 미실행이었으나 PR #5 GitHub Actions container gate에서 최소 image·비루트 data 쓰기·migration·preflight·runtime smoke 통과
