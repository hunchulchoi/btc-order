import hashlib


def client_order_id(exchange: str, signal_id: str) -> str:
    """Deterministic client order id, <=32 chars, exchange-safe charset."""
    digest = hashlib.sha256(f"{exchange}:{signal_id}".encode()).hexdigest()
    return f"bo{digest[:30]}"
