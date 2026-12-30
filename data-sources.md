# School Information page: handoff

**Project:** new "School Information" page under the Resources tab of a Miami-based real estate website
**Coverage required:** whole USA
**Prepared:** 28 December 2026 (research done 18–24 December 2026)
**Status:** client chose **Option B** (SchoolDigger Pro + free NCES data); backend MVP built and tested with mock data only

> Prices and terms below were read on the providers' own sites in December 2026. Recheck them before signing anything. Nothing here is legal advice; the client's attorney should review the final provider terms and the site's privacy policy.

---

## 1. What the page needs

| Requirement | Detail |
|---|---|
| Search input | Address, city or zip code. Address autocomplete through the Google API already used for home values. Must work for **any** address, not only listed homes. |
| Lead capture | Visitor enters full name, email, phone and residential address, in a form that appears when a school is clicked. Search results (address, city or zip) are shown without the form. |
| Results | Elementary, middle and high schools; charter schools; private schools; map of all schools beside the list. |
| School details | Shown in a **centered lightbox** (not a right-side panel). Remove the second lead form inside the details view. |
| Empty / error states | "No information" message; "check your spelling" message for typos. |
| CRM follow-up | Lead goes to CRM; visitor gets an email; Realtor gets an email and a text message. |
| Demo tools | "Try a sample" / reset demo controls in the mockup are internal only, not for the live page. |
| Zoned schools | Originally wanted (schools assigned to the address). **Dropped for launch** under Option B (see Decisions). |

---

## 2. Data sources at a glance

| Source | Data | Access | Cost | Zoned schools | Fits mandatory lead form | Can store data |
|---|---|---|---|---|---|---|
| SchoolDigger API | Public + private schools, rankings, test scores, district | API | $0 test key; $19.90 / $89 / $189 per month | No (district only) | Yes | 24-hour cache only |
| GreatSchools NearbySchools API | Directory + 3-level quality band | API | $52.50 / $97.50 per month | No | **No** | No |
| GreatSchools Enterprise Data License | 1–10 ratings, reviews, attendance zones | API or bulk | Quote | Yes | Only with written approval | Per contract |
| ATTOM API | Schools, ratings, attendance zones, property data | API | From $500/month | Yes | Likely; confirm in contract | 24-hour cache only |
| NCES public school locations | All US public + charter schools, lat/long | Download, REST | Free | No | Yes | Yes |
| NCES private school locations | US private schools, lat/long | Download, REST | Free | No | Yes | Yes |
| NCES school district boundaries | District for any point | Download, REST | Free | District only | Yes | Yes |
| NCES SABS (attendance boundaries) | Attendance zones, 2013-14 and 2015-16 | Download | Free | Outdated, research-only | n/a | n/a |
| Urban Institute Education Data Portal | NCES/CRDC data via API | API | Free (ODC-By) | No | Yes | Yes, with citation |
| Miami-Dade County GIS | Elementary/K-8 zones, charter, private (Miami-Dade only) | ArcGIS REST | Free | Yes, Miami-Dade only | Yes | Yes |
| Miami-Dade Open Data Hub | Middle and high school zones (Miami-Dade only) | Feature service, download | Free | Yes, Miami-Dade only | Yes | Yes |
| Florida Dept. of Education school grades | A–F grades, Florida public + charter | Excel download | Free | No | Yes | Yes |
| Other state education departments | Each state's own grades / test files | Downloads, mixed formats | Free | No | Yes | Yes |
| Google Geocoding API | Address → lat/long, type (address/city/zip) | API | Existing client key | n/a | n/a | Per Google terms |
| gradeschools.net | School info site named by client | Scrape only | n/a | n/a | n/a | **Not recommended** |
| LightBox Schools API | Schools, district boundaries, attendance zones | API | Unknown | Claimed | Not reviewed | Not reviewed |

---

## 3. Source details

### 3.1 SchoolDigger API (chosen)

