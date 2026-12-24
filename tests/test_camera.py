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
    FakeDevice.opened = FakeDevice.released = 0
    capture = camera.open_webcam(0)
    assert capture.set_to[cv2.CAP_PROP_FRAME_WIDTH] == 1280
    assert FakeDevice.opened - FakeDevice.released == 1


@pytest.mark.parametrize("source, expected", [("auto", "can't find a camera"), ("7", "usable picture"), ("logitech", "called logitech")])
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
    cam = Camera("browser")
    cam.push(solid(9, 9, 9))
    assert cam.latest()[0] is not None
    cam.at -= 60
    assert cam.latest()[0] is None
