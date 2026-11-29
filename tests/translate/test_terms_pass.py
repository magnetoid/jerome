import json

import pytest

from jerome.models import Registry
from jerome.models.base import ModelOutputError, Usage
from jerome.models.fake import FakeProvider
from jerome.translate.glossary import ProposedTerm
from jerome.translate.tags import escape_text
from jerome.translate.terms_pass import (
    TERMS_SCHEMA,
    build_terms_request,
    chunk_texts,
    run_terms_pass,
    terms_model,
)
from jerome.types import StyleSheet

EN = StyleSheet("en-GB", "‘’“”", {}, [])
DE = StyleSheet("de-DE", "„“‚‘", {}, [])


def words(n: int) -> str:
    return " ".join(["word"] * n)


def term(source, target="Hüter", kind="title", note="The guard of the gate."):
    return {"source": source, "target": target, "kind": kind, "note": note}


def test_chunk_texts_groups_whole_paragraphs():
    assert chunk_texts([words(3500), words(3500)]) == [[words(3500)], [words(3500)]]
    three = [words(1000)] * 3
    assert chunk_texts(three) == [three]
    assert chunk_texts([]) == []


def test_request_carries_the_known_terms_and_the_text():
    texts = ["The Warden <spoke> & left.", "Mira stayed."]
    system, user = build_terms_request(EN, DE, texts, ["Gate", "Mira"])
    assert len(system) == 1 and system[0].cache is True
    assert "en-GB" in system[0].text and "de-DE" in system[0].text
    assert "{" not in system[0].text
    assert f"<known>{json.dumps(['Gate', 'Mira'], ensure_ascii=False)}</known>" in user
    for text in texts:
        assert f"<text>{escape_text(text)}</text>" in user
    assert "<text>The Warden &lt;spoke&gt; &amp; left.</text>" in user
    assert user.index("<known>") < user.index("<text>")

    back, _ = build_terms_request(DE, EN, ["Der Hüter sprach."], [])
    assert "de-DE" in back[0].text and "en-GB" in back[0].text


def test_terms_are_normalised_and_checked():
    reply = {
        "terms": [
            term("  The   Warden ", "  Der   Hüter "),
            term("Gatekeeper"),  # not in the text: the model made it up
            term("Mira", kind="animal"),
            term("Mira", target=" "),
            term("x" * 201),
        ]
    }
    provider = FakeProvider([reply])
    r = run_terms_pass(["The Warden spoke to Mira."], EN, DE, [], provider, "m", "low")
    assert r.terms == [ProposedTerm("The Warden", "Der Hüter", "title", "The guard of the gate.")]
    assert r.dropped == 4
    call = provider.calls[0]
    assert call["schema"] == TERMS_SCHEMA and call["max_tokens"] == 16000
    assert call["model"] == "m" and call["effort"] == "low"
    assert r.result.usage == provider.usage


def test_a_term_is_found_by_the_matching_rule():
    provider = FakeProvider([{"terms": [term("warden"), term("Wardenship")]}])
    r = run_terms_pass(["The Warden spoke.", "Wardens came."], EN, DE, [], provider, "m", None)
    assert [t.source for t in r.terms] == ["warden"] and r.dropped == 1


def test_a_reply_without_a_terms_list_is_unusable():
    provider = FakeProvider([{"nope": []}], usage=Usage(10, 5))
    with pytest.raises(ModelOutputError) as exc:
        run_terms_pass(["The Warden spoke."], EN, DE, [], provider, "m", None)
    assert exc.value.usage == Usage(10, 5)


class _Translator:
    """A translation service such as DeepL."""

    name = "deepl"
    local = False

    def translate_texts(self, texts, source_lang, target_lang, keep=()):
        raise AssertionError("not called")


def test_terms_model_prefers_the_translate_model_and_falls_back_to_ai(test_settings):
    def _registry(models, providers):
        return Registry(test_settings.model_copy(update={"models": models}), providers)

    llm = FakeProvider([])
    other = FakeProvider([])
    translate_llm = {"provider": "fake", "model": "claude-opus-5-5", "effort": "high"}
    ai = {"provider": "other", "model": "claude-sonnet-5", "effort": "low"}

    service = _registry(
        {"translate": {"provider": "deepl", "model": "deepl"}, "ai": ai},
        {"deepl": _Translator(), "other": other},
    )
    provider, cfg, pass_name = terms_model(service, local_only=False)
    assert provider is other and cfg.model == "claude-sonnet-5" and pass_name == "ai"

    both = _registry({"translate": translate_llm, "ai": ai}, {"fake": llm, "other": other})
    provider, cfg, pass_name = terms_model(both, local_only=False)
    assert provider is llm and cfg.model == "claude-opus-5-5" and pass_name == "translate"

    assert terms_model(_registry({}, {"fake": llm}), local_only=False) is None
    only_service = _registry(
        {"translate": {"provider": "deepl", "model": "deepl"}}, {"deepl": _Translator()}
    )
    assert terms_model(only_service, local_only=False) is None
    assert terms_model(both, local_only=True) is None  # neither provider is local


@pytest.mark.parametrize(("source", "target"), [(EN, DE), (DE, EN)])
def test_the_prompt_asks_for_a_source_that_appears_in_the_passage(source, target):
    system, _ = build_terms_request(source, target, ["Text."], [])
    text = system[0].text
    assert "exactly as it appears in the passage" in text
    assert "does not appear in the passage is discarded" in text
    assert "uninflected" not in text
