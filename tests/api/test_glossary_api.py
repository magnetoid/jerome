"""A translated book's glossary over REST."""

import pytest

from jerome.api.deps import get_registry
from jerome.core.translation import import_for_translation
from jerome.models import FakeProvider
from jerome.orm import Book
from tests.fixtures.docx_builders import make_docx
from tests.fixtures.translation import registry_for

DOCX = make_docx(["The Warden spoke.", "Nothing here.", "The Warden left."])
TERM = {"source": "Warden", "target": "Hüter"}


class Translator:
    """A translation service such as DeepL: it cannot answer a prompt."""

    name = "fake"
    local = False

    def translate_texts(self, texts, source_lang, target_lang, keep=()):
        raise AssertionError("not called")

    def count_tokens(self, *, model, system, user):
        return None


@pytest.fixture(autouse=True)
def _registry_override(client, test_settings):
    reg = registry_for(test_settings, FakeProvider([], token_count=1000), ai=True)
    client.app.dependency_overrides[get_registry] = lambda: reg


def make_book(session, tmp_storage, data=DOCX) -> int:
    book = import_for_translation(
        session,
        tmp_storage,
        filename="b.docx",
        data=data,
        source_variant="en-GB",
        target_variant="de-DE",
    )
    return book.id


@pytest.fixture
def tid(session, tmp_storage) -> int:
    return make_book(session, tmp_storage)


def add(client, auth, tid, **body):
    return client.post(f"/v1/books/{tid}/glossary/terms", json={**TERM, **body}, headers=auth)


def test_empty_glossary(client, auth, tid):
    r = client.get(f"/v1/books/{tid}/glossary", headers=auth)
    assert r.status_code == 200
    assert r.json() == {
        "terms": [],
        "active": 0,
        "suggested": 0,
        "limit": 500,
        "translation_service": False,
    }


def test_add_term_then_get(client, auth, tid):
    r = add(client, auth, tid, note="the title", kind="title")
    assert r.status_code == 201
    term = r.json()
    assert set(term) == {
        "id",
        "book_id",
        "source",
        "target",
        "note",
        "kind",
        "status",
        "origin",
        "occurrences",
        "created_at",
        "updated_at",
    }
    assert (term["book_id"], term["source"], term["target"]) == (tid, "Warden", "Hüter")
    assert (term["note"], term["kind"], term["status"], term["origin"]) == (
        "the title",
        "title",
        "active",
        "manual",
    )
    assert term["occurrences"] == 2
    got = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert got["terms"] == [term]
    assert (got["active"], got["suggested"]) == (1, 0)


def test_add_defaults_to_kind_term_without_note(client, auth, tid):
    term = add(client, auth, tid).json()
    assert (term["kind"], term["note"]) == ("term", None)


def test_duplicate_source_is_409_on_post(client, auth, tid):
    assert add(client, auth, tid).status_code == 201
    assert add(client, auth, tid, target="Wächter").status_code == 409


def test_duplicate_source_is_409_on_patch(client, auth, tid):
    add(client, auth, tid)
    other = add(client, auth, tid, source="Mira", target="Mira").json()
    r = client.patch(f"/v1/glossary-terms/{other['id']}", json={"source": "Warden"}, headers=auth)
    assert r.status_code == 409


def test_bad_kind_is_422(client, auth, tid):
    assert add(client, auth, tid, kind="animal").status_code == 422
    term = add(client, auth, tid).json()
    r = client.patch(f"/v1/glossary-terms/{term['id']}", json={"kind": "animal"}, headers=auth)
    assert r.status_code == 422


def test_empty_source_is_422(client, auth, tid):
    assert add(client, auth, tid, source="  ").status_code == 422


def test_patch_changes_the_fields_sent(client, auth, tid):
    term = add(client, auth, tid, note="keep me").json()
    r = client.patch(f"/v1/glossary-terms/{term['id']}", json={"target": "Wächter"}, headers=auth)
    assert r.status_code == 200
    body = r.json()
    assert (body["target"], body["note"], body["source"]) == ("Wächter", "keep me", "Warden")
    assert body["occurrences"] == 2


def test_patch_note_null_clears_and_absent_keeps(client, auth, tid):
    term = add(client, auth, tid, note="keep me").json()
    url = f"/v1/glossary-terms/{term['id']}"
    assert client.patch(url, json={"kind": "title"}, headers=auth).json()["note"] == "keep me"
    assert client.patch(url, json={"note": None}, headers=auth).json()["note"] is None


def test_patch_null_source_is_422(client, auth, tid):
    term = add(client, auth, tid).json()
    r = client.patch(f"/v1/glossary-terms/{term['id']}", json={"source": None}, headers=auth)
    assert r.status_code == 422


def test_patch_unknown_term_is_404(client, auth):
    r = client.patch("/v1/glossary-terms/999999", json={"target": "x"}, headers=auth)
    assert r.status_code == 404
    assert r.json()["detail"] == "glossary term 999999 not found"


def test_delete_term(client, auth, tid):
    term = add(client, auth, tid).json()
    r = client.delete(f"/v1/glossary-terms/{term['id']}", headers=auth)
    assert r.status_code == 204 and r.content == b""
    assert client.get(f"/v1/books/{tid}/glossary", headers=auth).json()["terms"] == []
    assert client.delete(f"/v1/glossary-terms/{term['id']}", headers=auth).status_code == 404


