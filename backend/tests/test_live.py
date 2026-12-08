"""Live events over WebSockets: sign-in by a JWT subprotocol, groups by role, notifications, 1C exchange progress."""

from unittest import mock

import pytest
from channels.db import database_sync_to_async
from channels.routing import URLRouter
from channels.security.websocket import AllowedHostsOriginValidator
from channels.testing import WebsocketCommunicator
from rest_framework_simplejwt.tokens import AccessToken

from apps.core import consumers, live
from apps.core.models import User
from apps.core.services import notify
from apps.integration_1c import services as exchange
from config.asgi import application, websocket_urls

from .factories import UserFactory

pytestmark = pytest.mark.django_db(transaction=True)
ORIGIN = [(b"origin", b"http://localhost")]


@database_sync_to_async
def _user(role: str = "TECHNOLOGIST", **kw) -> User:
    return UserFactory(role=role, **kw)


@database_sync_to_async
def _token(user: User) -> str:
    return str(AccessToken.for_user(user))


async def _connect(user: User | None, app=application, headers=ORIGIN, token: str | None = None):
    protocols = ["cakeerp", token or await _token(user)] if user is not None or token else []
    ws = WebsocketCommunicator(app, "/ws/live/", headers=headers, subprotocols=protocols)
    connected, sub = await ws.connect()
    return ws, connected, sub


async def test_without_a_valid_token_the_connection_is_refused():
    _ws, connected, _ = await _connect(None)
    assert not connected
    _ws, connected, _ = await _connect(None, token="not-a-jwt")
    assert not connected
    inactive = await _user(is_active=False)
    _ws, connected, _ = await _connect(inactive)
    assert not connected


async def test_another_site_cannot_connect(settings):
    settings.ALLOWED_HOSTS = ["cakeerp.example.com"]
    app = AllowedHostsOriginValidator(URLRouter(websocket_urls))
    user = await _user()
    ws, connected, _ = await _connect(user, app=app, headers=[(b"origin", b"https://evil.example.org")])
    assert not connected
    ws, connected, _ = await _connect(user, app=app, headers=[(b"origin", b"https://cakeerp.example.com")])
    assert connected
    await ws.disconnect()


async def test_notifications_reach_their_role_only():
    tech, econ, root = await _user("TECHNOLOGIST"), await _user("ECONOMIST"), await _user("ADMIN", is_superuser=True)
    ws_tech, ok, sub = await _connect(tech)
    assert ok and sub == "cakeerp"
    assert await ws_tech.receive_json_from() == {"type": "hello", "groups": ["role.TECHNOLOGIST"]}
    ws_econ, ok, _ = await _connect(econ)
    assert (await ws_econ.receive_json_from())["groups"] == ["role.ECONOMIST", "exchange"]
    ws_root, ok, _ = await _connect(root)
    assert (await ws_root.receive_json_from())["groups"] == ["role.all", "exchange"]

    created = await database_sync_to_async(notify)(["TECHNOLOGIST"], "live-test", "Нова чернетка", link="/recipes")
    assert created == 1
    event = await ws_tech.receive_json_from()
    assert event["type"] == "notification" and event["title"] == "Нова чернетка" and event["link"] == "/recipes"
    assert (await ws_root.receive_json_from())["title"] == "Нова чернетка"  # a superuser sees every role
    assert await ws_econ.receive_nothing()
    # the same key again: nothing new, nothing sent
    assert await database_sync_to_async(notify)(["TECHNOLOGIST"], "live-test", "Нова чернетка") == 0
    assert await ws_tech.receive_nothing()
    for ws in (ws_tech, ws_econ, ws_root):
        await ws.disconnect()


async def test_exchange_progress_and_result_are_live():
    econ = await _user("ECONOMIST")
    ws, ok, _ = await _connect(econ)
    assert ok
    await ws.receive_json_from()  # hello
    data = {
        "format": "cakeerp-1c/1",
        "items": [{"guid": f"g{i}", "name": f"Сировина {i}", "unit": "кг"} for i in range(3)],
    }
    entry = await database_sync_to_async(exchange.run_import)(data, None, source="PUSH")
    events = []
    while True:
        e = await ws.receive_json_from()
        events.append(e)
        if e["stage"] == "done":
            break
    assert all(e["type"] == "exchange" and e["source"] == "PUSH" for e in events)
    assert events[0] == {**events[0], "stage": "items", "done": 1, "total": 3}
    assert events[-2]["stage"] == "items" and events[-2]["done"] == 3  # the last row is always reported
    assert events[-1]["log_id"] == entry.pk and events[-1]["status"] == "OK"
    assert len({e["run"] for e in events}) == 1
    await ws.disconnect()


async def test_ping_and_an_expired_token_closes_the_connection():
    user = await _user()
    ws, ok, _ = await _connect(user)
    assert ok
    await ws.receive_json_from()
    await ws.send_json_to({"type": "ping"})
    assert await ws.receive_json_from() == {"type": "pong"}
    with mock.patch.object(consumers.time, "time", return_value=10**12):
        await ws.send_json_to({"type": "ping"})
        assert await ws.receive_output() == {"type": "websocket.close", "code": consumers.CLOSE_EXPIRED}


def test_a_broken_channel_layer_does_not_break_the_write():
    layer = mock.Mock()
    layer.group_send = mock.AsyncMock(side_effect=ConnectionError("redis is down"))
    with mock.patch.object(live, "get_channel_layer", return_value=layer):
        live.send(["role.ADMIN"], {"type": "notification"})  # no exception
    with mock.patch.object(live, "get_channel_layer", return_value=None):
        live.send(["role.ADMIN"], {"type": "notification"})


def test_progress_is_throttled_but_stages_and_last_rows_always_go():
    sent = []
    with mock.patch.object(live, "send", side_effect=lambda groups, data: sent.append(data)):
        p = live.ExchangeProgress("FILE")
        for i in range(1, 1001):
            p.step("prices", i, 1000)
        p.step("norms", 1, 2)
        p.step("norms", 2, 2)
    stages = [(e["stage"], e["done"]) for e in sent]
    assert stages[0] == ("prices", 1) and ("prices", 1000) in stages
    assert stages[-2:] == [("norms", 1), ("norms", 2)]
    assert len(sent) < 10
