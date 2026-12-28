"""Temporary: the whole offline brain on a real Windows machine."""
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from cheddar import ownbrain
from cheddar.store import Store

D = Path(tempfile.mkdtemp())
if len(sys.argv) > 1:       # the child that dies without saying goodbye
    o = ownbrain.OwnBrain(Store(D / "t.db"), folder=Path(sys.argv[1]))
    o._start()
    print(o.process.pid, flush=True)
    time.sleep(60)
o = ownbrain.OwnBrain(Store(D / "t.db"), folder=D / "own", note=lambda s: print("NOTE", s))
t = time.time()
o.install()
while o.progress is not None:
    time.sleep(10)
    print("progress", o.progress, round(time.time() - t), flush=True)
assert o.installed, o.trouble
o.playing = lambda: False
for q, m in (("where is my passport", "The passport is in the grey box in the wardrobe."), ("Πόσα πόδια έχει μια αράχνη;", ""), ("turn my kitchen lights purple", ""), ("why is the sky blue", "")):
    t = time.time()
    print(q, "->", o.answer(q, m), round(time.time() - t, 1), "s", flush=True)
print(o.translate("αγόρασα χθες το κόκκινο ποδήλατο", "English"))
o.stop()
o.stopping.clear()
o.playing = lambda: True
t = time.time()
print("while playing:", o.answer("how many legs does a spider have"), round(time.time() - t, 1), "s")
o.stop()
print((o.folder / "last-start.txt").read_text("utf-8", "replace")[:3000])
child = subprocess.Popen([sys.executable, __file__, str(o.folder)], stdout=subprocess.PIPE, text=True)
pid = child.stdout.readline().strip()
alive = lambda: pid in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout  # noqa: E731
print("server", pid, "alive", alive())
assert alive()
child.kill()
time.sleep(3)
assert not alive(), "it outlived Cheddar"
print("it died with Cheddar")
o.remove()
print("gone", not o.folder.exists())
