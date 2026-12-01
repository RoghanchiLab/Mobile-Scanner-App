# Pi 3D LiDAR App

A lightweight live viewer and recorder for a **Vanjee WLR-722** (or any ROS 2 lidar) on a **Raspberry Pi 4B**
running **Ubuntu 24.04 Desktop + ROS 2 Jazzy**.

- **LiDAR Scanner app** on the Pi, which opens when you log in. It has the live 3D view, **Start/Stop** buttons,
  distance filter, file management and lidar connection settings.
- **Live view on a phone or laptop** over Wi-Fi. Scan the **QR code** in the app to open it.
- **Snapshot** saves the current frame as a `.pcd` file (opens in CloudCompare, Open3D, PCL, MeshLab).
- **Record** saves a ROS 2 bag of the raw point cloud stream, which you can process later into a full map.
- **Files**: view snapshots, play recordings, and rename, delete, download or copy scans to a USB drive.
- **Distance filter**: min and max sliders hide points that are too close or too far. Saved files keep every point.
- Works **offline**, so you can use it in tunnels. The viewer is plain WebGL and loads nothing from the internet.
- **Starts at boot**: the viewer and the lidar driver start with the Pi, even before anyone logs in, so you can just
  open the page on your phone.

```
WLR-722 ──ethernet──> Pi 4B: vanjee driver ──PointCloud2──> lidar_app.py ──HTTP :8080──> LiDAR Scanner app, phones
                                                                 └──> ~/lidar_scans/*.pcd, bag_*/
```

**Contents:** 1 What you need · 2 Install Ubuntu · 3 Install ROS 2 · 4 Install the app · 5 Connect the lidar ·
6 Vanjee driver · 7 Using the app · 8 Field use · 9 Making maps · 10 Touch Display 2 · 11 Remote desktop ·
Troubleshooting

**Updating an app you've already installed?** See "Updating the app" in section 4.

---

## 1. What you need

- Raspberry Pi 4B with **4 GB RAM or more** (8 GB recommended for the desktop). With 2 GB, use Ubuntu Server instead.
- microSD card, 32 GB or larger. For long recordings, add a USB SSD.
- A monitor, keyboard and mouse for the first setup.
- Ethernet cable to the lidar, and a **separate power supply for the lidar**. Check the WLR-722 manual for its
  voltage; don't power it from the Pi.
- A PC with **Raspberry Pi Imager** installed.

## 2. Install Ubuntu 24.04 Desktop

1. In Raspberry Pi Imager choose **Raspberry Pi 4** → **Other general-purpose OS → Ubuntu → Ubuntu Desktop 24.04 LTS
   (64-bit)** → your SD card, and write it.
2. Boot the Pi with the monitor attached and follow the setup screens: language, Wi-Fi, username, password.
3. Open a terminal (`Ctrl+Alt+T`) and update:
   ```bash
   sudo apt update && sudo apt full-upgrade -y
   ```
4. Turn on SSH, so you can also control the Pi from your PC (Desktop doesn't include it):
   ```bash
   sudo apt install -y openssh-server
   ```
5. Check that the **updates** and **backports** package sources are on. The ROS 2 install needs them, and the ROS 2
   Raspberry Pi guide warns that Pi images may leave them off:
   ```bash
   grep Suites /etc/apt/sources.list.d/ubuntu.sources
   ```
   The line should read `Suites: noble noble-updates noble-backports`. If a suite is missing, add it:
   ```bash
   sudo nano /etc/apt/sources.list.d/ubuntu.sources
   ```

## 3. Install ROS 2 Jazzy

These steps follow the official guide. If one fails, see "Ubuntu (deb packages)" at docs.ros.org/en/jazzy.

```bash
sudo apt install -y software-properties-common curl && sudo add-apt-repository -y universe
```
```bash
export ROS_APT_SOURCE_VERSION=$(curl -s https://api.github.com/repos/ros-infrastructure/ros-apt-source/releases/latest | grep -F "tag_name" | awk -F\" '{print $4}')
curl -L -o /tmp/ros2-apt-source.deb "https://github.com/ros-infrastructure/ros-apt-source/releases/download/${ROS_APT_SOURCE_VERSION}/ros2-apt-source_${ROS_APT_SOURCE_VERSION}.$(. /etc/os-release && echo $VERSION_CODENAME)_all.deb"
sudo dpkg -i /tmp/ros2-apt-source.deb
```
```bash
sudo apt update && sudo apt install -y ros-jazzy-desktop ros-dev-tools
```

`ros-jazzy-desktop` includes **RViz2**, which is handy for checking the lidar on the Pi's screen. If space is tight,
`ros-jazzy-ros-base` is enough for the app.

## 4. Install the app

1. Copy the `lidar_app` folder into a folder named `Pi3DLidarApp` in the Pi's home folder, so you get
   `~/Pi3DLidarApp/lidar_app/`. (The commands below use that path. If yours is different, change it in each one.) Use
   a USB stick, or copy it over the network. For that, first create the folder on the Pi:
   ```bash
   mkdir -p ~/Pi3DLidarApp
   ```
   Then run this in PowerShell on your PC, with your Pi username and the Pi's Wi-Fi address (`hostname -I` on the Pi
   shows it):
   ```powershell
   scp -r "C:\path\to\Pi 3D Lidar App\lidar_app" yourname@<pi-ip>:~/Pi3DLidarApp/
   ```
