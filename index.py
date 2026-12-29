"""
School Information page - backend MVP (Option B: SchoolDigger Pro + free NCES data)
=================================================================================

What it does
------------
* Geocodes the visitor's search (address, city or zip) with the Google Geocoding API.
* Finds schools with the SchoolDigger API (Pro plan):
    - address search -> schools NEAR the address (radius search), NOT zoned schools
    - city / zip     -> schools in that city / zip
  Results are grouped into Elementary, Middle, High, Charter and Private, with map markers.
* Looks up the public school district for an address with the free NCES EDGE
  school district boundary service (public domain).
* Lead capture: full name, email, phone, residential address (+ consent).
  Leads are saved to SQLite, sent to the CRM by webhook, the visitor gets an email,
  and the Realtor gets an email and a text message (SMTP + Twilio, optional).
* School details are only returned with a valid lead token (mandatory form).
* MOCK mode: with no API keys set, the API serves sample Miami data so the
  frontend can be built and tested without paying for anything.

Compliance notes built into the code (see the client report)
-------------------------------------------------------------
* SchoolDigger data is cached for at most 23 hours (their terms allow up to 24 hours).
* No SchoolDigger data is copied into the lead record or the CRM. Only the school
  ID and name a lead viewed are kept.
* Only the address / coordinates are sent to Google, SchoolDigger and NCES,
  never the visitor's name, email or phone.
* Every address response carries a disclaimer: confirm school assignment with the district.

Run
---
    pip install fastapi uvicorn httpx python-dotenv
    uvicorn index:app --reload --port 8000
    # API docs: http://localhost:8000/docs

Environment variables (all optional; read from the .env file next to this file)
-------------------------------------------------------------------------------
    Missing SchoolDigger keys -> mock schools. Missing Google key -> every search is
    treated as downtown Miami. Missing notification settings -> notification skipped.

    GOOGLE_MAPS_API_KEY        Google server key: Geocoding API + Places API (New). Must not have
                               "Websites" (referrer) restrictions; restrict by server IP instead
    SCHOOLDIGGER_APP_ID        SchoolDigger appID
    SCHOOLDIGGER_APP_KEY       SchoolDigger appKey
    SCHOOLDIGGER_BASE_URL      default https://api.schooldigger.com/v3.1
    NCES_DISTRICT_LAYER_URL    default NCES EDGE 2024-25 composite district layer
    SEARCH_RADIUS_MILES        default 5
    CRM_WEBHOOK_URL            POST target for new leads (JSON)
    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM
    REALTOR_EMAIL, REALTOR_PHONE (E.164, e.g. +13055550100)
    TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_FROM_NUMBER
    DATABASE_PATH              default leads.db
    CORS_ORIGINS               comma-separated, default *
    MOCK_MODE                  "1" forces mock data even if keys are set

Endpoints
---------
    GET  /                          The School Information page (index.html)
    POST /api/find-schools          Lead form + address -> lead token + nearby schools
    GET  /api/search?q=...          City or zip browse (public list, no details)
    GET  /api/autocomplete?q=...    Address suggestions while typing (Google Places)
    POST /api/leads                 Lead form for the city/zip flow -> lead token
    GET  /api/schools/{school_id}   Full school details (header X-Lead-Token required)
    GET  /api/health                Status and which integrations are live
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import smtplib
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Optional

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator

# --------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("school_finder")
logging.getLogger("httpx").setLevel(logging.WARNING)  # its INFO logs print full URLs, including API keys

load_dotenv(Path(__file__).with_name(".env"))


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


GOOGLE_KEY = env("GOOGLE_MAPS_API_KEY")
SD_APP_ID = env("SCHOOLDIGGER_APP_ID")
SD_APP_KEY = env("SCHOOLDIGGER_APP_KEY")
SD_BASE = env("SCHOOLDIGGER_BASE_URL", "https://api.schooldigger.com/v3.1").rstrip("/")
NCES_DISTRICT_URL = env(
    "NCES_DISTRICT_LAYER_URL",
    "https://nces.ed.gov/opengis/rest/services/School_District_Boundaries/"
    "EDGE_SCHOOLDISTRICT_TL25_SY2425/MapServer/1",
).rstrip("/")
RADIUS_MILES = float(env("SEARCH_RADIUS_MILES", "5") or 5)
DB_PATH = env("DATABASE_PATH", "leads.db")
LEAD_TOKEN_DAYS = 30
SD_CACHE_SECONDS = 23 * 3600  # SchoolDigger terms: cache max 24 hours

_FORCE_MOCK = env("MOCK_MODE") == "1"
MOCK_SCHOOLS = _FORCE_MOCK or not (SD_APP_ID and SD_APP_KEY)
MOCK_LOCATION = _FORCE_MOCK or not GOOGLE_KEY  # without Google, every search is placed in downtown Miami

ZONING_DISCLAIMER = (
    "Schools shown are near this address and may not be the schools it is zoned for. "
    "Please confirm school assignment with the school district."
)

# --------------------------------------------------------------------------------------
# Errors returned to the frontend (match the mockup's empty and error states)
# --------------------------------------------------------------------------------------


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, extra: dict | None = None):
        self.status, self.code, self.message, self.extra = status, code, message, extra or {}


# --------------------------------------------------------------------------------------
# Small TTL cache (in memory). Use Redis in production if you run several workers.
# --------------------------------------------------------------------------------------


class TTLCache:
    def __init__(self, ttl_seconds: int, max_items: int = 5000):
        self.ttl, self.max_items = ttl_seconds, max_items
        self._data: dict[str, tuple[float, Any]] = {}

    def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if not item:
            return None
        expires, value = item
        if expires < time.time():
            self._data.pop(key, None)
            return None
        return value

    def set(self, key: str, value: Any) -> None:
        if len(self._data) >= self.max_items:
            # drop the oldest-expiring tenth
            for k, _ in sorted(self._data.items(), key=lambda kv: kv[1][0])[: self.max_items // 10]:
                self._data.pop(k, None)
        self._data[key] = (time.time() + self.ttl, value)


sd_cache = TTLCache(SD_CACHE_SECONDS)
geo_cache = TTLCache(30 * 24 * 3600)
district_cache = TTLCache(30 * 24 * 3600)

# --------------------------------------------------------------------------------------
# Database (SQLite). Leads and the schools each lead viewed (ID + name only).
# --------------------------------------------------------------------------------------


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with closing(db()) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS leads (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at      TEXT NOT NULL,
                full_name       TEXT NOT NULL,
                email           TEXT NOT NULL,
                phone           TEXT NOT NULL,
                address         TEXT,
                formatted_address TEXT,
                latitude        REAL,
                longitude       REAL,
                source          TEXT NOT NULL,      -- 'find_schools' | 'school_click'
                search_query    TEXT,
                consent_contact INTEGER NOT NULL,   -- agreed to be contacted (email/phone)
                consent_sms     INTEGER NOT NULL,   -- agreed to text messages (TCPA)
                token           TEXT UNIQUE NOT NULL,
                token_expires   TEXT NOT NULL,
                ip              TEXT,
                user_agent      TEXT
            );
            CREATE TABLE IF NOT EXISTS lead_school_views (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                lead_id     INTEGER NOT NULL REFERENCES leads(id),
                school_id   TEXT NOT NULL,
                school_name TEXT,
                viewed_at   TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_leads_token ON leads(token);
            """
        )


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save_lead(lead: "LeadIn", geo: dict | None, source: str, query: str | None,
              ip: str | None, ua: str | None) -> dict:
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=LEAD_TOKEN_DAYS)).isoformat(timespec="seconds")
    with closing(db()) as conn, conn:
        cur = conn.execute(
            """INSERT INTO leads (created_at, full_name, email, phone, address, formatted_address,
                   latitude, longitude, source, search_query, consent_contact, consent_sms,
                   token, token_expires, ip, user_agent)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (now_iso(), lead.full_name, lead.email, lead.phone, lead.address,
             geo.get("formatted_address") if geo else None,
             geo.get("lat") if geo else None, geo.get("lng") if geo else None,
             source, query, int(lead.consent_contact), int(lead.consent_sms),
             token, expires, ip, ua),
        )
        lead_id = cur.lastrowid
    return {"id": lead_id, "token": token, "expires": expires}


def lead_from_token(token: str | None) -> sqlite3.Row:
    if not token:
        raise ApiError(401, "lead_required", "Please fill in the form to see school details.")
    with closing(db()) as conn:
        row = conn.execute("SELECT * FROM leads WHERE token = ?", (token,)).fetchone()
    if not row or row["token_expires"] < now_iso():
        raise ApiError(401, "lead_required", "Your session has expired. Please fill in the form again.")
    return row


def record_view(lead_id: int, school_id: str, school_name: str | None) -> None:
    with closing(db()) as conn, conn:
        conn.execute(
            "INSERT INTO lead_school_views (lead_id, school_id, school_name, viewed_at) VALUES (?,?,?,?)",
            (lead_id, school_id, school_name, now_iso()),
        )


# --------------------------------------------------------------------------------------
# Input models and validation
# --------------------------------------------------------------------------------------

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def normalize_us_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10 or digits[0] in "01":
        raise ValueError("Enter a valid 10-digit US phone number.")
    return "+1" + digits


class LeadIn(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., max_length=254)
    phone: str
    address: Optional[str] = Field(None, max_length=300)
    consent_contact: bool = Field(..., description="Visitor agrees to be contacted by a Realtor.")
    consent_sms: bool = Field(False, description="Visitor agrees to receive text messages (TCPA).")

    @field_validator("full_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = " ".join(v.split())
        if len(v) < 2:
            raise ValueError("Enter your full name.")
        return v

    @field_validator("email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not EMAIL_RE.match(v):
            raise ValueError("Enter a valid email address.")
        return v

    @field_validator("phone")
    @classmethod
    def _phone(cls, v: str) -> str:
        return normalize_us_phone(v)

    @field_validator("consent_contact")
    @classmethod
    def _consent(cls, v: bool) -> bool:
        if not v:
            raise ValueError("Please agree to be contacted to continue.")
        return v


class FindSchoolsIn(LeadIn):
    address: str = Field(..., min_length=5, max_length=300)


class SchoolClickLeadIn(LeadIn):
    school_id: Optional[str] = None
    search_query: Optional[str] = None


# --------------------------------------------------------------------------------------
# Google geocoding: decides whether the input is an address, a city or a zip,
# and catches typos (no result -> "check your spelling" state).
# --------------------------------------------------------------------------------------

http: httpx.AsyncClient | None = None


async def geocode(query: str) -> dict:
    q = " ".join((query or "").split())
    if len(q) < 3:
        raise ApiError(422, "invalid_input", "Enter an address, city or zip code.")
    cached = geo_cache.get(q.lower())
    if cached:
        return cached

    if MOCK_LOCATION:
        # Real schools + fake location: refuse other places instead of returning Miami schools for them.
        if not MOCK_SCHOOLS and not re.search(r"miami|\b331\d\d\b", q, re.I):
            raise ApiError(503, "geocoding_not_configured",
                           "Only Miami searches work until GOOGLE_MAPS_API_KEY is set.")
        result = mock_geocode(q)
    else:
        r = await http.get(
            "https://maps.googleapis.com/maps/api/geocode/json",
            params={"address": q, "components": "country:US", "key": GOOGLE_KEY},
        )
        r.raise_for_status()
        data = r.json()
        status = data.get("status")
        # Check for a failed request first: those also have no results, but the address isn't the problem.
        if status not in ("OK", "ZERO_RESULTS"):
            log.error("Geocoding error: %s %s", status, data.get("error_message"))
            raise ApiError(502, "geocoding_unavailable", "Location search is unavailable. Please try again.")
        if not data.get("results"):
            raise ApiError(422, "invalid_input",
                           "We couldn't find that location. Please check the spelling and try again.")
        result = parse_google_result(data["results"][0])

    geo_cache.set(q.lower(), result)
    return result


async def autocomplete(text: str) -> list[str]:
    """Address suggestions from Places API (New). Never raises: typing a full address must still work.
    Not cached, because Google's terms don't allow storing suggestions."""
    if MOCK_LOCATION:
        return []
    try:
        r = await http.post(
            "https://places.googleapis.com/v1/places:autocomplete",
            headers={"X-Goog-Api-Key": GOOGLE_KEY,
                     "X-Goog-FieldMask": "suggestions.placePrediction.text.text"},
            json={"input": text, "includedRegionCodes": ["us"]},
        )
        if r.status_code != 200:
            log.error("Places autocomplete error %s: %s", r.status_code, r.text[:300])
            return []
        return [s["placePrediction"]["text"]["text"] for s in r.json().get("suggestions") or []
                if "placePrediction" in s]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        log.error("Places autocomplete failed: %s", type(exc).__name__)
        return []


def parse_google_result(res: dict) -> dict:
    types = set(res.get("types", []))
    comps = {t: c for c in res.get("address_components", []) for t in c.get("types", [])}

    def short(t: str) -> str | None:
        return comps[t]["short_name"] if t in comps else None

    def long(t: str) -> str | None:
        return comps[t]["long_name"] if t in comps else None

    if "postal_code" in types:
        kind = "zip"
    elif types & {"locality", "sublocality", "administrative_area_level_3", "neighborhood"}:
        kind = "city"
    elif types & {"street_address", "premise", "subpremise", "route", "establishment", "point_of_interest"}:
        kind = "address"
    else:
        kind = "other"  # state, county, country: too broad for this page

    loc = res["geometry"]["location"]
    return {
        "kind": kind,
        "formatted_address": res.get("formatted_address"),
        "lat": loc["lat"],
        "lng": loc["lng"],
        "state": short("administrative_area_level_1"),
        "city": long("locality") or long("sublocality") or long("administrative_area_level_3"),
        "zip": short("postal_code"),
        "partial_match": bool(res.get("partial_match")),
    }


# --------------------------------------------------------------------------------------
# SchoolDigger API
# --------------------------------------------------------------------------------------

LEVELS = ("Elementary", "Middle", "High", "Private")


async def sd_get(path: str, params: dict) -> dict:
    full = {**params, "appID": SD_APP_ID, "appKey": SD_APP_KEY}
    key = path + "?" + json.dumps(params, sort_keys=True)
    cached = sd_cache.get(key)
    if cached is not None:
        return cached
    r = await http.get(f"{SD_BASE}{path}", params=full)
    if r.status_code == 404:
        raise ApiError(404, "not_found", "School not found.")
    if r.status_code in (401, 403):
        log.error("SchoolDigger auth/plan error %s: %s", r.status_code, r.text[:300])
        raise ApiError(502, "provider_error", "School data is temporarily unavailable.")
    if r.status_code == 429:
        raise ApiError(503, "rate_limited", "Too many searches right now. Please try again shortly.")
    r.raise_for_status()
    data = r.json()
    sd_cache.set(key, data)
    return data


async def sd_schools_for_level(geo: dict, level: str) -> list[dict]:
    """One SchoolDigger call per level. Address = radius search (Pro); city/zip = filter."""
    params: dict[str, Any] = {"level": level, "perPage": 50, "page": 1}
    if geo["kind"] == "address":
        params.update(nearLatitude=geo["lat"], nearLongitude=geo["lng"],
                      distanceMiles=RADIUS_MILES, sortBy="distance")
    elif geo["kind"] == "zip":
        params.update(st=geo["state"], zip=geo["zip"])
    elif geo["kind"] == "city":
        params.update(st=geo["state"], city=geo["city"])
    if MOCK_SCHOOLS:
        return mock_school_list(geo, level)
    data = await sd_get("/schools", params)
    return data.get("schoolList") or []


def yes(v: Any) -> bool:
    return v is True or (isinstance(v, str) and v.strip().lower() in {"yes", "true", "1"})


def latest(items: list[dict] | None, key: str = "year") -> dict:
    items = [i for i in (items or []) if isinstance(i, dict)]
    return max(items, key=lambda i: i.get(key) or 0) if items else {}


def normalize_school(s: dict) -> dict:
    """SchoolDigger record -> the small card shown in the results list and on the map."""
    addr = s.get("address") or {}
    ll = addr.get("latLong") or {}
    rank = latest(s.get("rankHistory"))
    yearly = latest(s.get("schoolYearlyDetails"))
    district = s.get("district") or {}
    return {
        "id": str(s.get("schoolid") or ""),
        "name": s.get("schoolName"),
        "level": s.get("schoolLevel"),
        "grades": f"{s.get('lowGrade') or '?'}-{s.get('highGrade') or '?'}",
        "is_charter": yes(s.get("isCharterSchool")),
        "is_private": yes(s.get("isPrivate")) or s.get("schoolLevel") == "Private",
        "is_magnet": yes(s.get("isMagnetSchool")),
        "address": ", ".join(p for p in [addr.get("street"), addr.get("city"),
                                          f"{addr.get('state') or ''} {addr.get('zip') or ''}".strip()] if p),
        "lat": ll.get("latitude"),
        "lng": ll.get("longitude"),
        "distance_miles": round(s["distance"], 2) if isinstance(s.get("distance"), (int, float)) else None,
        "phone": s.get("phone"),
        "district": district.get("districtName"),
        "students": yearly.get("numberOfStudents"),
        "rank_stars": rank.get("rankStars"),
        "rank": (f"#{rank['rank']} of {rank['rankOf']} in state ({rank.get('year')})"
                 if rank.get("rank") and rank.get("rankOf") else None),
    }


def group_schools(raw_by_level: dict[str, list[dict]], kind: str) -> dict:
    seen: set[str] = set()
    groups = {"elementary": [], "middle": [], "high": [], "charter": [], "private": []}
    for level, items in raw_by_level.items():
        for raw in items:
            s = normalize_school(raw)
            if not s["id"] or s["id"] in seen:
                continue
            seen.add(s["id"])
            if s["is_private"]:
                groups["private"].append(s)
            elif s["is_charter"]:
                groups["charter"].append(s)
            else:
                groups[level.lower()].append(s)
    sort_key = (lambda s: (s["distance_miles"] is None, s["distance_miles"] or 0, s["name"] or "")) \
        if kind == "address" else (lambda s: s["name"] or "")
    for k in groups:
        groups[k].sort(key=sort_key)
    return groups


# --------------------------------------------------------------------------------------
# NCES school district lookup (free, public domain)
# --------------------------------------------------------------------------------------


async def districts_for_point(lat: float, lng: float) -> list[dict]:
    """Usually one district; some areas have separate elementary and high school districts."""
    key = f"{round(lat, 4)},{round(lng, 4)}"
    cached = district_cache.get(key)
    if cached is not None:
        return cached
    if MOCK_SCHOOLS:
        result = [{"name": "Miami-Dade County Public Schools", "nces_id": "1200390", "grades": "PK-12"}]
    else:
        try:
            r = await http.get(f"{NCES_DISTRICT_URL}/query", params={
                "geometry": f"{lng},{lat}", "geometryType": "esriGeometryPoint", "inSR": 4326,
                "spatialRel": "esriSpatialRelIntersects", "outFields": "NAME,GEOID,LOGRADE,HIGRADE",
                "returnGeometry": "false", "f": "json",
            })
            r.raise_for_status()
            data = r.json()
            if "error" in data:  # ArcGIS reports errors with HTTP 200
                raise RuntimeError(data["error"])
            attrs = [f["attributes"] for f in data.get("features") or []]
            result = [{"name": a["NAME"], "nces_id": a["GEOID"], "grades": f"{a['LOGRADE']}-{a['HIGRADE']}"}
                      for a in attrs]
        except Exception as exc:  # district is a nice-to-have; never fail the search for it
            log.warning("NCES district lookup failed: %s", exc)
            return []
    district_cache.set(key, result)
    return result


# --------------------------------------------------------------------------------------
# Search (shared by both flows)
# --------------------------------------------------------------------------------------


async def run_search(geo: dict) -> dict:
    if geo["kind"] == "other":
        raise ApiError(422, "too_broad", "Please enter a street address, city or zip code.")
    if geo["kind"] in ("zip", "city") and not geo.get("state"):
        raise ApiError(422, "invalid_input", "Please include the state, for example \"Miami, FL\".")

    lists = await asyncio.gather(*(sd_schools_for_level(geo, lvl) for lvl in LEVELS))
    groups = group_schools(dict(zip(LEVELS, lists)), geo["kind"])

    districts: list[dict] = []
    if geo["kind"] == "address":
        districts = await districts_for_point(geo["lat"], geo["lng"])

    all_schools = [s for g in groups.values() for s in g]
    markers = [{"id": s["id"], "name": s["name"], "lat": s["lat"], "lng": s["lng"],
                "type": ("private" if s["is_private"] else "charter" if s["is_charter"]
                         else (s["level"] or "").lower())}
               for s in all_schools if s["lat"] is not None and s["lng"] is not None]

    return {
        "search": {
            "type": geo["kind"],
            "formatted_address": geo["formatted_address"],
            "center": {"lat": geo["lat"], "lng": geo["lng"]},
            "radius_miles": RADIUS_MILES if geo["kind"] == "address" else None,
            "did_you_mean": geo["formatted_address"] if geo.get("partial_match") else None,
        },
        "school_districts": districts,
        "no_results": not all_schools,
        "message": ("We couldn't find school information for this location. Try a nearby address or zip code."
                    if not all_schools else None),
        "disclaimer": ZONING_DISCLAIMER if geo["kind"] == "address" else None,
        "counts": {k: len(v) for k, v in groups.items()},
        "schools": groups,
        "map_markers": markers,
        "attribution": "School data: SchoolDigger.com. District boundaries: NCES EDGE.",
        "mock_data": MOCK_SCHOOLS,
        "mock_location": MOCK_LOCATION,
    }


# --------------------------------------------------------------------------------------
# Notifications: CRM webhook, visitor email, Realtor email + SMS.
# Each step is optional and logs instead of failing when not configured.
# --------------------------------------------------------------------------------------


def send_email(to: str, subject: str, body: str) -> None:
    host = env("SMTP_HOST")
    if not host:
        log.info("[email skipped: SMTP not configured] to=%s subject=%s", to, subject)
        return
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = env("SMTP_FROM", env("SMTP_USER")), to, subject
    msg.set_content(body)
    with smtplib.SMTP(host, int(env("SMTP_PORT", "587"))) as s:
        s.starttls()
        if env("SMTP_USER"):
            s.login(env("SMTP_USER"), env("SMTP_PASSWORD"))
        s.send_message(msg)


async def send_sms(to: str, body: str) -> None:
    sid, tok, from_ = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN"), env("TWILIO_FROM_NUMBER")
    if not (sid and tok and from_ and to):
        log.info("[sms skipped: Twilio not configured] to=%s", to)
        return
    async with httpx.AsyncClient(timeout=15) as c:
        r = await c.post(f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json",
                         auth=(sid, tok), data={"From": from_, "To": to, "Body": body})
        r.raise_for_status()


async def notify_new_lead(lead_id: int, lead: dict, context: str) -> None:
    """Runs after the response is sent. Contains contact details only, no school data."""
    payload = {"lead_id": lead_id, "source": "school_information_page", "context": context,
               "created_at": now_iso(), **lead}
    try:
        if env("CRM_WEBHOOK_URL"):
            async with httpx.AsyncClient(timeout=15) as c:
                (await c.post(env("CRM_WEBHOOK_URL"), json=payload)).raise_for_status()
        else:
            log.info("[crm skipped: CRM_WEBHOOK_URL not set] lead_id=%s", lead_id)
    except Exception as exc:
        log.error("CRM webhook failed for lead %s: %s", lead_id, exc)

    first = lead["full_name"].split()[0]
    try:
        await asyncio.to_thread(
            send_email, lead["email"], "Your school search",
            f"Hi {first},\n\nThanks for using our School Information tool for {lead.get('address') or 'your area'}.\n"
            "A local Realtor will be in touch if you have questions about schools or homes in the area.\n\n"
            "Note: schools shown are near your address. Please confirm school assignment with the school district.\n",
        )
    except Exception as exc:
        log.error("Visitor email failed for lead %s: %s", lead_id, exc)

    summary = (f"New school-search lead: {lead['full_name']}, {lead['phone']}, {lead['email']}. "
               f"Address: {lead.get('address') or '-'}. {context}")
    try:
        if env("REALTOR_EMAIL"):
            await asyncio.to_thread(send_email, env("REALTOR_EMAIL"), "New lead: School Information page", summary)
    except Exception as exc:
        log.error("Realtor email failed for lead %s: %s", lead_id, exc)
    try:
        await send_sms(env("REALTOR_PHONE"), summary[:320])
    except Exception as exc:
        log.error("Realtor SMS failed for lead %s: %s", lead_id, exc)


# --------------------------------------------------------------------------------------
# App
# --------------------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(_: FastAPI):
    global http
    init_db()
    http = httpx.AsyncClient(timeout=20)
    log.info("Started. Mock schools: %s. Mock location: %s", MOCK_SCHOOLS, MOCK_LOCATION)
    yield
    await http.aclose()


app = FastAPI(title="School Information API (Option B MVP)", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in env("CORS_ORIGINS", "*").split(",") if o.strip()],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.exception_handler(ApiError)
async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status,
                        content={"error": exc.code, "message": exc.message, **exc.extra})


@app.exception_handler(httpx.HTTPError)
async def _upstream_error(_: Request, exc: httpx.HTTPError) -> JSONResponse:
    # Do not log str(exc): it can contain the full URL, including API keys.
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else "no response"
    log.error("Upstream error: %s (%s)", type(exc).__name__, status)
    return JSONResponse(status_code=502, content={"error": "provider_error",
                                                  "message": "School data is temporarily unavailable."})


def client_info(request: Request) -> tuple[str | None, str | None]:
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or (
        request.client.host if request.client else None)
    return ip, request.headers.get("user-agent")


@app.get("/", include_in_schema=False)
async def page() -> FileResponse:
    return FileResponse(Path(__file__).with_name("index.html"))


@app.get("/api/health")
async def health() -> dict:
    return {
        "status": "ok",
        "mock_schools": MOCK_SCHOOLS,
        "mock_location": MOCK_LOCATION,
        "integrations": {
            "google_geocoding": bool(GOOGLE_KEY),
            "schooldigger": bool(SD_APP_ID and SD_APP_KEY),
            "crm_webhook": bool(env("CRM_WEBHOOK_URL")),
            "smtp": bool(env("SMTP_HOST")),
            "twilio": bool(env("TWILIO_ACCOUNT_SID")),
        },
    }


@app.post("/api/find-schools")
async def find_schools(body: FindSchoolsIn, request: Request, bg: BackgroundTasks) -> dict:
    """Main flow: lead form (name, email, phone, residential address) + 'Find Schools'."""
    geo = await geocode(body.address)
    if geo["kind"] != "address":
        raise ApiError(422, "address_required", "Please enter your full street address.")
    results = await run_search(geo)
    ip, ua = client_info(request)
    saved = save_lead(body, geo, "find_schools", body.address, ip, ua)
    bg.add_task(notify_new_lead, saved["id"], body.model_dump(exclude={"consent_contact"}),
                f"Searched schools near {geo['formatted_address']}.")
    return {"lead_token": saved["token"], "lead_token_expires": saved["expires"], **results}


@app.get("/api/autocomplete")
async def address_suggestions(q: str = Query(..., min_length=3, max_length=200)) -> dict:
    """Address suggestions while the visitor types. Keeps the Google key on the server."""
    return {"suggestions": await autocomplete(" ".join(q.split()))}


@app.get("/api/search")
async def search(q: str = Query(..., min_length=3, max_length=200,
                                description="City (e.g. 'Miami, FL') or 5-digit zip code")) -> dict:
    """Public browse by city or zip. Lists only; details need a lead token."""
    geo = await geocode(q)
    if geo["kind"] == "address":
        raise ApiError(422, "use_find_schools",
                       "To search by street address, please fill in the form.", {"redirect": "find_schools"})
    return await run_search(geo)


@app.post("/api/leads")
async def create_lead(body: SchoolClickLeadIn, request: Request, bg: BackgroundTasks) -> dict:
    """City/zip flow: visitor clicks a school, fills the lead form, gets a token."""
    geo = None
    if body.address:
        try:
            geo = await geocode(body.address)
        except ApiError:
            geo = None  # address is optional here; keep the lead even if it doesn't geocode
    ip, ua = client_info(request)
    saved = save_lead(body, geo, "school_click", body.search_query, ip, ua)
    ctx = f"Clicked a school while browsing '{body.search_query or '-'}'."
    bg.add_task(notify_new_lead, saved["id"],
                body.model_dump(exclude={"consent_contact", "school_id", "search_query"}), ctx)
    return {"lead_token": saved["token"], "lead_token_expires": saved["expires"]}


@app.get("/api/schools/{school_id}")
async def school_details(school_id: str, x_lead_token: str | None = Header(None)) -> dict:
    """Full details for the lightbox. Requires the token from /api/find-schools or /api/leads."""
    if not re.fullmatch(r"[0-9A-Za-z]{6,20}", school_id):
        raise ApiError(422, "invalid_input", "Invalid school ID.")
    lead = lead_from_token(x_lead_token)
    raw = mock_school_detail(school_id) if MOCK_SCHOOLS else await sd_get(f"/schools/{school_id}", {})
    card = normalize_school(raw)
    record_view(lead["id"], school_id, card["name"])  # ID + name only, no SchoolDigger data stored
    yearly = sorted(raw.get("schoolYearlyDetails") or [], key=lambda y: y.get("year") or 0, reverse=True)
    return {
        **card,
        "website": raw.get("url"),
        "schooldigger_url": raw.get("urlSchoolDigger"),
        "locale": raw.get("locale"),
        "rank_history": raw.get("rankHistory") or [],
        "yearly_details": yearly[:5],          # enrollment, pupil/teacher ratio, demographics
        "test_scores": raw.get("testScores") or [],
        "finance": raw.get("finance") or [],
        "disclaimer": ZONING_DISCLAIMER,
        "attribution": "School data: SchoolDigger.com",
        "mock_data": MOCK_SCHOOLS,
    }


# --------------------------------------------------------------------------------------
# Mock data (used when API keys are missing). A few real Miami-area school names
# with approximate coordinates; values are samples, not real statistics.
# --------------------------------------------------------------------------------------

_MOCK_SCHOOLS = [
    ("120039000101", "Coral Way K-8 Center", "Elementary", "PK", "8", False, False, 25.7505, -80.2581),
    ("120039000102", "Sunset Elementary School", "Elementary", "PK", "5", False, False, 25.7151, -80.2908),
    ("120039000103", "Ponce de Leon Middle School", "Middle", "6", "8", False, False, 25.7225, -80.2717),
    ("120039000104", "Coral Gables Senior High School", "High", "9", "12", False, False, 25.7380, -80.2742),
    ("120039000105", "Miami Arts Charter School", "High", "6", "12", True, False, 25.7934, -80.1918),
    ("120039000106", "Mater Academy Charter Middle/High", "Middle", "6", "12", True, False, 25.8689, -80.3215),
    ("PS0000000107", "Carrollton School of the Sacred Heart", "Private", "PK", "12", False, True, 25.7299, -80.2370),
    ("PS0000000108", "Ransom Everglades School", "Private", "6", "12", False, True, 25.7261, -80.2402),
]


def _mock_record(row: tuple, center: tuple[float, float] | None) -> dict:
    sid, name, level, lo, hi, charter, private, lat, lng = row
    dist = None
    if center:
        dist = (((lat - center[0]) * 69) ** 2 + ((lng - center[1]) * 62) ** 2) ** 0.5
    return {
        "schoolid": sid, "schoolName": name, "schoolLevel": level, "lowGrade": lo, "highGrade": hi,
        "isCharterSchool": charter, "isPrivate": private, "phone": "(305) 555-0100",
        "url": "https://example.org", "urlSchoolDigger": "https://www.schooldigger.com",
        "address": {"street": "123 Sample St", "city": "Miami", "state": "FL", "zip": "33133",
                    "latLong": {"latitude": lat, "longitude": lng}},
        "distance": dist,
        "district": {"districtName": None if private else "Miami-Dade County Public Schools"},
        "rankHistory": [] if private else [{"year": 2025, "rank": 210, "rankOf": 2100, "rankStars": 4}],
        "schoolYearlyDetails": [{"year": 2025, "numberOfStudents": 850, "pupilTeacherRatio": 16.5}],
        "testScores": [] if private else [{"year": 2025, "subject": "Math", "grade": "All",
                                           "schoolTestScore": 61.0, "stateTestScore": 55.0}],
    }


def mock_geocode(q: str) -> dict:
    ql = q.lower()
    if "zzz" in ql or "asdf" in ql:  # lets you test the "check spelling" state
        raise ApiError(422, "invalid_input",
                       "We couldn't find that location. Please check the spelling and try again.")
    zip_m = re.search(r"\b(\d{5})\b", q)
    if re.fullmatch(r"\d{5}", q.strip()):
        kind = "zip"
    elif re.search(r"^\d+\s+\w+", q.strip()):
        kind = "address"
    else:
        kind = "city"
    return {"kind": kind, "formatted_address": q.title() if kind != "zip" else f"Miami, FL {q}, USA",
            "lat": 25.7617, "lng": -80.1918, "state": "FL", "city": "Miami",
            "zip": zip_m.group(1) if zip_m else None, "partial_match": False,
            "_empty": "99999" in q}  # zip 99999 -> test the "no results" state


def mock_school_list(geo: dict, level: str) -> list[dict]:
    if geo.get("_empty"):
        return []
    center = (geo["lat"], geo["lng"]) if geo["kind"] == "address" else None
    return [_mock_record(r, center) for r in _MOCK_SCHOOLS if r[2] == level]


def mock_school_detail(school_id: str) -> dict:
    for r in _MOCK_SCHOOLS:
        if r[0] == school_id:
            return _mock_record(r, None)
    raise ApiError(404, "not_found", "School not found.")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("index:app", host="0.0.0.0", port=8000, reload=False)