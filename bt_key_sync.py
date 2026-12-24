#!/usr/bin/env python3
"""Copy Bluetooth pairing keys from Windows into Linux on a dual-boot PC.

Run in LINUX, after pairing the device in Linux first and in Windows last:

    sudo python3 bt_key_sync.py --dry-run    # show what would change
    sudo python3 bt_key_sync.py              # do it

Windows is only ever read. Each changed Linux file is backed up first.
Handles classic Bluetooth (headphones, earbuds, speakers), not Bluetooth LE
devices such as some mice and keyboards. Keys are never printed.
"""
import argparse
import json
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HIVE = "Windows/System32/config/SYSTEM"
MAC = re.compile(r"^[0-9a-f]{12}$")


class Hive:
    """Minimal read-only parser for a Windows registry hive file."""

    def __init__(self, path):
        self.d = Path(path).read_bytes()
        if self.d[:4] != b"regf":
            raise ValueError("not a registry hive")
        seq1, seq2 = struct.unpack_from("<II", self.d, 4)
        self.dirty = seq1 != seq2
        self.root = self.u32(0x24)

    def u16(self, o):
        return struct.unpack_from("<H", self.d, o)[0]

    def u32(self, o):
        return struct.unpack_from("<I", self.d, o)[0]

    @staticmethod
    def at(cell):
        return 4096 + cell + 4  # skip the file header and the cell size

    def name(self, start, length, ascii_):
        return self.d[start:start + length].decode("latin-1" if ascii_ else "utf-16-le")

    def _list(self, cell):
        o = self.at(cell)
        sig, n = self.d[o:o + 2], self.u16(o + 2)
        if sig in (b"lf", b"lh"):
            return [self.u32(o + 4 + 8 * i) for i in range(n)]
        if sig == b"li":
            return [self.u32(o + 4 + 4 * i) for i in range(n)]
        if sig == b"ri":
            return [k for i in range(n) for k in self._list(self.u32(o + 4 + 4 * i))]
        raise ValueError("unexpected registry list type")

    def subkeys(self, key):
        o = self.at(key)
        if not self.u32(o + 0x14):
            return {}
        out = {}
        for k in self._list(self.u32(o + 0x1C)):
            p = self.at(k)
            out[self.name(p + 0x4C, self.u16(p + 0x48), self.u16(p + 2) & 0x20).lower()] = k
        return out

    def values(self, key):
        o = self.at(key)
        n = self.u32(o + 0x24)
        out = {}
        if not n:
            return out
        table = self.at(self.u32(o + 0x28))
        for i in range(n):
            v = self.at(self.u32(table + 4 * i))
            name = self.name(v + 0x14, self.u16(v + 2), self.u16(v + 0x10) & 1).lower()
            size = self.u32(v + 4)
            if size & 0x80000000:
                data = self.d[v + 8:v + 8 + (size & 0x7FFFFFFF)]
            else:
                start = self.at(self.u32(v + 8))
                data = self.d[start:start + size]
            out[name] = data
        return out

    def open(self, path):
        key = self.root
        for part in path.lower().split("\\"):
            key = self.subkeys(key).get(part)
            if key is None:
                return None
        return key


def windows_keys(hive):
    """{(adapter, device): 16-byte link key} from the active control set."""
    select = hive.open("Select")
    current = struct.unpack("<I", hive.values(select)["current"])[0] if select else 1
    keys = hive.open(f"ControlSet{current:03d}\\Services\\BTHPORT\\Parameters\\Keys")
    if keys is None:
        return {}
    return {
        (adapter, dev): data
        for adapter, k in hive.subkeys(keys).items() if MAC.match(adapter)
        for dev, data in hive.values(k).items() if MAC.match(dev) and len(data) == 16
    }


def replace_link_key(text, key_hex):
    """Set Key= inside [LinkKey]; None if that section or line is missing."""
    lines, section, found = text.splitlines(), None, False
    for i, line in enumerate(lines):
        if line.startswith("["):
            section = line.strip()
        elif section == "[LinkKey]" and line.startswith("Key="):
            lines[i], found = "Key=" + key_hex, True
    return "\n".join(lines) + "\n" if found else None


