"""Erkennung der Adressen, unter denen Miner den Pool erreichen (Phase 11d, Auftragsabschnitt 7).

Wichtig: Laeuft die Anwendung in Docker (Umbrel, 5tratumOS), sieht sie nur die IP des CONTAINERS, nicht die
LAN-Adresse des Geraets. Die beste automatische Quelle ist deshalb der Host-Name, unter dem der Browser das
Dashboard erreicht hat (Host-Header). Reihenfolge der Empfehlung:
  1. Einstellung `pool_hostname`  2. Umgebungsvariable POOL_HOST / HOST_IP  3. Host-Header der Anfrage
  4. erste private IPv4-Adresse einer Schnittstelle (nur Hinweis, kann eine Container-Adresse sein)
Eine oeffentliche IP wird nur ermittelt, wenn ein Anbieter uebergeben wird (Standard: aus, Datenschutz).
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import struct
from typing import Callable

_HOST_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


def classify_ip(ip: str) -> str:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return "invalid"
    if a.is_loopback:
        return "loopback"
    if a.is_link_local:
        return "link-local"
    if a.is_private:
        return "private"
    if a.is_global:
        return "public"
    return "other"


def parse_host_header(host: str | None) -> str | None:
    """'192.168.1.5:8781' -> '192.168.1.5', '[::1]:80' -> None (nur IPv4/Namen), 'pool.local' -> 'pool.local'."""
    if not host or not isinstance(host, str):
        return None
    host = host.strip()
    if host.startswith("["):
        return None
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if ":" in name or not _HOST_RE.fullmatch(name):
        return None
    return name


def interface_addresses() -> list[dict]:
    """IPv4-Adressen der Netzwerkschnittstellen (Linux per ioctl, sonst Fallbacks)."""
    found: dict[str, str] = {}
    try:
        import fcntl
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            for _, name in socket.if_nameindex():
                try:
                    raw = fcntl.ioctl(s.fileno(), 0x8915, struct.pack("256s", name[:15].encode()))   # SIOCGIFADDR
                    found[name] = socket.inet_ntoa(raw[20:24])
                except OSError:
                    continue
        finally:
            s.close()
    except (ImportError, OSError, AttributeError):
        pass
    if not found:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.0.2.1", 9))       # sendet nichts, ermittelt nur die ausgehende Schnittstelle
            found["default"] = s.getsockname()[0]
            s.close()
        except OSError:
            pass
    return [{"ifname": n, "ip": ip, "scope": classify_ip(ip)} for n, ip in sorted(found.items())]


def detect_addresses(request_host: str | None = None, pool_hostname: str = "", env: dict | None = None,
                     interfaces: Callable[[], list[dict]] = interface_addresses) -> dict:
    env = os.environ if env is None else env
    candidates: list[dict] = []
    if pool_hostname:
        candidates.append({"source": "setting", "host": pool_hostname, "scope": classify_ip(pool_hostname)
                           if re.fullmatch(r"[0-9.]+", pool_hostname) else "name"})
    for var in ("POOL_HOST", "HOST_IP"):
        v = env.get(var, "").strip()
        if v and _HOST_RE.fullmatch(v):
            candidates.append({"source": f"env:{var}", "host": v,
                               "scope": classify_ip(v) if re.fullmatch(r"[0-9.]+", v) else "name"})
    rh = parse_host_header(request_host)
    if rh and rh not in ("localhost", "127.0.0.1"):
        candidates.append({"source": "request-host", "host": rh,
                           "scope": classify_ip(rh) if re.fullmatch(r"[0-9.]+", rh) else "name"})
    ifaces = [i for i in interfaces() if i["scope"] != "loopback"]
    for i in ifaces:
        candidates.append({"source": f"interface:{i['ifname']}", "host": i["ip"], "scope": i["scope"],
                           "note": "kann eine Container-Adresse sein, wenn die Anwendung in Docker laeuft"})
    recommended = candidates[0]["host"] if candidates else None
    return {"recommended_host": recommended, "candidates": candidates, "interfaces": ifaces}


# Adressen aus 100.64.0.0/10 (Carrier-Grade-NAT) sind weder privat noch oeffentlich: Dort ist KEINE Portfreigabe moeglich.
ROUTER_HINT = (
    "Portfreigabe im Router ist NUR noetig, wenn Miner von AUSSERHALB deines Heimnetzes verbinden sollen "
    "(z. B. aus dem Internet). Miner im selben Netzwerk brauchen keine Freigabe. Gib nur den Stratum-Port frei, "
    "niemals den eCash-RPC-Port, und aktiviere fuer den Zugriff von aussen unbedingt das Admin-Passwort. "
    "Hat dein Router eine WAN-Adresse aus 100.64.x.x bis 100.127.x.x (Carrier-Grade-NAT), ist von aussen keine Portfreigabe moeglich."
)
