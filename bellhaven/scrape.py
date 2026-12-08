"""Read and validate all Bellhaven public community records; never writes remotely."""
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
import re
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class ScrapeError(RuntimeError):
    """The website did not supply enough consistent evidence for a complete scrape."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _norm(text):
    return " ".join(text.split())


class _Page(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.links, self.headings, self.prose, self.definitions = [], [], [], []
        self.tag = None
        self.fragments = []
        self.href = None
        self.skip = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.skip = tag
        if self.skip:
            return
        if tag == "a":
            self.href = dict(attrs).get("href")
            if self.href:
                self.links.append(self.href)
        if tag in {"h1", "p", "dt", "dd"}:
            self.tag, self.fragments = tag, []
        elif tag == "br" or (self.tag == "dd" and "badge" in dict(attrs).get("class", "").split()):
            self.fragments.append("\n")

    def handle_endtag(self, tag):
        if tag == self.skip:
            self.skip = None
        if not self.skip and tag == self.tag:
            lines = [_norm(x) for x in "".join(self.fragments).split("\n") if _norm(x)]
            if tag == "h1":
                self.headings.append(_norm(" ".join(lines)))
            elif tag == "p":
                self.prose.append(_norm(" ".join(lines)))
            else:
                self.definitions.append((tag, lines))
            self.tag, self.fragments = None, []

    def handle_data(self, data):
        if self.tag is not None and not self.skip:
            self.fragments.append(data)


def _fetch(url):
    req = Request(url, headers={"User-Agent": "Bellhaven public-directory audit/1.0", "Accept": "text/html"})
    for attempt in range(3):
        try:
            with build_opener(_NoRedirect).open(req, timeout=20) as response:
                body = response.read(2_000_001)
                if len(body) > 2_000_000 or response.headers.get_content_type() != "text/html":
                    raise ScrapeError(f"Unexpected response for {url}")
                return _Page(body.decode(response.headers.get_content_charset() or "utf-8"))
        except HTTPError as exc:
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise ScrapeError(f"HTTP {exc.code} fetching {url}") from exc
        except (URLError, TimeoutError, UnicodeError) as exc:
            if attempt == 2:
                raise ScrapeError(f"Could not read {url}: {exc}") from exc
        sleep(0.25 * 2**attempt)


_PAGING = re.compile(r"^Page (\d+) of (\d+)\s*[·•]\s*(\d+) communities listed$", re.I)
_TOTAL = re.compile(r"\bserve\s+([\d,]+)\s+communities\b", re.I)
_DETAIL_PATH = re.compile(r"^/communities/[a-z0-9]+(?:-[a-z0-9]+)*$")
_CITY_LINE = re.compile(r"^(.+?),\s*([A-Z]{2})\s+(\d{5}(?:-\d{4})?)$")
_ZIP = re.compile(r"^\d{5}(?:-\d{4})?$")


def _locations(page, source):
    found = set()
    for link in page.links:
        absolute = urljoin(source, link)
        parts = urlsplit(absolute)
        if (parts.scheme, parts.netloc) != (urlsplit(source).scheme, urlsplit(source).netloc):
            continue
        if _DETAIL_PATH.fullmatch(parts.path.rstrip("/")):
            found.add(parts._replace(path=parts.path.rstrip("/"), query="", fragment="").geturl())
    return found


def _detail(url):
    page = _fetch(url)
    if len(page.headings) != 1 or not page.headings[0]:
        raise ScrapeError(f"Missing or ambiguous community name at {url}")
    fields, pending = {}, None
    for tag, segments in page.definitions:
        if tag == "dt":
            pending = _norm(" ".join(segments)).casefold()
        elif pending:
            if pending in fields:
                raise ScrapeError(f"Duplicate field {pending!r} at {url}")
            fields[pending] = segments
            pending = None
    address = fields.get("address", [])
    care = fields.get("care offerings", [])
    if len(address) >= 3 and _ZIP.fullmatch(address[-1]):
        address = [*address[:-2], f"{address[-2]} {address[-1]}"]
    match = _CITY_LINE.fullmatch(address[-1]) if len(address) >= 2 else None
    if not match or not care or len(set(care)) != len(care):
        raise ScrapeError(f"Missing or malformed street, locality or care offerings at {url}")
    city, state, zipcode = match.groups()
    return {
        "name": page.headings[0], "street": ", ".join(address[:-1]), "city": city,
        "state": state, "zip": zipcode, "care": care, "source_url": url,
    }


def scrape(base_url: str) -> list[dict]:
    """Scrape the complete same-origin community inventory or raise ScrapeError.

    The homepage is an independent coverage control: a public spotlight can
    link a community before it appears in the paged directory.
    """
    root = urlsplit(base_url)
    if (root.scheme not in {"https", "http"} or not root.netloc or root.username is not None
            or root.path not in {"", "/"} or root.query or root.fragment):
        raise ValueError("base_url must be an HTTP(S) origin")
    home_url = root._replace(path="/").geturl()
    directory_url = urljoin(home_url, "communities")
    about_url = urljoin(home_url, "about")
    with ThreadPoolExecutor(max_workers=4) as pool:
        home, directory, about = list(pool.map(_fetch, [home_url, directory_url, about_url]))
        totals = {int(n.replace(",", "")) for p in home.prose for n in _TOTAL.findall(p)}
        if len(totals) != 1 or next(iter(totals)) < 1:
            raise ScrapeError("Could not independently validate homepage community total")
        public_total = next(iter(totals))
        by_page = {1: directory}
        links_by_page = {1: directory_url}
        n_pages = directory_total = None
        directory_members = set()
        page_number = 1
        while page_number in by_page:
            current = by_page[page_number]
            current_url = links_by_page[page_number]
            marker = [m.groups() for p in current.prose if (m := _PAGING.fullmatch(p))]
            if len(marker) != 1:
                raise ScrapeError(f"Missing pagination marker on {current_url}")
            actual_page, pages, total = map(int, marker[0])
            if n_pages is None:
                n_pages, directory_total = pages, total
            if not (actual_page == page_number <= pages == n_pages and 0 < total == directory_total <= public_total
                    and pages <= total):
                raise ScrapeError(f"Conflicting pagination on {current_url}")
            page_details = _locations(current, current_url)
            if not page_details or directory_members & page_details:
                raise ScrapeError(f"Empty or repeated directory records on {current_url}")
            directory_members |= page_details
            if page_number == n_pages:
                break
            follow = set()
            for link in current.links:
                target = urlsplit(urljoin(current_url, link))
                if ((target.scheme, target.netloc, target.path) == (root.scheme, root.netloc, "/communities")
                        and parse_qs(target.query) == {"page": [str(page_number + 1)]}):
                    follow.add(target._replace(fragment="").geturl())
            if len(follow) != 1:
                raise ScrapeError(f"Missing/ambiguous next page on {current_url}")
            page_number += 1
            links_by_page[page_number] = next(iter(follow))
            by_page[page_number] = _fetch(links_by_page[page_number])
        if len(directory_members) != directory_total:
            raise ScrapeError(f"Directory claimed {directory_total} locations, found {len(directory_members)}")
        public_members = directory_members | _locations(home, home_url) | _locations(about, about_url)
        if len(public_members) != public_total:
            raise ScrapeError(f"Homepage claimed {public_total} locations, found {len(public_members)}")
        records = list(pool.map(_detail, sorted(public_members)))
    if len(records) != public_total or len({(r["name"].casefold(), r["street"].casefold(), r["zip"]) for r in records}) != public_total:
        raise ScrapeError("Duplicate locations or incomplete detail coverage")
    return records
