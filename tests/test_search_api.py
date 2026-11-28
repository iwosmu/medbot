"""Search this room through the server: the REST route, the socket, and the find as an Injured person incident with its radius."""

from fastapi.testclient import TestClient

from test_twin_api import BASE, HOST, app, until
from test_twin_proof import house, write_map


def test_the_route_starts_a_search_and_stop_ends_it(tmp_path):
    made = app(write_map(tmp_path, house()))
    with TestClient(made, base_url=BASE) as client:
        answer = client.post("/api/twin/search").json()
        assert answer["t"] == "search" and answer["phase"] == "walking" and len(answer["points"]) >= 2
        state = client.get("/api/twin/state").json()
        assert state["search"]["phase"] == "walking" and state["path"] is not None  # the walk to the first viewpoint
        client.post("/api/twin/stop")
        assert client.get("/api/twin/state").json()["search"]["phase"] == "stopped"
        kinds = [e["kind"] for e in client.get("/api/events?limit=1000").json()["events"]]
        assert kinds.index("search.started") < kinds.index("search.stopped")
        assert all(e["data"]["source"] == "sim" for e in client.get("/api/events?limit=1000").json()["events"] if e["kind"].startswith("search."))


def test_without_a_map_the_socket_refuses_only_to_the_tab_that_asked():
    with TestClient(app(None), base_url=BASE) as client:
        assert client.post("/api/twin/search").json() == {"t": "rejected", "id": None, "reason": "no_map", "nearest": None, "what": "search"}
        with client.websocket_connect("/ws/twin", headers=HOST) as tab:
            until(tab, "hello")
            tab.send_json({"t": "search"})
            assert until(tab, "rejected")[0] == {"t": "rejected", "id": None, "reason": "no_map", "nearest": None, "what": "search"}


def test_simulated_people_are_tags_and_a_find_is_an_injured_person_with_its_radius(tmp_path):
    made = app(write_map(tmp_path, house()))
    ctx = made.state.panel
    with TestClient(made, base_url=BASE) as client:
        person = client.post("/api/incidents", json={"type": "sim_person", "x": 4.6, "y": 2.6}).json()
        assert person["name"] == "Person (simulation) 1" and "radius" not in person
        client.post("/api/incidents", json={"type": "fire", "x": 1.0, "y": 1.0})
        assert ctx.sim_people() == [(4.6, 2.6)]  # only the made-up people: the twin looks for these
        made_find = ctx.report_find({"x": 4.4, "y": 2.5, "radius": 0.567, "note": "Found by the simulated search"})
        assert made_find["type"] == "casualty" and made_find["radius"] == 0.57 and made_find["note"] == "Found by the simulated search"
        listed = {i["id"]: i for i in client.get("/api/incidents").json()["incidents"]}
        assert listed[made_find["id"]]["radius"] == 0.57 and listed[made_find["id"]]["name"] == "Injured person 1"
        # The page cannot set a radius: it is the search's, not the operator's.
        r = client.post("/api/incidents", json={"type": "casualty", "x": 1.0, "y": 1.0, "radius": 0.1})
        assert r.status_code == 422 and "unknown field 'radius'" in r.json()["detail"]
        # A deleted made-up person is not looked for.
        client.delete(f"/api/incidents/{person['id']}")
        assert ctx.sim_people() == []
