"""Build the system text and the request bodies for the model server."""
import base64
from pathlib import Path
from typing import Mapping, Sequence

from .packs import Pack, Slide, Stage

ANSWER_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["in_scope", "answer", "citations"],
                 "properties": {"in_scope": {"type": "boolean"}, "answer": {"type": "string"},
                                "citations": {"type": "array", "items": {"type": "string"}}}}
PICK_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["slide_id", "stage"],
               "properties": {"slide_id": {"type": "string"}, "stage": {"type": "integer"}}}

PICK_INSTRUCTION = ('Name ONE other slide whose picture would help answer the question, as '
                    '{"slide_id": "<id>", "stage": <number>}. If no other picture is needed, reply '
                    '{"slide_id": "", "stage": 0}. Do not name the slide the learner is looking at.')


def system_text(rules: str, pack: Pack) -> str:
    return (rules.replace("{label}", pack.label).rstrip()
            + "\n\nSOURCES: all slides of " + pack.label + ".\n\n" + pack.sources_text)


def history_text(history: Sequence[Mapping[str, str]]) -> str:
    return "\n\n".join(f"Q: {h['question'][:500]}\nA: {h['answer'][:1200]}" for h in history[-3:])


def data_url(image: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(Path(image).read_bytes()).decode("ascii")


def _body(model: str, messages: list, temperature: float, max_tokens: int, name: str, schema: dict) -> dict:
    return {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.95,
        "top_k": 64,
        "max_tokens": max_tokens,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": name, "schema": schema, "strict": True}},
    }


def pick_body(model: str, system: str, slide: Slide | None, stage: int, history, question: str) -> dict:
    if slide is None:
        parts = ["The learner is not on a slide."]
    else:
        parts = [f"The learner is looking at slide [{slide.id}] stage {stage}."]
    past = history_text(history)
    if past:
        parts.append("EARLIER IN THIS CONVERSATION:\n" + past)
    parts.append(f"QUESTION: {question}")
    parts.append(PICK_INSTRUCTION)
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": "\n\n".join(parts)}]
    return _body(model, messages, 0, 40, "extra_picture", PICK_SCHEMA)


def answer_body(model: str, system: str, pictures: Sequence[tuple[Slide, Stage, str]],
                learner_slide_id: str | None, history, question: str) -> dict:
    if pictures:
        sentences = []
        for i, (slide, stage, _url) in enumerate(pictures, 1):
            tail = ", the slide the learner is looking at" if slide.id == learner_slide_id else ""
            sentences.append(f"picture {i} is slide [{slide.id}] stage {stage.n}{tail}.")
        parts = ["PICTURES: " + " ".join(sentences)]
    else:
        parts = ["PICTURES: none."]
    past = history_text(history)
    if past:
        parts.append("EARLIER IN THIS CONVERSATION:\n" + past)
    parts.append(f"QUESTION: {question}")
    content = [{"type": "image_url", "image_url": {"url": url}} for _s, _st, url in pictures]
    content.append({"type": "text", "text": "\n\n".join(parts)})
    messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
    return _body(model, messages, 0.2, 400, "grounded_answer", ANSWER_SCHEMA)
