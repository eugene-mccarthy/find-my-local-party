"""Shared helpers for the build scripts: polite cached downloads and party slugs."""

import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, ".cache")
DATA = os.path.join(ROOT, "docs", "data")
UA = {"User-Agent": "find-my-local-party"}
ONS = "https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
GP = "https://data.greenparty.org.uk/api/"


def cache_path(name):
    os.makedirs(os.path.dirname(os.path.join(CACHE, name)), exist_ok=True)
    return os.path.join(CACHE, name)


def fetch(url, data=None, cache=None, raw=False, tries=4, timeout=120):
    """GET (or POST JSON) a URL, keeping the answer in .cache when a cache name is given."""
    path = cache_path(cache) if cache else None
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read() if raw else json.load(f)
    body = json.dumps(data).encode() if data is not None else None
    headers = dict(UA, **({"Content-Type": "application/json"} if body else {}))
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, body, headers), timeout=timeout) as r:
                text = r.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 410) or attempt == tries - 1:
                raise
            time.sleep(3 * (attempt + 1))
        except Exception as e:
            if attempt == tries - 1:
                raise
            print(f"  retrying {url[:90]} ({e})", file=sys.stderr)
            time.sleep(3 * (attempt + 1))
    out = text if raw else json.loads(text)
    if path:
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return out


def arcgis(service, fields, cache, where="1=1", order="ObjectId"):
    """Every row of an ONS ArcGIS table, 2,000 at a time."""
    path = cache_path(cache)
    if os.path.exists(path):
        return json.load(open(path, encoding="utf-8"))
    rows, offset = [], 0
    while True:
        q = urllib.parse.urlencode({"where": where, "outFields": fields, "returnGeometry": "false",
                                    "orderByFields": order, "resultOffset": offset,
                                    "resultRecordCount": 2000, "f": "json"})
        res = fetch(f"{ONS}{service}/FeatureServer/0/query?{q}")
        if "error" in res:
            raise RuntimeError(f"{service}: {res['error']}")
        rows += [f["attributes"] for f in res["features"]]
        if not res["features"] or not res.get("exceededTransferLimit"):
            break
        offset += len(res["features"])
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rows, f)
    return rows


def slugify(name):
    """A party's stable address: 'Barking & Dagenham Green Party' -> 'barking-and-dagenham-green-party'."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    s = s.lower().replace("&", " and ").replace("'", "").replace("’", "")
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")


def norm(name):
    """Loose form of a party name for matching across sources."""
    s = " " + slugify(name).replace("-", " ") + " "
    s = s.replace(" greens ", " green party ").replace(" the ", " ")
    return " ".join(w for w in s.split() if w != "and")


def write_json(name, obj):
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Wrote docs/data/{name} ({os.path.getsize(path) // 1024} KB)")
