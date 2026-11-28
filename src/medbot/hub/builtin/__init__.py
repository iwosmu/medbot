"""medbot's own plugins. They register through the same entry-point group as any side project
(pyproject.toml, [project.entry-points."medbot.capabilities"]), so they are the reference plugins.

Only these get ctx.services: the phone listener, the floor map, the store, and the hub.
"""
