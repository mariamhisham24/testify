import asyncio
import ipaddress
import socket
from urllib.parse import urlparse
from fastapi import HTTPException
from playwright.async_api import Page, Route

PRIVATE_NETS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
]

DESTRUCTIVE_KEYWORDS = ("submit", "pay", "checkout", "delete", "purchase", "confirm order", "place order")

# Active scan kill-switch events
_KILL_SWITCHES: dict[str, asyncio.Event] = {}


def register_kill_switch(scan_id: str) -> asyncio.Event:
    ev = asyncio.Event()
    _KILL_SWITCHES[scan_id] = ev
    return ev


def trigger_kill_switch(scan_id: str) -> bool:
    ev = _KILL_SWITCHES.get(scan_id)
    if ev:
        ev.set()
        return True
    return False


def clear_kill_switch(scan_id: str) -> None:
    _KILL_SWITCHES.pop(scan_id, None)


def is_killed(scan_id: str) -> bool:
    ev = _KILL_SWITCHES.get(scan_id)
    return bool(ev and ev.is_set())


def validate_target_url(url: str, allow_local_demo: bool = False) -> str:
    """Block SSRF against private/internal IPs and cloud metadata endpoints."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise HTTPException(status_code=400, detail="Invalid URL: must start with http:// or https://")

    hostname = parsed.hostname.lower()
    if allow_local_demo and hostname in ("localhost", "127.0.0.1") and parsed.port == 3001:
        return url.strip()

    if hostname in ("localhost", "127.0.0.1", "0.0.0.0", "metadata.google.internal"):
        raise HTTPException(status_code=403, detail="SSRF blocked: localhost and internal hosts are forbidden")

    try:
        addr_info = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror as exc:
        raise HTTPException(status_code=400, detail=f"DNS resolution failed for {hostname}") from exc

    for entry in addr_info:
        ip_str = entry[4][0]
        ip_obj = ipaddress.ip_address(ip_str)
        if any(ip_obj in net for net in PRIVATE_NETS):
            raise HTTPException(status_code=403, detail=f"SSRF blocked: private/internal IP {ip_str} is forbidden")

    return url.strip()


async def attach_safe_live_interceptor(page: Page, allow_local_demo: bool = False) -> None:
    """Block mutating HTTP methods and re-validate redirects in Safe Live mode."""

    async def _handle_route(route: Route) -> None:
        req = route.request
        if req.method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            await route.abort("blockedbyclient")
            return
        try:
            validate_target_url(req.url, allow_local_demo=allow_local_demo)
        except HTTPException:
            await route.abort("blockedbyclient")
            return
        await route.continue_()

    await page.route("**/*", _handle_route)


def is_destructive_label(label: str) -> bool:
    lowered = label.lower().strip()
    return any(kw in lowered for kw in DESTRUCTIVE_KEYWORDS)
