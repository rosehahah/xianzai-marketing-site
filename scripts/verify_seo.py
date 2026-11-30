#!/usr/bin/env python3
"""Verify SEO invariants in the generated static site.

Usage:
    python3 scripts/verify_seo.py dist https://xiannow.top
    python3 scripts/verify_seo.py dist \
        https://rosehahah.github.io/xianzai-marketing-site \
        --canonical-base-url https://xiannow.top --expect-noindex

The verifier intentionally uses only Python's standard library so it can run in
CI immediately after ``build.py``.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse
import xml.etree.ElementTree as ET


URL_ATTRIBUTES = {
    "href",
    "src",
    "data-src",
    "data-portrait-src",
    "data-hd-src",
    "data-hd-portrait-src",
}
SRCSET_ATTRIBUTES = {"srcset"}
HOME_SCHEMA_TYPES = {"SoftwareApplication", "MobileApplication", "FAQPage"}


@dataclass
class Page:
    path: Path
    title_parts: list[str] = field(default_factory=list)
    description: str | None = None
    canonical: str | None = None
    alternates: dict[str, str] = field(default_factory=dict)
    h1_count: int = 0
    meta_names: dict[str, str] = field(default_factory=dict)
    meta_properties: dict[str, str] = field(default_factory=dict)
    json_ld_source: list[str] = field(default_factory=list)
    json_ld: list[object] = field(default_factory=list)
    urls: list[tuple[str, str, str]] = field(default_factory=list)
    frame_card_count: int = 0

    @property
    def title(self) -> str:
        return "".join(self.title_parts).strip()


class PageParser(HTMLParser):
    def __init__(self, page: Page) -> None:
        super().__init__(convert_charrefs=True)
        self.page = page
        self.in_title = False
        self.in_json_ld = False
        self.json_ld_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): value or "" for name, value in attrs}
        tag = tag.lower()

        if tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.page.h1_count += 1
        elif tag == "meta":
            content = attributes.get("content", "").strip()
            name = attributes.get("name", "").strip().lower()
            property_name = attributes.get("property", "").strip().lower()
            if name:
                self.page.meta_names[name] = content
            if property_name:
                self.page.meta_properties[property_name] = content
            if name == "description":
                self.page.description = content
        elif tag == "link":
            rel_tokens = set(attributes.get("rel", "").lower().split())
            href = attributes.get("href", "").strip()
            if "canonical" in rel_tokens:
                self.page.canonical = href
            if "alternate" in rel_tokens and attributes.get("hreflang"):
                self.page.alternates[attributes["hreflang"].lower()] = href
        elif tag == "script" and attributes.get("type", "").lower() == "application/ld+json":
            self.in_json_ld = True
            self.json_ld_parts = []

        classes = attributes.get("class", "").split()
        if "frame-card" in classes:
            self.page.frame_card_count += 1

        for name, value in attributes.items():
            if name in URL_ATTRIBUTES and value.strip():
                self.page.urls.append((tag, name, value.strip()))
            elif name in SRCSET_ATTRIBUTES and value.strip():
                for candidate in value.split(","):
                    candidate_url = candidate.strip().split()[0]
                    if candidate_url:
                        self.page.urls.append((tag, name, candidate_url))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "title":
            self.in_title = False
        elif tag == "script" and self.in_json_ld:
            self.page.json_ld_source.append("".join(self.json_ld_parts).strip())
            self.json_ld_parts = []
            self.in_json_ld = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.page.title_parts.append(data)
        if self.in_json_ld:
            self.json_ld_parts.append(data)


def normalize_base_url(value: str) -> str:
    value = value.rstrip("/")
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("expected base URL must be an absolute HTTPS URL without query or fragment")
    return value


def route_for_file(path: Path, dist: Path, base_url: str) -> str:
    relative = path.relative_to(dist).as_posix()
    if relative == "index.html":
        route = "/"
    elif relative.endswith("/index.html"):
        route = "/" + relative[: -len("index.html")]
    else:
        route = "/" + relative
    return base_url + ("" if route == "/" else route)


def target_file(url: str, dist: Path, base_url: str) -> Path | None:
    parsed = urlparse(url)
    base = urlparse(base_url)
    if parsed.scheme != "https" or parsed.netloc != base.netloc:
        return None

    base_path = base.path.rstrip("/")
    path = unquote(parsed.path)
    if base_path:
        if path == base_path:
            path = "/"
        elif path.startswith(base_path + "/"):
            path = path[len(base_path) :]
        else:
            return None

    relative = path.lstrip("/")
    candidate = dist / relative
    if path.endswith("/") or not relative:
        candidate = candidate / "index.html"
    elif candidate.is_dir():
        candidate = candidate / "index.html"
    elif not candidate.exists() and (candidate / "index.html").exists():
        candidate = candidate / "index.html"

    try:
        candidate.resolve().relative_to(dist.resolve())
    except ValueError:
        return None
    return candidate


def add_metadata_url_error(
    errors: list[str], page: Page, label: str, value: str, dist: Path, base_url: str
) -> None:
    parsed = urlparse(value)
    if parsed.scheme != "https" or not parsed.netloc:
        errors.append(f"{page.path}: {label} must be an absolute HTTPS URL: {value!r}")
        return
    target = target_file(value, dist, base_url)
    if target is None:
        errors.append(f"{page.path}: {label} is outside the expected site: {value}")
    elif not target.is_file():
        errors.append(f"{page.path}: {label} target does not exist in dist: {value}")


def schema_types(value: object) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        item_type = value.get("@type")
        if isinstance(item_type, str):
            found.add(item_type)
        elif isinstance(item_type, list):
            found.update(item for item in item_type if isinstance(item, str))
        for child in value.values():
            found.update(schema_types(child))
    elif isinstance(value, list):
        for child in value:
            found.update(schema_types(child))
    return found


def parse_pages(dist: Path, errors: list[str]) -> list[Page]:
    pages: list[Page] = []
    html_paths = sorted(dist.rglob("*.html"))
    if not html_paths:
        errors.append(f"no HTML files found under {dist}")
        return pages
    for path in html_paths:
        page = Page(path=path)
        parser = PageParser(page)
        try:
            parser.feed(path.read_text(encoding="utf-8"))
            parser.close()
        except (OSError, UnicodeError) as exc:
            errors.append(f"{path}: could not parse HTML: {exc}")
            continue
        for index, source in enumerate(page.json_ld_source, start=1):
            if not source:
                errors.append(f"{path}: JSON-LD block {index} is empty")
                continue
            try:
                page.json_ld.append(json.loads(source))
            except json.JSONDecodeError as exc:
                errors.append(f"{path}: JSON-LD block {index} is invalid: {exc}")
        pages.append(page)
    return pages


def verify_page_metadata(
    pages: list[Page], dist: Path, canonical_base_url: str,
    expect_noindex: bool, errors: list[str]
) -> None:
    for page in pages:
        if not page.title:
            errors.append(f"{page.path}: missing or empty <title>")
        if not page.description:
            errors.append(f"{page.path}: missing or empty meta description")
        if not page.canonical:
            errors.append(f"{page.path}: missing canonical URL")
        else:
            add_metadata_url_error(
                errors, page, "canonical", page.canonical, dist, canonical_base_url
            )
        if page.h1_count != 1:
            errors.append(f"{page.path}: expected exactly one H1, found {page.h1_count}")
        robots_tokens = {
            token.strip().lower()
            for token in page.meta_names.get("robots", "").split(",") if token.strip()
        }
        if expect_noindex and "noindex" not in robots_tokens:
            errors.append(f"{page.path}: expected robots noindex for mirror deployment")
        if not expect_noindex and "noindex" in robots_tokens:
            errors.append(f"{page.path}: primary deployment must not be noindex")
        for language, href in sorted(page.alternates.items()):
            add_metadata_url_error(
                errors, page, f"hreflang {language}", href, dist, canonical_base_url
            )


def verify_internal_urls(pages: list[Page], dist: Path, base_url: str, errors: list[str]) -> None:
    deployment = urlparse(base_url)
    for page in pages:
        page_url = route_for_file(page.path, dist, base_url)
        for tag, attribute, raw_url in page.urls:
            if raw_url.startswith(("#", "mailto:", "tel:", "data:")):
                continue
            parsed_raw = urlparse(raw_url)
            if parsed_raw.scheme in {"http", "https"}:
                if parsed_raw.netloc != deployment.netloc:
                    # External links and canonical metadata are checked elsewhere.
                    continue
                absolute = raw_url
            elif parsed_raw.scheme or raw_url.startswith("//"):
                errors.append(f"{page.path}: unsupported {tag}[{attribute}] URL: {raw_url}")
                continue
            else:
                absolute = urljoin(page_url, raw_url)
            target = target_file(absolute, dist, base_url)
            if target is None or not target.is_file():
                errors.append(
                    f"{page.path}: broken internal {tag}[{attribute}] target {raw_url!r}"
                )


def canonical_pages(pages: list[Page], dist: Path, base_url: str) -> dict[str, Page]:
    result: dict[str, Page] = {}
    for page in pages:
        if not page.canonical:
            continue
        canonical_target = target_file(page.canonical, dist, base_url)
        if canonical_target is not None and canonical_target.resolve() == page.path.resolve():
            result[page.canonical] = page
    return result


def verify_hreflang(
    pages: list[Page], dist: Path, canonical_base_url: str, errors: list[str]
) -> None:
    canonical = canonical_pages(pages, dist, canonical_base_url)
    for source_url, page in sorted(canonical.items()):
        if not page.alternates:
            continue
        if source_url not in page.alternates.values():
            errors.append(f"{page.path}: hreflang set lacks a self-referencing URL")
        for language, target_url in sorted(page.alternates.items()):
            target_page = canonical.get(target_url)
            if target_page is None:
                errors.append(
                    f"{page.path}: hreflang {language} target is not a canonical page: {target_url}"
                )
                continue
            if source_url not in target_page.alternates.values():
                errors.append(
                    f"{page.path}: hreflang target {target_url} does not link back to {source_url}"
                )


def verify_home_pages(
    pages: list[Page], dist: Path, canonical_base_url: str,
    minimum_cards: int, errors: list[str]
) -> None:
    required_og = {"og:title", "og:description", "og:type", "og:url", "og:image"}
    required_twitter = {"twitter:card", "twitter:title", "twitter:description", "twitter:image"}
    by_canonical = canonical_pages(pages, dist, canonical_base_url)
    for route in ("/zh/", "/en/"):
        home_url = canonical_base_url + route
        page = by_canonical.get(home_url)
        if page is None:
            errors.append(f"missing canonical homepage: {home_url}")
            continue
        for name in sorted(required_og - set(page.meta_properties)):
            errors.append(f"{page.path}: missing Open Graph property {name}")
        for name in sorted(required_twitter - set(page.meta_names)):
            errors.append(f"{page.path}: missing Twitter metadata {name}")
        for label, value in (("og:url", page.meta_properties.get("og:url")),
                             ("og:image", page.meta_properties.get("og:image")),
                             ("twitter:image", page.meta_names.get("twitter:image"))):
            if not value:
                continue
            parsed = urlparse(value)
            if parsed.scheme != "https" or not parsed.netloc:
                errors.append(f"{page.path}: {label} must be an absolute HTTPS URL: {value!r}")
            elif parsed.netloc == urlparse(canonical_base_url).netloc:
                target = target_file(value, dist, canonical_base_url)
                if target is None or not target.is_file():
                    errors.append(f"{page.path}: {label} target does not exist in dist: {value}")
        if page.frame_card_count < minimum_cards:
            errors.append(
                f"{page.path}: expected at least {minimum_cards} static frame cards, "
                f"found {page.frame_card_count}"
            )
        types: set[str] = set()
        for value in page.json_ld:
            types.update(schema_types(value))
        missing_types = HOME_SCHEMA_TYPES - types
        if missing_types:
            errors.append(
                f"{page.path}: JSON-LD is missing schema types: {', '.join(sorted(missing_types))}"
            )


def verify_sitemap(
    dist: Path, canonical_base_url: str, pages: list[Page], errors: list[str]
) -> int:
    sitemap_path = dist / "sitemap.xml"
    if not sitemap_path.is_file():
        errors.append(f"missing sitemap: {sitemap_path}")
        return 0
    try:
        root = ET.parse(sitemap_path).getroot()
    except (ET.ParseError, OSError) as exc:
        errors.append(f"{sitemap_path}: invalid XML: {exc}")
        return 0

    namespace = {
        "s": "http://www.sitemaps.org/schemas/sitemap/0.9",
        "xhtml": "http://www.w3.org/1999/xhtml",
    }
    sitemap_alternates: dict[str, dict[str, str]] = {}
    locations: list[str] = []
    for url_node in root.findall("s:url", namespace):
        location_node = url_node.find("s:loc", namespace)
        if location_node is None or not location_node.text:
            errors.append(f"{sitemap_path}: URL entry is missing a location")
            continue
        location = location_node.text.strip()
        locations.append(location)
        alternates: dict[str, str] = {}
        for link in url_node.findall("xhtml:link", namespace):
            language = (link.attrib.get("hreflang") or "").strip().lower()
            href = (link.attrib.get("href") or "").strip()
            if not language or not href:
                errors.append(f"{sitemap_path}: {location} has an incomplete hreflang link")
                continue
            if language in alternates:
                errors.append(
                    f"{sitemap_path}: {location} repeats hreflang {language}"
                )
            alternates[language] = href
        sitemap_alternates[location] = alternates
    if not locations:
        errors.append(f"{sitemap_path}: contains no URL locations")
        return 0
    if len(locations) != len(set(locations)):
        errors.append(f"{sitemap_path}: contains duplicate URL locations")

    pages_by_path = {page.path.resolve(): page for page in pages}
    externally_managed_urls = {canonical_base_url + "/company/"}
    expected_canonical_urls = set(canonical_pages(pages, dist, canonical_base_url)) | externally_managed_urls
    if set(locations) != expected_canonical_urls:
        missing = sorted(expected_canonical_urls - set(locations))
        extra = sorted(set(locations) - expected_canonical_urls)
        if missing:
            errors.append(f"{sitemap_path}: missing canonical URLs: {', '.join(missing)}")
        if extra:
            errors.append(f"{sitemap_path}: contains non-canonical URLs: {', '.join(extra)}")
    for location in locations:
        parsed = urlparse(location)
        if parsed.scheme != "https" or not parsed.netloc:
            errors.append(f"{sitemap_path}: location is not absolute HTTPS: {location}")
            continue
        if location in externally_managed_urls:
            if sitemap_alternates.get(location):
                errors.append(f"{sitemap_path}: externally managed URL must not declare local hreflang links: {location}")
            continue
        target = target_file(location, dist, canonical_base_url)
        if target is None or not target.is_file():
            errors.append(f"{sitemap_path}: location has no generated page: {location}")
            continue
        page = pages_by_path.get(target.resolve())
        if page is None:
            errors.append(f"{sitemap_path}: location does not resolve to parsed HTML: {location}")
        elif page.canonical != location:
            errors.append(
                f"{sitemap_path}: {location} resolves to a page canonicalized as {page.canonical!r}"
            )
        elif sitemap_alternates.get(location) != page.alternates:
            errors.append(
                f"{sitemap_path}: {location} hreflang set does not match HTML; "
                f"sitemap={sitemap_alternates.get(location)!r}, html={page.alternates!r}"
            )

    robots_path = dist / "robots.txt"
    if not robots_path.is_file():
        errors.append(f"missing robots.txt: {robots_path}")
    else:
        robots = robots_path.read_text(encoding="utf-8")
        expected = f"Sitemap: {canonical_base_url}/sitemap.xml"
        if expected not in robots.splitlines():
            errors.append(f"{robots_path}: missing exact sitemap directive {expected!r}")
    return len(locations)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dist", type=Path, help="generated site directory")
    parser.add_argument("base_url", help="deployment base URL used by internal assets and links")
    parser.add_argument(
        "--canonical-base-url",
        help="expected canonical origin; defaults to the deployment base URL",
    )
    parser.add_argument(
        "--expect-noindex",
        action="store_true",
        help="require noindex on every HTML page (for a public mirror)",
    )
    parser.add_argument(
        "--minimum-static-frame-cards",
        type=int,
        default=29,
        help="minimum static frame cards required on each localized homepage (default: 29)",
    )
    args = parser.parse_args()

    try:
        base_url = normalize_base_url(args.base_url)
        canonical_base_url = normalize_base_url(args.canonical_base_url or args.base_url)
    except ValueError as exc:
        parser.error(str(exc))
    dist = args.dist.resolve()
    if not dist.is_dir():
        parser.error(f"dist directory does not exist: {dist}")

    errors: list[str] = []
    pages = parse_pages(dist, errors)
    verify_page_metadata(
        pages, dist, canonical_base_url, args.expect_noindex, errors
    )
    verify_internal_urls(pages, dist, base_url, errors)
    verify_hreflang(pages, dist, canonical_base_url, errors)
    verify_home_pages(
        pages, dist, canonical_base_url, args.minimum_static_frame_cards, errors
    )
    sitemap_count = verify_sitemap(dist, canonical_base_url, pages, errors)

    if errors:
        print(f"SEO verification failed with {len(errors)} issue(s):", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1

    json_ld_count = sum(len(page.json_ld) for page in pages)
    print(
        f"SEO verification passed: {len(pages)} HTML pages, "
        f"{sitemap_count} sitemap URLs, {json_ld_count} JSON-LD blocks."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
