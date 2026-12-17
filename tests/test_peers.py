"""Who owns the other end of a connection to the Agent: the check that keeps the Tool user (an
unprivileged account sharing the container's network) from using the Agent's API (ADR-0006)."""

import os
import socket
import sys
from pathlib import Path

import pytest

from pukumahi.peers import socket_owner

HEADER = (
    "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout "
    "inode\n"
)


def entry(sl: int, local: str, remote: str, uid: int) -> str:
    return (
        f"{sl:4d}: {local} {remote} 01 00000000:00000000 00:00000000 00000000 {uid:5d}        0 "
        f"{12345 + sl} 1 0000000000000000 100 0 0 10 0\n"
    )


def table(tmp_path: Path, name: str, *entries: str) -> Path:
    path = tmp_path / name
    path.write_text(HEADER + "".join(entries))
    return path


def test_the_owner_is_the_uid_of_the_socket_with_that_exact_pair_of_addresses(
    tmp_path: Path,
) -> None:
    # 0100007F:B1E8 is 127.0.0.1:45544 and 0100007F:223D is 127.0.0.1:8765 (little-endian words).
    tcp = table(
        tmp_path,
        "tcp",
        # root's own connection that happens to use the same local port towards somewhere else
        entry(0, "0100007F:B1E8", "0100007F:0050", 0),
        entry(1, "0100007F:B1E8", "0100007F:223D", 10001),
        entry(2, "0100007F:223D", "0100007F:B1E8", 0),
    )

    owner = socket_owner(("127.0.0.1", 45544), ("127.0.0.1", 8765), tables=(tcp,))

    assert owner == 10001


def test_an_unknown_connection_has_no_owner(tmp_path: Path) -> None:
    tcp = table(tmp_path, "tcp", entry(0, "0100007F:B1E8", "0100007F:223D", 10001))

    assert socket_owner(("127.0.0.1", 45545), ("127.0.0.1", 8765), tables=(tcp,)) is None


def test_ipv6_and_ipv4_mapped_addresses_are_found_in_the_ipv6_table(tmp_path: Path) -> None:
    loopback = "00000000000000000000000001000000"  # ::1
    mapped = "0000000000000000FFFF00000100007F"  # ::ffff:127.0.0.1
    tcp6 = table(
        tmp_path,
        "tcp6",
        entry(0, f"{loopback}:B1E8", f"{loopback}:223D", 10001),
        entry(1, f"{mapped}:B1E9", f"{mapped}:223D", 10002),
    )

    assert socket_owner(("::1", 45544, 0, 0), ("::1", 8765, 0, 0), tables=(tcp6,)) == 10001
    assert socket_owner(("127.0.0.1", 45545), ("127.0.0.1", 8765), tables=(tcp6,)) == 10002
    dual_stack = (("::ffff:127.0.0.1", 45545, 0, 0), ("::ffff:127.0.0.1", 8765, 0, 0))
    assert socket_owner(*dual_stack, tables=(tcp6,)) == 10002


def test_a_missing_table_is_skipped(tmp_path: Path) -> None:
    tcp = table(tmp_path, "tcp", entry(0, "0100007F:B1E8", "0100007F:223D", 7))

    owner = socket_owner(
        ("127.0.0.1", 45544), ("127.0.0.1", 8765), tables=(tmp_path / "absent", tcp)
    )

    assert owner == 7


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="reads /proc/net/tcp")
def test_on_linux_the_owner_of_a_real_loopback_connection_is_found() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        with socket.create_connection(server.getsockname()):
            accepted, _ = server.accept()
            with accepted:
                owner = socket_owner(accepted.getpeername(), accepted.getsockname())

    assert owner == os.getuid()
