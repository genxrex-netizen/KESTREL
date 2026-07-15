import os
import re
import subprocess

SMS_DEVICE = "/dev/gobox-sms"
MESH_DEVICE = "/dev/ttyACM0"  # RAK4631, owned by the mesh-client Electron app (see blueprints/private.py)

# Phase 10 Connectivity Doctrine (GoBox-Redesign-Master.md): DARK / SMS-ONLY / BATTLE-SHORT.
# gammu-smsd went live 2026-07-15 -- real ground truth now: device node + gammu-smsd service state +
# whether a PDP interface (ppp0) exists. Deliberately does NOT shell out to `gammu`/`gammu-smsd-monitor`
# for carrier/RSSI -- found live 2026-07-15 that running any concurrent AT command against
# /dev/gobox-sms while gammu-smsd owns the port causes "Error getting security status: No response in
# specified timeout", which after 3 such errors tears down and can wedge the daemon (needed a manual
# restart to recover). A per-request status check must not risk destabilizing the one thing it's
# reporting on -- carrier/RSSI stay None until there's a safe way to read them (e.g. gammu-smsd's own
# `-status` output file, not a second process opening the port). last_sms_rx/tx come from the
# sms_message table (sms.py), which is a safe local SQLite read, not a modem query.
def _sms_status():
    if not os.path.exists(SMS_DEVICE):
        return {
            "state": "DARK",
            "reason": "no SMS modem device present (gammu-smsd/udev rule not applied yet)",
            "carrier": None,
            "rssi": None,
            "last_sms_rx": None,
            "last_sms_tx": None,
        }
    if not _svc_active("gammu-smsd"):
        return {
            "state": "DARK",
            "reason": "modem device present but gammu-smsd is not running",
            "carrier": None,
            "rssi": None,
            "last_sms_rx": None,
            "last_sms_tx": None,
        }
    last_rx, last_tx = _last_sms_times()
    if os.path.exists("/sys/class/net/ppp0"):
        return {
            "state": "STATE MISMATCH",
            "reason": "ppp0 exists while gammu-smsd is in normal SMS-only operation -- PDP should not "
                      "be active outside a deliberate Battle Short window",
            "carrier": None,
            "rssi": None,
            "last_sms_rx": last_rx,
            "last_sms_tx": last_tx,
        }
    return {
        "state": "SMS-ONLY",
        "reason": "gammu-smsd registered, no PDP interface active",
        "carrier": None,
        "rssi": None,
        "last_sms_rx": last_rx,
        "last_sms_tx": last_tx,
    }


def _last_sms_times():
    try:
        import sms
        rows = sms.list_messages()
    except Exception:
        return None, None
    last_rx = next((r["ts"] for r in rows if r["direction"] == "in"), None)
    last_tx = next((r["ts"] for r in rows if r["direction"] == "out"), None)
    return last_rx, last_tx


def _svc_active(name):
    r = subprocess.run(["systemctl", "is-active", name], capture_output=True, text=True)
    return r.stdout.strip() == "active"


# APRS ground truth: direwolf is the actual RF modem/TNC -- if it's not running, nothing transmits or
# receives regardless of what the app-level packet log looks like. Last-heard comes from aprs_store
# (Phase 8) rather than direwolf itself, since direwolf doesn't expose an easy "last packet" query.
def _aprs_status():
    up = _svc_active("direwolf")
    last_heard = None
    try:
        import aprs_store as aprs
        rows = aprs.list_recent(limit=1)
        if rows:
            last_heard = rows[0].get("received_at")
    except Exception:
        pass
    return {
        "up": up,
        "detail": "direwolf active" if up else "direwolf not running",
        "last_heard": last_heard,
    }


# Mesh ground truth is limited: GoBox itself doesn't own the RAK4631 serial port anymore (mesh-client,
# a separate Electron app, does -- see blueprints/private.py's mesh_iface note from Phase 8). All this
# host can honestly report is (a) the radio is physically present, and (b) whether mesh-client's own
# process looks alive. It can't see mesh-client's actual link/node state -- reporting more than that
# would violate the "status API reads ground truth, never asserts it" rule from the doctrine.
def _mesh_status():
    device_present = os.path.exists(MESH_DEVICE)
    client_running = False
    try:
        r = subprocess.run(["pgrep", "-f", "mesh-client"], capture_output=True, text=True)
        client_running = r.returncode == 0
    except Exception:
        pass
    if not device_present:
        detail = "RAK4631 not connected"
    elif not client_running:
        detail = "radio present, mesh-client not running"
    else:
        detail = "radio present, mesh-client running"
    return {
        "up": device_present and client_running,
        "detail": detail,
    }


# WAN ground truth: which interface currently owns the default route. Lower metric wins; this mirrors
# the same precedence GoBox itself uses (see project_gobox_rebuild / project_gobox_cellular_backup
# memories -- eth0 100 -> wlan0 600 -> ppp0 900).
_WAN_LABELS = {"eth0": "wired LAN", "wlan0": "MikroTik WiFi", "ppp0": "cellular (IK42UC)"}


def _wan_status():
    try:
        r = subprocess.run(["ip", "route", "show", "default"], capture_output=True, text=True, timeout=5)
    except Exception as e:
        return {"iface": None, "up": False, "detail": f"route check failed: {e}"}
    routes = []
    for line in r.stdout.splitlines():
        m = re.search(r"dev (\S+).*metric (\d+)", line)
        if m:
            routes.append((int(m.group(2)), m.group(1)))
    if not routes:
        return {"iface": None, "up": False, "detail": "no default route"}
    routes.sort()
    metric, iface = routes[0]
    label = _WAN_LABELS.get(iface, iface)
    return {"iface": iface, "up": True, "detail": f"{label} (metric {metric})"}


def get_connectivity_status():
    status = _sms_status()
    status["aprs"] = _aprs_status()
    status["mesh"] = _mesh_status()
    status["wan"] = _wan_status()
    return status
