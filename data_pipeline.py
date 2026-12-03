import json
import re
import sqlite3
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import pandas as pd
import requests

DB_PATH = Path("worldpulse_cache.db")
MACRO_TTL_SECONDS = 30 * 24 * 3600  # Refresh macro & leadership stats every 30 days
FX_TTL_SECONDS = 6 * 3600           # Refresh USD exchange rates every 6 hours
NEWS_TTL_SECONDS = 6 * 3600         # Refresh news every 6 hours
WEATHER_TTL_SECONDS = 1800          # Refresh weather every 30 minutes
STOCK_TTL_SECONDS = 900             # Refresh stock market status every 15 minutes

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NationNow/1.0"
}

ALIASES: Dict[str, str] = {
    "usa": "USA", "us": "USA", "america": "USA", "united states": "USA",
    "uk": "GBR", "britain": "GBR", "great britain": "GBR", "england": "GBR",
    "united kingdom": "GBR", "uae": "ARE", "russia": "RUS",
    "south korea": "KOR", "north korea": "PRK", "iran": "IRN",
    "turkey": "TUR", "vietnam": "VNM",
}

WMO_CODES: Dict[int, str] = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Rime fog", 51: "Light drizzle", 53: "Moderate drizzle",
    55: "Dense drizzle", 61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    71: "Slight snowfall", 73: "Moderate snowfall", 75: "Heavy snowfall",
    80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    95: "Thunderstorm",
}

CURRENCY_SYMBOLS: Dict[str, str] = {
    "INR": "₹", "USD": "$", "CNY": "¥", "JPY": "¥", "EUR": "€", "GBP": "£",
    "RUB": "₽", "KRW": "₩", "AED": "د.إ", "SAR": "﷼", "BRL": "R$", "ZAR": "R",
    "TRY": "₺", "THB": "฿", "VND": "₫", "PHP": "₱", "NGN": "₦", "ILS": "₪",
    "UAH": "₴", "PLN": "zł", "CHF": "CHF ", "CAD": "C$", "AUD": "A$", "SGD": "S$",
    "PKR": "₨", "BDT": "৳", "LKR": "Rs ", "NPR": "रू ", "IDR": "Rp ", "MYR": "RM ",
}

FALLBACK_CURRENCIES: Dict[str, Dict[str, str]] = {
    "IND": {"code": "INR", "name": "Indian Rupee"},
    "USA": {"code": "USD", "name": "United States Dollar"},
    "CHN": {"code": "CNY", "name": "Chinese Yuan"},
    "JPN": {"code": "JPY", "name": "Japanese Yen"},
    "GBR": {"code": "GBP", "name": "British Pound Sterling"},
    "DEU": {"code": "EUR", "name": "Euro"},
    "FRA": {"code": "EUR", "name": "Euro"},
    "ITA": {"code": "EUR", "name": "Euro"},
    "ESP": {"code": "EUR", "name": "Euro"},
    "RUS": {"code": "RUB", "name": "Russian Ruble"},
    "ARE": {"code": "AED", "name": "UAE Dirham"},
    "SAU": {"code": "SAR", "name": "Saudi Riyal"},
    "CAN": {"code": "CAD", "name": "Canadian Dollar"},
    "AUS": {"code": "AUD", "name": "Australian Dollar"},
    "KOR": {"code": "KRW", "name": "South Korean Won"},
    "BRA": {"code": "BRL", "name": "Brazilian Real"},
    "PAK": {"code": "PKR", "name": "Pakistani Rupee"},
    "BGD": {"code": "BDT", "name": "Bangladeshi Taka"},
}

COUNTRY_INDICES: Dict[str, tuple[str, str]] = {
    "IND": ("^NSEI", "NIFTY 50"),
    "USA": ("^GSPC", "S&P 500"),
    "CHN": ("000001.SS", "SSE Composite"),
    "JPN": ("^N225", "Nikkei 225"),
    "GBR": ("^FTSE", "FTSE 100"),
    "DEU": ("^GDAXI", "DAX"),
    "FRA": ("^FCHI", "CAC 40"),
    "ITA": ("FTSEMIB.MI", "FTSE MIB"),
    "ESP": ("^IBEX", "IBEX 35"),
    "CAN": ("^GSPTSE", "S&P/TSX Composite"),
    "AUS": ("^AXJO", "S&P/ASX 200"),
    "KOR": ("^KS11", "KOSPI"),
    "BRA": ("^BVSP", "IBOVESPA"),
    "RUS": ("IMOEX.ME", "MOEX Russia"),
    "SGP": ("^STI", "Straits Times Index"),
    "IDN": ("^JKSE", "IDX Composite"),
    "MEX": ("^MXX", "IPC Mexico"),
    "TUR": ("XU100.IS", "BIST 100"),
    "CHE": ("^SSMI", "SMI"),
    "SAU": ("^TASI.SR", "Tadawul All Share"),
    "ZAF": ("^J203.JO", "FTSE/JSE All Share"),
    "ARG": ("^MERV", "MERVAL"),
}

