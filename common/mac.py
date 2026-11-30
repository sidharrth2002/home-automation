"""Is a service on the Mac running? The Mac (server/use-server: music sync, announcements) reports its own services in
sensor.system_health_mac; the server stands in for one while it's away (the Mac asleep, off or not started)."""
import time
from datetime import datetime

MAC_HEALTH = "sensor.system_health_mac"
FRESH_S = 180  # the Mac's supervisor reports every minute


def mac_running(states: dict, service: str) -> bool:
    """`states`: entity_id -> state dict, as Home Assistant's get_states gives them."""
    mac = states.get(MAC_HEALTH)
    if not mac:
        return False
    a = mac.get("attributes") or {}
    try:
        age = time.time() - datetime.fromisoformat(a.get("updated")).timestamp()
    except (TypeError, ValueError):
        return False
    return age < FRESH_S and (a.get("services") or {}).get(service, {}).get("state") == "running"
