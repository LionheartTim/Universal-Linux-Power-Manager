"""Simple English explanations for power-saving switches; no GUI dependency."""
from __future__ import annotations

CATEGORY_SUMMARIES = {
    "Audio": "Save power when no sound is playing.",
    "Controllers": "Save power when your controller is not being used.",
    "Mice": "Save power when you are not moving your mouse.",
    "Keyboards": "Save power when you are not typing.",
    "USB": "Save power when USB devices are not being used.",
    "Wi-Fi": "Reduce Wi-Fi power use while staying connected.",
    "Bluetooth": "Save power when the Bluetooth adapter is idle.",
    "Displays": "Screen dimming and automatic screen power saving in this desktop session.",
    "CPU": "Choose your computer's power profile.",
    "System Settings": "Computer power profiles and automatic sleep settings.",
    "GPU": "Allow a secondary graphics card to rest when unused. Primary GPUs are protected.",
    "Storage": "Let supported drive connections use less power while idle.",
    "System": "Automatic suspend after inactivity; separate from manual Sleep.",
    "Other Input": "Save power when input devices are idle.",
    "Other Devices": "Save power when supported hardware is idle.",
}


def explanation(kind: str, group: str, shared: bool = False) -> str:
    """Describe the effect of ON and OFF, without exposing kernel jargon."""
    if kind == "profile":
        text = ("ON: Choose Power Saver, which favors reduced energy use. "
                "OFF: Choose Balanced, NOT maximum performance. This may also affect graphics.")
    elif kind == "sata":
        text = ("ON: Let the SATA drive connection enter a lower power state. "
                "OFF: Prioritize responsiveness. Some drives may need extra time to wake.")
    elif kind == "session":
        text = ("ON: Allow the desktop's selected energy-saving action after inactivity. "
                "OFF: Turn off that automatic action. Your saved desktop settings are used after login.")
    elif kind == "audio":
        text = ("ON: Sound hardware can rest when no audio is playing. "
                "OFF: Sound hardware stays ready. "
                "ON may cause a small click or delay when sound starts.")
    elif kind in ("wifi", "wifi_profile", "wifi_global"):
        text = ("ON: Wi-Fi uses less energy between network activity. "
                "OFF: Wi-Fi stays in its normal active mode. "
                "ON may make your connection respond a little slower.")
    elif group == "Controllers":
        text = ("ON: The controller connection can sleep when unused. "
                "OFF: Keep it ready, which may help prevent slow responses or disconnects.")
    elif group == "Mice":
        text = ("ON: The mouse connection can sleep when unused. "
                "OFF: Keep it ready, which may prevent delays when you move it again.")
    elif group == "Keyboards":
        text = ("ON: The keyboard connection can sleep when unused. "
                "OFF: Keep it ready, which may prevent a delay on the first keypress.")
    elif group == "Audio":
        text = ("ON: This audio device can sleep when you are not using it. "
                "OFF: Keep it ready to reduce delays or clicks when sound starts.")
    elif group == "Storage":
        text = ("ON: A supported drive can save power when it is idle. "
                "OFF: Keep it available without automatic runtime sleep. Driver support varies.")
    elif group == "GPU":
        text = ("ON: Allow a non-primary graphics card to sleep when unused. "
                "OFF: Keep it ready; this uses more electricity. Active monitors are protected.")
    elif group == "Bluetooth":
        text = ("ON: The Bluetooth adapter can sleep when idle. "
                "OFF: Keep the adapter awake. This does not turn off paired devices.")
    else:
        text = ("ON: This device can enter a low-power state when idle. "
                "OFF: Keep it ready instead of letting it sleep automatically.")
    if shared:
        text += " Shared setting: it can affect other functions of this device too."
    return text


def change_effect(kind: str, group: str, turn_on: bool) -> str:
    """One short, relevant explanation for the confirmation dialog."""
    if kind == "profile":
        return ("Use the system Power Saver profile. Performance may be lower." if turn_on
                else "Use the Balanced profile (not maximum performance).")
    if kind == "session" and group == "System":
        return ("The computer may automatically suspend after inactivity. Save your work." if turn_on
                else "Stop this desktop's automatic suspend behavior.")
    if kind == "session" and group == "Displays":
        return ("The desktop may dim or turn off the screen when idle." if turn_on
                else "The desktop will not use this idle screen-saving setting.")
    if kind == "sata":
        return ("Allow SATA link power saving; a drive may wake more slowly." if turn_on
                else "Prioritize drive responsiveness; electricity use may increase.")
    if kind == "audio":
        return ("Unused sound hardware may sleep. Sound could briefly click or start late." if turn_on
                else "Sound hardware will stay ready. This may use more power.")
    if kind in ("wifi", "wifi_profile", "wifi_global"):
        return ("Wi-Fi may use less power, but the connection could respond more slowly." if turn_on
                else "Wi-Fi will stop using this power-saving mode. This may use more power.")
    if group == "Mice":
        return ("Your mouse may sleep when idle and wake when moved." if turn_on
                else "Your mouse connection will stay awake, which may prevent wake-up delays.")
    if group == "Keyboards":
        return ("Your keyboard may sleep when idle and wake when you type." if turn_on
                else "Your keyboard connection will stay awake, which may prevent first-key delays.")
    if group == "Controllers":
        return ("Your controller may sleep when unused." if turn_on
                else "Your controller connection will stay awake, which may prevent delays.")
    if group == "Audio":
        return ("This audio device may sleep when unused; playback could start a little later." if turn_on
                else "This audio device connection will stay ready for playback.")
    return ("The device may save power when it is idle." if turn_on
            else "The device will not enter this automatic low-power mode. It may use more power.")
