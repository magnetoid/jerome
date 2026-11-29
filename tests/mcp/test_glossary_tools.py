"""The glossary over MCP: each tool answers with the JSON of its REST route."""

from decimal import Decimal

import pytest

from jerome.api.deps import get_registry
from jerome.core.glossary import add_suggestions
from jerome.core.translation import import_for_translation
from jerome.models import FakeProvider
from jerome.orm import Block
from jerome.translate.glossary import ProposedTerm
from tests.fixtures.docx_builders import make_docx
from tests.fixtures.translation import registry_for
from tests.mcp.conftest import actions, mcp_call, mcp_list_tools, tool_error, tool_json

DOCX = make_docx(["The Warden spoke.", "Nothing here.", "The Warden left."])
TOOLS = {
    "get_glossary",
    "set_glossary_term",
    "delete_glossary_term",
    "accept_glossary_suggestions",
    "copy_glossary",
    "check_glossary",
    "suggest_glossary",
}


@pytest.fixture(autouse=True)
def _registry_override(client, test_settings):
    reg = registry_for(test_settings, FakeProvider([], token_count=1000))
    client.app.dependency_overrides[get_registry] = lambda: reg


def make_book(session, tmp_storage) -> int:
    return import_for_translation(
        session,
        tmp_storage,
        filename="b.docx",
        data=DOCX,
        source_variant="en-GB",
        target_variant="de-DE",
    ).id


@pytest.fixture
def tid(session, tmp_storage) -> int:
    return make_book(session, tmp_storage)


def set_term(client, mcp_auth, tid, **args):
    return mcp_call(
        client,
        mcp_auth,
        "set_glossary_term",
        {"book_id": tid, "source": "Warden", "target": "Hüter", **args},
    )


def test_tools_are_listed(client, mcp_auth):
    assert TOOLS <= set(mcp_list_tools(client, mcp_auth))


def test_get_glossary_is_the_rest_json(client, auth, mcp_auth, tid):
    tool_json(set_term(client, mcp_auth, tid, note="the title", kind="title"))
    got = tool_json(mcp_call(client, mcp_auth, "get_glossary", {"book_id": tid}))
    rest = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert got == rest
    assert got["terms"][0]["occurrences"] == 2 and got["limit"] == 500


def test_set_without_term_id_adds_like_the_route(client, auth, mcp_auth, session, tid):
    term = tool_json(set_term(client, mcp_auth, tid, kind="title"))
    assert (term["source"], term["target"], term["kind"], term["status"]) == (
        "Warden",
        "Hüter",
        "title",
        "active",
    )
    assert term["origin"] == "manual"
    assert client.get(f"/v1/books/{tid}/glossary", headers=auth).json()["terms"] == [term]
    (action,) = actions(session)
    assert (action.tool, action.book_id, action.channel) == ("set_glossary_term", tid, "mcp")
    assert action.actor == "janus-test"


def test_set_with_term_id_changes_only_what_is_given(client, mcp_auth, session, tid):
    term = tool_json(set_term(client, mcp_auth, tid, note="keep"))
    changed = tool_json(
        mcp_call(
            client,
            mcp_auth,
            "set_glossary_term",
            {"book_id": tid, "term_id": term["id"], "target": "Wächter"},
        )
    )
    assert (changed["target"], changed["note"], changed["source"]) == ("Wächter", "keep", "Warden")
    cleared = tool_json(
        mcp_call(
            client,
            mcp_auth,
            "set_glossary_term",
            {"book_id": tid, "term_id": term["id"], "note": ""},
        )
    )
    assert cleared["note"] is None
    assert [a.tool for a in actions(session)] == ["set_glossary_term"] * 3


def test_changed_term_is_the_rest_json(client, auth, mcp_auth, tid):
    term = tool_json(set_term(client, mcp_auth, tid))
    changed = tool_json(
        mcp_call(
            client,
            mcp_auth,
            "set_glossary_term",
            {"book_id": tid, "term_id": term["id"], "target": "Wächter"},
        )
    )
    rest = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert rest["terms"] == [changed]  # timestamps included


