import time

import cv2
import numpy as np
import pytest

from cheddar import camera
from cheddar.camera import Camera, expand, looks_broken, redact


def solid(b, g, r):
    return np.full((48, 64, 3), (b, g, r), np.uint8)


def test_looks_broken():
    assert looks_broken(solid(0, 150, 0)) and looks_broken(solid(1, 1, 1)) and looks_broken(None)
    assert not looks_broken(solid(100, 110, 100)) and not looks_broken(solid(4, 5, 4))


def test_brand_shorthand_escapes_passwords():
    assert expand("tapo:me:p@ss/1@192.168.1.5") == "rtsp://me:p%40ss%2F1@192.168.1.5:554/stream1"
    assert expand("rtsp://x/y") == "rtsp://x/y" and expand("0") == "0"


def test_passwords_never_printed():
    assert "secret" not in redact("rtsp://me:secret@192.168.1.5/stream1")


def wait_for(cam, seconds=5):
    until = time.time() + seconds
    while cam.latest()[0] is None and time.time() < until:
        time.sleep(0.02)
    return cam.latest()[0]


def test_photo_and_video_files(tmp_path):
    cv2.imwrite(str(tmp_path / "a.png"), solid(10, 120, 200))
    out = cv2.VideoWriter(str(tmp_path / "a.avi"), cv2.VideoWriter.fourcc(*"MJPG"), 25, (64, 48))
    for _ in range(5):
        out.write(solid(10, 120, 200))
    out.release()
    for name in ("a.png", "a.avi"):
        cam = Camera(tmp_path / name)
        cam.start()
        frame = wait_for(cam)
        assert frame is not None and abs(int(frame[20, 20, 2]) - 200) < 8, name
        _, before = cam.latest()
        time.sleep(1.2)
        assert cam.latest()[1] > before + 1, "keeps going past the end of a short video"
        cam.stop()
        assert cam.latest()[0] is None


class FakeDevice:
    """A webcam that is green unless asked for YUYV at 1280x720."""
    opened, released = 0, 0

    def __init__(self, index, backend):
        FakeDevice.opened += 1
        self.set_to = {}

    def isOpened(self):
        return True

    def set(self, prop, value):
        self.set_to[prop] = value

    def read(self):
        good = (self.set_to.get(cv2.CAP_PROP_FOURCC) == cv2.VideoWriter.fourcc(*"YUYV")
                and self.set_to[cv2.CAP_PROP_FRAME_WIDTH] == 1280)
        return True, solid(90, 100, 110) if good else solid(0, 160, 0)

    def release(self):
        FakeDevice.released += 1


def test_negotiation_skips_green_formats_and_releases_them(monkeypatch):
    monkeypatch.setattr(camera.cv2, "VideoCapture", FakeDevice)
    monkeypatch.setattr(camera, "FIRST_WARMUP_SECONDS", 0)
    FakeDevice.opened = FakeDevice.released = 0
    capture = camera.open_webcam(0)
    assert capture.set_to[cv2.CAP_PROP_FRAME_WIDTH] == 1280
    assert FakeDevice.opened - FakeDevice.released == 1


def test_a_format_that_only_gives_green_is_given_up(monkeypatch):
    """The options that suited the last camera."""
    monkeypatch.setattr(camera.cv2, "VideoCapture", FakeDevice)
    monkeypatch.setattr(camera, "WARMUP_SECONDS", 0)
    monkeypatch.setattr(camera, "FIRST_WARMUP_SECONDS", 0)
    found = camera.open_webcam(0, 1920, 1080, "MJPG").set_to
    assert (found[cv2.CAP_PROP_FOURCC], found[cv2.CAP_PROP_FRAME_WIDTH]) == (cv2.VideoWriter.fourcc(*"YUYV"), 1280)
    assert camera.attempts(0, 1920, 1080, "MJPG")[0][1:] == ("MJPG", 1920, 1080)


def test_a_camera_that_starts_black_gets_a_moment(monkeypatch):
    class Slow:
        reads = 0

        def read(self):
            self.reads += 1
            return True, solid(90, 100, 110) if self.reads > 20 else solid(0, 0, 0)
    assert not camera.looks_broken(camera._warm(Slow()))


def test_windows_cameras_that_only_directshow_has(monkeypatch):
    """Each system counts for itself: the same number can be another camera."""
    names = {cv2.CAP_MSMF: {0: "Logitech"}, cv2.CAP_DSHOW: {0: "Camo", 1: "Logitech"}}
    monkeypatch.setattr(camera.sys, "platform", "win32")
    monkeypatch.setattr(camera, "_names", names.get)
    assert camera.list_cameras() == [(0, "Logitech"), (700, "Camo")]
    assert camera._ways(0) == [("Media Foundation", cv2.CAP_MSMF, 0), ("DirectShow", cv2.CAP_DSHOW, 1)]
    assert camera._ways(700) == [("DirectShow", cv2.CAP_DSHOW, 0)]
    names[cv2.CAP_MSMF], names[cv2.CAP_DSHOW] = {0: "Cam", 1: "Cam"}, {0: "Cam", 1: "Cam"}
    assert camera._ways(1)[1][2] == 1 and len(camera.list_cameras()) == 2
    names[cv2.CAP_MSMF] = names[cv2.CAP_DSHOW] = None
    assert [w[2] for w in camera._ways(2)] == [2, 2]


@pytest.mark.parametrize("source, expected", [("auto", "can't find a camera"), ("7", "black or green picture"), ("logitech", "called logitech")])
def test_missing_camera_is_a_sentence(monkeypatch, source, expected):
    monkeypatch.setattr(camera, "list_cameras", lambda: [])
    monkeypatch.setattr(camera, "open_webcam", lambda *a: None)
    cam = Camera(source)
    cam.start()
    until = time.time() + 3
    while not cam.problem and time.time() < until:
        time.sleep(0.02)
    assert expected in cam.status()
    cam.stop()


def test_stale_pictures_are_not_trusted():
    cam = Camera("device:x")
    cam.push(solid(9, 9, 9))
    assert cam.latest()[0] is not None
    cam.at -= 60
    assert cam.latest()[0] is None


def test_camtest_waits_for_an_app_to_wake_up(monkeypatch, tmp_path, capsys):
    """Camo and the like: black until a few seconds after somebody connects."""
    from cheddar import cli
    born = time.time()

    class Waking(FakeDevice):
        def read(self):
            time.sleep(0.005)
            return True, solid(90, 100, 110) if time.time() - born > 2.5 else solid(0, 0, 0)
    monkeypatch.setattr(camera.cv2, "VideoCapture", Waking)
    monkeypatch.setattr(camera, "list_cameras", lambda: [(0, "Camo")])
    monkeypatch.chdir(tmp_path)
    assert cli.main(["camtest", "--camera", "0"]) == 0
    out = capsys.readouterr().out
    assert "-- 0: Camo" in out and "--format MJPG --width 1920 --height 1080" in out.splitlines()[-1]