DICTATORSHIP_ISO3 = {
    "AFG", "ARE", "AZE", "BDI", "BFA", "BHR", "BLR", "BRN", "CAF", "CHN",
    "CMR", "COD", "COG", "CUB", "DJI", "DZA", "EGY", "ERI", "ETH", "GAB",
    "GIN", "GNQ", "HTI", "IRN", "JOR", "KAZ", "KHM", "KWT", "LAO", "LBY",
    "MLI", "MMR", "NER", "NIC", "OMN", "PRK", "QAT", "RUS", "RWA", "SAU",
    "SDN", "SOM", "SSD", "SWZ", "SYR", "TCD", "TJK", "TKM", "UGA", "UZB",
    "VEN", "VNM", "YEM", "ZWE",
}

FALLBACK_HDI: Dict[str, Dict[str, Any]] = {
    "ISL": {"hdi": 0.972, "rank": 1}, "NOR": {"hdi": 0.970, "rank": 2},
    "CHE": {"hdi": 0.970, "rank": 2}, "DNK": {"hdi": 0.962, "rank": 4},
    "DEU": {"hdi": 0.959, "rank": 5}, "SWE": {"hdi": 0.959, "rank": 5},
    "AUS": {"hdi": 0.958, "rank": 7}, "NLD": {"hdi": 0.955, "rank": 8},
    "SGP": {"hdi": 0.949, "rank": 10}, "GBR": {"hdi": 0.946, "rank": 13},
    "ARE": {"hdi": 0.940, "rank": 15}, "CAN": {"hdi": 0.939, "rank": 16},
    "USA": {"hdi": 0.938, "rank": 17}, "NZL": {"hdi": 0.938, "rank": 17},
    "KOR": {"hdi": 0.937, "rank": 20}, "JPN": {"hdi": 0.925, "rank": 23},
    "FRA": {"hdi": 0.920, "rank": 26}, "ISR": {"hdi": 0.919, "rank": 27},
    "ESP": {"hdi": 0.918, "rank": 28}, "ITA": {"hdi": 0.915, "rank": 29},
    "SAU": {"hdi": 0.900, "rank": 37}, "ARG": {"hdi": 0.865, "rank": 47},
    "TUR": {"hdi": 0.853, "rank": 51}, "RUS": {"hdi": 0.832, "rank": 56},
    "CHN": {"hdi": 0.797, "rank": 75}, "MEX": {"hdi": 0.789, "rank": 81},
    "BRA": {"hdi": 0.786, "rank": 84}, "LKA": {"hdi": 0.776, "rank": 89},
    "ZAF": {"hdi": 0.741, "rank": 106}, "IDN": {"hdi": 0.728, "rank": 112},
    "IND": {"hdi": 0.700, "rank": 127}, "BGD": {"hdi": 0.685, "rank": 130},
    "NPL": {"hdi": 0.622, "rank": 145}, "PAK": {"hdi": 0.544, "rank": 164},
}

CATEGORY_QUERIES: Dict[str, str] = {
    "SOCIAL": "(education OR health OR welfare OR culture OR society OR population OR sports)",
    "POLITICAL": "(government OR parliament OR election OR minister OR president OR diplomacy OR law)",
    "ECONOMIC": "(economy OR GDP OR trade OR inflation OR market OR bank OR investment OR currency)",
}

PREFERRED_PUBLISHERS = (
    "bbc", "cnn", "new york times", "reuters", "associated press",
    "bloomberg", "the guardian", "al jazeera", "financial times", "wall street journal",
)


def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cache (
                cache_key TEXT PRIMARY KEY,
                payload TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )


def get_cached(key: str, ttl: int) -> Optional[Any]:
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT payload, updated_at FROM cache WHERE cache_key = ?", (key,)
        ).fetchone()
    if row and (time.time() - row[1]) < ttl:
        return json.loads(row[0])
    return None


