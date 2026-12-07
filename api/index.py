"""
Vercel Serverless Function - Job Search API v2
Single file with all logic embedded for Vercel compatibility.
Configured for Peru job market. Includes editable filters.
"""
import json
import hashlib
import os
import time
import smtplib
import secrets
from datetime import datetime
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs, quote

import requests
from bs4 import BeautifulSoup
try:
    import cloudscraper
except ImportError:
    cloudscraper = None

# ---- CONFIG ----
DEFAULT_KEYWORDS = "frontend remoto,react remoto,desarrollador junior,analista de datos,javascript remoto"

COMPUTRABAJO_BASE_URL = "https://www.computrabajo.com.pe"
BUMERAN_BASE_URL = "https://www.bumeran.com.pe"
INDEED_BASE_URL = "https://pe.indeed.com"
LINKEDIN_BASE_URL = "https://www.linkedin.com"
EMPLEOSPERU_BASE_URL = "https://mtpe-candidatos.empleosperu.gob.pe"

CATEGORIES = {
    "frontend": ["frontend", "front-end", "front end", "react", "vue", "angular", "html", "css", "ui", "ux", "maquetador", "web developer"],
    "backend": ["backend", "back-end", "back end", "node", "python", "java", "php", "django", "fastapi", "spring", ".net", "c#"],
    "fullstack": ["fullstack", "full-stack", "full stack"],
    "data": ["data", "datos", "analista", "analyst", "bi", "power bi", "tableau", "sql", "excel", "etl", "ciencia de datos", "data science", "machine learning"],
    "mobile": ["mobile", "android", "ios", "flutter", "react native", "kotlin", "swift"],
    "devops": ["devops", "cloud", "aws", "azure", "docker", "kubernetes", "infraestructura", "sre"],
    "qa": ["qa", "testing", "tester", "quality", "calidad", "automatizacion de pruebas", "selenium"],
    "soporte": ["soporte", "support", "help desk", "mesa de ayuda", "tecnico", "helpdesk"],
    "otro": [],
}

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")

SENDER_EMAIL = os.getenv("SENDER_EMAIL", "")
SENDER_APP_PASSWORD = os.getenv("SENDER_APP_PASSWORD", "")
RECIPIENT_EMAILS = os.getenv(
    "RECIPIENT_EMAILS",
    "anamariatapiahurtado3@gmail.com,u20211e348@gmail.com"
).split(",")

SCRAPINGBEE_API_KEY = os.getenv("SCRAPINGBEE_API_KEY", "")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
    "Accept-Language": "es-PE,es;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate, br",
    "Connection": "keep-alive",
}


def scrapingbee_get(url, timeout=30):
    if not SCRAPINGBEE_API_KEY:
        return None
    try:
        resp = requests.get(
            "https://app.scrapingbee.com/api/v1/",
            params={"api_key": SCRAPINGBEE_API_KEY, "url": url, "render_js": "false", "premium_proxy": "false"},
            timeout=timeout,
        )
        return resp
    except Exception:
        return None

PERU_CITIES = ["lima", "arequipa", "trujillo", "cusco", "piura", "chiclayo", "huancayo", "iquitos", "tacna", "callao", "peru", "remoto", "remote", "home"]
REMOTE_WORDS = ["remoto", "remote", "home office", "teletrabajo", "virtual", "trabajo desde casa", "work from home", "hibrido", "híbrido"]


# ---- DATABASE (Supabase REST API) ----
SUPABASE_URL = os.environ.get("SUPABASE_URL", "")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY", "")

def sb_headers():
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Content-Type": "application/json",
        "Prefer": "return=representation",
    }

def sb_get(table, params=""):
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{table}?{params}", headers=sb_headers(), timeout=10)
    return r.json() if r.status_code == 200 else []

def sb_post(table, data):
    h = sb_headers()
    h["Prefer"] = "return=representation,resolution=ignore-duplicates"
    r = requests.post(f"{SUPABASE_URL}/rest/v1/{table}", headers=h, json=data, timeout=10)
    return r.status_code in (200, 201), r

def sb_patch(table, params, data):
    r = requests.patch(f"{SUPABASE_URL}/rest/v1/{table}?{params}", headers=sb_headers(), json=data, timeout=10)
    return r.status_code == 200 or r.status_code == 204

def sb_delete(table, params):
    r = requests.delete(f"{SUPABASE_URL}/rest/v1/{table}?{params}", headers=sb_headers(), timeout=10)
    return r.status_code in (200, 204)

def sb_head(table, params=""):
    h = sb_headers()
    h["Prefer"] = "count=exact"
    r = requests.get(f"{SUPABASE_URL}/rest/v1/{table}?{params}&select=id&limit=0", headers=h, timeout=10)
    count_header = r.headers.get("content-range", "")
    if "/" in count_header:
        try:
            return int(count_header.split("/")[1])
        except (ValueError, IndexError):
            return 0
    return 0

def init_db():
    pass


def get_jobs(limit=50, remote_only=True):
    params = f"select=*&order=scraped_date.desc&limit={limit}"
    if remote_only:
        params += "&is_remote=eq.true"
    return sb_get("jobs", params)


def get_stats():
    total = sb_head("jobs")
    remote = sb_head("jobs", "is_remote=eq.true")
    by_source = {}
    for source in ["computrabajo", "bumeran", "indeed", "linkedin", "empleosperu"]:
        by_source[source] = sb_head("jobs", f"source=eq.{source}")
    return {"total_jobs": total, "remote_jobs": remote, "by_source": by_source}


def save_job(job_data):
    data = {
        "id": job_data["id"],
        "title": job_data["title"],
        "company": job_data["company"],
        "location": job_data.get("location", ""),
        "salary": job_data.get("salary", ""),
        "url": job_data["url"],
        "source": job_data["source"],
        "is_remote": bool(job_data.get("is_remote")),
        "scraped_date": datetime.now().isoformat(),
        "posted_date": job_data.get("posted_date", datetime.now().isoformat()),
    }
    ok, _ = sb_post("jobs", data)
    return 1 if ok else 0


def get_active_keywords():
    rows = sb_get("filters", "select=keyword&active=eq.true")
    if rows:
        return [r["keyword"] for r in rows]
    return [k.strip() for k in DEFAULT_KEYWORDS.split(",") if k.strip()]


def get_all_filters():
    rows = sb_get("filters", "select=*&order=id")
    remote_row = sb_get("settings", "select=value&key=eq.remote_only")
    remote_only = remote_row[0]["value"] == "true" if remote_row else True
    return {"filters": rows, "remote_only": remote_only}


def add_filter(keyword):
    ok, r = sb_post("filters", {
        "keyword": keyword.strip().lower(),
        "active": True,
        "created_date": datetime.now().isoformat()
    })
    return ok


def remove_filter(keyword):
    sb_delete("filters", f"keyword=eq.{quote(keyword.strip().lower())}")


def toggle_filter(keyword, active):
    sb_patch("filters", f"keyword=eq.{quote(keyword.strip().lower())}", {"active": active})


def set_remote_only(value):
    h = sb_headers()
    h["Prefer"] = "return=representation,resolution=merge-duplicates"
    requests.post(f"{SUPABASE_URL}/rest/v1/settings", headers=h,
                  json={"key": "remote_only", "value": "true" if value else "false"}, timeout=10)


def save_local_profile(profile_json):
    h = sb_headers()
    h["Prefer"] = "return=representation,resolution=merge-duplicates"
    requests.post(f"{SUPABASE_URL}/rest/v1/settings", headers=h,
                  json={"key": "local_profile", "value": profile_json}, timeout=10)


def get_local_profile():
    rows = sb_get("settings", "select=value&key=eq.local_profile")
    if rows and rows[0].get("value"):
        return rows[0]["value"]
    return None


def hash_password(password):
    return hashlib.sha256(password.encode()).hexdigest()


def register_user(name, email, password):
    token = secrets.token_hex(32)
    ok, r = sb_post("users", {
        "name": name.strip(),
        "email": email.strip().lower(),
        "password_hash": hash_password(password),
        "token": token,
        "created_date": datetime.now().isoformat(),
        "last_login": datetime.now().isoformat()
    })
    if not ok:
        return None
    data = r.json()
    if data:
        u = data[0]
        return {"id": u["id"], "name": u["name"], "email": u["email"], "token": u["token"]}
    return None


def login_user(email, password):
    rows = sb_get("users", f"select=id,name,email,password_hash,token&email=eq.{email.strip().lower()}")
    if not rows:
        return None
    row = rows[0]
    if row["password_hash"] != hash_password(password):
        return None
    token = secrets.token_hex(32)
    sb_patch("users", f"id=eq.{row['id']}", {"token": token, "last_login": datetime.now().isoformat()})
    return {"id": row["id"], "name": row["name"], "email": row["email"], "token": token}


def get_user_by_token(token):
    if not token:
        return None
    rows = sb_get("users", f"select=id,name,email,token,cv_profile&token=eq.{token}")
    if not rows:
        return None
    return rows[0]


