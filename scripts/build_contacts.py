"""Public contact details of Green councillors, from councils' modern.gov sites.

    python3 scripts/build_contacts.py

Councils come from the Democracy Club export of every Green ever elected
(.cache/dc-green-elected.csv): each local election since May 2021 names one council, by its
Democracy Club slug (local.<slug>.<date>). Official names come from Democracy Club's
organisations API.

For each council the script finds a modern.gov host. The GOV.UK local-authority API gives the
council's homepage and so its domain; usual modern.gov host names on that domain are tried
(democracy., moderngov., committees., ... and <name>.moderngov.co.uk), then the homepage and its
councillors page are read for links to modern.gov pages (mgMemberIndex.aspx and the like). A host
counts when /mgWebService.asmx/GetCouncillorsByWard answers with XML. Councils on other systems
(CMIS, Jadu, their own pages) are recorded with host null and are not scraped.

From GetCouncillorsByWard it keeps councillors whose party or group mentions "Green", and for
each only: name as given, ward, party (and group, when different), the work email, the work
phone or else the work mobile, and the mgUserInfo.aspx profile link. Addresses, photos, home
contact details and every other field are dropped.

Every request sends User-Agent: find-my-local-party, times out after 15 s, runs at most 4 at a
time, and its raw answer (or the error) is kept under .cache/moderngov/, so a rerun reads the
cache and does not hit the councils again. Delete that folder to fetch afresh.

Writes .cache/contacts.json:
  {"<dc slug>": {"council": name, "host": host or null,
                 "councillors": [{"name", "ward", "party", "email", "phone", "url"}]}}
"""

import csv
import hashlib
import json
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".cache")
RAW = os.path.join(CACHE, "moderngov")
SOURCE = os.path.join(CACHE, "dc-green-elected.csv")
OUT = os.path.join(CACHE, "contacts.json")
UA = {"User-Agent": "find-my-local-party"}
TIMEOUT = 15
WORKERS = 4  # one council per worker, its requests in turn: at most 4 requests at once
SINCE = "2021-05-01"
SSL = ssl.create_default_context()
SERVICE = "/mgWebService.asmx/GetCouncillorsByWard"
PREFIXES = ["democracy", "moderngov", "committees", "councillors", "mgov", "democratic",
            "democraticservices", "meetings", "modgov", "councilmeetings", "decisions"]
MG_LINK = re.compile(r"https?://([a-z0-9.-]+)/(?:[a-z0-9_/-]*/)?(?:mg[A-Za-z]+|ie[A-Za-z]+)\.aspx", re.I)
# GOV.UK slugs that Democracy Club spells differently (checked December 2026).
GOVUK_ALIASES = {
    "county-durham": ["durham"],
    "city-of-lincoln": ["lincoln"],
    "kings-lynn-and-west-norfolk": ["kings-lynn-west-norfolk", "kings-lynn-and-west-norfolk"],
    "bournemouth-christchurch-and-poole": ["bournemouth-christchurch-poole"],
}


