"""把 Obsidian 的双链和图片嵌入转换成 MkDocs 可解析的标准 Markdown。

- 跳过围栏代码块与行内代码，示例文本不会被误转换
- 图片嵌入 ![[path|229]] 按源文件相对路径解析，输出带 width/height 的标准图片
- 笔记双链 [[note#heading|alias]] 解析为指向目标页面的相对链接
"""

from __future__ import annotations

import logging
import os
import re
import urllib.parse
from pathlib import Path

import mkdocs.plugins

log = logging.getLogger("mkdocs.hooks.obsidian")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".bmp"}
EMBED_RE = re.compile(r"!\[\[([^\[\]]+?)\]\]")
WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\[\]]+?)\]\]")
SIZE_RE = re.compile(r"^(\d+)(?:x(\d+))?$")
FENCE_RE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+[^`]*?`+)")


def _segments(text: str):
    fence_char = ""
    fence_len = 0
    for line in text.splitlines(keepends=True):
        match = FENCE_RE.match(line)
        if fence_char:
            stripped = line.strip()
            if (
                stripped.startswith(fence_char * fence_len)
                and stripped.strip(fence_char) == ""
            ):
                fence_char = ""
                fence_len = 0
            yield True, line
            continue
        if match:
            fence_char = match.group("fence")[0]
            fence_len = len(match.group("fence"))
            yield True, line
            continue
        for part in INLINE_CODE_RE.split(line):
            if part:
                yield bool(INLINE_CODE_RE.fullmatch(part)), part


def _transform_outside_code(text: str, transform) -> str:
    return "".join(
        segment if is_code else transform(segment)
        for is_code, segment in _segments(text)
    )


def _anchor(title: str) -> str:
    title = re.sub(r"[^\w\u4e00-\u9fff\- ]", "", title.strip().lower())
    return re.sub(r" +", "-", title)


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


class _Resolver:
    def __init__(self, page, config, files):
        self.docs_root = Path(config["docs_dir"]).resolve()
        self.repo_root = self.docs_root.parent
        self.page_dir = Path(page.file.abs_src_path).resolve().parent
        self.media_by_name: dict[str, list[Path]] = {}
        self.pages_by_name: dict[str, list[Path]] = {}
        for file in files:
            path = (self.docs_root / file.src_uri).resolve()
            suffix = path.suffix.lower()
            if suffix in IMAGE_EXTENSIONS:
                self.media_by_name.setdefault(path.name, []).append(path)
            elif suffix == ".md":
                self.pages_by_name.setdefault(path.name, []).append(path)
                self.pages_by_name.setdefault(path.stem, []).append(path)

    def _candidate_paths(self, raw: str, base: Path):
        if raw.startswith("/"):
            return [self.docs_root / raw.lstrip("/")]
        candidates = [base / raw, self.docs_root / raw]
        if raw.startswith("docs/"):
            candidates.append(self.repo_root / raw)
        return [Path(os.path.normpath(str(c))) for c in candidates]

    def _resolve_media(self, target: str) -> Path | None:
        raw = urllib.parse.unquote(target.strip())
        for candidate in self._candidate_paths(raw, self.page_dir):
            if candidate.is_file() and _within(candidate, self.docs_root):
                return candidate
        matches = self.media_by_name.get(Path(raw).name, [])
        if len(matches) == 1:
            return matches[0]
        return None

    def _resolve_page(self, target: str) -> Path | None:
        raw = urllib.parse.unquote(target.strip())
        names = [raw]
        if not raw.lower().endswith(".md"):
            names.append(raw + ".md")
        for name in names:
            for candidate in self._candidate_paths(name, self.page_dir):
                if candidate.is_file() and _within(candidate, self.docs_root):
                    return candidate
        matches = self.pages_by_name.get(Path(raw).name) or self.pages_by_name.get(raw)
        if matches and len(matches) == 1:
            return matches[0]
        return None

    def _rel(self, target: Path) -> str:
        return os.path.relpath(target, self.page_dir).replace(os.sep, "/")

    def embed(self, inner: str, original: str) -> str:
        parts = inner.split("|")
        target = parts[0].strip()
        width = height = ""
        alias = ""
        for index, part in enumerate(parts[1:], 1):
            value = part.strip()
            size = SIZE_RE.match(value)
            if size and index == len(parts) - 1:
                width = size.group(1)
                height = size.group(2) or ""
            elif not alias:
                alias = value

        if Path(target).suffix.lower() not in IMAGE_EXTENSIONS:
            return original
        asset = self._resolve_media(target)
        if asset is None:
            log.warning(f"未找到图片嵌入目标: {target}")
            return original

        alt = (alias or asset.name).replace("]", r"\]")
        markdown = f"![{alt}](<{self._rel(asset)}>)"
        attrs = []
        if width:
            attrs.append(f'width="{width}"')
        if height:
            attrs.append(f'height="{height}"')
        if attrs:
            markdown += "{ " + " ".join(attrs) + " }"
        return markdown

    def wikilink(self, inner: str, original: str) -> str:
        target_part, _, alias = inner.partition("|")
        target, _, heading = target_part.partition("#")
        target = target.strip()
        heading = heading.strip()
        alias = alias.strip()

        if not target:
            label = alias or heading
            return f"[{label}](#{_anchor(heading)})"

        page = self._resolve_page(target)
        if page is None:
            log.warning(f"未找到双链目标: {target}")
            return original

        rel = self._rel(page)
        if heading:
            rel += "#" + _anchor(heading)
        label = alias or (target + (f"#{heading}" if heading else ""))
        return f"[{label}](<{rel}>)"


@mkdocs.plugins.event_priority(100)
def on_page_markdown(markdown, page, config, files):
    resolver = _Resolver(page, config, files)

    def transform(segment: str) -> str:
        segment = EMBED_RE.sub(lambda m: resolver.embed(m.group(1), m.group(0)), segment)
        return WIKILINK_RE.sub(lambda m: resolver.wikilink(m.group(1), m.group(0)), segment)

    return _transform_outside_code(markdown, transform)
