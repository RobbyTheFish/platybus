"""MkDocs hooks for the Platybus docs site (wired in ``mkdocs.yml``).

The docs are written to read well on GitHub, where a link to a directory (``adr/``) opens
its ``README.md``. MkDocs does not resolve such links, so rewrite them to the README.
"""

from __future__ import annotations

import posixpath
import re
from typing import Any

_DIR_LINK = re.compile(
    r"\]\((?P<target>(?![a-z][a-z0-9+.-]*:|/|#)[^)\s#]+/)(?P<anchor>#[^)\s]*)?\)"
)


def on_page_markdown(markdown: str, page: Any, config: Any, files: Any) -> str:
    base = posixpath.dirname(page.file.src_uri)

    def rewrite(match: re.Match[str]) -> str:
        target = match.group("target")
        readme = posixpath.normpath(posixpath.join(base, target, "README.md"))
        if files.get_file_from_path(readme) is None:
            return match.group(0)
        return f"]({target}README.md{match.group('anchor') or ''})"

    return _DIR_LINK.sub(rewrite, markdown)
