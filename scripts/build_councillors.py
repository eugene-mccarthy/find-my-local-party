"""Green councillors and other Green elected representatives in England and Wales.

    python3 scripts/build_councillors.py

Who: Democracy Club's record of every Green elected (candidates.democracyclub.org.uk, export
cached in .cache/dc-green-elected.csv). Councillors serve four years, so a ward keeps the Greens
elected there since four years ago. Where the user's directory (December 2026) counts Greens in a
ward whose last election was earlier (postponed county elections), the last Greens elected there
are kept too.

Where: EveryElection (elections.democracyclub.org.uk) gives each ballot's ward or division code.
Ward boundaries come from the ONS (May 2026 wards and county divisions).

Contacts: .cache/contacts.json from build_contacts.py (council modern.gov sites). Where a
council's modern.gov site lists its councillors, it is taken as current: a Green it no longer
lists as Green is dropped, and a Green it lists who Democracy Club missed (a by-election or a
change of party) is added when the ward can be matched by name.

Writes docs/data/councillors.json and docs/data/wards.geojson.
"""

import csv
import json
import os
import re
import urllib.parse
from collections import Counter, defaultdict
from datetime import date

from shapely.geometry import Point, mapping, shape
from shapely.strtree import STRtree

from common import CACHE, DATA, ONS, cache_path, fetch, write_json

TODAY = date.today()
CUTOFF = TODAY.replace(year=TODAY.year - 4).isoformat()
DIRECTORY = os.path.expanduser("~/repos/green-directory/site/data/parties.json")
# Wards with no boundary yet (new councils, new divisions): the district council they lie in,
# whose main local party they get. Checked by hand, December 2026.
DISTRICT_OF = {
    ("East Surrey Council", None): "Reigate and Banstead",  # its Green wards are all in Redhill, Reigate and Banstead
    ("Suffolk County Council", "Hadleigh"): "Babergh",
}
DIR_WARDS = os.path.expanduser("~/repos/green-directory/site/data/wards.json")


def ee(ballot):
    try:
        return fetch(f"https://elections.democracyclub.org.uk/api/elections/{ballot}/", cache=f"ee/{ballot}.json", tries=2)
    except Exception:
        return None


def boundaries(service, field, codes, cache):
    """Ward or division shapes by code, 40 at a time, from the ONS."""
    path = cache_path(cache)
    have = json.load(open(path)) if os.path.exists(path) else {}
    todo = sorted(c for c in codes if c not in have)
    for i in range(0, len(todo), 40):
        chunk = todo[i:i + 40]
        where = f"{field} IN ({','.join(repr(c) for c in chunk)})"
        q = urllib.parse.urlencode({"where": where, "outFields": field, "outSR": 4326,
                                    "geometryPrecision": 5, "f": "geojson"})
        res = fetch(f"{ONS}{service}/FeatureServer/0/query?{q}")
        for f in res.get("features", []):
            have[f["properties"][field]] = f["geometry"]
        for c in chunk:
            have.setdefault(c, None)
    json.dump(have, open(path, "w"))
    return {c: g for c, g in have.items() if g and c in codes}


TITLES = {"mr", "mrs", "ms", "miss", "dr", "councillor", "mx", "prof", "professor", "rev", "sir", "dame", "obe", "mbe",
          "cbe", "bem", "jp", "dl", "mp", "ms", "phd", "ma", "msc", "bsc", "ba", "frsa", "llb", "fca", "rn", "hon"}


def name_key(name):
    """Forename initial and surname, for matching one source's names to another's."""
    words = [w for w in re.sub(r"[^a-z\- ]", " ", name.lower().replace("cllr", "")).split()
             if w not in TITLES]
    return (words[0][0], words[-1]) if words else ("", "")


def tidy_ward(name):
    return " ".join(re.sub(r"\b(ed|ward|division)\b", "", name.lower().replace("&", "and").replace("'", "")).split())


