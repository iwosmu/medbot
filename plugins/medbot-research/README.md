# medbot-research

Venue research with citations for medbot's hub: Kimoworwa's Tavily design (#20, `docs/SIDE_CHALLENGES.md` §5) as a plugin. See `docs/ARCHITECTURE.md` §2 and §6.10.

```bash
uv pip install -e plugins/medbot-research   # into medbot's environment
uv run medbot hub enable research
uv run medbot hub doctor
```

Restart medbot. The tool `research.venue` (MCP `research_venue`, HTTP `POST /api/v1/research/venue`) needs the scope `research:query`.

- **Today: a fixture.** `fixture_venue.json` holds a made-up venue ("Fixture Hall", links on example.org). Every answer says `"source": "fixture"`. Any other venue answers "unknown", never an invented brief.
- **The Tavily client is not built.** It goes in `TavilyProvider`. It reads `TAVILY_API_KEY` from the environment or the keychain through `ctx.secret`, never from a file. Nothing here was checked against Tavily.
- **Never sent to a search:** patient details and exact live coordinates. A query with coordinates is refused.
- `uv sync` removes a package installed with `uv pip`: install it again after a sync.

Tests: `uv run pytest plugins/medbot-research/tests` (with the plugin installed).
