#!/usr/bin/env bash
# Set up the Pi LiDAR app on Ubuntu 24.04 Desktop + ROS 2 Jazzy.
#
# Run as your normal user (it asks for sudo when needed):
#   bash install.sh                                   # the app, plus the driver if install_driver.sh built it
#   bash install.sh --topic /my_points                # different PointCloud2 topic
#   bash install.sh --driver-ws DIR --driver-launch "COMMAND" --driver-config FILE
#                                                     # use a different lidar driver
#   bash install.sh --uninstall
#
# It is safe to run again; each run replaces the previous settings.

set -euo pipefail

ROS_DISTRO_NAME=jazzy
TOPIC=/vanjee_points
RECORD_TOPICS=/vanjee_lidar_imu_packets
SAVE_DIR="$HOME/lidar_scans"
PORT=8080
DRIVER_WS=""
DRIVER_LAUNCH=""
DRIVER_CONFIG="$HOME/lidar_config/wlr722_v251.yaml"
AUTOSTART=1
NO_SLEEP=1
UNINSTALL=0

usage() {
    sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
    cat <<EOF
Options:
  --topic TOPIC          PointCloud2 topic to view and record (default: $TOPIC)
  --record-topics "A B"  extra topics to include in recordings (default: "$RECORD_TOPICS",
                         the WLR-722's IMU; use "" for none)
  --save-dir DIR         where scans are saved (default: $SAVE_DIR)
  --port PORT            web viewer port (default: $PORT)
  --driver-ws DIR        colcon workspace containing the built driver, e.g. ~/lidar_ws_v251
  --driver-launch CMD    command that starts the driver. Use full paths in it, not ~
  --driver-config FILE   the driver's settings file, which the app's Connection panel changes
                         (default: $DRIVER_CONFIG)
  --no-autostart         don't open the app window when you log in
  --allow-sleep          don't disable suspend (by default the Pi is kept from sleeping mid-scan)
  --uninstall            remove the services, launcher and sleep settings
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --topic) TOPIC="$2"; shift 2 ;;
        --record-topics) RECORD_TOPICS="$2"; shift 2 ;;
        --save-dir) SAVE_DIR="$2"; shift 2 ;;
        --port) PORT="$2"; shift 2 ;;
        --driver-ws) DRIVER_WS="$(realpath "$2")"; shift 2 ;;
        --driver-launch) DRIVER_LAUNCH="$2"; shift 2 ;;
        --driver-config) DRIVER_CONFIG="$(realpath -m "$2")"; shift 2 ;;
        --no-autostart) AUTOSTART=0; shift ;;
        --allow-sleep) NO_SLEEP=0; shift ;;
        --uninstall) UNINSTALL=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Unknown option: $1"; echo; usage; exit 1 ;;
    esac
done

if [[ $EUID -eq 0 ]]; then
    echo "Run this as your normal user, not with sudo. It asks for sudo when it needs it."
    exit 1
fi

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROS_SETUP="/opt/ros/$ROS_DISTRO_NAME/setup.bash"
APP_UNIT=/etc/systemd/system/pi-lidar-app.service
DRIVER_UNIT=/etc/systemd/system/vanjee-driver.service
APP_ID=io.github.pilidar.Scanner
LAUNCHER="$HOME/.local/share/applications/$APP_ID.desktop"
AUTOSTART_FILE="$HOME/.config/autostart/$APP_ID.desktop"
OLD_LAUNCHER="$HOME/.local/share/applications/lidar-viewer.desktop"
HELPER=/usr/local/sbin/lidar-helper
SUDOERS=/etc/sudoers.d/lidar-app
SLEEP_TARGETS="sleep.target suspend.target hibernate.target hybrid-sleep.target"

step() { echo; echo "==> $*"; }

# ---------------------------------------------------------------- uninstall

