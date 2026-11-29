"""Model-backed translation pass: chunking, prompting and mapping the reply back."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from importlib import resources

from jerome.documents.model import PLACEHOLDER, Mark
from jerome.errors import UnsupportedLanguagePair
from jerome.models.base import CompletionResult, ModelOutputError, Provider, SystemPart
from jerome.models.deepl import target_code
from jerome.translate.glossary import GlossaryEntry
from jerome.translate.tags import Decoded, TagError, decode, encode, escape_text
from jerome.types import StyleSheet


@dataclass(frozen=True)
class TranslateItem:
    """One text the model translates: a block, or a chapter's title.

    A title item (``title_of`` set) carries the source chapter's title as plain text, with no
    marks and no placeholders. Its ``block_id`` is minus its chapter's id, so it never meets a
    block's id in a request or a reply."""

    block_id: int  # the translated block's id; for a title item, -chapter id
    key: str
    text: str  # the source block's text and marks
    marks: list[Mark]
    title_of: int | None = None  # a title item: the translated chapter's id


@dataclass
class TranslateChunk:
    items: list[TranslateItem]


@dataclass
class TranslatePassResult:
    done: dict[int, Decoded]
    failed: list[int]
    marks_dropped: int
    result: CompletionResult


TRANSLATION_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "blocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"block_id": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["block_id", "text"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["blocks"],
    "additionalProperties": False,
}


def chunk_items(items: Sequence[TranslateItem], target_words: int = 1200) -> list[TranslateChunk]:
    """Group items in order into chunks of about ``target_words``. An item is never split;
    one longer than the target gets a chunk of its own."""
    chunks: list[TranslateChunk] = []
    current: list[TranslateItem] = []
    words = 0
    for it in items:
        n = len(it.text.split())
        if current and words + n > target_words:
            chunks.append(TranslateChunk(current))
            current, words = [], 0
        current.append(it)
        words += n
    if current:
        chunks.append(TranslateChunk(current))
    return chunks