2. On the Pi, from a terminal **on the Pi's desktop**, run the installer:
   ```bash
   bash ~/Pi3DLidarApp/lidar_app/install.sh
   ```
   It:
   - installs the Python and recording packages
   - adds ROS 2 to `~/.bashrc`, set so ROS traffic stays on the Pi (other ROS users on a shared campus network won't
     see your topics)
   - starts the viewer as a background service now and at every boot
   - does the same for the lidar driver, if `install_driver.sh` has built it and no driver service is set up yet
   - adds **LiDAR Scanner** to the app menu and opens it when you log in (skip this with `--no-autostart`)
   - lets the app start and stop the driver and change the Pi's address on the lidar cable (see "What the app is
     allowed to do" in section 7)
   - stops the Pi from sleeping, blanking or locking during scans

   The script is safe to run again. To change a setting later, run it again with all the options you want (see
   `bash ~/Pi3DLidarApp/lidar_app/install.sh --help`). Options you leave out go back to their defaults, but an installed driver
   service is kept. To remove everything, run it with `--uninstall`.

3. **Test without the lidar.** The service is already using port 8080, so run the fake-data demo on another port:
   ```bash
   python3 ~/Pi3DLidarApp/lidar_app/lidar_app.py --demo --port 8081
   ```
   Open **http://localhost:8081** in Firefox on the Pi. You should see a colorful fake tunnel, with about 10 Hz in the
   top bar. Click **Menu → Snapshot**, then open it from **Files**. Press `Ctrl+C` in the terminal to stop the
   demo. (Recording only works with real ROS data, in section 7.) To see the demo in the app window instead, leave it
   running and run this in a second terminal:
   ```bash
   python3 ~/Pi3DLidarApp/lidar_app/lidar_desktop.py --port 8081
   ```

### Updating the app

1. Stop any recording and close the app window. If the driver is running in a terminal, press `Ctrl+C` there. Copy the
   new `lidar_app` folder over the old one, as in step 1. Your scans in `~/lidar_scans` and your settings in
   `~/lidar_config` aren't affected.
2. Run the installer again, with any options you used before. It restarts the viewer, and it has to be run again to
   update `lidar-helper`:
   ```bash
   bash ~/Pi3DLidarApp/lidar_app/install.sh
   ```
3. Open **LiDAR Scanner** again. Reload any other viewer pages (`Ctrl+Shift+R` on a computer).

### Open the app as soon as the Pi turns on

The viewer and driver start at boot, but the **app window** can only open after someone logs in. To skip the login
screen, open **Settings → System → Users**, click **Unlock**, and turn on **Automatic Login** for your user. **Anyone
who turns on the Pi can then use your account without a password.** It also means you're logged in on the Pi's own
screen. If **Remote Login** (section 11) won't let you in while you're logged in there, use **Desktop Sharing** instead.

## 5. Connect the lidar

**This project's lidar uses these settings.** Another lidar may use different ones, so check them in step 2.

| | Address | UDP port |
|---|---|---|
| Lidar | `172.31.255.12` | `2368` |
| Pi (`eth0`) | `172.31.255.1` | `2369` |

Watch for **255** in the third position. Typing `225` by mistake is easy and stops everything from working.

1. Plug the lidar's ethernet cable into the Pi and power the lidar. The Pi stays on the internet through Wi-Fi; the
   ethernet port is used only for the lidar. Don't connect a PC that also uses `172.31.255.1` to the same wired
   network, because two devices can't share an address.

2. **Check the lidar's network settings.** Wait about 30 seconds after powering the lidar, then run:
   ```bash
   sudo timeout 15 tcpdump -i eth0 -nn -c 10
   ```
   - **`IP 172.31.255.12.2368 > 172.31.255.1.2369: UDP`** means the lidar's address and port come first, and the Pi's
     come second. Write down your values if they're different.
   - **`ARP, Request who-has 172.31.255.1 tell 172.31.255.12`** means the lidar (`.12`) is looking for the Pi (`.1`).
     Do step 3, then run the command again to see the ports.
   - **If nothing appears,** check the lidar's power and cable.

   `tcpdump` can show packets even when the Pi's own address is wrong, so do step 4 as well.

3. **Give the Pi its address** on the ethernet port:
   ```bash
   sudo nmcli con add type ethernet ifname eth0 con-name lidar ipv4.method manual ipv4.addresses 172.31.255.1/24 ipv4.never-default yes ipv6.method disabled connection.autoconnect yes connection.autoconnect-priority 10
   ```
   ```bash
   sudo nmcli con up lidar
   ```
   **If you already have a `lidar` connection,** don't add a second one. Change it, then run the `up` command above:
   ```bash
   sudo nmcli con modify lidar connection.interface-name eth0 connection.autoconnect yes ipv4.method manual ipv4.addresses 172.31.255.1/24 ipv4.gateway "" ipv4.never-default yes
   ```
   `nmcli con show` lists all the connections. Ubuntu may also have one called `netplan-eth0`. Use `lidar`, not that
   one. If `netplan-eth0` keeps taking over `eth0`, stop it from connecting by itself:
   ```bash
   sudo nmcli con modify netplan-eth0 connection.autoconnect no
   ```

4. **Check it.** This must show `inet 172.31.255.1/24`:
   ```bash
   ip -4 addr show eth0
   ```

## 6. Vanjee driver

**Use Vanjee SDK v2.5.1.** Older versions may not show any points. This project's lidar sends **0.3° steps (packet
version 2)**. Vanjee added 0.3° support for the WLR-722 in v2.0.14, and earlier versions throw that data away without
showing an error.

