// App controls around the live view: start/stop, connection settings, USB copy and phone QR codes.
// Loaded after viewer.js, and uses its $, api, toast, openPanel and fmtSize.
"use strict";

const postJson = (path, data) => api(path, "POST", data);

// ---------------------------------------------------------------- start / stop

const SCANNER_TEXT = {
  running: "Scanner on", starting: "Scanner starting…", stopping: "Scanner stopping…", stopped: "Scanner off",
  failed: "Scanner driver failed", external: "Driver running in a terminal",
  not_installed: "Driver not installed", unknown: "Scanner status unknown",
};
let scannerState = "unknown";
let scannerBusy = false;

function updateScannerButtons() {
  const on = ["running", "starting", "external"].includes(scannerState);
  $("scanstart").disabled = scannerBusy || on || ["stopping", "not_installed"].includes(scannerState);
  $("scanstop").disabled = scannerBusy || !(on || scannerState === "unknown") || scannerState === "external";
}

async function scannerAction(action) {
  scannerBusy = true;
  updateScannerButtons();
  toast(action === "start" ? "Starting… Keep the scanner still until points appear." : "Stopping the scanner…");
  try {
    await api(`/api/scanner/${action}`);
    scannerState = action === "start" ? "starting" : "stopped";
  } catch (e) { toast(e.message); }
  scannerBusy = false;
  updateScannerButtons();
}
$("scanstart").onclick = () => scannerAction("start");
$("scanstop").onclick = () => scannerAction("stop");

document.addEventListener("lidar-status", (e) => {
  const s = e.detail, sc = s.scanner;
  if (!scannerBusy) scannerState = sc.state;
  updateScannerButtons();
  $("scannertext").textContent = SCANNER_TEXT[sc.state] || sc.state;
  $("connbtn").hidden = !s.local;
  const receiving = s.last_msg_age !== null && s.last_msg_age < 2;
  const checks = {
    ckcable: [sc.cable, sc.cable ? "Lidar cable connected" : "Lidar cable not connected, or the lidar is off"],
    ckaddr: [sc.address_ok, sc.address_ok ? `Pi address is ${sc.pi_address}`
      : `Pi address doesn't match the settings (it's ${sc.pi_address || "not set"})`],
    ckdriver: [["running", "external"].includes(sc.state), SCANNER_TEXT[sc.state] || sc.state],
    ckdata: [receiving, receiving ? `Receiving ${s.fps} frames per second` : "No live data"],
  };
  for (const [id, [ok, text]] of Object.entries(checks)) {
    $(id).className = ok ? "good" : "bad";
    $(id).textContent = `${ok ? "✓" : "✗"} ${text}`;
  }
});

// ---------------------------------------------------------------- connection settings (on the Pi only)

const FIELDS = ["lidar_address", "lidar_msop_port", "host_address", "host_msop_port"];

async function loadSettings() {
  $("connmsg").textContent = "";
  $("connsave").disabled = true;
  try {
    const s = await api("/api/settings", "GET");
    for (const f of FIELDS) $(f).value = s[f];
    $("connsave").disabled = false;
  } catch (e) { $("connmsg").textContent = e.message; }
}

$("connform").onsubmit = async (e) => {
  e.preventDefault();
  if (!confirm("Save these settings? If the scanner is on, it will restart. Keep it still until points appear.")) return;
  $("connsave").disabled = true;
  $("connmsg").textContent = "Saving…";
  try {
    const r = await postJson("/api/settings", Object.fromEntries(FIELDS.map((f) => [f, $(f).value])));
    for (const f of FIELDS) $(f).value = r.settings[f];
    $("connmsg").textContent = "Saved." + (r.restarted ? " The scanner is restarting." : "")
      + (r.cable ? "" : " The Pi's address will change when the lidar cable is connected.");
  } catch (err) { $("connmsg").textContent = err.message; }
  $("connsave").disabled = false;
};
$("connreload").onclick = loadSettings;
$("logbtn").onclick = async () => {
  try {
    $("log").textContent = (await api("/api/scanner/log", "GET")).log;
    $("log").hidden = false;
    $("log").scrollTop = $("log").scrollHeight;
  } catch (e) { toast(e.message); }
};