def test_set_errors_are_the_routes_errors(client, auth, mcp_auth, tid):
    tool_json(set_term(client, mcp_auth, tid))
    rest = client.post(
        f"/v1/books/{tid}/glossary/terms", json={"source": "Warden", "target": "x"}, headers=auth
    )
    assert tool_error(set_term(client, mcp_auth, tid)).startswith("conflict: ")
    assert tool_error(set_term(client, mcp_auth, tid, target="x")) == (
        f"conflict: {rest.json()['detail']}"
    )
    assert tool_error(mcp_call(client, mcp_auth, "set_glossary_term", {"book_id": tid})).startswith(
        "invalid: "
    )
    bad = mcp_call(
        client,
        mcp_auth,
        "set_glossary_term",
        {"book_id": tid, "source": "Mira", "target": "Mira", "kind": "animal"},
    )
    assert tool_error(bad).startswith("invalid: ")
    assert tool_error(set_term(client, mcp_auth, tid, status="active")).startswith("invalid: ")


def test_set_with_a_term_of_another_book_is_not_found(client, mcp_auth, session, tmp_storage, tid):
    other = make_book(session, tmp_storage)
    term = tool_json(set_term(client, mcp_auth, other))
    got = mcp_call(
        client,
        mcp_auth,
        "set_glossary_term",
        {"book_id": tid, "term_id": term["id"], "target": "x"},
    )
    assert tool_error(got).startswith("not_found: ")
    gone = mcp_call(
        client, mcp_auth, "delete_glossary_term", {"book_id": tid, "term_id": term["id"]}
    )
    assert tool_error(gone).startswith("not_found: ")


def test_delete_glossary_term(client, auth, mcp_auth, session, tid):
    term = tool_json(set_term(client, mcp_auth, tid))
    got = tool_json(
        mcp_call(client, mcp_auth, "delete_glossary_term", {"book_id": tid, "term_id": term["id"]})
    )
    assert got == {"deleted": term["id"]}
    assert client.get(f"/v1/books/{tid}/glossary", headers=auth).json()["terms"] == []
    assert [(a.tool, a.book_id) for a in actions(session)] == [
        ("set_glossary_term", tid),
        ("delete_glossary_term", tid),
    ]
    again = mcp_call(
        client, mcp_auth, "delete_glossary_term", {"book_id": tid, "term_id": term["id"]}
    )
    assert tool_error(again).startswith("not_found: ")


def test_accept_glossary_suggestions(client, auth, mcp_auth, session, tid):
    add_suggestions(
        session,
        tid,
        [
            ProposedTerm("Warden", "Hüter", "title", None),
            ProposedTerm("Mira", "Mira", "person", None),
        ],
        actor="ann",
    )
    got = tool_json(mcp_call(client, mcp_auth, "accept_glossary_suggestions", {"book_id": tid}))
    assert got == {"accepted": 2}
    rest = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert (rest["active"], rest["suggested"]) == (2, 0)
    (action,) = actions(session)
    assert (action.tool, action.book_id) == ("accept_glossary_suggestions", tid)


def test_copy_glossary(client, auth, mcp_auth, session, tmp_storage, tid):
    other = make_book(session, tmp_storage)
    tool_json(set_term(client, mcp_auth, other))
    tool_json(set_term(client, mcp_auth, other, source="Mira", target="Mira"))
    tool_json(set_term(client, mcp_auth, tid))
    got = tool_json(
        mcp_call(client, mcp_auth, "copy_glossary", {"book_id": tid, "from_book_id": other})
    )
    assert got == {"added": 1, "skipped": 1}
    rest = client.get(f"/v1/books/{tid}/glossary", headers=auth).json()
    assert {t["source"]: t["origin"] for t in rest["terms"]} == {
        "Warden": "manual",
        "Mira": "copied",
    }
    assert (actions(session)[-1].tool, actions(session)[-1].book_id) == ("copy_glossary", tid)
    missing = mcp_call(client, mcp_auth, "copy_glossary", {"book_id": tid, "from_book_id": 999999})
    assert tool_error(missing).startswith("not_found: ")


