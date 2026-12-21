"""Public contact details of Green councillors, from councils' modern.gov sites.

    python3 scripts/build_contacts.py

Councils come from the Democracy Club export of every Green ever elected
(.cache/dc-green-elected.csv): each local election since May 2021 names one council, by its
Democracy Club slug (local.<slug>.<date>). Official names come from Democracy Club's
organisations API; councils it marks as abolished (Cumbria) are listed with host null.

For each council the script finds a modern.gov host. The GOV.UK local-authority API gives the
council's homepage and so its domain. The homepage and up to four of its council pages are read
for links to modern.gov pages (mgMemberIndex.aspx and the like, also in redirect scripts), then
usual host names on the domain are tried (democracy., moderngov., edemocracy., ... and
<name>.moderngov.co.uk). A host counts when /mgWebService.asmx/GetCouncillorsByWard answers with
XML. Councils on other systems (CMIS, Jadu, their own pages), and sites that refuse the request,
are recorded with host null and are not scraped. When two councils share one site (Adur and
Worthing), each keeps only councillors in its own wards, from Democracy Club's ward lists.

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
import datetime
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
TODAY = datetime.date.today().isoformat()
SSL = ssl.create_default_context()
SERVICE = "/mgWebService.asmx/GetCouncillorsByWard"
PREFIXES = ["democracy", "moderngov", "committees", "councillors", "mgov", "democratic", "edemocracy",
            "democraticservices", "meetings", "modgov", "minutes", "www.minutes", "mycouncil",
            "decisionmaking", "committeeadmin", "councilmeetings", "decisions"]
MG_LINK = re.compile(r"https?://[a-z0-9.-]+/(?:[a-z0-9_/-]*/)?(?:mg|ie)[A-Za-z]+\.aspx", re.I)
PAGE_WORDS = r"councillor|democra|committee|meetings|your-council|council-and"
HOST_WORDS = r"democra|moderngov|modgov|mgov|committee|councillor|decision|minutes|meeting|mycouncil|cmtt"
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
    """Democracy Club slug -> wards where a Green was elected since SINCE, for every such council."""
    out = {}
    with open(SOURCE, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["election_id"].startswith("local.") and r["election_date"] >= SINCE:
                out.setdefault(r["election_id"].split(".")[1], set()).add(r["post_label"])
    return dict(sorted(out.items()))


def ward_key(name):
    """Loose ward name: 'St Nicolas Ward, Shoreham-by-Sea' and 'Acle (BDC)' -> 'stnicolas', 'acle'."""
    name = re.sub(r"\(.*?\)|,.*$", "", (name or "").lower().replace("&", " and "))
    return re.sub(r"[^a-z]", "", re.sub(r"\b(and|ward|the|division)\b", "", name))


def dc_councils():
    """slug -> Democracy Club local-authority record, the current one when a slug was reused."""
    orgs, url, seen = {}, "https://elections.democracyclub.org.uk/api/organisations/?limit=100", set()
    while url and url not in seen:
        seen.add(url)
        page = get_json(url)
        if not page:
            break
        for o in page["results"]:
            if o["organisation_type"] != "local-authority":  # police forces share some slugs
                continue
            rank = o["end_date"] or "9999"  # current organisations win, then the latest
            if o["slug"] not in orgs or rank > (orgs[o["slug"]]["end_date"] or "9999"):
                orgs[o["slug"]] = o
        url = (page.get("next") or "").replace("http://", "https://") or None
    return orgs


def dc_wards(org):
    """Ward names of a council's current boundaries, from Democracy Club."""
    sets = get_json(org["divisionsets_url"].replace("http://", "https://")) or {}
    current = sorted(sets.get("results", []), key=lambda d: (d["end_date"] is None, d["start_date"]))
    if not current:
        return set()
    detail = get_json(current[-1]["url"].replace("http://", "https://")) or {}
    return {ward_key(d["name"]) for d in detail.get("divisions", [])}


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


def page_links(url):
    """Absolute links on a page, and where the page itself ended up (none if it cannot be read)."""
    rec = cached_get(url)
    base = rec.get("final") or url
    links = [urllib.parse.urljoin(base, h) for h in re.findall(r'href=["\']([^"\'#]+)', rec.get("body") or "")
             if not h.startswith(("mailto:", "tel:", "javascript:"))]
    # modern.gov addresses written anywhere, such as a script that redirects
    links += MG_LINK.findall(rec.get("body") or "")
    return links + ([base] if base != url else [])


