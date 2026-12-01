"""Scanner control for lidar_app.py: start/stop the driver, connection settings, phone links.

"Stop" stops the driver, so no more data is read. The lidar itself stays powered.
Anything that needs admin rights goes through lidar-helper (see that file).
"""

import ipaddress
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

UNIT = "vanjee-driver.service"
HELPER = "/usr/local/sbin/lidar-helper"
IFACE = "eth0"
ADDRESSES = ("lidar_address", "host_address")
PORTS = ("lidar_msop_port", "host_msop_port")
PRIVATE = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")]
HOTSPOT = ipaddress.ip_network("10.42.0.0/24")      # NetworkManager's hotspot
VIRTUAL = ("lo", "docker", "br-", "veth", "virbr")  # not reachable from a phone


def run(cmd, timeout=10):
    return subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout)


def interface_addresses():
    """[(interface, ipaddress.IPv4Interface)] for this computer."""
    out = []
    for link in json.loads(run(["ip", "-j", "-4", "addr", "show"]).stdout or "[]"):
        for a in link.get("addr_info", []):
            if "local" in a:
                out.append((link["ifname"], ipaddress.IPv4Interface(f"{a['local']}/{a['prefixlen']}")))
    return out


def cable_connected():
    try:
        return Path(f"/sys/class/net/{IFACE}/carrier").read_text().strip() == "1"
    except OSError:  # also raised while the port is turned off
        return False


# ---------------------------------------------------------------- settings file

def _setting(key):
    return re.compile(rf"^([ \t]*{key}:[ \t]*)([^\s#]+)", re.MULTILINE)


def read_settings(path):
    if not path.exists():
        raise RuntimeError(f"Driver settings file not found: {path}")
    text = path.read_bytes().decode("utf-8")
    values = {}
    for key in ADDRESSES + PORTS:
        found = _setting(key).findall(text)
        if len(found) != 1:
            raise RuntimeError(f"Expected one '{key}' in {path}, found {len(found)}")
        values[key] = found[0][1].strip("'\"")
    for key in PORTS:
        values[key] = int(values[key])
    return values


