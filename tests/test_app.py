import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import ai
from app.auth import COOKIE_NAME, create_access_token, hash_password
from app.database import Base, PROJECT_ROOT, get_database_url, get_db, migrate_database
from app.main import app
from app.models import Issue, User
from app.routes import issue_routes


@pytest.fixture
def client_and_sessions():
    test_engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=test_engine)
    test_sessions = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = test_sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app, follow_redirects=False)
    yield client, test_sessions
    app.dependency_overrides.clear()
    test_engine.dispose()


def add_user(session_factory, role="citizen"):
    db = session_factory()
    user = User(
        name="Test Citizen",
        email=f"{role}@example.com",
        password_hash=hash_password("safe-test-password"),
        role=role,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.close()
    return user.id


def authenticate(client, user_id):
    client.cookies.set(COOKIE_NAME, create_access_token(user_id))


def test_database_url_uses_environment_and_normalizes_postgres(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgres://user:pass@host/db")
    assert get_database_url() == "postgresql://user:pass@host/db"

    monkeypatch.delenv("DATABASE_URL")
    assert get_database_url() == f"sqlite:///{PROJECT_ROOT / 'civictrack.db'}"


def test_migrate_database_adds_missing_columns_safely():
    test_engine = create_engine("sqlite://")
    with test_engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE issues ("
                "id INTEGER PRIMARY KEY, description TEXT NOT NULL, "
                "category TEXT, priority TEXT)"
            )
        )
        connection.execute(
            text("INSERT INTO issues (description, category, priority) VALUES ('Leak', 'Roads', 'Urgent')")
        )

    migrate_database(test_engine)
    migrate_database(test_engine)

    columns = {column["name"] for column in inspect(test_engine).get_columns("issues")}
    assert {"description_en", "ai_reason", "upvotes"} <= columns
    with test_engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT description_en, category, priority, upvotes "
                "FROM issues WHERE id = 1"
            )
        ).one()
    assert tuple(row) == ("Leak", "Road", "High", 0)
    test_engine.dispose()


def issue_form(title="Broken water pipe near the park", **extra):
    return {
        "title": title,
        "description": "Water is leaking onto the road every day.",
        "latitude": "17.400000",
        "longitude": "78.400000",
        "address": "Central Park",
        **extra,
    }