def set_cached(key: str, data: Any) -> None:
    init_db()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "REPLACE INTO cache (cache_key, payload, updated_at) VALUES (?, ?, ?)",
            (key, json.dumps(data), time.time()),
        )


def load_hdi_table() -> Dict[str, Dict[str, Any]]:
    hdi_map = dict(FALLBACK_HDI)
    csv_path = Path("hdr_data.csv")
    if csv_path.exists():
        try:
            df = pd.read_csv(csv_path)
            if {"iso3", "hdi", "hdi_rank"}.issubset(df.columns):
                latest = df.dropna(subset=["hdi"]).sort_values("year").groupby("iso3").last()
                for iso3, row in latest.iterrows():
                    hdi_map[str(iso3).upper()] = {
                        "hdi": round(float(row["hdi"]), 3),
                        "rank": int(row["hdi_rank"]),
                    }
        except Exception:
            pass
    return hdi_map


def fetch_world_bank_macro() -> Dict[str, Dict[str, Any]]:
    countries_url = "https://api.worldbank.org/v2/country?format=json&per_page=300"
    gdp_url = "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.MKTP.CD?format=json&per_page=300&mrv=1"
    pci_url = "https://api.worldbank.org/v2/country/all/indicator/NY.GDP.PCAP.CD?format=json&per_page=300&mrv=1"

    c_resp = requests.get(countries_url, headers=HEADERS, timeout=20).json()
    valid_countries: Dict[str, Dict[str, Any]] = {}
    for item in c_resp[1]:
        if item.get("region", {}).get("id") != "NA":
            iso3 = item["id"]
            valid_countries[iso3] = {
                "iso3": iso3,
                "name": item["name"],
                "region": item.get("region", {}).get("value", "N/A"),
                "capital": item.get("capitalCity", ""),
                "latitude": item.get("latitude", ""),
                "longitude": item.get("longitude", ""),
                "gdp": None,
                "gdp_year": None,
                "gdp_rank": None,
                "pci": None,
                "pci_year": None,
                "pci_rank": None,
            }

    gdp_resp = requests.get(gdp_url, headers=HEADERS, timeout=20).json()
    for entry in gdp_resp[1]:
        iso3 = entry.get("countryiso3code")
        if iso3 in valid_countries and entry.get("value") is not None:
            valid_countries[iso3]["gdp"] = float(entry["value"])
            valid_countries[iso3]["gdp_year"] = entry.get("date")

    pci_resp = requests.get(pci_url, headers=HEADERS, timeout=20).json()
    for entry in pci_resp[1]:
        iso3 = entry.get("countryiso3code")
        if iso3 in valid_countries and entry.get("value") is not None:
            valid_countries[iso3]["pci"] = float(entry["value"])
            valid_countries[iso3]["pci_year"] = entry.get("date")

    gdp_sorted = sorted(
        [c for c in valid_countries.values() if c["gdp"] is not None],
        key=lambda x: x["gdp"],
        reverse=True,
    )
    for idx, c in enumerate(gdp_sorted, start=1):
        valid_countries[c["iso3"]]["gdp_rank"] = idx

    pci_sorted = sorted(
        [c for c in valid_countries.values() if c["pci"] is not None],
        key=lambda x: x["pci"],
        reverse=True,
    )
    for idx, c in enumerate(pci_sorted, start=1):
        valid_countries[c["iso3"]]["pci_rank"] = idx

    return valid_countries


def _format_commons_url(raw_url: str) -> str:
    if not raw_url:
        return ""
    secure = raw_url.replace("http://", "https://")
    return f"{secure}?width=320" if "Special:FilePath" in secure else secure