def test_check_glossary_is_the_rest_json(client, auth, mcp_auth, session, tid):
    tool_json(set_term(client, mcp_auth, tid))
    blocks = session.query(Block).filter(Block.book_id == tid).order_by(Block.id).all()
    blocks[0].text, blocks[0].translation_status = "Der Hüter sprach.", "done"
    blocks[2].text, blocks[2].translation_status = "Der Wächter ging.", "done"
    session.flush()
    got = tool_json(mcp_call(client, mcp_auth, "check_glossary", {"book_id": tid}))
    assert got == client.get(f"/v1/books/{tid}/glossary/check", headers=auth).json()
    assert got["total"] == 1


def test_suggest_glossary_requires_max_cost(client, mcp_auth, tid):
    got = mcp_call(client, mcp_auth, "suggest_glossary", {"book_id": tid})
    assert tool_error(got).startswith("invalid: ") and "max_cost" in tool_error(got)
    zero = mcp_call(client, mcp_auth, "suggest_glossary", {"book_id": tid, "max_cost": 0})
    assert tool_error(zero).startswith("invalid: ")


def test_suggest_glossary_starts_the_job(client, auth, mcp_auth, session, tid):
    job = tool_json(mcp_call(client, mcp_auth, "suggest_glossary", {"book_id": tid, "max_cost": 2}))
    assert (job["type"], job["status"], job["book_id"]) == ("glossary", "queued", tid)
    assert Decimal(job["max_cost"]) == Decimal(2)
    assert job == client.get(f"/v1/jobs/{job['id']}", headers=auth).json()
    (action,) = actions(session)
    assert (action.tool, action.book_id, action.job_id) == ("suggest_glossary", tid, job["id"])
    again = mcp_call(client, mcp_auth, "suggest_glossary", {"book_id": tid, "max_cost": 2})
    assert tool_error(again).startswith("conflict: ")


def test_estimate_job_and_start_job_accept_glossary(client, auth, mcp_auth, tid):
    est = tool_json(
        mcp_call(client, mcp_auth, "estimate_job", {"book_id": tid, "type": "glossary"})
    )
    rest = client.post(f"/v1/books/{tid}/estimate", json={"type": "glossary"}, headers=auth)
    assert est == rest.json() and set(est["per_pass"]) == {"glossary"}
    job = tool_json(
        mcp_call(client, mcp_auth, "start_job", {"book_id": tid, "max_cost": 2, "type": "glossary"})
    )
    assert job["type"] == "glossary"


def test_proofread_only_book_is_a_conflict(client, mcp_auth, book_id):
    got = mcp_call(client, mcp_auth, "get_glossary", {"book_id": book_id})
    assert tool_error(got).startswith("conflict: ")
    assert tool_error(
        mcp_call(client, mcp_auth, "suggest_glossary", {"book_id": book_id, "max_cost": 1})
    ).startswith("conflict: ")


def test_writing_tools_are_not_read_only(client, mcp_auth):
    from tests.mcp.conftest import mcp_post

    listed = mcp_post(client, mcp_auth, "tools/list").json()["result"]["tools"]
    by_name = {t["name"]: t["annotations"] for t in listed if t["name"] in TOOLS}
    assert {n for n, a in by_name.items() if a["readOnlyHint"]} == {
        "get_glossary",
        "check_glossary",
    }
    assert by_name["suggest_glossary"]["destructiveHint"] is False
    assert by_name["suggest_glossary"]["idempotentHint"] is False
