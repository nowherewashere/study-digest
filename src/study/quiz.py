import json
import sys

from kit.cli import add, confirm_gate, read_text
from kit.config import ToolError

from . import quiz_form
from .moodle import Moodle


def result(data):
    return data, json.dumps(data, ensure_ascii=False, indent=1)


def status(moodle, quiz_id):
    return {
        "quizid": quiz_id,
        "access": moodle.call("mod_quiz_get_quiz_access_information", quizid=quiz_id),
        "attempts": moodle.quiz_attempts(quiz_id),
    }


def show_status(cfg, args):
    return result(status(Moodle(cfg), args.quiz_id))


def start(cfg, args):
    moodle = Moodle(cfg)
    plan = status(moodle, args.quiz_id)
    active = next((a for a in plan["attempts"] if a["state"] == "inprogress"), None)
    access = plan["access"]
    reasons = access.get("preventaccessreasons", [])
    if not access["canattempt"] or reasons:
        raise ToolError("moodle", "; ".join(reasons) or "нет права на попытку")
    if active:
        return result({"attempt": active})
    gate = confirm_gate(plan, [f"Начать попытку теста {args.quiz_id}."], args,
                        "Для начала попытки укажите --confirm.")
    if gate:
        return gate
    response = moodle.call("mod_quiz_start_attempt", quizid=args.quiz_id)
    return (*result(response), 0 if response.get("attempt") else 2)


def read_page(moodle, args):
    return moodle.call("mod_quiz_get_attempt_data", attemptid=args.attempt_id, page=args.page)


def page(cfg, args):
    data = read_page(Moodle(cfg), args)
    if not args.raw:
        data["questions"] = [quiz_form.describe(q)[0] for q in data.get("questions", [])]
    return result(data)


def summary(cfg, args):
    return result(Moodle(cfg).call("mod_quiz_get_attempt_summary", attemptid=args.attempt_id))


def answer_fields(path):
    if not path:
        return {}
    try:
        fields = json.loads(sys.stdin.read() if path == "-" else read_text(path))
    except (OSError, ValueError) as error:
        raise ToolError("input", f"не удалось прочитать ответы: {error}") from error
    if not isinstance(fields, dict):
        raise ToolError("input", "ответы: объект JSON")
    return fields


def form_fields(fields):
    return {f"data[{i}][{key}]": value for i, (name, answer) in enumerate(fields.items())
            for key, value in (("name", name), ("value", answer))}


def process(cfg, args):
    fields = answer_fields(args.answers)
    moodle = Moodle(cfg)
    if args.page is not None and fields:
        fields = quiz_form.encode(read_page(moodle, args)["questions"], fields)
    elif not all(isinstance(value, str) for value in fields.values()):
        raise ToolError("input", "сырые поля Moodle должны иметь строковые значения")
    if not fields and not args.finish:
        raise ToolError("input", "укажите --answers или --finish")
    action = "Завершить" if args.finish else "Сохранить ответы для"
    plan = {"attemptid": args.attempt_id, "finish": args.finish, "fields": len(fields)}
    gate = confirm_gate(plan, [f"{action} попытку {args.attempt_id}."], args,
                        "Для записи в ТУИС укажите --confirm.")
    if gate:
        return gate
    fn = "mod_quiz_process_attempt" if args.finish else "mod_quiz_save_attempt"
    options = {"finishattempt": 1} if args.finish else {}
    response = moodle.call(fn, attemptid=args.attempt_id, **options, **form_fields(fields))
    success = response.get("state") == "finished" if args.finish else response.get("status")
    return (*result(response), 0 if success else 2)


def register(sub):
    quiz = add(sub, "quiz", "тесты ТУИС", lambda _cfg, _args: (None, "См. study quiz --help"))
    actions = quiz.add_subparsers(dest="quiz_action", required=True)
    for name, description, handler in (
        ("status", "доступ и список попыток", show_status),
        ("start", "начать попытку или вернуть уже открытую", start),
        ("page", "прочитать страницу вопросов", page),
        ("summary", "прочитать сводку ответов перед сдачей", summary),
        ("answer", "сохранить ответы или завершить попытку", process),
    ):
        command = add(actions, name, description, handler)
        identifier = "quiz_id" if name in {"status", "start"} else "attempt_id"
        command.add_argument(identifier, type=int)
        if name in {"start", "answer"}:
            command.add_argument("--confirm", action="store_true")
        if name == "page":
            command.add_argument("page", type=int, help="номер страницы с нуля")
            command.add_argument("--raw", action="store_true", help="вернуть HTML Moodle")
        if name == "answer":
            command.add_argument("--answers", metavar="JSON", help="ответы в JSON; - читает stdin")
            command.add_argument("--page", type=int, help="страница для ответов по слотам")
            command.add_argument("--finish", action="store_true", help="завершить попытку")
