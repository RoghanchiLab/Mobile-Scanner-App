#!/usr/bin/env python3
"""LiDAR Scanner: the desktop app window on the Pi.

A browser view (WebKitGTK) showing the page served by lidar_app.py, which holds
the live view and all the controls. Closing this window doesn't stop the scanner,
a recording, or the live view on phones.

install.sh adds it to the app menu and opens it when you log in.

    python3 lidar_desktop.py                   # normal
    python3 lidar_desktop.py --safe-graphics   # if the live view is blank or keeps crashing
    python3 lidar_desktop.py --port 8081       # e.g. to show the demo
"""

import argparse
import json
import os
import sys
import time
import urllib.request

APP_ID = "io.github.pilidar.Scanner"   # also the name of the .desktop file
RETRY_SECONDS = 2


def parse_args():
    p = argparse.ArgumentParser(description="LiDAR Scanner desktop app")
    p.add_argument("--port", type=int, default=8080, help="port lidar_app.py uses (default: %(default)s)")
    p.add_argument("--safe-graphics", action="store_true",
                   help="use a slower but more compatible way to draw the live view")
    return p.parse_args()


def main():
    args = parse_args()
    if args.safe_graphics:
        os.environ["WEBKIT_DISABLE_DMABUF_RENDERER"] = "1"   # must be set before WebKit loads

    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gio, GLib, Gtk, WebKit2

    url = f"http://localhost:{args.port}/"

    class LidarDesktop(Gtk.Application):
        def __init__(self):
            # A separate ID per port, so the demo can be open next to the real app.
            app_id = APP_ID if args.port == 8080 else f"{APP_ID}.port{args.port}"
            super().__init__(application_id=app_id, flags=Gio.ApplicationFlags.FLAGS_NONE)
            self.window = None
            self.retry_id = 0
            self.crashes = []

        def do_activate(self):
            if self.window is None:   # opening the app again just shows the window that's already open
                self.build()
            self.window.present()

        def build(self):
            self.window = Gtk.ApplicationWindow(application=self, title="LiDAR Scanner")
            self.window.set_default_size(1024, 600)
            self.window.set_icon_name("applications-science")
            self.window.maximize()

            bar = Gtk.HeaderBar(title="LiDAR Scanner", show_close_button=True)
            self.add_button(bar, "view-refresh-symbolic", "Reload", lambda *_: self.load())
            self.add_button(bar, "folder-symbolic", "Open the saved scans folder", self.open_folder)
            self.add_button(bar, "web-browser-symbolic", "Open in the web browser", lambda *_: self.open_uri(url))
            self.window.set_titlebar(bar)

            self.message = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, margin=24)
            self.view = WebKit2.WebView()
            settings = self.view.get_settings()
            settings.set_enable_webgl(True)
            settings.set_hardware_acceleration_policy(WebKit2.HardwareAccelerationPolicy.ALWAYS)
            self.view.connect("load-changed", self.on_load_changed)
            self.view.connect("load-failed", self.on_load_failed)
            self.view.connect("web-process-terminated", self.on_crash)
            self.view.connect("context-menu", lambda *_: True)   # right-drag pans the live view

            self.stack = Gtk.Stack()
            self.stack.add_named(self.message, "message")
            self.stack.add_named(self.view, "view")
            self.window.add(self.stack)
            self.window.show_all()
            self.show_message("Starting…")
            self.load()

        def add_button(self, bar, icon, label, action):
            button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            button.set_tooltip_text(label)
            button.get_accessible().set_name(label)
            button.connect("clicked", action)
            bar.pack_start(button)

        def show_message(self, text):
            self.message.set_text(text)
            self.stack.set_visible_child_name("message")

        def load(self):
            if self.retry_id:
                GLib.source_remove(self.retry_id)
                self.retry_id = 0
            self.view.load_uri(url)

        def retry_soon(self):
            def retry():
                self.retry_id = 0
                self.view.load_uri(url)
                return GLib.SOURCE_REMOVE
            if not self.retry_id:
                self.retry_id = GLib.timeout_add_seconds(RETRY_SECONDS, retry)

        def on_load_changed(self, view, event):
            if event == WebKit2.LoadEvent.COMMITTED:
                self.stack.set_visible_child_name("view")

        def on_load_failed(self, view, event, uri, error):
            self.show_message("Waiting for the scanner software to start…\n\n"
                              "If this doesn't go away, run this in a terminal:\n"
                              "systemctl status pi-lidar-app")
            self.retry_soon()
            return True   # don't show WebKit's own error page

        def on_crash(self, view, reason):
            now = time.monotonic()
            self.crashes = [t for t in self.crashes if now - t < 60] + [now]
            if len(self.crashes) < 3:
                self.show_message("Restarting the live view…")
                self.retry_soon()
            else:
                self.crashes = []
                self.show_message("The live view keeps crashing. The scanner and any recording aren't affected.\n\n"
                                  "Press Reload (top left) to try again, or use the web browser button next to it.\n"
                                  "See \"The app's live view is blank or keeps crashing\" in the README.")

        def open_uri(self, uri):
            try:
                Gio.AppInfo.launch_default_for_uri(uri, None)
            except GLib.Error as e:
                print(f"Could not open {uri}: {e.message}", file=sys.stderr)

        def open_folder(self, *_):
            try:
                with urllib.request.urlopen(f"{url}api/status", timeout=3) as r:
                    folder = json.load(r)["save_dir"]
            except (OSError, ValueError, KeyError) as e:
                print(f"Could not find the saved scans folder: {e}", file=sys.stderr)
                return
            self.open_uri(GLib.filename_to_uri(folder, None))

    return LidarDesktop().run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
