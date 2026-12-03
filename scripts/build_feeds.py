#!/usr/bin/env python3
"""
Construiește cele 17 feed-uri pe categorii (format RDF/RSS 1.0, ca înainte de 1 dec 2026)
din feed-ul unic https://maritime-union.com/feed.xml (RSS 2.0).

Motiv: din 1 dec 2026 maritime-union.com nu mai publică /rss/<categorie>.
Importurile WP All Import de pe jobsonsea.com (ID 171+) citesc formatul vechi,
cu Unique Identifier = {title[1]}, deci formatul titlului rămâne „[AI Job] <titlu> at <companie>”.

Utilizare: python3 -I scripts/build_feeds.py <feed.xml> <director_feeds> [<commit_rezerva>]
Iese cu cod != 0 și NU scrie nimic dacă feed-ul sursă e gol sau invalid.
"""
import html
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

# Joburile cu ID <= acesta au fost deja procesate de sistemul vechi (max ID din feed-urile din 30 nov).
# Le sărim ca să nu apară duplicate: titlurile vechi aveau sufixul „at <companie>”, cele noi nu îl mai au.
MAX_OLD_ID = 233670

CONTENT_NS = "{http://purl.org/rss/1.0/modules/content/}encoded"

# Ordinea contează: prima regulă potrivită câștigă. Se caută în titlu + categorii.
RULES = [
    ("cadets", r"\bcadets?\b|apprentice|trainee"),
    ("security", r"security|\bguards?\b|\bpso\b|qhse"),
    ("yachts-jobs", r"\byachts?\b"),
    ("passenger-cruise", r"cruise|passenger|ferry"),
    ("catering-staff", r"\bcooks?\b|steward|messman|\bchef\b|bartender|galley|waiter|hotel|catering"),
    ("electricians-jobboard", r"\beto\b|electrician|electrical|electro|\be&(amp;)?i\b|instrument"),
    ("offshore", r"offshore|\bdp[123]?\b|\bdpo\b|ahts|\bpsv\b|fpso|jack-?up|supply|crew boat|drill ?ship|\bcsov\b|\bdsv\b|\bplv\b|barge"),
    ("oil-gas", r"oil ?(&|and|&amp;) ?gas|\brigs?\b|drilling|driller|roughneck|\bwell\b"),
    ("tanker-fleet", r"tanker|\blng\b|\blpg\b|chemical|gas carrier"),
    ("onshore", r"onshore|shore-?based|superintendent|port captain|manager|shipyard|dry ?dock|construction"),
    ("engine-officers", r"engineer|\b[234]e\b"),
    ("engine-ratings", r"motorman|oiler|wiper|fitter|pumpman|mechanic|welder"),
    ("deck-officers", r"\bmaster\b|captain|\bofficer\b|\bmate\b"),
    ("deck-ratings", r"\bab\b|able seam|ordinary seam|\bos\b|bosun|deck ?hand|crane operator|rigger"),
    ("full-crew", r"various|multiple|crew|vacancies|positions"),
]
FALLBACK_COMPANY = "companies-jobs"
FALLBACK = "careers"
ALL_FEEDS = sorted({r[0] for r in RULES} | {FALLBACK_COMPANY, FALLBACK})
assert len(ALL_FEEDS) == 17, ALL_FEEDS

