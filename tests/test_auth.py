from app.config import get_settings
from sqlmodel import Session, select

from app.db_models import User


def test_signup_rejects_wrong_invite(client):
    response = client.post(
        "/signup",
        data={"email": "new@example.com", "password": "password123", "invite_code": "wrong"},
    )
    assert response.status_code == 400
    assert "초대코드" in response.text


def test_signup_then_dashboard(client):
    response = client.post(
        "/signup",
        data={"email": "new@example.com", "password": "password123", "invite_code": get_settings().invite_code},
    )
    assert response.status_code == 200
    assert "내 분석 이력" in response.text


def test_wrong_password_has_generic_message(client, test_engine):
    from tests.conftest import create_user

    create_user(test_engine, "login@example.com")
    response = client.post("/login", data={"email": "login@example.com", "password": "wrong-password"})
    assert response.status_code == 400
    assert "이메일 또는 비밀번호가 올바르지 않습니다" in response.text


def test_duplicate_email(client, test_engine):
    from tests.conftest import create_user

    create_user(test_engine, "duplicate@example.com")
    response = client.post(
        "/signup",
        data={"email": "duplicate@example.com", "password": "password123", "invite_code": get_settings().invite_code},
    )
    assert response.status_code == 400


def test_logout_prevents_dashboard_access(user_client):
    response = user_client.post("/logout", follow_redirects=False)
    assert response.status_code == 303
    response = user_client.get("/dashboard", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/login")


def test_inactive_account_cannot_login(client, test_engine):
    from tests.conftest import create_user

    create_user(test_engine, "inactive@example.com", is_active=False)
    response = client.post("/login", data={"email": "inactive@example.com", "password": "password123"})
    assert response.status_code == 400
    assert "이메일 또는 비밀번호가 올바르지 않습니다" in response.text


def test_password_is_hashed(client, test_engine):
    client.post(
        "/signup",
        data={"email": "hash@example.com", "password": "password123", "invite_code": get_settings().invite_code},
    )
    with Session(test_engine) as session:
        user = session.exec(select(User).where(User.email == "hash@example.com")).one()
        assert user.password_hash != "password123"
        assert user.password_hash.startswith("$2")