if [[ $UNINSTALL -eq 1 ]]; then
    step "Removing services"
    for unit in pi-lidar-app vanjee-driver; do
        sudo systemctl disable --now "$unit" 2>/dev/null || true
        sudo rm -f "/etc/systemd/system/$unit.service"
    done
    sudo systemctl daemon-reload
    step "Removing the app's permissions"
    sudo rm -f "$SUDOERS" "$HELPER"
    step "Removing launcher and re-enabling sleep"
    rm -f "$LAUNCHER" "$AUTOSTART_FILE" "$OLD_LAUNCHER"
    # shellcheck disable=SC2086
    sudo systemctl unmask $SLEEP_TARGETS
    echo
    echo "Done. Your scans in $SAVE_DIR and the lines added to ~/.bashrc were left in place."
    exit 0
fi

# ---------------------------------------------------------------- checks

if [[ ! -f "$ROS_SETUP" ]]; then
    echo "ROS 2 $ROS_DISTRO_NAME was not found at $ROS_SETUP."
    echo "Install it first (see README, section 3), then run this script again."
    exit 1
fi
# shellcheck disable=SC1091
. /etc/os-release
if [[ "${VERSION_ID:-}" != "24.04" ]]; then
    echo "Warning: this script is written for Ubuntu 24.04; you have ${PRETTY_NAME:-an unknown OS}."
fi
# Use the driver built by install_driver.sh, unless a driver service is already set up.
DEFAULT_WS="$HOME/lidar_ws_v251"
if [[ -z "$DRIVER_WS$DRIVER_LAUNCH" && ! -f "$DRIVER_UNIT" \
      && -f "$DEFAULT_WS/install/setup.bash" && -f "$DRIVER_CONFIG" ]]; then
    DRIVER_WS="$DEFAULT_WS"
    DRIVER_LAUNCH="ros2 run vanjee_lidar_sdk vanjee_lidar_sdk_node --ros-args -p config_path:=$DRIVER_CONFIG"
    echo "Found the lidar driver in $DRIVER_WS. It will be set up as a service."
fi
if [[ -n "$DRIVER_LAUNCH" && -z "$DRIVER_WS" ]] || [[ -z "$DRIVER_LAUNCH" && -n "$DRIVER_WS" ]]; then
    echo "--driver-ws and --driver-launch must be given together."
    exit 1
fi
if [[ -n "$DRIVER_WS" && ! -f "$DRIVER_WS/install/setup.bash" ]]; then
    echo "$DRIVER_WS/install/setup.bash not found. Build the driver with colcon first (README, section 6)."
    exit 1
fi

# Two copies of the driver would take data from each other.
if [[ -n "$DRIVER_LAUNCH" ]] && ! systemctl is-active --quiet vanjee-driver \
   && pgrep -f 'lib/vanjee_lidar_sdk/vanjee_lidar_sdk_node' > /dev/null; then
    echo "The lidar driver is running in a terminal. Press Ctrl+C there, then run this script again."
    exit 1
fi

# ---------------------------------------------------------------- packages

step "Installing packages"
sudo apt-get update
sudo apt-get install -y python3-numpy python3-yaml tcpdump "ros-$ROS_DISTRO_NAME-rosbag2-storage-mcap" \
    python3-qrcode python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1

mkdir -p "$SAVE_DIR"

# ---------------------------------------------------------------- shell setup

step "Adding ROS 2 to ~/.bashrc"
add_line() { grep -qxF -- "$1" ~/.bashrc || echo "$1" >> ~/.bashrc; }
add_line "source $ROS_SETUP"
# Keep ROS traffic on this Pi, so other ROS users on a shared (e.g. campus) network
# don't see your topics and you don't see theirs.
add_line "export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST"
if [[ -n "$DRIVER_WS" ]]; then
    add_line "[ -f \"$DRIVER_WS/install/setup.bash\" ] && source \"$DRIVER_WS/install/setup.bash\""
fi

# ---------------------------------------------------------------- permissions

step "Letting the app start/stop the driver and set the lidar port's address"
# The helper is owned by root so the app can't change it, and it's the only command the app can run as root.
sudo install -o root -g root -m 755 "$APP_DIR/lidar-helper" "$HELPER"
RULES="$(mktemp)"
echo "$USER ALL=(root) NOPASSWD: $HELPER" > "$RULES"
if sudo visudo -cqf "$RULES"; then
    sudo install -o root -g root -m 440 "$RULES" "$SUDOERS"
    rm -f "$RULES"
