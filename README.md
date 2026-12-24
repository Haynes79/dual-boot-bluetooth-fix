# Dual-boot Bluetooth fix

Use the same Bluetooth earbuds, headphones or speaker in both Windows and Linux
without pairing again every time you switch.

**Why it breaks:** each system makes its own secret pairing key, but your device
only remembers the newest one. This script copies the Windows key into Linux so
both match.

## Steps

**1. In Linux:** pair your device. Skip this if it is already in the Bluetooth list.

**2. In Windows:** remove the device, pair it again, then choose **Shut down**
(not Sleep or Hibernate).

**3. In Linux:** do not pair again. Download this repo, open a terminal in its
folder and run:

```bash
sudo python3 bt_key_sync.py
```

**4.** Connect the device normally. Done.

> From now on, don't remove or re-pair the device in either system.
> If you do, repeat steps 2 to 4.

To see what would change first, without changing anything:

```bash
sudo python3 bt_key_sync.py --dry-run
```

## If something goes wrong

| Message | What to do |
| --- | --- |
| `not paired in Linux` | Pair it in Linux once, then start again from step 2. |
| `Windows did not shut down fully` | Start Windows, choose **Shut down**, then try again. If it keeps happening, turn off Fast Startup in Windows. |
| `BitLocker-encrypted` | Open the Windows drive in the Linux file manager with your recovery key, then try again. |
| `No Windows installation found` | Open the Windows drive in the Linux file manager, then try again. |

## Good to know

- Needs Python 3 and a Linux system that uses BlueZ and systemd, such as Ubuntu.
  There is nothing else to install.
- Windows files are only read, never changed.
- Each Linux file is backed up beside the original before it is changed.
- Your keys are never shown or sent anywhere.
- Bluetooth LE devices, such as some mice and keyboards, are not supported.
- **Status:** key reading is tested on a dummy Windows registry file. The full
  process has not been confirmed on a real Linux system yet.

## License

[MIT](LICENSE)