def linked_hosts(home):
    """Likely modern.gov hosts linked from the homepage or from up to four of its council pages.

    Links to modern.gov pages (mg*.aspx, ie*.aspx) count wherever they point (shared services
    run one site for two councils) when the host is on the council's domain, on moderngov.co.uk
    or carries the council's name (so a district's link to its county's site is not taken); other
    links only when they stay on the council's domain and the host name looks like a democracy site."""
    dom = domain_of(home)
    own = dom.split(".")[0]
    pages, hosts = [home], []
    links = page_links(home)
    ranked = sorted({u for u in links if domain_of(u) == dom and re.search(PAGE_WORDS, u, re.I)},
                    key=lambda u: (not re.search("councillor", u, re.I), len(u)))
    for url in [home] + ranked[:4]:
        found = links if url == home else page_links(url)
        for u in found:
            host = (urllib.parse.urlsplit(u).hostname or "").lower()
            if not host or "cmis" in host:
                continue
            mine = host.endswith("." + dom) or host.endswith(".moderngov.co.uk") or own in host
            if mine and (MG_LINK.match(u) or re.search(HOST_WORDS, host)):
                hosts.append(host)
        if hosts:
            break
    return list(dict.fromkeys(hosts))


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
    # 1. hosts linked from the council's own pages
    if home:
        for h in linked_hosts(home):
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


def build(slug, orgs, green_wards):
    org = orgs.get(slug) or {}
    result = {"council": org.get("official_name") or slug, "host": None, "councillors": []}
    if org.get("end_date") and org["end_date"] < TODAY:  # abolished: its Greens sit elsewhere now
        result["_ward_match"] = None
        print(f"  {slug:40} abolished {org['end_date']}", file=sys.stderr)
        return slug, result
    home = homepage(slug)
    host, root = find_host(slug, home)
    result.update(host=host, councillors=greens(host, root) if root is not None else [])
    # sanity check, not written out: do the site's wards include any Democracy Club Green ward?
    site_wards = {ward_key(w.findtext("wardtitle")) for w in root.iter("ward")} if root is not None else set()
    result["_ward_match"] = bool(site_wards & {ward_key(w) for w in green_wards})
    print(f"  {slug:40} {host or '-':45} {len(result['councillors'])}", file=sys.stderr)
    return slug, result


def main():
    wards = councils()
    orgs = dc_councils()
    print(f"{len(wards)} councils", file=sys.stderr)
    with ThreadPoolExecutor(WORKERS) as pool:
        results = dict(pool.map(lambda s: build(s, orgs, wards[s]), wards))
    # Two councils sharing one site (Adur and Worthing, say): keep each council's own wards.
    shared = {}
    for s, r in results.items():
        if r["host"]:
            shared.setdefault(r["host"].lower(), []).append(s)
    for host, slugs in shared.items():
        if len(slugs) > 1:
            for s in slugs:
                own = dc_wards(orgs[s])
                results[s]["councillors"] = [c for c in results[s]["councillors"]
                                             if ward_key(c["ward"]) in own]
    mismatched = [s for s, r in results.items() if r.pop("_ward_match") is False and r["host"]]
    abolished = [s for s in results if (orgs.get(s) or {}).get("end_date") and orgs[s]["end_date"] < TODAY]
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)

    found = [s for s, r in results.items() if r["host"]]
    cllrs = [c for r in results.values() for c in r["councillors"]]
    print(f"\n{len(found)}/{len(results)} councils have a modern.gov host")
    print(f"{len(cllrs)} Green councillors, {sum(1 for c in cllrs if c['email'])} with an email, "
          f"{sum(1 for c in cllrs if c['phone'])} with a phone")
    print("No host: " + ", ".join(s for s, r in results.items() if not r["host"] and s not in abolished))
    print("Abolished, skipped: " + ", ".join(abolished))
    print("Shared sites, split by ward: " + "; ".join(
        f"{h} ({', '.join(v)})" for h, v in shared.items() if len(v) > 1))
    print("Host but no Green on it: " + ", ".join(
        s for s, r in results.items() if r["host"] and not r["councillors"]))
    print("Host whose wards match no Democracy Club Green ward (check it): " + ", ".join(mismatched))
    labels = {}
    for r in results.values():
        for c in r["councillors"]:
            labels[c["party"]] = labels.get(c["party"], 0) + 1
    print("Party labels: " + "; ".join(f"{k} ({v})" for k, v in sorted(labels.items(), key=lambda kv: -kv[1])))
    print(f"Wrote {os.path.relpath(OUT, ROOT)}")


if __name__ == "__main__":
    main()