def main():
    rows = [r for r in csv.DictReader(open(os.path.join(CACHE, "dc-green-elected.csv"), encoding="utf-8"))
            if r["election_date"] >= "2021-05-01"]
    parties = json.load(open(os.path.join(DATA, "parties.json")))
    places = json.load(open(os.path.join(DATA, "places.json")))
    by_slug = {p["slug"]: p for p in parties}
    seat_party = {code: ps[0][0] for code, _, ps in places["seats"]}
    ward_party = {code: ps[0][0] for code, _, _, ps in places["wards"]}

    # Party shapes, for wards that the ONS lookup does not know (new in 2026, county divisions).
    raw = json.load(open(cache_path("parties-raw.geojson")))
    pshapes = [shape(f["geometry"]) for f in raw["features"]]
    pslugs = [f["properties"]["slug"] for f in raw["features"]]
    ptree = STRtree(pshapes)

    def party_at(pt):
        hits = [i for i in ptree.query(pt) if pshapes[i].contains(pt)]
        return pslugs[hits[0]] if hits else pslugs[ptree.nearest(pt)]

    # Greens counted per ward by the user's directory, December 2026.
    held = {}
    if os.path.exists(DIRECTORY):
        for d in json.load(open(DIRECTORY, encoding="utf-8")):
            for h in (d.get("held") or []) + (d.get("county") or []):
                if h.get("code"):
                    held[h["code"]] = max(held.get(h["code"], 0), h.get("green") or 0)

    # 1. Councillors by ward.
    by_div = defaultdict(list)
    others = []
    for r in rows:
        kind = r["election_id"].split(".")[0]
        e = ee(r["ballot_paper_id"]) or {}
        div = e.get("division") or {}
        org = e.get("organisation") or {}
        ident = div.get("official_identifier") or ""
        gss = ident[4:] if ident.startswith("gss:") else None
        ended = (div.get("divisionset") or {}).get("end_date")
        if kind == "local" and ended and ended < TODAY.isoformat():
            continue  # elected on wards that have since been redrawn
        if kind == "local":
            key = gss or ident or r["ballot_paper_id"].rsplit(".", 1)[0]
            by_div[key].append({**r, "gss": gss, "ward": div.get("name") or r["post_label"],
                                "council": org.get("official_name") or org.get("common_name"),
                                "org": r["election_id"].split(".")[1]})
        else:
            others.append({**r, "gss": gss, "kind": kind, "org_name": org.get("official_name")})

    wards = {}
    for key, rs in by_div.items():
        recent = [r for r in rs if r["election_date"] >= CUTOFF]
        if not recent and held.get(key):
            last = max(r["election_date"] for r in rs)
            recent = [r for r in rs if r["election_date"] == last]
        if not recent:
            continue
        people = {}
        for r in sorted(recent, key=lambda r: r["election_date"]):
            people[r["person_id"]] = r
        ppl = sorted(people.values(), key=lambda r: r["election_date"], reverse=True)
        if held.get(key) and len(ppl) > held[key]:
            ppl = ppl[:held[key]]
        top = ppl[0]
        wards[key] = {"code": top["gss"], "name": top["ward"], "council": top["council"], "org": top["org"],
                      "councillors": [{"name": r["person_name"], "elected": r["election_date"],
                                       "dc": f"https://whocanivotefor.co.uk/person/{r['person_id']}"} for r in ppl]}
    print(f"Wards with Greens from Democracy Club: {len(wards)}, councillors: {sum(len(w['councillors']) for w in wards.values())}")

    # 2. Council sites, where they list their councillors, as the current word.
    contacts_path = cache_path("contacts.json")
    contacts = json.load(open(contacts_path)) if os.path.exists(contacts_path) else {}
    ons_wards = fetch_ward_names()
    added = dropped = with_contact = 0
    for org, c in contacts.items():
        listed = c.get("councillors") or []
        if not c.get("host"):
            continue  # no council site read: Democracy Club's list stands
        mine = [w for w in wards.values() if w["org"] == org]
        keys = {name_key(m["name"]): m for m in listed}
        for w in mine:
            keep = []
            for person in w["councillors"]:
                m = keys.pop(name_key(person["name"]), None)
                if m is None:
                    dropped += 1
                    continue
                for f in ("email", "phone", "url"):
                    if m.get(f):
                        person[f] = m[f]
                with_contact += bool(m.get("email") or m.get("phone"))
                keep.append(person)
            w["councillors"] = keep
        # Greens the council lists that Democracy Club did not have as elected Greens.
        council_name = mine[0]["council"] if mine else c.get("council")
        for m in keys.values():
            # Only someone whose own party is Green: not an independent in a Green-named group.
            own = (m.get("party") or "").split(" / ")[0].lower()
            if not m.get("ward") or "green" not in own or "independent" in own or "alliance" in own:
                continue
            w = next((w for w in mine if tidy_ward(w["name"]) == tidy_ward(m["ward"])), None)
            if not w:
                code = match_ward(ons_wards, council_name, m["ward"])
                if not code:
                    continue
                w = wards.setdefault(code, {"code": code, "name": ons_wards[code][0], "council": council_name, "org": org, "councillors": []})
            w["councillors"].append({"name": re.sub(r"^(councillor|cllr)\.?\s+", "", m["name"].strip(), flags=re.I), **{f: m[f] for f in ("email", "phone", "url") if m.get(f)}})
            added += 1
            with_contact += bool(m.get("email") or m.get("phone"))
    wards = {k: w for k, w in wards.items() if w["councillors"]}
    print(f"From council sites: {added} added, {dropped} no longer listed as Green, {with_contact} with contact details")

    # 3. Wards and divisions with no official code yet (new in 2026): match by name to the ONS
    # May 2026 wards and county divisions, taking the one nearest the council's other wards.
    named = ons_names()
    pos = {c: (x, y) for c, (_, x, y) in named.items()}
    org_pts = defaultdict(list)
    for w in wards.values():
        if w["code"] in pos:
            org_pts[w["org"]].append(pos[w["code"]])
    fixed = 0
    for w in wards.values():
        if w["code"]:
            continue
        county = "county council" in (w["council"] or "").lower()
        cands = [c for c, (n, _, _) in named.items() if tidy_ward(n) == tidy_ward(w["name"]) and c.startswith("E58") == county]
        pts = org_pts.get(w["org"])
        if pts and cands:
            mx, my = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
            best = min(cands, key=lambda c: (pos[c][0] - mx) ** 2 + (pos[c][1] - my) ** 2)
            if ((pos[best][0] - mx) ** 2 + (pos[best][1] - my) ** 2) ** 0.5 < 0.6:
                w["code"] = best; fixed += 1
        elif len(cands) == 1:
            w["code"] = cands[0]; fixed += 1
    print(f"Matched by name: {fixed}. Still without a code: {sum(1 for w in wards.values() if not w['code'])}")

    # 4. Shapes and parties.
    codes = {w["code"] for w in wards.values() if w["code"]}
    geo = {}
    geo.update(boundaries("WD_MAY_2025_UK_BGC_V2", "WD25CD", {c for c in codes if not c.startswith("E58")}, "wd25-shapes.json"))
    geo.update(boundaries("WD_MAY_2026_UK_BGC", "WD26CD", {c for c in codes if not c.startswith("E58") and c not in geo}, "wd26-shapes.json"))
    geo.update(boundaries("CED_MAY_2026_EN_BGC", "CED26CD", {c for c in codes if c.startswith("E58")}, "ced26-shapes.json"))
    geo.update(boundaries("CED_MAY_2025_EN_BGC", "CED25CD", {c for c in codes if c.startswith("E58") and c not in geo}, "ced25-shapes.json"))
    if os.path.exists(DIR_WARDS):
        for f in json.load(open(DIR_WARDS))["features"]:
            if f["properties"]["c"] in codes and f["properties"]["c"] not in geo:
                geo[f["properties"]["c"]] = f["geometry"]
    no_shape = sorted(f"{w['name']} ({w['council']})" for w in wards.values() if w["code"] not in geo)
    print(f"Ward shapes: {len(geo)} of {len(codes)}. None for: {', '.join(no_shape) or 'none'}")

    out_wards, feats, later = [], [], []
    org_party = defaultdict(Counter)
    for key, w in sorted(wards.items(), key=lambda kv: (kv[1]["council"] or "", kv[1]["name"])):
        g = geo.get(w["code"])
        s = shape(g) if g else None
        party = ward_party.get(w["code"]) or (party_at(s.representative_point()) if s else None)
        if not party:
            later.append(w)
            continue
        rec = {"id": w["code"] or key, "name": w["name"], "council": w["council"], "party": party,
               "councillors": w["councillors"]}
        if s:
            pt = s.representative_point()
            rec["centre"] = [round(pt.x, 4), round(pt.y, 4)]
            feats.append({"type": "Feature", "properties": {"id": rec["id"], "n": len(w["councillors"])},
                          "geometry": mapping(s.simplify(0.0003, preserve_topology=True))})
        out_wards.append(rec)
        org_party[w["org"]][party] += len(w["councillors"])

    council_party = {name: ps[0][0] for _, name, ps in places["councils"]}
    for w in later:
        hint = DISTRICT_OF.get((w["council"], w["name"])) or DISTRICT_OF.get((w["council"], None))
        top = [[council_party[hint]]] if hint in council_party else org_party[w["org"]].most_common(1)
        if top:
            out_wards.append({"id": w["code"] or w["name"], "name": w["name"], "council": w["council"],
                              "party": top[0][0], "councillors": w["councillors"]})
        else:
            print(f"  no party for {w['name']} ({w['council']})")

    # 5. Other elected Greens: MPs, Members of the Senedd, London Assembly members, mayors.
    # Senedd constituencies (2026) pair Westminster seats: the local party for the city they name.
    senedd_party = {"Caerdydd": "cardiff-and-the-vale-green-party"}
    latest_role = {}
    for r in others:
        latest_role[r["person_id"]] = max(latest_role.get(r["person_id"], ""), r["election_date"])
    reps = []
    seen = set()
    for r in sorted(others, key=lambda r: r["election_date"], reverse=True):
        if r["kind"] == "parl" and r["election_date"] < "2024-07-04":
            continue
        if r["kind"] in ("gla", "senedd") and r["election_date"] < CUTOFF:
            continue
        if r["kind"] == "gla" and latest_role[r["person_id"]] > r["election_date"]:
            continue  # left the London Assembly for a later office
        if (r["person_id"], r["kind"]) in seen:
            continue
        seen.add((r["person_id"], r["kind"]))
        role = {"parl": "MP", "senedd": "Member of the Senedd", "gla": "London Assembly member",
                "mayor": "Mayor"}.get(r["kind"], r["kind"])
        party = seat_party.get(r["gss"]) if r["kind"] == "parl" else None
        region = {"gla": "london-green-party"}.get(r["kind"])
        if r["kind"] == "senedd":
            party = next((v for k, v in senedd_party.items() if r["post_label"].startswith(k)), None)
            region = None if party else "wales-green-party"
        if r["kind"] == "mayor":
            org = r["election_id"].split(".")[1]
            party = (org_party[org].most_common(1) or [[None]])[0][0]
        reps.append({"role": role, "name": r["person_name"], "area": r["post_label"], "party": party, "region": region,
                     "elected": r["election_date"], "dc": f"https://whocanivotefor.co.uk/person/{r['person_id']}"})

    count = sum(len(w["councillors"]) for w in out_wards)
    write_json("councillors.json", {"built": TODAY.isoformat(), "wards": out_wards, "reps": reps, "count": count})
    with open(os.path.join(DATA, "wards.geojson"), "w") as f:
        json.dump({"type": "FeatureCollection", "features": feats}, f, separators=(",", ":"))
    print(f"Councillors: {count} in {len(out_wards)} wards. Other representatives: {len(reps)}")
    by_party = Counter(w["party"] for w in out_wards for _ in w["councillors"])
    print("Parties with most councillors:", by_party.most_common(8))


