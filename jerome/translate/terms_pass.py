"""Model-backed glossary proposals: chunking the source text, prompting and reading the reply.

The model reads passages of the source book and lists the names and terms a translator must
render the same way every time. A proposed term is kept only when its fields are valid and its
source occurs in the passages by the glossary's matching rule; the rest are counted as dropped.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources

from jerome.core.glossary import MAX_NOTE_LENGTH, MAX_TERM_LENGTH
from jerome.errors import UnsupportedLanguagePair
from jerome.models import PassConfig, Registry
from jerome.models.base import CompletionResult, ModelOutputError, Provider, SystemPart
from jerome.orm import GLOSSARY_KINDS
from jerome.translate.glossary import ProposedTerm, normalise, occurs
from jerome.translate.tags import escape_text
from jerome.types import StyleSheet

NO_GLOSSARY_MODEL = "no model is set up to suggest glossary terms"

TERMS_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "terms": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source": {"type": "string"},
                    "target": {"type": "string"},
                    "kind": {"type": "string", "enum": list(GLOSSARY_KINDS)},
                    "note": {"type": "string"},
                },
                "required": ["source", "target", "kind", "note"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["terms"],
    "additionalProperties": False,
}


@dataclass
class TermsPassResult:
    terms: list[ProposedTerm]
    dropped: int
    result: CompletionResult


def chunk_texts(texts: Sequence[str], target_words: int = 6000) -> list[list[str]]:
    """Group texts in order into chunks of about ``target_words``. A text is never split;
    one longer than the target gets a chunk of its own."""
    chunks: list[list[str]] = []
    current: list[str] = []
    words = 0
    for text in texts:
        n = len(text.split())
        if current and words + n > target_words:
            chunks.append(current)
            current, words = [], 0
        current.append(text)
        words += n
    if current:
        chunks.append(current)
    return chunks


def terms_model(registry: Registry, *, local_only: bool) -> tuple[Provider, PassConfig, str] | None:
    """The model that proposes terms, and the pass whose settings chose it: the ``translate``
    pass's model, or the ``ai`` pass's when translation is a translation service (it cannot
    answer a prompt). None when neither has a model this book may use."""
    for pass_name in ("translate", "ai"):
        chosen = registry.for_pass(pass_name, local_only=local_only)
        if chosen is not None and not hasattr(chosen[0], "translate_texts"):
            return chosen[0], chosen[1], pass_name
    return None


def _instructions(source: StyleSheet, target: StyleSheet) -> str:
    if source.language == target.language:
        raise UnsupportedLanguagePair(
            f"cannot translate {source.variant} to {target.variant}: same language"
        )
    template = (
        resources.files("jerome.translate")
        .joinpath("prompts", f"glossary_{source.language}_{target.language}.md")
        .read_text(encoding="utf-8")
    )
    return template.replace("{source_variant}", source.variant).replace(
        "{target_variant}", target.variant
    )


def build_terms_request(
    source: StyleSheet, target: StyleSheet, texts: Sequence[str], known: Sequence[str]
) -> tuple[list[SystemPart], str]:
    """The system part is the same for every chunk of a job, so it stays cached; the known
    terms and the passages go in the user text."""
    system = [SystemPart(_instructions(source, target), cache=True)]
    parts = [f"<known>{json.dumps(list(known), ensure_ascii=False)}</known>"]
    parts.extend(f"<text>{escape_text(t)}</text>" for t in texts)
    return system, "\n\n".join(parts)


def _term(raw: object) -> ProposedTerm | None:
    """The proposed term, normalised, or None when a field is missing or out of bounds."""
    if not isinstance(raw, dict):
        return None
    source, target, kind, note = (raw.get(k) for k in ("source", "target", "kind", "note"))
    if not (isinstance(source, str) and isinstance(target, str)):
        return None
    source, target = normalise(source), normalise(target)
    if not (0 < len(source) <= MAX_TERM_LENGTH and 0 < len(target) <= MAX_TERM_LENGTH):
        return None
    if kind not in GLOSSARY_KINDS:
        return None
    if note is not None and not isinstance(note, str):
        return None
    note = (note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE_LENGTH:
        return None
    return ProposedTerm(source, target, kind, note)


def run_terms_pass(
    texts: Sequence[str],
    source: StyleSheet,
    target: StyleSheet,
    known: Sequence[str],
    provider: Provider,
    model: str,
    effort: str | None,
) -> TermsPassResult:
    """One model call for the chunk. ModelRefusal and ModelOutputError propagate; nothing is
    retried here. A reply that is not an object with a ``terms`` list raises ModelOutputError
    carrying the call's usage. A term whose source does not occur in ``texts`` is dropped:
    the model made it up."""
    system, user = build_terms_request(source, target, texts, known)
    result = provider.complete(
        model=model, system=system, user=user, schema=TERMS_SCHEMA, max_tokens=16000, effort=effort
    )
    data = result.data
    if not isinstance(data, dict) or not isinstance(data.get("terms"), list):
        raise ModelOutputError(  # the call was billed even though its output is unusable
            "model output is not an object with a 'terms' list",
            usage=result.usage,
            model=result.model,
            provider=result.provider,
        )
    terms: list[ProposedTerm] = []
    dropped = 0
    for raw in data["terms"]:
        term = _term(raw)
        if term is None or not any(occurs(term.source, t, side="source") for t in texts):
            dropped += 1
            continue
        terms.append(term)
    return TermsPassResult(terms, dropped, result)