def test_report_requires_authentication(client_and_sessions):
    client, _ = client_and_sessions
    response = client.get("/report")
    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_signup_creates_authenticated_account(client_and_sessions):
    client, session_factory = client_and_sessions
    response = client.post(
        "/signup",
        data={"name": "New Citizen", "email": "new@example.com", "password": "valid-password"},
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/my-issues"
    assert client.cookies.get(COOKIE_NAME)
    db = session_factory()
    assert db.query(User).filter(User.email == "new@example.com").one()
    db.close()


def test_create_issue_saves_gemini_classification_and_translation(
    client_and_sessions, monkeypatch
):
    client, session_factory = client_and_sessions
    authenticate(client, add_user(session_factory))
    report_page = client.get("/report")
    assert report_page.status_code == 200
    assert "Auto-detect (AI)" in report_page.text
    monkeypatch.setattr(
        issue_routes,
        "analyze_issue",
        lambda *args: {
            "category": "Water",
            "priority": "High",
            "reason": "A leaking pipe is causing a road hazard.",
            "description_en": "A pipe is leaking onto the road.",
        },
    )
    response = client.post("/report", data=issue_form())
    assert response.status_code == 303
    db = session_factory()
    issue = db.query(Issue).one()
    assert (issue.category, issue.priority) == ("Water", "High")
    assert issue.description_en == "A pipe is leaking onto the road."
    assert issue.ai_reason
    db.close()

    monkeypatch.setattr(
        issue_routes,
        "analyze_issue",
        lambda title, description, photo, mime_type, selected_category: {
            "category": selected_category,
            "priority": "Low",
            "reason": "The citizen selected the category.",
            "description_en": description,
        },
    )
    manual = client.post(
        "/report",
        data=issue_form(
            "Streetlight outage at the school",
            category="Electricity",
            latitude="17.45",
            longitude="78.45",
        ),
    )
    assert manual.status_code == 303
    db = session_factory()
    manual_issue = db.query(Issue).filter(Issue.title == "Streetlight outage at the school").one()
    assert (manual_issue.category, manual_issue.priority) == ("Electricity", "Low")
    db.close()

    monkeypatch.setattr(ai, "_client", lambda: None)
    monkeypatch.setattr(issue_routes, "analyze_issue", ai.analyze_issue)
    fallback = client.post(
        "/report",
        data=issue_form("Streetlight is out by the library", latitude="17.5", longitude="78.5"),
    )
    assert fallback.status_code == 303
    db = session_factory()
    defaulted_issue = db.query(Issue).filter(Issue.title == "Streetlight is out by the library").one()
    assert (defaulted_issue.category, defaulted_issue.priority) == ("Other", "Normal")
    assert defaulted_issue.description_en == defaulted_issue.description
    db.close()


def test_ai_normalizes_category_and_logs_sanitized_failures(monkeypatch, caplog):
    import json
    import logging
    from types import SimpleNamespace

    responses = [
        json.dumps(
            {
                "category": "  ' wAtEr '  ",
                "priority": "High",
                "reason": "A pipe leak.",
                "description_en": "A pipe is leaking.",
            }
        ),
        json.dumps(
            {
                "priority": "Normal",
                "reason": "The citizen selected a category.",
                "description_en": "A light is out.",
            }
        ),
        json.dumps(
            {
                "category": "unit-test-secret",
                "priority": "High",
                "reason": "Invalid category.",
                "description_en": "A report.",
            }
        ),
    ]

    class FakeModels:
        def generate_content(self, **kwargs):
            return SimpleNamespace(text=responses.pop(0))

    monkeypatch.setenv("GEMINI_API_KEY", "unit-test-secret")
    monkeypatch.setenv("GEMINI_MODEL", "unit-test-model")
    monkeypatch.setattr(ai, "_client", lambda: SimpleNamespace(models=FakeModels()))
    caplog.set_level(logging.ERROR, logger="civictrack.ai")

    detected = ai.analyze_issue("Leaking pipe", "Water is leaking.")
    selected = ai.analyze_issue(
        "Streetlight out", "A light is out.", selected_category="Electricity"
    )
    failed = ai.analyze_issue("Unknown", "Unclear report.")

    assert detected["category"] == "Water"
    assert selected["category"] == "Electricity"
    assert (failed["category"], failed["priority"]) == ("Other", "Normal")
    assert "Unexpected Gemini issue analysis result" in caplog.text
    assert "ValueError" in caplog.text
    assert "unit-test-model" in caplog.text
    assert "[redacted]" in caplog.text
    assert "unit-test-secret" not in caplog.text

    monkeypatch.setattr(ai, "_client", lambda: None)
    fallback = ai.analyze_issue(
        "Water leak", "A water leak.", selected_category="Waste"
    )
    assert (fallback["category"], fallback["priority"]) == ("Waste", "Normal")


def test_duplicate_report_can_be_upvoted_or_submitted_anyway(
    client_and_sessions, monkeypatch
):
    client, session_factory = client_and_sessions
    user_id = add_user(session_factory)
    authenticate(client, user_id)
    db = session_factory()
    similar = Issue(
        title="Existing road damage",
        description="A damaged road needs repair.",
        description_en="A damaged road needs repair.",
        category="Road",
        priority="Normal",
        latitude=17.4,
        longitude=78.4,
        user_id=user_id,
    )
    db.add(similar)
    db.commit()
    db.refresh(similar)
    similar_id = similar.id
    db.close()
    monkeypatch.setattr(
        issue_routes,
        "analyze_issue",
        lambda *args: {
            "category": "Road",
            "priority": "Normal",
            "reason": "Road surface damage was reported.",
            "description_en": "Road damage nearby.",
        },
    )

    duplicate = client.post("/report", data=issue_form())
    assert duplicate.status_code == 200
    assert "Similar issue already reported" in duplicate.text
    assert f"/#issue-{similar_id}" in duplicate.text
    upvote = client.post(f"/issues/{similar_id}/upvote", data={})
    assert upvote.status_code == 303
    db = session_factory()
    db.expire_all()
    assert db.query(Issue).filter(Issue.id == similar_id).one().upvotes == 1
    db.close()

    submitted = client.post("/report", data=issue_form(force_submit="true"))
    assert submitted.status_code == 303
    db = session_factory()
    assert db.query(Issue).count() == 2
    db.close()


def test_admin_can_update_issue_and_request_insights(client_and_sessions, monkeypatch):
    client, session_factory = client_and_sessions
    admin_id = add_user(session_factory, role="admin")
    authenticate(client, admin_id)
    db = session_factory()
    issue = Issue(
        title="Road hazard near school",
        description="A road hazard needs attention.",
        description_en="A road hazard needs attention.",
        category="Road",
        priority="Normal",
        latitude=17.4,
        longitude=78.4,
        user_id=admin_id,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)
    issue_id = issue.id
    db.close()

    dashboard = client.get("/admin")
    assert dashboard.status_code == 200
    assert "Save AI override" in dashboard.text
    status = client.post(f"/admin/issues/{issue_id}/status", data={"status": "Resolved"})
    assert status.status_code == 303
    override = client.post(
        f"/admin/issues/{issue_id}/classification",
        data={"category": "Electricity", "priority": "High"},
    )
    assert override.status_code == 303
    monkeypatch.setattr(issue_routes, "summarize_issues", lambda issues: "Reports cluster near schools.")
    insights = client.post("/admin/insights")
    assert insights.status_code == 200
    assert "Reports cluster near schools." in insights.text

    db = session_factory()
    updated = db.query(Issue).filter(Issue.id == issue_id).one()
    assert (updated.status, updated.category, updated.priority) == (
        "Resolved",
        "Electricity",
        "High",
    )
    db.close()
