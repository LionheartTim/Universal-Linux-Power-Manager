# Universal Linux Power Manager (ULPM)

<p align="center">
  <img src="src/icons/ulpm-256.png" alt="Universal Linux Power Manager icon" width="160">
</p>

<p align="center"><strong>Set it once. Linux keeps it. ULPM stays closed.</strong></p>

**Version 1.0.0** · Linux desktop application · English interface  
Created by [LionheartTim](https://github.com/LionheartTim)

## Overview

**Universal Linux Power Manager (ULPM)** brings supported Linux power-saving settings into one easy-to-understand window. Instead of searching through terminal commands and unfamiliar hardware names, you can see the settings available for your computer and, in the **native edition**, choose **On** or **Off** for individual devices.

ULPM is designed around a **click-and-forget** approach: after you confirm a supported change, the native application writes the appropriate persistent Linux configuration. **ULPM does not need to start with Linux** and does not install its own recurring boot-time restoration service.

The software is hardware- and distribution-dependent. Unsupported or unsafe switches are hidden rather than presented as working options.

## Features

- Clear **On / Off** controls for supported devices and power-saving modes; **Off** disables power saving, **not** the device itself.
- A **Power Saver / Balanced / Performance** dropdown when the system offers those CPU power profiles.
- Detection of supported USB devices, mice, keyboards, game controllers, audio devices, Wi-Fi, Bluetooth adapters, storage, and other hardware.
- Supported desktop power settings for GNOME, KDE Plasma, and Xfce, where the relevant interfaces are available.
- Human-friendly device names, with technical details available separately.
- Hidden categories when no safe, configurable options are available; the **System Settings** section can explain missing profile support.
- Confirmation before changes requiring elevated privileges and an option to undo changes made in the current session.
- A local hardware report for troubleshooting. Review device identifiers before sharing it.

**Not all hardware categories are universally writable.** Features such as fan control, battery charge thresholds, primary-GPU power control, and some storage policies may be unavailable for safety or driver reasons.

## Native application vs. Flatpak preview

| | Native application | Flatpak v1.0.0 preview |
| --- | --- | --- |
| Graphical interface | Yes | Yes |
| Hardware information | Supported devices | Limited by sandbox access |
| On / Off power-saving changes | Where supported | **Disabled** |
| CPU profile changes | Where supported | **Disabled** |
| One-time migration of older settings | Where supported | **Disabled** |
| Persistent Linux configuration | Where supported | **Not available in the preview** |

**Important:** The current Flatpak is a **read-only interface preview**. Its power controls are intentionally disabled because the sandbox does not provide the secure host-side access required to change system configuration. Installing the Flatpak does **not** give you the full functionality of the native edition.

### Install a prebuilt Flatpak preview

If you have a successfully built `Universal-Linux-Power-Manager-v1.0.0.flatpak` file:

```bash
flatpak install --user ./Universal-Linux-Power-Manager-v1.0.0.flatpak
flatpak run io.github.LionheartTim.UniversalLinuxPowerManager
```

### Build the Flatpak preview from source

Use the Flatpak build package containing `build-flatpak.sh`, the manifest, and the `src/` directory. On a machine with Flatpak and access to Flathub:

```bash
./build-flatpak.sh
```

The script builds the bundle named:

```text
Universal-Linux-Power-Manager-v1.0.0.flatpak
```

The build uses the KDE runtime, PySide6 BaseApp, and Flatpak Builder. It may download runtime dependencies. The bundled app ID is `io.github.LionheartTim.UniversalLinuxPowerManager`.

### Run the native application from source

From a checkout that contains the `src/` directory, with Python 3 and a supported Linux desktop:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r src/requirements.txt
PYTHONPATH=src .venv/bin/python -m ulpm
```

Native changes to system-owned settings may require PolicyKit (`pkexec`) and the host's normal Linux services. A detected power-saving setting is not automatically guaranteed to be writable or persistent on every computer.

## How native persistence works

ULPM uses the existing configuration mechanisms offered by Linux instead of running continuously in the background:

| Setting | Native mechanism, when supported |
| --- | --- |
| USB devices, supported mice/keyboards/controllers, USB audio | Device-specific udev rules |
| HDA audio power saving | ALSA driver configuration under `/etc/modprobe.d/` |
| Wi-Fi power saving | NetworkManager configuration and saved connection profiles |
| CPU power profile | Power Profiles or TuneD through the system's supported interface |
| Screen and desktop idle settings | KDE, GNOME, or Xfce's own configuration |
| Selected PCI/NVMe runtime settings | Safely matched device rules where supported |

For example, ULPM respects an existing audio configuration such as `/etc/modprobe.d/audio-fix.conf` rather than overwriting it. Individual drivers or other power managers can override some settings; this should be treated as a compatibility issue, not as proof that all Linux hardware behaves identically.

Older ULPM test releases used a boot-time restoration service. The native v1.0.0 code provides an **explicit, one-time migration** for supported saved preferences instead. Review its confirmation and migration results before proceeding. Do not run two ULPM versions simultaneously to modify settings.

## Compatibility and testing

| Distribution / desktop | Current status |
| --- | --- |
| Bazzite / KDE Plasma | Native functionality tested by the project owner |
| Xubuntu / Xfce | Planned validation; not yet confirmed |
| openSUSE Leap 16.0 / KDE Plasma | Planned validation; not yet confirmed |
| Other Linux distributions | Not yet validated |

**Version 1.0.0 is still undergoing cross-distribution validation.** A successful build or automated test suite is not proof that all hardware and reboot behavior work on every Linux system.

For each target distribution: verify detected devices first, change one non-critical setting, close the application, reboot, and check whether the chosen configuration remains in effect. Test networking and audio carefully and avoid changing multiple unverified low-level settings at once.

### Run automated tests

```bash
PYTHONPATH=src python3 -m unittest discover -s src/tests -q
```

Automated tests do not replace checking behavior on real hardware.

## Safety and privacy

- Hardware scanning is read-only.
- Supported native changes require confirmation; system-owned changes may prompt for administrator authorization.
- ULPM does not upload hardware reports automatically.
- No ULPM autostart, background repair loop, or recurring boot-time reapplication is required for the native persistent configuration model.
- Drivers, desktop environments, power managers, and hardware capabilities vary. Only supported controls should be made actionable.

## AppStream metadata

The Flatpak's application metadata is located at:

```text
src/packaging/io.github.LionheartTim.UniversalLinuxPowerManager.metainfo.xml
```

The corresponding desktop entry and Flatpak manifest must keep the same application ID.

## Author

**Made by [LionheartTim](https://github.com/LionheartTim) · V1.0.0**

*Licensing note:* No project-wide source-code license was supplied with this package. Add a `LICENSE` file with your chosen terms before advertising the project as open-source or granting redistribution rights.
