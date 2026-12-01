#!/usr/bin/env python3
"""Pi LiDAR viewer / recorder.

Subscribes to a ROS 2 sensor_msgs/PointCloud2 topic (e.g. from the Vanjee
WLR-722 driver), serves a live 3D viewer over HTTP, and saves scans to disk:

  * Snapshot   -> one full-resolution frame as a binary .pcd file
  * Record     -> rosbag2 of the cloud topic (+ any extra topics) for later
                  processing (SLAM / mapping, export to PCD)

Saved snapshots and recordings can be opened in the viewer. Its distance
filter only changes what is shown; saved files always keep every point.

The page can also start and stop the lidar driver, manage saved files and show
a QR code for phones. Connection settings can only be changed in a browser on
the Pi itself. lidar_desktop.py shows this page as an app on the Pi.

The viewer is plain WebGL with no external libraries, so it works offline
(underground, in tunnels, with no internet). Open it from the Pi's own
browser at http://localhost:8080 or from any phone/laptop on the same network
at http://<pi-ip>:8080.

Written for Ubuntu 24.04 Desktop + ROS 2 Jazzy on a Raspberry Pi 4. install.sh
sets it up as a service that starts at boot; see README.md.

Usage (with ROS 2 sourced):
    python3 lidar_app.py --topic /vanjee_points
    python3 lidar_app.py --demo --port 8081   # fake tunnel data, no ROS/lidar needed
"""

import argparse
import io
import json
import math
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import threading
import time
import zipfile
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np

from scanner import DemoScanner, Scanner, phone_links
from usbcopy import UsbCopy, usb_drives

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE / "web"

# sensor_msgs/PointField datatype -> numpy dtype
POINTFIELD_DTYPES = {
    1: np.int8, 2: np.uint8, 3: np.int16, 4: np.uint16,
    5: np.int32, 6: np.uint32, 7: np.float32, 8: np.float64,
}

SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")
NEW_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-]{0,99}")   # stricter, for renaming


# --------------------------------------------------------------------------
# Point cloud helpers
# --------------------------------------------------------------------------

def cloud_msg_to_array(msg):
    """Convert a PointCloud2 message to an (N, 4) float32 array: x, y, z, intensity.

    Works for any field layout (Vanjee, Velodyne, Ouster, RoboSense...) by
    reading the field offsets from the message itself. Points with NaN/inf
    coordinates are dropped. Intensity is 0 if the cloud has no intensity field.
    """
    names, formats, offsets = [], [], []
    for f in msg.fields:
        if f.datatype in POINTFIELD_DTYPES and f.count == 1:
            names.append(f.name)
            dt = np.dtype(POINTFIELD_DTYPES[f.datatype])
            formats.append(dt.newbyteorder(">" if msg.is_bigendian else "<"))
            offsets.append(f.offset)
    dtype = np.dtype({"names": names, "formats": formats,
                      "offsets": offsets, "itemsize": msg.point_step})

    width, height = msg.width, msg.height
    data = bytes(msg.data)
    if msg.row_step == width * msg.point_step:
        pts = np.frombuffer(data, dtype=dtype, count=width * height)
    else:  # rows have padding at the end
        rows = [np.frombuffer(data, dtype=dtype, count=width, offset=r * msg.row_step)
                for r in range(height)]
        pts = np.concatenate(rows) if rows else np.zeros(0, dtype=dtype)

    out = np.zeros((pts.shape[0], 4), dtype=np.float32)
    for i, name in enumerate(("x", "y", "z")):
        if name not in pts.dtype.names:
            raise ValueError(f"PointCloud2 has no '{name}' field")
        out[:, i] = pts[name]
    for name in ("intensity", "i", "reflectivity"):
        if name in pts.dtype.names:
            out[:, 3] = pts[name]
            break
    return out[np.isfinite(out[:, :3]).all(axis=1)]