COUNTRIES = [
    "Afghanistan", "Albania", "Algeria", "Angola", "Argentina", "Australia", "Austria", "Azerbaijan",
    "Bahamas", "Bahrain", "Bangladesh", "Belgium", "Benin", "Brazil", "Brunei", "Bulgaria", "Cambodia",
    "Cameroon", "Canada", "Chile", "China", "Colombia", "Croatia", "Cyprus", "Denmark", "Djibouti",
    "Egypt", "Equatorial Guinea", "Estonia", "Fiji", "Finland", "France", "Gabon", "Georgia", "Germany",
    "Ghana", "Gibraltar", "Greece", "Guyana", "Hong Kong", "Iceland", "India", "Indonesia", "Iran", "Iraq",
    "Ireland", "Israel", "Italy", "Ivory Coast", "Jamaica", "Japan", "Jordan", "Kazakhstan", "Kenya",
    "Kuwait", "Latvia", "Lebanon", "Liberia", "Libya", "Lithuania", "Madagascar", "Malaysia", "Maldives",
    "Malta", "Mauritania", "Mauritius", "Mexico", "Monaco", "Montenegro", "Morocco", "Mozambique",
    "Myanmar", "Namibia", "Netherlands", "New Zealand", "Nigeria", "Norway", "Oman", "Pakistan", "Panama",
    "Papua New Guinea", "Peru", "Philippines", "Poland", "Portugal", "Qatar", "Romania", "Russia",
    "Saudi Arabia", "Senegal", "Serbia", "Seychelles", "Sierra Leone", "Singapore", "Slovenia", "Somalia",
    "South Africa", "South Korea", "Spain", "Sri Lanka", "Sudan", "Suriname", "Sweden", "Switzerland",
    "Taiwan", "Tanzania", "Thailand", "Togo", "Trinidad and Tobago", "Tunisia", "Turkey", "Ukraine",
    "United Arab Emirates", "United Kingdom", "United States", "Uruguay", "Venezuela", "Vietnam", "Yemen",
]
COUNTRY_ALIASES = {
    "UAE": "United Arab Emirates", "U.A.E.": "United Arab Emirates", "Dubai": "United Arab Emirates",
    "Abu Dhabi": "United Arab Emirates", "USA": "United States", "U.S.A.": "United States", "US": "United States",
    "UK": "United Kingdom", "U.K.": "United Kingdom", "KSA": "Saudi Arabia", "Korea": "South Korea",
    "Türkiye": "Turkey",
}
_COUNTRY_NAMES = sorted(list(COUNTRIES) + list(COUNTRY_ALIASES), key=len, reverse=True)
_COUNTRY_RX = "|".join(re.escape(c) for c in _COUNTRY_NAMES)
# În titlu: orice țară. În descriere: doar după „in/at/near/off/from” (evită „Malta flagged”, „Indonesian crew”).
_RX_TITLE_COUNTRY = re.compile(rf"(?<![\w.])({_COUNTRY_RX})(?![\w])")
_RX_DESC_COUNTRY = re.compile(rf"\b(?:in|at|near|off|from)\s+(?:the\s+)?({_COUNTRY_RX})(?![\w])")


def canon_country(name):
    return COUNTRY_ALIASES.get(name, name)


def find_location(loc_field, cats, title, description):
    """Ordinea surselor: rândul Location/Area, <category> cu nume de țară, titlul, descrierea."""
    if loc_field:
        return loc_field.split(" / ")[0].strip()
    for c in cats:
        if c in COUNTRIES or c in COUNTRY_ALIASES:
            return canon_country(c)
    m = _RX_TITLE_COUNTRY.search(title)
    if m:
        return canon_country(m.group(1))
    m = _RX_DESC_COUNTRY.search(description)
    if m:
        return canon_country(m.group(1))
    return ""


FEED_TITLES = {
    "cadets": "Cadets", "careers": "Careers", "catering-staff": "Catering Staff",
    "companies-jobs": "Companies Jobs", "deck-officers": "Deck Officers", "deck-ratings": "Deck Ratings",
    "electricians-jobboard": "Electricians", "engine-officers": "Engine Officers",
    "engine-ratings": "Engine Ratings", "full-crew": "Full Crew", "offshore": "Offshore",
    "oil-gas": "Oil & Gas", "onshore": "Onshore", "passenger-cruise": "Passenger & Cruise",
    "security": "Security", "tanker-fleet": "Tanker Fleet", "yachts-jobs": "Yachts",
}


def text(el, tag):
    node = el.find(tag)
    return (node.text or "").strip() if node is not None else ""


