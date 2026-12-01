#!/usr/bin/env bash
# Set up the 7-inch Raspberry Pi Touch Display 2 on a Pi 4 with Ubuntu 24.04.
#
#   sudo bash touch_display.sh check     find out what's working (changes nothing)
#   sudo bash touch_display.sh enable    turn the display on in the boot settings
#   sudo bash touch_display.sh undo      put the boot settings back
#
# Ubuntu 24.04 includes this display's drivers, but its boot software is from March 2024,
# before the display was released, so the display is chosen here instead of detected.
# Run it over SSH or remote desktop, or with an HDMI screen, while the display is blank.

set -uo pipefail

ROOT="${TEST_ROOT:-}"    # only used for testing
CONFIG="$ROOT/boot/firmware/config.txt"
BACKUP="$CONFIG.before-touch-display"
OVERLAY=vc4-kms-dsi-ili9881-7inch
DTBO="$ROOT/boot/firmware/overlays/$OVERLAY.dtbo"
TREE="$ROOT/sys/firmware/devicetree/base"
BEGIN="# BEGIN touch_display.sh"
END="# END touch_display.sh"
OFF="#touch_display.sh# "   # put in front of lines that conflict; undo removes it

fail() { echo "ERROR: $*"; exit 1; }

# The settings without this script's changes
original() {
    sed -e "/^$BEGIN/,/^$END/d" -e "s/^$OFF//" "$CONFIG"
}

# Replace config.txt in one step, so a power cut can't leave half a file
save() {
    local new="$CONFIG.new"
    cat > "$new" && [[ -s "$new" ]] && sync && mv "$new" "$CONFIG" && sync \
        || { rm -f "$new"; fail "Couldn't save $CONFIG. It wasn't changed."; }
}

in_config() { grep -qE "^[[:space:]]*dtoverlay=$1([,[:space:]]|\$)" "$CONFIG"; }
in_tree() { grep -rqas -- "$1" "$TREE"; }   # what the Pi actually loaded when it started
driver_for() { compgen -G "$ROOT/sys/bus/i2c/devices/*-$1/driver" > /dev/null; }

enable() {
    if [[ ! -f "$DTBO" ]]; then
        fail "Ubuntu's setup file for this display is missing: $DTBO
Update Ubuntu and restart, then try again: sudo apt update && sudo apt full-upgrade"
    fi
    local settings
    settings="$(original)" || fail "Couldn't read $CONFIG"
    [[ -n "$settings" ]] || fail "$CONFIG is empty, so it wasn't changed."
    if [[ ! -f "$BACKUP" ]]; then
        cp "$CONFIG" "$BACKUP" && sync || fail "Couldn't make a backup, so nothing was changed."
    fi

    # Turn off anything that conflicts: automatic detection (the original 7-inch display uses the
    # same chip address, so it could be mistaken for this one), other DSI displays, and old options.
    settings="$(sed -E "s/^([[:space:]]*(display_auto_detect|disable_touchscreen|ignore_lcd)=|[[:space:]]*dtoverlay=(vc4-fkms-v3d|vc4-kms-dsi-))/$OFF\1/" <<< "$settings")"
    {
        echo "$settings"
        echo "$BEGIN"
        echo "[all]"
        echo "display_auto_detect=0"
        # The display needs the main graphics driver, loaded before it
        grep -qE '^[[:space:]]*dtoverlay=vc4-kms-v3d([,[:space:]]|$)' <<< "$settings" || echo "dtoverlay=vc4-kms-v3d"
        echo "dtoverlay=$OVERLAY"
        echo "$END"
    } | save || exit 1
    in_config "$OVERLAY" || fail "The change wasn't saved. Your original settings are in $BACKUP"

    echo "The display is now set up. Your original boot settings are saved in:"
    echo "  $BACKUP"
    echo
    echo "Now turn the Pi off completely. A normal restart may not reset the display:"
    echo "  1. Run: sudo poweroff"
    echo "  2. Wait for the green light to stop flashing, then unplug the Pi's power for 10 seconds."
    echo "  3. Check the display's cables while the power is unplugged."
    echo "  4. Plug the power back in and wait 2 minutes."
    echo "If the display is still blank, run: sudo bash \"$0\" check"
}

undo() {
    if ! grep -q "^$BEGIN" "$CONFIG"; then
        echo "The display isn't set up by this script, so there's nothing to undo."
        return
    fi
    original | save || exit 1
    echo "Done. The display's settings were removed; other changes to the file were kept."
    echo "Restart the Pi to apply this: sudo reboot"
}