- **URLs:** plans https://developer.schooldigger.com/ · reference https://api.schooldigger.com/llms.txt · spec https://api.schooldigger.com/swagger/docs/v3.1 (also v2.3) · terms https://developer.schooldigger.com/termsofservice · widgets https://widgets.schooldigger.com/pricing
- **Data:** 120,000+ public and private schools, 18,500+ districts, all 50 states. School records include address with lat/long, phone, website, grades, level, charter/magnet/private flags, district, rank history, yearly enrollment and pupil-teacher ratio, demographics, test scores, finance, graduation/absenteeism.
- **Access:** REST JSON API with `appID` + `appKey`.

| Plan | Price/month | Included calls | Overage (2K–10K / 10K–50K / 50K+) | Adds |
|---|---|---|---|---|
| DEV/TEST | Free, no card | — | — | Enterprise-level data, development only |
| Basic | $19.90 | 2,000 | $0.0040 / $0.0032 / $0.0028 | Directory, city/zip search, 1 yr metrics, test scores |
| **Pro (chosen)** | **$89** | 2,000 | $0.0080 / $0.0064 / $0.0056 | Lat/long radius search (`nearAddress`, `nearLatitude/Longitude`, `distanceMiles`), `isCharter` and similar filters, 8 yrs metrics |
| Enterprise | $189 | 2,000 | $0.0100 / $0.0080 / $0.0070 | District lookup by address (`boundaryAddress` on `/districts`), 20 yrs metrics, finance detail |

- 7-day trial on paid plans (card required). Widgets are a separate product ($0 / $29 / $99 / $199 per month).
- **Zoned schools: not available.** The `/schools` endpoint has radius and box search only; attendance boundaries exist only for districts. (Earlier in the research I wrongly said Enterprise gives assigned schools; corrected after reading the spec.)
- **Terms that matter:**
  - May cache API data for up to 24 hours, only to populate the application (§7.6).
  - May not use the data to associate data with any individual person (§3.3(ii)). Keep SchoolDigger data out of lead/CRM records.
  - Application must add significant value to SchoolDigger's data (§7.2).
  - No sub-licensing, re-packaging or service-bureau use (§7.1); no competing business (§3.3(iii)).
  - Keep copyright notices (§3.2); no required logo or backlink.
  - Silent on gating, registration or lead capture, so the mandatory form is not prohibited.
  - Destroy copies within 20 days of termination (§11.4).

### 3.2 GreatSchools NearbySchools API (rejected)

- **URLs:** https://solutions.greatschools.org/k12-data-solutions/nearbyschools-api · FAQ https://intercom.help/greatschools/en-us/articles/18234008-nearbyschools-api-faqs · API terms https://www.greatschools.org/gk/api-terms-of-service/ · site terms https://www.greatschools.org/gk/terms/ · developer page https://www.greatschools.org/gk/api/
- **Data:** School Essentials ($52.50/mo): name, address, NCES and state IDs, type, grades, website, GreatSchools profile link. School Quality ($97.50/mo): adds a band (below average / average / above average vs state).
- **Access:** API. 15,000 calls included on both plans; overage $0.003 (Essentials) or $0.006 (Quality) per call up to 300,000/month; 14-day free trial; 10 requests/second (bursts to 20); one key per application.
- **Not included:** 1–10 Summary Ratings, Themed Ratings, reviews, assigned schools, boundaries.
- **Terms that block the use case:**
  - §3.1.7: data must be shown to consumers free of charge and without sign-in. A mandatory lead form goes against this.
  - §3.2.11: no direct marketing or telemarketing use. Puts email/SMS follow-up at risk.
  - §3.2.2 / §3.2.12: no caching, storing or keeping copies.
  - §3.2.17: may not display alongside similar school-quality content (for example state grades).
  - §3.1.6 / §5.1: GreatSchools branding, links and rating-band icons required.
  - §8.2: GreatSchools may terminate at any time.

### 3.3 GreatSchools Enterprise Data License (not pursued)

- **URL:** https://solutions.greatschools.org/k12-data-solutions/enterprise-data-license
- **Data:** 1–10 ratings, school assignment and district boundaries (attendance zones), demographics, reviews, college readiness.
- **Access / cost:** custom, via sales (sales@greatschools.org). The lead-gated flow would need written approval.

### 3.4 ATTOM API (deferred; the only reviewed option with nationwide zoned schools)