def write_settings(path, values, backup=True):
    """Change only these values, keeping the rest of the file (and its comments) as is."""
    old = path.read_bytes()
    text = old.decode("utf-8")
    for key, value in values.items():
        text = _setting(key).sub(lambda m, v=value: f"{m.group(1)}{v}", text)
    if backup:
        path.with_name(path.name + ".bak").write_bytes(old)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "wb") as f:
        f.write(text.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def check_settings(new, other_networks):
    """Return cleaned-up settings, or raise ValueError saying what's wrong."""
    labels = {"lidar_address": "Lidar address", "host_address": "Pi address",
              "lidar_msop_port": "Lidar port", "host_msop_port": "Pi port"}
    ips, clean = {}, {}
    for key in ADDRESSES:
        try:
            ips[key] = ipaddress.IPv4Address(str(new.get(key, "")).strip())
        except ValueError:
            raise ValueError(f"{labels[key]} isn't valid. It should look like 172.31.255.1") from None
        if not any(ips[key] in n for n in PRIVATE):
            raise ValueError(f"{labels[key]} must be a private address, such as 172.31.255.1")
        if int(ips[key]) & 255 in (0, 255):
            raise ValueError(f"{labels[key]} can't end in .0 or .255")
        clean[key] = str(ips[key])
    if ips["lidar_address"] == ips["host_address"]:
        raise ValueError("The lidar and the Pi need different addresses")
    network = ipaddress.ip_network(f"{ips['host_address']}/24", strict=False)
    if ips["lidar_address"] not in network:
        raise ValueError("The first three parts of the two addresses must match (for example 172.31.255)")
    for name, other in [*other_networks, ("the Pi's hotspot", HOTSPOT)]:
        if network.overlaps(other):
            raise ValueError(f"{network} is already used by {name}, so the Pi could lose that connection")
    for key in PORTS:
        text = str(new.get(key, "")).strip()
        low = 1024 if key == "host_msop_port" else 1
        if not re.fullmatch(r"[0-9]{1,5}", text) or not low <= int(text) <= 65535:
            raise ValueError(f"{labels[key]} must be a number from {low} to 65535")
        clean[key] = int(text)
    return clean


# ---------------------------------------------------------------- scanner

class Scanner:
    def __init__(self, config):
        self.config = config
        self.lock = threading.Lock()         # one start/stop/settings change at a time
        self.cache_lock = threading.Lock()
        self.cached = None
        self.cached_at = 0.0
        self.stopped_at = 0.0

    def _helper(self, *args):
        if not os.path.exists(HELPER):
            raise RuntimeError("Scanner control isn't set up. Run install.sh again")
        try:
            r = run(["sudo", "-n", HELPER, *args], timeout=45)
        except subprocess.TimeoutExpired:
            raise RuntimeError("The scanner took too long to respond") from None
        finally:
            self.cached = None
        if r.returncode:
            lines = (r.stderr or r.stdout).strip().splitlines()
            raise RuntimeError(lines[-1] if lines else f"lidar-helper {args[0]} failed")

    def _service_state(self):
        r = run(["systemctl", "show", UNIT, "-p", "LoadState", "-p", "ActiveState"])
        props = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
        if props.get("LoadState") != "loaded":
            return "not_installed"
        return {"active": "running", "activating": "starting", "deactivating": "stopping",
                "failed": "failed"}.get(props.get("ActiveState"), "stopped")

    def _check(self):
        info = {"state": "unknown", "cable": cable_connected(), "pi_address": None, "address_ok": False}
        try:
            info["state"] = self._service_state()
            on_port = [str(a.ip) for name, a in interface_addresses() if name == IFACE]
            info["pi_address"] = ", ".join(on_port) or None
            info["address_ok"] = read_settings(self.config)["host_address"] in on_port
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            pass  # shown as unknown / not OK
        return info

    def status(self, last_data_time):
        """Current state. last_data_time is when the last point cloud arrived (0 for never)."""
        with self.cache_lock:
            info = self.cached   # another thread may clear self.cached at any time
            if info is None or time.monotonic() - self.cached_at > 2:
                info = self.cached = self._check()
                self.cached_at = time.monotonic()
            info = dict(info)
        now = time.time()
        if (info["state"] in ("stopped", "failed", "not_installed")
                and now - last_data_time < 2 and last_data_time > self.stopped_at + 1.5):
            info["state"] = "external"  # data is arriving from a driver this app didn't start
        return info

    def start(self, last_data_time):
        with self.lock:
            self.cached = None
            state = self.status(last_data_time)["state"]
            if state == "external":
                raise RuntimeError("The driver is already running in a terminal. Press Ctrl+C there first")
            if state == "not_installed":
                raise RuntimeError("The driver service isn't installed. Run install_driver.sh, then install.sh")
            self._helper("start")

    def stop(self, last_data_time):
        with self.lock:
            self.cached = None
            if self.status(last_data_time)["state"] == "external":
                raise RuntimeError("The driver was started in a terminal. Press Ctrl+C there to stop it")
            self._helper("stop")
            self.stopped_at = time.time()

    def settings(self):
        return read_settings(self.config)

    def apply_settings(self, new):
        """Save new settings, change the Pi's address and restart the driver if it was running.

        If the network change fails, the old settings are put back.
        """
        with self.lock:
            addresses = interface_addresses()
            others = [(name, a.network) for name, a in addresses if name not in (IFACE, "lo")]
            new = check_settings(new, others)
            old = read_settings(self.config)
            on_port = [str(a.ip) for name, a in addresses if name == IFACE]
            was_running = self._service_state() in ("running", "starting")
            if was_running:
                self._helper("stop")
                self.stopped_at = time.time()
            try:
                if new != old:
                    write_settings(self.config, new)
                if new["host_address"] != old["host_address"] or new["host_address"] not in on_port:
                    self._helper("set-address", new["host_address"])
            except Exception as e:
                problem = f"The settings weren't changed: {e}"
                if new != old:
                    write_settings(self.config, old, backup=False)
                if new["host_address"] != old["host_address"]:
                    try:
                        self._helper("set-address", old["host_address"])
                    except RuntimeError as e2:
                        problem += f". The Pi's old address couldn't be restored either: {e2}"
                if was_running:
                    try:
                        self._helper("start")
                    except RuntimeError as e2:
                        problem += f". The scanner couldn't be restarted: {e2}"
                raise RuntimeError(problem) from None
            if was_running:
                try:
                    self._helper("start")
                except RuntimeError as e:
                    raise RuntimeError(f"The settings were saved, but the scanner didn't start: {e}") from None
            return {"settings": new, "restarted": was_running, "cable": cable_connected()}

    def log(self):
        r = run(["journalctl", "-u", UNIT, "-n", "60", "--no-pager", "-o", "cat"])
        # The driver colors its output; remove the color codes.
        text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", r.stdout).strip()
        return text or "No driver messages yet."


class DemoScanner:
    """Stands in for Scanner in --demo mode, so Start and Stop can be tried without hardware."""

    def __init__(self):
        self.running = True

    def status(self, last_data_time):
        return {"state": "running" if self.running else "stopped", "cable": True,
                "pi_address": "demo", "address_ok": True}

    def start(self, last_data_time):
        self.running = True

    def stop(self, last_data_time):
        self.running = False

    def settings(self):
        raise RuntimeError("Connection settings aren't available in demo mode")

    def apply_settings(self, new):
        self.settings()

    def log(self):
        return "Demo mode: there's no driver."


# ---------------------------------------------------------------- phone links

def qr_svg(text):
    """QR code as an SVG image, or None if the qrcode package isn't installed."""
    try:
        import qrcode
    except ImportError:
        return None
    code = qrcode.QRCode(border=4)
    code.add_data(text)
    code.make(fit=True)
    matrix = code.get_matrix()
    size = len(matrix)
    path = "".join(f"M{x} {y}h1v1h-1z" for y, row in enumerate(matrix) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges">'
            f'<rect width="{size}" height="{size}" fill="#fff"/><path d="{path}" fill="#000"/></svg>')


def phone_links(port):
    """Viewer addresses a phone could use, Wi-Fi first. Leaves out the lidar's network."""
    links = []
    for name, a in interface_addresses():
        if name == IFACE or name.startswith(VIRTUAL) or a.ip.is_link_local or a.ip.is_loopback:
            continue
        url = f"http://{a.ip}:{port}/"
        links.append({"interface": name, "url": url, "svg": qr_svg(url),
                      "hotspot": a.network == HOTSPOT})
    return sorted(links, key=lambda link: not link["interface"].startswith("wl"))
