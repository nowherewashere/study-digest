import json
import random
import sys
import time

from kit.cli import add, confirm_gate, read_text
from kit.config import ToolError

from . import quiz_form, quiz_media
from .fmt import moment
from .moodle import Moodle


def result(data):
    return data, json.dumps(data, ensure_ascii=False, indent=1)


def status(moodle, quiz_id):
    access = moodle.call("mod_quiz_get_quiz_access_information", quizid=quiz_id)
    attempt_access = moodle.call("mod_quiz_get_attempt_access_information", quizid=quiz_id)
    attempts = moodle.quiz_attempts(quiz_id)
    reasons = access.get("preventaccessreasons", []) + attempt_access["preventnewattemptreasons"]
    unfinished = any(a["state"] in {"inprogress", "overdue"} for a in attempts)
    allowed = access["canattempt"] and not attempt_access["isfinished"]
    return {
        "quizid": quiz_id,
        "access": access,
        "attempt_access": attempt_access,
        "can_start": bool(allowed and not reasons and not unfinished),
        "attempts": attempts,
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
    if not plan["can_start"]:
        reasons = plan["attempt_access"]["preventnewattemptreasons"]
        raise ToolError("moodle", "; ".join(reasons) or "новая попытка недоступна")
    gate = confirm_gate(plan, [f"Начать попытку теста {args.quiz_id}."], args,
                        "Для начала попытки укажите --confirm.")
    if gate:
        return gate
    response = moodle.call("mod_quiz_start_attempt", quizid=args.quiz_id)
    return (*result(response), 0 if response.get("attempt") else 2)


def read_page(moodle, args):
    return moodle.call("mod_quiz_get_attempt_data", attemptid=args.attempt_id, page=args.page)


def page(cfg, args):
    moodle = Moodle(cfg)
    data = read_page(moodle, args)
    if args.raw:
        for question in data["questions"]:
            if question.get("html"):
                question["html"] = quiz_media.redact(question["html"])
    else:
        forms, data["revision"] = quiz_form.describe_page(data["questions"])
        data["questions"] = [question for question, _, _ in forms.values()]
        quiz_media.resolve(moodle, data["questions"])
        data["inspect_slots"] = [q["slot"] for q in data["questions"]
                                 if q.get("images") or q.get("inspect_html")]
        data["missing_images"] = [f'{q["slot"]}:{img["id"]}' for q in data["questions"]
                                  for img in q.get("images", []) if "error" in img]
    return result(data)


def advance(cfg, args):
    if args.page < 1:
        raise ToolError("input", "укажите номер следующей страницы, начиная с 1")
    plan = {"attemptid": args.attempt_id, "page": args.page}
    gate = confirm_gate(plan, [f"Перейти на страницу {args.page} попытки {args.attempt_id}."],
                        args, "Для перехода укажите --confirm.")
    if gate:
        return gate
    response = Moodle(cfg).call("mod_quiz_view_attempt", **plan)
    return (*result(response), 0 if response.get("status") else 2)


def summary(cfg, args):
    return result(Moodle(cfg).call("mod_quiz_get_attempt_summary", attemptid=args.attempt_id))


def pacing(started, limit, closes, slots, now):
    total = round(limit * random.randint(55, 80) / 100) if limit else 15 * len(slots)  # noqa: S311
    deadline = min(closes, started + limit) if closes and limit else closes or (
        started + limit if limit else 0)
    target = started + total
    if deadline:
        target = min(target, deadline - min(10, max(1, (deadline - started) // 10)))
    budget = max(0, target - now)
    weights = [random.uniform(0.75, 1.25) for _ in slots]  # noqa: S311
    weight_total = sum(weights)
    elapsed = 0.0
    checkpoints = []
    for slot, weight in zip(slots, weights):
        elapsed += budget * weight / weight_total
        checkpoints.append({"slot": slot, "at": now + round(elapsed)})
    return {
        "now": now,
        "time_limit_seconds": limit,
        "deadline_at": deadline or None,
        "target_at": target,
        "remaining_to_target_seconds": budget,
        "checkpoints": checkpoints,
    }


def pace(cfg, args):
    moodle = Moodle(cfg)
    attempt = next((a for a in moodle.quiz_attempts(args.quiz_id)
                    if a["id"] == args.attempt_id and a["state"] == "inprogress"), None)
    if not attempt:
        raise ToolError("input", "нет такой активной попытки этого теста")
    quiz = next((q for q in moodle.quizzes([]) if q["id"] == args.quiz_id), None)
    if not quiz or "timelimit" not in quiz:
        raise ToolError("moodle", "ТУИС не сообщил настройки времени теста")
    summary = moodle.call("mod_quiz_get_attempt_summary", attemptid=args.attempt_id)
    slots = [q["slot"] for q in summary.get("questions", []) if q["type"] != "description"]
    if not slots:
        raise ToolError("moodle", "ТУИС не сообщил число вопросов")
    access = moodle.call("mod_quiz_get_attempt_access_information", quizid=args.quiz_id,
                         attemptid=args.attempt_id)
    closes = access.get("endtime", quiz.get("timeclose", 0))
    plan = pacing(attempt["timestart"], quiz["timelimit"], closes,
                  slots, int(time.time()))
    lines = [f"Цель: {moment(plan['target_at'])['text']}",
             f"До цели: {plan['remaining_to_target_seconds']} с"]
    if plan["deadline_at"]:
        lines.append(f"Дедлайн: {moment(plan['deadline_at'])['text']}")
    lines.extend(f"Слот {step['slot']}: +{step['at'] - plan['now']} с"
                 for step in plan["checkpoints"])
    return plan, "\n".join(lines)


def answer_fields(path):
    if not path:
        return {}
    try:
        fields = json.loads(sys.stdin.read() if path == "-" else read_text(path))
    except (OSError, ValueError) as error:
        raise ToolError("input", f"не удалось прочитать ответы: {error}") from error
    if not isinstance(fields, dict) or not fields:
        raise ToolError("input", "ответы: непустой объект JSON")
    return fields


def form_fields(fields):
    return {f"data[{i}][{key}]": value for i, (name, answer) in enumerate(fields.items())
            for key, value in (("name", name), ("value", answer))}


def process(cfg, args):
    fields = answer_fields(args.answers)
    moodle = Moodle(cfg)
    if args.page is not None:
        if not args.revision or not fields:
            raise ToolError("input", "для --page нужны --revision и непустые --answers")
        forms, revision = quiz_form.describe_page(read_page(moodle, args)["questions"])
        if revision != args.revision:
            raise ToolError("input", "страница изменилась, перечитайте её и проверьте ответы")
        fields = quiz_form.encode(forms, fields)
    elif args.revision is not None:
        raise ToolError("input", "--revision требует --page")
    elif any(key.isdecimal() for key in fields):
        raise ToolError("input", "для ответов по слотам укажите --page и --revision")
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
        ("advance", "перейти на следующую страницу попытки", advance),
        ("summary", "прочитать сводку ответов перед сдачей", summary),
        ("pace", "рассчитать темп ответов и время сдачи", pace),
        ("answer", "сохранить ответы или завершить попытку", process),
    ):
        command = add(actions, name, description, handler)
        identifier = "quiz_id" if name in {"status", "start", "pace"} else "attempt_id"
        command.add_argument(identifier, type=int)
        if name == "pace":
            command.add_argument("attempt_id", type=int)
        if name in {"start", "answer", "advance"}:
            command.add_argument("--confirm", action="store_true")
        if name in {"page", "advance"}:
            command.add_argument("page", type=int, help="номер страницы с нуля")
        if name == "page":
            command.add_argument("--raw", action="store_true", help="вернуть HTML Moodle")
        if name == "answer":
            command.add_argument("--answers", metavar="JSON", help="ответы в JSON; - читает stdin")
            command.add_argument("--page", type=int, help="страница для ответов по слотам")
            command.add_argument("--revision", help="версия из quiz page")
            command.add_argument("--finish", action="store_true", help="завершить попытку")
