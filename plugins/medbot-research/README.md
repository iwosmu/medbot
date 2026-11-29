# medbot-research

The Hub tool `research.venue` runs a fresh Tavily search on each call. Supply a public venue, town or district, calendar date and any of the topics `program`, `access`, `layout` and `notices`. The response includes cited source passages, publication dates when provided, retrieval time and gaps in the evidence. Dated organizer entries receive a separate verification check for supported venues.

Install the package into the MedBot environment and enable it for the station.

```sh
uv pip install -e plugins/medbot-research
uv run --no-sync medbot hub enable research
uv run --no-sync medbot hub doctor
```

Set `TAVILY_API_KEY` in the station environment or its Hub keychain and restart MedBot. The tool uses the `research:query` scope across Python, MCP (`research_venue`) and HTTP (`POST /api/v1/research/venue`). A missing credential or provider outage yields an unavailable error. The plugin setting `max_results` bounds the number of claims.

Enter public place names only. Keep personal details, phone numbers and live coordinates out of venue queries. The mission log records the venue and result counts.

Run the offline tests with `PYTHONPATH=plugins/medbot-research/src uv run pytest plugins/medbot-research/tests`.
