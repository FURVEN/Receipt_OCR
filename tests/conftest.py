import json
import os
import secrets
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

os.environ["SECRET_KEY"] = secrets.token_urlsafe(48)
os.environ["INVITE_CODE"] = secrets.token_urlsafe(24)

from app.auth import hash_password
from app.db import get_session
from app.db_models import User
from app.main import app
from app.storage import LocalStorage


@pytest.fixture(scope="session")
def samples() -> list[dict]:
    path = Path(__file__).parent.parent / "samples" / "sample_ocr_texts.json"
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


@pytest.fixture
def test_engine():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)
    yield engine
    SQLModel.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def session(test_engine) -> Generator[Session, None, None]:
    with Session(test_engine) as db_session:
        yield db_session


@pytest.fixture
def client(test_engine, tmp_path) -> Generator[TestClient, None, None]:
    def override_session():
        with Session(test_engine) as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_session
    original_storage = app.state.storage
    app.state.storage = LocalStorage(tmp_path / "storage")
    with TestClient(app) as test_client:
        yield test_client
    app.state.storage = original_storage
    app.dependency_overrides.clear()


def create_user(test_engine, email: str, *, is_admin: bool = False, is_active: bool = True) -> User:
    with Session(test_engine) as db_session:
        user = User(
            email=email,
            password_hash=hash_password("password123"),
            is_admin=is_admin,
            is_active=is_active,
        )
        db_session.add(user)
        db_session.commit()
        db_session.refresh(user)
        return user


@pytest.fixture
def user_client(client, test_engine):
    create_user(test_engine, "user@example.com")
    response = client.post("/login", data={"email": "user@example.com", "password": "password123"})
    assert response.status_code == 200
    return client


@pytest.fixture
def other_client(test_engine, tmp_path):
    def override_session():
        with Session(test_engine) as db_session:
            yield db_session

    app.dependency_overrides[get_session] = override_session
    original_storage = app.state.storage
    app.state.storage = LocalStorage(tmp_path / "storage")
    create_user(test_engine, "other@example.com")
    test_client = TestClient(app)
    response = test_client.post("/login", data={"email": "other@example.com", "password": "password123"})
    assert response.status_code == 200
    yield test_client
    test_client.close()
    app.state.storage = original_storage
    app.dependency_overrides.clear()


@pytest.fixture
def admin_client(client, test_engine):
    create_user(test_engine, "admin@example.com", is_admin=True)
    response = client.post("/login", data={"email": "admin@example.com", "password": "password123"})
    assert response.status_code == 200
    return client
