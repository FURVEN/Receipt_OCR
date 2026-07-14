from sqlmodel import Session, select

from app.db_models import AuditEvent, User


class UserManagementError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _lock_admin(session: Session, admin: User) -> User:
    locked = session.exec(
        select(User)
        .where(User.id == admin.id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if locked is None or not locked.is_active or not locked.is_admin:
        raise UserManagementError("ADMIN_REQUIRED", "관리자 권한이 필요합니다")
    return locked


def toggle_user_active(session: Session, target_user_id: int, admin: User) -> User:
    admin = _lock_admin(session, admin)
    if target_user_id == admin.id:
        raise UserManagementError("SELF_DEACTIVATION_FORBIDDEN", "자기 자신은 비활성화할 수 없습니다")
    user = session.exec(
        select(User)
        .where(User.id == target_user_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if user is None:
        raise UserManagementError("USER_NOT_FOUND", "사용자를 찾을 수 없습니다")
    before = "active" if user.is_active else "inactive"
    user.is_active = not user.is_active
    after = "active" if user.is_active else "inactive"
    session.add(user)
    session.add(
        AuditEvent(
            actor_user_id=int(admin.id),
            action=f"user.{after}",
            subject_type="user",
            subject_id=int(user.id),
            before_state=before,
            after_state=after,
        )
    )
    session.commit()
    return user


def toggle_approver_role(session: Session, target_user_id: int, admin: User) -> User:
    admin = _lock_admin(session, admin)
    if target_user_id == admin.id:
        raise UserManagementError(
            "SELF_ROLE_CHANGE_FORBIDDEN",
            "관리자 본인에게 승인자 권한을 부여할 수 없습니다",
        )
    user = session.exec(
        select(User)
        .where(User.id == target_user_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    ).one_or_none()
    if user is None:
        raise UserManagementError("USER_NOT_FOUND", "사용자를 찾을 수 없습니다")
    if user.is_admin and not user.is_approver:
        raise UserManagementError(
            "ADMIN_APPROVER_SEPARATION",
            "관리자 계정에는 승인자 권한을 부여할 수 없습니다",
        )
    if not user.is_active and not user.is_approver:
        raise UserManagementError("USER_INACTIVE", "비활성 계정에는 승인자 권한을 부여할 수 없습니다")
    before = "approver" if user.is_approver else "user"
    user.is_approver = not user.is_approver
    after = "approver" if user.is_approver else "user"
    session.add(user)
    session.add(
        AuditEvent(
            actor_user_id=int(admin.id),
            action="user.approver_granted" if user.is_approver else "user.approver_revoked",
            subject_type="user",
            subject_id=int(user.id),
            before_state=before,
            after_state=after,
        )
    )
    session.commit()
    return user