def save_user_profile(token, cv_profile_json):
    sb_patch("users", f"token=eq.{token}", {"cv_profile": cv_profile_json})


def update_user_info(token, name, email):
    return sb_patch("users", f"token=eq.{token}", {"name": name.strip(), "email": email.strip().lower()})


def verify_google_token(id_token):
    try:
        resp = requests.get(
            f"https://oauth2.googleapis.com/tokeninfo?id_token={id_token}",
            timeout=10
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if GOOGLE_CLIENT_ID and data.get("aud") != GOOGLE_CLIENT_ID:
            return None
        return {
            "email": data.get("email", ""),
            "name": data.get("name", ""),
            "picture": data.get("picture", ""),
            "google_id": data.get("sub", ""),
        }
    except Exception:
        return None


def google_auth_user(google_info):
    email = google_info["email"].lower()
    rows = sb_get("users", f"select=id,name,email,token&email=eq.{email}")
    token = secrets.token_hex(32)
    if rows:
        row = rows[0]
        sb_patch("users", f"id=eq.{row['id']}", {"token": token, "last_login": datetime.now().isoformat()})
        return {"id": row["id"], "name": row["name"], "email": row["email"], "token": token}
    else:
        ok, r = sb_post("users", {
            "name": google_info["name"],
            "email": email,
            "password_hash": "google_oauth",
            "token": token,
            "created_date": datetime.now().isoformat(),
            "last_login": datetime.now().isoformat()
        })
        if ok:
            data = r.json()
            u = data[0]
            return {"id": u["id"], "name": u["name"], "email": u["email"], "token": u["token"]}
        return None


def classify_job(title):
    t = title.lower()
    for cat, words in CATEGORIES.items():
        if cat == "otro":
            continue
        if any(w in t for w in words):
            return cat
    return "otro"


def check_remote(text):
    return any(w in text.lower() for w in REMOTE_WORDS)


# ---- SCRAPERS ----
def scrape_computrabajo(keywords, pages=1):
    jobs = []
    session = requests.Session()
    session.headers.update(HEADERS)

    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue
        for page in range(1, pages + 1):
            urls = [
                f"{COMPUTRABAJO_BASE_URL}/trabajo-de-{kw.replace(' ', '-')}",
                f"{COMPUTRABAJO_BASE_URL}/bt_{kw.replace(' ', '-')}/p_{page}",
            ]
            for url in urls:
                try:
                    resp = session.get(url, timeout=6)
                    if resp.status_code != 200:
                        continue
                    soup = BeautifulSoup(resp.content, "html.parser")

                    for sel in [
                        ("article", {}),
                        ("div", {"class": "box_offer"}),
                        ("div", {"class": "aviso"}),
                        ("div", {"class": "iO"}),
                    ]:
                        elems = soup.find_all(sel[0], sel[1]) if sel[1] else soup.find_all(sel[0])
                        if not elems:
                            continue
                        for el in elems:
                            a = el.find("a")
                            if not a:
                                continue
                            title = a.get_text(strip=True)
                            href = a.get("href", "")
                            if not title or len(title) < 5:
                                continue
                            if not href.startswith("http"):
                                href = COMPUTRABAJO_BASE_URL + href

                            company_el = el.find("a", {"class": "fc_base"}) or el.find("span")
                            company = company_el.get_text(strip=True) if company_el else "Empresa"

                            location = ""
                            for loc_el in el.find_all("span"):
                                t = loc_el.get_text(strip=True)
                                if any(w in t.lower() for w in PERU_CITIES):
                                    location = t
                                    break

                            is_remote = check_remote(title + " " + location)

                            jobs.append({
                                "id": hashlib.md5(href.encode()).hexdigest(),
                                "title": title,
                                "company": company,
                                "location": location or "Peru",
                                "salary": "",
                                "url": href,
                                "source": "computrabajo",
                                "is_remote": is_remote,
                                "category": classify_job(title),
                            })
                        if jobs:
                            break
                except Exception:
                    continue
    return jobs


def scrape_bumeran(keywords, pages=1):
    jobs = []
    seen_ids = set()

    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue

        for page in range(1, pages + 1):
            url = f"{BUMERAN_BASE_URL}/empleos-busqueda-{kw.replace(' ', '-')}.html"
            if page > 1:
                url = f"{BUMERAN_BASE_URL}/empleos-buscar-{kw.replace(' ', '-')}-pagina-{page}.html"
            try:
                resp = scrapingbee_get(url)
                if not resp or resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.content, "html.parser")

                cards = soup.find_all("div", {"class": "aviso"})
                if not cards:
                    cards = soup.find_all("div", {"class": "listing__item"})
                if not cards:
                    for a in soup.find_all("a", href=True):
                        href = a.get("href", "")
                        if "/empleos/" not in href or href.endswith("empleos/"):
                            continue
                        title = a.get_text(strip=True)
                        if not title or len(title) < 5:
                            continue
                        if not href.startswith("http"):
                            href = BUMERAN_BASE_URL + href
                        if href in seen_ids:
                            continue
                        seen_ids.add(href)
                        jobs.append({
                            "id": hashlib.md5(href.encode()).hexdigest(),
                            "title": title,
                            "company": "Empresa",
                            "location": "Peru",
                            "salary": "",
                            "url": href,
                            "source": "bumeran",
                            "is_remote": check_remote(title),
                            "category": classify_job(title),
                        })
                    continue

                for card in cards:
                    a = card.find("a", href=True)
                    if not a:
                        continue
                    title = a.get_text(strip=True)
                    href = a.get("href", "")
                    if not title or len(title) < 5:
                        continue
                    if not href.startswith("http"):
                        href = BUMERAN_BASE_URL + href
                    if href in seen_ids:
                        continue
                    seen_ids.add(href)

                    company_el = card.find("div", {"class": "company"}) or card.find("h3")
                    company = company_el.get_text(strip=True) if company_el else "Empresa"
                    location_el = card.find("span", {"class": "location"}) or card.find("div", {"class": "ubicacion"})
                    location = location_el.get_text(strip=True) if location_el else "Peru"

                    jobs.append({
                        "id": hashlib.md5(href.encode()).hexdigest(),
                        "title": title,
                        "company": company,
                        "location": location,
                        "salary": "",
                        "url": href,
                        "source": "bumeran",
                        "is_remote": check_remote(title + " " + location),
                        "category": classify_job(title),
                    })
            except Exception:
                continue

    return jobs


def scrape_indeed(keywords, pages=1):
    jobs = []

    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue
        for page in range(0, pages):
            start = page * 10
            url = f"{INDEED_BASE_URL}/jobs?q={quote(kw)}&l=Peru&start={start}"
            try:
                resp = scrapingbee_get(url)
                if not resp or resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.content, "html.parser")

                cards = soup.find_all("div", {"class": "job_seen_beacon"})
                if not cards:
                    cards = soup.find_all("div", {"class": "cardOutline"})
                if not cards:
                    cards = soup.find_all("td", {"class": "resultContent"})
                if not cards:
                    cards = soup.find_all("div", {"class": "slider_item"})
                if not cards:
                    cards = soup.find_all("div", {"class": "tapItem"})
                if not cards:
                    for a_tag in soup.find_all("a", {"class": "jcs-JobTitle"}):
                        parent = a_tag.find_parent("div")
                        if parent:
                            cards.append(parent)

                for card in cards:
                    a = card.find("a", href=True)
                    if not a:
                        continue
                    title_el = card.find("h2") or card.find("span", {"title": True}) or a
                    title = title_el.get_text(strip=True) if title_el else a.get_text(strip=True)
                    href = a.get("href", "")

                    if not title or len(title) < 5:
                        continue
                    if not href.startswith("http"):
                        href = INDEED_BASE_URL + href

                    company_el = card.find("span", {"data-testid": "company-name"}) or card.find("span", {"class": "companyName"}) or card.find("span", {"class": "css-1h7lukg"})
                    company = company_el.get_text(strip=True) if company_el else "Empresa"

                    location_el = card.find("div", {"data-testid": "text-location"}) or card.find("div", {"class": "companyLocation"}) or card.find("div", {"class": "css-1restlb"})
                    location = location_el.get_text(strip=True) if location_el else "Peru"

                    salary_el = card.find("div", {"class": "salary-snippet-container"}) or card.find("div", {"data-testid": "attribute_snippet_testid"})
                    salary = salary_el.get_text(strip=True) if salary_el else ""

                    is_remote = check_remote(title + " " + location)

                    jobs.append({
                        "id": hashlib.md5(href.encode()).hexdigest(),
                        "title": title,
                        "company": company,
                        "location": location,
                        "salary": salary,
                        "url": href,
                        "source": "indeed",
                        "is_remote": is_remote,
                        "category": classify_job(title),
                    })
            except Exception:
                continue
    return jobs


