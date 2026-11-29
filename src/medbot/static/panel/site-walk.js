// A connection to one robot's map simulation. The server validates its robot grant.
import { state, on, emit } from "./state.js";

function update(name, value) {
  state[name] = value;
  emit(name, value);
}

export function stepGoal(pose, forward, left) {
  const cos = Math.cos(pose.yaw), sin = Math.sin(pose.yaw);
  return { x: pose.x + cos * forward - sin * left, y: pose.y + sin * forward + cos * left };
}

export function connectSiteWalk(robotId, notify) {
  const id = encodeURIComponent(robotId);
  const address = new URL("/ws/fleet/" + id + "/twin", location.href);
  address.protocol = address.protocol === "https:" ? "wss:" : "ws:";
  const mask = "/api/fleet/" + id + "/twin/walkable";
  let socket, pose, stopped = false, ready = false, retry, sequence = 0;

  function setMask(enabled) {
    const map = state.map;
    if (!map || map.cells !== "/api/fleet/" + id + "/scan/cells") return;
    const url = enabled ? mask : null;
    if (map.walkable === url) return;
    map.walkable = url;
    emit("walkable");
  }
  const off = on("map", () => setMask(ready));
  function clear() {
    ready = false;
    pose = null;
    setMask(false);
    update("online", false);
    update("path", null);
    update("twin", null);
  }

  function open() {
    if (stopped) return;
    const ws = socket = new WebSocket(address);
    ws.onmessage = ({ data }) => {
      if (stopped || socket !== ws) return;
      const m = JSON.parse(data);
      if (m.t === "hello") {
        state.robot = m.robot;
      } else if (m.t === "state") {
        pose = m.pose;
        if (!ready) {
          ready = true;
          setMask(true);
          update("online", true);
          notify("Click the floor to move the simulated robot.");
        }
        update("twin", m);
      } else if (m.t === "path") {
        update("path", m);
        notify((m.snapped ? "Using the nearest reachable point" : "Simulated route") +
          " · " + m.length_m.toFixed(1) + " m");
      } else if (m.t === "rejected") {
        notify("Destination rejected · " + String(m.reason).replaceAll("_", " "));
      } else if (m.t === "stopped" && m.reason !== "replaced") {
        update("path", null);
        notify("Simulation · " + String(m.reason).replaceAll("_", " "));
      }
    };
    ws.onclose = (e) => {
      if (stopped || socket !== ws) return;
      clear();
      if (e.code === 4403) return notify("Robot access ended. Verify this robot again.");
      if (e.code === 4409) return notify("No navigable map is available for this robot.");
      notify("Map simulation disconnected. Reconnecting…");
      retry = setTimeout(open, 1800);
    };
  }
  function send(data) {
    if (stopped || !ready || socket.readyState !== WebSocket.OPEN) return false;
    socket.send(JSON.stringify(data));
    return true;
  }
  function goto(x, y) {
    return send({ t: "goto", x, y, id: ++sequence });
  }
  open();
  return {
    goto,
    get connection() { return ready && socket.readyState === WebSocket.OPEN ? socket : null; },
    step(forward, left) {
      if (!pose || !send({ t: "stop" })) return false;
      const target = stepGoal(pose, forward, left);
      return goto(target.x, target.y);
    },
    stop: () => send({ t: "stop" }),
    setScale: (value) => send({ t: "scale", value }),
    close() {
      stopped = true;
      clearTimeout(retry);
      off();
      socket.close();
      clear();
    },
  };
}
