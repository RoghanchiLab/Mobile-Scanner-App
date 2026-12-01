#!/usr/bin/env bash
# Build Vanjee SDK v2.5.1 for ROS 2 Jazzy (WLR-722 with 0.3 degree steps).
#
#   bash install_driver.sh          (as your normal user, not with sudo)
#
# Uses its own workspace, ~/lidar_ws_v251, so an older driver is left alone.
# Safe to run again. An existing settings file is kept. New settings files use the
# addresses and ports of the project's lidar (172.31.255.12:2368 -> 172.31.255.1:2369).

set -eo pipefail

REPO=https://github.com/flylsGithub/Vanjee-LiDAR-SDK-Driver.git
COMMIT=b068f4190793c9a1b2d0595caca504a20fa05b53   # "version 2.5.1", the reviewed version
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WS="$HOME/lidar_ws_v251"
SRC="$WS/vanjee_sdk"
PKG="$SRC/src/vanjee_lidar_sdk"
CONFIG="$HOME/lidar_config/wlr722_v251.yaml"
ROS_SETUP="${ROS_SETUP:-/opt/ros/jazzy/setup.bash}"

step() { echo; echo "==> $*"; }
fail() { echo; echo "ERROR: $*"; exit 1; }
# need FILE TEXT: stop if an edit didn't take effect
need() { grep -qF -- "$2" "$1" || fail "Expected '$2' in $1"; }

[[ $EUID -ne 0 ]] || fail "Run this as your normal user, without sudo."
[[ -f "$ROS_SETUP" ]] || fail "ROS 2 Jazzy was not found at $ROS_SETUP."

step "Installing build packages"
sudo apt-get update
sudo apt-get install -y git build-essential cmake libyaml-cpp-dev libopencv-dev \
    python3-colcon-common-extensions ros-jazzy-ament-cmake ros-jazzy-rosidl-default-generators \
    ros-jazzy-cv-bridge ros-jazzy-image-transport

step "Downloading Vanjee SDK v2.5.1"
mkdir -p "$WS"
[[ -d "$SRC/.git" ]] || git clone "$REPO" "$SRC"
git -C "$SRC" -c advice.detachedHead=false checkout -f "$COMMIT"

step "Setting it up for ROS 2 Jazzy"
# colcon reads package.xml before CMake runs, and the one in the repo is for ROS 1.
cp "$PKG/package_ros2.xml" "$PKG/package.xml"
sed -i -E \
    -e 's/^set\(COMPILE_METHOD CATKIN\)/set(COMPILE_METHOD COLCON)/' \
    -e 's/^( *)# find_package\(ament_cmake REQUIRED\)/\1find_package(ament_cmake REQUIRED)/' \
    -e 's/^( *)set\(CMAKE_CXX_STANDARD 14\)/\1set(CMAKE_CXX_STANDARD 17)/' \
    "$PKG/CMakeLists.txt"
# Jazzy's cv_bridge only has the .hpp header.
sed -i 's#cv_bridge/cv_bridge\.h>#cv_bridge/cv_bridge.hpp>#' "$PKG/src/source/source_img_packet_ros.hpp"
need "$PKG/package.xml" "ament_cmake"
need "$PKG/CMakeLists.txt" "set(COMPILE_METHOD COLCON)"
need "$PKG/CMakeLists.txt" "  find_package(ament_cmake REQUIRED)"
need "$PKG/CMakeLists.txt" "set(CMAKE_CXX_STANDARD 17)"
need "$PKG/src/source/source_img_packet_ros.hpp" "cv_bridge/cv_bridge.hpp>"

step "Building (this can take a while on a Pi 4)"
# Ignore any older driver workspace loaded in this terminal.
unset AMENT_PREFIX_PATH CMAKE_PREFIX_PATH COLCON_PREFIX_PATH LD_LIBRARY_PATH PYTHONPATH
# shellcheck disable=SC1090
source "$ROS_SETUP"
cd "$WS"
# --base-paths: the repo's own src/ has a ROS 1 CMakeLists.txt that colcon should not pick up.
# One job at a time, to avoid running out of memory.
MAKEFLAGS=-j1 colcon build --base-paths "$PKG" --packages-select vanjee_lidar_sdk --parallel-workers 1
[[ -x "$WS/install/vanjee_lidar_sdk/lib/vanjee_lidar_sdk/vanjee_lidar_sdk_node" ]] || fail "The build didn't create the driver."

step "Creating the lidar settings"
mkdir -p "$(dirname "$CONFIG")"
if [[ -f "$CONFIG" ]]; then
    echo "Keeping your existing $CONFIG"
else
    tr -d '\r' < "$PKG/config/config_722.yaml" | sed -E \
        -e 's/^( *host_msop_port: *)[0-9]+/\12369/' \
        -e 's/^( *lidar_msop_port: *)[0-9]+/\12368/' \
        -e 's/^( *host_address: *)[0-9.]+/\1172.31.255.1/' \
        -e 's/^( *lidar_address: *)[0-9.]+/\1172.31.255.12/' \
        -e 's#/vanjee_points722#/vanjee_points#' > "$CONFIG.part"
    need "$CONFIG.part" "lidar_type: vanjee_722"
    need "$CONFIG.part" "host_msop_port: 2369"
    need "$CONFIG.part" "lidar_msop_port: 2368"
    need "$CONFIG.part" "host_address: 172.31.255.1 "
    need "$CONFIG.part" "lidar_address: 172.31.255.12 "
    need "$CONFIG.part" "ros_send_point_cloud_topic: /vanjee_points "
    mv "$CONFIG.part" "$CONFIG"
    echo "Created $CONFIG"
fi

echo
RUN="ros2 run vanjee_lidar_sdk vanjee_lidar_sdk_node --ros-args -p config_path:=$CONFIG"
echo "Done: the driver is built. To start it (keep the lidar still until it says 'Begin publish Imu'):"
echo
echo "  source $WS/install/setup.bash && $RUN"
echo
echo "Once you see the live scan, press Ctrl+C, then run this to set up the app and start the driver at every boot:"
echo
echo "  bash \"$APP_DIR/install.sh\""
echo
echo "If you've set up a driver service before, use this command instead, to replace it:"
echo
echo "  bash \"$APP_DIR/install.sh\" --driver-ws $WS --driver-launch \"$RUN\""