def fetch_wikidata_leaders() -> Dict[str, Dict[str, str]]:
    sparql_query = """
    SELECT ?iso3
           (SAMPLE(?hosLabel) AS ?headOfState)
           (SAMPLE(?hosImg) AS ?headOfStateImg)
           (SAMPLE(?hogLabel) AS ?headOfGov)
           (SAMPLE(?hogImg) AS ?headOfGovImg)
           (SAMPLE(?currCode) AS ?currencyCode)
           (SAMPLE(?currLabel) AS ?currencyName)
           (GROUP_CONCAT(DISTINCT ?govFormLabel; separator=" | ") AS ?formOfGov)
    WHERE {
      ?country wdt:P31 wd:Q3624078;
               wdt:P298 ?iso3.
      OPTIONAL {
        ?country p:P35 ?hosStmt.
        ?hosStmt ps:P35 ?hos.
        FILTER NOT EXISTS { ?hosStmt pq:P582 ?hosEnd. }
        ?hos rdfs:label ?hosLabel FILTER(LANG(?hosLabel) = "en").
        OPTIONAL { ?hos wdt:P18 ?hosImg. }
      }
      OPTIONAL {
        ?country p:P6 ?hogStmt.
        ?hogStmt ps:P6 ?hog.
        FILTER NOT EXISTS { ?hogStmt pq:P582 ?hogEnd. }
        ?hog rdfs:label ?hogLabel FILTER(LANG(?hogLabel) = "en").
        OPTIONAL { ?hog wdt:P18 ?hogImg. }
      }
      OPTIONAL {
        ?country p:P38 ?currStmt.
        ?currStmt ps:P38 ?curr.
        FILTER NOT EXISTS { ?currStmt pq:P582 ?currEnd. }
        ?curr wdt:P498 ?currCode.
        ?curr rdfs:label ?currLabel FILTER(LANG(?currLabel) = "en").
      }
      OPTIONAL {
        ?country p:P122 ?govFormStmt.
        ?govFormStmt ps:P122 ?govForm.
        FILTER NOT EXISTS { ?govFormStmt pq:P582 ?govFormEnd. }
        ?govForm rdfs:label ?govFormLabel FILTER(LANG(?govFormLabel) = "en").
      }
    }
    GROUP BY ?iso3
    """
    url = "https://query.wikidata.org/sparql"
    leaders: Dict[str, Dict[str, str]] = {}
    try:
        resp = requests.get(
            url,
            params={"query": sparql_query, "format": "json"},
            headers=HEADERS,
            timeout=25,
        )
        resp.raise_for_status()
        bindings = resp.json().get("results", {}).get("bindings", [])
        for row in bindings:
            iso3 = row["iso3"]["value"].upper()
            raw_forms = [
                f.strip().capitalize()
                for f in row.get("formOfGov", {}).get("value", "").split(" | ")
                if f.strip()
            ]
            specific = [f for f in raw_forms if " " in f] or raw_forms
            clean_gov_form = " / ".join(dict.fromkeys(specific[:2])) if specific else "Not listed"

            leaders[iso3] = {
                "head_of_state": row.get("headOfState", {}).get("value", "N/A"),
                "head_of_state_img": _format_commons_url(row.get("headOfStateImg", {}).get("value", "")),
                "head_of_gov": row.get("headOfGov", {}).get("value", "N/A"),
                "head_of_gov_img": _format_commons_url(row.get("headOfGovImg", {}).get("value", "")),
                "currency_code": row.get("currencyCode", {}).get("value", ""),
                "currency_name": row.get("currencyName", {}).get("value", ""),
                "form_of_gov": clean_gov_form,
            }
    except Exception:
        pass
    return leaders


def fetch_usd_exchange_rates(force_refresh: bool = False) -> Dict[str, float]:
    cache_key = "usd_fx_rates_v1"
    if not force_refresh:
        cached = get_cached(cache_key, FX_TTL_SECONDS)
        if cached:
            return cached
    try:
        resp = requests.get("https://open.er-api.com/v6/latest/USD", headers=HEADERS, timeout=15)
        resp.raise_for_status()
        rates = resp.json().get("rates", {})
        if rates:
            set_cached(cache_key, rates)
            return rates
    except Exception:
        pass
    return {}


def get_all_countries_data(force_refresh: bool = False) -> Dict[str, Dict[str, Any]]:
    cache_key = "all_countries_macro_v5"
    if not force_refresh:
        cached = get_cached(cache_key, MACRO_TTL_SECONDS)
        if cached:
            return cached

    countries = fetch_world_bank_macro()
    leaders = fetch_wikidata_leaders()
    hdi_table = load_hdi_table()

    for iso3, info in countries.items():
        leader_info = leaders.get(iso3, {})
        fallback_curr = FALLBACK_CURRENCIES.get(iso3, {})
        info["head_of_state"] = leader_info.get("head_of_state", "Not listed")
        info["head_of_state_img"] = leader_info.get("head_of_state_img", "")
        info["head_of_gov"] = leader_info.get("head_of_gov", "Not listed")
        info["head_of_gov_img"] = leader_info.get("head_of_gov_img", "")
        info["form_of_gov"] = leader_info.get("form_of_gov", "Not listed")
        info["currency_code"] = leader_info.get("currency_code") or fallback_curr.get("code", "")
        info["currency_name"] = leader_info.get("currency_name") or fallback_curr.get("name", "")

        hdi_info = hdi_table.get(iso3, {})
        info["hdi"] = hdi_info.get("hdi")
        info["hdi_rank"] = hdi_info.get("rank")

    set_cached(cache_key, countries)
    return countries

