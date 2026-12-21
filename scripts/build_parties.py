"""Green Party local parties for England and Wales, with their areas, from the party's own finder.

    python3 scripts/build_parties.py

The finder at greenparty.org.uk/get-involved/find-your-local-party/ is backed by
data.greenparty.org.uk/api/. For each regional party it gives every local party's boundary
(regionalparty/{id}/, geojson as a Python-repr string), and for a postcode it gives the local
party there with its contact links and its regional party (v1/{postcode}/).

Each 2021 census neighbourhood (LSOA, about 1,600 people) is placed in the local party whose
boundary holds its centre. Its constituency, ward and council come from ONS lookups, so a party's
share of a seat or council is roughly its share of the people there.

The user's own directory (~/repos/green-directory) adds committees that parties publish
themselves, emails and Bluesky links, matched by name. Its council mapping is not used: the
finder's boundaries decide which councils a party covers.

Writes:
  docs/data/parties.json   every party: slug, name, region, links, constituencies, councils, committee
  docs/data/places.json    search index: constituencies, councils and wards with their parties
  docs/data/regions.json   regional parties
  .cache/parties-raw.geojson  full-detail boundaries, simplified by build_geo.sh
"""

import ast
import csv
import json
import os
import sys
import time
import urllib.parse
from collections import Counter, defaultdict

from shapely.geometry import Point, mapping, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

from common import CACHE, GP, arcgis, cache_path, fetch, norm, slugify, write_json

DIRECTORY = os.path.expanduser("~/repos/green-directory/site/data/parties.json")
# Regional party websites, checked December 2026.
REGION_SITES = {
    "London Green Party": "https://london.greenparty.org.uk/",
    "South West Green Party": "https://southwest.greenparty.org.uk/",
    "Eastern Green Party": "https://eastern.greenparty.org.uk/",
    "East Midlands Green Party": "https://eastmidlands.greenparty.org.uk/",
    "West Midlands Green Party": "https://westmidlands.greenparty.org.uk/",
    "North West Green Party": "https://northwest.greenparty.org.uk/",
    "North East Green Party": "https://northeast.greenparty.org.uk/",
    "Yorkshire & Humber Green Party": "https://yorkshireandhumber.greenparty.org.uk/",
    "Wales Green Party": "https://wales.greenparty.org.uk/",
    "South East Green Party": "https://segreens.org.uk/",
}
NATIONAL = {"Wales Green Party"}
# The same party under another name in the user's directory. Only clear renames: where the
# directory's party covers a different area (Chichester & Arun, Rutland & Melton) it is not used.
DIRECTORY_ALIASES = {
    "Durham Green Party": "County Durham Green Party",
    "Farnley & Wortley Ward Green Party": "Farnley & Wortley Green Party",
    "Newcastle upon Tyne Green Party": "Newcastle Green Party",
    "North Tyneside Borough Green Party": "North Tyneside Green Party",
}  # a national party in its own right, shown as such


def tidy_url(url, kind=None):
    url = (url or "").strip()
    if not url:
        return None
    handle = url.lstrip("@").strip("/")
    if kind and not url.startswith(("http", "www.")) and "." not in handle:
        base = {"twitter": "https://x.com/", "facebook": "https://www.facebook.com/",
                "instagram": "https://www.instagram.com/"}[kind]
        return base + handle
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def finder(postcode):
    pc = postcode.replace(" ", "").upper()
    try:
        return fetch(f"{GP}v1/{urllib.parse.quote(pc)}/", cache=f"finder/{pc}.json", tries=2)
    except Exception:
        return None


def local_of(answer):
    for v in (answer or {}).get("constituencies", {}).values():
        if v.get("detailedType") == "Local Party":
            return v
    return None


def nearest_postcodes(points):
    """Nearest postcode to each (lon, lat), from postcodes.io, 100 at a time."""
    out = []
    for i in range(0, len(points), 100):
        batch = [{"longitude": x, "latitude": y, "limit": 1, "radius": 2000} for x, y in points[i:i + 100]]
        res = fetch("https://api.postcodes.io/postcodes", {"geolocations": batch})["result"]
        out += [((r["result"] or [{}])[0]).get("postcode") for r in res]
        time.sleep(0.2)
    return out