def cached_get(url):
    """GET a URL once; the answer ({url, final, status, body} or {url, error}) is cached on disk."""
    key = re.sub(r"[^a-z0-9]+", "_", url.lower().split("://", 1)[-1])[:80]
    path = os.path.join(RAW, f"{key}-{hashlib.sha1(url.encode()).hexdigest()[:10]}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=SSL) as r:
            body = r.read(8_000_000).decode("utf-8", "replace")
            rec = {"url": url, "final": r.geturl(), "status": r.status, "body": body}
    except urllib.error.HTTPError as e:
        rec = {"url": url, "final": e.geturl() if hasattr(e, "geturl") else url,
               "status": e.code, "error": f"HTTP {e.code}"}
    except Exception as e:  # DNS, TLS, timeouts, resets: all mean "not here"
        rec = {"url": url, "error": f"{type(e).__name__}: {e}"[:300]}
    os.makedirs(RAW, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
    return rec



def get_json(url):
    rec = cached_get(url)
    if "body" not in rec:
        return None
    try:
        return json.loads(rec["body"])
    except ValueError:
        return None


def councils():
    """Democracy Club slugs of every council with a Green elected since SINCE."""
    with open(SOURCE, newline="", encoding="utf-8") as f:
        return sorted({r["election_id"].split(".")[1] for r in csv.DictReader(f)
                       if r["election_id"].startswith("local.") and r["election_date"] >= SINCE})


def dc_names():
    """slug -> official name, preferring the current organisation when a slug was reused."""
    names, url, seen = {}, "https://elections.democracyclub.org.uk/api/organisations/?limit=100", set()
    while url and url not in seen:
        seen.add(url)
        page = get_json(url)
        if not page:
            break
        for o in page["results"]:
            rank = o["end_date"] or "9999"  # current organisations win, then the latest
            if o["slug"] not in names or rank > names[o["slug"]][1]:
                names[o["slug"]] = (o["official_name"], rank)
        url = (page.get("next") or "").replace("http://", "https://") or None
    return {k: v[0] for k, v in names.items()}


def govuk_variants(slug):
    out = [slug] + GOVUK_ALIASES.get(slug, [])
    for v in (slug.replace("-and-", "-"), re.sub(r"^city-of-", "", slug), slug + "-city",
              re.sub(r"^county-", "", slug)):
        if v not in out:
            out.append(v)
    return out


def homepage(slug):
    for v in govuk_variants(slug):
        data = get_json(f"https://www.gov.uk/api/local-authority/{v}")
        la = (data or {}).get("local_authority") or {}
        if la.get("homepage_url"):
            return la["homepage_url"]
    return None


def domain_of(url):
    host = urllib.parse.urlsplit(url).hostname or ""
    return re.sub(r"^(www\d?|new|beta)\.", "", host.lower())


def is_moderngov(host):
    """The parsed GetCouncillorsByWard root when the host answers it with XML, else None."""
    rec = cached_get(f"https://{host}{SERVICE}")
    body = rec.get("body") or ""
    if "<councillorsbyward" not in body[:500]:
        return None
    try:
        return ET.fromstring(body.encode("utf-8"))
    except ET.ParseError:
        return None


def links_to_moderngov(url):
    """Hosts of modern.gov pages linked from a page, plus the page's councillors link."""
    rec = cached_get(url)
    html = rec.get("body") or ""
    hosts = [h.lower() for h in MG_LINK.findall(html)]
    more = None
    for href in re.findall(r'href="([^"]+)"', html):
        if re.search(r"councillor|your-council|democracy", href, re.I) and not href.startswith("mailto"):
            more = urllib.parse.urljoin(rec.get("final") or url, href)
            break
    return list(dict.fromkeys(hosts)), more


def find_host(slug, home):
    """The council's modern.gov host and its parsed answer, or (None, None)."""
    tried = set()

    def attempt(host):
        if not host or host in tried:
            return None
        tried.add(host)
        root = is_moderngov(host)
        return (host, root) if root is not None else None

    domains = []
    if home:
        domains.append(domain_of(home))
    for guess in (slug.replace("-", "") + ".gov.uk", slug + ".gov.uk"):
        if guess not in domains:
            domains.append(guess)
    names = list(dict.fromkeys([d.split(".")[0] for d in domains] + [slug.replace("-", "")]))
    # 1. links from the homepage and its councillors page
    if home:
        hosts, more = links_to_moderngov(home)
        if not hosts and more and domain_of(more) == domain_of(home):
            hosts, _ = links_to_moderngov(more)
        for h in hosts:
            if (found := attempt(h)):
                return found
    # 2. usual host names on the council's domain, then hosted modern.gov
    for d in domains:
        for p in PREFIXES:
            if (found := attempt(f"{p}.{d}")):
                return found
    for n in names:
        if (found := attempt(f"{n}.moderngov.co.uk")):
            return found
    return None, None


def text(el, path):
    t = el.findtext(path)
    t = " ".join(t.split()) if t else ""
    return t or None


def greens(host, root):
    out = []
    for ward in root.iter("ward"):
        wardname = text(ward, "wardtitle")
        for c in ward.iter("councillor"):
            party, group = text(c, "politicalpartytitle"), text(c, "politicalgrouptitle")
            if "green" not in f"{party or ''} {group or ''}".lower():
                continue
            label = party if not group or (party and group.lower() == party.lower()) else (
                group if not party else f"{party} / {group}")
            cid = text(c, "councillorid")
            work = c.find("workaddress")
            email = phone = None
            if work is not None:
                email = text(work, "email")
                phone = text(work, "phone") or text(work, "mobile")
            out.append({
                "name": text(c, "fullusername"),
                "ward": wardname,
                "party": label,
                "email": email.lower() if email and "@" in email else None,
                "phone": phone,
                "url": f"https://{host}/mgUserInfo.aspx?UID={cid}" if cid and cid.isdigit() else None,
            })
    return out


def build(slug, names):
    home = homepage(slug)
    host, root = find_host(slug, home)
    result = {"council": names.get(slug) or slug, "host": host,
              "councillors": greens(host, root) if root is not None else []}
    print(f"  {slug:40} {host or '-':45} {len(result['councillors'])}", file=sys.stderr)
    return slug, result


def main():
    slugs = councils()
    names = dc_names()
    print(f"{len(slugs)} councils", file=sys.stderr)
    with ThreadPoolExecutor(WORKERS) as pool:
        results = dict(pool.map(lambda s: build(s, names), slugs))
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

    found = [s for s, r in results.items() if r["host"]]
    cllrs = [c for r in results.values() for c in r["councillors"]]
    print(f"\n{len(found)}/{len(results)} councils have a modern.gov host")
    print(f"{len(cllrs)} Green councillors, {sum(1 for c in cllrs if c['email'])} with an email, "
          f"{sum(1 for c in cllrs if c['phone'])} with a phone")
    print("No host: " + ", ".join(s for s, r in results.items() if not r["host"]))
    print(f"Wrote {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    main()
