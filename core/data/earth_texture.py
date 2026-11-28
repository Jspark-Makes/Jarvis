"""Build an equirectangular Earth texture from satellite imagery.

WHY THIS EXISTS
    The HUD globe wants a real earth surface. MapTiler serves web-mercator XYZ
    raster tiles (flat slippy-map squares), which cannot be wrapped onto a sphere
    directly -- and QtWebEngine cannot fetch them itself without a CORS fight.
    So Python assembles a single world image once, caches it on disk, and hands
    it to the page as a base64 data URI through the normal bridge.

THE PROJECTION TRAP
    Mercator tiles are NOT equirectangular. If you map a mercator mosaic onto a
    globe by latitude, everything is squashed towards the poles (Greenland the
    size of Africa). So the mosaic is built in mercator, then each OUTPUT row is
    resampled from its true latitude, converting to plate-carree where y is
    linear in latitude. That is the step that makes the texture line up with the
    geographic coordinates used by the globe.

GEOMETRY
    At zoom z, the world is 2^z tiles on a side. z=4 gives a 16x16 grid =
    4096x4096 px of mercator, with concurrent requests. The mosaic is cropped
    to mercator's valid latitude band (+-85.0511 deg) before resampling.

FAILURE POLICY
    MapTiler tiles are used when a key is configured; public Esri World Imagery
    is the keyless fallback. If both are unavailable, the globe uses its
    dependency-free graticule. Successful images are cached for offline use.
"""
from __future__ import annotations

import base64
import io
import logging
import math
import threading
from pathlib import Path

log = logging.getLogger(__name__)

# core/data/earth_texture.py -> parents: [data, core, <project root>]. Three
# levels, not two: the file lives two directories deep, so .parent.parent.parent
# is the project root and the cache lands in the same data/ tree the rest of
# JARVIS uses (data/mind, data/datasheets).
_ROOT = Path(__file__).resolve().parent.parent.parent
_CACHE = _ROOT / "data" / "cache" / "earth_texture_satellite.png"

# z=4 -> 16x16 tiles of 256px = 4096px mercator mosaic. Fetching is concurrent
# (see _fetch_mosaic), so the 256 requests take a few seconds rather than the
# ~5 minutes the serial version needed. z=4 is the sweet spot: z=3's labels were
# mushy where z=4's are legible, while z=5 would be 1024 requests for detail the
# ~370px on-screen sphere cannot show.
_ZOOM = 4
_TILE = 256
# Output texture size. 4096x2048 is the classic 2:1 equirectangular ratio and
# downsamples from the 4096px mosaic 1:1, so no detail is thrown away. Held in
# memory once and cached to disk; the base64 payload stays a few hundred KB.
_OUT_W = 4096
_OUT_H = 2048

# MapTiler style: satellite imagery makes the classic globe's surface legible.
_STYLE = "satellite-v2"
_TILE_URL = "https://api.maptiler.com/maps/{style}/{z}/{x}/{y}.png?key={key}"
_ESRI_EXPORT_URL = (
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/"
    "MapServer/export"
)

# Mercator's usable latitude limit; beyond this the projection tends to infinity.
_MERC_LAT_LIMIT = 85.05112877980659

_build_lock = threading.Lock()


def _mercator_y(lat_deg: float, size: float) -> float:
    """Latitude -> mercator pixel y at the given world size (in pixels)."""
    lat = max(-_MERC_LAT_LIMIT, min(_MERC_LAT_LIMIT, lat_deg))
    rad = math.radians(lat)
    n = math.log(math.tan(math.pi / 4 + rad / 2))
    return (0.5 - n / (2 * math.pi)) * size


def _fetch_mosaic(key: str):
    """Download the z=_ZOOM tile grid and stitch it into one mercator image.

    Fetches run concurrently through a thread pool. Serial fetching took ~1 s per
    tile on a cold connection, so the 8x8 grid needed ~54 s and a 16x16 grid would
    have needed ~5 minutes -- long enough that a user would think the app had hung.
    With 16 workers the same grids take a few seconds.
    """
    import concurrent.futures

    import requests
    from requests.adapters import HTTPAdapter
    from PIL import Image

    n = 2 ** _ZOOM
    total = n * n
    mosaic = Image.new("RGB", (n * _TILE, n * _TILE), (6, 8, 9))
    session = requests.Session()
    session.headers.update({"User-Agent": "JARVIS-HUD/1.0 (earth globe)"})
    # The default urllib3 pool holds 10 connections; with 16 workers that churns
    # and logs "Connection pool is full" on every tile. Size both pools to the
    # worker count so every fetch reuses a keep-alive socket.
    _WORKERS = 16
    adapter = HTTPAdapter(pool_connections=_WORKERS, pool_maxsize=_WORKERS)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    def fetch_tile(coord: tuple[int, int]):
        tx, ty = coord
        url = _TILE_URL.format(style=_STYLE, z=_ZOOM, x=tx, y=ty, key=key)
        try:
            r = session.get(url, timeout=20)
            r.raise_for_status()
            tile = Image.open(io.BytesIO(r.content)).convert("RGB")
            if tile.size != (_TILE, _TILE):
                tile = tile.resize((_TILE, _TILE), Image.LANCZOS)
            return tx, ty, tile
        except Exception as exc:
            # A single missing tile leaves background; do not fail the build.
            log.debug("Tile %s/%s/%s failed: %s", _ZOOM, tx, ty, exc)
            return tx, ty, None

    coords = [(tx, ty) for tx in range(n) for ty in range(n)]
    got = 0
    # _WORKERS keeps well clear of any per-key rate limit while still cutting the
    # wall-clock time by an order of magnitude.
    with concurrent.futures.ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        for tx, ty, tile in pool.map(fetch_tile, coords):
            if tile is not None:
                mosaic.paste(tile, (tx * _TILE, ty * _TILE))
                got += 1

    if got == 0:
        log.warning("Earth texture: no tiles downloaded")
        return None
    log.info("Earth texture: stitched %d/%d tiles", got, total)
    return mosaic


