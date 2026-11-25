import contextlib
import io
import json

from kit.cli import main
from study.cli import build_parser
from study.quiz import pacing

from .fakes import MoodleCase


class QuizTest(MoodleCase):
    def run_quiz(self, *args):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = main(build_parser(), lambda: self.cfg, ["--json", "quiz", *args])
        return rc, json.loads(stdout.getvalue())

    def access(self):
        self.net.reply("POST", "mod_quiz_get_quiz_access_information", {"canattempt": True})
        self.net.reply("POST", "mod_quiz_get_user_attempts", {"attempts": []})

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
        rc, _ = self.run_quiz("answer", "15", "--page", "0", "--answers", str(answers), "--confirm")
        self.assertEqual(rc, 0)

    def test_pace_uses_start_time_and_finishes_at_sixty_percent(self):
        plan = pacing(1000, 100, 1200, [1, 3, 4], 1015)
        self.assertEqual(plan["target_at"], 1060)
        self.assertEqual(plan["remaining_to_target_seconds"], 45)
        self.assertEqual(plan["checkpoints"][-1], {"slot": 4, "at": 1060})

    def test_pace_without_timer_and_near_close(self):
        self.assertEqual(pacing(1000, 0, 0, [1, 2], 1000)["target_at"], 1030)
        plan = pacing(1000, 100, 1020, [1, 2], 1019)
        self.assertEqual(plan["target_at"], 1018)
        self.assertEqual(plan["remaining_to_target_seconds"], 0)
