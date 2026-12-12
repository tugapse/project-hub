import asyncio

from server import main
from server.services.events import EventBus, event_bus, format_sse


def test_event_bus_pub_sub_and_isolation():
    bus = EventBus()

    async def scenario():
        sub_a = bus.subscribe("user_a")
        sub_b = bus.subscribe("user_b")
        _, q_a = sub_a
        _, q_b = sub_b

        bus.publish("user_a", "projects_changed", {"ts": 123})
        msg = await asyncio.wait_for(q_a.get(), timeout=1.0)
        assert msg == {"event": "projects_changed", "data": {"ts": 123}}
        assert q_b.empty()

        bus.unsubscribe("user_a", sub_a)
        bus.unsubscribe("user_b", sub_b)
        assert "user_a" not in bus._subscribers
        assert "user_b" not in bus._subscribers

    asyncio.run(scenario())


def test_format_sse():
    assert format_sse("projects_changed", {"ts": 1}) == 'event: projects_changed\ndata: {"ts": 1}\n\n'


def test_events_endpoint_requires_auth(client):
    r = client.get("/api/events")
    assert r.status_code == 401


def test_database_mutation_publishes_sse_event(logged_in):
    user = main.auth_store.list_users()[0]

    async def scenario():
        sub = event_bus.subscribe(user.id)
        _, queue = sub
        try:
            r = logged_in.post("/api/projects", json={"name": "LiveBoard"})
            assert r.status_code == 201
            msg = await asyncio.wait_for(queue.get(), timeout=1.0)
            assert msg["event"] == "projects_changed"
        finally:
            event_bus.unsubscribe(user.id, sub)

    asyncio.run(scenario())
