def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_redirects_anonymous_to_login(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_index_redirects_authenticated_to_dashboard(user_client):
    response = user_client.get("/", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/dashboard"


def test_login_page(client):
    response = client.get("/login")
    assert response.status_code == 200
    assert "로그인" in response.text


def test_signup_page(client):
    response = client.get("/signup")
    assert response.status_code == 200
    assert "초대코드" in response.text


def test_new_job_has_five_samples(user_client, samples):
    response = user_client.get("/jobs/new")
    assert response.status_code == 200
    for sample in samples:
        assert sample["name"] in response.text


def test_sample_query_populates_textarea(user_client):
    response = user_client.get("/jobs/new?sample=sample_001")
    assert "스타벅스 강남점" in response.text


def test_unknown_job_returns_404(user_client):
    assert user_client.get("/jobs/999999").status_code == 404