def _fetch_leader_photo(person_name: str) -> str:
    if not person_name or person_name in ("Not listed", "N/A"):
        return ""
    slug = urllib.parse.quote(person_name.strip().replace(" ", "_"))
    url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
    try:
        resp = requests.get(url, headers=HEADERS, timeout=8)
        if resp.status_code == 200:
            return resp.json().get("thumbnail", {}).get("source", "")
    except Exception:
        pass
    return ""


def fetch_country_governance(iso3: str, force_refresh: bool = False) -> Dict[str, str]:
    iso3 = iso3.strip().upper()
    cache_key = f"gov_v2_{iso3}"
    if not force_refresh:
        cached = get_cached(cache_key, MACRO_TTL_SECONDS)
        if cached and (cached.get("head_of_state") != "Not listed" or cached.get("head_of_gov") != "Not listed"):
            return cached

    sparql_query = f"""
    SELECT
      (SAMPLE(?hosLabel) AS ?headOfState)
      (SAMPLE(?hogLabel) AS ?headOfGov)
      (SAMPLE(?currCode) AS ?currencyCode)
      (SAMPLE(?currLabel) AS ?currencyName)
      (GROUP_CONCAT(DISTINCT ?govFormLabel; separator=" | ") AS ?formOfGov)
    WHERE {{
      ?country wdt:P31 wd:Q3624078;
               wdt:P298 "{iso3}".
      OPTIONAL {{
        ?country p:P35 ?hosStmt.
        ?hosStmt ps:P35 ?hos.
        FILTER NOT EXISTS {{ ?hosStmt pq:P582 ?hosEnd. }}
        ?hos rdfs:label ?hosLabel FILTER(LANG(?hosLabel) = "en").
      }}
      OPTIONAL {{
        ?country p:P6 ?hogStmt.
        ?hogStmt ps:P6 ?hog.
        FILTER NOT EXISTS {{ ?hogStmt pq:P582 ?hogEnd. }}
        ?hog rdfs:label ?hogLabel FILTER(LANG(?hogLabel) = "en").
      }}
      OPTIONAL {{
        ?country p:P38 ?currStmt.
        ?currStmt ps:P38 ?curr.
        FILTER NOT EXISTS {{ ?currStmt pq:P582 ?currEnd. }}
        ?curr wdt:P498 ?currCode.
        ?curr rdfs:label ?currLabel FILTER(LANG(?currLabel) = "en").
      }}
      OPTIONAL {{
        ?country p:P122 ?govFormStmt.
        ?govFormStmt ps:P122 ?govForm.
        FILTER NOT EXISTS {{ ?govFormStmt pq:P582 ?govFormEnd. }}
        ?govForm rdfs:label ?govFormLabel FILTER(LANG(?govFormLabel) = "en").
      }}
    }}
    """
    try:
        resp = requests.get(
            "https://query.wikidata.org/sparql",
            params={"query": sparql_query, "format": "json"},
            headers=HEADERS,
            timeout=12,
        )
        resp.raise_for_status()
        bindings = resp.json().get("results", {}).get("bindings", [])
        if bindings:
            row = bindings[0]
            hos = row.get("headOfState", {}).get("value") or "Not listed"
            hog = row.get("headOfGov", {}).get("value") or "Not listed"
            raw_forms = [
                f.strip().capitalize()
                for f in row.get("formOfGov", {}).get("value", "").split(" | ")
                if f.strip()
            ]
            specific = [f for f in raw_forms if " " in f] or raw_forms
            clean_gov_form = " / ".join(dict.fromkeys(specific[:2])) if specific else "Not listed"

            fallback_curr = FALLBACK_CURRENCIES.get(iso3, {})
            data = {
                "head_of_state": hos,
                "head_of_state_img": _fetch_leader_photo(hos),
                "head_of_gov": hog,
                "head_of_gov_img": _fetch_leader_photo(hog) if hog != hos else "",
                "form_of_gov": clean_gov_form,
                "currency_code": row.get("currencyCode", {}).get("value") or fallback_curr.get("code", ""),
                "currency_name": row.get("currencyName", {}).get("value") or fallback_curr.get("name", ""),
            }
            if hos != "Not listed" or hog != "Not listed":
                set_cached(cache_key, data)
            return data
    except Exception:
        pass
    return {}
