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
