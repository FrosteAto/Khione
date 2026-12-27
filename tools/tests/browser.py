"""A real browser (Qt's, the one Falkon uses) for the tests: no window, and no way out to
the internet.

    with Browser({"/index.html": Path(...), "/data.json": b"{}"}) as browser:
        browser.open("/index.html", width=390)
        browser.js("return document.title")

It runs as a program of its own, so a browser that falls over is a failed test and not the
end of the run. Anything a page asks another address for is refused and noted in
.outside(), unless `instead` says which of the test's own files to answer with.
"""
import itertools
import json
import mimetypes
import os
import queue
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from importlib.util import find_spec
    MISSING = "" if find_spec("PySide6") and find_spec("PySide6.QtWebEngineWidgets") else "Qt's browser isn't installed"
except ImportError:
    MISSING = "Qt's browser isn't installed"

# Runs before anything in the page: `now` holds the clock at one moment (it still ticks),
# `speed` makes waiting shorter.
CLOCK = """(() => {
  const now = %s, speed = %s;
  const Real = Date, began = Real.now(), later = window.setTimeout, every = window.setInterval;
  if (now !== null) {
    const time = () => now + Real.now() - began;
    window.Date = class extends Real {
      constructor(...a) { a.length ? super(...a) : super(time()); }
      static now() { return time(); }
    };
  }
  if (speed !== 1) {
    window.setTimeout = (f, ms, ...a) => later(f, (ms || 0) / speed, ...a);
    window.setInterval = (f, ms, ...a) => every(f, Math.max(1, (ms || 0) / speed), ...a);
  }
})();"""

# Everything on a page that shouldn't be there. `root` is the page (or the part of it to look at),
# and `panel` the element around it.
WRONG = r"""
const wrong = [], bad = /undefined|\bNaN\b|\[object |Invalid Date|\bnull\b|\bInfinity\b/;
const ids = new Set();
for (const e of root.querySelectorAll("*")) {
  if (e.tagName === "STYLE" || e.tagName === "SCRIPT") continue;
  const name = e.tagName.toLowerCase() + (e.id ? "#" + e.id : e.className && e.className.baseVal === undefined ? "." + e.className : "");
  for (const node of e.childNodes) if (node.nodeType === 3 && bad.test(node.data)) wrong.push(`${name} says ${node.data.trim()}`);
  for (const a of e.attributes) if (bad.test(a.value)) wrong.push(`${name} has ${a.name}="${a.value}"`);
  if (e.hidden && getComputedStyle(e).display !== "none") wrong.push(`${name} is hidden, but there to see`);
  if (e.id && ids.has(e.id)) wrong.push(`${name} is there twice`);
  ids.add(e.id);
}
for (const use of root.querySelectorAll("use")) {
  const to = use.getAttribute("href");
  if (!ids.has(to.slice(1))) wrong.push(`nothing is called ${to}`);
}
for (const e of root.querySelectorAll("label[for]")) if (!ids.has(e.htmlFor)) wrong.push(`a label for ${e.htmlFor}, which isn't there`);
for (const e of root.querySelectorAll("button, a, input, select, textarea")) {
  if (!(e.getAttribute("aria-label") || e.textContent.trim() && e.tagName !== "SELECT" && e.tagName !== "TEXTAREA"
        || e.labels && e.labels.length || e.placeholder || e.title)) wrong.push(`${e.outerHTML.slice(0, 120)} has no name`);
}
for (const e of root.querySelectorAll("a[href]")) if (!/^(https?|smb):/.test(e.getAttribute("href"))) wrong.push(`a link to ${e.getAttribute("href")}`);
const wide = document.scrollingElement;
if (wide.scrollWidth > wide.clientWidth) {
  const inside = (e) => { for (e = e.parentElement; e; e = e.parentElement) if (getComputedStyle(e).overflowX !== "visible") return true; };
  const over = [...root.querySelectorAll("*")].filter((e) => e.getBoundingClientRect().right > wide.clientWidth && !inside(e)).slice(-3);
  wrong.push(`${wide.scrollWidth} wide on a screen of ${wide.clientWidth}: ` + over.map((e) => `${e.tagName}#${e.id}.${e.getAttribute("class")}`));
}
return wrong;
"""
# What can be made out: every bit of text against what's behind it, and whether something cuts it
# off or covers it.
UNREADABLE = r"""
for (const a of document.getAnimations()) try { a.finish(); } catch { a.cancel(); }
const wrong = [], pen = document.createElement("canvas").getContext("2d", {willReadFrequently: true});
const colour = (css) => { pen.clearRect(0, 0, 1, 1); pen.fillStyle = css; pen.fillRect(0, 0, 1, 1); return [...pen.getImageData(0, 0, 1, 1).data]; };
const over = (top, under) => top.slice(0, 3).map((c, i) => c * top[3] / 255 + under[i] * (1 - top[3] / 255));
const light = (c) => { const [r, g, b] = c.map((v) => (v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const up = (e) => e.parentElement || (e.getRootNode() === root ? panel : null);
const behind = (e) => {
  const layers = [];
  for (; e; e = e === panel ? null : up(e)) {
    const style = getComputedStyle(e);
    if (style.backgroundImage !== "none" && e !== panel && !style.backgroundImage.includes("data:")) return null;  // a gradient: can't say
    layers.push(colour(style.backgroundColor));
    if (layers.at(-1)[3] === 255) break;
  }
  return layers.reduceRight((under, layer) => over(layer, under), [255, 255, 255]);
};
const menu = root.getElementById("khione-mobile-menu-btn"), button = menu ? menu.getBoundingClientRect() : {};
const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT), seen = new Set();
while (walk.nextNode()) {
  const text = walk.currentNode, e = text.parentElement, said = text.data.trim();
  if (!said || said === "—" || !e || e.closest("style, script, svg, .sr-only, #khione-mobile-menu-btn, option, :disabled") || !e.checkVisibility({visibilityProperty: true})) continue;
  const range = document.createRange();
  range.selectNodeContents(text);
  const box = range.getBoundingClientRect(), style = getComputedStyle(e);
  if (!box.width) continue;
  const back = behind(e);
  if (back) {
    const ink = over(colour(style.color), back), [a, b] = [light(ink), light(back)].sort((x, y) => y - x), ratio = (a + 0.05) / (b + 0.05);
    const key = `.${e.className} ${ink.map(Math.round)} on ${back.map(Math.round)}`;
    if (ratio < limit && !seen.has(key)) { seen.add(key); wrong.push(`"${said.slice(0, 40)}" is hard to read (${ratio.toFixed(1)}): ${key}`); }
  }
  for (let p = up(e); p && p !== panel; p = up(p)) {
    const s = getComputedStyle(p);
    if (s.overflowY === "visible" && s.overflowX === "visible") continue;
    const clip = p.getBoundingClientRect();
    if (s.overflowY === "hidden" && (box.top < clip.top - 2 || box.bottom > clip.bottom + 2)
        || s.overflowX === "hidden" && (box.left < clip.left - 2 || box.right > clip.right + 2)) wrong.push(`"${said.slice(0, 40)}" is cut off by .${p.className}`);
    if (s.overflowY !== "hidden" || s.overflowX !== "hidden") break;  // it scrolls
  }
  if (button.width && box.left < button.right - 2 && box.right > button.left + 2 && box.top < button.bottom - 2 && box.bottom > button.top + 2)
    wrong.push(`"${said.slice(0, 40)}" is under the menu button`);
}
return wrong;
"""