def get_government_type(country: Dict[str, Any]) -> str:
    iso3 = (country.get("iso3") or "").upper()
    gov_form = (country.get("form_of_gov") or "").lower()
    autocratic_terms = ("dictatorship", "one-party", "absolute monarchy", "junta", "totalitarian")
    if iso3 in DICTATORSHIP_ISO3 or any(term in gov_form for term in autocratic_terms):
        return "Dictatorship"
    return "Democracy"


def fetch_country_weather(country: Dict[str, Any], force_refresh: bool = False) -> str:
    lat = str(country.get("latitude") or country.get("lat") or "").strip()
    lon = str(country.get("longitude") or country.get("lon") or "").strip()
    location_label = str(country.get("capital") or country.get("name") or "").strip()

    if not location_label:
        return "Weather data unavailable"

    # 1. Primary: Open-Meteo (live, no caching)
    try:
        if not lat or not lon:
            geo_resp = requests.get(
                "https://geocoding-api.open-meteo.com/v1/search",
                params={"name": location_label, "count": 1, "language": "en", "format": "json"},
                headers=HEADERS,
                timeout=6,
            )
            if geo_resp.status_code == 200:
                geo = geo_resp.json().get("results") or []
                if geo:
                    lat, lon = str(geo[0]["latitude"]), str(geo[0]["longitude"])
                    location_label = geo[0].get("name", location_label)

        if lat and lon:
            resp = requests.get(
                "https://api.open-meteo.com/v1/forecast",
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
                },
                headers=HEADERS,
                timeout=8,
            )
            if resp.status_code == 200:
                cur = resp.json().get("current", {})
                if cur.get("temperature_2m") is not None:
                    cond = WMO_CODES.get(int(cur.get("weather_code") or 0), "Clear")
                    return (
                        f"{cur['temperature_2m']}°C, {cond} | "
                        f"Humidity: {cur.get('relative_humidity_2m')}% | "
                        f"Wind: {cur.get('wind_speed_10m')} km/h ({location_label})"
                    )
    except Exception:
        pass

    # 2. Live fallback: wttr.in (activates automatically if Render's shared IP is rate-limited)
    try:
        fb = requests.get(
            f"https://wttr.in/{urllib.parse.quote(location_label)}?format=j1",
            headers={"User-Agent": "NationNow/1.0", "Accept": "application/json"},
            timeout=8,
        )
        if fb.status_code == 200:
            cur = fb.json()["current_condition"][0]
            temp = cur["temp_C"]
            hum = cur["humidity"]
            wind = cur["windspeedKmph"]
            cond = cur["weatherDesc"][0]["value"]
            return f"{temp}°C, {cond} | Humidity: {hum}% | Wind: {wind} km/h ({location_label})"
    except Exception:
        pass

    return "Weather data unavailable"
