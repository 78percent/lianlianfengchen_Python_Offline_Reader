#!/usr/bin/env python3
"""
Reusable Yuque Knowledge Base -> Offline Multi-Doc HTML Reader Exporter.

Usage:
    python yuque_exporter.py <yuque_doc_or_book_url> [--group "Python进阶"] [--out "./output"]
"""

import argparse
import hashlib
import html
import json
import os
import re
import ssl
import urllib.parse
import urllib.request
from pathlib import Path

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
}

PY_KEYWORDS = {
    "False", "None", "True", "and", "as", "assert", "async", "await",
    "break", "class", "continue", "def", "del", "elif", "else", "except",
    "finally", "for", "from", "global", "if", "import", "in", "is",
    "lambda", "nonlocal", "not", "or", "pass", "raise", "return", "try",
    "while", "with", "yield",
}
PY_BUILTINS = {
    "print", "len", "range", "Exception", "int", "str", "float", "list",
    "dict", "set", "tuple", "bool", "type", "isinstance", "super", "open",
}

TOKEN_RE = re.compile(
    r"(?P<triple>'''[\s\S]*?'''|\"\"\"[\s\S]*?\"\"\")"
    r"|(?P<comment>(?:#|//)[^\n]*)"
    r"|(?P<string>[fFrRuUbB]?(?:'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"))"
    r"|(?P<decorator>@[A-Za-z_][A-Za-z0-9_.]*)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<ident>\b[A-Za-z_][A-Za-z0-9_]*\b)"
)


def highlight_code(code: str, lang: str) -> str:
    if lang not in ("python", "javascript", "json", "bash", "sql", "http"):
        return html.escape(code)
    out = []
    pos = 0
    for m in TOKEN_RE.finditer(code):
        if m.start() > pos:
            out.append(html.escape(code[pos:m.start()]))
        kind = m.lastgroup
        val = html.escape(m.group())
        if kind in ("triple", "string"):
            out.append(f'<span class="tok-str">{val}</span>')
        elif kind == "comment":
            out.append(f'<span class="tok-cmt">{val}</span>')
        elif kind == "decorator":
            out.append(f'<span class="tok-dec">{val}</span>')
        elif kind == "number":
            out.append(f'<span class="tok-num">{val}</span>')
        elif kind == "ident":
            raw = m.group()
            if raw in PY_KEYWORDS:
                out.append(f'<span class="tok-kw">{val}</span>')
            elif raw in PY_BUILTINS:
                out.append(f'<span class="tok-bi">{val}</span>')
            else:
                out.append(val)
        pos = m.end()
    if pos < len(code):
        out.append(html.escape(code[pos:]))
    return "".join(out)


def http_get_bytes(url: str, referer: str = "") -> bytes:
    hdrs = dict(HEADERS)
    if referer:
        hdrs["Referer"] = referer
    req = urllib.request.Request(url, headers=hdrs)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx, timeout=25) as resp:
        return resp.read()


def fetch_book_context(url: str):
    raw_html = http_get_bytes(url).decode("utf-8", "ignore")
    m = re.search(r'window\.appData\s*=\s*JSON\.parse\(decodeURIComponent\("([^"]+)"\)\)', raw_html)
    if not m:
        raise RuntimeError(f"Could not find window.appData in {url}")
    app_data = json.loads(urllib.parse.unquote(m.group(1)))
    book = app_data.get("book", {})
    return app_data, book


def select_docs_from_toc(toc: list, group_name: str | None) -> list:
    if not group_name:
        return [
            {"title": t["title"], "slug": t["url"]}
            for t in toc
            if t.get("type") == "DOC" and t.get("url")
        ]
    in_group = False
    docs = []
    for t in toc:
        if t.get("type") == "TITLE" and t.get("title") == group_name:
            in_group = True
            continue
        if in_group:
            if t.get("level", 0) == 0:
                break
            if t.get("type") == "DOC" and t.get("url"):
                docs.append({"title": t["title"], "slug": t["url"]})
    return docs


