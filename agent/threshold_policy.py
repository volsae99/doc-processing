from agent.confidence import AUTO_APPROVE_THRESHOLD

TRUSTED_CLIENTS = {"vanguard", "blackrock", "state_street", "jpmorgan"}


def get_threshold(metadata: dict, transformed: dict) -> float:
    """
    Return a dynamic confidence threshold tuned to the specific record.

    Higher threshold = stricter gate = more quarantines.
    Lower threshold  = lenient gate = more auto-approvals.
    """
    base = AUTO_APPROVE_THRESHOLD

    # Large NAV → higher stakes
    try:
        nav = float(str(transformed.get("nav") or 0).replace(",", ""))
        if nav > 10_000:
            base = max(base, 0.92)
    except (ValueError, TypeError):
        pass

    # Unknown client → no historical context, be strict
    if not metadata.get("client_id"):
        base = max(base, 0.88)

    # Known reliable clients → can relax slightly
    client = (metadata.get("client_id") or "").lower()
    if client in TRUSTED_CLIENTS:
        base = min(base, 0.78)

    # Fixed Income funds → ISIN more important
    asset = (transformed.get("asset_class") or "").lower()
    if asset == "fixed income" and not transformed.get("isin"):
        base = max(base, 0.87)

    return round(base, 3)