def fetch_stock_market_status(iso3: str, force_refresh: bool = False) -> str:
    index_info = COUNTRY_INDICES.get(iso3)
    if not index_info:
        return "No major benchmark index tracked"

    symbol, index_name = index_info
    cache_key = f"stock_v1_{iso3}"
    if not force_refresh:
        cached = get_cached(cache_key, STOCK_TTL_SECONDS)
        if cached:
            return cached

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
    try:
        resp = requests.get(
            url,
            params={"interval": "1d", "range": "2d"},
            headers=HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        meta = resp.json()["chart"]["result"][0]["meta"]
        price = meta.get("regularMarketPrice")
        prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")

        if price is not None and prev_close:
            diff = float(price) - float(prev_close)
            pct = (diff / float(prev_close)) * 100
            if diff > 0:
                trend = f"UP ▲ +{diff:,.2f} (+{pct:.2f}%)"
            elif diff < 0:
                trend = f"DOWN ▼ {diff:,.2f} ({pct:.2f}%)"
            else:
                trend = "FLAT ▬ 0.00 (0.00%)"

            summary = f"{index_name}: {float(price):,.2f} | {trend}"
            set_cached(cache_key, summary)
            return summary
    except Exception:
        pass
    return f"{index_name}: Live market data unavailable"


def fetch_stock_chart_data(iso3: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
    index_info = COUNTRY_INDICES.get(iso3)
    if not index_info:
        return None

    symbol, index_name = index_info
    cache_key = f"stock_chart_v1_{iso3}"
    if not force_refresh:
        cached = get_cached(cache_key, STOCK_TTL_SECONDS)
        if cached:
            return cached

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}"
    try:
        resp = requests.get(
            url,
            params={"interval": "1d", "range": "1mo"},
            headers=HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()["chart"]["result"][0]
        meta = result["meta"]
        timestamps = result.get("timestamp", [])
        closes_raw = result.get("indicators", {}).get("quote", [{}])[0].get("close", [])

        dates, closes = [], []
        for ts, val in zip(timestamps, closes_raw):
            if val is not None:
                dates.append(datetime.fromtimestamp(ts).strftime("%d %b"))
                closes.append(round(float(val), 2))

        price = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0))
        prev_close = float(meta.get("chartPreviousClose") or meta.get("previousClose") or (closes[-2] if len(closes) > 1 else price))
        diff = price - prev_close
        pct = (diff / prev_close * 100) if prev_close else 0.0

        payload = {
            "index_name": index_name,
            "price": price,
            "diff": diff,
            "pct": pct,
            "dates": dates,
            "closes": closes,
        }
        set_cached(cache_key, payload)
        return payload
    except Exception:
        return None


def _tokenize(text: str) -> set:
    stopwords = {"the", "and", "for", "with", "from", "that", "this", "into", "over", "after"}
    words = set(re.findall(r"[a-z0-9]{3,}", text.lower()))
    return words - stopwords


def _query_rss(query_str: str) -> List[Dict[str, str]]:
    q = urllib.parse.quote(query_str)
    rss_url = f"https://news.google.com/rss/search?q={q}&hl=en-IN&gl=IN&ceid=IN:en"
    resp = requests.get(rss_url, headers=HEADERS, timeout=12)
    resp.raise_for_status()

    root = ET.fromstring(resp.content)
    items: List[Dict[str, str]] = []
    for item in root.findall("./channel/item")[:15]:
        full_title = item.findtext("title") or ""
        pub_date = item.findtext("pubDate") or ""
        source_el = item.find("source")
        source_name = source_el.text if (source_el is not None and source_el.text) else "News"
        clean_title = full_title.rsplit(" - ", 1)[0].strip() if " - " in full_title else full_title
        formatted_date = "Recent"
        if pub_date:
            try:
                formatted_date = parsedate_to_datetime(pub_date).strftime("%d %b %Y")
            except Exception:
                pass
        items.append({
            "title": clean_title,
            "url": item.findtext("link") or "#",
            "source": source_name,
            "date": formatted_date,
        })

    items.sort(key=lambda x: 0 if any(p in x["source"].lower() for p in PREFERRED_PUBLISHERS) else 1)
    return items


def fetch_categorized_news(country_name: str, iso3: str, force_refresh: bool = False) -> Dict[str, Optional[Dict[str, str]]]:
    cache_key = f"news_cat_v1_{iso3}"
    if not force_refresh:
        cached = get_cached(cache_key, NEWS_TTL_SECONDS)
        if cached and all(cached.get(c) for c in ("SOCIAL", "POLITICAL", "ECONOMIC")):
            return cached

    result: Dict[str, Optional[Dict[str, str]]] = {"SOCIAL": None, "POLITICAL": None, "ECONOMIC": None}
    seen_tokens: List[set] = []

    for category, keywords in CATEGORY_QUERIES.items():
        try:
            for art in _query_rss(f'"{country_name}" {keywords} when:7d'):
                tokens = _tokenize(art["title"])
                if tokens and all((len(tokens & ex) / len(tokens | ex)) <= 0.45 for ex in seen_tokens):
                    seen_tokens.append(tokens)
                    result[category] = art
                    break
        except Exception:
            pass

    missing = [c for c, v in result.items() if v is None]
    if missing:
        try:
            for art in _query_rss(f'"{country_name}" when:7d'):
                if not missing:
                    break
                tokens = _tokenize(art["title"])
                if tokens and all((len(tokens & ex) / len(tokens | ex)) <= 0.45 for ex in seen_tokens):
                    seen_tokens.append(tokens)
                    result[missing.pop(0)] = art
        except Exception:
            pass

    if any(result.values()):
        set_cached(cache_key, result)
    return result


