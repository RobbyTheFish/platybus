"""Platybus plugin: sample datasets."""

from platybus.plugins import Plugin

plugin = Plugin(name="samples", kind="datasets", title="Sample datasets", datasets=())

__all__ = ["plugin"]
