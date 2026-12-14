"""Local OpenStreetMap store: Geofabrik extracts split once into the fixed tiles the planner reads.

``python -m mcplan.osm_local`` downloads the extracts (cache/osm_pbf/) and rebuilds the store
(cache/osm_local/). osm.py reads from it wherever the store covers the area asked, with the same
elements Overpass would return, and goes to Overpass elsewhere. Building needs pyosmium
(requirements-osm.txt) and ~3 GB of memory: run it on the host, not in the web app container.

Layout: ways/, protected/ and features/ hold one gzipped JSON list of elements per tile (no file =
nothing there); meta.json has the covered area and the date of the data."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import shutil
import sys
import time
import urllib.request
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from multiprocessing import get_context
from pathlib import Path

import shapely
from shapely.geometry import LineString, Polygon, box
from shapely.ops import polygonize, unary_union

from .tilestore import TILE

ROOT = Path(__file__).resolve().parent.parent
STORE = ROOT / "cache" / "osm_local"
PBF = ROOT / "cache" / "osm_pbf"
GEOFABRIK = "https://download.geofabrik.de/europe/"
REGIONS = ["italy/nord-est", "italy/nord-ovest", "italy/centro", "italy/sud",
           "austria", "slovenia", "switzerland"]
FORMAT = 1          # bump when the layout changes: an older store is ignored

# the same selections as the Overpass queries in osm.py
NOT_WALKED = {"motorway", "motorway_link", "construction", "proposed", "bus_guideway", "raceway"}
HUTS = {"alpine_hut", "wilderness_hut"}
SHELTERS = {"basic_hut", "lean_to", "weather_shelter"}
MASTS = {"mast", "tower", "communications_tower"}
CABINS = {"farm_auxiliary", "cabin", "hut"}
PROTECTED = {"national_park", "protected_area"}


def _is_feature(t, node: bool) -> bool:
    return (t.get("tourism") in HUTS
            or (t.get("amenity") == "shelter" and t.get("shelter_type") in SHELTERS)
            or t.get("man_made") in MASTS
            or (t.get("building") in CABINS and "name" in t)
            or (node and (t.get("natural") == "peak" or t.get("aerialway") == "station")))


# --- reading ---------------------------------------------------------------------------------------

@lru_cache(maxsize=2)
def _meta(path: str, mtime: float) -> dict | None:
    d = json.loads(Path(path).read_text())
    if d["format"] != FORMAT or d["tile"] != TILE:
        return None
    d["area"] = shapely.from_wkt(d["area"])
    shapely.prepare(d["area"])
    return d


def meta() -> dict | None:
    """Description of the store, re-read when it is rebuilt; None without a usable one."""
    p = STORE / "meta.json"
    try:
        return _meta(str(p), p.stat().st_mtime)
    except FileNotFoundError:
        return None


def covers(bbox) -> bool:
    """Whether the store holds everything inside ``bbox`` (s, w, n, e)."""
    m = meta()
    s, w, n, e = bbox
    return m is not None and bool(m["area"].contains(box(w, s, e, n)))


def _name(key: tuple[int, int]) -> str:
    return f"{key[0] * TILE:.2f}_{key[1] * TILE:.2f}.json.gz"


def _read(kind: str, key) -> list[dict]:
    try:
        return json.loads(gzip.decompress((STORE / kind / _name(key)).read_bytes()))
    except FileNotFoundError:
        return []


def _key(tile) -> tuple[int, int]:
    return round(tile[0] / TILE), round(tile[1] / TILE)


def ways(tile) -> dict:
    """The walking and driving network of one fixed tile: nodes, then ways with nodes and tags."""
    return {"elements": _read("ways", _key(tile))}


def protected(tile) -> list[dict]:
    """Protected areas touching one fixed tile, with their whole geometry."""
    return _read("protected", _key(tile))


def features(bbox) -> list[dict]:
    """Candidate features touching any ``bbox``."""
    s, w, n, e = bbox
    out = {}
    for i in range(math.floor(s / TILE), math.floor(n / TILE) + 1):
        for j in range(math.floor(w / TILE), math.floor(e / TILE) + 1):
            for el in _read("features", (i, j)):
                fs, fw, fn, fe = el["bbox"]
                if fs <= n and fn >= s and fw <= e and fe >= w:
                    out[el["type"], el["id"]] = el
    return list(out.values())


def area_polygon(element: dict):
    """Area of an element with geometry, as Overpass ``out geom`` gives it; None when its boundary does
    not close. A relation's ring is often split over several ways, which are joined here; a way that does
    not close on its own is a piece of such a ring, not an area."""
    def faces(roles) -> list:
        lines = [LineString([(p["lon"], p["lat"]) for p in g if p]) for role, g in parts
                 if role in roles and g and sum(p is not None for p in g) > 1]
        return list(polygonize(unary_union(lines))) if lines else []

    if element["type"] == "way":
        parts = [("outer", element.get("geometry"))]
    else:
        parts = [(m.get("role"), m.get("geometry")) for m in element.get("members", [])
                 if m["type"] == "way"]
    outer = faces(("outer", "", None))
    if not outer:
        return None
    area, holes = unary_union(outer), faces(("inner",))
    if holes:
        hole = unary_union(holes)
        islands = [f for f in outer if hole.contains(f.representative_point())]
        area = unary_union([area.difference(hole), *islands])
    return area


# --- building --------------------------------------------------------------------------------------

SCALE = 10_000_000          # OSM coordinates are integers of 1e-7 degrees
TILE_I = round(TILE * SCALE)
NO_LOCATION = 2**31 - 1


def _tiles_of_line(lat, lon) -> set[tuple[int, int]]:
    """Tiles a line of integer coordinates passes through, also where no node falls inside."""
    keys = [(a // TILE_I, b // TILE_I) for a, b in zip(lat, lon)]
    out = set(keys)
    if len(out) > 1:
        for k, (p, q) in enumerate(zip(keys, keys[1:])):
            steps = abs(p[0] - q[0]) + abs(p[1] - q[1])
            if steps > 1:
                m = 64 * steps
                out.update((int(lat[k] + (lat[k + 1] - lat[k]) * f / m) // TILE_I,
                            int(lon[k] + (lon[k + 1] - lon[k]) * f / m) // TILE_I) for f in range(1, m))
    return out


def _tiles_of_box(s, w, n, e):
    return [(i, j) for i in range(math.floor(s / TILE), math.floor(n / TILE) + 1)
            for j in range(math.floor(w / TILE), math.floor(e / TILE) + 1)]


class _TileLines:
    """Lines appended to one file per tile, buffered in memory."""
    LIMIT = 150_000_000

    def __init__(self, folder: Path):
        self.folder, self.buf, self.size = folder, defaultdict(list), 0
        folder.mkdir(parents=True, exist_ok=True)

    def add(self, keys, line: str):
        for k in keys:
            self.buf[k].append(line)
            self.size += len(line)
        if self.size > self.LIMIT:
            self.flush()

    def flush(self):
        for (i, j), lines in self.buf.items():
            with open(self.folder / f"{i}_{j}.jsonl", "a") as f:
                f.write("\n".join(lines) + "\n")
        self.buf.clear()
        self.size = 0


def _line(w):
    """(node ids, lat, lon) of a way, without the nodes the extract does not locate."""
    pts = [(n.ref, n.y, n.x) for n in w.nodes]
    pts = [p for p in pts if p[1] != NO_LOCATION and p[2] != NO_LOCATION]
    return tuple(map(list, zip(*pts))) if pts else ([], [], [])


def split_extract(pbf: Path, work: Path) -> tuple[dict, dict]:
    """Append the ways of one extract to the tile files in ``work``; -> (features, protected areas),
    both {(type, id): element}."""
    import osmium
    from osmium.osm import NODE, RELATION, WAY

    feats, prot, rel_feats, wanted = {}, {}, {}, set()
    for r in osmium.FileProcessor(str(pbf), RELATION):
        t = r.tags
        is_prot, is_feat = t.get("boundary") in PROTECTED, _is_feature(t, False)
        if not (is_prot or is_feat):
            continue
        members = [(m.ref, m.role) for m in r.members if m.type == "w"]
        wanted.update(ref for ref, _ in members)
        tags = {x.k: x.v for x in t}
        if is_prot:
            prot["relation", r.id] = {"type": "relation", "id": r.id, "tags": tags, "members": members}
        if is_feat:
            rel_feats[r.id] = (tags, members)
    lines, shapes = _TileLines(work), {}
    node_filter = osmium.filter.KeyFilter("natural", "tourism", "amenity", "man_made", "aerialway",
                                          "building").enable_for(NODE)
    for o in osmium.FileProcessor(str(pbf), NODE | WAY).with_locations().with_filter(node_filter):
        t = o.tags
        if o.is_node():
            if _is_feature(t, True):
                la, lo = o.location.lat, o.location.lon
                feats["node", o.id] = {"type": "node", "id": o.id, "lat": la, "lon": lo,
                                       "tags": {x.k: x.v for x in t}, "bbox": [la, lo, la, lo]}
            continue
        hw = t.get("highway")
        is_way = hw is not None and hw not in NOT_WALKED
        is_prot, is_feat = t.get("boundary") in PROTECTED, _is_feature(t, False)
        if not (is_way or is_prot or is_feat or o.id in wanted):
            continue
        ids, lat, lon = _line(o)
        if not ids:
            continue
        tags = {x.k: x.v for x in t}
        if is_way:
            lines.add(_tiles_of_line(lat, lon),
                      json.dumps([o.id, tags, ids, lat, lon], ensure_ascii=False, separators=(",", ":")))
        if is_prot:
            prot["way", o.id] = {"type": "way", "id": o.id, "tags": tags, "shape": (lat, lon)}
        if is_feat:
            feats["way", o.id] = _area_feature("way", o.id, tags, [(lat, lon)])
        if o.id in wanted:
            shapes[o.id] = (lat, lon)
    lines.flush()
    for rid, (tags, members) in rel_feats.items():
        parts = [shapes[ref] for ref, _ in members if ref in shapes]
        if parts:
            feats["relation", rid] = _area_feature("relation", rid, tags, parts)
    for p in prot.values():
        if "members" in p:          # an extract lacks the members beyond its border
            p["members"] = {ref: (role, shapes[ref]) for ref, role in p["members"] if ref in shapes}
    return feats, prot


def _area_feature(kind, oid, tags, parts) -> dict:
    s, n = min(min(la) for la, _ in parts) / SCALE, max(max(la) for la, _ in parts) / SCALE
    w, e = min(min(lo) for _, lo in parts) / SCALE, max(max(lo) for _, lo in parts) / SCALE
    return {"type": kind, "id": oid, "tags": tags, "bbox": [s, w, n, e],
            "center": {"lat": round((s + n) / 2, 7), "lon": round((w + e) / 2, 7)}}


def _geometry(shape) -> list[dict]:
    return [{"lat": a / SCALE, "lon": b / SCALE} for a, b in zip(*shape)]


def _write(path: Path, elements: list) -> None:
    raw = json.dumps(elements, ensure_ascii=False, separators=(",", ":")).encode()
    path.write_bytes(gzip.compress(raw, 6, mtime=0))


def _finish_ways(job) -> int:
    """One tile of ways from the lines of every extract, each way and node once."""
    src, dst = job
    nodes, found = {}, {}
    with open(src) as f:
        for line in f:
            wid, tags, ids, lat, lon = json.loads(line)
            if wid not in found or len(ids) > len(found[wid]["nodes"]):
                found[wid] = {"type": "way", "id": wid, "nodes": ids, "tags": tags}
            nodes.update(zip(ids, zip(lat, lon)))
    _write(dst, [{"type": "node", "id": i, "lat": a / SCALE, "lon": b / SCALE}
                 for i, (a, b) in nodes.items()] + list(found.values()))
    return len(found)


def parse_poly(text: str):
    """Area of an Osmosis .poly file ('!' sections are holes)."""
    area, ring, hole = Polygon(), None, False
    for raw in text.splitlines()[1:]:
        line = raw.strip()
        if line == "END":
            if ring is None:
                break
            p = Polygon(ring).buffer(0)
            area = area.difference(p) if hole else area.union(p)
            ring = None
        elif ring is None:
            if line:
                ring, hole = [], line.startswith("!")
        elif line:
            ring.append(tuple(map(float, line.split()[:2])))
    return area


def _timestamp(pbf: Path) -> str:
    import osmium
    return osmium.io.Reader(str(pbf), osmium.osm.NOTHING).header().get("osmosis_replication_timestamp")


def build(sources: list[tuple[Path, Path]], log=print, workers: int = 4) -> None:
    """Rebuild the store from [(extract .osm.pbf, its .poly)]; the old one stays in use until the new
    one is complete."""
    new, work = STORE.with_name(STORE.name + ".new"), STORE.with_name(STORE.name + ".work")
    for d in (new, work):
        shutil.rmtree(d, ignore_errors=True)
    for kind in ("ways", "features", "protected"):
        (new / kind).mkdir(parents=True)
    area = shapely.union_all([parse_poly(poly.read_text()) for _, poly in sources])
    dates = {pbf.name.split(".")[0]: _timestamp(pbf) for pbf, _ in sources}
    feats, prot = {}, {}
    for pbf, _ in sources:
        t0 = time.time()
        f, p = split_extract(pbf, work)
        feats.update(f)
        for k, el in p.items():
            if k in prot and "members" in el:
                prot[k]["members"].update(el["members"])
            else:
                prot[k] = el
        log(f"{pbf.name}: {len(f)} siti, {len(p)} aree protette, {time.time() - t0:.0f} s")

    def covered(key) -> bool:
        s, w = key[0] * TILE, key[1] * TILE
        return area.contains(box(w, s, w + TILE, s + TILE))

    per_tile = defaultdict(list)
    for el in feats.values():
        for k in _tiles_of_box(*el["bbox"]):
            per_tile[k].append(el)
    for k, els in per_tile.items():
        _write(new / "features" / _name(k), els)
    per_tile, broken = defaultdict(list), []
    for el in prot.values():
        if el["type"] == "way":
            shapes = [el.pop("shape")]
            el["geometry"] = _geometry(shapes[0])
        else:
            shapes = [shape for _, shape in el["members"].values()]
            el["members"] = [{"type": "way", "ref": ref, "role": role, "geometry": _geometry(shape)}
                             for ref, (role, shape) in el["members"].items()]
        poly = area_polygon(el)
        if poly is None:
            if el["type"] == "relation" and any(covered(k) for x in shapes for k in _tiles_of_line(*x)):
                broken.append(el["tags"].get("name", f"relazione {el['id']}"))
            continue
        shapely.prepare(poly)
        w, s, e, n = poly.bounds
        for i, j in _tiles_of_box(s, w, n, e):
            if poly.intersects(box(j * TILE, i * TILE, (j + 1) * TILE, (i + 1) * TILE)):
                per_tile[i, j].append(el)
    if broken:
        log("aree protette ignorate, contorno incompleto negli estratti: " + ", ".join(sorted(broken)))
    for k, els in per_tile.items():
        if covered(k):
            _write(new / "protected" / _name(k), els)
    jobs = []
    for src in sorted(work.glob("*.jsonl")):
        key = tuple(map(int, src.stem.split("_")))
        if covered(key):
            jobs.append((src, new / "ways" / _name(key)))
    log(f"{len(jobs)} riquadri di strade e sentieri...")
    with ProcessPoolExecutor(workers, mp_context=get_context("spawn")) as pool:
        n = sum(pool.map(_finish_ways, jobs))
    (new / "meta.json").write_text(json.dumps(
        {"format": FORMAT, "tile": TILE, "date": min(dates.values())[:10], "regions": dates,
         "area": shapely.to_wkt(area)}))
    shutil.rmtree(work)
    old = STORE.with_name(STORE.name + ".old")
    shutil.rmtree(old, ignore_errors=True)
    if STORE.exists():
        STORE.rename(old)
    new.rename(STORE)
    shutil.rmtree(old, ignore_errors=True)
    log(f"archivio OSM locale pronto: {len(jobs)} riquadri, {n} vie, dati del {min(dates.values())[:10]}")


def _fetch(url: str, path: Path) -> None:
    tmp = path.with_name(path.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "python-urllib"})
    with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f, 1 << 20)
    tmp.replace(path)


def _md5(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "md5").hexdigest()


def download(region: str, log=print) -> tuple[Path, Path]:
    """Latest extract of a Geofabrik region and its area, skipped when already on disk."""
    PBF.mkdir(parents=True, exist_ok=True)
    name = region.rsplit("/", 1)[-1]
    pbf, poly = PBF / f"{name}.osm.pbf", PBF / f"{name}.poly"
    md5 = PBF / f"{name}.md5"
    _fetch(f"{GEOFABRIK}{region}.poly", poly)
    _fetch(f"{GEOFABRIK}{region}-latest.osm.pbf.md5", md5)
    want = md5.read_text().split()[0]
    if pbf.exists() and _md5(pbf) == want:
        log(f"{name}: già aggiornato")
        return pbf, poly
    log(f"{name}: scaricamento...")
    _fetch(f"{GEOFABRIK}{region}-latest.osm.pbf", pbf)
    if _md5(pbf) != want:
        pbf.unlink()
        raise RuntimeError(f"{name}: file scaricato corrotto (md5 diverso), riprovare")
    return pbf, poly


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Scarica gli estratti OSM di Geofabrik e prepara l'archivio locale")
    ap.add_argument("--regions", nargs="+", default=REGIONS, metavar="REGIONE",
                    help="percorsi Geofabrik sotto europe/ (default: %(default)s)")
    ap.add_argument("--no-download", action="store_true", help="usa gli estratti già in cache/osm_pbf")
    a = ap.parse_args(argv)
    if a.no_download:
        names = [r.rsplit("/", 1)[-1] for r in a.regions]
        sources = [(PBF / f"{n}.osm.pbf", PBF / f"{n}.poly") for n in names]
    else:
        sources = [download(r) for r in a.regions]
    build(sources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
