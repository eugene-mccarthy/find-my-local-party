# Find my local party

A map and search for Green Party local parties in England and Wales, with a page for each party and a map of Green councillors. Unofficial.

The site is plain HTML, CSS and JavaScript in `docs/`, served by GitHub Pages. The data in `docs/data/` is built by the Python scripts in `scripts/`.

## Party pages and links from other sites

Every local party has a stable address:

    https://<site>/#/party/<slug>

The slug is the party's name exactly as the Green Party's finder gives it, in lower case, with `&` as `and`, apostrophes dropped and anything else that isn't a letter or a digit as a hyphen. For example, `Lambeth Green Party` is `lambeth-green-party` and `Barking & Dagenham Green Party` is `barking-and-dagenham-green-party`. `docs/data/slugs.json` lists every name with its slug, for sites such as the Green selections tracker to link here.

Other addresses: `#/councillors` (the councillor map), `#/councillors/<ward code>` (a ward's councillors), `#/parties` (A to Z) and `#/parties/<regional party slug>`.

## Where the data comes from

- **Local parties, their areas and contact links**: the Green Party's [local party finder](https://greenparty.org.uk/get-involved/find-your-local-party/), through `data.greenparty.org.uk/api/`. `regionalparty/<id>/` gives each regional party's local party boundaries, and `v1/<postcode>/` gives the local party at a postcode with its website, email and social links. The finder is the source of truth.
- **Constituencies, councils and wards each party covers**: each 2021 census neighbourhood (LSOA) is placed in the party whose boundary holds its centre, then counted to its constituency, ward and council with ONS lookups. A party's share of a seat or council is roughly its share of the people there.
- **Committees**: only where a local party publishes its own, taken from the user's directory (`~/repos/green-directory`), which records the page each committee came from. The directory's mapping of parties to councils is not used.
- **Green councillors**: [Democracy Club](https://democracyclub.org.uk)'s record of every Green elected, with ward codes from EveryElection and ward boundaries from the ONS (May 2026). Councillors serve four years, so a ward keeps the Greens elected there since four years ago, and wards that have since been redrawn are dropped.
- **Councillor contact details**: council modern.gov sites, where the council publishes them (`build_contacts.py`). Only email, phone and the council's profile link are kept, never addresses. Where a council's site lists its councillors it is taken as current, so someone who has left the Greens is dropped and someone it lists who Democracy Club missed is added.
- **Search by postcode**: in the browser, a postcode goes to the party's finder and, if that fails, to postcodes.io. Nothing else is sent anywhere.

## Rebuilding

Needs Python 3 with `shapely`, and Node for `mapshaper`.

    npm install --prefix .cache/tools mapshaper
    cd scripts
    python3 build_parties.py        # parties, places, regions, slugs
    sh build_geo.sh                 # simplified party and regional boundaries
    python3 build_contacts.py       # councillor contacts from council sites (slow, cached)
    python3 build_councillors.py    # councillors and the ward map

Downloads are cached in `.cache/` (not committed). Delete a cached file to fetch it again. To refresh the councillors, download Democracy Club's export of elected Greens again:

    curl -A find-my-local-party -o .cache/dc-green-elected.csv "https://candidates.democracyclub.org.uk/data/export_csv/?party_id=PP63&elected=True&format=csv"

The regional files (`.cache/region-<id>.json`) come from `https://data.greenparty.org.uk/api/regionalparty/<id>/`. The ten regional party ids are in the file names.

## Run it locally

    python3 -m http.server 8765 --directory docs

Then open http://localhost:8765.
