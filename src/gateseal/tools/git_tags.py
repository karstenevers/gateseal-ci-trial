"""The releases of a repository on GitHub, as its Git tags name them.

tag is a definition's tag pattern, which holds {version} once.
"""

import re

from gateseal.tools.model import Upstream


def released(upstream: Upstream, repository: str, tag: str) -> list[str]:
    """Return what stands for {version} in each tag that fits the pattern."""
    fits = re.compile(re.escape(tag).replace(re.escape("{version}"), "(.*)"))
    names = upstream.tags(repository)
    return [found[1] for name in names if (found := fits.fullmatch(name))]


def release_notes_url(repository: str, tag: str, version: str) -> str:
    """Return the URL of version's release page."""
    return f"{repository}/releases/tag/{tag.replace('{version}', version)}"
