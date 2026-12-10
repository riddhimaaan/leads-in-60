"""Fetch a website and turn it into plain text for the model. Standard library parsing only."""
from __future__ import annotations

import asyncio
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import httpx

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
KEY_PAGES = ("pricing", "about", "product", "solutions", "services", "customers", "features", "how-it-works")
CONTACT_PAGES = ("contact", "about", "team", "contact-us", "about-us")
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
GENERIC_LOCAL = {"info", "hello", "contact", "sales", "support", "admin", "team", "office", "hi", "help",
                 "enquiries", "inquiries", "press", "media", "careers", "jobs", "billing", "privacy", "noreply",
                 "no-reply", "legal", "partners", "marketing"}


def normalize_domain(value: str) -> str:
    """'https://www.Acme.com/about' -> 'acme.com'."""
    v = (value or "").strip().lower()
    if not v:
        return ""
    if "://" not in v:
        v = "http://" + v
    host = urlparse(v).hostname or ""
    return host[4:] if host.startswith("www.") else host


# Second-level suffixes where the company name sits one label further left (acme.co.uk).
_TWO_PART_SUFFIXES = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk", "com.au", "net.au", "org.au", "co.nz",
    "co.in", "net.in", "org.in", "co.jp", "co.kr", "com.br", "com.mx", "com.ar", "com.co", "com.sg",
    "com.hk", "com.tw", "com.cn", "com.tr", "co.za", "co.il", "com.my", "com.ph", "com.vn", "com.ng",
    "com.pk", "com.sa", "com.eg", "co.id", "com.pe", "com.ua",
}
# Hosts that show up as a "company website" but belong to a platform, not the buyer.
PLATFORM_DOMAINS = {
    "apple.com", "google.com", "linkedin.com", "facebook.com", "instagram.com", "youtube.com", "youtu.be",
    "tiktok.com", "x.com", "twitter.com", "medium.com", "substack.com", "github.com", "github.io",
    "gitlab.io", "wikipedia.org", "notion.site", "vercel.app", "netlify.app", "herokuapp.com",
    "wordpress.com", "blogspot.com", "wixsite.com", "squarespace.com", "shopify.com", "myshopify.com",
    "linktr.ee", "bit.ly", "crunchbase.com", "glassdoor.com", "indeed.com", "lever.co", "greenhouse.io",
    "workable.com", "ashbyhq.com", "bamboohr.com", "angel.co", "wellfound.com", "producthunt.com",
}


def company_domain(value: str) -> str:
    """The company's own domain: 'https://apps.acme.co.uk/x' -> 'acme.co.uk'. '' for platform hosts."""
    host = normalize_domain(value)
    labels = [p for p in host.split(".") if p]
    if len(labels) < 2:
        return ""
    keep = 3 if ".".join(labels[-2:]) in _TWO_PART_SUFFIXES and len(labels) >= 3 else 2
    dom = ".".join(labels[-keep:])
    return "" if dom in PLATFORM_DOMAINS else dom


def normalize_url(value: str) -> str:
    v = value.strip()
    return v if "://" in v else "https://" + v


class _TextParser(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str] = []
        self.title = ""
        self.meta_desc = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        elif tag == "meta" and (a.get("name") or a.get("property") or "").lower() in ("description", "og:description"):
            self.meta_desc = self.meta_desc or (a.get("content") or "")
        if tag in ("p", "div", "li", "h1", "h2", "h3", "h4", "br", "section", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple[str, str, str, list[str]]:
    """Returns (title, meta description, text, links)."""
    p = _TextParser()
    try:
        p.feed(html)
    except Exception:  # malformed HTML: keep what we have
        pass
    text = unescape("".join(p.parts))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return p.title.strip(), p.meta_desc.strip(), text, p.links


async def _get(client: httpx.AsyncClient, url: str, timeout: float) -> str:
    try:
        r = await client.get(url, headers={"User-Agent": UA}, timeout=timeout, follow_redirects=True)
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return ""
        return r.text[:600_000]
    except (httpx.HTTPError, UnicodeDecodeError):
        return ""


def _same_site_links(base: str, links: list[str], wanted: tuple[str, ...], limit: int) -> list[str]:
    host = normalize_domain(base)
    out: list[str] = []
    for href in links:
        full = urljoin(base, href.split("#")[0])
        if normalize_domain(full) != host:
            continue
        path = urlparse(full).path.lower().strip("/")
        if path and any(w == path.split("/")[-1] or path.startswith(w) for w in wanted) and full not in out:
            out.append(full)
        if len(out) >= limit:
            break
    return out


async def read_site(client: httpx.AsyncClient, url: str, max_chars: int = 12_000, timeout: float = 8) -> str:
    """Home page plus up to 2 key pages, as labeled plain text."""
    url = normalize_url(url)
    home = await _get(client, url, timeout)
    if not home:
        return ""
    title, desc, text, links = html_to_text(home)
    chunks = [f"# {url}\nTitle: {title}\nDescription: {desc}\n{text[:6000]}"]
    extra = _same_site_links(url, links, KEY_PAGES, 2)
    pages = await asyncio.gather(*(_get(client, u, timeout / 2) for u in extra))
    for u, html in zip(extra, pages):
        if html:
            _, _, t, _ = html_to_text(html)
            chunks.append(f"# {u}\n{t[:3000]}")
    return "\n\n".join(chunks)[:max_chars]


def emails_on_domain(html_or_text: str, domain: str) -> list[str]:
    found: list[str] = []
    for m in EMAIL_RE.findall(html_or_text or ""):
        e = m.lower().rstrip(".")
        if e.endswith("@" + domain) or e.endswith("." + domain):
            if e not in found and not e.endswith((".png", ".jpg", ".webp", ".svg")):
                found.append(e)
    return found


def best_site_email(emails: list[str]) -> str:
    """Prefer a person-looking address over info@/hello@."""
    people = [e for e in emails if e.split("@")[0] not in GENERIC_LOCAL]
    generic = [e for e in emails if e.split("@")[0] in GENERIC_LOCAL and e.split("@")[0] not in
               ("support", "billing", "privacy", "noreply", "no-reply", "legal", "careers", "jobs", "press", "media")]
    return (people or generic or [""])[0]


async def find_site_email(client: httpx.AsyncClient, domain: str, timeout: float = 5) -> str:
    """Free fallback (as in TriggerLeads reach.py): scan home + contact/about pages for an email on the domain."""
    base = f"https://{domain}"
    home = await _get(client, base, timeout)
    emails = emails_on_domain(home, domain)
    if not emails and home:
        _, _, _, links = html_to_text(home)
        pages = _same_site_links(base, links, CONTACT_PAGES, 2)
        for html in await asyncio.gather(*(_get(client, u, timeout) for u in pages)):
            emails += [e for e in emails_on_domain(html, domain) if e not in emails]
    return best_site_email(emails)
