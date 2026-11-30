"""Step-by-step call forwarding instructions for the carriers customers use most.

Codes and menu paths come from each carrier's own support pages (linked as `source`). Carriers
change these, so `REVIEWED` says when they were last checked and unknown carriers get generic
phone-settings steps plus an offer of a callback.
"""
import re
from urllib.parse import quote

REVIEWED = "November 2026"
MODES = ("unanswered", "all")

SETTINGS_ANDROID = [
    "Open the Phone app and tap the menu (three dots or sidebar).",
    "Tap Settings, then Calling accounts (or Calls), then pick your SIM.",
    "Tap Call forwarding.",
]
IPHONE_NOTE = ("On iPhone, Settings > Phone > Call Forwarding forwards every call. "
               "For forwarding only when you don't answer, use your carrier's code if it has one.")

CARRIERS = {
    "verizon": {
        "name": "Verizon",
        "source": "https://www.verizon.com/support/knowledge-base-181139/",
        "all": {"on": [("Forward every call", "*72{ten}")], "off": [("Turn forwarding off", "*73")],
                "notes": ["Listen for beeps. The call ends by itself when it is set.",
                          "If star codes are blocked, Verizon customer service can turn forwarding on or off."]},
        "unanswered": {"on": [("Forward when busy or unanswered", "*71{ten}")], "off": [("Turn forwarding off", "*73")],
                       "notes": ["Verizon forwards when your phone is busy or goes unanswered after about 3 to 6 rings.",
                                 "Listen for beeps. The call ends by itself when it is set."]},
    },
    "att": {
        "name": "AT&T",
        "source": "https://www.att.com/device-support/article/147564/",
        "all": {"on": [("Forward every call", "*21*{ten}#")], "off": [("Turn forwarding off", "#21#")],
                "notes": ["Wait at least three seconds for a confirmation tone before you end the call."]},
        "unanswered": {"on": [], "off": [],
                       "steps": SETTINGS_ANDROID + ["Choose When unanswered (you can also set When busy and When unreachable) and enter {shield}."],
                       "notes": ["These menu names are from AT&T's support page for Android. " + IPHONE_NOTE],
                       "source": "https://www.att.com/device-support/article/140337/"},
    },
    "tmobile": {
        "name": "T-Mobile",
        "source": "https://www.t-mobile.com/support/plans-features/self-service-short-codes",
        "all": {"on": [("Forward every call", "**21*1{ten}#")], "off": [("Turn forwarding off", "##21#")],
                "notes": ["To clear all forwarding settings at once, dial ##004#."]},
        "unanswered": {"on": [("Forward when you don't answer", "**61*1{ten}#"),
                              ("Forward when busy", "**67*1{ten}#"),
                              ("Forward when your phone is off or has no signal", "**62*1{ten}#")],
                       "off": [("Stop forwarding on no answer", "##61#"), ("Stop forwarding when busy", "##67#"),
                               ("Stop forwarding when unreachable", "##62#")],
                       "notes": ["Dial each code you want, one at a time, then press Call.",
                                 "To clear all forwarding settings at once, dial ##004#."]},
    },
    "other": {
        "name": "Another carrier",
        "source": None,
        "all": {"on": [], "off": [],
                "steps": ["On iPhone: open Settings, then Phone, then Call Forwarding, turn it on and enter {shield}.",
                          "On Android: open the Phone app and tap the menu (three dots or sidebar).",
                          "Tap Settings, then Calling accounts (or Calls), then pick your SIM.",
                          "Tap Call forwarding, choose Always forward and enter {shield}."],
                "notes": ["Menu names vary by phone and carrier. If you can't find it, request a callback and we'll walk you through it."]},
        "unanswered": {"on": [], "off": [], "steps": SETTINGS_ANDROID + ["Choose When unanswered (and optionally When busy or When unreachable) and enter {shield}."],
                       "notes": [IPHONE_NOTE, "Menu names vary by phone and carrier. If you can't find it, request a callback and we'll walk you through it."]},
    },
}

MODE_SUMMARY = {
    "unanswered": "Your phone rings first. If you don't answer, or you're on another call, the call goes to your assistant. "
                  "This is the safest choice because your assistant can ring you back without any loop.",
    "all": "Your phone stops ringing for new calls and every call goes to your assistant first. Because your assistant connects good "
           "callers back to your own number, some carriers may loop or block that. Test it right away, and turn it off with the code "
           "below if your phone never rings.",
}


def ten_digits(number: str) -> str:
    digits = re.sub(r"\D", "", number or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise ValueError("Shield number must be a 10-digit US number")
    return digits


def pretty(digits: str) -> str:
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"


def _code(label: str, template: str, ten: str) -> dict:
    code = template.format(ten=ten)
    return {"label": label, "code": code, "dial_uri": "tel:" + quote(code, safe="")}


def instructions(carrier: str, mode: str, shield_number: str) -> dict:
    if carrier not in CARRIERS:
        raise KeyError(carrier)
    if mode not in MODES:
        raise KeyError(mode)
    ten = ten_digits(shield_number)
    entry = CARRIERS[carrier]
    plan = entry[mode]
    steps = [step.format(shield=pretty(ten)) for step in plan.get("steps", [])]
    if plan["on"]:
        steps = ["Open the keypad on the phone you want to protect (the one that rings for your real number).",
                 "Dial each code below, pressing Call after each one.",
                 "Wait for the confirmation tone or message."]
    return {
        "carrier": carrier, "carrier_name": entry["name"], "mode": mode,
        "summary": MODE_SUMMARY[mode], "shield_number": pretty(ten),
        "codes": [_code(label, template, ten) for label, template in plan["on"]],
        "turn_off": [_code(label, template, "") for label, template in plan["off"]],
        "steps": steps, "notes": plan.get("notes", []),
        "source": plan.get("source") or entry["source"], "reviewed": REVIEWED,
    }