def test_accept_all_and_patch_status(client, auth, session, tid):
    from jerome.core.glossary import add_suggestions
    from jerome.translate.glossary import ProposedTerm

    add_suggestions(
        session,
        tid,
        [
            ProposedTerm("Warden", "Hüter", "title", None),
            ProposedTerm("Mira", "Mira", "person", None),
            ProposedTerm("Hall", "Halle", "place", None),
        ],
        actor="ann",
    )
    got = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert (got["active"], got["suggested"]) == (0, 3)
    assert {t["origin"] for t in got["terms"]} == {"ai"}
    first = got["terms"][0]
    r = client.patch(f"/v1/glossary-terms/{first['id']}", json={"status": "active"}, headers=auth)
    assert r.json()["status"] == "active"
    assert client.post(f"/v1/books/{tid}/glossary/accept-all", headers=auth).json() == {
        "accepted": 2
    }
    got = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert (got["active"], got["suggested"]) == (3, 0)


def test_patch_status_suggested_is_422(client, auth, tid):
    term = add(client, auth, tid).json()
    r = client.patch(f"/v1/glossary-terms/{term['id']}", json={"status": "suggested"}, headers=auth)
    assert r.status_code == 422


def test_copy_from_another_book(client, auth, session, tmp_storage, tid):
    other = make_book(session, tmp_storage)
    add(client, auth, other)
    add(client, auth, other, source="Mira", target="Mira")
    add(client, auth, tid)
    r = client.post(f"/v1/books/{tid}/glossary/copy", json={"from_book_id": other}, headers=auth)
    assert r.status_code == 200
    assert r.json() == {"added": 1, "skipped": 1}
    got = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert {t["source"]: t["origin"] for t in got["terms"]} == {
        "Warden": "manual",
        "Mira": "copied",
    }


def test_copy_unknown_book_is_404(client, auth, tid):
    r = client.post(f"/v1/books/{tid}/glossary/copy", json={"from_book_id": 999999}, headers=auth)
    assert r.status_code == 404
    assert "999999" in r.json()["detail"]


def test_check_with_nothing_to_check(client, auth, tid):
    add(client, auth, tid)
    r = client.get(f"/v1/books/{tid}/glossary/check", headers=auth)
    assert r.status_code == 200
    assert r.json() == {"total": 0, "misses": []}


def test_check_lists_a_paragraph_that_misses_the_target(client, auth, session, tid):
    from sqlalchemy import select

    from jerome.orm import Block

    add(client, auth, tid)
    stmt = select(Block).where(Block.book_id == tid).order_by(Block.id)
    blocks = list(session.scalars(stmt))
    blocks[0].text, blocks[0].translation_status = "Der Hüter sprach.", "done"
    blocks[2].text, blocks[2].translation_status = "Der Wächter ging.", "done"
    session.flush()
    body = client.get(f"/v1/books/{tid}/glossary/check", headers=auth).json()
    assert body["total"] == 1
    (miss,) = body["misses"]
    assert miss["term"]["source"] == "Warden" and miss["block_id"] == blocks[2].id
    assert miss["text"] == "Der Wächter ging."


def test_proofread_only_book_is_409(client, auth, book):
    assert client.get(f"/v1/books/{book.id}/glossary", headers=auth).status_code == 409
    assert add(client, auth, book.id).status_code == 409
    assert client.get(f"/v1/books/{book.id}/glossary/check", headers=auth).status_code == 409
    assert client.post(f"/v1/books/{book.id}/glossary/accept-all", headers=auth).status_code == 409


def test_source_book_is_409(client, auth, session, tid):
    source_id = session.get(Book, tid).source_book_id
    assert client.get(f"/v1/books/{source_id}/glossary", headers=auth).status_code == 409


def test_unknown_book_is_404(client, auth):
    r = client.get("/v1/books/999999/glossary", headers=auth)
    assert r.status_code == 404
    assert r.json()["detail"] == "book 999999 not found"


def test_translation_service_flag(client, auth, test_settings, tid):
    reg = registry_for(test_settings, Translator())
    client.app.dependency_overrides[get_registry] = lambda: reg
    assert client.get(f"/v1/books/{tid}/glossary", headers=auth).json()["translation_service"]


def test_translation_service_false_without_a_translate_model(client, auth, test_settings, tid):
    reg = registry_for(test_settings, FakeProvider([]))
    reg.settings.models.pop("translate")
    client.app.dependency_overrides[get_registry] = lambda: reg
    assert client.get(f"/v1/books/{tid}/glossary", headers=auth).json()["translation_service"] is (
        False
    )


def test_calls_need_auth(client, tid):
    assert client.get(f"/v1/books/{tid}/glossary").status_code == 401
    assert client.post(f"/v1/books/{tid}/glossary/terms", json=TERM).status_code == 401
    assert client.patch("/v1/glossary-terms/1", json={"target": "x"}).status_code == 401
    assert client.delete("/v1/glossary-terms/1").status_code == 401
    assert client.post(f"/v1/books/{tid}/glossary/accept-all").status_code == 401
    assert (
        client.post(f"/v1/books/{tid}/glossary/copy", json={"from_book_id": 1}).status_code == 401
    )
    assert client.get(f"/v1/books/{tid}/glossary/check").status_code == 401
