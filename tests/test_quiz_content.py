import base64
import json
from pathlib import Path

from kit.config import ToolError
from study import quiz_media
from study.quiz_form import describe_page, encode

from .fakes import MoodleCase, patch

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
                       "+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def choice(src):
    return {"slot": 3, "type": "multichoice", "html": (
        '<div class="qtext">Что на схеме?<img src="/pluginfile.php/1/q.png"></div>'
        '<input name="q1:3_:sequencecheck" value="4">'
        '<input type="radio" name="q1:3_answer" value="0" aria-labelledby="num pic">'
        f'<span id="num">a.</span><span id="pic"><img src="{src}" alt=""></span>'
        '<label><img alt="Схема" src="/pluginfile.php/1/q.png">'
        '<input type="radio" name="q1:3_answer" value="1" checked></label>')}


class ContentTest(MoodleCase):
    def setUp(self):
        super().setUp()
        patch(self, quiz_media.tempfile, "mkdtemp", lambda **_kw: str(self.tmp))

    def test_picture_options_stay_bound_and_duplicate_downloads_are_skipped(self):
        src = "/webservice/pluginfile.php/1/a.png?x=1&amp;token=old"
        forms, revision = describe_page([choice(src)])
        q = forms["3"][0]
        self.net.reply("GET", "https://tuis.example/webservice/pluginfile.php/1/q.png?token=", PNG)
        self.net.reply("GET", "/1/a.png?x=1&token=test-token", PNG)
        quiz_media.resolve(self.m, [q])
        self.assertIn("[img:1]", q["text"])
        self.assertEqual(q["options"][0]["text"], "a. [img:2]")
        self.assertEqual(q["options"][1]["text"], "[img:3] Схема")
        self.assertTrue(q["options"][1]["selected"])
        paths = [Path(img["path"]) for img in q["images"]]
        self.assertEqual(paths[0], paths[2])
        self.assertNotEqual(paths[0], paths[1])
        self.assertEqual(paths[1].read_bytes(), PNG)
        self.assertNotIn("token=", json.dumps(q))
        self.assertEqual(encode(forms, {"3": "1"})["q1:3_answer"], "0")
        self.assertNotEqual(revision, describe_page([choice("/pluginfile.php/changed")])[1])

    def test_partial_failure_does_not_hide_other_images_or_leak_credentials(self):
        inline = "data:image/png;base64," + base64.b64encode(PNG).decode()
        sources = ["https://outside.example/pluginfile.php/1/x", "/pluginfile.php/1/login",
                   "/pluginfile.php/1/fail", inline, "", "data:image/png;base64,???"]
        q = {"images": [{"source": s} for s in sources]}
        self.net.reply("GET", "/login?", b"<html>login</html>")
        self.net.reply("GET", "/fail?", ToolError("moodle", "test-token"))
        quiz_media.resolve(self.m, [q])
        self.assertEqual(len(self.net.sent), 2)
        self.assertEqual([i for i, a in enumerate(q["images"]) if "path" in a], [3])
        self.assertEqual(sum("error" in a for a in q["images"]), 5)
        self.assertNotIn("test-token", json.dumps(q))

    def test_complex_questions_keep_markup_settings_and_saved_fields(self):
        html = ('<table><tr><td>x<sup>2</sup></td><td><select name="q1:1_sub0">'
                '<option value="1" selected>A</option></select></td></tr></table>'
                '<audio src="a?token=private"></audio><math><mi>x</mi></math>'
                '<textarea name="q1:1_answer">Ответ</textarea><script>init()</script>')
        q = {"slot": 1, "type": "match", "html": html, "settings": "{}", "responsefileareas": []}
        shown = describe_page([q])[0]["1"][0]
        self.assertEqual(shown["format"], "raw")
        self.assertEqual(shown["settings"], "{}")
        self.assertIn("selected", shown["html"])
        self.assertIn("Ответ", shown["html"])
        self.assertNotIn("private", shown["html"])
        self.assertNotIn("init()", shown["html"])
        self.assertTrue({"table", "sup", "audio", "math"} <= set(shown["inspect_html"]))

    def test_svg_with_renderer_keeps_original_and_png(self):
        def render(args, **_kwargs):
            Path(args[-1]).write_bytes(PNG)

        patch(self, quiz_media.shutil, "which", lambda _name: "/bin/renderer")
        patch(self, quiz_media.subprocess, "run", render)
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        self.net.reply("GET", "/diagram.svg?", svg)
        image = {"source": "/pluginfile.php/1/diagram.svg"}
        quiz_media.resolve(self.m, [{"images": [image]}])
        self.assertEqual(Path(image["svg"]).read_bytes(), svg)
        self.assertEqual(Path(image["path"]).read_bytes(), PNG)
        self.assertNotIn("error", image)

    def test_svg_without_renderer_preserves_source_and_warns(self):
        patch(self, quiz_media.shutil, "which", lambda _name: None)
        svg = b'<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"></svg>'
        self.net.reply("GET", "/diagram.svg?", svg)
        image = {"source": "/pluginfile.php/1/diagram.svg"}
        quiz_media.resolve(self.m, [{"images": [image]}])
        self.assertEqual(Path(image["svg"]).read_bytes(), svg)
        self.assertIn("error", image)
        self.assertNotIn("path", image)

    def test_moodle_flag_is_not_a_missing_diagram(self):
        q = choice("/pluginfile.php/1/a.png")
        q["html"] = ('<img class="questionflagimage" src="/theme/image.php/i/unflagged" alt="">'
                     + q["html"])
        shown = describe_page([q])[0]["3"][0]
        self.assertEqual(len(shown["images"]), 3)
        self.assertIn("[img:1]", shown["text"])
        self.assertNotIn("inspect_html", shown)

    def test_query_file_and_prompt(self):
        self.net.reply("GET", "/webservice/pluginfile.php?file=%2F1%2Fa.png&token=", PNG)
        self.assertEqual(quiz_media.fetch(self.m, "/pluginfile.php?file=/1/a.png"), PNG)
        q = choice("/pluginfile.php/1/x")
        q["html"] += '<div class="prompt">Выберите два</div>'
        self.assertEqual(describe_page([q])[0]["3"][0]["prompt"], "Выберите два")

    def test_blocked_slot_without_html_is_not_lost(self):
        q = {"slot": 4, "blockedbyprevious": True}
        shown = describe_page([q])[0]["4"][0]
        self.assertTrue(shown["blockedbyprevious"])
        self.assertEqual(shown["format"], "raw")
