"""Refresh a public Tistory post-metadata index. No post bodies or credentials."""
import html
import json
import re
import sys
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

HOST = "leebank.tistory.com"
BASE = f"https://{HOST}"
INDEX = Path("blog-index/leebank.json")
LIMIT = 40 * 1024 * 1024

def fetch_xml(url):
    request = urllib.request.Request(url, headers={
        "User-Agent": "LeebankRSSIndex/1.0 (public blog metadata collector)",
        "Accept": "application/rss+xml, application/xml, text/xml",
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        final = urllib.parse.urlsplit(response.geturl())
        if final.scheme != "https" or final.netloc != HOST:
            raise ValueError("Unexpected redirect")
        data = response.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError("XML exceeds size limit")
    return ET.fromstring(data)

def canonical(value):
    if not value:
        return None
    part = urllib.parse.urlsplit(value.strip())
    if part.scheme not in ("http", "https") or part.netloc != HOST:
        return None
    if part.query or part.fragment or not re.fullmatch(r"/[0-9]+/?", part.path):
        return None
    return BASE + part.path.rstrip("/")

def parse_rss(root):
    if root.tag != "rss" or root.find("channel") is None:
        raise ValueError("Not an RSS feed")
    posts = {}
    for item in root.findall("./channel/item"):
        url = canonical(item.findtext("link"))
        title = html.unescape(item.findtext("title") or "").strip()
        if not url or not title:
            continue
        raw_date = (item.findtext("pubDate") or "").strip()
        try:
            date = parsedate_to_datetime(raw_date).isoformat()
        except (ValueError, TypeError, OverflowError):
            date = None
        categories = list(dict.fromkeys(html.unescape(c.text).strip() for c in item.findall("category")
                                        if c.text and c.text.strip()))
        posts[url] = {"title": title, "url": url, "published_at": date, "categories": categories}
    if not posts:
        raise ValueError("RSS contains no numeric public post URLs; keep previous index")
    return posts

def sitemap_urls(root):
    if root.tag.rsplit("}", 1)[-1] != "urlset":
        raise ValueError("Unexpected sitemap format")
    result = {canonical(node.text) for node in root.findall("./{*}url/{*}loc")}
    result.discard(None)
    if not result:
        raise ValueError("Sitemap contains no matching posts")
    return result

def load_existing(path):
    if not path.exists():
        return {}
    document = json.loads(path.read_text(encoding="utf-8"))
    return {entry["url"]: entry for entry in document["posts"] if canonical(entry["url"])}

def refresh(path=INDEX, reader=fetch_xml):
    rss_root = reader(BASE + "/rss")
    rss_item_count = len(rss_root.findall("./channel/item"))
    fresh = parse_rss(rss_root)
    rss_post_count = len(fresh)
    existing = load_existing(path)
    historical = set(existing) - set(fresh)
    # Keep older posts only while they remain in the public sitemap.
    if historical:
        public = sitemap_urls(reader(BASE + "/sitemap.xml"))
        for url in historical & public:
            fresh[url] = existing[url]
    posts = sorted(fresh.values(), key=lambda p: (p["published_at"] or "", p["url"]), reverse=True)
    document = {"source": BASE + "/rss", "scope": "public numeric post URLs",
                "rss_item_count": rss_item_count, "rss_post_count": rss_post_count,
                "retained_from_sitemap": len(posts) - rss_post_count,
                "count": len(posts), "posts": posts}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    print(f"RSS: {rss_item_count} entries, {rss_post_count} posts; index: {len(posts)} public posts")

if __name__ == "__main__":
    try:
        refresh()
    except Exception as exc:
        print(f"RSS sync failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        sys.exit(1)
