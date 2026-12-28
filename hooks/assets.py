"""构建期资源优化：

1. 只打包当前正式页面、样式与配置实际引用的图片，草稿箱引用的图片不进入站点
2. 给正文图片补充 loading="lazy" 与 decoding="async"
"""

from __future__ import annotations

import logging
import os
import re
import urllib.parse
from pathlib import Path

import mkdocs.plugins

log = logging.getLogger("mkdocs.hooks.assets")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".bmp"}
TEXT_EXTENSIONS = {".md", ".css", ".js", ".html", ".xml", ".json", ".txt"}
IMG_TAG_RE = re.compile(r"<img\b", re.IGNORECASE)


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _variants(name: str):
    return {
        name,
        urllib.parse.quote(name),
        urllib.parse.quote_plus(name),
        name.replace(" ", "%20"),
    }


def on_files(files, config):
    docs_root = Path(config["docs_dir"]).resolve()
    corpus_parts = []

    config_path = Path(config.get("config_file_path") or "mkdocs.yml").resolve()
    if config_path.is_file():
        corpus_parts.append(_read_text(config_path))

    for file in files:
        if file.is_documentation_page():
            if file.inclusion.is_included():
                corpus_parts.append(_read_text(Path(file.abs_src_path)))
        elif Path(file.src_uri).suffix.lower() in TEXT_EXTENSIONS:
            corpus_parts.append(_read_text(Path(file.abs_src_path)))

    corpus = "\n".join(corpus_parts)
    removed = []
    for file in list(files):
        if Path(file.src_uri).suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        name = Path(file.src_uri).name
        if not any(variant in corpus for variant in _variants(name)):
            files.remove(file)
            removed.append(file)

    if removed:
        size = sum(
            os.path.getsize(file.abs_src_path)
            for file in removed
            if os.path.isfile(file.abs_src_path)
        )
        log.info(
            f"跳过 {len(removed)} 个未被正式页面引用的图片 ({size / 1048576:.1f} MB)"
        )
    return files


def on_page_content(html, page, config, files):
    html = re.sub(
        r'<img\b(?![^>]*\bloading=)',
        '<img loading="lazy"',
        html,
        flags=re.IGNORECASE,
    )
    html = re.sub(
        r'<img\b(?![^>]*\bdecoding=)',
        '<img decoding="async"',
        html,
        flags=re.IGNORECASE,
    )
    return html