def format_gdp(gdp_val: Optional[float]) -> str:
    if gdp_val is None:
        return "N/A"
    if gdp_val >= 1e12:
        return f"${gdp_val / 1e12:.2f}T"
    if gdp_val >= 1e9:
        return f"${gdp_val / 1e9:.2f}B"
    return f"${gdp_val / 1e6:.2f}M"


def format_currency_vs_usd(country: Dict[str, Any], fx_rates: Dict[str, float]) -> str:
    code = (country.get("currency_code") or "").upper()
    name = country.get("currency_name") or ""
    symbol = CURRENCY_SYMBOLS.get(code, "")
    if not code:
        return "Not available"
    if code == "USD":
        return f"1$ = $1.00 USD ({name or 'United States Dollar'})"
    rate = fx_rates.get(code)
    if rate is None:
        return f"{code} ({name}) — Live rate unavailable"
    formatted_rate = f"{rate:,.4f}" if rate < 1 else f"{rate:,.2f}"
    return f"1$ = {symbol}{formatted_rate} {code} ({name})" if name else f"1$ = {symbol}{formatted_rate} {code}"


def find_country(query: str, countries: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    q = query.strip().lower()
    if not q:
        return None
    if q in ALIASES and ALIASES[q] in countries:
        return countries[ALIASES[q]]
    if q.upper() in countries:
        return countries[q.upper()]
    for info in countries.values():
        if info["name"].lower() == q:
            return info
    matches = [info for info in countries.values() if q in info["name"].lower()]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(m["name"] for m in matches[:6])
        print(f"Multiple countries matched '{query}': {names}. Please type the full name.")
    return None


def display_country_report(country: Dict[str, Any], fx_rates: Dict[str, float]) -> None:
    hos = country.get("head_of_state") or "Not listed"
    hog = country.get("head_of_gov") or "Not listed"
    if hog in ("Not listed", "N/A"):
        hog = f"{hos} (Executive)" if hos not in ("Not listed", "N/A") else "Not listed"

    gdp_str = format_gdp(country.get("gdp"))
    gdp_rank = f"Rank #{country['gdp_rank']}" if country.get("gdp_rank") else "Unranked"

    pci_val = country.get("pci")
    pci_str = f"${pci_val:,.0f}" if pci_val is not None else "N/A"
    pci_rank = f"Rank #{country['pci_rank']}" if country.get("pci_rank") else "Unranked"

    hdi_val = country.get("hdi")
    hdi_str = f"{hdi_val:.3f}" if hdi_val is not None else "N/A"
    hdi_rank = f"Rank #{country['hdi_rank']}" if country.get("hdi_rank") else "Unranked"

    print("\n" + "=" * 75)
    print(f"Country: {country['name']} ({country['iso3']})")
    print(f"Government: {get_government_type(country)}")
    print(f"Form of the Government: {country.get('form_of_gov', 'Not listed')}")
    print(f"Head of the State: {hos}")
    print(f"Head of the Government: {hog}")
    print(f"GDP: {gdp_str} ({gdp_rank})")
    print(f"Per Capita Income: {pci_str} ({pci_rank})")
    print(f"HDI Ranking: {hdi_rank} (Score: {hdi_str})")
    print(f"National Currency Value: {format_currency_vs_usd(country, fx_rates)}")
    print(f"Stock Market: {fetch_stock_market_status(country['iso3'])}")
    print(f"Current Weather: {fetch_country_weather(country)}")

    print("\nTop 3 Latest Developments:")
    categorized_news = fetch_categorized_news(country["name"], country["iso3"])
    for category in ("SOCIAL", "POLITICAL", "ECONOMIC"):
        item = categorized_news.get(category)
        if item:
            print(f"{category} - [{item['date']}] {item['title']} ({item['source']})")
        else:
            print(f"{category} - No recent development found.")
    print("=" * 75 + "\n")


if __name__ == "__main__":
    print("Loading NationNow global database...")
    all_countries = get_all_countries_data()
    live_fx_rates = fetch_usd_exchange_rates()
    print(f"Ready! Loaded {len(all_countries)} countries.\n")

    while True:
        user_input = input("Enter country name: ").strip()
        if user_input.lower() in ("exit", "quit", "q"):
            break

        matched_country = find_country(user_input, all_countries)
        if not matched_country:
            print(f"Country '{user_input}' not found. Try again (e.g., India, China, Japan).\n")
            continue

        display_country_report(matched_country, live_fx_rates)
