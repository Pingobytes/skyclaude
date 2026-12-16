"""Live screen video from the desktop portal. Runs in the system Python
(python3-gi, python3-dbus, gstreamer1.0-pipewire).

argv: token file, longest edge, frame file (shared memory).
stdout, one JSON line each: {"stream": {...}} once, then {"f": [seq, slot, w, h, t]}
per video frame (t = time.monotonic), {"g": [seq, slot, t]} for the same picture
in full size and gray (for eyes_worker.py), or {"error": "..."}.

The frame file holds SLOTS pictures in RGB. KDE asks once which screen to
share. The portal's restore token lets later runs skip that question; it can
be withdrawn in System Settings.
"""
import json
import mmap
import os
import sys
import time

import dbus
import gi
from dbus.mainloop.glib import DBusGMainLoop

gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

SLOTS = 6
PORTAL = "org.freedesktop.portal.Desktop"
SCREENCAST = "org.freedesktop.portal.ScreenCast"


def emit(**msg) -> None:
    try:
        os.write(1, json.dumps(msg).encode() + b"\n")
    except BrokenPipeError:
        os._exit(0)


def fail(text: str) -> None:
    emit(error=text)
    os._exit(1)


class Worker:
    def __init__(self, token_file: str, max_edge: int, shm: str) -> None:
        self.token_file, self.max_edge, self.shm_path = token_file, max_edge, shm
        self.bus = dbus.SessionBus()
        self.portal = dbus.Interface(self.bus.get_object(PORTAL, "/org/freedesktop/portal/desktop"), SCREENCAST)
        self.seq, self.n, self.map = 0, 0, None

    def request(self, method, *args, options=None, then=None) -> None:
        self.n += 1
        token = f"skyclaude{os.getpid()}_{self.n}"
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

        def response(code, results):
            match.remove()
            if code:
                fail("screen sharing was not allowed" if code == 1 else "the screen-share request ended")
            then(results)

        match = self.bus.add_signal_receiver(response, "Response", "org.freedesktop.portal.Request", PORTAL, path)
        opts = dbus.Dictionary({**(options or {}), "handle_token": token}, signature="sv")
        method(*args, opts, reply_handler=lambda *_: None, error_handler=lambda e: fail(f"portal: {e}"))

    def start(self) -> None:
        self.request(self.portal.CreateSession, options={"session_handle_token": f"skyclaude{os.getpid()}"},
                     then=self.on_session)

    def on_session(self, results) -> None:
        self.session = dbus.ObjectPath(results["session_handle"])
        # No pointer in the picture (1): it hides words, and moving it is not a change of the screen.
        options = {"types": dbus.UInt32(1), "multiple": False, "cursor_mode": dbus.UInt32(1), "persist_mode": dbus.UInt32(2)}
        try:
            options["restore_token"] = open(self.token_file).read().strip()
        except OSError:
            pass
        self.request(self.portal.SelectSources, self.session, options=options, then=lambda _r: self.request(
            self.portal.Start, self.session, "", then=self.on_start))

    def on_start(self, results) -> None:
        token = str(results.get("restore_token", ""))
        if token:
            fd = os.open(self.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(token)
        node, props = results["streams"][0]
        fd = self.portal.OpenPipeWireRemote(self.session, dbus.Dictionary(signature="sv")).take()
        pos = [int(v) for v in props.get("position", (0, 0))]
        size = [int(v) for v in props.get("size", (0, 0))]
        scale = min(1.0, self.max_edge / max(size + [1])) if max(size) else 1.0
        self.w, self.h = round(size[0] * scale) // 4 * 4, round(size[1] * scale) // 2 * 2
        with open(self.shm_path, "r+b") as fh:
            self.gw, self.gh, self.gray_at, self.gseq = size[0] // 4 * 4, size[1], self.w * self.h * 3 * SLOTS, 0
            fh.truncate(self.gray_at + self.gw * self.gh * SLOTS)
            self.map = mmap.mmap(fh.fileno(), 0)
        emit(stream={"x": pos[0], "y": pos[1], "width": size[0], "height": size[1], "w": self.w, "h": self.h, "slots": SLOTS,
                     "gray": {"offset": self.gray_at, "w": self.gw, "h": self.gh, "slots": SLOTS}})
        Gst.init(None)
        self.pipeline = Gst.parse_launch(
            f"pipewiresrc fd={fd} path={int(node)} always-copy=true ! tee name=t "
            f"t. ! queue max-size-buffers=1 leaky=downstream ! videoconvertscale n-threads=2 ! "
            f"video/x-raw,format=GRAY8,width={self.gw},height={self.gh} ! "
            "appsink name=gray emit-signals=true max-buffers=1 drop=true sync=false "
            "t. ! queue max-size-buffers=1 leaky=downstream ! "
            # no frame-rate limit here: KWin then sends every frame it draws
            f"videoconvertscale n-threads=2 method=bilinear ! "
            f"video/x-raw,format=RGB,width={self.w},height={self.h} ! "
            "appsink name=sink emit-signals=true max-buffers=1 drop=true sync=false")
        self.pipeline.get_by_name("sink").connect("new-sample", self.on_frame)
        self.pipeline.get_by_name("gray").connect("new-sample", self.on_gray)
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", lambda _b, m: fail(f"video: {m.parse_error()[0].message}"))
        bus.connect("message::eos", lambda *_: fail("the video stream ended"))
        # PipeWire's clock stops while the screen is idle; with it, the first
        # frames after a pause came up to 1.2 s late. Frames must never wait.
        self.pipeline.use_clock(None)
        self.pipeline.set_state(Gst.State.PLAYING)

    def on_frame(self, sink):
        sample = sink.emit("pull-sample")
        ok, info = sample.get_buffer().map(Gst.MapFlags.READ)
        if ok:
            slot, n = self.seq % SLOTS, self.w * self.h * 3
            self.map[slot * n:(slot + 1) * n] = info.data[:n]
            sample.get_buffer().unmap(info)
            self.seq += 1
            emit(f=[self.seq, slot, self.w, self.h, time.monotonic()])
        return Gst.FlowReturn.OK

    def on_gray(self, sink):
        sample = sink.emit("pull-sample")
        ok, info = sample.get_buffer().map(Gst.MapFlags.READ)
        if ok:
            slot, n = self.gseq % SLOTS, self.gw * self.gh
            self.map[self.gray_at + slot * n:self.gray_at + (slot + 1) * n] = info.data[:n]
            sample.get_buffer().unmap(info)
            self.gseq += 1
            emit(g=[self.gseq, slot, time.monotonic()])
        return Gst.FlowReturn.OK


if __name__ == "__main__":
    DBusGMainLoop(set_as_default=True)
    loop = GLib.MainLoop()
    # The parent holds our stdin open: when it goes away, so do we.
    GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_HUP | GLib.IO_IN, lambda *_: os._exit(0))
    try:
        Worker(sys.argv[1], int(sys.argv[2]), sys.argv[3]).start()
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")
    loop.run()