def fetch_ward_names():
    """Every May 2026 ward: code -> (name, council name)."""
    path = cache_path("wd26-names.json")
    if os.path.exists(path):
        return {k: tuple(v) for k, v in json.load(open(path)).items()}
    from common import arcgis
    rows = arcgis("WD_MAY_2026_UK_BGC", "WD26CD,WD26NM,LAD26NM", "wd26-names-rows.json", order="FID")
    out = {r["WD26CD"]: (r["WD26NM"], r["LAD26NM"]) for r in rows}
    json.dump(out, open(path, "w"))
    return out


def ons_names():
    """Every May 2026 ward and county division: code -> (name, lon, lat)."""
    from common import arcgis
    out = {}
    for r in arcgis("WD_MAY_2026_UK_BGC", "WD26CD,WD26NM,LONG,LAT", "wd26-points.json", order="FID"):
        out[r["WD26CD"]] = (r["WD26NM"], r["LONG"], r["LAT"])
    for r in arcgis("CED_MAY_2026_EN_BGC", "CED26CD,CED26NM,LONG,LAT", "ced26-points.json", order="FID"):
        out[r["CED26CD"]] = (r["CED26NM"], r["LONG"], r["LAT"])
    return out


def match_ward(ons_wards, council, ward):
    if not council:
        return None
    cn = re.sub(r"\b(city|borough|district|county|metropolitan|council|of|the|royal|london)\b", "", council.lower())
    cn = " ".join(cn.replace("&", "and").split())
    tw = tidy_ward(ward)
    for code, (wn, lad) in ons_wards.items():
        if tidy_ward(wn) == tw and " ".join(lad.lower().replace("&", "and").split()) in cn:
            return code
    return None


if __name__ == "__main__":
    main()
