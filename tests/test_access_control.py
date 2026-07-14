from sqlmodel import Session, select

from app.db_models import AnalysisJob, User
from app.services.job_service import create_job


def _create_job(client, raw_text="[영수증]\n비밀상점") -> int:
    response = client.post("/jobs", data={"raw_text": raw_text}, follow_redirects=False)
    assert response.status_code == 303
    return int(response.headers["location"].rsplit("/", 1)[-1])


def test_anonymous_routes_redirect_to_login(client):
    for path in ("/dashboard", "/jobs/new", "/jobs/1"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"].startswith("/login")


def test_other_users_job_routes_are_404(user_client, other_client):
    job_id = _create_job(other_client)
    assert user_client.get(f"/jobs/{job_id}").status_code == 404
    assert user_client.get(f"/jobs/{job_id}/excel").status_code == 404
    assert user_client.post(f"/jobs/{job_id}/delete").status_code == 404


def test_admin_cannot_use_regular_routes_for_other_users_job(admin_client, test_engine):
    with Session(test_engine) as session:
        admin = session.exec(select(User).where(User.email == "admin@example.com")).one()
        other = User(email="viewed@example.com", password_hash="not-used")
        session.add(other)
        session.commit()
        session.refresh(other)
        job = create_job(session, other.id, "[영수증]\n가게")
        job_id = job.id
    assert admin_client.get(f"/jobs/{job_id}").status_code == 404
    assert admin_client.get(f"/jobs/{job_id}/source").status_code == 404
    assert admin_client.get(f"/jobs/{job_id}/excel").status_code == 404
    assert admin_client.post(f"/jobs/{job_id}/delete").status_code == 404

    with Session(test_engine) as session:
        assert session.get(AnalysisJob, job_id) is not None