def fetch_doc_detail(book_id: int, slug: str, cache_dir: Path | None = None) -> dict:
    if cache_dir:
        for p in cache_dir.glob(f"*_{slug}.json"):
            return json.loads(p.read_text(encoding="utf-8"))
    api = (
        f"https://www.yuque.com/api/docs/{slug}"
        f"?book_id={book_id}&include_contributors=true&include_like=true&include_hits=true&merge_dynamic_data=false"
    )
    return json.loads(http_get_bytes(api).decode("utf-8"))["data"]


def download_image(src: str, img_dir: Path, doc_url: str) -> str:
    if not src:
        return ""
    if src.startswith("/"):
        src = "https://www.yuque.com" + src
    if not src.startswith(("http://", "https://")):
        return ""
    parsed = urllib.parse.urlparse(src)
    safe_path = urllib.parse.quote(parsed.path, safe="/%:@-._~!$&'()*+,;=")
    safe_src = urllib.parse.urlunparse(parsed._replace(path=safe_path))
    ext = os.path.splitext(parsed.path)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"):
        ext = ".png"
    key = hashlib.md5(src.encode("utf-8")).hexdigest()[:16]
    fname = f"{key}{ext}"
    dest = img_dir / fname
    if not dest.exists() or dest.stat().st_size == 0:
        try:
            data = http_get_bytes(safe_src, referer=doc_url)
            dest.write_bytes(data)
        except Exception:
            try:
                data = http_get_bytes(safe_src)
                dest.write_bytes(data)
            except Exception as e:
                print(f"  [WARN] Failed image {src}: {e}")
                return src
    return f"assets/images/{fname}"


def lake_to_html(lake_content: str, img_dir: Path, doc_url: str):
    if not lake_content:
        return "<p>（本文暂无内容）</p>", []

    # Strip Lake doctype and meta tags
    body = re.sub(r"<!doctype\s+lake>", "", lake_content, flags=re.I)
    body = re.sub(r"<meta\b[^>]*>", "", body, flags=re.I)

    # Replace <card ...></card> blocks
    def replace_card(match):
        tag = match.group(0)
        name_m = re.search(r'name="([^"]+)"', tag)
        cname = name_m.group(1) if name_m else ""
        val_m = re.search(r'value="data:([^"]+)"', tag)
        payload = {}
        if val_m:
            try:
                payload = json.loads(urllib.parse.unquote(val_m.group(1)))
            except Exception:
                payload = {}

        if cname == "hr":
            return "<hr>"
        if cname == "codeblock":
            lang = (payload.get("mode") or "plain").lower()
            code = payload.get("code") or ""
            highlighted = highlight_code(code, lang)
            return (
                f'<div class="code-card">'
                f'<div class="code-header">'
                f'<span class="code-lang">{html.escape(lang.upper())}</span>'
                f'<button class="copy-btn" type="button" onclick="copyCode(this)">复制代码</button>'
                f'</div>'
                f'<pre><code>{highlighted}</code></pre>'
                f'</div>'
            )
        if cname == "image":
            src = payload.get("src") or ""
            alt = html.escape(payload.get("alt") or payload.get("name") or "文档配图")
            local_src = download_image(src, img_dir, doc_url)
            return (
                f'<figure class="doc-figure">'
                f'<img src="{html.escape(local_src)}" alt="{alt}" loading="lazy" onclick="openLightbox(this.src, this.alt)">'
                f'<figcaption>{alt}（点击放大）</figcaption>'
                f'</figure>'
            )
        return ""

    body = re.sub(r"<card\b[^>]*>.*?</card>", replace_card, body, flags=re.S)

    # Wrap tables for horizontal scrolling
    body = re.sub(r"<table\b", '<div class="table-wrap"><table', body)
    body = re.sub(r"</table>", "</table></div>", body)

    # Clean noisy Lake attributes while keeping structure
    body = re.sub(r'\s+data-lake-id="[^"]*"', "", body)

    # Normalize heading IDs and extract TOC outline
    toc = []
    h_idx = 0

    def fix_heading(m):
        nonlocal h_idx
        lvl = int(m.group(1))
        inner = m.group(3)
        text = re.sub(r"<[^>]+>", "", inner)
        text = html.unescape(text).strip()
        if not text:
            return ""
        h_idx += 1
        hid = f"sec-{h_idx}"
        toc.append({"level": lvl, "id": hid, "title": text})
        return f'<h{lvl} id="{hid}">{inner}</h{lvl}>'

    body = re.sub(r"<h([1-6])\b([^>]*)>(.*?)</h\1>", fix_heading, body, flags=re.S)
    return body, toc


