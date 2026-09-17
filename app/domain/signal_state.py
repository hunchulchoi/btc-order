TRANSITIONS: dict[str, set[str]] = {
    "received": {"accepted", "ignored_duplicate", "failed"},
    "accepted": {"routed", "failed"},
    "routed": {"done", "failed"},
    "done": set(),
    "failed": set(),
    "ignored_duplicate": set(),
}

TERMINAL_STATES = {state for state, targets in TRANSITIONS.items() if not targets}


def can_transition(from_state: str, to_state: str) -> bool:
    return to_state in TRANSITIONS.get(from_state, set())