def write_pcd(path, pts):
    """Write an (N, 4) float32 array as a binary PCD (opens in CloudCompare, PCL, Open3D)."""
    pts = np.ascontiguousarray(pts, dtype=np.float32)
    header = (
        "# .PCD v0.7 - Point Cloud Data file format\n"
        "VERSION 0.7\n"
        "FIELDS x y z intensity\n"
        "SIZE 4 4 4 4\n"
        "TYPE F F F F\n"
        "COUNT 1 1 1 1\n"
        f"WIDTH {len(pts)}\n"
        "HEIGHT 1\n"
        "VIEWPOINT 0 0 0 1 0 0 0\n"
        f"POINTS {len(pts)}\n"
        "DATA binary\n"
    )
    tmp = Path(str(path) + ".part")
    with open(tmp, "wb") as f:
        f.write(header.encode("ascii"))
        f.write(pts.tobytes())
    os.replace(tmp, path)


def read_pcd(path):
    """Read an ascii or binary (uncompressed) PCD into an (N, 4) float32 array."""
    with open(path, "rb") as f:
        header = {}
        while True:
            line = f.readline()
            if not line:
                raise ValueError("PCD header ended without a DATA line")
            line = line.decode("ascii", "replace").strip()
            if not line or line.startswith("#"):
                continue
            key, _, value = line.partition(" ")
            header[key.upper()] = value.split()
            if key.upper() == "DATA":
                break
        body = f.read()

    fields = header["FIELDS"]
    sizes = [int(s) for s in header["SIZE"]]
    types = header["TYPE"]
    counts = [int(c) for c in header.get("COUNT", ["1"] * len(fields))]
    n = int(header["POINTS"][0])
    mode = header["DATA"][0].lower()

    kind = {"F": "f", "I": "i", "U": "u"}
    names, formats = [], []
    for i, (name, size, typ, count) in enumerate(zip(fields, sizes, types, counts)):
        dt = np.dtype(f"<{kind[typ]}{size}")
        names.append(name if name != "_" else f"_pad{i}")
        formats.append((dt, (count,)) if count > 1 else dt)
    dtype = np.dtype({"names": names, "formats": formats})

    if mode == "binary":
        pts = np.frombuffer(body, dtype=dtype, count=n)
    elif mode == "ascii":
        table = np.loadtxt(io.BytesIO(body), ndmin=2)
        pts = {name: table[:, i] for i, name in enumerate(fields)}
    else:
        raise ValueError(f"PCD DATA mode '{mode}' is not supported (use binary or ascii)")

    out = np.zeros((n, 4), dtype=np.float32)
    for i, name in enumerate(("x", "y", "z")):
        out[:, i] = pts[name]
    if "intensity" in fields:
        out[:, 3] = pts["intensity"]
    return out[np.isfinite(out[:, :3]).all(axis=1)]


def downsample(pts, max_points):
    if len(pts) <= max_points:
        return pts
    idx = np.linspace(0, len(pts) - 1, max_points).astype(np.int64)
    return pts[idx]


def encode_frame(seq, pts):
    """Binary frame for the browser: uint32 seq, uint32 count, then float32 x,y,z,i per point."""
    pts = np.ascontiguousarray(pts, dtype=np.float32)
    return struct.pack("<II", seq, len(pts)) + pts.tobytes()


# --------------------------------------------------------------------------
# Viewing recordings
# --------------------------------------------------------------------------

def bag_info(path, preferred_topic):
    """Read a recording's metadata.yaml: which cloud topic to show, its start time and length."""
    import yaml

    meta_file = path / "metadata.yaml"
    if not meta_file.exists():
        raise ValueError("This recording wasn't closed properly (no metadata.yaml). "
                         "See Troubleshooting in the README")
    meta = yaml.safe_load(meta_file.read_text())["rosbag2_bagfile_information"]
    counts = {t["topic_metadata"]["name"]: t["message_count"]
              for t in meta["topics_with_message_count"]
              if t["topic_metadata"]["type"] == "sensor_msgs/msg/PointCloud2" and t["message_count"] > 0}
    if not counts:
        raise ValueError("This recording has no point clouds")
    topic = preferred_topic if preferred_topic in counts else next(iter(counts))
    return {"topic": topic, "frames": counts[topic],
            "start_ns": meta["starting_time"]["nanoseconds_since_epoch"],
            "duration_ms": meta["duration"]["nanoseconds"] // 1_000_000,
            "storage_id": meta.get("storage_identifier") or "mcap"}


