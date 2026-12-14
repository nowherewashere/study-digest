import hashlib
import json
from html.parser import HTMLParser

from kit.config import ToolError

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}
CHOICE_TYPES = {"multichoice", "multichoicerudn", "truefalse"}


class QuestionForm(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.stack = []
        self.text = {}
        self.inputs = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "input":
            self.inputs.append(attrs)
        if tag == "img" and attrs.get("alt"):
            self.handle_data(attrs["alt"])
        if tag in VOID:
            return
        keys = [attrs.get("id")]
        if tag == "label":
            keys.append(attrs.get("for"))
        if "qtext" in (attrs.get("class") or "").split():
            keys.append("question")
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
        return " ".join(" ".join(self.text.get(key, [])).split())


def describe(question):
    form = QuestionForm(question.get("html", ""))
    fields = [a for a in form.inputs if a.get("name") and
              not a["name"].split("_", 1)[-1].startswith(":")]
    controls = [a for a in fields if a.get("type") in {"radio", "checkbox"}
                and not (a["type"] == "radio" and a.get("value") == "-1")]
    kinds = {a["type"] for a in controls}
    seq = next((a for a in form.inputs if a.get("name", "").endswith("_:sequencecheck")), None)
    options = [{"id": str(i), "text": form.label(a.get("aria-labelledby")) or
                form.label(a.get("id")), "selected": "checked" in a}
               for i, a in enumerate(controls, 1)]
    valid = (question["type"] in CHOICE_TYPES and kinds in ({"radio"}, {"checkbox"}) and
             seq is not None and seq.get("value") and all(o["text"] for o in options) and
             not any("disabled" in a for a in controls) and
             not question.get("blockedbyprevious"))
    result = {k: question[k] for k in ("slot", "type", "questionnumber", "status") if k in question}
    result["text"] = form.label("question")
    result["format"] = "raw"
    if valid:
        result["format"] = "multiple" if kinds == {"checkbox"} else "single"
        result["options"] = options
    return result, controls, seq


def describe_page(questions):
    forms = {str(q["slot"]): describe(q) for q in questions}
    snapshot = []
    for slot, (question, controls, seq) in forms.items():
        if question["format"] != "raw":
            values = [(a["name"], a.get("value")) for a in controls]
            snapshot.append((slot, seq["name"], seq["value"], question["options"], values))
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
        selected = [answer] if mode == "single" else answer
        nodes = {option["id"]: node for option, node in zip(question["options"], controls)}
        if not isinstance(selected, list) or not all(
                isinstance(value, str) and value in nodes for value in selected):
            raise ToolError("input", f"вопрос {slot}: неверный формат или номер варианта")
        fields[seq["name"]] = seq["value"]
        if mode == "multiple":
            fields.update((node["name"], "0") for node in nodes.values())
        fields.update((nodes[value]["name"], nodes[value].get("value", "on"))
                      for value in selected)
    return fields
