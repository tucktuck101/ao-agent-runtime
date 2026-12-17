"""Who is on the other end of a connection to the Agent.

The Agent shares its network with the Tool user's commands (ADR-0006), so a command can reach
the client API on the container's own addresses. Linux lists every TCP socket of the network
namespace with its owner's uid in `/proc/net/tcp` and `/proc/net/tcp6`; the other end of a
connection from inside the container is one of those sockets, and the kernel sets its uid to the
account of the process that opened it.
"""

from __future__ import annotations

import errno
import ipaddress
import socket
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

# What aiohttp reports for an IPv4 socket: (host, port); for IPv6 (host, port, flow, scope).
Address = tuple[str, int] | tuple[str, int, int, int]
OwnerOf = Callable[[Address, Address], int | None]
_IP = ipaddress.IPv4Address | ipaddress.IPv6Address
_Endpoint = tuple[_IP, int]

PROC_TABLES = (Path("/proc/net/tcp"), Path("/proc/net/tcp6"))


def socket_owner(peer: Address, local: Address, tables: Iterable[Path] = PROC_TABLES) -> int | None:
    """The uid of the socket at the other end of the connection to `local`, whose address is
    `peer`; None if the namespace has no such socket (the peer is not in this container).
    Both addresses are matched, so a socket another user opened from the same port towards
    somewhere else cannot stand in for it."""
    want = (_endpoint(peer), _endpoint(local))
    for table in tables:
        try:
            lines = table.read_text().splitlines()[1:]
        except FileNotFoundError:
            continue
        for line in lines:
            fields = line.split()
            if (_proc_endpoint(fields[1]), _proc_endpoint(fields[2])) == want:
                return int(fields[7])
    return None


@dataclass(frozen=True)
class ToolUserGuard:
    """Refuses connections opened by the Tool user's account (`uid`)."""

    uid: int
    owner_of: OwnerOf = socket_owner

    def refuses(self, peer: Address, local: Address) -> bool:
        """A connection from outside the container (the published port) has no socket here and
        is not the Tool user's. One from inside with no owner found (it closed already) cannot
        be shown to be anyone else's."""
        if not is_container_local(peer):
            return False
        owner = self.owner_of(peer, local)
        return owner is None or owner == self.uid


def is_container_local(address: Address) -> bool:
    """Is the address one this network namespace owns (loopback or an interface address)? A
    namespace can bind only its own addresses."""
    ip = _endpoint(address)[0]
    if ip.is_loopback:
        return True
    family = socket.AF_INET if ip.version == 4 else socket.AF_INET6
    with socket.socket(family) as probe:
        try:
            probe.bind((str(ip), 0))
        except OSError as exc:
            if exc.errno == errno.EADDRNOTAVAIL:
                return False
            raise
    return True


def _endpoint(address: Address) -> _Endpoint:
    return _unmapped(ipaddress.ip_address(address[0].partition("%")[0])), address[1]


def _unmapped(
    ip: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """An IPv4 peer of a dual-stack socket shows as ::ffff:a.b.c.d; it is the IPv4 address."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def _proc_endpoint(text: str) -> _Endpoint:
    """`0100007F:223D`: the address as 32-bit words in the host's byte order, then the port."""
    host, _, port = text.partition(":")
    words = [bytes.fromhex(host[i : i + 8]) for i in range(0, len(host), 8)]
    if sys.byteorder == "little":
        words = [w[::-1] for w in words]
    packed = b"".join(words)
    return _unmapped(ipaddress.ip_address(packed)), int(port, 16)