- **URLs:** pricing https://www.attomdata.com/solutions/delivery/property-data-api/pricing/ · docs https://api.developer.attomdata.com/docs · trial/legal terms https://api.developer.attomdata.com/legal · school zones https://www.attomdata.com/data/boundaries-data/school-attendance-zone-boundaries/ · plans FAQ https://support.attomdata.com/articles/9704145040-api-pricing-trial-extensions-and-paid-plans
- **Data:** `/propertyapi/v4/property/detailwithschools` returns schools and district assigned to a property; `/v4/school/search` (radius or attendance area) and `/v4/school/profile`. 67,274 school boundaries in 13,462 districts. Zoned lookup is by property address, not city/zip.
- **Cost:** Basic Property API from **$500/month** (official page; includes "Schools & School Districts"). Premium by quote. Estimated $500–$1,000+/month (~$6,000–$12,000+/year) for this page. Older blogs quote $95/month; ignore. 30-day free trial.
- **Terms:** the public terms cover the trial only: internal evaluation, no publishing, no commercial use. Also: 24-hour cache limit, no building databases, billed monthly, payments non-refundable, 90-day term, 5 days' notice to cancel, affidavit of destruction after termination. Silent on gating and lead capture. **Production terms are not public**; must be negotiated.

### 3.5 Free federal data (NCES and related)

| Dataset | URL | Notes |
|---|---|---|
| Public school locations 2024-25 | https://catalog.data.gov/dataset/public-school-locations-2024-25 | CSV, GeoJSON, Shapefile, KML, ArcGIS REST. Last updated May 2026. CCD has charter, magnet, Title I flags and grade span. |
| Private school locations 2023-24 | https://catalog.data.gov/dataset/private-school-locations-current | Private School Survey, updated every 2 years; runs about two years behind. |
| School district boundaries 2024-25 | NCES EDGE (`EDGE_SCHOOLDISTRICT_TL25_SY2425` MapServer) | Used in the MVP for "school district for this address". Layer URL and field names still to verify. |
| School Attendance Boundary Survey (SABS) | https://nces.ed.gov/programs/edge/SABS | 2013-14 and 2015-16 only, research-only, no updates planned. **Not usable for zoned schools.** |
| Urban Institute Education Data Portal | https://educationdata.urban.org/documentation/ | Free API over CCD, CRDC and more. ODC-By v1.0 license; cite portal and dataset. No ratings or attendance zones. |
| EDFacts assessment data | https://www.ed.gov/data/edfacts-initiative | School-level test proficiency, fragmented and lagging; not comparable across states. |

All NCES data is public domain: can be stored, combined and shown behind a lead form.

### 3.6 Miami-specific free data (useful if the site ever narrows to Miami-Dade)

| Source | URL | Data |
|---|---|---|
| Miami-Dade County GIS, MD_Educational | https://gisweb.miamidade.gov/arcgis/rest/services/CommunityServices/MD_Educational/MapServer | Layer 9: elementary and K-8 attendance zones; charter and private school locations. ArcGIS REST, up to 1,000 records per query. |
| Miami-Dade Open Data Hub | https://gis-mdc.opendata.arcgis.com · high school zones https://opendata.miamidade.gov/datasets/9004dbf5f7f645d493bfb6b875a43dc1 | Middle and high school attendance zones. |
| Florida DOE school grades | https://www.fldoe.org/accountability/accountability-reporting/school-grades/ | A–F grades for Florida public and charter schools; Excel each July; no API. |

### 3.7 Other

