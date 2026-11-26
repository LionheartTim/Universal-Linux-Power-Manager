# v1.0.0 — Pre-Flatpak release preparation

- Added a permanent, centered bottom credit: **Made by LionheartTim · V1.0.0**.
- **LionheartTim** opens https://github.com/LionheartTim on click.
- Aligned application, inventory and exported report version metadata to 1.0.0.
- No power-saving backends, persistence logic or permission flows were modified.
- Flatpak packaging will follow after verifying the footer.

# v0.17.1-test — Wi-Fi visibility regression fix

- Find **saved Wi-Fi NetworkManager connection profiles**, even when the adapter is disconnected and Ethernet is currently used.
- Display clear names of saved Wi-Fi connections with On/Off choices, without requiring `iw` or an active connection UUID.
- Read the profile's own permanent power-saving preference; when it uses NetworkManager defaults, show neither On nor Off as selected.
- Apply a confirmed choice to the saved NetworkManager profile, not the current live Wi-Fi interface. **This becomes active the next time the Wi-Fi connection is activated.**
- When an adapter exists without saved Wi-Fi profiles, offer the global native NetworkManager default through `/etc/NetworkManager/conf.d/99-ulpm-native-wifi.conf`.
- Respect profile-specific overrides of that default; show `default`/`ignore` as unselected, never falsely Off.
- Do not disconnect, reconnect or restart networking as part of Wi-Fi preference changes. The global default is read after NetworkManager loads its config (e.g. next boot).
- Normalize previous NetworkManager power-saving values before using them for a rollback.
- Retain the v0.17 native Linux persistence architecture and separate read-only detection from privileged writes.

# ULPM v0.17.1-test — Native “Click & Forget” power configuration

- Removed the old boot reapply implementation from the distributed application.
- Added device-specific native udev rules for supported USB/PCI runtime PM.
- Added both HDA driver options (`power_save` and `power_save_controller`) and
  safeguards to respect an existing `/etc/modprobe.d/audio-fix.conf`.
- Added direct persistence via NetworkManager connection profiles for Wi-Fi.
- Preserved native desktop preferences and CPU-profile service integration.
- Added explicit one-time migration from older ULPM startup services/timers,
  including a private archive of old settings and error recovery.
- Added a public, identity-free status view for the unprivileged Qt interface.
- Disabled unverifiable SATA controls rather than offering non-persistent edits.
- Renamed the user action to “Undo my changes” for clarity; no boot-time restore.
- Updated the automated test suite for native configuration and migration.

**Test status:** 123 automated tests passed (mock-based); real distribution
and reboot tests are still needed.