def plan(keys, bluez):
    """Return ([(info file, new text)], [status messages])."""
    changes, notes = [], []
    for (adapter, dev), key in sorted(keys.items()):
        a, d = (":".join(re.findall("..", m)).upper() for m in (adapter, dev))
        info = bluez / a / d / "info"
        if not info.exists():
            notes.append(f"{d}: skipped, not paired in Linux on adapter {a}")
            continue
        old = info.read_text(encoding="utf-8")
        m = re.search(r"^Name=(.*)$", old, re.M)
        label = f"{m.group(1) if m else 'Unknown'} ({d})"
        new = replace_link_key(old, key.hex().upper())
        if new is None:
            notes.append(f"{label}: skipped, Linux has no [LinkKey] for it")
        elif new.lower() == (old.rstrip("\n") + "\n").lower():
            notes.append(f"{label}: already in sync")
        else:
            notes.append(f"{label}: key differs, needs update")
            changes.append((info, new))
    return changes, notes


def load_hive():
    """Find Windows, mounting NTFS partitions read-only when needed."""
    out = subprocess.run(["lsblk", "-J", "-p", "-o", "NAME,FSTYPE,MOUNTPOINT"],
                         check=True, capture_output=True, text=True).stdout
    parts, stack = [], json.loads(out)["blockdevices"]
    while stack:
        dev = stack.pop()
        stack += dev.get("children", [])
        parts.append(dev)
    for p in parts:
        if p["fstype"] != "ntfs":
            continue
        if p["mountpoint"]:
            if (Path(p["mountpoint"]) / HIVE).exists():
                return Hive(Path(p["mountpoint"]) / HIVE)
            continue
        tmp = tempfile.mkdtemp(prefix="btsync-")
        mounted = False
        try:
            for fs in ("ntfs3", "ntfs-3g"):
                if subprocess.run(["mount", "-t", fs, "-o", "ro", p["name"], tmp],
                                  capture_output=True).returncode == 0:
                    mounted = True
                    break
            if mounted and (Path(tmp) / HIVE).exists():
                return Hive(Path(tmp) / HIVE)
        finally:
            if mounted:
                subprocess.run(["umount", tmp], check=True)
            Path(tmp).rmdir()
    if any((p["fstype"] or "").lower() == "bitlocker" for p in parts):
        sys.exit("The Windows drive is BitLocker-encrypted. Open it in the file "
                 "manager with your recovery key, then run this again.")
    sys.exit("No Windows installation found. Open the Windows drive in the file "
             "manager, then run this again (or pass --hive /path/to/SYSTEM).")


def main():
    ap = argparse.ArgumentParser(description="Sync Bluetooth keys from Windows to Linux")
    ap.add_argument("--dry-run", action="store_true", help="only show what would change")
    ap.add_argument("--hive", help="path to Windows/System32/config/SYSTEM")
    args = ap.parse_args()
    if not sys.platform.startswith("linux"):
        sys.exit("Run this in Linux, not Windows.")
    import os
    if os.geteuid() != 0:
        sys.exit("Run it with sudo.")

    hive = Hive(args.hive) if args.hive else load_hive()
    if hive.dirty:
        sys.exit("Windows did not shut down fully, so its keys may be out of date. "
                 "Boot Windows, choose Shut down (not Sleep/Hibernate), then retry.")
    changes, notes = plan(windows_keys(hive), Path("/var/lib/bluetooth"))
    print("\n".join(notes) or "Windows has no classic Bluetooth pairings.")
    if not changes or args.dry_run:
        return
    # bluetoothd can rewrite these files on exit, so stop it before editing.
    subprocess.run(["systemctl", "stop", "bluetooth"], check=True)
    try:
        for info, new in changes:
            backup = info.with_name(f"info.bak-{int(time.time())}")
            shutil.copy2(info, backup)
            info.write_text(new, encoding="utf-8")
            print(f"Updated {info}\n  backup: {backup}")
    finally:
        subprocess.run(["systemctl", "start", "bluetooth"], check=True)
    print("Done. Connect the device normally; do not remove or re-pair it.")


if __name__ == "__main__":
    main()
