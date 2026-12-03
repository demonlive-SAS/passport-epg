#!/usr/bin/env python3
"""
Build an XMLTV guide (passport.xml.gz) from tvpassport.com station pages.

Usage:
    python passport.py                       # 3 days, channels.json -> passport.xml.gz
    python passport.py --days 7 --delay 2
    python passport.py --tz America/Chicago  # timezone the site is serving times in

channels.json format:
[
  {"id": "Example.us", "name": "Example Channel", "site_id": "<path after /stations/ on tvpassport.com>"}
]
"""
import argparse
import gzip
import json
import logging
import sys
import time
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.tvpassport.com/tv-listings/stations"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

log = logging.getLogger("passport")


def fetch(session, url, retries=3, backoff=5):
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, headers=HEADERS, timeout=30)
            if r.status_code == 200:
                return r.text
            log.warning("HTTP %s for %s (attempt %d)", r.status_code, url, attempt)
        except requests.RequestException as e:
            log.warning("Request error for %s: %s (attempt %d)", url, e, attempt)
        time.sleep(backoff * attempt)
    return None


def parse_listings(html, src_tz):
    """Return list of dicts: start, stop (aware datetimes), title, sub, desc, category."""
    soup = BeautifulSoup(html, "html.parser")
    # html.parser lower-cases attribute names, so data-showName -> data-showname
    items = soup.select(".station-listings .list-group-item[data-st]") or soup.select(
        "[data-st][data-duration]"
    )
    programs = []
    for el in items:
        try:
            start = datetime.strptime(el["data-st"], "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=src_tz
            )
            duration = int(el.get("data-duration", 0) or 0)
        except (KeyError, ValueError):
            continue
        if duration <= 0:
            continue
        title = (el.get("data-showname") or "").strip()
        if not title:
            continue
        programs.append(
            {
                "start": start,
                "stop": start + timedelta(minutes=duration),
                "title": title,
                "sub": (el.get("data-episodetitle") or "").strip(),
                "desc": (el.get("data-description") or "").strip(),
                "category": (el.get("data-showtype") or "").strip(),
            }
        )
    return programs


def fmt(dt):
    return dt.strftime("%Y%m%d%H%M%S %z")


def build_xml(channels, programs_by_channel):
    tv = ET.Element(
        "tv",
        {
            "generator-info-name": "passport.py",
            "source-info-name": "tvpassport.com",
        },
    )
    for ch in channels:
        c = ET.SubElement(tv, "channel", id=ch["id"])
        ET.SubElement(c, "display-name").text = ch["name"]

    for ch in channels:
        seen = set()
        for p in sorted(programs_by_channel.get(ch["id"], []), key=lambda x: x["start"]):
            key = (p["start"], p["title"])
            if key in seen:
                continue
            seen.add(key)
            e = ET.SubElement(
                tv,
                "programme",
                start=fmt(p["start"]),
                stop=fmt(p["stop"]),
                channel=ch["id"],
            )
            ET.SubElement(e, "title", lang="en").text = p["title"]
            if p["sub"]:
                ET.SubElement(e, "sub-title", lang="en").text = p["sub"]
            if p["desc"]:
                ET.SubElement(e, "desc", lang="en").text = p["desc"]
            if p["category"]:
                ET.SubElement(e, "category", lang="en").text = p["category"]
    ET.indent(tv)
    return tv


def main():
    ap = argparse.ArgumentParser(description="Scrape tvpassport.com into XMLTV")
    ap.add_argument("--channels", default="channels.json")
    ap.add_argument("--output", default="passport.xml.gz")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--delay", type=float, default=1.5, help="seconds between requests")
    ap.add_argument("--tz", default="America/New_York", help="timezone of times on the site")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    with open(args.channels, encoding="utf-8") as f:
        channels = json.load(f)

    src_tz = ZoneInfo(args.tz)
    today = datetime.now(src_tz).date()
    session = requests.Session()
    programs_by_channel = {}
    total = 0

    for ch in channels:
        progs = []
        for d in range(args.days):
            date = today + timedelta(days=d)
            url = f"{BASE_URL}/{ch['site_id'].strip('/')}/{date.isoformat()}"
            log.info("Fetching %s %s", ch["id"], date)
            html = fetch(session, url)
            if html:
                found = parse_listings(html, src_tz)
                log.debug("  %d programmes", len(found))
                progs.extend(found)
            time.sleep(args.delay)
        programs_by_channel[ch["id"]] = progs
        total += len(progs)

    if total == 0:
        log.error("No programmes scraped; not overwriting %s", args.output)
        sys.exit(1)

    tv = build_xml(channels, programs_by_channel)
    xml_bytes = ET.tostring(tv, encoding="utf-8", xml_declaration=True)
    with gzip.open(args.output, "wb") as gz:
        gz.write(xml_bytes)
    log.info("Wrote %s (%d programmes, %d channels)", args.output, total, len(channels))


if __name__ == "__main__":
    main()
