"""The client API listens on localhost without authentication, so a web page in the person's
browser must not be able to use it: no cross-site request (an `Origin` header), no body that is
not JSON (a `text/plain` form post needs no CORS preflight), and no Host header that is not
this machine (DNS rebinding)."""

import aiohttp
import pytest

from pukumahi.data.storage import Approval
from pukumahi.harness.providers.fake import CallTool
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