- **Google Geocoding API:** client already uses Google for home values. Used in the MVP to classify input (address/city/zip) and catch typos.
- **gradeschools.net:** named by the client. No public API or licensing offer found; scraping would likely breach its terms. Not recommended.
- **LightBox Schools API** (https://developer.lightboxre.com/apis/schools): surfaced in a search as offering public and private schools, district boundaries and attendance zones. **Not evaluated** for price or terms.

---

## 4. Decisions made

1. **Data source: Option B.** SchoolDigger Pro ($89/month + usage) plus free NCES data. Client decision after reviewing the assessment report.
2. **No zoned schools at launch.** Address searches show **"Schools near this address"** plus the school district, with the note: *"Schools shown are near this address and may not be the schools it is zoned for. Please confirm school assignment with the school district."*
3. **Mandatory lead form stays** (name, email, phone, residential address), shown before school details. Changed 2026-12-30: it no longer appears before address search results.
   - **ZIP searches (changed 2026-12-30, client request):** show schools within the search radius of the ZIP center, nearest first, including neighboring ZIPs; schools inside the ZIP are labelled. Large ZIPs get a wider radius (up to 25 miles). City searches still list only schools in that city.
4. **GreatSchools rejected:** no zoned schools in NearbySchools, and its terms conflict with the mandatory form and marketing follow-up.
5. **ATTOM deferred:** revisit if the client later requires zoned schools (from $500/month, contract needed).
6. **No scraping** of gradeschools.net or GreatSchools.
7. **Data handling rules:** SchoolDigger data cached ≤ 23 hours; no school data copied into the CRM (only school ID and name viewed); only the address or coordinates sent to providers, never name/email/phone.

---

## 5. Deliverables produced

| Deliverable | Where |
|---|---|
| Pricing and features comparison (PDF + doc) | https://claude.ai/artifact/22z48WDxPKQqyFpmJfcxFe — "School data sources pricing and features.pdf" |
| Client assessment report (PDF + doc) | https://claude.ai/artifact/Q9Z8aUfk32PMLxKbeN7iQP — "School Information page data source assessment.pdf" |
| Email draft to Mark asking for a decision | In chat (now superseded by the client's choice) |
| Backend MVP | `school_finder_backend.py` (FastAPI, single file) |

### Backend MVP summary

- **Run:** `pip install fastapi uvicorn httpx` then `uvicorn school_finder_backend:app --port 8000`; docs at `/docs`.
- **Endpoints:** `GET /api/search?q=` (address/city/zip → grouped schools, map markers, district, disclaimer; no details) · `POST /api/leads` (lead form → token) · `GET /api/schools/{id}` (details, needs `X-Lead-Token`) · `GET /api/health`.
- **Integrations:** Google Geocoding, SchoolDigger (4 calls per search: Elementary, Middle, High, Private), NCES district boundaries, SQLite leads DB, CRM webhook, SMTP email, Twilio SMS. Missing keys → mock Miami data; missing notification config → skipped and logged.
- **Tested:** all endpoints and error states in mock mode only.

---

## 6. Open questions and to-dos

**Data and API**
- [ ] Verify SchoolDigger response field names (`schoolList`, `isCharterSchool`, `isPrivate`, `address.latLong`, `rankHistory`, `schoolYearlyDetails`) against live responses with the free DEV/TEST key; adjust `normalize_school()` if needed.
- [ ] Choose SchoolDigger API version (v2.3 default in code vs v3.1).
- [ ] Check how much data SchoolDigger returns for private schools (not documented).
- [ ] Verify the NCES district layer URL and field names (`NAME`, `GEOID`) in `district_for_point()`.
- [ ] Estimate monthly searches: each address search uses ~4 SchoolDigger calls; Pro includes 2,000 calls/month before overage.
- [ ] Decide whether to show SchoolDigger rank stars as the rating (no national free rating exists).

**Legal and compliance**
- [ ] Email SchoolDigger (api@schooldigger.com) describing the lead-gated flow; get written confirmation, especially on §3.3(ii).
- [ ] Privacy policy: disclose that the address is shared with third-party data providers.
- [ ] Consent wording for email and SMS (TCPA); CRM must check `consent_sms` before the Realtor texts a visitor.
- [ ] Attorney review of SchoolDigger terms and privacy policy.

**Production hardening**
- [ ] Rate limiting and CAPTCHA on `/api/search` and `/api/leads`.
- [ ] Move from SQLite to the client's database; from in-memory cache to Redis for multiple workers.
- [ ] Connect real CRM webhook, SMTP and Twilio credentials.
- [ ] Frontend: centered lightbox for details, empty/typo states, map, remove internal demo controls.

**Later**
- [ ] If zoned schools become required: get an ATTOM quote and confirm in writing that its plan includes `detailwithschools` and school search/profile, public consumer display, and a mandatory lead form.
- [ ] Optionally evaluate LightBox Schools API as an ATTOM alternative for attendance zones.