def _fetch_esri_world():
    """Fetch one public World Imagery image for keyless classic-globe fallback."""
    import requests
    from PIL import Image

    response = requests.get(
        _ESRI_EXPORT_URL,
        params={
            "bbox": "-180,-85,180,85",
            "bboxSR": 4326,
            "imageSR": 4326,
            "size": "2048,1024",
            "format": "png",
            "f": "image",
        },
        headers={"User-Agent": "JARVIS-HUD/1.0 (earth globe)"},
        timeout=30,
    )
    response.raise_for_status()
    image = Image.open(io.BytesIO(response.content)).convert("RGB")
    if image.width < 256 or image.height < 128:
        raise ValueError("World imagery service returned an unexpectedly small image.")
    return image.resize((_OUT_W, _OUT_H), Image.LANCZOS)


def _to_equirectangular(mosaic):
    """Resample a mercator mosaic row-by-row into plate carree."""
    from PIL import Image

    src_w, src_h = mosaic.size
    # Crop to the mercator latitude band so row 0 is +85 deg and the last is -85.
    top = _mercator_y(_MERC_LAT_LIMIT, src_h)
    bottom = _mercator_y(-_MERC_LAT_LIMIT, src_h)
    band = mosaic.crop((0, int(top), src_w, int(math.ceil(bottom))))

    out = Image.new("RGB", (_OUT_W, _OUT_H), (6, 8, 9))
    src = band.load()
    dst = out.load()
    band_h = band.size[1]
    for oy in range(_OUT_H):
        # Output row -> latitude, linear from +90 at top to -90 at bottom.
        lat = 90.0 - (oy + 0.5) * 180.0 / _OUT_H
        # That latitude -> source mercator row within the cropped band.
        src_y = (_mercator_y(lat, src_h) - top) if -_MERC_LAT_LIMIT <= lat <= _MERC_LAT_LIMIT else (0 if lat > 0 else band_h - 1)
        sy = int(max(0, min(band_h - 1, src_y)))
        for ox in range(_OUT_W):
            sx = int((ox + 0.5) * src_w / _OUT_W) % src_w  # wrap at date line
            dst[ox, oy] = src[sx, sy]
    return out


def build_texture(key: str, force: bool = False) -> bytes | None:
    """Return PNG bytes for the world texture, building it if needed.

    Uses the on-disk cache unless ``force`` is set. Returns None on any failure
    so the caller can fall back to the graticule globe.
    """
    with _build_lock:
        if not force and _CACHE.exists():
            try:
                data = _CACHE.read_bytes()
                if len(data) > 1024:
                    return data
            except Exception:
                pass  # fall through and rebuild

        try:
            if key:
                mosaic = _fetch_mosaic(key)
                if mosaic is not None:
                    world = _to_equirectangular(mosaic)
                else:
                    world = _fetch_esri_world()
            else:
                world = _fetch_esri_world()
            buf = io.BytesIO()
            world.save(buf, format="PNG", optimize=True)
            data = buf.getvalue()
            try:
                _CACHE.parent.mkdir(parents=True, exist_ok=True)
                _CACHE.write_bytes(data)
            except Exception:
                log.debug("Earth texture: cache write failed", exc_info=True)
            log.info("Earth texture built: %d bytes", len(data))
            return data
        except Exception:
            log.exception("Earth texture build failed")
            return None


def build_texture_data_uri(key: str, force: bool = False) -> str:
    """PNG bytes -> a ``data:image/png;base64,...`` URI, or '' on failure."""
    data = build_texture(key, force=force)
    if not data:
        return ""
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


if __name__ == "__main__":  # python -m core.data.earth_texture
    from memory.config_manager import get_maptiler_key
    uri = build_texture_data_uri(get_maptiler_key())
    print("data uri length:", len(uri))
    print("prefix:", uri[:40])