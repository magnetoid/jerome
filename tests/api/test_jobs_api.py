import pytest

from jerome.api.deps import get_registry


@pytest.fixture(autouse=True)
def _registry_override(client, registry):
    client.app.dependency_overrides[get_registry] = lambda: registry


def test_estimate(client, auth, book_3_chapters):
    r = client.post(f"/v1/books/{book_3_chapters.id}/estimate", json={}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["chunks"] == 3
    assert isinstance(body["total"]["high"], str)
    assert body["per_pass"]["languagetool"] == {"low": "0", "high": "0"}


def test_create_job_requires_max_cost_422(client, auth, book):
    r = client.post(f"/v1/books/{book.id}/jobs", json={"type": "proofread"}, headers=auth)
    assert r.status_code == 422
    r = client.post(
        f"/v1/books/{book.id}/jobs", json={"type": "proofread", "max_cost": 0}, headers=auth
    )
    assert r.status_code == 422
    r = client.post(
        f"/v1/books/{book.id}/jobs",
        json={"type": "proofread", "max_cost": 1, "passes": []},
        headers=auth,
    )
    assert r.status_code == 422


def test_create_job_409_when_active(client, auth, book):
    body = {"type": "proofread", "max_cost": "1.5"}
    first = client.post(f"/v1/books/{book.id}/jobs", json=body, headers=auth)
    assert first.status_code == 201
    assert first.json()["max_cost"] == "1.5000"
    assert client.post(f"/v1/books/{book.id}/jobs", json=body, headers=auth).status_code == 409


def test_create_job_404_unknown_book(client, auth):
    r = client.post(
        "/v1/books/999999/jobs", json={"type": "proofread", "max_cost": 1}, headers=auth
    )
    assert r.status_code == 404


def test_get_job_progress(client, auth, book_3_chapters):
    created = client.post(
        f"/v1/books/{book_3_chapters.id}/jobs",
        json={"type": "proofread", "max_cost": 5},
        headers=auth,
    ).json()
    r = client.get(f"/v1/jobs/{created['id']}", headers=auth)
    assert r.status_code == 200
    job = r.json()
    assert job["status"] == "queued" and job["type"] == "proofread"
    assert job["book_id"] == book_3_chapters.id
    assert job["cost_actual"] == "0.0000" and job["stats"] == {}
    assert job["passes"] == ["languagetool", "ai", "consistency"]
    assert {"id", "chapter_ids", "estimate", "callback_url", "created_at", "finished_at"} <= set(
        job
    )
    tasks = job["tasks"]
    assert [t["kind"] for t in tasks] == ["chapter"] * 3 + ["consistency"]
    assert tasks[0]["chunks_total"] == 1 and tasks[0]["chunks_done"] == 0
    assert tasks[0]["chapter_id"] is not None and tasks[0]["attempts"] == 0
    assert tasks[0]["error"] is None and tasks[0]["status"] == "queued"
    assert tasks[3]["chapter_id"] is None
    assert client.get("/v1/jobs/999999", headers=auth).status_code == 404


def test_cancel_and_resume(client, auth, book):
    job = client.post(
        f"/v1/books/{book.id}/jobs", json={"type": "proofread", "max_cost": 1}, headers=auth
    ).json()
    c = client.post(f"/v1/jobs/{job['id']}/cancel", headers=auth)
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    assert client.post(f"/v1/jobs/{job['id']}/cancel", headers=auth).status_code == 409
    r = client.post(f"/v1/jobs/{job['id']}/resume", json={"max_cost": 10}, headers=auth)
    assert r.status_code == 200
    assert r.json()["status"] == "queued" and r.json()["max_cost"] == "10.0000"
    assert client.post(f"/v1/jobs/{job['id']}/resume", headers=auth).status_code == 409


def test_jobs_require_auth(client, book):
    assert client.get("/v1/jobs/1").status_code == 401


@pytest.mark.parametrize(
    "url", ["ftp://hook.test/x", "javascript:alert(1)", "http://", "hook.test/cb", "file:///etc/x"]
)
def test_callback_url_must_be_http_with_a_host(client, auth, book, url):
    body = {"type": "proofread", "max_cost": "1", "callback_url": url}
    assert client.post(f"/v1/books/{book.id}/jobs", json=body, headers=auth).status_code == 422


@pytest.mark.parametrize("url", ["http://localhost:9000/hook", "https://10.0.0.5/cb"])
def test_callback_url_allows_private_hosts(client, auth, book, url):
    body = {"type": "proofread", "max_cost": "1", "callback_url": url}
    assert client.post(f"/v1/books/{book.id}/jobs", json=body, headers=auth).status_code == 201


def test_unknown_model_price_is_422_naming_the_model(client, auth, book_3_chapters, test_settings):
    from jerome.models import FakeProvider, Registry

    settings = test_settings.model_copy(
        update={"models": {"ai": {"provider": "fake", "model": "mystery-model"}}}
    )
    unpriced = Registry(settings, {"fake": FakeProvider([])})
    client.app.dependency_overrides[get_registry] = lambda: unpriced
    r = client.post(f"/v1/books/{book_3_chapters.id}/estimate", json={}, headers=auth)
    assert r.status_code == 422 and "mystery-model" in r.json()["detail"]


def test_create_job_with_empty_chapter_list_422(client, auth, book):
    r = client.post(
        f"/v1/books/{book.id}/jobs",
        json={"type": "proofread", "max_cost": 1, "chapters": []},
        headers=auth,
    )
    assert r.status_code == 422


def test_book_jobs_listed_newest_first(client, auth, book, session):
    from jerome.orm import Job

    url = f"/v1/books/{book.id}/jobs"
    assert client.get(url, headers=auth).json() == []
    ids = []
    for _ in range(3):
        j = Job(book_id=book.id, type="proofread", status="completed", passes=[], max_cost=1)
        session.add(j)
        session.flush()
        ids.append(j.id)
    r = client.get(url, headers=auth)
    assert r.status_code == 200
    assert [j["id"] for j in r.json()] == ids[::-1]
    assert {"status", "tasks", "cost_actual"} <= set(r.json()[0])
    assert client.get("/v1/books/999999/jobs", headers=auth).status_code == 404
    assert client.get(url).status_code == 401


@pytest.fixture
def translated_id(client, session, tmp_storage, test_settings):
    from jerome.core.translation import import_for_translation
    from jerome.models import FakeProvider
    from tests.fixtures.docx_builders import make_docx
    from tests.fixtures.translation import registry_for

    reg = registry_for(test_settings, FakeProvider([], token_count=1000))
    client.app.dependency_overrides[get_registry] = lambda: reg
    book = import_for_translation(
        session,
        tmp_storage,
        filename="b.docx",
        data=make_docx(["The Warden spoke.", "Mira stayed."]),
        source_variant="en-GB",
        target_variant="de-DE",
    )
    return book.id


def test_estimate_glossary(client, auth, translated_id):
    r = client.post(f"/v1/books/{translated_id}/estimate", json={"type": "glossary"}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert body["chunks"] == 1 and set(body["per_pass"]) == {"glossary"}


def test_create_glossary_job(client, auth, translated_id):
    r = client.post(
        f"/v1/books/{translated_id}/jobs",
        json={"type": "glossary", "max_cost": "2"},
        headers=auth,
    )
    assert r.status_code == 201
    job = r.json()
    assert (job["type"], job["status"], job["passes"]) == ("glossary", "queued", ["glossary"])
    assert job["book_id"] == translated_id
    (task,) = job["tasks"]
    assert task["kind"] == "chapter" and task["chunks_total"] == 1
    assert client.get(f"/v1/jobs/{job['id']}", headers=auth).json() == job
    again = client.post(
        f"/v1/books/{translated_id}/jobs",
        json={"type": "glossary", "max_cost": "2"},
        headers=auth,
    )
    assert again.status_code == 409


def test_create_glossary_job_on_a_full_glossary_is_409(client, auth, session, translated_id):
    from jerome.core.glossary import MAX_TERMS, add_suggestions
    from jerome.translate.glossary import ProposedTerm

    filler = [ProposedTerm(f"Term {i}", f"Begriff {i}", "term", None) for i in range(MAX_TERMS)]
    add_suggestions(session, translated_id, filler, actor="ann")
    r = client.post(
        f"/v1/books/{translated_id}/jobs",
        json={"type": "glossary", "max_cost": "2"},
        headers=auth,
    )
    assert r.status_code == 409
    assert r.json()["detail"] == "the glossary already holds 500 terms, the most a book can have"


def test_create_glossary_job_requires_max_cost_422(client, auth, translated_id):
    for body in ({"type": "glossary"}, {"type": "glossary", "max_cost": 0}):
        r = client.post(f"/v1/books/{translated_id}/jobs", json=body, headers=auth)
        assert r.status_code == 422
        # only max_cost is at fault: "glossary" is an accepted type
        assert {tuple(e["loc"]) for e in r.json()["detail"]} == {("body", "max_cost")}


def test_glossary_job_on_a_proofread_book_is_409(client, auth, book):
    r = client.post(
        f"/v1/books/{book.id}/jobs", json={"type": "glossary", "max_cost": 1}, headers=auth
    )
    assert r.status_code == 409
