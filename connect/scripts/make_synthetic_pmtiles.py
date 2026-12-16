"""Writes a TINY synthetic PMTiles file (a rough Kenya outline, Lake Victoria and a few town labels; not real map data) for tests of the CONNECT
base map: connect/app/e2e/fixtures/synthetic-kenya.pmtiles. The real map is a Protomaps extract (docs/MAP_TILES.md).
Needs (dev only): pip install pmtiles mapbox-vector-tile.   usage: python make_synthetic_pmtiles.py <out.pmtiles>"""
import gzip
import math
import sys

import mapbox_vector_tile
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

KENYA = [(34.0, 4.2), (35.9, 5.0), (38.0, 3.6), (39.9, 3.9), (41.9, 3.9), (41.0, -1.7), (39.3, -4.6), (37.7, -3.0), (34.0, -1.0)]
VICTORIA = [(33.9, -0.1), (34.4, 0.3), (34.5, -0.9), (33.9, -1.0)]
TOWNS = [("Nairobi", 36.82, -1.29), ("Mombasa", 39.67, -4.04), ("Kisumu", 34.76, -0.09), ("Nakuru", 36.07, -0.30)]
EXTENT = 4096


def world(lon, lat, z):
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def to_tile(lon, lat, z, tx, ty):
    x, y = world(lon, lat, z)
    return [round((x - tx) * EXTENT), round((y - ty) * EXTENT)]


def ring(pts, z, tx, ty):
    r = [to_tile(lon, lat, z, tx, ty) for lon, lat in pts]
    return [r + [r[0]]]


def tile_bytes(z, tx, ty):
    layers = [{"name": "earth", "features": [{"geometry": {"type": "Polygon", "coordinates": ring(KENYA, z, tx, ty)}, "properties": {"kind": "earth"}}]},
              {"name": "water", "features": [{"geometry": {"type": "Polygon", "coordinates": ring(VICTORIA, z, tx, ty)}, "properties": {"kind": "lake"}}]},
              {"name": "places", "features": [{"geometry": {"type": "Point", "coordinates": to_tile(lon, lat, z, tx, ty)},
                                               "properties": {"name": n, "kind": "locality", "pmap:min_zoom": 0}} for n, lon, lat in TOWNS]}]
    return gzip.compress(mapbox_vector_tile.encode(layers, default_options={"extents": EXTENT}), mtime=0)


def tiles_for(z, box):
    x0, y1 = world(box[0], box[1], z)
    x1, y0 = world(box[2], box[3], z)
    for tx in range(int(x0), int(x1) + 1):
        for ty in range(int(y0), int(y1) + 1):
            yield tx, ty


def main(out):
    with open(out, "wb") as f:
        w = Writer(f)
        todo = []
        for z in range(0, 16):
            box = (33.9, -4.7, 41.95, 5.05) if z <= 6 else (36.7, -1.4, 37.0, -1.2) if z <= 12 else (36.80, -1.31, 36.86, -1.27)   # all Kenya up to z6, then around Nairobi, then only the town centre
            todo += [(zxy_to_tileid(z, tx, ty), z, tx, ty) for tx, ty in tiles_for(z, box)]
        for tid, z, tx, ty in sorted(todo):
            w.write_tile(tid, tile_bytes(z, tx, ty))
        w.finalize({"tile_type": TileType.MVT, "tile_compression": Compression.GZIP, "min_zoom": 0, "max_zoom": 15, "min_lon_e7": 339000000, "min_lat_e7": -47000000,
                    "max_lon_e7": 419500000, "max_lat_e7": 50500000, "center_zoom": 7, "center_lon_e7": 378000000, "center_lat_e7": -12000000},
                   {"name": "POVU synthetic Kenya (tests only)", "attribution": "synthetic, not real map data"})
    print(len(todo), "tiles")


if __name__ == "__main__":
    main(sys.argv[1])