def scrape_linkedin(keywords, pages=1):
    jobs = []
    session = requests.Session()
    session.headers.update(HEADERS)

    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue
        for page in range(0, pages):
            start = page * 25
            url = f"{LINKEDIN_BASE_URL}/jobs/search?keywords={quote(kw)}&location=Peru&f_WT=2&start={start}"
            try:
                resp = session.get(url, timeout=6)
                if resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.content, "html.parser")

                cards = soup.find_all("div", {"class": "base-card"})
                if not cards:
                    cards = soup.find_all("li", {"class": "result-card"})
                if not cards:
                    cards = soup.find_all("div", {"class": "job-search-card"})

                for card in cards:
                    a = card.find("a")
                    if not a:
                        continue
                    title_el = card.find("h3") or card.find("span", {"class": "sr-only"})
                    title = title_el.get_text(strip=True) if title_el else a.get_text(strip=True)
                    href = a.get("href", "")

                    if not title or len(title) < 5:
                        continue
                    if "?" in href:
                        href = href.split("?")[0]

                    company_el = card.find("h4") or card.find("a", {"class": "hidden-nested-link"})
                    company = company_el.get_text(strip=True) if company_el else "Empresa"

                    location_el = card.find("span", {"class": "job-search-card__location"})
                    location = location_el.get_text(strip=True) if location_el else "Peru"

                    is_remote = check_remote(title + " " + location)

                    jobs.append({
                        "id": hashlib.md5(href.encode()).hexdigest(),
                        "title": title,
                        "company": company,
                        "location": location,
                        "salary": "",
                        "url": href,
                        "source": "linkedin",
                        "is_remote": is_remote,
                        "category": classify_job(title),
                    })
            except Exception:
                continue
    return jobs


def scrape_empleosperu(keywords, pages=1):
    jobs = []
    seen_ids = set()
    work_mode_map = {"1": "Presencial", "2": "Presencial", "3": "Remoto", "4": "Híbrido"}

    for keyword in keywords:
        kw = keyword.strip()
        if not kw:
            continue
        limit = 30
        for page in range(0, pages):
            offset = page * limit
            api_url = f"{EMPLEOSPERU_BASE_URL}/api/jobs?limit={limit}&offset={offset}"
            try:
                resp = scrapingbee_get(api_url)
                if not resp or resp.status_code != 200:
                    continue
                data = resp.json()
                for item in data.get("data", []):
                    job_id = item.get("id", "")
                    if not job_id or job_id in seen_ids:
                        continue
                    seen_ids.add(job_id)

                    title = item.get("positionTitle", "")
                    if not title or len(title) < 3:
                        continue

                    title_lower = title.lower()
                    kw_lower = kw.lower()
                    kw_words = kw_lower.split()
                    if not any(w in title_lower for w in kw_words):
                        continue

                    company = item.get("companyName", "Estado Peruano") or "Estado Peruano"
                    loc_data = item.get("location") or {}
                    dept_id = loc_data.get("DEPARTMENT", "")
                    location = f"Peru - Dept. {dept_id}" if dept_id else "Peru"

                    ext = item.get("extended") or {}
                    wm = ext.get("workMode", "")
                    work_mode = work_mode_map.get(wm, "")
                    is_remote = work_mode in ["Remoto", "Híbrido"] or check_remote(title)

                    salary = ""
                    pkgs = item.get("offeredRemunerationPackages") or []
                    if pkgs:
                        pkg = pkgs[0]
                        mn = pkg.get("minimumAmount", "")
                        mx = pkg.get("maximumAmount", "")
                        if mn and mx:
                            salary = f"S/{mn} - S/{mx}"

                    job_url = f"{EMPLEOSPERU_BASE_URL}/search-jobs/description?jobId={job_id}"

                    jobs.append({
                        "id": hashlib.md5(job_url.encode()).hexdigest(),
                        "title": title,
                        "company": company,
                        "location": location,
                        "salary": salary,
                        "url": job_url,
                        "source": "empleosperu",
                        "is_remote": is_remote,
                        "category": classify_job(title),
                    })
            except Exception:
                continue
    return jobs




# ---- EMAIL ----
def send_email(jobs):
    if not SENDER_EMAIL or not SENDER_APP_PASSWORD or not jobs:
        return False

    subject = f"💼 {len(jobs)} nueva(s) oferta(s) de trabajo - {datetime.now().strftime('%d/%m/%Y %H:%M')}"

    source_colors = {
        "computrabajo": "#1976d2",
        "bumeran": "#7b1fa2",
        "indeed": "#2557a7",
        "linkedin": "#0a66c2",
        "empleosperu": "#d32f2f",
    }

    cards = ""
    for j in jobs:
        remote_badge = '<span style="color:#4caf50;font-weight:bold;">✅ Remoto</span>' if j.get("is_remote") else f'📍 {j.get("location", "")}'
        color = source_colors.get(j.get("source", ""), "#667eea")
        salary_line = f'<p style="color:#555;margin:2px 0;">💰 {j["salary"]}</p>' if j.get("salary") else ""
        cards += f"""
        <div style="border:1px solid #e0e0e0;border-radius:8px;padding:16px;margin-bottom:12px;background:white;">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                <h3 style="margin:0;color:#333;font-size:15px;">{j['title']}</h3>
                <span style="background:{color};color:white;padding:2px 10px;border-radius:12px;font-size:11px;">{j.get('source','').upper()}</span>
            </div>
            <p style="color:#666;margin:2px 0;">🏢 {j['company']}</p>
            <p style="color:#777;margin:2px 0;">{remote_badge}</p>
            {salary_line}
            <a href="{j['url']}" style="display:inline-block;margin-top:8px;padding:8px 16px;background:#667eea;color:white;text-decoration:none;border-radius:5px;font-size:13px;">Ver oferta →</a>
        </div>"""

    html = f"""
    <html><body style="font-family:sans-serif;background:#f5f5f5;padding:20px;">
    <div style="max-width:600px;margin:0 auto;">
        <div style="background:linear-gradient(135deg,#667eea,#764ba2);padding:20px;border-radius:10px 10px 0 0;text-align:center;">
            <h1 style="color:white;margin:0;font-size:20px;">💼 Nuevas ofertas de trabajo</h1>
            <p style="color:rgba(255,255,255,0.9);margin:6px 0 0;">{len(jobs)} oferta(s) encontrada(s) en Peru</p>
        </div>
        <div style="background:white;padding:20px;border-radius:0 0 10px 10px;">
            {cards}
            <p style="color:#999;font-size:11px;text-align:center;margin-top:20px;">
                Enviado por Job Search Automation - {datetime.now().strftime('%d/%m/%Y %H:%M')}
            </p>
        </div>
    </div>
    </body></html>"""

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"] = SENDER_EMAIL
        msg.attach(MIMEText(html, "html", "utf-8"))

        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(SENDER_EMAIL, SENDER_APP_PASSWORD)
            for r in RECIPIENT_EMAILS:
                r = r.strip()
                if r:
                    msg["To"] = r
                    server.sendmail(SENDER_EMAIL, r, msg.as_string())
                    del msg["To"]
        return True
    except Exception as e:
        print(f"Email error: {e}")
        return False