class Broken(Exception):
    """The page couldn't be loaded, or the code run in it failed."""


class Browser:
    def __init__(self, files, instead=()):
        self.files, self.asked = dict(files), []
        browser = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                path = self.path.split("?")[0]
                browser.asked.append(self.path)
                body = browser.files.get(path)
                kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
                if isinstance(body, Path):
                    body = body.read_bytes()
                self.send_response(404 if body is None else 200)
                self.send_header("Content-Type", kind + ("; charset=utf-8" if kind.startswith("text/") else ""))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body or b"")

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.handle_error = lambda *_: None  # a page that left before its file arrived
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.home = f"http://127.0.0.1:{self.server.server_port}"
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QTWEBENGINE_DISABLE_SANDBOX": "1",
               "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu --disable-dev-shm-usage --lang=en-GB",
               "LANGUAGE": "en_GB", "QT_LOGGING_RULES": "*=false"}
        self.child = subprocess.Popen([sys.executable, __file__, self.home, json.dumps(dict(instead))], text=True,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.answers, self.said = queue.Queue(), []
        threading.Thread(target=lambda: [self.answers.put(line) for line in self.child.stdout] + [self.answers.put("")],
                         daemon=True).start()
        threading.Thread(target=lambda: self.said.extend(self.child.stderr), daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.child.poll() is None:
            self.child.stdin.close()
            try:
                self.child.wait(10)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
        for pipe in (self.child.stdin, self.child.stdout, self.child.stderr):
            pipe.close()
        self.server.shutdown()
        self.server.server_close()

    def ask(self, what, seconds=60, **more):
        try:
            self.child.stdin.write(json.dumps({"do": what, **more}) + "\n")
            self.child.stdin.flush()
            line = self.answers.get(timeout=seconds)
        except (OSError, queue.Empty):
            line = ""
        if not line:
            raise Broken(f"the browser stopped answering ({what})\n" + "".join(self.said[-20:]))
        answer = json.loads(line)
        if "error" in answer:
            raise Broken(answer["error"])
        return answer["value"]

    def open(self, path, width=1280, height=900, now=None, speed=1):
        """Loads a page, forgetting what went before. `now` is seconds since 1970."""
        self.ask("open", url=self.home + path, width=width, height=height,
                 clock=CLOCK % (json.dumps(now and now * 1000), speed))

    def js(self, code, **values):
        """What `return` in the code gives; the code may await. Values are there under their names."""
        names = "".join(f"const {name} = {json.dumps(value)};" for name, value in values.items())
        return self.ask("js", code=names + code)

    def until(self, condition, **values):
        """Waits (10 seconds at most) for an expression to come true."""
        self.js("for (let i = 0; i < 1000; i++) { if (%s) return; await new Promise((r) => __later(r, 10)); }"
                "throw new Error('still not so: ' + %s);" % (condition, json.dumps(condition)), **values)

    def size(self, width, height=900):
        self.ask("size", width=width, height=height)

    def said_by_page(self):
        """Errors and warnings since the last time this was asked."""
        return self.ask("said")

    def outside(self):
        """Other addresses asked for since the last time this was asked."""
        return self.ask("outside")

    def questions(self, answer=True):
        """The confirm() questions asked since the last time, and how to answer from now on."""
        return self.ask("questions", answer=answer)

    def picture(self, path):
        self.ask("picture", path=str(path))


def child(home, instead):
    os.environ.setdefault("XDG_RUNTIME_DIR", "/tmp")
    from PySide6.QtCore import QEventLoop, QSocketNotifier, QTimer, QUrl
    from PySide6.QtWebEngineCore import (QWebEnginePage, QWebEngineProfile, QWebEngineScript,
                                         QWebEngineUrlRequestInterceptor)
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QApplication
    app = QApplication(["khione-tests"])
    outside, said, asked, answer = [], [], [], [True]

    class Gate(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, info):
            url = info.requestUrl().toString()
            if url.startswith((home + "/", "data:", "blob:")):
                return
            outside.append(url)
            for start, path in instead.items():
                if url.startswith(start):
                    return info.redirect(QUrl(home + path))
            info.block(True)

    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line, source):
            if level != QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel and "ERR_BLOCKED_BY" not in message:
                said.append(f"{message} ({source.removeprefix(home)}:{line})")

        def javaScriptConfirm(self, origin, message):
            asked.append(message)
            return answer[0]

    profile, gate, view = QWebEngineProfile(), Gate(), QWebEngineView()
    profile.setUrlRequestInterceptor(gate)
    profile.setHttpAcceptLanguage("en-GB")
    page = Page(profile, view)
    view.setPage(page)
    numbers = itertools.count()

    def wait_for(start, seconds=30):
        """Runs `start` with something to call when it's done, and gives what that was called with."""
        loop, got = QEventLoop(), []
        start(lambda *a: (got.append(a), loop.quit()))
        if not got:
            QTimer.singleShot(seconds * 1000, loop.quit)
            loop.exec()
        if not got:
            raise TimeoutError("nothing happened for 30 seconds")
        return got[0]

    def load(url):
        def start(finish):
            page.loadFinished.connect(finish)
            page.setUrl(QUrl(url))
        try:
            return wait_for(start)[0]
        finally:
            page.loadFinished.disconnect()

    def do(what, o):
        if what == "open":
            script = QWebEngineScript()
            script.setSourceCode("window.__later = window.setTimeout.bind(window);" + o["clock"])
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            page.scripts().clear()
            page.scripts().insert(script)
            view.resize(o["width"], o["height"])
            view.show()
            load("about:blank")
            for noted in (outside, said, asked):
                noted.clear()
            if not load(o["url"]):
                raise RuntimeError(f"{o['url']} didn't load")
        elif what == "js":
            n = next(numbers)
            page.runJavaScript(f"window.__got = window.__got || {{}}; (async () => {{ {o['code']}\n }})().then("
                               f"(v) => __got[{n}] = JSON.stringify({{value: v === undefined ? null : v}}),"
                               f"(e) => __got[{n}] = JSON.stringify({{error: String(e && e.stack || e)}}));")
            for _ in range(3000):
                got = wait_for(lambda finish: page.runJavaScript(f"(window.__got || {{}})[{n}] || ''", 0, finish))[0]
                if got:
                    got = json.loads(got)
                    if "error" in got:
                        raise RuntimeError(got["error"])
                    return got["value"]
                wait_for(lambda finish: QTimer.singleShot(5, finish))
            raise TimeoutError(f"still running: {o['code'][:200]}")
        elif what == "size":
            view.resize(o["width"], o["height"])
            wait_for(lambda finish: QTimer.singleShot(100, finish))
        elif what == "picture":
            wait_for(lambda finish: QTimer.singleShot(200, finish))
            view.grab().save(o["path"])
        elif what == "questions":
            answer[0] = o["answer"]
            return take(asked)
        else:
            return take({"said": said, "outside": outside}[what])

    def take(noted):
        had = list(noted)
        noted.clear()
        return had

    def heard():
        line = sys.stdin.readline()
        if not line:
            return app.quit()
        o = json.loads(line)
        try:
            answer_ = {"value": do(o["do"], o)}
        except Exception as e:
            answer_ = {"error": str(e)}
        print(json.dumps(answer_), flush=True)

    notifier = QSocketNotifier(0, QSocketNotifier.Type.Read)
    notifier.activated.connect(heard)
    app.exec()
    sys.stdout.flush()
    os._exit(0)  # Qt's browser grumbles, or worse, when it's taken apart in Python's order


if __name__ == "__main__":
    child(sys.argv[1], json.loads(sys.argv[2]))