def parse_items(path):
    root = ET.parse(path).getroot()
    items = root.findall("./channel/item")
    if not items:
        raise SystemExit("EROARE: feed-ul sursă nu are niciun <item>")
    out = []
    for it in items:
        link = text(it, "link")
        m = re.search(r"/job/(\d+)", link)
        if not m:
            print(f"SKIP fără ID în link: {link!r}")
            continue
        job_id = int(m.group(1))
        content = text(it, CONTENT_NS)
        company = ""
        mc = re.match(r"<p><strong>(.*?)</strong>", content)
        if mc:
            company = html.unescape(mc.group(1)).strip()
        plain = html.unescape(re.sub(r"<[^>]+>", "\n", content))
        loc = ""
        ml = re.search(r"^(?:Location|Area):\s*(.+)$", plain, re.M)
        if ml:
            loc = ml.group(1).strip()
        cats = [c.text.strip() for c in it.findall("category") if c.text]
        try:
            dt = parsedate_to_datetime(text(it, "pubDate")).strftime("%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            dt = ""
        title = html.unescape(text(it, "title"))
        description = html.unescape(text(it, "description"))
        out.append({
            "id": job_id,
            "link": f"https://maritime-union.com/job/{job_id}/",
            "title": title,
            "company": company,
            "location": find_location(loc, cats, title, description or plain),
            "cats": cats,
            "content": content,
            "description": description,
            "date": dt,
        })
    return out


def classify(item):
    hay = " ".join([item["title"]] + item["cats"]).lower()
    for feed, rx in RULES:
        if re.search(rx, hay):
            return feed
    hay2 = item["description"].lower()
    for feed, rx in RULES:
        if re.search(rx, hay2):
            return feed
    return FALLBACK_COMPANY if item["company"] else FALLBACK


def rdf(feed, items):
    esc = lambda s: html.escape(s, quote=True)
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/" xmlns:dc="http://purl.org/dc/elements/1.1/">',
        ' <channel rdf:about="https://maritime-union.com/rss.xml">',
        f"  <description>Latest marine jobs for {esc(FEED_TITLES[feed])}</description>",
        "  <link>https://maritime-union.com/</link>",
        "  <title>Maritime Union - Job for Mariners</title>",
        "  <items>",
        "   <rdf:Seq>",
    ]
    lines += [f'    <rdf:li rdf:resource="{esc(i["link"])}"/>' for i in items]
    lines += ["   </rdf:Seq>", "  </items>", " </channel>"]
    for i in items:
        body = i["content"] or f"<p>{html.escape(i['description'])}</p>"
        loc_html = f"<strong>Location:</strong> {html.escape(i['location'])}<br />" if i["location"] else ""
        desc_html = (
            f"{loc_html}"
            f"<strong>Description:</strong><br />\t{body}<br /><br />"
            f'<a href="{i["link"]}">Apply to this job</a><br />'
        )
        # Titlul rămâne în formatul vechi: e Unique Identifier ({title[1]}) în cele 17 importuri.
        title = f"[AI Job] {i['title']} at {i['company']}" if i["company"] else f"[AI Job] {i['title']}"
        lines += [
            f' <item rdf:about="{esc(i["link"])}">',
            f"  <description>{esc(desc_html)}</description>",
            f"  <link>{esc(i['link'])}</link>",
            f"  <title>{esc(title)}</title>",
            f"  <company>{esc(i['company'])}</company>",
            f"  <location>{esc(i['location'])}</location>",
            f"  <dc:date>{esc(i['date'])}</dc:date>",
            " </item>",
        ]
    lines.append("</rdf:RDF>")
    return "\n".join(lines) + "\n"


def main():
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    src, outdir = Path(sys.argv[1]), Path(sys.argv[2])
    fallback_commit = sys.argv[3] if len(sys.argv) == 4 else ""
    items = parse_items(src)
    new = [i for i in items if i["id"] > MAX_OLD_ID]
    print(f"Feed sursă: {len(items)} joburi, noi (ID > {MAX_OLD_ID}): {len(new)}")

    buckets = {f: [] for f in ALL_FEEDS}
    for i in new:
        buckets[classify(i)].append(i)

    # Validare înainte de orice scriere
    rendered = {}
    for feed, its in buckets.items():
        if its:
            xml = rdf(feed, its)
            ET.fromstring(xml.encode("utf-8"))
            rendered[feed] = xml

    outdir.mkdir(parents=True, exist_ok=True)
    for feed in ALL_FEEDS:
        path = outdir / f"{feed}.xml"
        if feed in rendered:
            path.write_text(rendered[feed], encoding="utf-8")
            print(f"{feed}: {len(buckets[feed])} joburi -> scris")
            continue
        # Fără joburi noi: păstrăm fișierul existent dacă e valid, altfel îl restaurăm din commitul de rezervă.
        ok = path.exists() and path.stat().st_size > 0
        if ok:
            print(f"{feed}: 0 joburi noi -> fișier existent păstrat")
        elif fallback_commit:
            data = subprocess.run(["git", "show", f"{fallback_commit}:feeds/{feed}.xml"],
                                  check=True, capture_output=True).stdout
            ET.fromstring(data)
            path.write_bytes(data)
            print(f"{feed}: 0 joburi noi, fișier gol -> restaurat din {fallback_commit[:7]}")
        else:
            raise SystemExit(f"EROARE: {feed}.xml e gol și nu există commit de rezervă")


if __name__ == "__main__":
    main()