def main():
    # 1. Every local party's boundary, from the ten regional files.
    pieces = defaultdict(list)
    region_id_of = {}
    for fn in sorted(os.listdir(CACHE)):
        if not (fn.startswith("region-") and fn.endswith(".json")):
            continue
        rid = fn[len("region-"):-len(".json")]
        for part in fetch(f"{GP}regionalparty/{rid}/", cache=fn):
            g = part["geojson"]
            g = ast.literal_eval(g) if isinstance(g, str) else g
            geom = shape(g).buffer(0)
            if not geom.is_empty:
                name = part["name"].strip()
                pieces[name].append(geom)
                region_id_of[name] = rid
    if len(set(region_id_of.values())) < 10:
        sys.exit("Missing regional files in .cache (region-<id>.json). See README.")
    names = sorted(pieces)
    geoms = {n: unary_union(pieces[n]) for n in names}
    print(f"Local parties: {len(names)} ({sum(len(p) for p in pieces.values())} pieces)")
    shapes = [geoms[n] for n in names]
    tree = STRtree(shapes)

    def party_at(lon, lat):
        pt = Point(lon, lat)
        hits = [i for i in tree.query(pt) if shapes[i].contains(pt)]
        return names[hits[0]] if hits else names[tree.nearest(pt)]

    # 2. Neighbourhoods to parties, with their constituency, ward and council.
    centres = {r["LSOA21CD"]: (r["LONG"], r["LAT"]) for r in arcgis(
        "LSOA_2021_EW_BSC_V4_RUC", "LSOA21CD,LAT,LONG", "lsoa-centres.json", order="FID")}
    pcon = {r["LSOA21CD"]: r["PCON24CD"] for r in arcgis(
        "LSOA21_PCON24_LAD21_EW_LU", "LSOA21CD,PCON24CD", "lsoa-pcon.json")}
    wd = {r["LSOA21CD"]: r for r in arcgis(
        "LSOA21_WD25_LAD25_EW_LU_v2", "LSOA21CD,WD25CD,WD25NM,WD25NMW,LAD25CD,LAD25NM", "lsoa-wd25.json")}
    county = {r["LAD24CD"]: (r["CTY24CD"], r["CTY24NM"]) for r in arcgis(
        "LAD24_CTY24_EN_LU", "LAD24CD,CTY24CD,CTY24NM", "lad-cty24.json")}
    pcon_rows = arcgis("LSOA21_PCON24_LAD21_EW_LU",
                       "LSOA21CD,PCON24CD,PCON24NM", "lsoa-pcon-names.json")
    pcon_names = {r["PCON24CD"]: r["PCON24NM"] for r in pcon_rows}

    in_party = defaultdict(list)
    seat = defaultdict(Counter)      # constituency -> party -> neighbourhoods
    council = defaultdict(Counter)   # council code -> party -> neighbourhoods
    ward = defaultdict(Counter)      # ward code -> party -> neighbourhoods
    council_name, ward_name, ward_council = {}, {}, {}
    for lsoa, (lon, lat) in centres.items():
        if not lsoa.startswith(("E", "W")) or lsoa not in wd:
            continue
        p = party_at(lon, lat)
        in_party[p].append((lon, lat))
        if lsoa in pcon:
            seat[pcon[lsoa]][p] += 1
        w = wd[lsoa]
        council[w["LAD25CD"]][p] += 1
        council_name[w["LAD25CD"]] = w["LAD25NM"]
        ward[w["WD25CD"]][p] += 1
        ward_name[w["WD25CD"]] = w["WD25NM"]
        ward_council[w["WD25CD"]] = w["LAD25CD"]
        cty = county.get(w["LAD25CD"])
        if cty and cty[0].startswith("E10"):  # county councils only, not metropolitan counties
            council[cty[0]][p] += 1
            council_name[cty[0]] = cty[1]
    empty = [n for n in names if not in_party[n]]
    print(f"Neighbourhoods placed: {sum(len(v) for v in in_party.values())}. No neighbourhood centre: {', '.join(empty) or 'none'}")

    # 3. Each party's contact links and regional party, by asking the finder about a postcode inside it.
    samples = {}
    for n in names:
        pts = in_party[n] or [geoms[n].representative_point().coords[0]]
        samples[n] = [pts[i * len(pts) // 4] for i in range(min(4, len(pts)))]
    flat = [(n, pt) for n in names for pt in samples[n]]
    pcs_path = cache_path("sample-postcodes.json")
    if os.path.exists(pcs_path):
        pcs = json.load(open(pcs_path))
    else:
        pcs = nearest_postcodes([pt for _, pt in flat])
        json.dump(pcs, open(pcs_path, "w"))
    info = {}
    for (n, _), pc in zip(flat, pcs):
        if n in info or not pc:
            continue
        ans = finder(pc)
        lp = local_of(ans)
        if lp and lp["name"].strip() == n:
            info[n] = lp
        time.sleep(0.15)
    regions_by_id = {}
    for n, lp in info.items():
        par = lp.get("parent") or {}
        if par.get("ID"):
            regions_by_id[par["ID"]] = par["Name"].strip()
    missing = [n for n in names if n not in info]
    print(f"Finder contact found for {len(info)} parties. Not found: {', '.join(missing) or 'none'}")

    # 4. Extras from the user's directory: committees parties publish, emails, Bluesky.
    directory = {}
    if os.path.exists(DIRECTORY):
        for d in json.load(open(DIRECTORY, encoding="utf-8")):
            if not d.get("former"):
                directory[norm(d["name"])] = d
    matched = 0

    parties = []
    for n in names:
        lp = info.get(n, {})
        c = (lp.get("contact") or [{}])[0]
        rname = regions_by_id.get(region_id_of[n])
        d = directory.get(norm(DIRECTORY_ALIASES.get(n, n)))
        matched += bool(d)
        dl = (d or {}).get("links") or {}
        links = {
            "website": tidy_url(c.get("website")) or tidy_url(dl.get("website")),
            "email": (c.get("email") or "").strip() or dl.get("email"),
            "facebook": tidy_url(c.get("facebook"), "facebook") or dl.get("facebook"),
            "x": tidy_url(c.get("twitter"), "twitter") or dl.get("x_twitter"),
            "instagram": tidy_url(c.get("instagram"), "instagram") or dl.get("instagram"),
            "bluesky": dl.get("bluesky"),
        }
        total = len(in_party[n]) or 1
        seats = sorted(((code, k) for code, cnt in seat.items() for p, k in cnt.items() if p == n), key=lambda x: -x[1])
        councils = sorted(((code, k) for code, cnt in council.items() for p, k in cnt.items() if p == n), key=lambda x: -x[1])
        committee = []
        if d and d.get("committee") and d.get("committee_source") and not d.get("committee_found_elsewhere"):
            committee = [{"role": m["role"], "name": m["name"], **({"email": m["email"]} if m.get("email") else {})}
                         for m in d["committee"] if m.get("name")]
        lon, lat = geoms[n].representative_point().coords[0]
        b = geoms[n].bounds
        parties.append({
            "slug": slugify(n),
            "name": n,
            "code": lp.get("code"),
            "region": rname,
            "links": {k: v for k, v in links.items() if v},
            # Constituencies: [code, name, share of the seat in this party, share of this party in the seat]
            "seats": [[code, pcon_names.get(code, code), round(k / sum(seat[code].values()), 2), round(k / total, 2)] for code, k in seats],
            "councils": [[code, council_name[code], round(k / sum(council[code].values()), 2)] for code, k in councils
                         if k / sum(council[code].values()) >= 0.02 or k / total >= 0.1],
            "committee": committee,
            "committee_source": d.get("committee_source") if committee else None,
            "committee_as_of": d.get("committee_as_of") if committee else None,
            "centre": [round(lon, 4), round(lat, 4)],
            "bbox": [round(x, 3) for x in b],
        })
    print(f"Directory matches: {matched} of {len(names)}")
    slugs = Counter(p["slug"] for p in parties)
    assert all(v == 1 for v in slugs.values()), [s for s, v in slugs.items() if v > 1]

    # 5. The search index: every constituency, council and ward, with its parties.
    slug_of = {p["name"]: p["slug"] for p in parties}

    def ranked(cnt):
        t = sum(cnt.values())
        return [[slug_of[p], round(k / t, 2)] for p, k in cnt.most_common() if k / t >= 0.05 or p == cnt.most_common(1)[0][0]]

    places = {
        "seats": [[code, pcon_names.get(code, code), ranked(cnt)] for code, cnt in sorted(seat.items())],
        "councils": [[code, council_name[code], ranked(cnt)] for code, cnt in sorted(council.items())],
        "wards": [[code, ward_name[code], council_name[ward_council[code]], ranked(cnt)] for code, cnt in sorted(ward.items())],
    }
    regions = []
    for rid, rname in sorted(regions_by_id.items(), key=lambda x: x[1]):
        regions.append({"slug": slugify(rname), "name": rname, "national": rname in NATIONAL,
                        "website": REGION_SITES.get(rname)})
    write_json("parties.json", parties)
    write_json("places.json", places)
    write_json("regions.json", regions)
    # A plain name -> slug list, for other sites (the selections tracker) to link here.
    write_json("slugs.json", {p["name"]: p["slug"] for p in parties})

    # Full-detail boundaries for build_geo.sh to simplify.
    region_name = {n: regions_by_id.get(region_id_of[n]) for n in names}
    fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"slug": slug_of[n], "name": n, "region": slugify(region_name[n] or "")},
         "geometry": mapping(geoms[n])} for n in names]}
    with open(cache_path("parties-raw.geojson"), "w") as f:
        json.dump(fc, f)
    print("Wrote .cache/parties-raw.geojson")


if __name__ == "__main__":
    main()
