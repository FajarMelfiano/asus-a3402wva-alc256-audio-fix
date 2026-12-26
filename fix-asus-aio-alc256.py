#!/usr/bin/env python3
"""Fix silent internal speakers on ASUS AiO A3402WVA (Realtek ALC256).

Root cause (verified 2026-12-26 on the target machine, Omarchy/Arch,
kernel 7.3.6-17-omarchy): the codec is detected, PipeWire routes audio to
the speaker pin, mixer unmuted -- but the external speaker amplifier is
enabled by codec GPIO2, active-low, and nothing drives it. The existing
kernel model `alc256-asus-aio` drives GPIO2 *high* (correct for the
ASUS ZN270IE, wrong here), which keeps this amp muted.

Acoustic proof (880 Hz tone played to speaker, recorded with the
internal microphone, magnitude at 880 Hz):
    baseline   13.5   (silent)
    GPIO2 high 10.2   (silent)
    GPIO2 low  27126  (loud, RMS 24375)
    GPIO1 high 58.1
    GPIO0 high 30.8

This script drives GPIO2 low (mask=4, dir=4, data=0) via HDA verbs and
can install a systemd service + sleep hook so it survives boot/resume.

Contract (Rattle discipline):
  requires: Linux, /dev/snd/hwC*D* for a Realtek ALC256 codec,
            root for apply/install/uninstall.
  ensures:  GPIO2 readback enable=1 dir=1 data=0 after apply;
            refuses to touch codecs that are not ALC256 SSID 1043:21a4
            unless --force is given.
  invariant: no other codec register is modified.
"""
import argparse
import fcntl
import glob
import os
import shutil
import struct
import subprocess
import sys
import time

HDA_IOCTL_VERB_WRITE = 0xC0084811  # _IOWR('H', 0x11, struct hda_verb_ioctl)
AFG_NID = 0x01
SET_GPIO_DATA = 0x715
SET_GPIO_MASK = 0x716
SET_GPIO_DIRECTION = 0x717
GET_GPIO_DATA = 0xF15
GET_GPIO_MASK = 0xF16
GET_GPIO_DIRECTION = 0xF17
GPIO2 = 0x04
EXPECTED_VENDOR = "0x10ec0256"
EXPECTED_SSID = "0x104321a4"

SERVICE = """[Unit]
Description=Enable ASUS AiO ALC256 speaker amp (GPIO2 low)
After=sound.target dev-snd-hwC0D0.device
Wants=dev-snd-hwC0D0.device

[Service]
Type=oneshot
ExecStart=/usr/local/bin/fix-asus-aio-alc256.py apply
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
"""

SLEEP_HOOK = """#!/bin/sh
# Re-apply ASUS AiO ALC256 speaker amp fix after resume.
case "$1" in
  post) /usr/local/bin/fix-asus-aio-alc256.py apply ;;
esac
"""


def find_codecs():
    """Yield (hwdev, vendor, ssid) for every HDA codec on the system."""
    for path in sorted(glob.glob("/proc/asound/card*/codec#*")):
        vendor = ssid = None
        try:
            with open(path) as fh:
                for line in fh:
                    if line.startswith("Vendor Id:"):
                        vendor = line.split()[-1].lower()
                    elif line.startswith("Subsystem Id:"):
                        ssid = line.split()[-1].lower()
                    if vendor and ssid:
                        break
        except OSError:
            continue
        card = path.split("/")[3].replace("card", "")
        codec = path.split("#")[-1]
        yield f"/dev/snd/hwC{card}D{codec}", vendor, ssid


def pick_codec(force, wait_seconds=0):
    # At boot the service can start before snd_hda_intel probes the codec
    # (verified 2026-12-26: /dev/snd/hwC0D0 missing, service failed, speaker
    # silent after reboot). Wait for the codec to appear instead of failing.
    deadline = time.time() + wait_seconds
    while True:
        codecs = list(find_codecs())
        if codecs or time.time() >= deadline:
            break
        time.sleep(0.5)
    for hwdev, vendor, ssid in codecs:
        if vendor == EXPECTED_VENDOR and ssid == EXPECTED_SSID:
            return hwdev
    if force:
        for hwdev, vendor, ssid in codecs:
            if vendor == EXPECTED_VENDOR:
                print(f"warning: --force, using {hwdev} ssid={ssid}",
                      file=sys.stderr)
                return hwdev
    seen = ", ".join(f"{h} vendor={v} ssid={s}" for h, v, s in codecs)
    sys.exit(f"No ALC256 SSID 1043:21a4 codec found. Seen: {seen or 'none'}. "
             "Use --force only if you know your amp is GPIO2 active-low.")