check() {
    local f v
    echo "== Pi and kernel"
    tr -d '\0' < "$TREE/model" 2> /dev/null; echo
    uname -r

    echo "== Display settings in $CONFIG"
    grep -nE '^[[:space:]]*(\[|include|display_auto_detect|disable_touchscreen|ignore_lcd|dtoverlay=vc4)' "$CONFIG"

    echo "== What the Pi found"
    local file=no config=no loaded=no old=no board=no touch=no connected=no shown=no light=yes
    [[ -f "$DTBO" ]] && file=yes
    in_config "$OVERLAY" && config=yes
    in_tree "raspberrypi,dsi-7inch" && loaded=yes
    in_tree "raspberrypi,7inch-touchscreen-panel-regulator" && old=yes
    driver_for 0045 && board=yes
    driver_for 005d && touch=yes
    for f in "$ROOT"/sys/class/drm/card*-DSI-*; do
        [[ -e "$f/status" ]] || continue
        echo "$(basename "$f"): $(cat "$f/status"), $(cat "$f/enabled" 2> /dev/null)"
        [[ "$(cat "$f/status")" == connected ]] && connected=yes
        [[ "$(cat "$f/enabled" 2> /dev/null)" == enabled ]] && shown=yes
    done
    for f in "$ROOT"/sys/class/backlight/*; do
        [[ -e "$f/brightness" ]] || continue
        v="$(cat "$f/brightness")"
        echo "Backlight $(basename "$f"): brightness $v, power setting $(cat "$f/bl_power" 2> /dev/null) (0 is on)"
        [[ "$v" == 0 || "$(cat "$f/bl_power" 2> /dev/null)" =~ ^[1-9] ]] && light=no
    done
    echo "Setup file in Ubuntu:            $file"
    echo "Turned on in the boot settings:  $config"
    echo "Loaded when the Pi started:      $loaded"
    echo "Display's circuit board answers: $board"
    echo "Display connected:               $connected"
    echo "Touch driver running:            $touch"

    echo "== Display messages from the kernel"
    dmesg 2> /dev/null | grep -iE 'ili9881|dsi|goodix|panel|-0045|-005d|voltage' | tail -n 30
    f="$ROOT/sys/kernel/debug/devices_deferred"
    [[ -s "$f" ]] && { echo "Still waiting for something:"; cat "$f"; }

    echo
    echo "== RESULT"
    if [[ $file == no ]]; then
        echo "NO_SETUP_FILE: Ubuntu's setup file for this display is missing. Update Ubuntu, restart and check again:"
        echo "  sudo apt update && sudo apt full-upgrade"
    elif [[ $config == no ]]; then
        echo "NOT_ENABLED: Ubuntu supports this display, but it isn't turned on. Run:"
        echo "  sudo bash \"$0\" enable"
        [[ $old == yes ]] && echo "(The Pi loaded the setup for the original 7-inch display instead. 'enable' fixes that.)"
    elif [[ $loaded == no ]]; then
        echo "NOT_LOADED: it's turned on, but the Pi didn't load it. If you haven't turned the Pi fully off and on"
        echo "since running 'enable', do that now. Otherwise, send all of this output."
    elif [[ $board == no ]]; then
        echo "NO_ANSWER: the setup is loaded, but the display isn't answering. This is usually a cable or power problem."
        echo "Run 'sudo poweroff', unplug the power, then check both ends of the ribbon cable and the power cable."
        echo "If the messages above say 'Unknown revision', send all of this output instead."
    elif [[ $connected == no ]]; then
        echo "NO_PICTURE_DRIVER: the display is answering, but its picture driver didn't start. Send all of this output."
    elif [[ $shown == no ]]; then
        echo "NOT_IN_USE: the display is connected, but Ubuntu isn't using it. In Settings > Displays, turn on the"
        echo "Built-in display. If you can't, or no one is logged in, unplug any HDMI screen and turn the Pi fully off and on."
    elif [[ $light == no ]]; then
        echo "BACKLIGHT_OFF: the picture is on, but the backlight is off. Turn up the brightness in Ubuntu's"
        echo "top-right menu. If that doesn't work, turn the Pi fully off and on."
    elif [[ $touch == no ]]; then
        echo "NO_TOUCH: Ubuntu is sending a picture, but touch isn't working. Turn the Pi fully off and on. If that"
        echo "doesn't help, check the ribbon cable. If the display is also blank, send all of this output."
    else
        echo "ALL_ON: Ubuntu says the picture, backlight and touch are all on."
        echo "If the display is still blank, it may be a known problem in this kernel (see the README)."
        echo "Turn the Pi fully off and on up to three times, then send all of this output."
    fi
}

ACTION="${1:-}"
case "$ACTION" in
    check | enable | undo) ;;
    *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
[[ $EUID -eq 0 || -n "$ROOT" ]] || fail "Run this with sudo: sudo bash \"$0\" $ACTION"
[[ -f "$CONFIG" ]] || fail "$CONFIG wasn't found. Is this Ubuntu on a Raspberry Pi?"
"$ACTION"