# ---- HANDLER ----
class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")
        params = parse_qs(parsed.query)

        if path == "/api/jobs":
            limit = int(params.get("limit", ["50"])[0])
            remote = params.get("remote_only", ["true"])[0].lower() == "true"
            jobs = get_jobs(limit=limit, remote_only=remote)
            self._json_response(200, {"success": True, "count": len(jobs), "jobs": jobs})

        elif path == "/api/stats":
            stats = get_stats()
            self._json_response(200, {"success": True, **stats})

        elif path == "/api/filters":
            data = get_all_filters()
            self._json_response(200, {"success": True, **data})

        elif path == "/api/scrape_status":
            self._json_response(200, {"is_scraping": False, "progress": 100})

        elif path == "/api/debug-scrape":
            results = {"scrapingbee_configured": bool(SCRAPINGBEE_API_KEY)}
            # Test Bumeran via ScrapingBee
            try:
                url = f"{BUMERAN_BASE_URL}/empleos-busqueda-analista.html"
                resp = scrapingbee_get(url)
                if resp:
                    has_links = "/empleos/" in resp.text
                    results["bumeran"] = {"status": resp.status_code, "has_job_links": has_links, "body_len": len(resp.text)}
                else:
                    results["bumeran"] = {"error": "No ScrapingBee key or request failed"}
            except Exception as e:
                results["bumeran"] = {"error": str(e)}
            # Test Indeed via ScrapingBee
            try:
                resp2 = scrapingbee_get(f"{INDEED_BASE_URL}/jobs?q=analista&l=Peru&start=0")
                if resp2:
                    has_cards = "job_seen_beacon" in resp2.text or "cardOutline" in resp2.text or "tapItem" in resp2.text
                    results["indeed"] = {"status": resp2.status_code, "has_job_cards": has_cards, "body_len": len(resp2.text)}
                else:
                    results["indeed"] = {"error": "No ScrapingBee key or request failed"}
            except Exception as e:
                results["indeed"] = {"error": str(e)}
            # Test Empleos Peru API via ScrapingBee
            try:
                resp3 = scrapingbee_get(f"{EMPLEOSPERU_BASE_URL}/api/jobs?limit=3&offset=0")
                if resp3:
                    results["empleosperu"] = {"status": resp3.status_code, "body_preview": resp3.text[:300]}
                else:
                    results["empleosperu"] = {"error": "No ScrapingBee key or request failed"}
            except Exception as e:
                results["empleosperu"] = {"error": str(e)}
            self._json_response(200, results)

        elif path == "/api/profile-local":
            profile = get_local_profile()
            if profile:
                try:
                    self._json_response(200, {"success": True, "profile": json.loads(profile)})
                except Exception:
                    self._json_response(200, {"success": True, "profile": profile})
            else:
                self._json_response(200, {"success": True, "profile": None})

        elif path == "/api/user/profile":
            auth = self.headers.get("Authorization", "")
            token = auth.replace("Bearer ", "") if auth.startswith("Bearer ") else ""
            if not token:
                self._json_response(401, {"success": False, "error": "Token requerido"})
                return
            user = get_user_by_token(token)
            if not user:
                self._json_response(401, {"success": False, "error": "Token invalido"})
                return
            cv_profile = None
            if user["cv_profile"]:
                try:
                    cv_profile = json.loads(user["cv_profile"])
                except Exception:
                    cv_profile = None
            self._json_response(200, {
                "success": True,
                "user": {"id": user["id"], "name": user["name"], "email": user["email"]},
                "cv_profile": cv_profile
            })

        elif path == "/api/auth/config":
            self._json_response(200, {
                "success": True,
                "google_client_id": GOOGLE_CLIENT_ID
            })

        elif path == "/api/cron":
            try:
                keywords = get_active_keywords()
                ct_jobs = scrape_computrabajo(keywords, pages=1)
                bm_jobs = scrape_bumeran(keywords, pages=1)
                in_jobs = scrape_indeed(keywords, pages=1)
                li_jobs = scrape_linkedin(keywords, pages=1)
                ep_jobs = scrape_empleosperu(keywords, pages=1)

                all_jobs = ct_jobs + bm_jobs + in_jobs + li_jobs + ep_jobs
                added = 0
                for j in all_jobs:
                    added += save_job(j)

                remote_jobs = [j for j in all_jobs if j.get("is_remote")]
                email_sent = False
                if remote_jobs:
                    email_sent = send_email(remote_jobs)

                self._json_response(200, {
                    "success": True,
                    "message": f"Cron: {len(all_jobs)} ofertas, {added} nuevas.",
                    "email_sent": email_sent,
                    "jobs_found": len(all_jobs),
                    "by_source": {
                        "computrabajo": len(ct_jobs),
                        "bumeran": len(bm_jobs),
                        "indeed": len(in_jobs),
                        "linkedin": len(li_jobs),
                        "empleosperu": len(ep_jobs),
                    }
                })
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/proxy":
            target_url = params.get("url", [""])[0]
            allowed_domains = [
                "www.bumeran.com.pe",
                "pe.indeed.com",
                "mtpe-candidatos.empleosperu.gob.pe",
            ]
            try:
                from urllib.parse import urlparse as _up
                parsed_target = _up(target_url)
                if parsed_target.hostname not in allowed_domains:
                    self._json_response(403, {"error": "Domain not allowed"})
                    return
                hdrs = dict(HEADERS)
                if "bumeran" in parsed_target.hostname:
                    hdrs["x-site-id"] = "BMPE"
                    hdrs["Accept"] = "application/json, text/plain, */*"
                resp = None
                if cloudscraper and parsed_target.hostname in ("www.bumeran.com.pe", "pe.indeed.com"):
                    try:
                        scraper = cloudscraper.create_scraper()
                        resp = scraper.get(target_url, headers=hdrs, timeout=15)
                    except Exception:
                        pass
                if resp is None:
                    resp = requests.get(target_url, headers=hdrs, timeout=15)
                self.send_response(resp.status_code)
                ct = resp.headers.get("Content-Type", "text/html")
                self.send_header("Content-Type", ct)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(resp.content)
            except Exception as e:
                self._json_response(502, {"error": str(e)})

        else:
            self._json_response(404, {"success": False, "error": "Not found", "path": path})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "/api/save-jobs":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                client_jobs = body.get("jobs", [])
                added = 0
                for j in client_jobs:
                    added += save_job(j)
                self._json_response(200, {"success": True, "added": added})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/scrape":
            try:
                keywords = get_active_keywords()

                ct_jobs = scrape_computrabajo(keywords, pages=1)
                li_jobs = scrape_linkedin(keywords, pages=1)

                all_jobs = ct_jobs + li_jobs
                added = 0
                for j in all_jobs:
                    added += save_job(j)

                remote_jobs = [j for j in all_jobs if j.get("is_remote")]
                email_sent = False
                if remote_jobs:
                    email_sent = send_email(remote_jobs)

                self._json_response(200, {
                    "success": True,
                    "message": f"Encontradas {len(all_jobs)} ofertas, {added} nuevas guardadas.",
                    "email_sent": email_sent,
                    "jobs_found": len(all_jobs),
                    "jobs": all_jobs,
                    "by_source": {
                        "computrabajo": len(ct_jobs),
                        "linkedin": len(li_jobs),
                    }
                })
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/filters":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                action = body.get("action", "add")
                keyword = body.get("keyword", "").strip().lower()

                if action == "add" and keyword:
                    ok = add_filter(keyword)
                    self._json_response(200, {"success": ok, "message": f"Filtro '{keyword}' agregado" if ok else "Filtro ya existe"})
                elif action == "remove" and keyword:
                    remove_filter(keyword)
                    self._json_response(200, {"success": True, "message": f"Filtro '{keyword}' eliminado"})
                elif action == "toggle":
                    active = body.get("active", True)
                    toggle_filter(keyword, active)
                    self._json_response(200, {"success": True, "message": f"Filtro '{keyword}' {'activado' if active else 'desactivado'}"})
                elif action == "set_remote":
                    set_remote_only(body.get("remote_only", True))
                    self._json_response(200, {"success": True})
                else:
                    self._json_response(400, {"success": False, "error": "Keyword requerido"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/clear":
            try:
                sb_delete("jobs", "id=not.is.null")
                self._json_response(200, {"success": True, "message": "Database cleared"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/job-detail":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                url = body.get("url", "")
                if not url:
                    self._json_response(400, {"success": False, "error": "URL requerida"})
                    return

                session = requests.Session()
                session.headers.update(HEADERS)
                resp = session.get(url, timeout=8)
                detail = {"description": "", "requirements": "", "salary": "", "modality": "", "schedule": "", "benefits": "", "raw_text": ""}

                if resp.status_code == 200:
                    soup = BeautifulSoup(resp.content, "html.parser")

                    for tag in soup.find_all(["script", "style", "nav", "footer", "header"]):
                        tag.decompose()

                    desc_el = (
                        soup.find("div", {"class": lambda c: c and any(x in (c if isinstance(c, str) else ' '.join(c)) for x in ["description", "descripcion", "detail", "detalle", "content", "body"])})
                        or soup.find("section", {"class": lambda c: c and "description" in (c if isinstance(c, str) else ' '.join(c))})
                        or soup.find("article")
                    )
                    if desc_el:
                        detail["description"] = desc_el.get_text(separator="\n", strip=True)[:3000]

                    salary_el = soup.find(string=lambda s: s and any(w in s.lower() for w in ["salario", "sueldo", "remuneración", "salary", "s/.", "pen"]))
                    if salary_el:
                        parent = salary_el.find_parent()
                        if parent:
                            detail["salary"] = parent.get_text(strip=True)[:200]

                    req_el = soup.find(string=lambda s: s and any(w in s.lower() for w in ["requisitos", "requirements", "perfil", "experiencia requerida"]))
                    if req_el:
                        parent = req_el.find_parent()
                        if parent:
                            next_el = parent.find_next_sibling()
                            if next_el:
                                detail["requirements"] = next_el.get_text(separator="\n", strip=True)[:2000]

                    mod_el = soup.find(string=lambda s: s and any(w in s.lower() for w in ["modalidad", "remoto", "hibrido", "presencial", "teletrabajo"]))
                    if mod_el:
                        parent = mod_el.find_parent()
                        if parent:
                            detail["modality"] = parent.get_text(strip=True)[:200]

                    if not detail["description"]:
                        main = soup.find("main") or soup.find("body")
                        if main:
                            detail["raw_text"] = main.get_text(separator="\n", strip=True)[:3000]

                self._json_response(200, {"success": True, "detail": detail})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/parse-cert":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                ocr_text = body.get("text", "")
                if not ocr_text:
                    self._json_response(400, {"success": False, "error": "No text provided"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(200, {"success": False, "error": "GROQ_API_KEY not configured"})
                    return

                system_prompt = """Eres un experto que analiza certificados educativos escaneados.
Extrae datos limpios del texto OCR y devuelve JSON.
REGLAS:
- "name" es SOLO el nombre del curso o certificación (NO el nombre de la persona). Máximo 10 palabras.
- "institution" es quien otorga el certificado.
- "tags" solo de: data, python, excel, frontend, backend, cloud, marketing, liderazgo, mobile, devops, qa, design

EJEMPLO: {"name":"Machine Learning Fundamentals","institution":"Coursera","date":"Marzo 2024","tags":["data","python"]}"""

                user_prompt = f"""Extrae los datos de este certificado y devuelve SOLO el JSON.

Texto OCR:
{ocr_text[:2000]}

JSON:"""

                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.2,
                        "max_tokens": 400
                    },
                    timeout=15
                )

                if resp.status_code == 200:
                    ai_text = resp.json()["choices"][0]["message"]["content"].strip()
                    ai_text = ai_text.replace("```json", "").replace("```", "").strip()
                    parsed = json.loads(ai_text)
                    tags = parsed.get("tags", [])
                    if isinstance(tags, list):
                        tags = ", ".join(tags)
                    self._json_response(200, {
                        "success": True,
                        "name": parsed.get("name", ""),
                        "institution": parsed.get("institution", ""),
                        "date": parsed.get("date", ""),
                        "tags": tags
                    })
                else:
                    self._json_response(200, {"success": False, "error": f"Groq API error: {resp.status_code}"})
            except json.JSONDecodeError:
                self._json_response(200, {"success": True, "name": "", "date": "", "tags": "", "error": "Could not parse AI response"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/parse-experience":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                ocr_text = body.get("text", "")
                if not ocr_text:
                    self._json_response(400, {"success": False, "error": "No text provided"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(200, {"success": False, "error": "GROQ_API_KEY not configured"})
                    return

                system_prompt = """Eres un experto en recursos humanos que analiza documentos laborales escaneados.
Tu trabajo: extraer datos limpios del texto OCR y devolver JSON.
REGLAS ESTRICTAS:
- "title" debe ser SOLO el cargo (ej: "Practicante de Sistemas", "Analista de Datos"). Máximo 6 palabras.
- "company" es el nombre de la empresa.
- "roles" son 3-5 funciones/logros en primera persona con verbos de acción. NO copies texto literal del documento.
- Si el documento no menciona funciones específicas, GENERA roles típicos del cargo mencionado.

EJEMPLO de respuesta correcta:
{"title":"Practicante de Sistemas","company":"Banco de Crédito del Perú","location":"Lima, PE","date":"Enero 2024 - Junio 2024","roles":["Desarrollé reportes automatizados con Python y SQL para el área de operaciones","Mantuve y actualicé bases de datos del sistema interno","Brindé soporte técnico a usuarios de la plataforma corporativa","Documenté procesos y procedimientos del área de TI","Colaboré en la migración de datos del sistema legacy"],"tags":["data","python","backend","analytics"]}"""

                user_prompt = f"""Extrae los datos de este documento laboral escaneado y devuelve SOLO el JSON.

Texto OCR:
{ocr_text[:3000]}

Responde UNICAMENTE con el JSON, sin texto adicional:"""

                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 800
                    },
                    timeout=20
                )

                if resp.status_code == 200:
                    ai_text = resp.json()["choices"][0]["message"]["content"].strip()
                    ai_text = ai_text.replace("```json", "").replace("```", "").strip()
                    parsed = json.loads(ai_text)
                    roles = parsed.get("roles", [])
                    if isinstance(roles, str):
                        roles = [r.strip() for r in roles.split("\n") if r.strip()]
                    tags = parsed.get("tags", [])
                    if isinstance(tags, list):
                        tags = ", ".join(tags)
                    self._json_response(200, {
                        "success": True,
                        "title": parsed.get("title", ""),
                        "company": parsed.get("company", ""),
                        "location": parsed.get("location", ""),
                        "date": parsed.get("date", ""),
                        "roles": roles,
                        "tags": tags
                    })
                else:
                    self._json_response(200, {"success": False, "error": f"Groq API error: {resp.status_code}"})
            except json.JSONDecodeError:
                self._json_response(200, {"success": False, "error": "Could not parse AI response"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/parse-extracurricular":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                ocr_text = body.get("text", "")
                if not ocr_text:
                    self._json_response(400, {"success": False, "error": "No text provided"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(200, {"success": False, "error": "GROQ_API_KEY not configured"})
                    return

                system_prompt = """Eres un experto en recursos humanos que analiza certificados escaneados.
Tu trabajo: extraer datos limpios del texto OCR y devolver JSON.
REGLAS ESTRICTAS:
- "title" debe ser el NOMBRE del evento (ej: "Hackathon Desafío IA 2026"), NO una descripción larga. Máximo 10 palabras.
- "company" es quien organiza o certifica (ej: "Laboratorios Bagó del Perú").
- "roles" son 3-5 logros que TÚ GENERAS basándote en el contexto del evento. Usa primera persona y verbos de acción.
- NUNCA copies frases literales del certificado. Reescribe todo en formato profesional.

EJEMPLO de respuesta correcta:
{"title":"Hackathon Desafío IA Bagó 2026","company":"Laboratorios Bagó del Perú","location":"Lima, PE","date":"12-13 Junio 2026","roles":["Desarrollé solución tecnológica innovadora en equipo multidisciplinario","Apliqué técnicas de inteligencia artificial para resolver problema de negocio","Presenté proyecto ante panel de jueces expertos en industria farmacéutica","Colaboré en diseño y prototipado rápido bajo presión de tiempo","Obtuve reconocimiento por participación destacada en competencia"],"tags":["hackathon","ia","data","backend","design"]}"""

                user_prompt = f"""Extrae los datos de este certificado escaneado y devuelve SOLO el JSON.

Texto OCR:
{ocr_text[:3000]}

Responde UNICAMENTE con el JSON, sin texto adicional:"""

                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 800
                    },
                    timeout=20
                )

                if resp.status_code == 200:
                    ai_text = resp.json()["choices"][0]["message"]["content"].strip()
                    ai_text = ai_text.replace("```json", "").replace("```", "").strip()
                    parsed = json.loads(ai_text)
                    roles = parsed.get("roles", [])
                    if isinstance(roles, str):
                        roles = [r.strip() for r in roles.split("\n") if r.strip()]
                    tags = parsed.get("tags", [])
                    if isinstance(tags, list):
                        tags = ", ".join(tags)
                    self._json_response(200, {
                        "success": True,
                        "title": parsed.get("title", ""),
                        "company": parsed.get("company", ""),
                        "location": parsed.get("location", ""),
                        "date": parsed.get("date", ""),
                        "roles": roles,
                        "tags": tags
                    })
                else:
                    self._json_response(200, {"success": False, "error": f"Groq API error: {resp.status_code}"})
            except json.JSONDecodeError:
                self._json_response(200, {"success": False, "error": "Could not parse AI response"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/review-cv":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                cv_text = body.get("cv_text", "")
                job_summary = body.get("job_summary", "")

                if not cv_text:
                    self._json_response(400, {"success": False, "error": "No CV text provided"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(200, {"success": False, "error": "GROQ_API_KEY not configured", "fallback": True})
                    return

                cv_text = cv_text[:3000]
                job_summary = job_summary[:1000]

                system_prompt = """Eres un reclutador senior de Recursos Humanos en Latinoamerica con 15 anos de experiencia revisando CVs para posiciones de tecnologia.

Recibes el perfil COMPLETO de un candidato y una oferta laboral. Tu trabajo es:
1. Seleccionar que experiencia, certificaciones y habilidades son RELEVANTES para este puesto especifico
2. Generar un resumen profesional adaptado al puesto
3. Dar feedback para mejorar el CV

Devuelve SOLO un JSON con esta estructura exacta:
{
  "score": <1-10>,
  "titulo_sugerido": "<titulo profesional que coincida con el puesto>",
  "perfil_profesional": "<resumen de 2-3 lineas adaptado al puesto, destacando experiencia relevante>",
  "experiencia_incluir": ["<titulo exacto de cada experiencia/actividad relevante>"],
  "experiencia_excluir": ["<titulo exacto de cada experiencia/actividad NO relevante>"],
  "certs_incluir": ["<nombre exacto de cada certificacion relevante>"],
  "certs_excluir": ["<nombre exacto de cada certificacion NO relevante>"],
  "skills_incluir": ["<nombre exacto de cada habilidad relevante>"],
  "skills_excluir": ["<nombre exacto de cada habilidad NO relevante>"],
  "alineamiento": ["<observacion sobre alineacion titulo-habilidades-puesto>"],
  "estructura": ["<problema de formato o seccion faltante>"],
  "mejoras": ["<accion concreta y especifica para mejorar>"]
}

Reglas:
- Usa los NOMBRES EXACTOS del perfil del candidato para incluir/excluir (copia el titulo tal cual)
- Incluye TODA experiencia que tenga alguna relacion con el puesto, aunque sea indirecta
- Excluye experiencia claramente irrelevante (ej: voluntariado de animales para puesto de programacion)
- Para skills_incluir: se GENEROSO. Incluye TODAS las habilidades que tengan alguna relacion con el puesto. Para puestos Full Stack incluye habilidades de backend Y frontend Y bases de datos Y herramientas generales. Para puestos de datos incluye analisis, BI, bases de datos Y programacion. En caso de duda, INCLUYE la habilidad. Es mejor incluir una habilidad de mas que excluir una relevante
- El perfil_profesional debe ser EXACTAMENTE 2 oraciones cortas (maximo 25 palabras cada una). NO repetir el titulo del puesto en el perfil. Estructura: "Oracion 1: [Rol generico] con experiencia en [2-3 tecnologias que PIDE el puesto]. Oracion 2: [Valor concreto que aportas]." Ejemplo para Full Stack: "Desarrolladora Full Stack con experiencia en Python, JavaScript y APIs REST. Enfocada en automatizacion de procesos y desarrollo de soluciones escalables." Ejemplo para Data: "Analista de datos con dominio de Power BI, SQL y Python. Especializada en dashboards y optimizacion de KPIs comerciales." REGLAS: NO copiar el titulo del puesto como primera oracion. NO usar "+" ni formatos raros. Para Full Stack menciona lenguajes/frameworks (Python, JavaScript, React, APIs), NO herramientas de BI/CRM. NUNCA usar tercera persona. NO usar "Busco aplicar" ni "Soy una practicante"
- El titulo_sugerido debe ser EXACTAMENTE el nombre del puesto de la oferta laboral (sin la ubicacion ni "remoto"). Ejemplo: si la oferta es "Desarrollador Junior Full Stack - APIs, Automatizacion e IA - Remote - Lima" el titulo debe ser "Desarrollador Junior Full Stack - APIs, Automatizacion e IA"
- Para experiencia_incluir: incluye actividades extracurriculares que tengan relacion con el puesto (ej: desarrollo backend para puesto fullstack). Excluye las claramente irrelevantes (ej: blockchain para puesto de automatizacion)
- Maximo 3 items en alineamiento, estructura y mejoras
- Responde SOLO con el JSON, sin markdown ni explicaciones"""

                user_prompt = f"""Perfil completo del candidato:
\"\"\"
{cv_text}
\"\"\"

Oferta laboral:
\"\"\"
{job_summary}
\"\"\""""

                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.3,
                        "max_tokens": 2000
                    },
                    timeout=20
                )

                if resp.status_code == 200:
                    ai_text = resp.json()["choices"][0]["message"]["content"].strip()
                    ai_text = ai_text.replace("```json", "").replace("```", "").strip()
                    review = json.loads(ai_text)
                    self._json_response(200, {"success": True, "review": review})
                elif resp.status_code == 429:
                    self._json_response(200, {"success": False, "error": "Limite de uso alcanzado. Intenta en un minuto.", "fallback": True})
                else:
                    self._json_response(200, {"success": False, "error": f"Groq API error: {resp.status_code}"})
            except json.JSONDecodeError:
                self._json_response(200, {"success": False, "error": "No se pudo interpretar la respuesta de la IA", "fallback": True})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/translate-cv":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                html_content = body.get("html", "")
                if not html_content:
                    self._json_response(400, {"success": False, "error": "No HTML provided"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(200, {"success": False, "error": "GROQ_API_KEY not configured"})
                    return

                html_content = html_content[:6000]

                system_prompt = """You are a professional CV/resume translator. Translate the CV content from Spanish to professional English.

Rules:
- Translate ALL text content to English (names of people stay the same)
- Keep ALL HTML tags, classes, styles and structure EXACTLY as they are
- Use professional resume language (e.g. "Egresada" -> "Graduate", "Practicante" -> "Intern")
- Section titles: "Formacion Academica" -> "Education", "Certificaciones" -> "Certifications", "Experiencia Laboral" -> "Work Experience", "Actividades Extracurriculares" -> "Extracurricular Activities", "Habilidades" -> "Skills", "Intereses e Idiomas" -> "Interests & Languages", "Formacion Complementaria" -> "Additional Training"
- Job titles and roles should sound natural in English
- Keep dates, URLs, emails, phone numbers unchanged
- "Ingenieria de Sistemas de Informacion" -> "Information Systems Engineering"
- Return ONLY the translated HTML, no explanations"""

                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": f"Translate this CV HTML to English:\n\n{html_content}"}
                        ],
                        "temperature": 0.2,
                        "max_tokens": 4000
                    },
                    timeout=30
                )

                if resp.status_code == 200:
                    translated = resp.json()["choices"][0]["message"]["content"].strip()
                    translated = translated.replace("```html", "").replace("```", "").strip()
                    self._json_response(200, {"success": True, "html": translated})
                elif resp.status_code == 429:
                    self._json_response(200, {"success": False, "error": "Rate limit. Try again in a minute."})
                else:
                    self._json_response(200, {"success": False, "error": f"Groq API error: {resp.status_code}"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/register":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                name = body.get("name", "").strip()
                email = body.get("email", "").strip()
                password = body.get("password", "")

                if not name or not email or not password:
                    self._json_response(400, {"success": False, "error": "Nombre, email y contrasena son requeridos"})
                    return
                if len(password) < 6:
                    self._json_response(400, {"success": False, "error": "La contrasena debe tener al menos 6 caracteres"})
                    return

                user = register_user(name, email, password)
                if user:
                    self._json_response(200, {"success": True, "user": user})
                else:
                    self._json_response(409, {"success": False, "error": "Ya existe una cuenta con ese email"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/login":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                email = body.get("email", "").strip()
                password = body.get("password", "")

                if not email or not password:
                    self._json_response(400, {"success": False, "error": "Email y contrasena son requeridos"})
                    return

                user = login_user(email, password)
                if user:
                    self._json_response(200, {"success": True, "user": user})
                else:
                    self._json_response(401, {"success": False, "error": "Email o contrasena incorrectos"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/auth/google":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                id_token = body.get("id_token", "")
                email = body.get("email", "")
                name = body.get("name", "")

                if id_token and id_token != "__access_token__":
                    google_info = verify_google_token(id_token)
                    if not google_info:
                        self._json_response(401, {"success": False, "error": "Token de Google invalido"})
                        return
                elif email:
                    google_info = {"email": email, "name": name or email.split("@")[0], "picture": "", "google_id": body.get("google_id", "")}
                else:
                    self._json_response(400, {"success": False, "error": "Token o email de Google requerido"})
                    return

                user = google_auth_user(google_info)
                self._json_response(200, {"success": True, "user": user})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/profile-local":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                profile = body.get("profile", {})
                save_local_profile(json.dumps(profile))
                self._json_response(200, {"success": True})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/user/profile":
            try:
                auth = self.headers.get("Authorization", "")
                token = auth.replace("Bearer ", "") if auth.startswith("Bearer ") else ""
                if not token:
                    self._json_response(401, {"success": False, "error": "Token requerido"})
                    return

                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                action = body.get("action", "save")

                if action == "save":
                    cv_profile = body.get("cv_profile", {})
                    save_user_profile(token, json.dumps(cv_profile))
                    self._json_response(200, {"success": True, "message": "Perfil guardado"})
                elif action == "update_info":
                    name = body.get("name", "").strip()
                    email = body.get("email", "").strip()
                    if not name or not email:
                        self._json_response(400, {"success": False, "error": "Nombre y email requeridos"})
                        return
                    ok = update_user_info(token, name, email)
                    if ok:
                        self._json_response(200, {"success": True, "message": "Datos actualizados"})
                    else:
                        self._json_response(409, {"success": False, "error": "El email ya esta en uso"})
                else:
                    self._json_response(400, {"success": False, "error": "Accion no valida"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/improve-cv":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                cv_text = body.get("cv_text", "")[:3000]
                job_summary = body.get("job_summary", "")[:1000]
                review_feedback = body.get("review_feedback", {})

                if not cv_text or not job_summary:
                    self._json_response(400, {"success": False, "error": "cv_text and job_summary required"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(200, {"success": False, "error": "GROQ_API_KEY not configured"})
                    return

                feedback_text = ""
                for key in ["alineamiento", "estructura", "mejoras"]:
                    items = review_feedback.get(key, [])
                    if items:
                        feedback_text += f"\n{key.upper()}:\n" + "\n".join(f"- {i}" for i in items)

                system_prompt = """Eres un experto en redaccion de CVs para el mercado latinoamericano de tecnologia con 15 anos de experiencia.

Recibes:
1. El CV actual del candidato en texto plano
2. El resumen de la oferta laboral a la que postula
3. El feedback de una revision previa con problemas identificados

Tu trabajo es MEJORAR el CV aplicando las sugerencias. Puedes:
- Reescribir descripciones de roles/logros para incluir keywords relevantes del puesto
- Mejorar el titulo profesional para que coincida mejor con la oferta
- Reescribir el perfil profesional en 2 lineas con estructura: [Rol/Especialidad] + [Stack tecnico/Herramientas] + [Valor que aporta]. NUNCA tercera persona. Usar sustantivos de accion, no frases como "Busco aplicar" ni "Soy una practicante".
- Cuantificar logros cuando el contexto lo permita
- Usar verbos de accion y lenguaje profesional orientado a resultados

NO puedes:
- Inventar experiencia, empresas o logros que no existen en el CV original
- Agregar certificaciones o habilidades no mencionadas
- Cambiar fechas, empresas o datos facticos
- Exagerar o mentir sobre la experiencia

Responde SOLO con un JSON (sin markdown ni explicaciones):
{
  "titulo_sugerido": "<titulo profesional mejorado>",
  "perfil_profesional": "<resumen profesional mejorado de 2-3 lineas, adaptado al puesto>",
  "roles_mejorados": {
    "<titulo EXACTO de la experiencia tal como aparece en el CV>": ["logro mejorado 1", "logro mejorado 2", ...]
  }
}

Reglas para roles_mejorados:
- Usa los TITULOS EXACTOS del CV original como claves del objeto
- Solo incluye experiencias cuyos roles realmente necesitan mejora
- Cada logro debe ser conciso (1 linea) y usar verbos de accion
- Incorpora keywords de la oferta laboral de forma natural"""

                user_prompt = f"""CV ACTUAL:
{cv_text}

OFERTA LABORAL:
{job_summary}

FEEDBACK DE REVISION PREVIA (score: {review_feedback.get('score', 'N/A')}/10):
{feedback_text}

Mejora el CV aplicando las sugerencias. Responde SOLO con el JSON:"""

                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {groq_key}",
                        "Content-Type": "application/json"
                    },
                    json={
                        "model": "openai/gpt-oss-20b",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_prompt}
                        ],
                        "temperature": 0.4,
                        "max_tokens": 2000
                    },
                    timeout=20
                )

                if resp.status_code == 200:
                    ai_text = resp.json()["choices"][0]["message"]["content"].strip()
                    ai_text = ai_text.replace("```json", "").replace("```", "").strip()
                    improvements = json.loads(ai_text)
                    self._json_response(200, {"success": True, "improvements": improvements})
                elif resp.status_code == 429:
                    self._json_response(200, {"success": False, "error": "Limite de uso alcanzado. Intenta en un minuto."})
                else:
                    self._json_response(200, {"success": False, "error": f"Groq API error: {resp.status_code}"})
            except json.JSONDecodeError:
                self._json_response(200, {"success": False, "error": "No se pudo interpretar la respuesta de la IA"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/ask-job":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                question = body.get("question", "").strip()
                job_title = body.get("job_title", "")
                job_company = body.get("job_company", "")
                job_description = body.get("job_description", "")
                job_requirements = body.get("job_requirements", "")

                if not question:
                    self._json_response(400, {"success": False, "error": "Pregunta requerida"})
                    return

                groq_key = os.environ.get("GROQ_API_KEY", "")
                if not groq_key:
                    self._json_response(500, {"success": False, "error": "GROQ_API_KEY no configurada"})
                    return

                user_profile = body.get("user_profile", "")
                mode = body.get("mode", "info")

                job_context = f"Titulo: {job_title}\nEmpresa: {job_company}\nDescripcion: {job_description[:3000]}"
                if job_requirements:
                    job_context += f"\nRequisitos: {job_requirements[:1000]}"

                max_chars = body.get("max_chars", 500)

                if mode == "application" and user_profile:
                    system_prompt = (
                        "Genera una respuesta EN PRIMERA PERSONA para una postulacion laboral. "
                        f"MAXIMO {max_chars} caracteres. Se breve y directo. Responde en español.\n\n"
                        "REGLAS CRITICAS:\n"
                        "1. USA UNICAMENTE la informacion del 'Perfil del candidato' que se proporciona abajo.\n"
                        "2. Si una tecnologia o habilidad NO aparece textualmente en el perfil, NO la menciones.\n"
                        "3. Ejemplo: si el perfil dice 'Java, Spring Boot, PostgreSQL' y la pregunta pide Python, "
                        "NO digas que sabes Python a menos que Python aparezca en el perfil.\n"
                        "4. Si la pregunta pide algo que el candidato NO tiene en su perfil, responde honestamente "
                        "destacando las habilidades que SI tiene y su disposicion para aprender.\n"
                        "5. NO inventes: scikit-learn, NLP, machine learning, testing, DevOps, Docker, ni NADA "
                        "que no este escrito en el perfil.\n"
                        "6. Usa metricas concretas del perfil (porcentajes, cantidades) cuando existan.\n"
                        "7. Selecciona las experiencias mas relevantes para el puesto especifico."
                    )
                elif user_profile:
                    system_prompt = (
                        "Eres un asistente experto en analisis de ofertas laborales. Responde en español de forma clara y concisa. "
                        "Tienes acceso al perfil profesional del usuario. Cuando la pregunta sea sobre compatibilidad, "
                        "habilidades, experiencia o proyectos del usuario, responde basandote en su perfil. "
                        "Cuando la pregunta sea sobre la oferta en si, usa la informacion de la oferta. No inventes datos."
                    )
                else:
                    system_prompt = (
                        "Eres un asistente experto en analisis de ofertas laborales. Responde en español de forma clara y concisa. "
                        "Basate SOLO en la informacion de la oferta proporcionada. Si la informacion no esta disponible en la oferta, dilo claramente. No inventes datos."
                    )

                user_msg = f"Oferta laboral:\n{job_context}\n\n"
                if user_profile:
                    user_msg += f"Perfil del candidato:\n{user_profile[:2000]}\n\n"
                if mode == "application":
                    user_msg += f"Pregunta de la postulacion que el candidato debe responder: {question}"
                else:
                    user_msg += f"Pregunta: {question}"

                models_to_try = ["openai/gpt-oss-20b", "llama-3.3-70b-versatile", "llama3-70b-8192"]
                answer = None
                last_error = ""
                for model_name in models_to_try:
                    try:
                        groq_resp = requests.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": f"Bearer {groq_key}", "Content-Type": "application/json"},
                            json={
                                "model": model_name,
                                "messages": [
                                    {"role": "system", "content": system_prompt},
                                    {"role": "user", "content": user_msg}
                                ],
                                "temperature": 0.3,
                                "max_tokens": 1000
                            },
                            timeout=30
                        )
                        if groq_resp.status_code == 200:
                            resp_data = groq_resp.json()
                            answer = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "")
                            if answer and answer.strip():
                                break
                            else:
                                last_error = f"Modelo {model_name} devolvio respuesta vacia"
                                answer = None
                        else:
                            last_error = f"Modelo {model_name}: HTTP {groq_resp.status_code}"
                    except Exception as model_err:
                        last_error = f"Modelo {model_name}: {str(model_err)}"

                if answer and answer.strip():
                    self._json_response(200, {"success": True, "answer": answer.strip()})
                else:
                    self._json_response(500, {"success": False, "error": f"No se pudo generar respuesta. {last_error}"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        elif path == "/api/extract-job":
            try:
                content_length = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(content_length)) if content_length else {}
                url = body.get("url", "").strip()
                manual_text = body.get("text", "").strip()

                if not url and not manual_text:
                    self._json_response(400, {"success": False, "error": "URL o texto requerido"})
                    return

                job_data = {
                    "title": "",
                    "company": "",
                    "description": "",
                    "requirements": "",
                    "location": "",
                    "is_remote": False,
                    "category": "otro",
                    "source": "externo"
                }

                source_hint = body.get("source_hint", "").strip()

                if manual_text:
                    lines = [l.strip() for l in manual_text.strip().split("\n") if l.strip()]
                    if lines:
                        job_data["title"] = lines[0][:200]

                    full = manual_text.lower()
                    import re as _re_text

                    desc_match = _re_text.search(r'(?:descripci[oó]n del puesto|descripci[oó]n|detalle|resumen|acerca del puesto)[:\s]*\n([\s\S]*?)(?=(?:requisitos|perfil|requerimientos|beneficios|competencias|habilidades|$))', full)
                    if desc_match:
                        start = desc_match.start(1)
                        end = desc_match.end(1)
                        job_data["description"] = manual_text[start:end].strip()[:4000]
                    else:
                        job_data["description"] = manual_text[:4000]

                    req_match = _re_text.search(r'(?:requisitos|perfil requerido|requerimientos|competencias|habilidades requeridas)[:\s]*\n([\s\S]*?)(?=(?:beneficios|ofrecemos|salario|sueldo|horario|modalidad|$))', full)
                    if req_match:
                        start = req_match.start(1)
                        end = req_match.end(1)
                        job_data["requirements"] = manual_text[start:end].strip()[:2000]

                    for line in lines:
                        ll = line.lower()
                        if any(w in ll for w in ["empresa:", "compañía:", "compania:"]):
                            job_data["company"] = line.split(":", 1)[-1].strip()[:200]
                            break
                        if "confidencial" in ll and not job_data["company"]:
                            job_data["company"] = "Confidencial"

                    for line in lines:
                        ll = line.lower()
                        if any(w in ll for w in ["lima", "arequipa", "cusco", "trujillo", "peru", "remoto"]):
                            if len(line) < 100:
                                job_data["location"] = line.strip()[:200]
                                break

                    if source_hint:
                        job_data["source"] = source_hint
                elif url:
                    from urllib.parse import urlparse as _urlparse
                    parsed_url = _urlparse(url)
                    hostname = parsed_url.hostname or ""
                    extracted_via_api = False

                    if "bumeran.com" in hostname:
                        import re as _re
                        aviso_match = _re.search(r'-(\d{5,})\.html', url)
                        if aviso_match:
                            aviso_id = aviso_match.group(1)
                            api_url = f"https://www.bumeran.com.pe/api/avisos/{aviso_id}"
                            bm_headers = {**HEADERS, "x-site-id": "BMPE", "Accept": "application/json, text/plain, */*", "Referer": "https://www.bumeran.com.pe/", "Origin": "https://www.bumeran.com.pe"}
                            api_resp = None
                            try:
                                if cloudscraper:
                                    scraper = cloudscraper.create_scraper()
                                    api_resp = scraper.get(api_url, headers=bm_headers, timeout=15)
                                if not api_resp or api_resp.status_code != 200:
                                    api_resp = requests.get(api_url, headers=bm_headers, timeout=10)
                                if not api_resp or api_resp.status_code != 200:
                                    api_resp = scrapingbee_get(api_url, timeout=15)
                            except Exception:
                                pass

                            if api_resp and api_resp.status_code == 200:
                                try:
                                    aviso = api_resp.json()
                                except Exception:
                                    aviso = {}
                                if aviso:
                                    job_data["title"] = aviso.get("titulo", "")[:200]
                                    job_data["company"] = aviso.get("empresa", {}).get("nombre", "") if isinstance(aviso.get("empresa"), dict) else str(aviso.get("empresa", ""))
                                    job_data["company"] = job_data["company"][:200]
                                    desc_parts = []
                                    for field in ["detalle", "descripcion"]:
                                        val = aviso.get(field, "")
                                        if val:
                                            clean = BeautifulSoup(str(val), "html.parser").get_text(separator="\n", strip=True)
                                            if clean:
                                                desc_parts.append(clean)
                                    job_data["description"] = "\n\n".join(desc_parts)[:4000]
                                    req_parts = []
                                    for field in ["requisitos", "requisitosMinimos", "otrosRequisitos"]:
                                        val = aviso.get(field, "")
                                        if val:
                                            clean = BeautifulSoup(str(val), "html.parser").get_text(separator="\n", strip=True)
                                            if clean:
                                                req_parts.append(clean)
                                    job_data["requirements"] = "\n\n".join(req_parts)[:2000]
                                    loc = aviso.get("localizacion", "") or aviso.get("ubicacion", "")
                                    if isinstance(loc, dict):
                                        loc = loc.get("nombre", "") or loc.get("detalle", "")
                                    job_data["location"] = str(loc)[:200]
                                    job_data["source"] = "bumeran"
                                    extracted_via_api = True

                        if not extracted_via_api:
                            bm_resp = scrapingbee_get(url, timeout=20)
                            if not bm_resp or bm_resp.status_code != 200:
                                if cloudscraper:
                                    try:
                                        scraper = cloudscraper.create_scraper()
                                        bm_resp = scraper.get(url, headers=HEADERS, timeout=15)
                                    except Exception:
                                        pass
                            if bm_resp and bm_resp.status_code == 200:
                                soup = BeautifulSoup(bm_resp.content, "html.parser")
                                h1 = soup.find("h1")
                                if h1:
                                    job_data["title"] = h1.get_text(strip=True)[:200]
                                body_text = soup.get_text(separator="\n", strip=True)
                                if len(body_text) > 100:
                                    job_data["description"] = body_text[:4000]
                                    job_data["source"] = "bumeran"
                                    extracted_via_api = True

                    if "computrabajo.com" in hostname and not extracted_via_api:
                        try:
                            hdrs = dict(HEADERS)
                            resp_ct = requests.get(url, headers=hdrs, timeout=10)
                            if resp_ct.status_code == 200:
                                soup = BeautifulSoup(resp_ct.content, "html.parser")
                                title_el = soup.find("h1", class_="fs24") or soup.find("h1")
                                if title_el:
                                    job_data["title"] = title_el.get_text(strip=True)[:200]
                                company_el = soup.find("a", class_="fc_base") or soup.find("span", class_="fc_base")
                                if company_el:
                                    job_data["company"] = company_el.get_text(strip=True)[:200]
                                desc_el = soup.find("div", class_="box_detail") or soup.find("div", class_="cm-12")
                                if desc_el:
                                    job_data["description"] = desc_el.get_text(separator="\n", strip=True)[:4000]
                                job_data["source"] = "computrabajo"
                                extracted_via_api = True
                        except Exception:
                            pass

                    if not extracted_via_api:
                        session = requests.Session()
                        session.headers.update(HEADERS)
                        resp = session.get(url, timeout=10)

                        if resp.status_code != 200:
                            self._json_response(200, {"success": False, "error": f"No se pudo acceder a la URL (status {resp.status_code})"})
                            return

                        soup = BeautifulSoup(resp.content, "html.parser")

                        for tag in soup.find_all(["script", "style", "nav", "footer", "header", "iframe"]):
                            tag.decompose()

                        title_el = soup.find("h1") or soup.find("title")
                        if title_el:
                            job_data["title"] = title_el.get_text(strip=True)[:200]

                        company_el = soup.find(string=lambda s: s and any(w in s.lower() for w in ["empresa", "company", "empleador", "compañía"]))
                        if company_el:
                            parent = company_el.find_parent()
                            if parent:
                                job_data["company"] = parent.get_text(strip=True)[:200]

                        desc_el = (
                            soup.find("div", {"class": lambda c: c and any(x in (c if isinstance(c, str) else ' '.join(c)) for x in ["description", "descripcion", "detail", "detalle", "content", "body", "vacancy", "job-description"])})
                            or soup.find("section", {"class": lambda c: c and any(x in (c if isinstance(c, str) else ' '.join(c)) for x in ["description", "detail"])})
                            or soup.find("article")
                        )
                        if desc_el:
                            job_data["description"] = desc_el.get_text(separator="\n", strip=True)[:4000]
                        else:
                            main = soup.find("main") or soup.find("body")
                            if main:
                                job_data["description"] = main.get_text(separator="\n", strip=True)[:4000]

                        req_el = soup.find(string=lambda s: s and any(w in s.lower() for w in ["requisitos", "requirements", "perfil requerido", "requerimientos", "competencias"]))
                        if req_el:
                            parent = req_el.find_parent()
                            if parent:
                                next_sib = parent.find_next_sibling()
                                if next_sib:
                                    job_data["requirements"] = next_sib.get_text(separator="\n", strip=True)[:2000]
                                else:
                                    job_data["requirements"] = parent.get_text(separator="\n", strip=True)[:2000]

                        loc_el = soup.find(string=lambda s: s and any(w in s.lower() for w in ["ubicación", "ubicacion", "location", "sede", "lugar"]))
                        if loc_el:
                            parent = loc_el.find_parent()
                            if parent:
                                job_data["location"] = parent.get_text(strip=True)[:200]

                    full_text = (job_data["description"] + " " + job_data["title"]).lower()
                    if any(w in full_text for w in ["remoto", "remote", "teletrabajo", "trabajo remoto", "home office"]):
                        job_data["is_remote"] = True

                    t = full_text
                    if any(w in t for w in ["data", "datos", "analista", "bi ", "analytics", "power bi"]):
                        job_data["category"] = "data"
                    elif any(w in t for w in ["frontend", "front-end", "react", "vue", "angular"]):
                        job_data["category"] = "frontend"
                    elif any(w in t for w in ["backend", "back-end", "java", "spring", "django", "node.js", "express"]):
                        job_data["category"] = "backend"
                    elif any(w in t for w in ["fullstack", "full stack", "full-stack"]):
                        job_data["category"] = "fullstack"
                    elif any(w in t for w in ["devops", "cloud", "aws", "azure", "docker", "kubernetes"]):
                        job_data["category"] = "devops"
                    elif any(w in t for w in ["qa", "testing", "tester", "calidad"]):
                        job_data["category"] = "qa"

                self._json_response(200, {"success": True, "job": job_data})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})

        else:
            self._json_response(404, {"success": False, "error": "Not found"})

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "/api/jobs":
            try:
                sb_delete("jobs", "id=not.is.null")
                self._json_response(200, {"success": True, "message": "Database cleared"})
            except Exception as e:
                self._json_response(500, {"success": False, "error": str(e)})
        else:
            self._json_response(404, {"success": False, "error": "Not found"})

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def _json_response(self, status, data):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())