| Driver | Result with this lidar |
|---|---|
| `wheelos/vanjee_driver` | Don't use. It's only a C++ library (v2.2.9), not a ROS 2 driver, and it tries to install into `/usr/local`. |
| `moritzboeker/ros2_vanjee_lidar_driver` | Don't use. It's v2.0.7: it connects to the lidar but never publishes any points. |
| **Vanjee SDK v2.5.1** (`install_driver.sh`) | **Works:** about 35,600 valid points per frame. |

The v2.5.1 code comes from a [personal GitHub upload](https://github.com/flylsGithub/Vanjee-LiDAR-SDK-Driver), not an
official Vanjee page. The installer always uses the exact version that was checked for this project. That check
searched the main source and build files for hidden commands and downloads and found none, but it wasn't a full
security review. You can also ask Vanjee for an official copy, but it would need different setup steps.

1. **Optional: check your lidar's data format.** This is useful for a different lidar, or if you get no points. Stop
   the driver first (`sudo systemctl stop vanjee-driver` if it starts at boot). The checker only listens and doesn't
   change anything on the lidar:
   ```bash
   python3 ~/Pi3DLidarApp/lidar_app/check_lidar.py
   ```
   It compares the data with what **v2.0.7** accepts, so `STEP_REJECTED (30, ...)` is **expected** for this lidar. It
   means you need a newer driver, such as v2.5.1. If your lidar uses different addresses, add the Pi's address and
   port to the end of the command. Start the driver again when you're done (`sudo systemctl start vanjee-driver`).

2. **Build the driver.** The Pi needs internet access. Run this as your normal user, **without `sudo`**:
   ```bash
   bash ~/Pi3DLidarApp/lidar_app/install_driver.sh
   ```
   It compiles one file at a time to save memory, so it can take a while. Wait for **`Done: the driver is built.`**
   It's built in `~/lidar_ws_v251`, separate from any older driver, and its settings are saved in
   `~/lidar_config/wlr722_v251.yaml`. The script:
   - switches the SDK from ROS 1 to ROS 2 and C++17
   - fixes an include for Jazzy, which has `cv_bridge.hpp` but not `cv_bridge.h`
   - sets the addresses and ports from section 5, and the topic `/vanjee_points`

   Running it again keeps your settings file. If your lidar uses different addresses or ports, change them in the
   app under **Connection** (section 7) or in that file. Don't reuse a settings file from an older driver.

3. **Start it** in a new terminal. Stop any other copy of the driver first: `pgrep -af vanjee_lidar_sdk_node` should
   print nothing. **Keep the lidar completely still until you see `Begin publish Imu`.** Points don't appear until
   this IMU check finishes, usually within a few seconds:
   ```bash
   source ~/lidar_ws_v251/install/setup.bash && ros2 run vanjee_lidar_sdk vanjee_lidar_sdk_node --ros-args -p config_path:=$HOME/lidar_config/wlr722_v251.yaml
   ```
   The top should say `v2.5.1`. You can ignore `fail to open angle file` and `fail to open imu_param file`. The driver
   has the data it needs from the lidar; it just has no file to save a copy to.

4. **Check the data** in a second terminal:
   ```bash
   ros2 topic hz /vanjee_points
   ```
   The lidar should send about 10 frames per second. Our first test showed 7.7–9.2 Hz. This command can read low on a
   Pi because the frames are large, so a low number doesn't prove that frames are being lost. We haven't found out why
   ours was low, so check a test recording before relying on it for mapping (section 9).

   Later, with the viewer receiving data, the app showed **9.8 Hz**. Open **LiDAR Scanner**. You should see the room.

5. **Let the app control it, and start it at boot.** Press `Ctrl+C` to stop the driver, then run the installer again,
   with any options you used before. It finds the driver automatically:
   ```bash
   bash ~/Pi3DLidarApp/lidar_app/install.sh
   ```
   If you already had a driver service set up, the installer keeps it. To replace it with this one, run this instead:
   ```bash
   bash ~/Pi3DLidarApp/lidar_app/install.sh --driver-ws ~/lidar_ws_v251 --driver-launch "ros2 run vanjee_lidar_sdk vanjee_lidar_sdk_node --ros-args -p config_path:=$HOME/lidar_config/wlr722_v251.yaml"
   ```
   Reboot, keep the lidar still until points appear, and check that
   the viewer shows live data. **Keep the lidar still like this every time the driver starts.**

## 7. Using the app

### Open the app

**On the Pi:** the **LiDAR Scanner** app opens when you log in. You can also open it from the app menu. On wide screens,
an open panel sits beside the live view; on narrow ones, it covers part of it. The buttons at the top left of the
window reload the app, open your scans folder, and open the same page in a web browser.

**Closing the window doesn't stop the scanner or a recording.** Both keep running in the background, and phones stay
connected. Right-click LiDAR Scanner in the app menu and choose **Pin to Dash** to keep it in the dock.

**On a phone:** connect it to the same Wi-Fi as the Pi, press **Phone** in the app, and scan the **QR code** with the
phone's camera. If there's more than one code, use the one for the network your phone is on. Guest and campus Wi-Fi
often stop devices from connecting to each other. If it won't connect, use the Pi's hotspot (section 8). Close and
reopen the Phone panel after changing networks, so the code is up to date.

**You can also type the address** into any browser:

| Where the browser is | Address |
|---|---|
| On the Pi (including through remote desktop) | `http://localhost:8080` |
| On a PC or phone on the same Wi-Fi | `http://<pi-ip>:8080` |
| On a device using the Pi's hotspot (section 8) | `http://10.42.0.1:8080` |

To find `<pi-ip>`, press **Phone** in the app, or run `hostname -I` on the Pi and use the address that **doesn't** start
with `172.31` (that one is for the lidar cable). It can change, so if you can, reserve it for the Pi in your router's
settings. Type the whole address, including **`http://`** and **`:8080`**. `https://` doesn't work, and `localhost` only
works on the Pi.

### Start and stop the scanner

Use **▶ Start** and **■ Stop** at the top, on the Pi or a phone.

- **Keep the lidar still after pressing Start,** until points appear.
- **Stop turns off the lidar driver, not the lidar.** Data stops coming in, but **the lidar stays on and will probably
  keep spinning. To turn it off completely, unplug its power.** Vanjee's driver does have a standby command, but its
  documentation doesn't say whether the motor stops, or whether standby stays on after a power cut. We haven't tested
  it, so the app doesn't use it.
- Stop a recording before you stop the scanner. Snapshots and recordings need live data to start.
- If you restart the Pi, the scanner starts again, even if you stopped it before.
- **Driver running in a terminal** means a driver was started outside the app. Press `Ctrl+C` in that terminal, then use
  **Start**. Two drivers running at once would take data from each other.

### Lidar connection settings (on the Pi only)

Press **Connection**. The checklist at the top shows whether the cable, the Pi's address, the driver and live data are
all OK. If something's wrong, **Show driver messages** shows the driver's recent messages.

Below that are the lidar's and the Pi's addresses and ports. **They must match how the lidar is already set up**
(section 5). Changing them here **doesn't change any settings on the lidar**, so only change them if yours uses
different ones. **Undo changes** loads the saved values again. When you press **Save**, the app:
- checks for mistakes first. The first three parts of both addresses must match, which catches typos like `225` for
  `255`. It also won't let you use a network that the Pi already uses for something else, such as Wi-Fi.
- updates the driver's settings file (the old one is saved as `.bak`). If needed, it also changes the Pi's address on
  the lidar cable. It doesn't change your Wi-Fi.
- restarts the scanner if it was on. If the Pi's address can't be changed, it tries to put the old settings back and
  tells you if that fails.

If the cable isn't connected, the Pi's address changes when you connect it. Saving the same settings again can also fix
a wrong Pi address. **You can't see or change these settings from a phone or another computer.**

### What the app is allowed to do

There's **no password on the viewer page. Anyone on the same network can start and stop the scanner, make recordings,
and view, download, rename, copy or delete scans**, so only use networks you trust. With the Pi's hotspot, use a strong
password. The app blocks other websites from sending it commands.

Some actions need admin rights. `install.sh` lets your user run **one program**, `/usr/local/sbin/lidar-helper`, without
a password. It can only start or stop the driver service, or change the Pi's address on `eth0` (private addresses only).
The app can't change that program. `install.sh --uninstall` removes it and its permission.

### Move around

**Drag** to rotate. **Right-drag** or **shift-drag** to pan. **Scroll** to zoom. On a touchscreen, use one finger to
rotate, and two fingers to pan and pinch-zoom. The buttons at the top (**Filter**, **Files**, **Phone**, **Menu**, and
**Connection** on the Pi) each open a panel. Press the button again to close it.

### Filter by distance

Press **Filter** and drag the sliders:
- **Min** hides points closer than this, such as you or the scanner's frame.
- **Max** hides points farther away. All the way right is **No limit**.

Distances are measured from the scanner in every direction, from 0 to 70 m. The sliders are more precise at short
distances, and Min always stays below Max. While the filter is on, its button is blue and shows the range, and
**Points** shows how many are visible (such as `12,400 of 35,600`). **Show all points** turns the filter off, and so
does opening the viewer in a new tab.

The filter works on live and saved scans. In a merged map, it measures from the map's origin (0, 0, 0). **It only
changes what you see:** snapshots, recordings and downloads always include every point.

### Save scans

Press **Menu**, then:
- **Snapshot (.pcd)** saves one full-resolution frame with fields `x y z intensity`. It always saves the latest
  **live** frame, even while you're viewing a saved scan. The scanner must be on.
- **Start/Stop recording** saves every frame the recorder receives to `~/lidar_scans/bag_YYYYMMDD_HHMMSS/`, plus the
  IMU data. **Stop the recording before you power off the Pi**, so the recording is closed properly.

### Manage files

Press **Files** to see your scans, newest first. The one you're viewing is highlighted. Use **Show** to list only
recordings or only snapshots. Tap a scan, or its **View** button, to open it.
- **Snapshots** (`.pcd`) open as a single frame. You can also view other `.pcd` files, such as finished maps, by
  copying them into `~/lidar_scans` (letters, numbers, `.`, `_` and `-` only in the name) and pressing
  **Refresh**. Files must be uncompressed (ASCII or binary). Very large ones are thinned out to 2 million points.
- **Recordings** open at their first frame. Press **Play** or **Pause**, or drag the slider to jump to another time.
  Playback uses the recorded speed, but can be slower if the Pi or Wi-Fi can't keep up. It shows one frame at a time,
  so it isn't a combined map (see section 9). You can't view a recording until you stop it.
- **Back to live** or **Live view** returns to the live scan. New recordings continue while you view an old one, but
  this uses more of the Pi's power, so avoid it during important recordings.
- **Rename** changes a scan's name. Use only letters, numbers, `.`, `_` and `-` (no spaces). Snapshots keep `.pcd`.
- **Download** (phones and other computers only) saves a copy. Recordings come as a `.zip`.
- **Delete** permanently removes a scan, after asking you to confirm. To delete several, tick them and use the
  **Delete** button at the top of the list.
- **Copy to USB:** plug a USB drive into the Pi and tick the scans. Choose the drive and press **Copy to USB**. They're
  copied to a `lidar_scans` folder on the drive, and the originals stay on the Pi.
  - If the drive already has something with the same name, that scan is **skipped. It may not be the same scan**, so
    check before deleting the original. Rename one and copy it again if you need both.
  - You can use the app while it copies, but you can't rename or delete the scans being copied. Avoid copying during
    important recordings.
  - **Eject the drive in Ubuntu's Files app before you unplug it.** For files over 4 GB, use a drive formatted as exFAT,
    because FAT32 can't store them.
  - Drives only appear if Ubuntu has mounted them. This usually needs someone to be logged in to the Pi's desktop, so it
    may not work with the desktop turned off (section 8).

### Other tools

**Export a bag to `.pcd` files:**
```bash
python3 ~/Pi3DLidarApp/lidar_app/bag_to_pcd.py ~/lidar_scans/bag_20261120_120000              # one .pcd per frame
python3 ~/Pi3DLidarApp/lidar_app/bag_to_pcd.py ~/lidar_scans/bag_20261120_120000 --every 10   # every 10th frame
python3 ~/Pi3DLidarApp/lidar_app/bag_to_pcd.py ~/lidar_scans/bag_20261120_120000 --merge      # one file (only if the scanner was stationary)
```

**Saving to a USB SSD:** Ubuntu Desktop mounts drives at `/media/<you>/<drive name>`. Re-run the installer with
`--save-dir "/media/<you>/<drive name>/lidar_scans"`. A 32 GB SD card fills quickly. To see how fast, check the size
of a 20-second test recording in **Files**.

**Other app options**, for running it by hand with `python3 lidar_app.py`:

| Option | Default | Meaning |
|---|---|---|
| `--topic` | `/vanjee_points` | PointCloud2 topic to view and record |
| `--record-topics /topic1 /topic2` | none | extra topics to include in recordings. `install.sh` uses `/vanjee_lidar_imu_packets` (the lidar's IMU). To change it there, use `--record-topics "/topic1 /topic2"`, in quotes. |
| `--save-dir` | `~/lidar_scans` | where scans go |
| `--port` | `8080` | web port |
| `--driver-config` | `~/lidar_config/wlr722_v251.yaml` | the driver's settings file, which **Connection** changes |
| `--max-view-points` | `60000` | most points sent to the browser per frame, for live view and playback. Lower this if the view lags. |

## 8. Field use

**Run without the desktop.** The desktop uses about 1 GB of RAM and keeps the CPU busy, which makes the Pi hotter and
leaves less for recording. Before going into the field:
```bash
sudo systemctl set-default multi-user.target
```
After a reboot the Pi starts with a text console only, so the LiDAR Scanner app window doesn't open. The lidar driver
and the viewer still start automatically. Use your phone instead: it has everything except the connection settings, but
Copy to USB may not work. Save the phone's address before you turn off the desktop. Back at a desk, turn the desktop back on:
```bash
sudo systemctl set-default graphical.target
```

**No Wi-Fi in the tunnel?** Make the Pi its own hotspot and connect your phone to it:
```bash
sudo nmcli dev wifi hotspot ifname wlan0 ssid lidar password <choose-a-password>
```
```bash
sudo nmcli con modify Hotspot connection.autoconnect yes connection.autoconnect-priority 100
```
The second command makes the hotspot start at every boot. Then open **http://10.42.0.1:8080** on your phone. While
the hotspot is on, the Pi has no internet. To go back to your normal Wi-Fi:
```bash
sudo nmcli con modify Hotspot connection.autoconnect no && sudo nmcli con down Hotspot
```

**Before each trip:** check free disk space in the viewer's top bar. Make a short test recording and play it back from
**Files**. Keep the lidar still each time you power it on, until points appear.

## 9. Making maps of rooms and tunnels

A single frame from a 32-channel lidar is sparse. To map a large room or a long tunnel, you **move the scanner and
register (stitch) the frames together**. That step is SLAM / lidar odometry. The easiest workflow is to record on the
Pi and process the bag on a laptop:

- **KISS-ICP** (lidar-only, ROS 2 package `kiss_icp`): simple, robust, and needs no tuning. It can run on a recorded
  bag and gives you a merged map. A good first choice.
- **FAST-LIO2 / LIO-SAM** (lidar + IMU): more accurate, and it holds up better in **long, featureless tunnels**, where
  lidar-only odometry tends to slip along the tunnel axis. The WLR-722 has a **built-in IMU** that sends about 200
  readings per second. The driver publishes them on `/vanjee_lidar_imu_packets`, and `install.sh` sets up recordings
  to include them. **You can't add IMU data to a recording afterward**, so check for it before an important scan. We
  haven't tested this lidar with FAST-LIO2 or LIO-SAM yet. Both need settings for the lidar's data format and the
  IMU's position.

**Check a test recording before you rely on it.** Record for about a minute, stop, then run this with your recording's
name:
```bash
ros2 bag info ~/lidar_scans/bag_20261120_120000
```
Both `/vanjee_points` and `/vanjee_lidar_imu_packets` should be listed. Divide each one's **Count** by the **Duration**
in seconds. You should get about **10** per second for points and **200** for the IMU. If points are well below 10,
close any viewer tabs, turn off the desktop (section 8), save to a USB SSD, and test again.

**Timestamps come from the lidar's own clock** (`use_lidar_clock: true`), which may not match the Pi's. Our lidar's
clock read August 2024 in November 2026. Data from other sensors using the Pi's clock won't line up with it unless you
sync the clocks or correct the times.

Tips for good maps: walk slowly, avoid fast spins, keep some overlap, and in tunnels pause briefly at junctions and
features.

For viewing and measuring `.pcd` files on a laptop, use **CloudCompare** (free).

## 10. Raspberry Pi Touch Display 2 (7-inch)

**Ubuntu 24.04 includes this display's drivers** (checked in the Pi kernel packages 6.8.0-1004 and 6.8.0-1068), and
Raspberry Pi says it works with the Pi 4. But Ubuntu 24.04's boot software is from March 2024, before the display was
released, so it may not detect the display or may mistake it for the original 7-inch one, which uses the same chip
address (`0x45`). `touch_display.sh` chooses the right display instead. **We haven't confirmed it on our Pi yet.**

While the display is blank, use SSH, remote desktop or an HDMI screen.

1. **Check the cables. Always unplug the Pi's power first:** Raspberry Pi warns that connecting the power cable
   incorrectly can damage the display.
   - **Ribbon cable:** use the one that's **the same width at both ends (15-way to 15-way)**. The one with a narrower
     end is for the Pi 5. On the Pi, use the connector marked **DISPLAY**, not CAMERA, with the metal contacts facing
     the **Ethernet and USB ports**. On the display, the contacts face **up, away from the display**. Push the cable
     all the way in and close both clips.
   - **Power cable:** the small plug goes into **J1** on the display. With the Pi's USB and Ethernet ports facing down,
     the 3-pin plug goes at the **top of the right-hand column** of pins: **red on pin 2** (the top pin) and **black on
     pin 6** (the third pin down).

2. **See what's wrong.** This doesn't change anything:
   ```bash
   sudo bash ~/Pi3DLidarApp/lidar_app/touch_display.sh check
   ```
   The **RESULT** at the end says what to do next. `NOT_ENABLED` is the most likely.

3. **Turn the display on** if the result is `NOT_ENABLED`:
   ```bash
   sudo bash ~/Pi3DLidarApp/lidar_app/touch_display.sh enable
   ```
   This backs up `/boot/firmware/config.txt`, then adds the display's settings. It also turns off settings that would
   conflict, including automatic display detection and any display lines you added by hand. If you use another DSI
   display, this turns it off too.

4. **Turn the Pi fully off and on.** A normal restart may not reset the display. Run `sudo poweroff`, wait for the
   green light to stop flashing, and unplug the power for 10 seconds. Plug it back in, wait 2 minutes, and run `check`
   again if the display is still blank.

| RESULT | What it means |
|---|---|
| `NO_SETUP_FILE` | Ubuntu's setup file for the display is missing. Update Ubuntu, then restart. |
| `NOT_ENABLED` | Ubuntu supports the display, but it isn't turned on. Do step 3. |
| `NOT_LOADED` | It's turned on, but the Pi didn't load it. Turn the Pi fully off and on. |
| `NO_ANSWER` | The display isn't answering. It's usually the cables or power, so repeat step 1. |
| `NO_PICTURE_DRIVER` | The display is answering, but its picture driver didn't start. Look at the kernel messages in the output. |
| `NOT_IN_USE` | Turn on the built-in display in **Settings → Displays**. If you can't, unplug any HDMI screen and turn the Pi fully off and on. |
| `BACKLIGHT_OFF` | Turn up the brightness in Ubuntu's top-right menu, or turn the Pi fully off and on. |
| `NO_TOUCH` | Ubuntu is sending a picture, but touch isn't working. Turn the Pi fully off and on, and check the ribbon cable. |
| `ALL_ON` | Ubuntu says everything's on. If the display is still blank, see below. |

**If it says `ALL_ON` but is still blank,** it may be a known kernel problem. In September 2024, Raspberry Pi fixed a
fault that could stop the panel's startup commands, and another that could stop it coming back after it turned off.
We found no sign of either fix in Ubuntu 6.8.0-1068's change log. Turn the Pi fully off and on up to three times. If
that works, keep screen blanking turned off (`install.sh` does this when you run it on the Pi's desktop). If it doesn't
work reliably, use a phone or PC, or an HDMI screen (for touch, choose one that sends touch over USB). Updating Ubuntu
24.04 may add the fixes later. Don't move to a newer Ubuntu version just for this: it would also mean changing your
ROS 2 version and rebuilding the driver.

**To rotate the picture,** use **Settings → Displays → Orientation**. Touch should rotate too. **Don't add `rotation=`
to the display's line in `config.txt`:** that option was added to the display's setup in newer kernels, and the 6.8
version doesn't have it.

**To undo the setup,** run this, then restart. It keeps any other changes you've made to the file:
```bash
sudo bash ~/Pi3DLidarApp/lidar_app/touch_display.sh undo
```
**If the Pi won't start,** put its SD card in a PC. On the small boot partition, rename `config.txt` to
`config.txt.bad`, then rename `config.txt.before-touch-display` to `config.txt`.

## 11. Remote desktop

Use remote desktop to set up the Pi. **To watch scans, open the viewer in your own device's browser** (section 7),
because 3D views are slow over remote desktop.

**On the Pi,** open **Settings → System → Remote Desktop** and turn on one or both:

| Mode | What you get | Port |
|---|---|---|
| **Remote Login** | A separate desktop session. Nobody has to be logged in at the Pi. | `3389` |
| **Desktop Sharing** | What's on the Pi's own screen. Someone must be logged in at the Pi. Turn on **Remote Control** to click and type. | `3390` if both modes are on |

Set a strong username and password there. They're **separate from your Pi login**. Find the Pi's address with
`hostname -I`. If you've turned on Ubuntu's firewall (it's off by default), allow remote desktop:
```bash
sudo ufw allow 3389:3390/tcp
```

**From Windows:** open **Remote Desktop Connection** and enter `<pi-ip>:3389`. Remmina only runs on Linux.

**From Linux:** install Remmina, add a connection, choose **RDP**, and enter `<pi-ip>:3389` as the server:
```bash
sudo apt install -y remmina remmina-plugin-rdp
```

Use port `3390` instead for Desktop Sharing if both modes are on. Accept the certificate warning and enter the
**remote desktop** login first. With Remote Login, Ubuntu then asks for your **normal Pi login**.

- **Error `0x204`:** the PC can't reach the Pi. Check its current address with `hostname -I`, and make sure both
  devices are on the same network. On the Pi, `sudo ss -tlnp | grep 33` should show port 3389, 3390 or both.
- **Other connection problems:** log out on the Pi, click the gear icon on the login screen, and choose **Ubuntu**
  instead of **Ubuntu on Xorg**.
- Remote desktop doesn't work when the desktop is turned off (section 8). Never open its ports to the internet on your
  router.

## Troubleshooting

### The app on the Pi

| What you see | What to try |
|---|---|
| The Touch Display 2 is blank | Run `sudo bash ~/Pi3DLidarApp/lidar_app/touch_display.sh check` and follow its **RESULT** (section 10). |
| The app doesn't open when you log in | Open **LiDAR Scanner** from the app menu. If it opens, run `install.sh` again without `--no-autostart`. If it doesn't, run `python3 ~/Pi3DLidarApp/lidar_app/lidar_desktop.py` in a terminal and read the error. If you see the login screen, see "Open the app as soon as the Pi turns on" (section 4). |
| "Waiting for the scanner software to start…" doesn't go away | Run `systemctl status pi-lidar-app` and `journalctl -u pi-lidar-app -n 40 --no-pager`. Check that all the files from `lidar_app` were copied, then run `install.sh` again. |
| The app's live view is blank or keeps crashing | Close the app and run `python3 ~/Pi3DLidarApp/lidar_app/lidar_desktop.py --safe-graphics`. If that works, add ` --safe-graphics` to the end of the `Exec=` line in both copies of `io.github.pilidar.Scanner.desktop`: one in `~/.local/share/applications/` and one in `~/.config/autostart/`. Running `install.sh` again undoes this. Otherwise, use the web browser button or a phone. |
| "The 3D view isn't working here because WebGL isn't available" | Try `--safe-graphics`, as above. The other controls still work, and you can use the live view in a browser or on a phone. |
| "Scanner control isn't set up" or "a password is required" | Run `install.sh` again. |
| "Driver not installed" | Run `install_driver.sh`, then `install.sh` (section 6). |
| "Scanner driver failed" | Press **Connection → Show driver messages** on the Pi, fix the problem, then press **Start**. |
| The scanner keeps showing "Scanner starting…" | The driver may be failing and restarting. Press **Connection → Show driver messages** on the Pi. |
| The **Connection** button is missing | It only appears on the Pi, at `localhost` or `127.0.0.1`. Use the app window or `http://localhost:8080`. |
| "Reload the page and try again" | The page is from an older version, or you opened it at an unusual address. Reload it, or use an address from section 7. |
| No QR code, only an address | Run `install.sh` again to install `python3-qrcode`. You can also type the address into the phone. |
| A phone can't open the QR code's address | Check that the phone is on the same network as the Pi and turn off mobile data and any VPN. Close and reopen the **Phone** panel. Guest and campus Wi-Fi may block it, so try the Pi's hotspot (section 8). |
| "No USB drive found" | Open the drive in Ubuntu's Files app to mount it. The drive your scans are saved on isn't listed. |

### Viewer and recordings

| What you see | What to try |
|---|---|
| Viewer page doesn't load, or shows a network error | Check the address (section 7): use `http://`, include `:8080`, and only use `localhost` on the Pi. Close old viewer tabs, turn off HTTPS-only mode for this address and any VPN, and don't use guest Wi-Fi. |
| It still doesn't load | On the Pi, run `curl -sS http://localhost:8080/api/status`. If the output starts with `{"topic"`, the app is working, so check the browser and network. Otherwise, run `journalctl -u pi-lidar-app -n 40 --no-pager`. |
| New buttons are missing after an update | Run `install.sh` again (see "Updating the app" in section 4). Then close and reopen the app, and reload other viewer pages. |
| "There's no live data. Start the scanner first" | Press **Start** and wait for points to appear. If they don't, check the Lidar and driver section below. |
| Points are missing from the view | If the **Filter** button is blue, press it and choose **Show all points**. |
| "This recording wasn't closed properly" | The Pi probably lost power while recording, or the recording never started properly. Make a backup copy, then try `ros2 bag reindex <folder>` with the recording's folder. This may not recover everything, or work at all. |
| "This recording has no point clouds" | No points were recorded. Check that the live view works before you record. |
| "Viewing recordings needs ROS 2" | Start the app with ROS 2 loaded. The service from `install.sh` does this for you. |
| Recording playback is slow | Close other viewer tabs. On slow Wi-Fi, lower `--max-view-points`, or download the recording. |

### Lidar and driver

| What you see | What to try |
|---|---|
| `bind: Cannot assign requested address` | `eth0` doesn't have the driver's `host_address`. Check for `225` instead of `255` in both places (section 5). |
| `ERRCODE_MSOPTIMEOUT` keeps repeating | The driver isn't receiving data. Check the power and cable, and compare its addresses and ports with `tcpdump` (section 5). Make sure only one copy is running: `pgrep -af vanjee_lidar_sdk_node`. If `sudo ufw status` says the firewall is active, run `sudo ufw allow in on eth0 from 172.31.255.12`. |
| `ERRCODE_NODIFOPRECV` keeps repeating | The driver hasn't received all the calibration data it needs. Check `lidar_msop_port` (`2368`), then restart the lidar and the driver. |
| Stuck on `Waiting for IMU calibration...`, or `Do not move during IMU calibration` | Keep the lidar completely still; the driver tries again by itself. If it's stuck for over a minute, restart the lidar and the driver. |
| The driver gets calibration data but never publishes points | Make sure it says `v2.5.1` at the top. Versions before v2.0.14 don't support 0.3° steps. Run `check_lidar.py` (section 6). |
| `IP configuration could not be reserved` | Make sure you're using the `lidar` connection, not `netplan-eth0`, and that no other device on the cable uses `172.31.255.1`. Then check `journalctl -u NetworkManager -n 40 --no-pager`. |
| Build error about `/usr/local` | You're building `wheelos/vanjee_driver`. Don't use `sudo`; use `install_driver.sh` instead (section 6). |
| `ros2 topic hz` says the topic isn't published yet | Check the driver is running, then run `ros2 topic info /vanjee_points -v --no-daemon --spin-time 5`. If it finds no publisher, run `export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_DOMAIN_ID=0; unset ROS_LOCALHOST_ONLY RMW_IMPLEMENTATION` in **both** terminals, then restart the driver. |
| `ros2 topic hz` finds the topic but shows no rate | It's waiting for points, not frozen. Check the driver's messages against this table. |

### Other problems

| What you see | What to try |
|---|---|
| "Waiting for /vanjee_points…" | `ros2 topic list`. If the topic has another name, re-run `install.sh --topic <name>`. If there's no topic, the driver isn't running: `journalctl -u vanjee-driver -f`. |
| `tcpdump` shows nothing | Check the lidar's power and the cable. Check that eth0 is up with `ip link`. |
| `ros2 topic list` in a terminal doesn't show the topics the services publish | Open a new terminal after running `install.sh`. Both need `ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST`, which the installer adds to `~/.bashrc`. |
| A laptop running RViz2 can't see the Pi's topics | That's expected, since ROS traffic is kept on the Pi. Use the web viewer, or remove the `ROS_AUTOMATIC_DISCOVERY_RANGE` line from `~/.bashrc` and from both services. |
| View is laggy | Use a smaller point size. Set `--max-view-points 20000` by editing `ExecStart` in `/etc/systemd/system/pi-lidar-app.service`, then run `sudo systemctl daemon-reload && sudo systemctl restart pi-lidar-app`. |
| Recording fails to start | Check the service log. `ros2 bag` comes with ROS 2, so make sure ROS 2 is installed (section 3). |
| Driver fails to build | Read the first `error:` in the output (warnings are fine). If it was `Killed`, the Pi ran out of memory: close other programs or turn off the desktop (section 8), then run `install_driver.sh` again. |

## Files

- [`lidar_app/lidar_desktop.py`](lidar_app/lidar_desktop.py): the LiDAR Scanner app window (GTK and WebKitGTK)
- [`lidar_app/lidar_app.py`](lidar_app/lidar_app.py): ROS 2 subscriber, web server, snapshots, recording, playback and file management
- [`lidar_app/scanner.py`](lidar_app/scanner.py): Start/Stop, connection settings and phone QR codes
- [`lidar_app/usbcopy.py`](lidar_app/usbcopy.py): copies scans to USB drives
- [`lidar_app/lidar-helper`](lidar_app/lidar-helper): the only program the app can run with admin rights
- [`lidar_app/web/`](lidar_app/web/): the live view (`viewer.js`) and app controls (`app.js`) (WebGL, no dependencies)
- [`lidar_app/bag_to_pcd.py`](lidar_app/bag_to_pcd.py): export bag frames to `.pcd`
- [`lidar_app/install.sh`](lidar_app/install.sh): app installer for Ubuntu 24.04 Desktop + Jazzy (services, launcher, sleep settings)
- [`lidar_app/install_driver.sh`](lidar_app/install_driver.sh): downloads and builds the Vanjee v2.5.1 driver, and creates its settings file
- [`lidar_app/touch_display.sh`](lidar_app/touch_display.sh): checks, sets up or undoes the 7-inch Touch Display 2
- [`lidar_app/check_lidar.py`](lidar_app/check_lidar.py): checks the lidar's data format. It only listens and doesn't change the lidar.
