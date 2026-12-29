# ruff: noqa
"""On a real Windows: does Cheddar see, pause, start and move what a browser plays?"""
import http.server, os, re, struct, subprocess, tempfile, threading, time, traceback
from pathlib import Path
from cheddar import players

folder = Path(tempfile.mkdtemp())
RATE, SECONDS = 8000, 1200
data = bytes((128 + (20 if (i // 10) % 2 else -20)) for i in range(RATE)) * SECONDS
(folder / "film.wav").write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE, 1, 8) + b"data" + struct.pack("<I", len(data)) + data)
(folder / "index.html").write_text("<title>A film to try</title><audio id=a src=film.wav autoplay controls loop></audio><script>setInterval(()=>fetch('/state?'+a.currentTime.toFixed(2)+','+a.paused),250)</script>", "utf-8")
page = {}

class Site(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a): super().__init__(*a, directory=str(folder))
    def do_GET(self):
        if self.path.startswith("/state"):
            at, paused = self.path.split("?")[1].split(",")
            page.update(at=float(at), playing=paused == "false", seen=time.time())
            self.send_response(204); self.end_headers(); return
        # ranges, so that it can be moved
        path = folder / (self.path.strip("/") or "index.html")
        if not path.exists(): self.send_error(404); return
        body, r = path.read_bytes(), re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range", ""))
        first, last = (int(r[1]), int(r[2] or len(body) - 1)) if r else (0, len(body) - 1)
        self.send_response(206 if r else 200)
        self.send_header("Content-Type", "audio/wav" if path.suffix == ".wav" else "text/html")
        self.send_header("Accept-Ranges", "bytes")
        if r: self.send_header("Content-Range", f"bytes {first}-{last}/{len(body)}")
        self.send_header("Content-Length", str(last - first + 1)); self.end_headers()
        try: self.wfile.write(body[first:last + 1])
        except OSError: pass
    def log_message(self, *a): pass

server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
threading.Thread(target=server.serve_forever, daemon=True).start()
edge = next(p for p in (Path(os.environ[v]) / "Microsoft/Edge/Application/msedge.exe" for v in ("ProgramFiles(x86)", "ProgramFiles")) if p.exists())
browser = subprocess.Popen([str(edge), f"--user-data-dir={folder / 'profile'}", "--no-first-run", "--autoplay-policy=no-user-gesture-required", f"http://127.0.0.1:{server.server_port}/"])
bad = []

def check(what, ok, more=""):
    print("ok  " if ok else "BAD ", what, more, flush=True)
    if not ok: bad.append(what)

def work():
    player = players.Windows()
    until = time.time() + 40
    while time.time() < until and not player.find(): time.sleep(1)
    check("found", player.app is not None, f"{player.app} page={page}")
    if player.app is None:
        print([s.source_app_user_model_id for s in player._sessions()]); return
    time.sleep(3)
    def compare(name, playing, near=1.0):
        t = time.time(); n = player.now(); took = time.time() - t
        check(name, n is not None and n.playing is playing and page["playing"] is playing and n.at is not None and abs(n.at - page["at"]) < near, f"{n} page={page} took={took:.3f}")
    compare("where it is", True)
    check("title and length", "A film to try" in player.now().title and abs(player.now().length - SECONDS) < 1)
    check("pause", player.pause()); time.sleep(1); compare("paused", False)
    check("pause again changes nothing", player.pause() in (True, False)); time.sleep(.7); compare("still paused", False)
    check("seek", player.seek(600)); time.sleep(1); compare("moved while paused", False); check("at 600", abs(page["at"] - 600) < 1)
    check("play", player.play()); time.sleep(1.5); compare("plays", True)
    check("seek", player.seek(60)); time.sleep(1.5); compare("moved while playing", True); check("near 60", 60 <= page["at"] < 64)
    time.sleep(10); compare("after ten seconds more", True)
    found = []
    t = threading.Thread(target=lambda: found.append(player.now())); t.start(); t.join(5)
    check("from another thread", bool(found and found[0]))

try:
    work()
except Exception:
    traceback.print_exc(); bad.append("error")
finally:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(browser.pid)], capture_output=True)
gone = players.Windows(); time.sleep(3)
try: check("nothing there when it's closed", not gone.find())
except Exception: traceback.print_exc(); bad.append("closed")
raise SystemExit(f"bad: {bad}" if bad else 0)