def max_tokens_for(chunk: TranslateChunk) -> int:
    """``min(32000, max(4000, ceil(source_chars / 3.5 * 1.6) + 1000))``, where source_chars
    is the length of the tagged source text the model has to give back."""
    chars = sum(len(encode(it.text, it.marks)) for it in chunk.items)
    return min(32000, max(4000, -(-chars * 16 // 35) + 1000))  # exact integer ceil


_IGNORE_HEADING = {
    "en": "Ignore list (names and words to keep exactly as written, untranslated):",
    "de": "Ignorierliste (Namen und Wörter, die unverändert und unübersetzt bleiben):",
}


_GLOSSARY_INSTRUCTION = {
    "en": (
        "Glossary: the list below gives the agreed translation of names and terms. "
        "Whenever a source term appears, use its translation, inflected as the grammar of "
        "the target sentence requires. A note says when the term applies. Never use another "
        "translation for a listed term. Where the glossary and the ignore list disagree "
        "about a word, the glossary wins."
    ),
    "de": (
        "Glossar: Die folgende Liste gibt die vereinbarte Übersetzung von Namen und Begriffen "
        "an. Wo immer ein Ausgangsbegriff vorkommt, ist seine Übersetzung zu verwenden, "
        "gebeugt, wie es die Grammatik des Zielsatzes verlangt. Eine Anmerkung sagt, wann der "
        "Begriff gilt. Für einen aufgeführten Begriff nie eine andere Übersetzung verwenden. "
        "Wo Glossar und Ignorierliste einander widersprechen, gilt das Glossar."
    ),
}


def _check_pair(source: StyleSheet, target: StyleSheet) -> None:
    if source.language == target.language:
        raise UnsupportedLanguagePair(
            f"cannot translate {source.variant} to {target.variant}: same language"
        )


def _instructions(
    source: StyleSheet, target: StyleSheet, glossary: Sequence[GlossaryEntry] = ()
) -> str:
    _check_pair(source, target)
    template = (
        resources.files("jerome.translate")
        .joinpath("prompts", f"translate_{source.language}_{target.language}.md")
        .read_text(encoding="utf-8")
    )
    prompt = (
        template.replace("{source_variant}", source.variant)
        .replace("{target_variant}", target.variant)
        .replace("{quote_style}", target.quote_style)
    )
    ignore = sorted(set(source.ignore_words) | set(target.ignore_words))
    heading = _IGNORE_HEADING[source.language]
    text = f"{prompt.rstrip()}\n\n{heading}\n{json.dumps(ignore, ensure_ascii=False)}\n"
    if glossary:
        rows = [
            {"source": g.source, "target": g.target, **({"note": g.note} if g.note else {})}
            for g in glossary
        ]
        text += (
            f"\n{_GLOSSARY_INSTRUCTION[source.language]}\n{json.dumps(rows, ensure_ascii=False)}\n"
        )
    return text


_REMINDER = (
    "Translate every <block> above and return each exactly once, by its id. "
    "Keep every tag and ⟦N⟧ token exactly once. <context> is read-only."
)


def build_translate_request(
    source: StyleSheet,
    target: StyleSheet,
    chunk: TranslateChunk,
    context: list[tuple[str, str]],
    glossary: Sequence[GlossaryEntry] = (),
) -> tuple[list[SystemPart], str]:
    system = [SystemPart(_instructions(source, target, glossary), cache=True)]
    parts = [
        f"<context>\n<source>{escape_text(src)}</source>\n"
        f"<translation>{escape_text(done)}</translation>\n</context>"
        for src, done in context
    ]
    parts.extend(
        f'<block id="{it.block_id}">{encode(it.text, it.marks)}</block>' for it in chunk.items
    )
    parts.append(_REMINDER)
    return system, "\n\n".join(parts)


def _has_content(text: str) -> bool:
    """Whether ``text`` has anything but whitespace and U+FFFC."""
    return bool(text.replace(PLACEHOLDER, "").strip())


def _is_int(v: object) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def run_translate_pass(
    chunk: TranslateChunk,
    source: StyleSheet,
    target: StyleSheet,
    context: list[tuple[str, str]],
    provider: Provider,
    model: str,
    effort: str | None,
    glossary: Sequence[GlossaryEntry] = (),
) -> TranslatePassResult:
    """One model (or DeepL) call for the chunk. ModelRefusal and ModelOutputError
    propagate; nothing is retried here. An item fails when the reply misses it, repeats
    it, its tags or placeholders don't come back intact, or the reply is blank for a
    source with text. Ids the chunk does not have are ignored."""
    if hasattr(provider, "translate_texts"):
        result = _machine_translate(chunk, source, target, provider, model)
    else:
        result = _model_translate(chunk, source, target, context, provider, model, effort, glossary)
    return _read_reply(chunk, result)


def _machine_translate(
    chunk: TranslateChunk, source: StyleSheet, target: StyleSheet, provider, model: str
) -> CompletionResult:
    """A translation service (DeepL): the items' tagged texts in, the same reply shape out."""
    _check_pair(source, target)
    keep = sorted(set(source.ignore_words) | set(target.ignore_words))
    texts, usage = provider.translate_texts(
        [encode(it.text, it.marks) for it in chunk.items],
        source.language,
        target_code(target.variant),
        keep,
    )
    blocks = [
        {"block_id": it.block_id, "text": t} for it, t in zip(chunk.items, texts, strict=True)
    ]
    return CompletionResult({"blocks": blocks}, usage, provider.name, model)


def _model_translate(
    chunk: TranslateChunk,
    source: StyleSheet,
    target: StyleSheet,
    context: list[tuple[str, str]],
    provider: Provider,
    model: str,
    effort: str | None,
    glossary: Sequence[GlossaryEntry] = (),
) -> CompletionResult:
    system, user = build_translate_request(source, target, chunk, context, glossary)
    return provider.complete(
        model=model,
        system=system,
        user=user,
        schema=TRANSLATION_SCHEMA,
        max_tokens=max_tokens_for(chunk),
        effort=effort,
    )


def _read_reply(chunk: TranslateChunk, result: CompletionResult) -> TranslatePassResult:
    data = result.data
    if not isinstance(data, dict) or not isinstance(data.get("blocks"), list):
        raise ModelOutputError(  # the call was billed even though its output is unusable
            "model output is not an object with a 'blocks' list",
            usage=result.usage,
            model=result.model,
            provider=result.provider,
        )
    items = {it.block_id: it for it in chunk.items}
    replies: dict[int, list[object]] = {}
    for raw in data["blocks"]:
        if isinstance(raw, dict) and _is_int(raw.get("block_id")) and raw["block_id"] in items:
            replies.setdefault(raw["block_id"], []).append(raw.get("text"))
    done: dict[int, Decoded] = {}
    failed: list[int] = []
    for block_id, it in items.items():
        texts = replies.get(block_id, [])
        if len(texts) != 1 or not isinstance(texts[0], str):
            failed.append(block_id)
            continue
        try:
            decoded = decode(texts[0], it.marks, it.text.count(PLACEHOLDER), source_text=it.text)
        except TagError:
            failed.append(block_id)
            continue
        if _has_content(it.text) and not _has_content(decoded.text):
            failed.append(block_id)  # a blank reply would lose the block's text
            continue
        done[block_id] = decoded
    marks_dropped = sum(d.marks_dropped for d in done.values())
    return TranslatePassResult(done, failed, marks_dropped, result)