def verb(fd, nid, verb_id, param):
    """Send one HDA verb; encoding is (nid<<24)|(verb<<8)|param."""
    packed = (nid << 24) | (verb_id << 8) | param
    buf = struct.pack("II", packed, 0)
    out = fcntl.ioctl(fd, HDA_IOCTL_VERB_WRITE, buf, True)
    return struct.unpack("II", out)[1]


def apply_fix(hwdev):
    fd = os.open(hwdev, os.O_RDWR)
    try:
        verb(fd, AFG_NID, SET_GPIO_MASK, GPIO2)
        verb(fd, AFG_NID, SET_GPIO_DIRECTION, GPIO2)
        verb(fd, AFG_NID, SET_GPIO_DATA, 0)  # GPIO2 low = amp on
        mask = verb(fd, AFG_NID, GET_GPIO_MASK, 0)
        direction = verb(fd, AFG_NID, GET_GPIO_DIRECTION, 0)
        data = verb(fd, AFG_NID, GET_GPIO_DATA, 0)
    finally:
        os.close(fd)
    ok = (mask & GPIO2) and (direction & GPIO2) and not (data & GPIO2)
    print(f"{hwdev}: GPIO mask=0x{mask:x} dir=0x{direction:x} "
          f"data=0x{data:x} -> GPIO2 low {'OK' if ok else 'FAILED'}")
    return 0 if ok else 1


def require_root():
    if os.geteuid() != 0:
        sys.exit("Run with sudo.")


def install():
    require_root()
    shutil.copy(os.path.abspath(__file__),
                "/usr/local/bin/fix-asus-aio-alc256.py")
    os.chmod("/usr/local/bin/fix-asus-aio-alc256.py", 0o755)
    with open("/etc/systemd/system/fix-asus-aio-alc256.service", "w") as fh:
        fh.write(SERVICE)
    hook = "/usr/lib/systemd/system-sleep/fix-asus-aio-alc256"
    os.makedirs(os.path.dirname(hook), exist_ok=True)
    with open(hook, "w") as fh:
        fh.write(SLEEP_HOOK)
    os.chmod(hook, 0o755)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "enable", "--now",
                    "fix-asus-aio-alc256.service"], check=True)
    print("Installed and applied. Survives boot and resume.")


def uninstall():
    require_root()
    subprocess.run(["systemctl", "disable", "--now",
                    "fix-asus-aio-alc256.service"], check=False)
    for path in ("/etc/systemd/system/fix-asus-aio-alc256.service",
                 "/usr/lib/systemd/system-sleep/fix-asus-aio-alc256",
                 "/usr/local/bin/fix-asus-aio-alc256.py"):
        try:
            os.remove(path)
            print(f"removed {path}")
        except FileNotFoundError:
            pass
    subprocess.run(["systemctl", "daemon-reload"], check=False)
    print("Uninstalled. GPIO2 state lasts until reboot/resume.")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "apply", "install",
                                            "uninstall"])
    parser.add_argument("--force", action="store_true",
                        help="apply to any ALC256, not only SSID 1043:21a4")
    args = parser.parse_args()

    if args.command == "check":
        for hwdev, vendor, ssid in find_codecs():
            mark = " <-- target" if (vendor, ssid) == (
                EXPECTED_VENDOR, EXPECTED_SSID) else ""
            print(f"{hwdev} vendor={vendor} ssid={ssid}{mark}")
        return 0
    if args.command == "apply":
        require_root()
        return apply_fix(pick_codec(args.force, wait_seconds=60))
    if args.command == "install":
        pick_codec(args.force)  # refuse to install on the wrong machine
        install()
        return 0
    if args.command == "uninstall":
        uninstall()
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
