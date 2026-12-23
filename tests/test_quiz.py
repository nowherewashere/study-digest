import contextlib
import io
import json
from unittest.mock import patch

from kit.cli import main
from study.cli import build_parser
from study.quiz import pacing

from .fakes import MoodleCase


class QuizTest(MoodleCase):
    def run_quiz(self, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            rc = main(build_parser(), lambda: self.cfg, ["--json", "quiz", *args])
        return rc, json.loads(stdout.getvalue() or "null")

    def access(self, attempts=None, reasons=None, finished=False):
        self.net.reply("POST", "mod_quiz_get_quiz_access_information", {"canattempt": True})
        self.net.reply("POST", "mod_quiz_get_attempt_access_information",
                       {"preventnewattemptreasons": reasons or [], "isfinished": finished})
        self.net.reply("POST", "mod_quiz_get_user_attempts", {"attempts": attempts or []})

    def test_page_reports_missing_image_even_with_nonempty_label(self):
        html = ('<div class="qtext">Question</div><input name="q1:1_:sequencecheck" value="1">'
                '<input type="radio" name="q1:1_answer" id="a" value="0">'
                '<label for="a">a. <img src="https://other.example/a?token=private"></label>')
        data = {"questions": [{"slot": 1, "type": "multichoice", "html": html}]}
        self.net.reply("POST", "mod_quiz_get_attempt_data", data)
        rc, page = self.run_quiz("page", "15", "0")
        self.assertEqual(rc, 0)
        self.assertEqual(page["inspect_slots"], [1])
        self.assertEqual(page["missing_images"], ["1:[img:1]"])
        self.assertEqual(page["questions"][0]["options"][0]["text"], "a. [img:1]")
        self.net.reply("POST", "mod_quiz_get_attempt_data", data)
        raw = self.run_quiz("page", "15", "0", "--raw")[1]
        self.assertNotIn("private", json.dumps(raw))
        self.assertNotIn("private", json.dumps(page))

    def test_start_confirms_before_creating_attempt(self):
        self.access()
        self.assertEqual(self.run_quiz("start", "12")[0], 1)
        self.assertEqual(self.net.calls("mod_quiz_start_attempt"), [])
        self.access()
        self.net.reply("POST", ("mod_quiz_start_attempt", "quizid=12"),
                       {"attempt": {"id": 15, "state": "inprogress"}})
        self.assertEqual(self.run_quiz("start", "12", "--confirm")[1]["attempt"]["id"], 15)
        self.assertEqual(self.net.sent[-1]["retries"], 0)

    def test_save_and_finish_use_moodle_form_encoding_without_retry(self):
        answers = self.tmp / "answers.json"
        answers.write_text('{"q15:1_answer":"0","q15:1_:sequencecheck":"1"}', encoding="utf-8")
        argv = ("answer", "15", "--answers", str(answers))
        self.assertEqual(self.run_quiz(*argv)[0], 1)
        self.assertEqual(self.net.sent, [])
        self.net.reply("POST", ("mod_quiz_save_attempt", "data[0][name]=q15:1_answer",
                               "data[0][value]=0", "data[1][value]=1"), {"status": True})
        self.assertEqual(self.run_quiz(*argv, "--confirm")[0], 0)
        self.assertEqual(self.net.sent[-1]["retries"], 0)
        self.net.reply("POST", ("mod_quiz_process_attempt", "finishattempt=1"),
                       {"state": "finished"})
        self.assertEqual(self.run_quiz("answer", "15", "--finish", "--confirm")[0], 0)
        self.assertEqual(self.net.sent[-1]["retries"], 0)

    def test_answer_by_slot_sets_unselected_checkboxes_to_zero(self):
        question = {
            "slot": 4, "type": "multichoicerudn",
            "html": '<div class="qtext">Select &amp; save</div>'
                    '<input name="q15:4_:sequencecheck" value="3">'
                    '<input type="checkbox" name="q15:4_choice0" value="1" id="first">'
                    '<label for="first">First</label>'
                    '<input type="checkbox" name="q15:4_choice1" value="1" id="second"'
                    ' aria-labelledby="second_label"><span id="second_label">Second</span>',
        }
        data = {"questions": [question], "nextpage": -1}
        self.net.reply("POST", "mod_quiz_get_attempt_data", data)
        rc, page = self.run_quiz("page", "15", "0")
        self.assertEqual(rc, 0)
        shown = page["questions"][0]
        self.assertEqual(shown["text"], "Select & save")
        self.assertEqual(shown["format"], "multiple")
        self.assertEqual([o["text"] for o in shown["options"]], ["First", "Second"])
        self.assertNotIn("html", shown)
        answers = self.tmp / "answers.json"
        answers.write_text('{"4":["2"]}', encoding="utf-8")
        self.net.reply("POST", "mod_quiz_get_attempt_data", data)
        self.net.reply("POST", (
            "mod_quiz_save_attempt", "data[0][value]=3", "data[1][name]=q15:4_choice0",
            "data[1][value]=0", "data[2][name]=q15:4_choice1", "data[2][value]=1",
        ), {"status": True})
        rc, _ = self.run_quiz("answer", "15", "--page", "0", "--revision", page["revision"],
                              "--answers", str(answers), "--confirm")
        self.assertEqual(rc, 0)

    def test_pace_draws_one_percentage_and_counts_from_server_start(self):
        for percent in (55, 67, 80):
            with self.subTest(percent=percent), patch("study.quiz.random.randint",
                                                      return_value=percent) as draw:
                plan = pacing(1000, 200, 1300, [1, 3, 4], 1015)
                draw.assert_called_once_with(55, 80)
                target = 1000 + 2 * percent
                self.assertEqual(plan["target_at"], target)
                self.assertEqual(plan["remaining_to_target_seconds"], target - 1015)
                self.assertEqual(plan["checkpoints"][-1], {"slot": 4, "at": target})

    def test_pace_without_timer_and_near_close(self):
        self.assertEqual(pacing(1000, 0, 0, [1, 2], 1000)["target_at"], 1030)
        plan = pacing(1000, 100, 1020, [1, 2], 1019)
        self.assertEqual(plan["target_at"], 1018)
        self.assertEqual(plan["remaining_to_target_seconds"], 0)

    def test_exhausted_attempts_override_general_capability(self):
        for reasons, finished in [(["limit"], False), ([], True)]:
            self.access(reasons=reasons, finished=finished)
            self.assertFalse(self.run_quiz("status", "12")[1]["can_start"])
            self.access(reasons=reasons, finished=finished)
            self.assertEqual(self.run_quiz("start", "12", "--confirm")[0], 2)
        self.assertFalse(self.net.calls("mod_quiz_start_attempt"))

    def test_resume_last_attempt_without_creating_another(self):
        active = {"id": 15, "state": "inprogress", "currentpage": 2}
        self.access([active], ["limit"], True)
        self.assertEqual(self.run_quiz("start", "12", "--confirm"), (0, {"attempt": active}))
        self.assertFalse(self.net.calls("mod_quiz_start_attempt"))

    def test_sequential_navigation_requires_confirm_and_never_retries(self):
        self.assertEqual(self.run_quiz("advance", "15", "1")[0], 1)
        self.assertEqual(self.net.sent, [])
        for page in range(3):
            if page:
                self.net.reply("POST", ("mod_quiz_view_attempt", "attemptid=15", f"page={page}"),
                               {"status": True})
                self.assertEqual(self.run_quiz("advance", "15", str(page), "--confirm")[0], 0)
                self.assertEqual(self.net.sent[-1]["retries"], 0)
            self.net.reply("POST", ("mod_quiz_get_attempt_data", f"page={page}"),
                           {"questions": [], "nextpage": page + 1 if page < 2 else -1})
            self.assertEqual(self.run_quiz("page", "15", str(page))[0], 0)
        self.assertEqual(len(self.net.calls("mod_quiz_view_attempt")), 2)

    def radio_page(self, seq="1", checked=""):
        html = (f'<input name="q15:4_:sequencecheck" value="{seq}">'
                f'<input type="radio" name="q15:4_answer" value="0" id="a" {checked}>'
                '<label for="a">Yes</label>'
                '<input type="radio" name="q15:4_answer" value="-1" id="clear">'
                '<label for="clear">Очистить мой выбор</label>')
        self.net.reply("POST", "mod_quiz_get_attempt_data",
                       {"questions": [{"slot": 4, "type": "multichoice", "html": html}]})

    def test_radio_clear_is_not_an_answer(self):
        self.radio_page()
        page = self.run_quiz("page", "15", "0")[1]
        self.assertEqual(page["questions"][0]["options"],
                         [{"id": "1", "text": "Yes", "selected": False}])
        path = self.tmp / "answers.json"
        path.write_text('{"4":"2"}', encoding="utf-8")
        self.radio_page()
        args = ("answer", "15", "--page", "0", "--answers", str(path), "--confirm")
        self.assertEqual(self.run_quiz(*args, "--revision", page["revision"])[0], 2)
        self.assertEqual(self.run_quiz(*args)[0], 2)
        self.assertFalse(self.net.calls("mod_quiz_save_attempt"))

    def test_changed_sequence_or_selection_blocks_save_and_finish(self):
        self.radio_page()
        revision = self.run_quiz("page", "15", "0")[1]["revision"]
        path = self.tmp / "answers.json"
        path.write_text('{"4":"1"}', encoding="utf-8")
        for seq, checked in [("2", ""), ("1", "checked")]:
            self.radio_page(seq, checked)
            rc, _ = self.run_quiz("answer", "15", "--page", "0", "--revision", revision,
                                  "--answers", str(path), "--finish", "--confirm")
            self.assertEqual(rc, 2)
        self.assertFalse(self.net.calls("mod_quiz_process_attempt"))

    def test_navigation_error_does_not_retry(self):
        self.net.reply("POST", "mod_quiz_view_attempt",
                       {"exception": "moodle_exception", "message": "Out of sequence access"})
        self.assertEqual(self.run_quiz("advance", "15", "3", "--confirm")[0], 2)
        self.assertEqual(self.net.sent[-1]["retries"], 0)

    def test_pace_respects_attempt_specific_deadline(self):
        self.net.reply("POST", "mod_quiz_get_user_attempts", {"attempts": [
            {"id": 15, "state": "inprogress", "timestart": 1000}]})
        self.net.reply("POST", "mod_quiz_get_quizzes_by_courses",
                       {"quizzes": [{"id": 12, "timelimit": 100, "timeclose": 1200}]})
        self.net.reply("POST", "mod_quiz_get_attempt_summary",
                       {"questions": [{"slot": 1, "type": "multichoice"}]})
        self.net.reply("POST", ("mod_quiz_get_attempt_access_information", "attemptid=15"),
                       {"endtime": 1020})
        rc, plan = self.run_quiz("pace", "12", "15")
        self.assertEqual(rc, 0)
        self.assertEqual(plan["target_at"], 1018)

    def test_slot_answers_without_page_cannot_finalize(self):
        path = self.tmp / "answers.json"
        for data in ('{"4":"1"}', '{}', '[]', '{'):
            path.write_text(data, encoding="utf-8")
            rc, _ = self.run_quiz("answer", "15", "--answers", str(path), "--finish", "--confirm")
            self.assertEqual(rc, 2)
        self.assertEqual(self.net.sent, [])

    def test_radio_option_maps_to_zero_with_original_sequence(self):
        self.radio_page()
        revision = self.run_quiz("page", "15", "0")[1]["revision"]
        self.radio_page()
        path = self.tmp / "answers.json"
        path.write_text('{"4":"1"}', encoding="utf-8")
        self.net.reply("POST", ("mod_quiz_save_attempt", "data[0][name]=q15:4_:sequencecheck",
                                "data[0][value]=1", "data[1][name]=q15:4_answer",
                                "data[1][value]=0"), {"status": True})
        rc, _ = self.run_quiz("answer", "15", "--page", "0", "--revision", revision,
                              "--answers", str(path), "--confirm")
        self.assertEqual(rc, 0)

    def short(self, value="", slot=4, kind="shortanswer", extra=""):
        html = (f'<div class="qtext">Fill in</div><input name="q15:{slot}_:sequencecheck"'
                f' value="1"><input type="text" name="q15:{slot}_answer" value="{value}"'
                f' {extra}>')
        return {"slot": slot, "type": kind, "html": html}

    def page_reply(self, *questions, target=1, page=0):
        self.net.reply("POST", ("mod_quiz_get_attempt_data", f"page={page}"),
                       {"questions": list(questions), "nextpage": target,
                        "attempt": {"id": 15, "state": "inprogress", "currentpage": page}})

    def step(self, *questions, answers=None, target=1):
        self.page_reply(*questions, target=target)
        revision = self.run_quiz("page", "15", "0")[1]["revision"]
        path = self.tmp / "answers.json"
        path.write_text(json.dumps(answers or {"4": "a & b"}), encoding="utf-8")
        return ("answer", "15", "--page", "0", "--revision", revision, "--answers", str(path))

    def test_next_verifies_all_slots_and_renders_next_page(self):
        questions = [self.short(), self.short("0", 5, "numerical")]
        args = self.step(*questions)
        self.page_reply(*questions)
        self.net.reply("POST", ("mod_quiz_save_attempt", "data[0][name]=q15:4_:sequencecheck",
                                "data[1][name]=q15:4_answer", "data[1][value]=a & b"),
                       {"status": True})
        self.page_reply(self.short("a &amp; b"), questions[1])
        self.net.reply("POST", ("mod_quiz_view_attempt", "page=1"), {"status": True})
        self.page_reply(self.short("2", 7, "numerical"), target=-1, page=1)
        rc, out = self.run_quiz(*args, "--next", "--confirm")
        self.assertEqual(rc, 0)
        self.assertTrue(out["verified"] and out["advanced"])
        self.assertEqual(out["page"]["questions"][0]["answer"], "2")
        self.assertIn("revision", out["page"])
        self.assertEqual(out["page"]["inspect_slots"], [])

    def test_next_stops_on_changed_earlier_answer_or_navigation(self):
        questions = [self.short(), self.short("old", 5)]
        args = self.step(*questions)
        for value, target in [("changed", 1), ("old", -1)]:
            self.page_reply(*questions)
            self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
            self.page_reply(self.short("a &amp; b"), self.short(value, 5), target=target)
            rc, out = self.run_quiz(*args, "--next", "--confirm")
            self.assertEqual(rc, 2)
            self.assertEqual(out["stage"], "verify")
            self.assertTrue(out["saved"])
            self.assertFalse(out["advanced"])
        self.assertFalse(self.net.calls("mod_quiz_view_attempt"))

    def test_verify_partial_page_but_never_advance_it(self):
        questions = [self.short(), self.short("", 5)]
        args = self.step(*questions)
        self.page_reply(*questions)
        self.assertEqual(self.run_quiz(*args, "--next", "--confirm")[0], 2)
        self.page_reply(*questions)
        self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
        self.page_reply(self.short("a &amp; b"), questions[1])
        rc, out = self.run_quiz(*args, "--verify", "--confirm")
        self.assertEqual(rc, 0)
        self.assertTrue(out["verified"])
        self.assertFalse(out["advanced"])

    def test_next_never_finishes_or_writes_during_preview(self):
        args = self.step(self.short(), target=-1)
        self.page_reply(self.short(), target=-1)
        self.assertEqual(self.run_quiz(*args, "--next")[0], 1)
        self.assertEqual(self.run_quiz(*args, "--next", "--finish", "--confirm")[0], 2)
        self.page_reply(self.short(), target=-1)
        self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
        self.page_reply(self.short("a &amp; b"), target=-1)
        rc, out = self.run_quiz(*args, "--next", "--confirm")
        self.assertEqual(rc, 0)
        self.assertEqual(out["nextpage"], -1)
        self.assertFalse(out["advanced"])
        self.assertFalse(self.net.calls("mod_quiz_process_attempt"))

    def test_changed_text_and_complex_inputs_are_not_written(self):
        args = self.step(self.short())
        self.page_reply(self.short("another"))
        self.assertEqual(self.run_quiz(*args, "--confirm")[0], 2)
        for extra in ("readonly", "disabled", '><select name="unit"></select'):
            self.page_reply(self.short(extra=extra))
            question = self.run_quiz("page", "15", "0")[1]["questions"][0]
            self.assertEqual(question["format"], "raw")
        self.assertFalse(self.net.calls("mod_quiz_save_attempt"))

    def test_uncertain_navigation_reports_stage_without_retry(self):
        args = self.step(self.short())
        self.page_reply(self.short())
        self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
        self.page_reply(self.short("a &amp; b"))
        self.net.reply("POST", "mod_quiz_view_attempt", {"exception": "error"})
        rc, out = self.run_quiz(*args, "--next", "--confirm")
        self.assertEqual(rc, 2)
        self.assertEqual(out["stage"], "advance")
        self.assertIsNone(out["advanced"])
        self.assertTrue(out["verified"])
        self.assertEqual(self.net.sent[-1]["retries"], 0)

    def test_quiz_grades_distinguish_unpublished_missing_and_zero(self):
        self.net.reply("POST", ("mod_quiz_get_quizzes_by_courses", "courseids[0]=1"),
                       {"quizzes": [{"id": i, "name": "Test"} for i in (1, 2, 3, 4)]})
        self.net.reply("POST", "core_webservice_get_site_info", {"userid": 42})
        items = [{"itemmodule": "quiz", "iteminstance": 1, "graderaw": 0},
                 {"itemmodule": "quiz", "iteminstance": 2, "graderaw": None},
                 {"itemmodule": "assign", "iteminstance": 3, "graderaw": 5}]
        self.net.reply("POST", ("gradereport_user_get_grade_items", "userid=42"),
                       {"usergrades": [{"userid": 42, "gradeitems": items}]})
        rc, rows = self.run_quiz("grades", "--course", "1", "1", "2", "3")
        self.assertEqual(rc, 0)
        self.assertEqual([r["state"] for r in rows], ["graded", "ungraded", "missing"])
        self.assertEqual(rows[0]["grade"], 0)

    def test_quiz_list_only_requests_selected_histories(self):
        self.net.reply("POST", "mod_quiz_get_quizzes_by_courses", {"quizzes": [
            {"id": 1, "name": "Test"}, {"id": 2, "name": "Test"}]})
        self.net.reply("POST", ("mod_quiz_get_user_attempts", "quizid=2"),
                       {"attempts": [{"id": 77, "state": "finished"}]})
        rc, rows = self.run_quiz("list", "--course", "1", "2", "--with-attempts")
        self.assertEqual(rc, 0)
        self.assertEqual(rows[0]["history"][0]["id"], 77)

    def test_invalid_and_mismatched_answers_stop_before_navigation(self):
        args = self.step(self.short())
        invalid = self.short("a &amp; b")
        invalid["state"] = "invalid"
        markup = self.short("a &amp; b")
        markup["html"] = '<div class="que invalid">' + markup["html"] + '</div>'
        for saved in (invalid, markup, self.short("wrong")):
            self.page_reply(self.short())
            self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
            self.page_reply(saved)
            rc, out = self.run_quiz(*args, "--confirm", "--next")
            self.assertEqual(rc, 2)
            self.assertFalse(out["verified"])
        self.assertFalse(self.net.calls("mod_quiz_view_attempt"))

    def test_next_checks_multiple_in_any_order_and_radio_by_option_id(self):
        def choices(kind, slot, checked):
            html = f'<input name="q15:{slot}_:sequencecheck" value="1">'
            for i in range(2):
                name = "answer" if kind == "radio" else f"choice{i}"
                attr = "checked" if i in checked else ""
                html += (f'<input type="{kind}" name="q15:{slot}_{name}" value="{i}"'
                         f' id="a{i}" {attr}><label for="a{i}">option {i}</label>')
            return {"slot": slot, "type": "multichoice", "html": html}

        blank = [choices("radio", 4, []), choices("checkbox", 5, [])]
        args = self.step(*blank, answers={"4": "1", "5": ["2", "1"]}, target=-1)
        self.page_reply(*blank, target=-1)
        self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
        self.page_reply(choices("radio", 4, [0]), choices("checkbox", 5, [0, 1]), target=-1)
        rc, out = self.run_quiz(*args, "--next", "--confirm")
        self.assertEqual(rc, 0)
        self.assertTrue(out["verified"])

    def test_read_error_after_navigation_preserves_progress(self):
        args = self.step(self.short())
        self.page_reply(self.short())
        self.net.reply("POST", "mod_quiz_save_attempt", {"status": True})
        self.page_reply(self.short("a &amp; b"))
        self.net.reply("POST", "mod_quiz_view_attempt", {"status": True})
        self.net.reply("POST", "mod_quiz_get_attempt_data", {"exception": "error"})
        rc, out = self.run_quiz(*args, "--next", "--confirm")
        self.assertEqual(rc, 2)
        self.assertEqual(out["stage"], "read")
        self.assertTrue(out["advanced"])
        self.assertNotIn("page", out)

    def test_refuse_duplicate_slots_in_json(self):
        with patch("sys.stdin", io.StringIO('{"4":"first","4":"last"}')):
            rc, _ = self.run_quiz("answer", "15", "--page", "0", "--revision", "r",
                                  "--answers", "-", "--confirm")
        self.assertEqual(rc, 2)
        self.assertFalse(self.net.sent)

    def test_raw_flag_data_redacts_session_key(self):
        q = self.short()
        q["html"] += '<input value="slot=4&amp;sesskey=private&amp;newstate=">'
        self.page_reply(q)
        self.assertNotIn("private", json.dumps(self.run_quiz("page", "15", "0", "--raw")))

    def test_realistic_text_form_ignores_flag_and_changing_wrapper_id(self):
        def question(wrapper):
            q = self.short()
            q["html"] = (f'<div id="{wrapper}"><input name="q15:4_:flagged" type="checkbox">'
                         '<input class="questionflagpostdata" value="slot=4&amp;sesskey=key">'
                         '<br>' + q["html"] + '</div>')
            return q

        args = self.step(question("dynamic1"))
        self.page_reply(question("dynamic2"))
        self.assertEqual(self.run_quiz(*args, "--next")[0], 1)

    def test_failed_save_does_not_verify_or_advance(self):
        args = self.step(self.short())
        self.page_reply(self.short())
        self.net.reply("POST", "mod_quiz_save_attempt", {"status": False})
        rc, out = self.run_quiz(*args, "--next", "--confirm")
        self.assertEqual(rc, 2)
        self.assertEqual(out["stage"], "save")
        self.assertIsNone(out["saved"])
        self.assertFalse(out["verified"] or out["advanced"])
        self.assertEqual(self.net.sent[-1]["retries"], 0)
