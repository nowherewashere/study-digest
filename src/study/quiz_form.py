import hashlib
import json
import re
from html.parser import HTMLParser

from kit.config import ToolError

from .quiz_media import redact

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}
SCRIPT = re.compile(r"<script\b[^>]*>.*?</script\s*>", re.I | re.S)
CHOICE_TYPES = {"multichoice", "multichoicerudn", "truefalse"}


class QuestionForm(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.stack = []
        self.text = {}
        self.inputs = []
        self.images = []
        self.rich = set()
        self.invalid = False
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        classes = (attrs.get("class") or "").split()
        if ("que" in classes and "invalid" in classes) or "validationerror" in classes:
            self.invalid = True
        if tag == "input":
            self.inputs.append(attrs)
            if self.stack:
                attrs["wrapper"] = next((keys[0] for tag_name, keys in reversed(self.stack)
                                         if tag_name == "label" and keys), None)
        if tag == "img" and "questionflagimage" not in classes:
            marker = f"[img:{len(self.images) + 1}]"
            alt = attrs.get("alt") or ""
            source = attrs.get("data-src") or attrs.get("src") or ""
            self.images.append({"id": marker, "source": source, "alt": alt})
            self.handle_data(f"{marker} {alt}")
        if tag in {"table", "pre", "code", "math", "sup", "sub", "svg", "canvas",
                   "audio", "video", "source", "iframe", "object", "embed", "picture",
                   "select", "textarea", "a", "ol", "ul", "del", "s", "strike", "mark",
                   "strong", "em", "b", "i", "u", "br", "style"}:
            self.rich.add(tag)
        if "url(" in (attrs.get("style") or "") or "srcset" in attrs:
            self.rich.add("visual")
        if tag in VOID:
            return
        keys = [attrs.get("id")]
        if tag == "label":
            keys.append(attrs.get("for"))
            if not any(keys):
                keys.append(f"wrapped-{len(self.inputs)}")
        if "qtext" in classes:
            keys.append("question")
        if "prompt" in classes:
            keys.append("prompt")
        self.stack.append((tag, [key for key in keys if key]))

    def handle_startendtag(self, tag, attributes):
        self.handle_starttag(tag, attributes)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        for _, keys in self.stack:
            for key in set(keys):
                self.text.setdefault(key, []).append(data)

    def label(self, key):
        parts = [part for name in (key or "").split() for part in self.text.get(name, [])]
        return " ".join(" ".join(parts).split())


def describe(question):
    html = question.get("html") or ""
    form = QuestionForm(html)
    fields = [a for a in form.inputs if a.get("name") and
              not a["name"].split("_", 1)[-1].startswith(":")]
    controls = [a for a in fields if a.get("type") in {"radio", "checkbox"}
                and not (a["type"] == "radio" and a.get("value") == "-1")]
    kinds = {a["type"] for a in controls}
    seq = next((a for a in form.inputs if a.get("name", "").endswith("_:sequencecheck")), None)
    options = [{"id": str(i), "text": form.label(a.get("aria-labelledby")) or
                form.label(a.get("id")) or form.label(a.get("wrapper")),
                "selected": "checked" in a}
               for i, a in enumerate(controls, 1)]
    valid = (question.get("type") in CHOICE_TYPES and kinds in ({"radio"}, {"checkbox"}) and
             seq is not None and seq.get("value") and all(o["text"] for o in options) and
             not any("disabled" in a for a in controls) and
             not question.get("blockedbyprevious"))
    result = {k: v for k, v in question.items() if k != "html"}
    result["text"] = form.label("question")
    if form.invalid:
        result["invalid"] = True
    if form.label("prompt"):
        result["prompt"] = form.label("prompt")
    result["format"] = "raw"
    if valid:
        result["format"] = "multiple" if kinds == {"checkbox"} else "single"
        result["options"] = options
    elif (question.get("type") in {"shortanswer", "numerical"} and seq
          and seq.get("value") and not question.get("blockedbyprevious")
          and len(fields) == 1 and fields[0].get("type") == "text"
          and fields[0]["name"] == seq["name"].split("_:")[0] + "_answer"
          and not {"disabled", "readonly"}.intersection(fields[0])
          and not {"select", "textarea"}.intersection(form.rich)):
        controls = fields
        result["format"] = question["type"]
        result["answer"] = fields[0].get("value") or ""
    if form.images:
        result["images"] = form.images
        if any(img["id"] not in result["text"] and
               not any(img["id"] in o["text"] for o in options) for img in form.images):
            form.rich.add("unmapped-image")
    if not result["text"] or result["format"] == "raw":
        form.rich.add("form")
    if form.rich:
        result["inspect_html"] = sorted(form.rich)
        markup = re.sub(r"""data:image/[^\s'"]+""", "data:image/…", SCRIPT.sub("", html))
        result["html"] = redact(markup)
    return result, controls, seq


def identity(form):
    question, controls, seq = form
    choices = [(o["id"], o["text"]) for o in question.get("options", [])]
    values = [(a["name"], a.get("value") if choices else None) for a in controls]
    return (question["slot"], question.get("type"), question["format"], question["text"],
            question.get("prompt"), question.get("images"), choices, values,
            seq and seq["name"])


def current(question):
    if question["format"] == "raw":
        return None
    if question["format"] in {"shortanswer", "numerical"}:
        return question.get("answer")
    selected = [o["id"] for o in question["options"] if o["selected"]]
    if question["format"] == "single":
        return selected[0] if len(selected) == 1 else None
    return sorted(selected)


def describe_page(questions):
    forms = {str(q["slot"]): describe(q) for q in questions}
    if len(forms) != len(questions):
        raise ToolError("moodle", "повторяющийся слот на странице")
    snapshot = [(identity(form), form[2] and form[2].get("value"), current(form[0]),
                 form[0].get("inspect_html"), form[0].get("invalid")) for form in forms.values()]
    revision = hashlib.sha256(json.dumps(snapshot).encode()).hexdigest()
    return forms, revision


def encode(available, answers):
    fields = {}
    for slot, answer in answers.items():
        if slot not in available:
            raise ToolError("input", f"вопрос {slot} отсутствует на этой странице")
        question, controls, seq = available[slot]
        mode = question["format"]
        if mode == "raw":
            raise ToolError("input", f"вопрос {slot}: используйте сырые поля Moodle без --page")
        if mode in {"shortanswer", "numerical"}:
            if not isinstance(answer, str) or any(c in answer for c in "\r\n\x00"):
                raise ToolError("input", f"вопрос {slot}: нужна одна строка")
            fields[seq["name"]] = seq["value"]
            fields[controls[0]["name"]] = answer
            continue
        selected = [answer] if mode == "single" else answer
        nodes = {option["id"]: node for option, node in zip(question["options"], controls)}
        if not isinstance(selected, list) or not all(
                isinstance(value, str) and value in nodes for value in selected):
            raise ToolError("input", f"вопрос {slot}: неверный формат или номер варианта")
        if len(set(selected)) != len(selected):
            raise ToolError("input", f"вопрос {slot}: нужны разные номера вариантов")
        fields[seq["name"]] = seq["value"]
        if mode == "multiple":
            fields.update((node["name"], "0") for node in nodes.values())
        fields.update((nodes[value]["name"], nodes[value].get("value", "on"))
                      for value in selected)
    return fields
