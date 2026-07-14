import re

from config import DIREWOLF_CONF_PATH, DIREWOLF_STAGED_PATH

# Fill-in digipeater line verified against Direwolf's own User Guide
# (doc/User-Guide.pdf, "Digipeater - Typical configuration" section) — this
# is their own documented example for a station that should only repeat
# WIDE1-1 (short-range fill-in), not the wider WIDE2-2 relay traffic a
# low-power HT-class station shouldn't be flooding onto a shared frequency.
# from-chan/to-chan are both 0 (GoBox is single-channel). No TRACE keyword
# exists in the real directive — earlier assumptions based on it were wrong.
_BEGIN = "# --- GoBox digipeater (managed by mesh-hub — regenerated on toggle, don't hand-edit) ---"
_END = "# --- end GoBox digipeater ---"
_DIGIPEAT_LINE = "DIGIPEAT 0 0 ^WIDE1-1$ ^WIDE1-1$"

_ANY_DIGIPEAT_RE = re.compile(r'^\s*DIGIPEAT\b', re.MULTILINE)
_BLOCK_RE = re.compile(re.escape(_BEGIN) + r'.*?' + re.escape(_END) + r'\n?', re.DOTALL)


def read_live_config():
    return DIREWOLF_CONF_PATH.read_text()


def live_digipeat_active():
    """Ground truth from the live file — reports honestly even if a
    DIGIPEAT line was hand-added outside our managed block."""
    return bool(_ANY_DIGIPEAT_RE.search(read_live_config()))


def managed_block_present(text):
    return _BEGIN in text


def strip_managed_block(text):
    return _BLOCK_RE.sub('', text)


def generate_config(digipeat_enabled):
    text = strip_managed_block(read_live_config())
    if digipeat_enabled:
        if not text.endswith('\n'):
            text += '\n'
        text += f"\n{_BEGIN}\n{_DIGIPEAT_LINE}\n{_END}\n"
    return text


def stage_config(digipeat_enabled):
    new_text = generate_config(digipeat_enabled)
    DIREWOLF_STAGED_PATH.parent.mkdir(parents=True, exist_ok=True)
    DIREWOLF_STAGED_PATH.write_text(new_text)
    apply_cmd = f"sudo cp {DIREWOLF_STAGED_PATH} {DIREWOLF_CONF_PATH} && sudo systemctl restart direwolf"
    return new_text, apply_cmd


def status():
    live_text = read_live_config()
    result = {
        "live_digipeat_active": live_digipeat_active(),
        "live_managed": managed_block_present(live_text),
        "staged_pending": False,
        "staged_digipeat_enabled": None,
        "staged_path": str(DIREWOLF_STAGED_PATH),
    }
    if DIREWOLF_STAGED_PATH.exists():
        staged_text = DIREWOLF_STAGED_PATH.read_text()
        if staged_text != live_text:
            result["staged_pending"] = True
            result["staged_digipeat_enabled"] = managed_block_present(staged_text)
    return result
