import struct
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response

import data_pipeline as dp

app = FastAPI(title="NationNow")
STATIC_DIR = Path(__file__).parent / "static"


@lru_cache(maxsize=2)
def _build_globe_png(size: int = 192) -> bytes:
    raw_rows = bytearray()
    cx = cy = size / 2.0
    r_outer = size * 0.44
    r_inner = size * 0.30

    for y in range(size):
        raw_rows.append(0)
        for x in range(size):
            dx, dy = x - cx, y - cy
            dist = (dx * dx + dy * dy) ** 0.5
            r, g, b, a = 11, 21, 46, 255
            if dist <= r_outer:
                r, g, b = 14, 36, 74
            on_ring = abs(dist - r_inner) <= size * 0.025
            on_axes = dist <= r_inner and (abs(dx) <= size * 0.015 or abs(dy) <= size * 0.015)
            on_lat = dist <= r_inner and abs(abs(dy) - r_inner * 0.52) <= size * 0.012
            if on_ring or on_axes or on_lat:
                r, g, b = 56, 189, 248
            raw_rows.extend((r, g, b, a))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw_rows)))
        + chunk(b"IEND", b"")
    )


@lru_cache(maxsize=2)
def _get_world_leader_portraits(day_bucket: int) -> list[str]:
    featured_isos = [
        "IND", "USA", "RUS", "CHN", "GBR", "FRA", "DEU", "JPN",
        "BRA", "ITA", "CAN", "KOR", "AUS", "SAU", "TUR", "IDN",
    ]
    countries = dp.get_all_countries_data(force_refresh=True)

    def fetch_pair(iso: str) -> list[str]:
        info = dict(countries.get(iso, {}))
        if hasattr(dp, "fetch_country_governance"):
            try:
                info.update(dp.fetch_country_governance(iso, force_refresh=True))
            except Exception:
                pass
        return [
            info.get("head_of_gov_img") or "",
            info.get("head_of_state_img") or "",
        ]

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(fetch_pair, featured_isos))

    seen = set()
    portraits = []
    for pair in results:
        for url in pair:
            if url and url not in seen:
                seen.add(url)
                portraits.append(url)
            if len(portraits) >= 12:
                return portraits
    return portraits


@app.get("/")
def serve_home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/robots.txt")
def serve_robots():
    return Response(content="User-agent: *\nAllow: /\n", media_type="text/plain")


@app.get("/manifest.json")
def serve_manifest():
    return JSONResponse(
        {
            "name": "NationNow — Global Intelligence",
            "short_name": "NationNow",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#070d1f",
            "theme_color": "#070d1f",
            "icons": [
                {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"},
            ],
        }
    )


@app.get("/icon-192.png")
def serve_icon_192():
    return Response(content=_build_globe_png(192), media_type="image/png")


@app.get("/icon-512.png")
def serve_icon_512():
    return Response(content=_build_globe_png(512), media_type="image/png")


@app.get("/api/backdrop")
def serve_backdrop():
    # Automatically refreshes every 24 hours (86400 seconds)
    return {"portraits": _get_world_leader_portraits(int(time.time() // 3600))}


@app.get("/api/countries")
def list_countries():
    countries = dp.get_all_countries_data()
    items = sorted(
        [{"iso3": c["iso3"], "name": c["name"]} for c in countries.values()],
        key=lambda x: x["name"],
    )
    return {"countries": items}


@app.get("/api/country/{iso3}")
def country_detail(iso3: str, refresh: bool = False):
    iso3 = iso3.upper()
    countries = dp.get_all_countries_data(force_refresh=refresh)
    if iso3 not in countries:
        raise HTTPException(status_code=404, detail="Country not found")

    country = dict(countries[iso3])
    if hasattr(dp, "fetch_country_governance"):
        country.update(dp.fetch_country_governance(iso3, force_refresh=refresh))

    fx_rates = dp.fetch_usd_exchange_rates(force_refresh=refresh)
    hos = country.get("head_of_state") or "Not listed"
    hog = country.get("head_of_gov") or "Not listed"
    hos_img = country.get("head_of_state_img", "")
    hog_img = country.get("head_of_gov_img", "")

    if hog in ("Not listed", "N/A"):
        hog = f"{hos} (Executive)" if hos not in ("Not listed", "N/A") else "Not listed"
        hog_img = hos_img
    elif not hog_img and hog == hos:
        hog_img = hos_img

    pci_val = country.get("pci")
    hdi_val = country.get("hdi")

    return {
        "iso3": iso3,
        "name": country["name"],
        "gov_type": dp.get_government_type(country),
        "form_of_gov": country.get("form_of_gov", "Not listed"),
        "head_of_state": hos,
        "head_of_state_img": hos_img,
        "head_of_gov": hog,
        "head_of_gov_img": hog_img,
        "gdp": dp.format_gdp(country.get("gdp")),
        "gdp_rank": f"Rank #{country['gdp_rank']}" if country.get("gdp_rank") else "Unranked",
        "pci": f"${pci_val:,.0f}" if pci_val is not None else "N/A",
        "pci_rank": f"Rank #{country['pci_rank']}" if country.get("pci_rank") else "Unranked",
        "hdi_rank": f"Rank #{country['hdi_rank']}" if country.get("hdi_rank") else "Unranked",
        "hdi_score": f"Score: {hdi_val:.3f}" if hdi_val is not None else "Score: N/A",
        "currency": dp.format_currency_vs_usd(country, fx_rates),
        "stock": dp.fetch_stock_chart_data(iso3, force_refresh=refresh),
        "weather": dp.fetch_country_weather(country, force_refresh=refresh),
        "capital": country.get("capital") or country["name"],
        "news": dp.fetch_categorized_news(country["name"], iso3, force_refresh=refresh),
    }