"""Is the internet reachable? Used so a run right after the Mac wakes (Wi-Fi not back yet) retries."""

from __future__ import annotations

import logging
import socket
import time
from collections.abc import Callable, Sequence

log = logging.getLogger(__name__)

# Online if ANY of these accepts a TCP connection (public resolvers, not any job site).
PROBES: Sequence[tuple[str, int]] = (
    ("1.1.1.1", 443),  # Cloudflare DNS
    ("8.8.8.8", 443),  # Google DNS
    ("9.9.9.9", 443),  # Quad9
)
# Seconds to wait between attempts: 30 + 60 + 120 + 180 + 210 = 600 s (~10 minutes).
DELAYS: Sequence[int] = (30, 60, 120, 180, 210)


def is_online(
    connect: Callable = socket.create_connection,
    probes: Sequence[tuple[str, int]] = PROBES,
    timeout: float = 5.0,
) -> bool:
    for host, port in probes:
        try:
            connect((host, port), timeout=timeout).close()
            return True
        except OSError:
            continue
    return False


def wait_for_network(
    online: Callable[[], bool] = is_online,
    sleep: Callable[[float], None] = time.sleep,
    delays: Sequence[int] = DELAYS,
) -> bool:
    """True as soon as the network is reachable; False after retrying over ~10 minutes."""
    if online():
        return True
    for i, d in enumerate(delays, 1):
        log.warning("no internet connection; retry %d/%d in %ds", i, len(delays), d)
        sleep(d)
        if online():
            log.info("internet is back")
            return True
    return False
