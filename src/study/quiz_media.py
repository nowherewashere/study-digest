import base64
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qsl, unquote_to_bytes, urlencode, urljoin, urlsplit

from kit import net
from kit.config import ToolError

SECRET = re.compile(r"(?i)((?:[?&]|&amp;)(?:ws)?token=)[^&\s\"'<>]+")
SIGNATURES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg",
              b"GIF87a": "gif", b"GIF89a": "gif", b"BM": "bmp"}


def redact(html):
    return SECRET.sub(r"\1REDACTED", html)


def fetch(moodle, source):
    if source.startswith("data:image/"):
        header, _, payload = source.partition(",")
        data = unquote_to_bytes(payload)
        return base64.b64decode(data, validate=True) if header.endswith(";base64") else data
    base = urlsplit(moodle.base)
    url = urlsplit(urljoin(moodle.base + "/", source))
    if (url.scheme, url.netloc) != (base.scheme, base.netloc):
        raise ValueError
    path = url.path
    params = [(k, v) for k, v in parse_qsl(url.query) if k.lower() not in {"token", "wstoken"}]
    plugin = base.path + "/pluginfile.php"
    endpoint = base.path + "/webservice/pluginfile.php"
    if path == plugin or path.startswith(plugin + "/"):
        path = endpoint + path[len(plugin):]
    if not (path.startswith(endpoint + "/") or (path == endpoint and "file" in dict(params))):
        raise ValueError
    params.append(("token", moodle.cfg.token("TUIS_TOKEN")))
    target = url._replace(path=path, query=urlencode(params), fragment="").geturl()
    return net.raw(target, "moodle", timeout=4, where="quiz image")


def extension(data):
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    return next((ext for sig, ext in SIGNATURES.items() if data.startswith(sig)), None)


def resolve(moodle, questions):
    images = [img for q in questions for img in q.get("images", [])]
    if not images:
        return
    sources = list(dict.fromkeys(img["source"] for img in images))
    folder = None

    def download(source):
        try:
            return fetch(moodle, source)
        except (ToolError, ValueError, OSError):
            return b""

    results = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i, data in enumerate(pool.map(download, sources)):
            ext = extension(data)
            if ext:
                try:
                    folder = folder or Path(tempfile.mkdtemp(prefix="study-quiz-"))
                    path = folder / f"{i + 1}.{ext}"
                    path.write_bytes(data)
                    results[sources[i]] = str(path)
                except OSError:
                    continue
    for img in images:
        source = img.pop("source")
        if source in results:
            img["path"] = results[source]
        else:
            img["error"] = "Не удалось получить изображение; проверьте HTML и страницу ТУИС"
