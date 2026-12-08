def paipu_url(uuid, account_id=None):
    base = f"https://game.mahjongsoul.com/?paipu={uuid}"
    return f"{base}_a{account_id}" if account_id else base
def parse_paipu(text):
    """Extract a uuid from a paipu URL or a bare uuid string."""
    text = text.strip()
    if "paipu=" in text:
        text = text.split("paipu=", 1)[1].split("&")[0]
    if "_a" in text:
        text = text.split("_a", 1)[0]
    return text or None

import re
UUID_RE = re.compile(r"\b\d{6}-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}(?![0-9a-fA-F-])")
def extract_uuids(text):
    """Find every Majsoul game uuid in arbitrary pasted text (URLs, bare uuids, mixed notes). Order-preserving, deduped."""
    seen, out = set(), []
    for m in UUID_RE.finditer(text):
        u = m.group(0).lower()
        if u not in seen:
            seen.add(u); out.append(u)
    return out
