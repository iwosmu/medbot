# Architecture: one hub for every capability, open to agents

medbot drives Cerber and gathers what a rescue drill needs. Kimoworwa's six partner designs (#16 to #21) add login, a mission record, voice, research, dialogue and security scans. This document puts all of them, and the robot's own parts, behind one **hub**.

- The hub is a **host**. Every side project is a **plugin**: a normal Python package that you install. medbot finds it at start.
- Each plugin declares itself once, in a **manifest**. The hub makes three **faces** from it: Python, HTTP and MCP.
- So an agent (Claude, Gemini, anybody's) connects over MCP, sees the tools it may use, and calls them with a scoped token.

Readers: the team, Kimoworwa, and authors of outside agents. Kimoworwa's guide, [SIDE_CHALLENGES.md](SIDE_CHALLENGES.md), stays the design of each partner integration. This document says where each one plugs in.

**State (2026-11-28):** the hub core is real on the laptop: the plugin registry, the envelope, tokens, the three faces, the built-in plugins and `plugins/medbot-research` (a fixture stand-in). The partner integrations are design. Section 13 says what is real and how it was checked. Nothing here was tried on Cerber.

## 1. The picture

```mermaid
flowchart LR
  subgraph clients[Clients and agents]
    page[Operator page<br/>station, medic]
    agentA[An outside agent<br/>Claude, Gemini, ...]
    code[medbot's own code]
  end
  subgraph faces[Three faces, made from the manifests]
    py[Python<br/>hub.call]
    http[HTTP<br/>/api/v1 + OpenAPI]
    mcp[MCP<br/>stdio, streamable HTTP /mcp/]
  end
  subgraph hub[Hub]
    reg[Plugin registry<br/>manifests, state]
    grants[Grants<br/>tokens, roles, scopes, robots]
    env[Event envelope<br/>local log first]
  end
  subgraph plugins[Plugins = capabilities]
    own[Built in: position, map,<br/>record, incidents, assess,<br/>camera, drive]
    partner[Installed: research, reason,<br/>voice, access, security]
  end
  subgraph providers[Providers]
    standin[Stand-ins<br/>local, labelled]
    cloud[Partner services<br/>Tavily, Gemini, Gradium,<br/>Vonage, ClickHouse, Aikido]
  end
  gate{{Drive gate<br/>deterministic: role, grant,<br/>owner, confirm, dead-man}}
  robot[(Cerber)]
  stop[STOP: page, Space,<br/>vendor pad, watchdog]

  page --> http
  agentA --> mcp
  code --> py
  py --> reg
  http --> reg
  mcp --> reg
  reg --> grants
  reg --> env
  reg --> own
  reg --> partner
  own --> standin
  partner --> standin
  partner --> cloud
  own -- proposals only --> gate
  gate --> robot
  stop --> robot
```

Two things are outside the hub on purpose:

- **Teleop.** The page's drive socket (`/ws/drive`) goes to `Driver` as today. It does not pass through the hub.
- **STOP.** The page's STOP and Space, the vendor's pad, the dead-man and the watchdog never depend on the hub, a login, or the cloud.

## 2. Install a side project in three commands

```bash
uv pip install -e plugins/medbot-research     # 1. install the package
uv run medbot hub enable research             # 2. enable it (installed is not enabled)
uv run medbot hub doctor                      # 3. check its secrets, its service and its state
```

Restart medbot. The plugin's tools are now in the MCP tool list, in `/api/v1`, in the OpenAPI schema and on the `/hub` page. The research plugin answers from a fixture until its Tavily client is built, and every answer says `"source": "fixture"`.

Make a new one: `uv run medbot hub new <name>` writes `plugins/medbot-<name>/` with one tool, one test and a README.

## 3. Terms

One term for one thing.

| Term | Meaning |
|---|---|
| **hub** | `src/medbot/hub/`: finds plugins, checks grants, writes events, makes the faces. |
| **plugin** | A Python package that declares one capability with a manifest, found through the entry-point group `medbot.capabilities`. |
| **capability** | What a plugin offers, by name: `position`, `research`. One plugin, one capability. |
| **manifest** | The one `Plugin(...)` object a plugin exports. |
| **tool** | One operation of a capability, e.g. `research.venue`. A tool has an input model, an output model, one scope, and the events it writes. |
| **resource** | A read-only document of a capability, e.g. `medbot://position/now`. |
| **provider** | The code behind a capability: a partner service or a stand-in. |
| **stand-in** | A local provider that works with no internet and no key. Its answers are labelled `stand_in` or `fixture`, never `live`. |
| **face** | One way in: Python, HTTP or MCP. |
| **principal** | Who calls: a role, scopes, robots, from a token. |
| **grant** | Permission for one robot, with an end time. |
| **event** | One line of the mission record, in the envelope of section 7. |
| **proposal** | A request to move the robot. Only the drive gate turns a proposal into motion. |
| **gate** | The deterministic code that checks a proposal. Not a model. |

## 4. The capabilities

"Owner" is the GitHub login that owns the design. State: **exists** (code on `main`), **partly**, **design only**.

| Capability | What it does | Provider today | Provider planned | State | Issue | Owner |
|---|---|---|---|---|---|---|
| `position` | Where the robot is on the map, with age and tracking state | `phonepose`: the iPhone's ARKit pose, placed on the map | + the robot's own odometry (`--robot-odom`, on `main`, not yet behind the tool) | exists | #7 | `iwosmu` |
| `map` | The floor map and what a cell is | `load_map`: map_server YAML + PNG, point cloud; the panel shows it in 3D (PR #24) | the same | exists | #1 | `iwosmu` |
| `record` | The mission record: read events, append one | `incidents.Store`: append-only JSONL | + ClickHouse as the shared copy | partly: the log exists, the envelope does not | #18, #12 | `Kimoworwa` |
| `incidents` | Tags on the map: fire, casualty, hazard | `incidents.Store` | the same, read from ClickHouse by the medic | exists | #12 | `iwosmu` |
| `assess` | The first assessment of a person | `assess/`, its own uv project (local model or Gemini) | the same, run by medbot | partly: not wired to medbot | #5 | `iwosmu` |
| `camera` | Live picture; a still frame for a model | MediaMTX, WebRTC to the page; no still frame | a still frame from MediaMTX | partly | #5 | `iwosmu` |
| `drive` | Who drives, STOP, proposals | `Driver`, the nav follower (bench only) | the drive gate | partly: proposals are design only | #2, #7, #11 | `iwosmu` |
| `reason` | Dialogue drafts, observation requests, medic handoff | none | Gemini | design only | #21 | `Kimoworwa` |
| `voice` | Speech to text, text to speech, for three channels | none | Gradium | design only | #19, #6 | `Kimoworwa` |
| `research` | Venue research with citations | none | Tavily | design only | #20 | `Kimoworwa` |
| `access` | Medic login, per-robot grants | the Host/Origin guard | Vonage Verify v2 | design only | #17, #3 | `Kimoworwa` |
| `security` | The repo's scan state | `security.yml` in CI, Aikido's dashboard | Aikido's API | partly | #16 | `Kimoworwa` |

## 5. The plugin and its manifest

A plugin is a package with one entry point:

```toml
# plugins/medbot-research/pyproject.toml
[project.entry-points."medbot.capabilities"]
research = "medbot_research:plugin"
```

The entry point names one `Plugin` object:

```python
from pydantic import BaseModel
from medbot.hub.api import Plugin, Tool, Resource, Setting, Status, Call

class VenueQuery(BaseModel):
    venue: str
    locality: str
    date: str                       # YYYY-MM-DD

class Brief(BaseModel):
    source: Literal["live", "stand_in", "fixture"]
    claims: list[Claim]
    unknowns: list[str]

def venue(call: Call, q: VenueQuery) -> Brief:
    brief = call.state.provider.search(q)               # call.state: what start() returned
    call.emit("research.brief_made", {"venue": q.venue, "claims": len(brief.claims)})
    return brief

plugin = Plugin(
    name="research", version="0.1.0", summary="Venue research with citations (Tavily)",
    issue=20, owner="Kimoworwa",
    scopes={"research:query": "run a venue search and read its brief"},
    events=["research.brief_made"],
    settings={"max_results": Setting(int, 5, "results per search")},
    secrets=["TAVILY_API_KEY"],
    tools=[Tool("research.venue", venue, scope="research:query", summary="A cited brief about a public venue")],
    start=start,                    # (PluginContext) -> state: picks Tavily or the stand-in
    check=check,                    # (PluginContext, state) -> Status
)
```

### Manifest reference

| Field | Type | Rule |
|---|---|---|
| `name` | str | The capability's name. Lower case, `[a-z][a-z0-9_]*`. Unique. |
| `version` | str | The package's version. |
| `summary` | str | One line. Agents read it. |
| `issue`, `owner` | int, str | The design issue and the GitHub login. |
| `scopes` | dict[str, str] | The scopes this plugin defines, each with one line. Each starts with `<name>:`. |
| `events` | list[str] | The event kinds it writes. Each starts with `<name>.`. |
| `settings` | dict[str, Setting] | Type, default, one line. Set in `hub.toml`. |
| `secrets` | list[str] | Names only, e.g. `TAVILY_API_KEY`. Never values. |
| `tools` | list[Tool] | See below. |
| `resources` | list[Resource] | See below. |
| `start` | callable | `start(ctx) -> state`. Builds the provider. Runs once, at medbot's start. |
| `check` | callable | `check(ctx, state) -> Status`. Cheap. Says `live`, `stand_in`, `unavailable` or `not_wired`, and why. |

A **Tool** is `Tool(id, run, scope, summary, robot=False)`.

- `id` is `<plugin>.<verb>`. The input and output models come from `run`'s type hints: `run(call: Call, args: InputModel) -> OutputModel`. A tool with no input takes only `call`.
- `robot=True` means the tool reads or acts on this robot: the token must hold a grant for this robot.
- The MCP name is the id with `_` for `.` (`research_venue`): some clients allow only `[a-zA-Z0-9_-]`.
- The HTTP route is `POST /api/v1/<plugin>/<verb>`, the body is the input, the answer is the output.

A **Resource** is `Resource(name, read, scope, summary, robot=False)`. `read(call) -> OutputModel`. MCP: `medbot://<plugin>/<name>`, JSON. HTTP: `GET /api/v1/<plugin>/<name>`.

What a plugin gets (the `PluginContext` and the `Call`): its settings, its own declared secrets (`ctx.secret("TAVILY_API_KEY")`), `emit()` for its own event kinds, its own folder under the data folder, the mission and robot ids, and a logger. Nothing else. It does not get the `Driver`, the robot link, the phone listener or the store.

The built-in plugins ship inside medbot and register through the same entry-point group. They are the reference plugins. Only they get `ctx.services` (the phone listener, the floor map, the store), because their package is medbot itself.

### Rules the hub checks at start

A plugin that breaks a rule is **failed**: medbot starts, `/hub` and `medbot hub list` show the plugin as failed with the reason, and the other plugins work.

1. The entry point imports, and it names a `Plugin`.
2. Names, tool ids, scopes and event kinds sit in the plugin's own namespace.
3. No plugin but the built-in `drive` may define a `drive` tool, a `drive:` scope or a `drive.` event. `access` and `hub` are reserved the same way.
4. Every tool has a scope, and every scope it uses is defined by its plugin.
5. Tool run functions have type hints for input and output.
6. `start()` returns. An exception there fails the plugin, not medbot.

A tool that raises at call time gives the caller an error and leaves the plugin running. A failing plugin can never stop medbot or STOP: STOP does not go through the hub.

**Plugins run in-process and are trusted code.** The hub keeps an honest plugin in its lane. It does not stop a hostile one: Python code in the same process can import anything. Installing a plugin is the team's decision, made in a reviewed pull request. Aikido (#16) and `security.yml` scan `plugins/` with the rest of the repo.

### Enable and configure without code

One file, `<data-dir>/hub.toml` (default `~/medbot-data/missions/hub.toml`). medbot only reads it; `medbot hub enable|disable` writes it:

```toml
[hub]
mission_id = "drill-3"              # optional; by default the panel's mission folder (one for each map) names the mission
robot_id = "robot-a"               # a logical name, never a serial number
run = "stand_in"                   # stand_in | staged_hardware | replay: written into every event
enabled = ["research"]             # installed plugins that are not built in start disabled
disabled = []                      # built-ins start enabled

[plugins.research]
max_results = 5
```

The CLI:

| Command | What it does |
|---|---|
| `medbot hub list` | Installed plugins: enabled or not, state, tools, scopes. |
| `medbot hub enable <name>` / `disable <name>` | Changes `hub.toml`. Takes effect at the next start. |
| `medbot hub doctor` | Runs each plugin's `start` and `check`: missing secrets, a service it cannot reach, a failed import. Exit code 1 when a plugin is failed. |
| `medbot hub new <name>` | Writes `plugins/medbot-<name>/`: pyproject with the entry point, a manifest with one tool, one test, a README. |
| `medbot hub token create\|list\|revoke` | Tokens (section 8). |
| `medbot-mcp` | The MCP face over stdio, for a desktop agent host. |

The `/hub` page shows the same list as `medbot hub list`: plugins, state, tools and the scope each tool needs. It is served by the hub from its own folder, behind the same Host/Origin guard as the panel.

## 6. Each capability

Every tool below states its scope, its input and output, and the event it writes. A read writes no event. Every output carries `state` (or `source`), so a caller can tell live data from a stand-in.

### 6.1 `position` (built in, exists)

Provider interface: `PhonePose.snapshot() -> dict` (`src/medbot/phonepose.py`). Planned second provider: the robot's odometry (`--robot-odom`, `nav/odom.py`, on `main`), behind the same tool. Not wired to the hub yet.

| Face | Name | Input | Output | Scope | Event |
|---|---|---|---|---|---|
| tool | `position.get` | none | `{state: live\|stale\|unavailable, x, y, heading, frame: "map", age_s, tracking, placed_by: saved_place\|operator\|null, reason}` | `position:read` (robot) | none |
| resource | `medbot://position/now` | | the same | `position:read` (robot) | none |

- Unavailable: medbot runs without `--phone-pose`, or no pose has come yet, or the phone is not placed on the map. The answer says which.
- Stale: the newest pose is older than 0.5 s (`STALE_S`).
- Not on the hub: setting "The phone is here". That stays an operator action on the page.

### 6.2 `map` (built in, exists)

Provider: `app.load_map()`'s result (`ctx.floor_map`).

| Face | Name | Input | Output | Scope | Event |
|---|---|---|---|---|---|
| tool | `map.get` | none | `{state: live\|unavailable, name, width, height, resolution, origin: [x, y, yaw], cloud: bool}` | `map:read` (robot) | none |
| tool | `map.cell` | `{x, y}` metres | `{state, inside: bool, cell: not_seen\|floor\|in_the_way\|null}` | `map:read` (robot) | none |
| resource | `medbot://map/facts` | | as `map.get` | `map:read` (robot) | none |

Unavailable: medbot runs without `--map`. The picture and the cells stay on the page's routes (`/api/map/image`, `/api/map/cells`); an agent gets facts and cell queries.

### 6.3 `record` (built in, partly; ClickHouse is #18)

Provider interface (today the JSONL `Store`, later the same through an uploader):

```python
class RecordProvider(Protocol):
    def append(self, event: Envelope) -> Envelope: ...                       # local, fsync'd, returns it with seq
    def after(self, seq: int, limit: int, kinds: set[str] | None) -> tuple[list[Envelope], int]: ...
```

| Face | Name | Input | Output | Scope | Event |
|---|---|---|---|---|---|
| tool | `record.events` | `{after: int = 0, limit: 1..500 = 100, kind_prefix: str?}` | `{events: [Envelope], last: int}` | `record:read` | none |
| tool | `record.append` | `{kind: "note.*" \| "observation.*", data: object ≤ 4 kB, correlation_id?, observed_at?}` | the stored `Envelope` | `record:append` | the event itself |
| resource | `medbot://record/recent` | | the last 50 events | `record:read` | none |

- `record.append` takes only the open families `note.*` and `observation.*`. A caller cannot forge `access.granted`, `drive.*`, `incident.*` or any plugin's family: those are written by their owners only.
- A `data` key that looks like a secret (`key`, `token`, `secret`, `password`, `otp`) is refused.
- Unavailable: the disk refuses a write. The answer is an error that says so; the event is not kept.

### 6.4 `incidents` (built in, exists)

Provider: `incidents.Store` (`list_incidents`, `create`, `update`).

| Face | Name | Input | Output | Scope | Event |
|---|---|---|---|---|---|
| tool | `incidents.list` | `{type?: fire\|casualty\|hazard\|blocked\|access_point\|note, status?}` | `{incidents: [Incident]}` | `incidents:read` | none |
| resource | `medbot://incidents/all` | | the same | `incidents:read` | none |
| tool (planned) | `incidents.create` | `{type, x, y, name?, note?}` | `Incident` | `incidents:write` | `incident.created` |

The `Incident` shape is the panel's (`docs/panel/CONTRACTS.md` §5).

### 6.5 `assess` (built in, declared, not wired)

`assess/` is its own uv project with torch and a model; medbot does not import it. The plugin is declared so agents see it, with state `not_wired`. Planned provider: run `uv run --project assess assess ...` as a child process on a sighting's pictures, and read its report JSON.

| Name | Input | Output | Scope | Event |
|---|---|---|---|---|
| `assess.latest` (planned) | none | the newest report: findings, each with its source images; `disclaimer` | `assess:read` (robot) | none |
| `assess.run` (planned) | `{sighting_id}` | `{report_id, state: queued\|done\|failed}` | `assess:run` (robot) | `assess.requested`, `assess.reported` |

Stand-in: the local model (`--provider mlx`), which needs no internet. The report is help for a human: "cannot_tell" is a valid answer, and every finding names its source.

### 6.6 `camera` (built in, declared, not wired)

| Name | Input | Output | Scope | Event |
|---|---|---|---|---|
| `camera.status` (planned) | none | `{state, source: robot\|phone, age_s}` | `camera:read` (robot) | none |
| `camera.frame` (planned) | none | a JPEG as MCP image content, with `taken_at` | `camera:read` (robot) | `camera.frame_taken` (who took it; never the picture) |

Pictures of a person are private. A frame is never written into an event; `camera:read` is never in an agent's default scopes.

### 6.7 `drive` (built in; proposals only; not implemented)

The rule: **no agent, voice or model output moves the robot.** Movement is a proposal. The drive gate checks it. A person confirms it.

These are all the drive tools that will ever exist on the hub:

| Name | Input | Output | Scope | Who may hold the scope | Event |
|---|---|---|---|---|---|
| `drive.status` | none | `{driving: bool, owner_role, moving, link_ok, proposal?}` | `drive:read` | all roles | none |
| `drive.propose` | `{action: goto\|stand_sit, x?, y?, reason}` | `{proposal_id, state: awaiting_confirmation\|refused, why}` | `drive:propose` | station, medic, staff; an agent only when staff grant it | `drive.proposed` |
| `drive.proposal` | `{proposal_id}` | `{state: awaiting_confirmation\|confirmed\|running\|done\|cancelled\|refused\|expired, why}` | `drive:read` | all roles | none |
| `drive.stop` | none | `{sent: bool}` | `drive:stop` | station, medic, staff; an agent only when staff grant it | `drive.stopped` |

What does not exist, on any face: a velocity tool, a "drive for N seconds" tool, and a confirm tool for tokens. Confirmation is a press on the operator page by the person who owns the robot at that moment. An agent token cannot hold `drive:confirm`.

The gate (deterministic, in `src/medbot/hub/builtin/drive.py` when built):

1. The caller's role and scope allow the action, and the token has a grant for this robot.
2. Nobody else owns the robot (the page's driver, or a walk by itself).
3. The action is in the list: `goto` (a point on the map, with the nav follower's limits: 0.3 m/s at most, `docs/PLAN.md` §3a) or `stand_sit` (refused while walking, at most once in 8 s).
4. A person confirms on the page within 30 s, else the proposal expires.
5. While it runs: any key, STOP, a closed tab, a lost link or a stale position ends it (`Driver.engage`, `nav.follower`). It never starts again by itself.
6. The answer says "done" only on the follower's own report, never because a command was sent.

STOP never waits for the hub. `drive.stop` is one more way to send a stop, not the way.

### 6.8 `reason` (plugin `medbot-reason`, Gemini, #21, design only)

Provider interface:

```python
class ReasonProvider(Protocol):
    model: str; prompt_version: str
    def draft(self, turn: Turn, frames: list[FrameRef], events: list[Envelope], facts: list[Claim]) -> Draft: ...
    def handoff(self, mission_events: list[Envelope], facts: list[Claim]) -> Brief: ...
```

| Tool | Input | Output | Scope | Event |
|---|---|---|---|---|
| `reason.draft` | `{turn_id, frame_ids?, event_ids?, claim_ids?}` | `{reply, draft_intent?, observations, source_ids, unknowns, requested_observation?, model, prompt_version, source}` | `reason:ask` | `reason.drafted` |
| `reason.handoff` | `{mission_id}` | `{brief, source_ids, unknowns, approved: false}` | `reason:ask` | `reason.handoff_drafted` |

- `draft_intent` is text for the drive gate as a proposal. It never moves anything.
- The server checks every id in `source_ids` against the record.
- Stand-in: a fixed, labelled draft ("model unavailable: here are the source records"). The manual handoff is the source records themselves.
- Terms: Google's Gemini API terms restrict clinical practice and medical advice. The drill is fictional and staged. A draft is never a diagnosis or a treatment.

### 6.9 `voice` (plugin `medbot-voice`, Gradium, #19, design only)

Three channels with different trust. Each transcript carries its channel.

| Tool | Input | Output | Scope | Event |
|---|---|---|---|---|
| `voice.transcribe` | `{channel: station\|scene\|medic, audio_ref, final: bool}` | `{turn_id, text, final, channel}` | `voice:listen` | `voice.turn_finalized` (text id only, no audio) |
| `voice.speak` | `{channel, text, notice: "AI voice"}` | `{played: bool, caption}` | `voice:speak` | `voice.spoken` |

- Only a final turn from the `station` channel, with the physical enable held, can become a proposal. A `scene` turn never can. A partial turn never can.
- Stand-in: text in and out (typed transcript, on-screen captions).
- Terms: Gradium's terms (§3.4) restrict emergency healthcare and emergency services. Staged, non-emergency role-play only. Check the provider's retention settings before any privacy claim.

### 6.10 `research` (plugin `medbot-research`, Tavily, #20, stand-in in this repo)

Provider interface:

```python
class ResearchProvider(Protocol):
    source: Literal["live", "fixture"]
    def venue(self, q: VenueQuery) -> Brief: ...
```

| Tool | Input | Output | Scope | Event |
|---|---|---|---|---|
| `research.venue` | `{venue, locality, date, topics?: [program, access, layout, notices]}` | `{source: live\|fixture, venue, claims: [{text, url, passage, published_at?, retrieved_at, status: reported\|conflicting\|unknown}], unknowns, retrieved_at}` | `research:query` | `research.brief_made` (venue and counts; no patient data) |

- No patient details and no exact live coordinates go to a third-party search.
- Stand-in: a fixture venue with a dated event and a named room. Every answer says `"source": "fixture"`.
- Not verified against the real Tavily service.

### 6.11 `access` (plugin `medbot-access`, Vonage, #17, design only)

The grant model (section 8) is in the hub core. This plugin adds the second factor that issues medic grants.

| Tool / route | Input | Output | Scope | Event |
|---|---|---|---|---|
| `POST /api/v1/access/login/start` (HTTP only) | `{medic, password}` | `{challenge_id, expires_at}` | none | `access.login_started` |
| `POST /api/v1/access/login/check` (HTTP only) | `{challenge_id, code}` | a session token, app scopes only, no robot | none | `access.login_ok` or `access.login_refused` |
| `POST /api/v1/access/connect/start`, `.../check` (HTTP only) | `{robot_id}`, then `{challenge_id, code}` | a short grant for that robot only | `access:connect` | `access.granted` |
| `access.whoami` | none | `{role, scopes, robots, expires_at}` | none | none |

- Not on MCP: login and codes. Voice and agents cannot complete a code for a person.
- Unavailable (no Vonage, no internet): remote access stays locked. Local station control and STOP still work.
- Never in events, logs or answers: codes, phone numbers, passwords.

### 6.12 `security` (plugin `medbot-security`, Aikido, #16, partly)

| Tool | Input | Output | Scope | Event |
|---|---|---|---|---|
| `security.scan_state` | `{sha?}` | `{source: live\|unavailable, sha, scope: diff\|full, status, counts: {category: {severity: n}}, scanned_at, report_url?}` | `security:read` | none |

Stand-in: the result of the last `security.yml` run on that SHA, from GitHub. "Scan unavailable" is a valid, explicit answer. This capability matters to staff, not to a mission.

## 7. The event envelope

Everything that happens is one event. Start: #18's field list.

| Field | Type | Meaning |
|---|---|---|
| `schema` | `"medbot.event/1"` | The envelope's version. |
| `event_id` | str | `ev_` + a 26-character ULID: unique, time-sorted, made on the laptop. The key for de-duplication. |
| `seq` | int | The local log's line number. Local only. |
| `mission_id` | str | From `hub.toml`, else the name of the panel's mission folder for the map. |
| `robot_id` | str | A logical name (`robot-a`). |
| `kind` | str | `<family>.<verb>`, e.g. `research.brief_made`. |
| `actor` | `{role, id}` | `role`: station, medic, agent, staff, system. `id`: the token id (`tok_<id>`), pseudonymous. Never a name. |
| `source` | `{face, session, seq}` | `face`: python, http, mcp, page, robot. `seq` counts within the session. |
| `correlation_id` | str or null | Ties a proposal to its confirmation, a turn to its draft. |
| `revision` | int or null | The version of a thing that changes (an assignment). Latest state = highest revision, never upload order. |
| `observed_at` | RFC 3339, UTC, ms | When it happened. |
| `recorded_at` | RFC 3339, UTC | When the laptop wrote it. |
| `received_at` | RFC 3339 or null | When ClickHouse got it. Set by ClickHouse. |
| `outcome` | ok, refused, failed, unavailable, or null | Bounded. |
| `run` | stand_in, staged_hardware, replay, unknown | From `hub.toml`. `unknown` only for old lines. |
| `versions` | `{software, model?, prompt?}` | The medbot version, and a model's id and prompt version when one made the event. |
| `data` | object, ≤ 8 kB | The family's own fields. No secrets, raw audio, photos, patient notes, codes or precise GPS. |

One example per family (`data` only; the envelope fields are as above):

| Family | Example `kind` | `data` |
|---|---|---|
| mission | `mission.started` | `{"map": "room", "incidents": 3}` |
| access | `access.token_used` | `{"token_id": "<token id>", "role": "agent", "face": "mcp"}` |
| access | `access.granted` | `{"robot": "robot-a", "until": "2026-11-28T17:00:00Z", "via": "vonage"}` |
| drive | `drive.proposed` | `{"proposal_id": "<proposal id>", "action": "goto", "x": 3.2, "y": -1.5, "reason": "show the room sign"}` |
| drive | `drive.stopped` | `{"by": "drive.stop", "sent": true}` |
| link | `link.silent` | `{"after_ms": 500}` (from #14, task 8) |
| incident | `incident.created` | the incident, as the panel writes it today |
| note | `note.added` | `{"text": "Door B is locked"}` |
| observation | `observation.requested` | `{"ask": "Show the room sign from a safe position", "why": "the room is not known"}` |
| research | `research.brief_made` | `{"venue": "Fixture Hall", "claims": 4, "source": "fixture"}` |
| reason | `reason.drafted` | `{"turn_id": "t_7", "source_ids": ["<event id>"], "unknowns": 2}` |
| voice | `voice.turn_finalized` | `{"turn_id": "t_7", "channel": "scene", "chars": 42}` |
| assess | `assess.reported` | `{"report_id": "r_3", "findings": 6, "cannot_tell": 2}` |

Review labels (#18: supported, corrected, missed, unknown) are not events. They go to a separate table with the target `event_id`, the rubric version and the evidence reference.

### In the JSONL log today

The panel's log line stays `{"seq", "ts", "kind", "data"}`, so the panel and `/api/events` do not change. The hub writes its envelope into `data`:

```json
{"seq":42,"ts":"2026-11-28T15:02:11Z","kind":"note.added",
 "data":{"event":{"schema":"medbot.event/1","event_id":"<event id>","mission_id":"m-20261128-k3f9","robot_id":"robot-a",
                  "kind":"note.added","actor":{"role":"agent","id":"<token id>"},"source":{"face":"mcp","session":"s_4f1c","seq":3},
                  "correlation_id":null,"revision":null,"observed_at":"2026-11-28T15:02:11.204Z","outcome":"ok",
                  "run":"stand_in","versions":{"software":"0.1.0"},"data":{"text":"Door B is locked"}}}}
```

Reading back, `ts` becomes `recorded_at` and `seq` stays `seq`. A line the hub did not write (`incident.*`, `mission.started`, the twin's) is read as an envelope with `event_id` `local-<seq>`, actor `system`, run `unknown`, and its `data` as it is.

### In ClickHouse later (#18)

- **Local first.** The JSONL log is the buffer and the source of truth on the laptop. The robot's wifi has no internet.
- **Upload.** A loop outside the drive loop reads events after a cursor (`<data-dir>/upload.cursor`), inserts them in batches over a second link (a USB hotspot was seen to work next to the robot's wifi), and moves the cursor only after ClickHouse confirms. Each batch has an `insert_deduplication_token` made from its first and last `event_id`.
- **Table.** `mission_events`: one column per envelope field, `data` as JSON. `ReplacingMergeTree`, `ORDER BY (mission_id, event_id)`, so a retried upload is de-duplicated on read.
- **Never replay a movement.** An event is a record, not a command. The uploader only inserts rows; nothing reads ClickHouse to move the robot.

## 8. Identity and grants

### Roles

| Role | Who | How they get access | Default scopes | May never hold |
|---|---|---|---|---|
| `station` | A volunteer at the robot's control | Physical presence: the local page on the laptop (127.0.0.1, Host/Origin guard). Later a station token, paired by staff, for one robot. | position, map, incidents, record:read, drive:read, drive:stop | access:admin |
| `medic` | A remote medic | Planned: password + Vonage code (`app_login`), then a fresh code per robot (`robot_connect`) for a short grant. | all `:read` except camera, record:append, drive:read, drive:stop, drive:propose | access:admin |
| `agent` | Somebody's software | A token that staff make with the CLI | none: it names its scopes. Read-only unless `--allow-write` | drive:confirm, anything `access:` |
| `staff` | The team | A token from the CLI | everything | none |

Teleop is not a scope. Teleop is the local page's drive socket, and it stays that way.

### Scopes

`<capability>:<level>`. The built-ins define: `position:read`, `map:read`, `record:read`, `record:append`, `incidents:read`, `incidents:write`, `assess:read`, `assess:run`, `camera:read`, `drive:read`, `drive:propose`, `drive:stop`, `drive:confirm`, `access:connect`, `access:admin`. A plugin adds its own (`research:query`). The token CLI refuses a scope that no installed plugin defines.

### Tokens

- Format: `mbh_<id>.<secret>`. `id` is 10 characters (lower case, digits), shown in lists and events as `tok_<id>`. `secret` is 32 random bytes, URL-safe base64.
- Stored: `<data-dir>/hub-tokens.json`, mode 0600. Each entry: `id`, the SHA-256 of the whole token, `role`, `scopes`, `robots`, `label`, `created_at`, `expires_at`, `revoked`. The token itself is printed once and kept nowhere.
- Checked: on every request, by id, with a constant-time compare. Expired or revoked: 401.
- Life: 8 h for an agent, 12 h for others by default; 30 days at most.
- Robots: a token lists the robots it may touch. A tool marked `robot` needs this hub's `robot_id` in that list.
- Read-only by default: a scope whose level changes something (`append`, `write`, `propose`, `stop`, `confirm`, `run`, `connect`, `admin`, `speak`) is refused for an agent unless the CLI gets `--allow-write`. `research:query` and `reason:ask` are reads.

Over MCP streamable HTTP and HTTP the token is `Authorization: Bearer mbh_...`. Over stdio there is no header: `medbot-mcp` reads `MEDBOT_HUB_TOKEN` and calls the running medbot's HTTP face with it, so every check happens in one place.

### Worked example: an outside agent that may only research and read the record

```bash
uv run medbot hub token create --role agent --scope research:query --scope record:read \
    --label "partner triage agent" --ttl 8h
# prints the token once, then its id, its end time and its robots
```

The agent's author connects:

```json
{"mcpServers": {"medbot": {"type": "http", "url": "http://127.0.0.1:8000/mcp/",
                            "headers": {"Authorization": "Bearer <token>"}}}}
```

What happens:

1. `tools/list` shows every enabled tool, each with the scope it needs in its description. The agent calls `hub_plugins` and sees its own scopes.
2. `research_venue` works. The answer says `"source": "fixture"` until a Tavily key is set.
3. `record_events` works.
4. `position_get` answers an error: "needs scope position:read". No position leaves the laptop.
5. `record_append` answers an error: "needs scope record:append".
6. The first call writes `access.token_used` with the token's id. Each `research.brief_made` names the same actor.
7. `uv run medbot hub token revoke <id>` ends it at the next request.

Today medbot listens on 127.0.0.1 only, so an agent on another machine cannot reach it. Remote agents need what #17 step 5 designs: an authenticated, encrypted gateway that the laptop opens outward, and TLS. Not built.

## 9. Degrade, do not fail

- Every plugin's `check` answers `live`, `stand_in`, `unavailable` or `not_wired`, with a reason a person can act on ("TAVILY_API_KEY is not set").
- Every answer carries its `state` or `source`. A fixture always says `fixture`. The page and agents must show it.
- A missing partner service picks the stand-in or the manual path. It never blocks local control or STOP.
- A plugin that fails at start is listed as failed. The others start.

## 10. Secrets

- Keys come from the environment, then from the macOS keychain (`security find-generic-password -s <name>`), by the name the manifest declares. A plugin can read only the names it declared.
- Never in events, logs, tool answers, `hub.toml`, the repo or the `/hub` page. `medbot hub doctor` says "set" or "not set", never the value.
- Tokens are stored hashed.

## 11. How to add a capability

1. Run `uv run medbot hub new <name>`. It writes `plugins/medbot-<name>/`.
2. Write the provider interface: a `Protocol` with the methods your service needs.
3. Write the stand-in first: local, deterministic, every answer labelled `stand_in` or `fixture`.
4. Declare the tools: input and output models, one scope each, and the events each writes.
5. Write `start`: pick the partner provider when its secret is set, else the stand-in. Write `check`.
6. Run the plugin's own test with medbot's helper, `medbot.hub.testing.run_tool(plugin, "<name>.<verb>", {...})`: no server, no network. `uv run pytest plugins/medbot-<name>/tests` once it is installed.
7. Install and enable it: the three commands in section 2.
8. Run medbot's tests: `tests/test_hub_faces.py` checks every enabled tool on all three faces.
9. Add the partner provider. Read its key with `ctx.secret`. Say in its README what was not verified against the real service.

Example values in code, tests and docs are placeholders (`<token>`, `<token id>`), never a real-looking key or token: CI's gitleaks job scans every branch and its history. Run `gitleaks git --redact --no-banner .` before every push.

## 12. How Kimoworwa's six designs plug in

| Issue | Package | Manifest sketch | What its author implements | What the hub already gives |
|---|---|---|---|---|
| #16 Aikido | `medbot-security` | scopes `security:read`; tool `security.scan_state`; secrets `AIKIDO_CLIENT_ID`, `AIKIDO_CLIENT_SECRET`; no events | The Aikido API client (scan state per SHA), the stand-in from `security.yml`'s result. The CI side (per-SHA scans, release gate) stays in GitHub, outside the hub. | The read face for agents and the page, the "unavailable" state. |
| #17 Vonage | `medbot-access` | scopes `access:connect`; HTTP routes `login/start`, `login/check`, `connect/start`, `connect/check`; tool `access.whoami`; events `access.login_*`, `access.granted`, `access.revoked`; secrets `VONAGE_API_KEY`, `VONAGE_API_SECRET` | Verify v2 calls, challenge binding (medic, session, robot, purpose, expiry), rate limits. Built-in privilege: it may issue grants, so it ships inside medbot or is reviewed like the hub. | Tokens, roles, scopes, robot grants, revocation, the events. Guarding `/ws/drive` and media with a grant is a change to `app.py` that follows. |
| #18 ClickHouse | inside the built-in `record` (an uploader) | setting `clickhouse_url`; secrets `CLICKHOUSE_USER`, `CLICKHOUSE_PASSWORD`; event `record.uploaded` | The uploader loop, the table, the latest-state and timeline queries, the review table. | The envelope, the local log, `event_id`s for de-duplication, `record.events` for agents. |
| #19 Gradium | `medbot-voice` | scopes `voice:listen`, `voice:speak`; tools `voice.transcribe`, `voice.speak`; events `voice.turn_finalized`, `voice.spoken`; secret `GRADIUM_API_KEY` | Streaming STT and TTS, turn-taking, the AI-voice notice, the channel tag. The audio path from the phone on the robot (`phone/`) is separate work. | The channel rule into the drive gate (only station, final, enable held), events, scopes. |
| #20 Tavily | `medbot-research` (in this repo, stand-in) | scope `research:query`; tool `research.venue`; event `research.brief_made`; secret `TAVILY_API_KEY` | The Tavily client (Search, Map, Extract), claim status, caching with times. | The package, the stand-in, the faces, the event. |
| #21 Gemini | `medbot-reason` | scope `reason:ask`; tools `reason.draft`, `reason.handoff`; events `reason.drafted`, `reason.handoff_drafted`; secret `GEMINI_API_KEY` | Structured output, id checks, the case card, the handoff. Reuse `assess/`'s Gemini provider for the call. | Events and claims to cite, `drive.propose` for `draft_intent`, the labelled stand-in. |

## 13. Build order, and what is real

| Step | What | State |
|---|---|---|
| 1 | Hub core: plugin registry, manifests, envelope, tokens, three faces; built-ins `hub`, `position`, `map`, `record`, `incidents`; `assess`, `camera` declared not wired; `drive` declared, proposal only | **real**, on the laptop (this PR) |
| 2 | `plugins/medbot-research`: the install path, fixture stand-in only | **real**, on the laptop (this PR) |
| 3 | ClickHouse uploader (#18) | design |
| 4 | Vonage login and robot grants (#17); grants guard the drive socket and media | design |
| 5 | Drive gate: `drive.propose` with confirmation on the page | design |
| 6 | Gradium (#19), Gemini (#21) | design |
| 7 | `assess` and `camera` wired | design |
| 8 | A remote gateway for agents on other machines | design |

### What was checked (2026-11-28, on the laptop)

- **Tests.** `tests/test_hub.py` (registry rules, broken plugins, grants, tokens, the envelope through the store, config, the CLI, `hub new`) and `tests/test_hub_faces.py` (a real medbot under uvicorn on 127.0.0.1: OpenAPI, the MCP tool list and the registry agree field by field; the three faces give the same answers; a research-only token is refused position on HTTP, MCP and the resource; a real MCP client over streamable HTTP and over stdio through `medbot-mcp`). `plugins/medbot-research/tests` runs the plugin alone.
- **By hand.** medbot on 127.0.0.1:8040. `medbot hub list` before and after `uv pip install -e plugins/medbot-research`; enable; restart; an MCP client listed `research_venue` and got a brief with `"source": "fixture"`. A package with an import error and one with a `drive.go` tool: medbot started, both were listed as failed with the reason, the other plugins answered. The `/hub` page at 1280 and 390 px wide.

### What is not checked

- Anything on Cerber. The hub reads what medbot already has and never sends to the robot.
- Any partner service: Tavily, Gemini, Gradium, Vonage, ClickHouse, Aikido.
- An agent on another machine: medbot listens on 127.0.0.1 only.
- A real MCP host application (Claude Desktop or another). The client used was the SDK's own `Client`.

### Limits to know

- The tool list is fixed when medbot starts. Enable or install a plugin, then restart medbot.
- `uv sync` removes a package installed with `uv pip install -e`. Install it again after a sync, or add it to the project with `uv add --editable`.
- `medbot-mcp` reads `hub.toml` in its own `--data-dir` to know which tools to offer. Give it the same folder as the running medbot.
- The MCP tool list shows every enabled tool, also those the token may not call: an agent sees what exists, and a call without the scope is refused with the scope it needs.
- `access.token_used` is written once per token and face for each medbot run. There is no event for a medbot start: the log is the panel's too.

Coming on other branches, not depended on here: a restyled drive page; PR #23 (walk back after a lost link). The robot's odometry is on `main` and not yet a provider of `position`.

## 14. Differences

Where this design differs from SIDE_CHALLENGES.md, an issue, or the coordinator's brief, and why.

- **ClickHouse is a copy, not a replacement.** The guide says ClickHouse can take `Store`'s place by giving its six methods. Here the JSONL log stays the local source of truth and ClickHouse gets an upload. Why: the robot's wifi has no internet, so the laptop must keep working with the cloud gone.
- **IDs come before Vonage.** The guide orders ClickHouse after Vonage, for the robot, mission and actor ids. The hub fixes those ids now (`hub.toml`, token ids), so #18 can start before #17.
- **Outside agents are a role.** The guide has volunteers, medics and staff, and #18 mentions "authorized agents". Here `agent` is a role with read-only defaults and no way to confirm a movement.
- **Voice steering is a proposal.** #19 applies a volunteer's spoken intent under local ownership. Here it goes through the same drive gate, with the held physical enable as the confirmation. Same effect, one gate.
- **`access` is two things.** The brief lists it as a capability. The grant model is the hub's core (it guards every call). The Vonage part is a plugin that issues grants. That plugin has power no other plugin has, so it is reviewed like the hub.
- **`security` is for staff, not missions.** Aikido scans the repo. Its plugin only reads scan state; the per-commit checks of #16 stay in CI.
- **Plugins are trusted code.** The brief asks for isolation. In-process Python cannot be sandboxed: the hub enforces its rules on honest plugins, and review decides what gets installed.
- **Remote agents are not reachable yet.** The brief asks for "someone's agents". Today that means agents on this laptop, because medbot listens on 127.0.0.1. Remote access waits for #17's gateway.