else
    rm -f "$RULES"
    echo "The permission rule wasn't valid, so it wasn't installed."
    exit 1
fi

# ---------------------------------------------------------------- services

step "Installing the viewer service (starts at boot)"
sudo tee "$APP_UNIT" > /dev/null <<EOF
[Unit]
Description=Pi LiDAR viewer and recorder
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$APP_DIR
Environment=ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ExecStart=/bin/bash -c 'source "$ROS_SETUP" && exec python3 -u "$APP_DIR/lidar_app.py" --topic "$TOPIC" --save-dir "$SAVE_DIR" --port $PORT --driver-config "$DRIVER_CONFIG" --record-topics $RECORD_TOPICS'
# SIGINT lets an active recording close its bag cleanly on shutdown.
KillSignal=SIGINT
TimeoutStopSec=20
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

if [[ -n "$DRIVER_LAUNCH" ]]; then
    step "Installing the Vanjee driver service (starts at boot)"
    sudo tee "$DRIVER_UNIT" > /dev/null <<EOF
[Unit]
Description=Vanjee lidar ROS 2 driver
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$DRIVER_WS
Environment=ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
ExecStart=/bin/bash -c 'source "$ROS_SETUP" && source "$DRIVER_WS/install/setup.bash" && exec $DRIVER_LAUNCH'
KillSignal=SIGINT
TimeoutStopSec=10
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
fi

sudo systemctl daemon-reload
sudo systemctl enable pi-lidar-app
sudo systemctl restart pi-lidar-app
if [[ -n "$DRIVER_LAUNCH" ]]; then
    sudo systemctl enable vanjee-driver
    sudo systemctl restart vanjee-driver
fi

# ---------------------------------------------------------------- desktop

step "Adding 'LiDAR Scanner' to the app menu"
mkdir -p "$(dirname "$LAUNCHER")" "$(dirname "$AUTOSTART_FILE")"
rm -f "$OLD_LAUNCHER"
cat > "$LAUNCHER" <<EOF
[Desktop Entry]
Type=Application
Name=LiDAR Scanner
Comment=Control the lidar, watch the live 3D view and manage scans
Exec=/usr/bin/python3 "$APP_DIR/lidar_desktop.py" --port $PORT
Icon=applications-science
Terminal=false
Categories=Science;Utility;
EOF
if [[ $AUTOSTART -eq 1 ]]; then
    cp "$LAUNCHER" "$AUTOSTART_FILE"
else
    rm -f "$AUTOSTART_FILE"
fi

if [[ $NO_SLEEP -eq 1 ]]; then
    step "Keeping the Pi from sleeping during scans"
    # Masking the sleep targets works with or without the desktop running (field mode).
    # shellcheck disable=SC2086
    sudo systemctl mask $SLEEP_TARGETS
    # Screen blanking and lock are per-user desktop settings; only possible from the desktop session.
    if command -v gsettings > /dev/null && [[ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
        gsettings set org.gnome.desktop.session idle-delay 0
        gsettings set org.gnome.desktop.screensaver lock-enabled false
        gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-ac-type 'nothing'
        gsettings set org.gnome.settings-daemon.plugins.power sleep-inactive-battery-type 'nothing'
    else
        echo "(Not in a desktop session, so screen blanking/lock was left as is."
        echo " Run this script from a terminal on the Pi's desktop to turn those off too.)"
    fi
fi

# ---------------------------------------------------------------- done

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "Done."
echo "  App:             'LiDAR Scanner' in the app menu$([[ $AUTOSTART -eq 1 ]] && echo " (also opens when you log in)")"
echo "  Phone:           press Phone in the app and scan the QR code"
echo "  Scans saved to:  $SAVE_DIR"
echo "  Viewer logs:     journalctl -u pi-lidar-app -f"
[[ -n "$DRIVER_LAUNCH" ]] && echo "  Driver logs:     journalctl -u vanjee-driver -f"
[[ -f "$DRIVER_UNIT" ]] || echo "  The lidar driver isn't set up yet. Run install_driver.sh, then run this script again."
echo "Open a new terminal (or run 'source ~/.bashrc') so the ROS 2 settings take effect."
