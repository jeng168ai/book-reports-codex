#!/usr/bin/env python3
"""把 EPUB 拆成逐章純文字，並計算字數（去除空白後的字元數）。

只用 Python 標準函式庫，不需上網安裝套件。

用法：
    python3 scripts/epub_to_text.py "books/書名.epub"

輸出到 work/<檔名>/：
    chapters/001_章名.txt ...   逐章文字（依 EPUB 閱讀順序）
    toc.json                     章節清單：序號、標題、字數、檔名
    全文.txt                     全書合併文字
並在畫面印出章節清單與全書字數。
"""
import json
import posixpath
import re
import sys
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

BLOCK_TAGS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
              "blockquote", "section", "article", "pre", "dd", "dt", "td", "th"}
HEAD_TAGS = {"h1", "h2", "h3"}


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip, self.in_head = [], 0, None
        self.headings, self._head_buf = [], []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self.skip += 1
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag in HEAD_TAGS and self.in_head is None:
            self.in_head, self._head_buf = tag, []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self.skip:
            self.skip -= 1
        if tag in BLOCK_TAGS:
            self.parts.append("\n")
        if tag == self.in_head:
            title = "".join(self._head_buf).strip()
            if title:
                self.headings.append(title)
            self.in_head = None

    def handle_data(self, data):
        if self.skip:
            return
        self.parts.append(data)
        if self.in_head:
            self._head_buf.append(data)

    def text(self):
        t = "".join(self.parts)
        t = re.sub(r"[ \t　]+\n", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()


def count_chars(s):
    return len(re.sub(r"\s", "", s))


def local(tag):
    return tag.rsplit("}", 1)[-1]


def read_opf(z):
    container = ET.fromstring(z.read("META-INF/container.xml"))
    opf_path = next(e.get("full-path") for e in container.iter() if local(e.tag) == "rootfile")
    opf = ET.fromstring(z.read(opf_path))
    base = posixpath.dirname(opf_path)
    manifest, spine, toc_id, nav_href = {}, [], None, None
    for e in opf.iter():
        t = local(e.tag)
        if t == "item":
            href = posixpath.normpath(posixpath.join(base, e.get("href", "")))
            manifest[e.get("id")] = href
            if "nav" in (e.get("properties") or ""):
                nav_href = href
        elif t == "spine":
            toc_id = e.get("toc")
        elif t == "itemref":
            spine.append(e.get("idref"))
    meta = {}
    for e in opf.iter():
        if local(e.tag) in ("title", "creator", "publisher", "date", "language", "identifier") and e.text:
            meta.setdefault(local(e.tag), e.text.strip())
    return manifest, spine, manifest.get(toc_id), nav_href, meta


def toc_titles(z, ncx_href, nav_href):
    """回傳 {檔案路徑: 目錄標題}。"""
    titles = {}
    if ncx_href:
        try:
            root = ET.fromstring(z.read(ncx_href))
            base = posixpath.dirname(ncx_href)
            for np in root.iter():
                if local(np.tag) != "navPoint":
                    continue
                label = next((x.text for x in np.iter() if local(x.tag) == "text" and x.text), None)
                src = next((x.get("src") for x in np.iter() if local(x.tag) == "content"), None)
                if label and src:
                    path = posixpath.normpath(posixpath.join(base, src.split("#")[0]))
                    titles.setdefault(path, label.strip())
        except Exception:
            pass
    if nav_href and not titles:
        try:
            html = z.read(nav_href).decode("utf-8", "ignore")
            base = posixpath.dirname(nav_href)
            for href, label in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
                label = re.sub(r"<[^>]+>", "", label).strip()
                path = posixpath.normpath(posixpath.join(base, href.split("#")[0]))
                if label:
                    titles.setdefault(path, label)
        except Exception:
            pass
    return titles


def safe(name):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name)[:40] or "untitled"


def main(epub_path):
    epub = Path(epub_path)
    out = Path("work") / safe(epub.stem)
    (out / "chapters").mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(epub) as z:
        manifest, spine, ncx, nav, meta = read_opf(z)
        titles = toc_titles(z, ncx, nav)
        toc, all_text = [], []
        for i, idref in enumerate(spine, 1):
            href = manifest.get(idref)
            if not href:
                continue
            try:
                raw = z.read(href).decode("utf-8", "ignore")
            except KeyError:
                continue
            ex = TextExtractor()
            ex.feed(raw)
            text = ex.text()
            n = count_chars(text)
            if n == 0:
                continue
            title = titles.get(href) or (ex.headings[0] if ex.headings else Path(href).stem)
            fname = f"{len(toc) + 1:03d}_{safe(title)}.txt"
            (out / "chapters" / fname).write_text(text, encoding="utf-8")
            toc.append({"no": len(toc) + 1, "title": title, "chars": n, "file": fname, "src": href})
            all_text.append(f"\n\n===== {title} =====\n\n{text}")
    total = sum(c["chars"] for c in toc)
    (out / "全文.txt").write_text("".join(all_text), encoding="utf-8")
    (out / "toc.json").write_text(json.dumps({"book": epub.name, "meta": meta, "total_chars": total,
                                             "chapters": toc}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"書檔：{epub.name}")
    print("書目：" + json.dumps(meta, ensure_ascii=False))
    print(f"章節數：{len(toc)}　全書字數（去空白）：{total:,}")
    for c in toc:
        print(f"{c['no']:>3}  {c['chars']:>7,}  {c['title']}")
    print(f"輸出位置：{out}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
