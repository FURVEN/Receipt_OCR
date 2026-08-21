from sqlmodel import Session, select

from app.db_models import User


def test_regular_user_cannot_access_admin(user_client):
    assert user_client.get("/admin").status_code == 403


def test_admin_can_toggle_user(admin_client, test_engine):
    from tests.conftest import create_user

    user = create_user(test_engine, "toggle@example.com")
    response = admin_client.post(f"/admin/users/{user.id}/toggle-active", follow_redirects=False)
    assert response.status_code == 303
    with Session(test_engine) as session:
        assert session.get(User, user.id).is_active is False


def test_admin_cannot_deactivate_self(admin_client, test_engine):
    with Session(test_engine) as session:
        admin = session.exec(select(User).where(User.email == "admin@example.com")).one()
        admin_id = admin.id
    response = admin_client.post(f"/admin/users/{admin_id}/toggle-active")
    assert response.status_code == 400


def test_deactivated_existing_session_is_invalidated(user_client, test_engine):
    with Session(test_engine) as session:
        user = session.exec(select(User).where(User.email == "user@example.com")).one()
        user.is_active = False
        session.add(user)
        session.commit()
    response = user_client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")
