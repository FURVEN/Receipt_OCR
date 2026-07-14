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
- [ ] 로컬 Docker 스모크 — Docker Desktop daemon 미실행으로 미확인, GitHub Actions container build gate로 대체
