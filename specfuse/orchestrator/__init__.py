"""Specfuse orchestrator: initiative coordination drivers."""

# Aliased: `specfuse.orchestrator.resources` is the shared-execution-resources module (#209).
from importlib import resources as _resources

__version__ = "0.15.0"


def ownership_fragment():
    """Return the filesystem path to the packaged ownership-manifest fragment."""
    return _resources.files("specfuse.orchestrator").joinpath("orchestrator.ownership.yaml")
