import contextlib
import io
import json

from kit.cli import main
from study.cli import build_parser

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