class BagViewer:
    """Reads single frames from a recording, by time, without loading the whole file.

    Keeps the last recording open so that playing it doesn't reopen it for every frame.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.path = None
        self.info = None
        self.reader = None

    def _open(self, path, preferred_topic):
        if self.path == path:
            return
        self._close()
        try:
            from rosbag2_py import ConverterOptions, SequentialReader, StorageFilter, StorageOptions
        except ImportError:
            raise RuntimeError("Viewing recordings needs ROS 2, which isn't loaded") from None
        info = bag_info(path, preferred_topic)
        reader = SequentialReader()
        reader.open(StorageOptions(uri=str(path), storage_id=info["storage_id"]),
                    ConverterOptions(input_serialization_format="cdr", output_serialization_format="cdr"))
        reader.set_filter(StorageFilter(topics=[info["topic"]]))
        self.path, self.info, self.reader = path, info, reader

    def _close(self):
        # Dropping the last reference closes the file.
        self.path = self.info = self.reader = None

    def close(self, path):
        """Let go of a recording, e.g. before it is deleted."""
        with self.lock:
            if self.path == path:
                self._close()

    def frame(self, path, preferred_topic, t_ms):
        """Return (time_ms, points) for the first frame at or after t_ms, or else the last frame."""
        with self.lock:
            self._open(path, preferred_topic)
            try:
                start = self.info["start_ns"]
                t_ms = max(0, min(t_ms, self.info["duration_ms"] + 1))
                found = None
                self.reader.seek(start + t_ms * 1_000_000)
                if self.reader.has_next():
                    found = self.reader.read_next()
                else:
                    # Past the last frame: look back, further each time, and keep the last one found.
                    for back_ms in (1000, 10_000, t_ms):
                        self.reader.seek(start + max(0, t_ms - back_ms) * 1_000_000)
                        while self.reader.has_next():
                            found = self.reader.read_next()
                        if found:
                            break
            except Exception:
                self._close()  # start fresh next time
                raise
        if not found:
            raise ValueError("No point clouds could be read from this recording")

        from rclpy.serialization import deserialize_message
        from sensor_msgs.msg import PointCloud2
        _, data, stamp_ns = found
        pts = cloud_msg_to_array(deserialize_message(data, PointCloud2))
        return max(0, (stamp_ns - start) // 1_000_000), pts


# --------------------------------------------------------------------------
# Shared state
# --------------------------------------------------------------------------

class State:
    def __init__(self, args):
        self.args = args
        self.lock = threading.Lock()
        self.seq = 0
        self.full = np.zeros((0, 4), np.float32)   # latest full-resolution frame
        self.encoded = encode_frame(0, self.full)  # latest downsampled frame for the browser
        self.frame_id = ""
        self.last_time = 0.0
        self.fps = 0.0
        self.recorder = None
        self.record_name = None
        self.record_started = 0.0
        self.bags = BagViewer()
        self.scanner = DemoScanner() if args.demo else Scanner(args.driver_config)
        self.usb = UsbCopy()
        self.files_lock = threading.Lock()   # rename, delete and starting a copy happen one at a time

    def update(self, pts, frame_id):
        now = time.time()
        small = downsample(pts, self.args.max_view_points)
        with self.lock:
            self.seq += 1
            if self.last_time:
                dt = now - self.last_time
                self.fps = 0.8 * self.fps + 0.2 * (1.0 / dt) if dt > 0 else self.fps
            self.last_time = now
            self.full = pts
            self.frame_id = frame_id
            self.encoded = encode_frame(self.seq, small)

    # ---- saving -----------------------------------------------------------

    def need_live_data(self):
        if time.time() - self.last_time > 3:
            raise RuntimeError("There's no live data. Start the scanner first")

    def snapshot(self):
        self.need_live_data()   # don't save an old frame left over from before the scanner stopped
        with self.lock:
            pts = self.full
        if len(pts) == 0:
            raise RuntimeError("No point cloud received yet")
        name = f"snapshot_{datetime.now():%Y%m%d_%H%M%S}.pcd"
        write_pcd(self.args.save_dir / name, pts)
        return name, len(pts)

    def start_recording(self):
        if self.recorder and self.recorder.poll() is None:
            raise RuntimeError("Already recording")
        if self.args.demo:
            raise RuntimeError("Recording rosbags is not available in --demo mode")
        self.need_live_data()
        name = f"bag_{datetime.now():%Y%m%d_%H%M%S}"
        topics = [self.args.topic] + self.args.record_topics
        cmd = ["ros2", "bag", "record", "-o", str(self.args.save_dir / name)] + topics
        # New process group so Ctrl+C on this app doesn't kill the bag uncleanly.
        self.recorder = subprocess.Popen(cmd, start_new_session=True)
        self.record_name = name
        self.record_started = time.time()
        return name

    def stop_recording(self):
        if not self.recorder or self.recorder.poll() is not None:
            self.recorder = None
            raise RuntimeError("Not recording")
        # SIGINT lets ros2 bag close the file and write metadata.yaml
        self.recorder.send_signal(signal.SIGINT)
        try:
            self.recorder.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.recorder.kill()
        name = self.record_name
        self.recorder = None
        self.record_name = None
        return name

    def is_recording(self):
        return self.recorder is not None and self.recorder.poll() is None

    def stop_scanner(self):
        if self.is_recording():
            raise RuntimeError("Stop the recording before stopping the scanner")
        self.scanner.stop(self.last_time)

    def apply_settings(self, new):
        if self.is_recording():
            raise RuntimeError("Stop the recording before changing the connection")
        return self.scanner.apply_settings(new)

    def status(self):
        disk = shutil.disk_usage(self.args.save_dir)
        scanner = self.scanner.status(self.last_time)
        with self.lock:
            age = time.time() - self.last_time if self.last_time else None
            return {
                "topic": self.args.topic if not self.args.demo else "(demo data)",
                "frame_id": self.frame_id,
                "points": int(len(self.full)),
                "fps": round(self.fps, 1),
                "last_msg_age": None if age is None else round(age, 2),
                "recording": self.is_recording(),
                "record_name": self.record_name,
                "record_seconds": round(time.time() - self.record_started) if self.is_recording() else 0,
                "disk_free_gb": round(disk.free / 1e9, 1),
                "disk_total_gb": round(disk.total / 1e9, 1),
                "save_dir": str(self.args.save_dir),
                "scanner": scanner,
            }

    def list_scans(self):
        scans = []
        for p in self.args.save_dir.iterdir():
            if p.name.endswith(".part") or not SAFE_NAME.match(p.name) or p.name.startswith("."):
                continue
            try:
                modified = p.stat().st_mtime
                if p.is_dir():
                    size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
                    kind = "bag"
                elif p.suffix.lower() == ".pcd":
                    size = p.stat().st_size
                    kind = "pcd"
                else:
                    continue
            except FileNotFoundError:
                continue  # renamed or deleted meanwhile
            scans.append({"name": p.name, "kind": kind, "size": size, "time": modified,
                          "recording": self.is_recording() and p.name == self.record_name,
                          "modified": datetime.fromtimestamp(modified).isoformat(timespec="seconds")})
        return sorted(scans, key=lambda s: s["time"], reverse=True)

    def scan_path(self, name):
        if not name or not SAFE_NAME.match(name) or name in (".", ".."):
            raise FileNotFoundError(name)
        path = self.args.save_dir / name
        if not path.exists():
            raise FileNotFoundError(name)
        return path

    def _free_to_change(self, path):
        if self.is_recording() and path.name == self.record_name:
            raise RuntimeError("Stop recording first")
        if self.usb.busy(path.name):
            raise RuntimeError("This scan is being copied to USB. Wait until that's done")

    def delete(self, name):
        with self.files_lock:
            path = self.scan_path(name)
            self._free_to_change(path)
            self.bags.close(path)
            shutil.rmtree(path) if path.is_dir() else path.unlink()

    def rename(self, name, new_name):
        with self.files_lock:
            path = self.scan_path(name)
            self._free_to_change(path)
            if path.suffix.lower() == ".pcd" and path.is_file() and not new_name.lower().endswith(".pcd"):
                new_name += ".pcd"
            if not NEW_NAME.fullmatch(new_name) or new_name.endswith(".part"):
                raise ValueError("Use only letters, numbers, dots, dashes and underscores (no spaces), "
                                 "up to 100 characters, and start with a letter, number or underscore")
            target = self.args.save_dir / new_name
            if target.exists():
                raise ValueError("There's already a scan with that name")
            self.bags.close(path)
            path.rename(target)
            return new_name

    def copy_to_usb(self, names, drive):
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise ValueError("Select at least one scan")
        with self.files_lock:
            paths = [self.scan_path(n) for n in dict.fromkeys(names)]
            for path in paths:
                self._free_to_change(path)
            self.usb.start(paths, drive, self.args.save_dir)

    def bag_path(self, name):
        path = self.scan_path(name)
        if not path.is_dir():
            raise ValueError("That isn't a recording")
        if self.is_recording() and path.name == self.record_name:
            raise RuntimeError("Stop recording before viewing this one")
        return path


# --------------------------------------------------------------------------
# HTTP server
# --------------------------------------------------------------------------

def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # keep the terminal quiet; frames are polled many times a second

        def send_bytes(self, body, ctype, status=200, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def send_json(self, obj, status=200):
            self.send_bytes(json.dumps(obj).encode(), "application/json", status)

        def host_name(self):
            return self.headers.get("Host", "").rsplit(":", 1)[0].lower()

        def is_local(self):
            """True for a browser on the Pi itself. Checking the name it used as well keeps out
            websites that point their own address at this computer (DNS rebinding)."""
            return self.client_address[0] == "127.0.0.1" and self.host_name() in ("localhost", "127.0.0.1")

        def need_local(self):
            if not self.is_local():
                raise PermissionError("This can only be used on the Pi itself")

        def need_own_page(self):
            """Only accept changes from this app's own page, not from another website.

            Other sites can't add this header without permission, which this server never gives.
            """
            host = self.host_name()
            known = (host == "localhost" or re.fullmatch(r"[0-9.]+", host)
                     or host.split(".")[0] == socket.gethostname().split(".")[0].lower())
            if self.headers.get("X-Lidar-App") != "1" or not known:
                raise PermissionError("Reload the page and try again")

        def read_body(self):
            # Read before replying, even to refuse; closing with unread data can drop the reply.
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 <= length <= 100_000:
                raise ValueError("Too much data")
            return self.rfile.read(length)

        @staticmethod
        def parse_json(body):
            data = json.loads(body)
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            return data

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            try:
                if url.path in ("/", "/index.html"):
                    self.send_bytes((WEB_DIR / "index.html").read_bytes(), "text/html; charset=utf-8")
                elif url.path in ("/viewer.js", "/app.js"):
                    self.send_bytes((WEB_DIR / url.path[1:]).read_bytes(), "text/javascript; charset=utf-8")
                elif url.path == "/api/status":
                    self.send_json({**state.status(), "local": self.is_local()})
                elif url.path == "/api/phone":
                    on_network = state.args.host not in ("127.0.0.1", "localhost")
                    self.send_json(phone_links(state.args.port) if on_network else [])
                elif url.path == "/api/usb":
                    self.send_json({"drives": usb_drives(state.args.save_dir), "copy": state.usb.status()})
                elif url.path == "/api/settings":
                    self.need_local()
                    self.send_json(state.scanner.settings())
                elif url.path == "/api/scanner/log":
                    self.need_local()
                    self.send_json({"log": state.scanner.log()})
                elif url.path == "/api/frame":
                    since = int(q.get("since", ["0"])[0])
                    with state.lock:
                        seq, body = state.seq, state.encoded
                    if seq == since:
                        self.send_response(204)
                        self.end_headers()
                    else:
                        self.send_bytes(body, "application/octet-stream")
                elif url.path == "/api/scans":
                    self.send_json(state.list_scans())
                elif url.path == "/api/view":
                    path = state.scan_path(q.get("name", [""])[0])
                    if path.suffix.lower() != ".pcd":
                        raise ValueError("Only .pcd scans can be viewed in the browser")
                    pts = downsample(read_pcd(path), state.args.max_file_points)
                    self.send_bytes(encode_frame(0, pts), "application/octet-stream")
                elif url.path == "/api/bag/info":
                    info = bag_info(state.bag_path(q.get("name", [""])[0]), state.args.topic)
                    self.send_json({k: info[k] for k in ("topic", "frames", "duration_ms")})
                elif url.path == "/api/bag/frame":
                    # The frame's time in the recording (ms) is sent in place of seq.
                    t_ms, pts = state.bags.frame(state.bag_path(q.get("name", [""])[0]), state.args.topic,
                                                 int(q.get("t", ["0"])[0]))
                    self.send_bytes(encode_frame(t_ms, downsample(pts, state.args.max_view_points)),
                                    "application/octet-stream")
                elif url.path == "/api/download":
                    self.download(state.scan_path(q.get("name", [""])[0]))
                else:
                    self.send_json({"error": "not found"}, 404)
            except FileNotFoundError:
                self.send_json({"error": "scan not found"}, 404)
            except PermissionError as e:
                self.send_json({"error": str(e)}, 403)
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001 - report any failure to the UI
                self.send_json({"error": str(e)}, 400)

        def do_POST(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            try:
                body = self.read_body()
                self.need_own_page()
                if url.path == "/api/snapshot":
                    name, n = state.snapshot()
                    self.send_json({"ok": True, "name": name, "points": n})
                elif url.path == "/api/record/start":
                    self.send_json({"ok": True, "name": state.start_recording()})
                elif url.path == "/api/record/stop":
                    self.send_json({"ok": True, "name": state.stop_recording()})
                elif url.path == "/api/delete":
                    state.delete(q.get("name", [""])[0])
                    self.send_json({"ok": True})
                elif url.path == "/api/rename":
                    self.send_json({"ok": True, "name": state.rename(q.get("name", [""])[0], q.get("to", [""])[0])})
                elif url.path == "/api/copy":
                    data = self.parse_json(body)
                    state.copy_to_usb(data.get("names"), data.get("drive"))
                    self.send_json({"ok": True})
                elif url.path == "/api/scanner/start":
                    state.scanner.start(state.last_time)
                    self.send_json({"ok": True})
                elif url.path == "/api/scanner/stop":
                    state.stop_scanner()
                    self.send_json({"ok": True})
                elif url.path == "/api/settings":
                    self.need_local()
                    self.send_json({"ok": True, **state.apply_settings(self.parse_json(body))})
                else:
                    self.send_json({"error": "not found"}, 404)
            except FileNotFoundError:
                self.send_json({"error": "scan not found"}, 404)
            except PermissionError as e:
                self.send_json({"error": str(e)}, 403)
            except Exception as e:  # noqa: BLE001
                self.send_json({"error": str(e)}, 400)

        def download(self, path):
            if path.is_file():
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
                self.end_headers()
                with open(path, "rb") as f:
                    shutil.copyfileobj(f, self.wfile)
            else:
                # Stream a bag folder as an uncompressed zip (HTTP/1.0: length unknown, close when done)
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", f'attachment; filename="{path.name}.zip"')
                self.end_headers()
                with zipfile.ZipFile(self.wfile, "w", zipfile.ZIP_STORED) as z:
                    for f in sorted(path.rglob("*")):
                        if f.is_file():
                            z.write(f, f"{path.name}/{f.relative_to(path)}")

    return Handler


# --------------------------------------------------------------------------
# Data sources
# --------------------------------------------------------------------------

def run_ros(state):
    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.node import Node
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import PointCloud2

    class CloudListener(Node):
        def __init__(self):
            super().__init__("pi_lidar_app")
            # Best-effort QoS matches both best-effort and reliable publishers.
            self.create_subscription(PointCloud2, state.args.topic, self.on_cloud, qos_profile_sensor_data)
            self.get_logger().info(f"Listening for PointCloud2 on {state.args.topic}")

        def on_cloud(self, msg):
            try:
                state.update(cloud_msg_to_array(msg), msg.header.frame_id)
            except Exception as e:  # noqa: BLE001
                self.get_logger().error(f"Could not read point cloud: {e}", throttle_duration_sec=5.0)

    rclpy.init()
    node = CloudListener()
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


def run_demo(state):
    """Fake 16-line lidar in a curved tunnel, so the viewer can be tested without hardware."""
    rng = np.random.default_rng(0)
    elev = np.radians(np.linspace(-15, 15, 16))
    azim = np.radians(np.arange(0, 360, 0.2))
    el, az = np.meshgrid(elev, azim, indexing="ij")
    el, az = el.ravel(), az.ravel()
    dirs = np.stack([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)], axis=1)
    t0 = time.time()
    while True:
        if not state.scanner.running:
            time.sleep(0.1)
            continue
        t = time.time() - t0
        # Tunnel: a circle of radius ~2.5 m in the y-z plane, centered 1.2 m above the sensor,
        # long along x, with a gentle bend that drifts over time.
        r = 2.5 + 0.3 * math.sin(t * 0.5)
        cz = 1.2
        # Ray / cylinder intersection (cylinder axis along x)
        a = dirs[:, 1] ** 2 + dirs[:, 2] ** 2
        b = -2 * dirs[:, 2] * cz
        c = cz ** 2 - r ** 2
        dist = (-b + np.sqrt(np.maximum(b * b - 4 * a * c, 0))) / (2 * np.maximum(a, 1e-6))
        dist = np.minimum(dist, 40.0) + rng.normal(0, 0.02, dist.shape)
        pts = dirs * dist[:, None]
        pts[:, 1] += 0.3 * np.sin(pts[:, 0] * 0.15 + t * 0.3)
        intensity = 40 + 60 * (np.sin(pts[:, 0] * 2) > 0.7) + rng.uniform(0, 20, dist.shape)
        state.update(np.column_stack([pts, intensity]).astype(np.float32), "demo_lidar")
        time.sleep(0.1)


# --------------------------------------------------------------------------

def main():
    p = argparse.ArgumentParser(description="Live viewer and recorder for ROS 2 PointCloud2 lidar data")
    p.add_argument("--topic", default="/vanjee_points", help="PointCloud2 topic to view (default: %(default)s)")
    p.add_argument("--record-topics", nargs="*", default=[],
                   help="extra topics to include in bag recordings, e.g. /imu /tf /tf_static")
    p.add_argument("--save-dir", type=Path, default=Path.home() / "lidar_scans",
                   help="folder for saved scans (default: %(default)s)")
    p.add_argument("--driver-config", type=Path, default=Path.home() / "lidar_config" / "wlr722_v251.yaml",
                   help="the lidar driver's settings file (default: %(default)s)")
    p.add_argument("--host", default="0.0.0.0", help="address to serve on (default: all interfaces)")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--max-view-points", type=int, default=60000,
                   help="max points per live frame sent to the browser (default: %(default)s)")
    p.add_argument("--max-file-points", type=int, default=2000000,
                   help="max points sent when viewing a saved .pcd (default: %(default)s)")
    p.add_argument("--demo", action="store_true", help="generate fake tunnel data instead of using ROS")
    args = p.parse_args()

    args.save_dir = args.save_dir.expanduser().resolve()
    args.save_dir.mkdir(parents=True, exist_ok=True)
    args.driver_config = args.driver_config.expanduser().resolve()
    state = State(args)

    server = ThreadingHTTPServer((args.host, args.port), make_handler(state))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Viewer running at http://localhost:{args.port}  (scans saved to {args.save_dir})")

    try:
        if args.demo:
            run_demo(state)
        else:
            run_ros(state)
    except KeyboardInterrupt:
        pass
    finally:
        if state.is_recording():
            print("Stopping recording...")
            state.stop_recording()
        server.shutdown()


if __name__ == "__main__":
    main()
