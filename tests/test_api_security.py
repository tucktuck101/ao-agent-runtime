"""The client API listens on localhost without authentication, so a web page in the person's
browser must not be able to use it: no cross-site request (an `Origin` header), no body that is
not JSON (a `text/plain` form post needs no CORS preflight), and no Host header that is not
this machine (DNS rebinding)."""

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import aiohttp
import pytest

from pukumahi.api import ApiServer
from pukumahi.data.storage import Approval
from pukumahi.harness.providers.fake import CallTool
from pukumahi.peers import ToolUserGuard
from tests.support import AgentHarness, eventually


async def pending_approval(harness: AgentHarness) -> Approval:
    harness.require_approvals()
    harness.provider.add(CallTool("bash", {"command": "echo hi"}, id="1"), "ok")
    await harness.client.send_message("go")

    async def asked() -> bool:
        return bool(await harness.client.list_approvals())

    await eventually(asked)
    [approval] = await harness.client.list_approvals()
    return approval


async def test_a_text_plain_post_is_refused_on_every_mutating_endpoint(
    harness: AgentHarness,
) -> None:
    approval = await pending_approval(harness)
    forms = {
        f"/approvals/{approval.id}/answer": '{"answer": "always"}',
        "/messages": '{"text": "from a web page", "thread_id": null}',
        "/tasks": '{"kind": "timer", "prompt": "from a web page", "in_seconds": 60}',
        "/memory/remember": '{"fact": "from a web page"}',
    }
    async with aiohttp.ClientSession() as http:
        for path, body in forms.items():
            async with http.post(
                harness.url + path, data=body, headers={"Content-Type": "text/plain"}
            ) as response:
                assert response.status == 415, path

    assert [a.state for a in await harness.client.list_approvals()] == ["pending"]
    assert await harness.client.list_tasks() == []
    assert len(await harness.client.list_threads()) == 1
    assert (await harness.client.get_memory()).index == ""


async def test_a_request_from_a_web_page_is_refused_even_when_it_is_json(
    harness: AgentHarness,
) -> None:
    approval = await pending_approval(harness)
    page = {"Origin": "http://evil.example"}
    async with aiohttp.ClientSession() as http:
        async with http.post(
            f"{harness.url}/approvals/{approval.id}/answer", json={"answer": "once"}, headers=page
        ) as response:
            assert response.status == 403
        async with http.get(harness.url + "/threads", headers=page) as response:
            assert response.status == 403
        async with http.get(harness.url + "/events", headers=page) as response:
            assert response.status == 403

    assert [a.state for a in await harness.client.list_approvals()] == ["pending"]


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8765", "10.0.0.5:8765", "::1"])
async def test_a_host_header_that_is_not_this_machine_is_refused(
    harness: AgentHarness, host: str
) -> None:
    async with (
        aiohttp.ClientSession() as http,
        http.get(harness.url + "/threads", headers={"Host": host}) as response,
    ):
        assert response.status == 403


@pytest.mark.parametrize(
    "host", ["localhost", "localhost:8765", "127.0.0.1", "127.0.0.1:8765", "[::1]", "[::1]:8765"]
)
async def test_localhost_in_any_form_is_served(harness: AgentHarness, host: str) -> None:
    async with (
        aiohttp.ClientSession() as http,
        http.get(harness.url + "/threads", headers={"Host": host}) as response,
    ):
        assert response.status == 200
        assert await response.json() == {"threads": []}


# The Tool user shares the container's network with the Agent (ADR-0006): connections opened by
# its account are refused, whatever they ask for.


@contextlib.asynccontextmanager
async def guarded_server(
    harness: AgentHarness, owner: int | None, refuse_uid: int | None = 10001
) -> AsyncIterator[str]:
    guard = None if refuse_uid is None else ToolUserGuard(refuse_uid, lambda peer, local: owner)
    server = ApiServer(harness.agent, guard=guard)
    await server.start()
    try:
        yield server.url
    finally:
        await server.stop()


async def get(
    harness: AgentHarness, path: str, *, owner: int | None, refuse_uid: int | None = 10001
) -> tuple[int, dict[str, Any]]:
    async with guarded_server(harness, owner, refuse_uid) as url, aiohttp.ClientSession() as http:
        response = await http.get(url + path)
        return response.status, await response.json()


@pytest.mark.parametrize("path", ["/threads", "/memory", "/tasks", "/approvals"])
async def test_a_connection_owned_by_the_tool_user_is_refused_even_for_reads(
    harness: AgentHarness, path: str
) -> None:
    status, body = await get(harness, path, owner=10001)

    assert status == 403
    assert "Tool user" in body["error"]


async def test_a_tool_user_connection_cannot_change_anything(harness: AgentHarness) -> None:
    approval = await pending_approval(harness)
    async with guarded_server(harness, owner=10001) as url, aiohttp.ClientSession() as http:
        for path, body in {
            f"/approvals/{approval.id}/answer": {"answer": "always"},
            "/messages": {"text": "from a command", "thread_id": None},
            "/tasks": {"kind": "timer", "prompt": "from a command", "in_seconds": 60},
            "/memory/remember": {"fact": "from a command"},
        }.items():
            async with http.post(url + path, json=body) as response:
                assert response.status == 403, path

    assert [a.state for a in await harness.client.list_approvals()] == ["pending"]
    assert await harness.client.list_tasks() == []
    assert (await harness.client.get_memory()).index == ""


@pytest.mark.parametrize("owner", [0, 501])
async def test_connections_owned_by_anyone_else_are_served(
    harness: AgentHarness, owner: int
) -> None:
    status, _ = await get(harness, "/threads", owner=owner)

    assert status == 200


async def test_a_local_connection_with_no_owner_found_is_refused(harness: AgentHarness) -> None:
    # It could be a socket that closed straight after sending: not provably anyone else's.
    status, _ = await get(harness, "/threads", owner=None)

    assert status == 403


async def test_with_no_tool_user_applied_nothing_is_refused(harness: AgentHarness) -> None:
    status, _ = await get(harness, "/threads", owner=10001, refuse_uid=None)

    assert status == 200