// ---------------------------------------------------------------- copy to USB

let copyWasRunning = false;
async function loadUsb() {
  let r;
  try { r = await api("/api/usb", "GET"); } catch { return; }
  const sel = $("usbdrive"), before = sel.value;
  const wanted = r.drives.map((d) => `${d.path}|${d.free}`).join("\n");
  if (sel.dataset.drives !== wanted) {   // only rebuild when it changed, so an open menu isn't disturbed
    sel.dataset.drives = wanted;
    sel.innerHTML = "";
    for (const d of r.drives) sel.add(new Option(`${d.name} (${fmtSize(d.free)} free)`, d.path));
    if (!r.drives.length) sel.add(new Option("No USB drive found", ""));
    if (r.drives.some((d) => d.path === before)) sel.value = before;
  }
  const c = r.copy;
  $("usbmsg").textContent = c.running
    ? `Copying… ${fmtSize(c.done)} of ${fmtSize(c.total)} (${c.total ? Math.floor(100 * c.done / c.total) : 100}%)`
    : c.message;
  $("usbmsg").className = c.error ? "empty bad" : "empty";
  if (copyWasRunning && !c.running) toast(c.error ? "The USB copy didn't finish" : "USB copy finished");
  copyWasRunning = c.running;
  updateSelection();
}

function updateSelection() {
  const n = selected.size;
  $("selcount").textContent = n ? `${n} selected` : "None selected";
  $("seldelete").disabled = !n;
  $("usbcopy").disabled = !n || !$("usbdrive").value || copyWasRunning;
}
document.addEventListener("lidar-selection", updateSelection);

$("usbcopy").onclick = async () => {
  $("usbcopy").disabled = true;
  try {
    await postJson("/api/copy", { names: [...selected], drive: $("usbdrive").value });
    copyWasRunning = true;
  } catch (e) { toast(e.message); }
  loadUsb();
};

$("seldelete").onclick = async () => {
  const names = [...selected];
  if (!confirm(`Permanently delete ${names.length} scan${names.length > 1 ? "s" : ""}? This can't be undone.\n\n${names.join("\n")}`)) return;
  for (const name of names) {
    try {
      await api(`/api/delete?name=${encodeURIComponent(name)}`);
      selected.delete(name);
      if (current === name) goLive();
    } catch (e) { toast(`${name}: ${e.message}`); break; }
  }
  loadScans();
};

// ---------------------------------------------------------------- phone

async function loadPhone() {
  const box = $("phonelinks");
  let links;
  try { links = await api("/api/phone", "GET"); } catch (e) { box.textContent = e.message; return; }
  box.innerHTML = "";
  if (!links.length) box.textContent = "The Pi isn't on Wi-Fi. Connect it to Wi-Fi or turn on its hotspot, then open this again.";
  for (const link of links) {
    const div = document.createElement("div");
    div.className = "qr";
    if (link.svg) {
      const img = new Image();
      img.alt = `QR code for ${link.url}`;
      img.src = `data:image/svg+xml,${encodeURIComponent(link.svg)}`;
      div.append(img);
    } else {
      div.append("QR codes need the python3-qrcode package. Run install.sh again, or type this address:");
    }
    const url = document.createElement("b");
    url.textContent = link.url;
    const where = document.createElement("span");
    where.textContent = link.hotspot ? "First connect the phone to the Pi's hotspot."
      : link.interface.startsWith("wl") ? "First connect the phone to the same Wi-Fi as the Pi."
      : `First connect the phone to the same network as the Pi (${link.interface}).`;
    div.append(url, where);
    box.append(div);
  }
}

// ---------------------------------------------------------------- panels

document.addEventListener("lidar-panel", (e) => {
  if (e.detail === "connpanel") loadSettings();
  if (e.detail === "phonepanel") loadPhone();
  if (e.detail === "scanspanel") loadUsb();
});
setInterval(() => { if (!$("scanspanel").classList.contains("hidden") || copyWasRunning) loadUsb(); }, 2000);
updateScannerButtons();
updateSelection();