READER_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__ · 离线阅读器</title>
<style>
:root {
  --bg: #f5f7fa;
  --surface: #ffffff;
  --surface-2: #f0f2f5;
  --text: #1f2329;
  --text-muted: #646a73;
  --border: #e5e6eb;
  --accent: #00b96b;
  --accent-soft: rgba(0, 185, 107, 0.11);
  --code-bg: #1e222a;
  --code-header: #282c34;
  --code-text: #abb2bf;
  --inline-code-bg: #eff1f4;
  --inline-code-text: #c7254e;
  --shadow: 0 4px 20px rgba(0, 0, 0, 0.05);
  --font-size: 16px;
}
html[data-theme="dark"] {
  --bg: #121417;
  --surface: #1b1e23;
  --surface-2: #242830;
  --text: #e6e8eb;
  --text-muted: #9aa0a8;
  --border: #2e333d;
  --accent: #25c97f;
  --accent-soft: rgba(37, 201, 127, 0.14);
  --code-bg: #0f1115;
  --code-header: #181b21;
  --code-text: #d4d8e0;
  --inline-code-bg: #2a2f3a;
  --inline-code-text: #ff7b9c;
  --shadow: 0 4px 24px rgba(0, 0, 0, 0.35);
}
html[data-theme="sepia"] {
  --bg: #f4ecd8;
  --surface: #fbf6e9;
  --surface-2: #efe5cc;
  --text: #3b2f22;
  --text-muted: #756553;
  --border: #e2d5b8;
  --accent: #0f8a54;
  --accent-soft: rgba(15, 138, 84, 0.1);
  --code-bg: #26231f;
  --code-header: #312d28;
  --code-text: #e6dfd3;
  --inline-code-bg: #eadfc6;
  --inline-code-text: #9e3333;
  --shadow: 0 4px 20px rgba(59, 47, 34, 0.06);
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
  font-size: var(--font-size);
  line-height: 1.75;
  transition: background 0.2s, color 0.2s;
}
#progress-bar {
  position: fixed; top: 0; left: 0; height: 3px; width: 0%;
  background: var(--accent); z-index: 1000; transition: width 0.08s linear;
}
.topbar {
  position: sticky; top: 0; z-index: 900;
  background: var(--surface); border-bottom: 1px solid var(--border);
  padding: 10px 20px; display: flex; align-items: center; justify-content: space-between; gap: 12px;
}
.topbar-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
.menu-btn {
  display: none; background: var(--surface-2); border: 1px solid var(--border);
  color: var(--text); border-radius: 6px; padding: 5px 10px; cursor: pointer; font-size: 14px;
}
.brand { font-weight: 700; font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.badge {
  font-size: 12px; padding: 2px 8px; border-radius: 999px;
  background: var(--accent-soft); color: var(--accent); font-weight: 600; white-space: nowrap;
}
.topbar-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.ctrl-btn {
  background: var(--surface-2); border: 1px solid var(--border); color: var(--text);
  border-radius: 6px; padding: 5px 10px; font-size: 13px; cursor: pointer; transition: all 0.15s;
}
.ctrl-btn:hover { border-color: var(--accent); color: var(--accent); }
.ctrl-btn.active { background: var(--accent); color: #fff; border-color: var(--accent); }
.layout {
  display: flex; max-width: 1380px; margin: 0 auto;
  padding: 24px 20px 60px; gap: 26px; align-items: flex-start;
}
.sidebar {
  width: 310px; flex-shrink: 0; position: sticky; top: 72px;
  max-height: calc(100vh - 92px); display: flex; flex-direction: column;
  background: var(--surface); border: 1px solid var(--border);
  border-radius: 12px; padding: 14px; box-shadow: var(--shadow);
}
.sidebar-tabs {
  display: grid; grid-template-columns: 1fr 1fr; gap: 6px; margin-bottom: 10px;
}
.tab-btn {
  padding: 6px 8px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--text-muted); font-size: 13px; font-weight: 600; cursor: pointer;
}
.tab-btn.active { background: var(--accent-soft); color: var(--accent); border-color: var(--accent); }
.toc-search {
  width: 100%; padding: 7px 10px; border-radius: 8px; border: 1px solid var(--border);
  background: var(--surface-2); color: var(--text); font-size: 13px; margin-bottom: 10px; outline: none;
}
.toc-search:focus { border-color: var(--accent); }
.nav-list { overflow-y: auto; display: flex; flex-direction: column; gap: 3px; }
.doc-nav-item {
  display: flex; align-items: baseline; gap: 6px; text-decoration: none;
  color: var(--text-muted); font-size: 13.5px; padding: 7px 10px; border-radius: 7px;
  line-height: 1.4; cursor: pointer; border: none; background: transparent; text-align: left; width: 100%;
}
.doc-nav-item:hover { background: var(--surface-2); color: var(--text); }
.doc-nav-item.active { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.doc-num { font-size: 11.5px; opacity: 0.7; min-width: 20px; }
.toc-item {
  display: block; text-decoration: none; color: var(--text-muted);
  font-size: 13px; padding: 5px 8px; border-radius: 6px; line-height: 1.4;
}
.toc-item:hover { background: var(--surface-2); color: var(--text); }
.toc-item.active { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
.toc-l1 { font-weight: 600; color: var(--text); margin-top: 4px; }
.toc-l2 { padding-left: 16px; }
.toc-l3 { padding-left: 28px; font-size: 12.5px; }
.toc-l4 { padding-left: 40px; font-size: 12px; }
.content-wrap {
  flex: 1; min-width: 0; background: var(--surface); border: 1px solid var(--border);
  border-radius: 14px; padding: 40px 48px; box-shadow: var(--shadow);
}
.doc-hero { border-bottom: 1px solid var(--border); padding-bottom: 20px; margin-bottom: 28px; }
.doc-hero h1 { margin: 0 0 12px; font-size: 2em; line-height: 1.3; }
.doc-meta { display: flex; flex-wrap: wrap; gap: 14px; font-size: 13.5px; color: var(--text-muted); }
article h1, article h2, article h3, article h4 { scroll-margin-top: 76px; color: var(--text); line-height: 1.4; }
article h1 { font-size: 1.65em; margin: 1.8em 0 0.7em; padding-bottom: 8px; border-bottom: 2px solid var(--border); }
article h2 { font-size: 1.35em; margin: 1.5em 0 0.6em; padding-left: 10px; border-left: 4px solid var(--accent); }
article h3 { font-size: 1.15em; margin: 1.3em 0 0.5em; }
article h4 { font-size: 1.02em; margin: 1.1em 0 0.4em; }
article p { margin: 0.75em 0; }
article ul, article ol { padding-left: 1.6em; margin: 0.75em 0; }
article li { margin: 0.3em 0; }
article hr { border: none; border-top: 1px solid var(--border); margin: 1.6em 0; }
article a { color: var(--accent); }
article code {
  font-family: "Cascadia Code", "JetBrains Mono", Consolas, "Courier New", monospace;
  font-size: 0.88em; background: var(--inline-code-bg); color: var(--inline-code-text);
  padding: 2px 6px; border-radius: 4px;
}
blockquote {
  margin: 1em 0; padding: 12px 16px; background: var(--surface-2);
  border-left: 4px solid var(--accent); border-radius: 0 8px 8px 0; color: var(--text-muted);
}
.table-wrap { overflow-x: auto; margin: 1em 0; }
table { width: 100%; border-collapse: collapse; font-size: 0.94em; }
th, td { border: 1px solid var(--border); padding: 10px 14px; text-align: left; }
th { background: var(--surface-2); font-weight: 600; }
.code-card {
  margin: 1.1em 0; border-radius: 10px; overflow: hidden;
  background: var(--code-bg); border: 1px solid rgba(255, 255, 255, 0.08);
}
.code-header {
  display: flex; justify-content: space-between; align-items: center;
  padding: 7px 14px; background: var(--code-header); font-size: 12px; color: #9da5b4;
}
.copy-btn {
  background: rgba(255, 255, 255, 0.08); border: 1px solid rgba(255, 255, 255, 0.14);
  color: #d7dae0; border-radius: 5px; padding: 3px 10px; font-size: 12px; cursor: pointer;
}
.copy-btn:hover { background: var(--accent); border-color: var(--accent); color: #fff; }
.code-card pre {
  margin: 0; padding: 14px 16px; overflow-x: auto; color: var(--code-text);
  font-family: "Cascadia Code", "JetBrains Mono", Consolas, "Courier New", monospace;
  font-size: 0.88em; line-height: 1.6;
}
.code-card pre code { background: none; color: inherit; padding: 0; font-size: inherit; }
.tok-kw { color: #c678dd; font-weight: 600; }
.tok-bi { color: #56b6c2; }
.tok-str { color: #98c379; }
.tok-cmt { color: #7f848e; font-style: italic; }
.tok-dec { color: #e5c07b; }
.tok-num { color: #d19a66; }
.doc-figure { margin: 1.4em 0; text-align: center; }
.doc-figure img {
  max-width: 100%; height: auto; border-radius: 8px; border: 1px solid var(--border);
  cursor: zoom-in; box-shadow: var(--shadow);
}
.doc-figure figcaption { margin-top: 6px; font-size: 12.5px; color: var(--text-muted); }
.pager {
  margin-top: 40px; padding-top: 20px; border-top: 1px solid var(--border);
  display: flex; justify-content: space-between; gap: 14px; flex-wrap: wrap;
}
.pager-btn {
  flex: 1; min-width: 200px; padding: 12px 16px; border-radius: 10px;
  border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
  cursor: pointer; text-align: left; transition: all 0.15s;
}
.pager-btn:hover { border-color: var(--accent); color: var(--accent); }
.pager-btn.next { text-align: right; }
.pager-label { font-size: 12px; color: var(--text-muted); display: block; }
.pager-title { font-weight: 600; font-size: 14px; }
.doc-footer { margin-top: 24px; font-size: 13px; color: var(--text-muted); }
#lightbox {
  display: none; position: fixed; inset: 0; background: rgba(0, 0, 0, 0.82);
  z-index: 2000; align-items: center; justify-content: center; padding: 24px; cursor: zoom-out;
}
#lightbox.open { display: flex; }
#lightbox img { max-width: 94vw; max-height: 90vh; border-radius: 8px; }
#back-top {
  position: fixed; right: 24px; bottom: 24px; background: var(--surface);
  border: 1px solid var(--border); color: var(--text); border-radius: 50%;
  width: 42px; height: 42px; font-size: 18px; cursor: pointer; box-shadow: var(--shadow); display: none;
}
#back-top.show { display: block; }
@media (max-width: 960px) {
  .menu-btn { display: inline-block; }
  .sidebar {
    display: none; position: fixed; top: 56px; left: 12px; right: 12px;
    width: auto; z-index: 950; max-height: 75vh;
  }
  .sidebar.open { display: flex; }
  .content-wrap { padding: 24px 18px; }
}
@media print {
  .topbar, .sidebar, #progress-bar, #back-top, .copy-btn, .pager { display: none !important; }
  .layout { display: block; padding: 0; }
  .content-wrap { border: none; box-shadow: none; padding: 0; }
}
</style>
</head>
<body>
<div id="progress-bar"></div>
<header class="topbar">
  <div class="topbar-left">
    <button class="menu-btn" type="button" onclick="toggleSidebar()">☰ 目录</button>
    <span class="brand" id="topbar-title">__TITLE__</span>
    <span class="badge">__GROUP__ · 共 __COUNT__ 篇</span>
  </div>
  <div class="topbar-actions">
    <button class="ctrl-btn" type="button" onclick="changeFont(-1)">A-</button>
    <button class="ctrl-btn" type="button" onclick="changeFont(1)">A+</button>
    <button class="ctrl-btn" type="button" data-theme-btn="light" onclick="setTheme('light')">浅色</button>
    <button class="ctrl-btn" type="button" data-theme-btn="sepia" onclick="setTheme('sepia')">护眼</button>
    <button class="ctrl-btn" type="button" data-theme-btn="dark" onclick="setTheme('dark')">深色</button>
    <button class="ctrl-btn" type="button" onclick="window.print()">打印/PDF</button>
  </div>
</header>

<div class="layout">
  <aside class="sidebar" id="sidebar">
    <div class="sidebar-tabs">
      <button class="tab-btn active" id="tab-docs-btn" type="button" onclick="switchTab('docs')">知识库目录</button>
      <button class="tab-btn" id="tab-toc-btn" type="button" onclick="switchTab('toc')">本文大纲</button>
    </div>
    <input class="toc-search" id="nav-search" type="search" placeholder="搜索文档或章节..." oninput="filterNav(this.value)">
    <nav class="nav-list" id="docs-list"></nav>
    <nav class="nav-list" id="toc-list" style="display:none;"></nav>
  </aside>

  <main class="content-wrap">
    <div class="doc-hero">
      <h1 id="doc-title"></h1>
      <div class="doc-meta" id="doc-meta"></div>
    </div>
    <article id="article-body"></article>
    <div class="pager" id="pager"></div>
    <footer class="doc-footer" id="doc-footer"></footer>
  </main>
</div>

<div id="lightbox" onclick="closeLightbox()"><img id="lightbox-img" src="" alt=""></div>
<button id="back-top" type="button" title="回到顶部" onclick="window.scrollTo({top:0,behavior:'smooth'})">↑</button>

<script src="data/docs.js"></script>
<script>
const BOOK = window.__YUQUE_BOOK__;
let currentSlug = null;
let currentTab = 'docs';

const savedTheme = localStorage.getItem('offline_reader_theme') || 'light';
setTheme(savedTheme);
let fontSize = parseInt(localStorage.getItem('offline_reader_fs') || '16', 10);
document.documentElement.style.setProperty('--font-size', fontSize + 'px');

function setTheme(t) {
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('offline_reader_theme', t);
  document.querySelectorAll('[data-theme-btn]').forEach(b => b.classList.toggle('active', b.dataset.themeBtn === t));
}
function changeFont(d) {
  fontSize = Math.min(22, Math.max(13, fontSize + d));
  document.documentElement.style.setProperty('--font-size', fontSize + 'px');
  localStorage.setItem('offline_reader_fs', String(fontSize));
}
function toggleSidebar() { document.getElementById('sidebar').classList.toggle('open'); }
function switchTab(tab) {
  currentTab = tab;
  document.getElementById('tab-docs-btn').classList.toggle('active', tab === 'docs');
  document.getElementById('tab-toc-btn').classList.toggle('active', tab === 'toc');
  document.getElementById('docs-list').style.display = tab === 'docs' ? 'flex' : 'none';
  document.getElementById('toc-list').style.display = tab === 'toc' ? 'flex' : 'none';
  filterNav(document.getElementById('nav-search').value);
}
function filterNav(q) {
  const kw = q.trim().toLowerCase();
  const container = currentTab === 'docs' ? '#docs-list .doc-nav-item' : '#toc-list .toc-item';
  document.querySelectorAll(container).forEach(el => {
    el.style.display = !kw || el.textContent.toLowerCase().includes(kw) ? (currentTab === 'docs' ? 'flex' : 'block') : 'none';
  });
}

function renderDocsList() {
  const list = document.getElementById('docs-list');
  list.innerHTML = BOOK.docs.map((d, idx) => `
    <button class="doc-nav-item" data-slug="${d.slug}" onclick="openDoc('${d.slug}')">
      <span class="doc-num">${String(idx + 1).padStart(2, '0')}</span>
      <span>${d.title}</span>
    </button>
  `).join('');
}

function openDoc(slug, pushHash = true) {
  const idx = BOOK.docs.findIndex(d => d.slug === slug);
  const doc = idx >= 0 ? BOOK.docs[idx] : BOOK.docs[0];
  if (!doc) return;
  currentSlug = doc.slug;
  if (pushHash) location.hash = 'doc=' + doc.slug;
  localStorage.setItem('offline_reader_last_' + BOOK.group, doc.slug);

  document.title = doc.title + ' · 离线阅读器';
  document.getElementById('topbar-title').textContent = doc.title;
  document.getElementById('doc-title').textContent = doc.title;
  document.getElementById('doc-meta').innerHTML = `
    <span>知识库：${BOOK.bookTitle} / ${BOOK.group}</span>
    <span>作者：${BOOK.author}</span>
    <span>字数：${doc.wordCount} 字</span>
    <span>更新：${doc.updatedAt}</span>
    <span>阅读 ${doc.hits} · 点赞 ${doc.likes}</span>
  `;
  document.getElementById('article-body').innerHTML = doc.html;
  document.getElementById('doc-footer').innerHTML = `原文链接：<a href="${doc.url}" target="_blank" rel="noreferrer">${doc.url}</a>`;

  document.querySelectorAll('.doc-nav-item').forEach(el => {
    el.classList.toggle('active', el.dataset.slug === doc.slug);
  });

  const tocList = document.getElementById('toc-list');
  tocList.innerHTML = doc.toc.length
    ? doc.toc.map(t => `<a class="toc-item toc-l${t.level}" href="#${t.id}" data-target="${t.id}">${t.title}</a>`).join('')
    : '<div style="padding:10px;color:var(--text-muted);font-size:13px;">本文无分级标题</div>';

  const prev = idx > 0 ? BOOK.docs[idx - 1] : null;
  const next = idx < BOOK.docs.length - 1 ? BOOK.docs[idx + 1] : null;
  document.getElementById('pager').innerHTML = `
    ${prev ? `<button class="pager-btn" onclick="openDoc('${prev.slug}')"><span class="pager-label">← 上一篇</span><span class="pager-title">${prev.title}</span></button>` : '<div></div>'}
    ${next ? `<button class="pager-btn next" onclick="openDoc('${next.slug}')"><span class="pager-label">下一篇 →</span><span class="pager-title">${next.title}</span></button>` : ''}
  `;

  document.getElementById('sidebar').classList.remove('open');
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function copyCode(btn) {
  const code = btn.closest('.code-card').querySelector('pre code').innerText;
  const done = () => { btn.textContent = '已复制 ✓'; setTimeout(() => btn.textContent = '复制代码', 1500); };
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(code).then(done).catch(() => fallbackCopy(code, done));
  } else { fallbackCopy(code, done); }
}
function fallbackCopy(text, cb) {
  const ta = document.createElement('textarea');
  ta.value = text; document.body.appendChild(ta); ta.select();
  document.execCommand('copy'); document.body.removeChild(ta); cb();
}
function openLightbox(src, alt) {
  const img = document.getElementById('lightbox-img');
  img.src = src; img.alt = alt;
  document.getElementById('lightbox').classList.add('open');
}
function closeLightbox() { document.getElementById('lightbox').classList.remove('open'); }
document.addEventListener('keydown', e => { if (e.key === 'Escape') closeLightbox(); });

window.addEventListener('scroll', () => {
  const docH = document.documentElement.scrollHeight - window.innerHeight;
  const pct = docH > 0 ? Math.min(100, (window.scrollY / docH) * 100) : 0;
  document.getElementById('progress-bar').style.width = pct + '%';
  document.getElementById('back-top').classList.toggle('show', window.scrollY > 360);

  const tocLinks = Array.from(document.querySelectorAll('#toc-list .toc-item'));
  const headings = tocLinks.map(a => document.getElementById(a.dataset.target)).filter(Boolean);
  let activeId = headings.length ? headings[0].id : '';
  for (const h of headings) { if (h.getBoundingClientRect().top <= 110) activeId = h.id; }
  tocLinks.forEach(a => a.classList.toggle('active', a.dataset.target === activeId));
}, { passive: true });

window.addEventListener('hashchange', () => {
  const m = location.hash.match(/^#doc=([a-zA-Z0-9]+)$/);
  if (m && m[1] !== currentSlug) openDoc(m[1], false);
});

renderDocsList();
const initHash = location.hash.match(/^#doc=([a-zA-Z0-9]+)$/);
const initSlug = initHash ? initHash[1] : (localStorage.getItem('offline_reader_last_' + BOOK.group) || BOOK.docs[0].slug);
openDoc(initSlug, false);
</script>
</body>
</html>
"""


def export_yuque(url: str, group_name: str | None, out_dir: Path, cache_dir: Path | None = None):
    out_dir.mkdir(parents=True, exist_ok=True)
    img_dir = out_dir / "assets" / "images"
    data_dir = out_dir / "data"
    img_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    app_data, book = fetch_book_context(url)
    book_id = book["id"]
    book_title = book.get("name") or "语雀知识库"
    author = (book.get("user") or {}).get("name") or "未知作者"
    base_book_url = url.rsplit("/", 1)[0]
    toc_items = select_docs_from_toc(book.get("toc", []), group_name)
    print(f"Book: {book_title} | Group: {group_name or 'ALL'} | Docs: {len(toc_items)}")

    rendered_docs = []
    for idx, item in enumerate(toc_items, 1):
        slug = item["slug"]
        doc_url = f"{base_book_url}/{slug}"
        doc = fetch_doc_detail(book_id, slug, cache_dir=cache_dir)
        body_html, toc = lake_to_html(doc.get("content") or "", img_dir, doc_url)
        updated = (doc.get("content_updated_at") or doc.get("updated_at") or "")[:10]
        rendered_docs.append({
            "slug": slug,
            "title": doc.get("title") or item["title"],
            "url": doc_url,
            "wordCount": doc.get("word_count") or 0,
            "updatedAt": updated,
            "hits": doc.get("hits") or 0,
            "likes": doc.get("likes_count") or 0,
            "toc": toc,
            "html": body_html,
        })
        print(f"  [{idx:02d}/{len(toc_items):02d}] {doc.get('title')} (TOC: {len(toc)})")

    payload = {
        "bookTitle": book_title,
        "group": group_name or "全部文档",
        "author": author,
        "docs": rendered_docs,
    }
    (data_dir / "docs.js").write_text(
        "window.__YUQUE_BOOK__ = " + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8",
    )

    page_html = (
        READER_HTML_TEMPLATE
        .replace("__TITLE__", html.escape(group_name or book_title))
        .replace("__GROUP__", html.escape(group_name or "全部"))
        .replace("__COUNT__", str(len(rendered_docs)))
    )
    (out_dir / "index.html").write_text(page_html, encoding="utf-8")
    img_count = len(list(img_dir.glob("*")))
    print(f"Done! Output: {out_dir / 'index.html'} | Images: {img_count}")


def main():
    parser = argparse.ArgumentParser(description="Export Yuque group/book to offline HTML reader.")
    parser.add_argument("url", help="Any Yuque doc/book URL in the target knowledge base")
    parser.add_argument("--group", default=None, help="Optional TOC group title to filter (e.g. Python进阶)")
    parser.add_argument("--out", default="./yuque_offline_reader", help="Output directory")
    parser.add_argument("--cache", default=None, help="Optional directory with cached doc JSONs")
    args = parser.parse_args()
    export_yuque(args.url, args.group, Path(args.out), Path(args.cache) if args.cache else None)


if __name__ == "__main__":
    main()
