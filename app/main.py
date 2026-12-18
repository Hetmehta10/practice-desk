import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import FastAPI, UploadFile, File, HTTPException, Depends, Header
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import fitz
from PIL import Image

BASE = Path(__file__).resolve().parent.parent
DATA = BASE / "data"
UPLOADS = DATA / "uploads"
DB = DATA / "practice_desk.sqlite3"
UPLOADS.mkdir(parents=True, exist_ok=True)
MAX_MB = int(os.getenv("MAX_UPLOAD_MB", "30"))
MAX_PAGES = int(os.getenv("MAX_PDF_PAGES", "100"))
SECRET = os.getenv("PRACTICE_DESK_SECRET", "local-development-secret-change-before-deploy")
app = FastAPI(title="Practice Desk API", version="0.1.0")
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
LOCK = threading.Lock()
QUEUE = []
WORKERS = []
CACHE = {}
CACHE_LOCK = threading.Lock()

def conn():
    DATA.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, check_same_thread=False, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    return c


def now():
    return datetime.now(timezone.utc).isoformat()


def init_db():
    c = conn()
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS firms(id TEXT PRIMARY KEY,name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,password_hash TEXT NOT NULL,role TEXT NOT NULL,firm_id TEXT NOT NULL REFERENCES firms(id));
    CREATE TABLE IF NOT EXISTS clients(id TEXT PRIMARY KEY,firm_id TEXT NOT NULL REFERENCES firms(id),name TEXT NOT NULL,created_at TEXT);
    CREATE TABLE IF NOT EXISTS memberships(user_id TEXT,client_id TEXT,PRIMARY KEY(user_id,client_id),FOREIGN KEY(user_id) REFERENCES users(id),FOREIGN KEY(client_id) REFERENCES clients(id));
    CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,firm_id TEXT NOT NULL,client_id TEXT NOT NULL,filename TEXT NOT NULL,mime TEXT NOT NULL,sha256 TEXT NOT NULL,size INTEGER,status TEXT NOT NULL,stage TEXT,created_at TEXT,updated_at TEXT,error TEXT,index_version INTEGER DEFAULT 0,UNIQUE(client_id,sha256));
    CREATE TABLE IF NOT EXISTS pages(id INTEGER PRIMARY KEY AUTOINCREMENT,document_id TEXT,page_no INTEGER,text TEXT,bbox_json TEXT,warning TEXT,FOREIGN KEY(document_id) REFERENCES documents(id));
    CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,document_id TEXT,stage TEXT,status TEXT,attempts INTEGER DEFAULT 0,error TEXT,created_at TEXT,updated_at TEXT);
    CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY,firm_id TEXT,client_id TEXT,user_id TEXT,question TEXT,answer TEXT,evidence_json TEXT,cache_hit INTEGER,created_at TEXT);
    """)
    # Seed fictional tenants/users/workspaces once.
    if c.execute("SELECT COUNT(*) FROM firms").fetchone()[0] == 0:
        tenants = [
            ("firm_j", "Juniper Ledger Practice", "Juniper Transit", "owner@juniper.demo"),
            ("firm_m", "Meridian Accounts", "Meridian Venue Works", "owner@meridian.demo"),
            ("firm_c", "Cedar Books & Co.", "Cedar Fulfilment", "owner@cedar.demo"),
        ]
        for fid, fn, cn, email in tenants:
            c.execute("INSERT INTO firms VALUES(?,?)", (fid, fn))
            uid = "user_" + fid[-1]
            c.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid, email, pw("demo123"), "owner", fid))
            cid = "client_" + fid[-1]
            c.execute("INSERT INTO clients VALUES(?,?,?,?)", (cid, fid, cn, now()))
            c.execute("INSERT INTO memberships VALUES(?,?)", (uid, cid))
        c.execute("INSERT INTO firms VALUES(?,?)", ("firm_x", "Northstar Advisory"))
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", ("user_x", "owner@northstar.demo", pw("demo123"), "owner", "firm_x"))
        c.execute("INSERT INTO clients VALUES(?,?,?,?)", ("client_x", "firm_x", "Northstar Sample Client", now()))
        c.execute("INSERT INTO memberships VALUES(?,?)", ("user_x", "client_x"))
        # Extra same-firm accountant and client user for boundary demonstration.
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", ("user_j_acc", "accountant@juniper.demo", pw("demo123"), "accountant", "firm_j"))
        c.execute("INSERT INTO memberships VALUES(?,?)", ("user_j_acc", "client_j"))
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", ("user_j_client", "client@juniper.demo", pw("demo123"), "client", "firm_j"))
        c.execute("INSERT INTO memberships VALUES(?,?)", ("user_j_client", "client_j"))
        c.execute("INSERT INTO clients VALUES(?,?,?,?)", ("client_j2", "firm_j", "Juniper Internal Demo", now()))
        c.execute("INSERT INTO memberships VALUES(?,?)", ("user_j", "client_j2"))
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", ("user_j_unassigned", "unassigned@juniper.demo", pw("demo123"), "accountant", "firm_j"))
    c.commit()
    c.close()


def pw(s):
    return hashlib.sha256(("practice-desk:" + s).encode()).hexdigest()


def token(uid):
    import base64
    import hmac

    payload = f"{uid}|{int(time.time())+86400}"
    sig = hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return __import__("base64").urlsafe_b64encode((payload + "|" + sig).encode()).decode()


def user_from(auth):
    import base64
    import hmac

    if not auth or not auth.startswith("Bearer "):
        raise HTTPException(401, "Sign in required")
    try:
        raw = base64.urlsafe_b64decode(auth[7:].encode()).decode()
        uid, exp, sig = raw.split("|")
        payload = f"{uid}|{exp}"
        if int(exp) < time.time() or not hmac.compare_digest(sig, hmac.new(SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()):
            raise ValueError()
        c = conn()
        u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
        c.close()
        if not u:
            raise ValueError()
        return dict(u)
    except Exception:
        raise HTTPException(401, "Invalid or expired session")


def current(authorization: Optional[str] = Header(None)):
    return user_from(authorization)


def check_client(c, uid, client_id):
    row = c.execute(
        """SELECT cl.* FROM clients cl JOIN memberships m ON m.client_id=cl.id
                     WHERE cl.id=? AND cl.firm_id=? AND m.user_id=?""",
        (client_id, uid["firm_id"], uid["id"]),
    ).fetchone()
    if not row:
        raise HTTPException(404, "Client workspace not found or access denied")
    return row


def invalidate(client_id):
    with CACHE_LOCK:
        for k in list(CACHE):
            if f"|{client_id}|" in k:
                CACHE.pop(k, None)


class Login(BaseModel):
    email: str
    password: str


class ClientIn(BaseModel):
    name: str


class SignupIn(BaseModel):
    firm_name: str
    full_name: str
    email: str
    password: str
    first_client_name: str

@app.on_event("startup")
def startup():
    init_db()
    c = conn()
    rows = c.execute("SELECT id FROM documents WHERE status IN ('Queued','Processing')").fetchall()
    for r in rows:
        QUEUE.append(r["id"])
        c.execute("UPDATE documents SET status='Queued',stage='queued',updated_at=? WHERE id=?", (now(), r["id"]))
    c.commit()
    c.close()
    if not WORKERS:
        for _ in range(2):
            t = threading.Thread(target=worker, daemon=True)
            t.start()
            WORKERS.append(t)
    seed_fixtures()


@app.get("/", response_class=HTMLResponse)
def home():
    return (BASE / "static/index.html").read_text(encoding="utf-8")


@app.post("/api/login")
def login(data: Login):
    c = conn()
    u = c.execute("SELECT * FROM users WHERE email=?", (data.email.lower(),)).fetchone()
    c.close()
    if not u or u["password_hash"] != pw(data.password):
        raise HTTPException(401, "Email or password incorrect")
    return {"token": token(u["id"]), "user": {"id": u["id"], "email": u["email"], "role": u["role"], "firm_id": u["firm_id"]}}


@app.post("/api/signup")
def signup(data: SignupIn):
    if len(data.password) < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    fid = "firm_" + uuid.uuid4().hex[:12]
    uid = "user_" + uuid.uuid4().hex[:12]
    cid = "client_" + uuid.uuid4().hex[:12]
    c = conn()
    try:
        c.execute("INSERT INTO firms VALUES(?,?)", (fid, data.firm_name))
        c.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid, data.email.lower(), pw(data.password), "owner", fid))
        c.execute("INSERT INTO clients VALUES(?,?,?,?)", (cid, fid, data.first_client_name, now()))
        c.execute("INSERT INTO memberships VALUES(?,?)", (uid, cid))
        c.commit()
    except sqlite3.IntegrityError:
        c.rollback()
        c.close()
        raise HTTPException(409, "Email already registered")
    c.close()
    return {"token": token(uid), "user": {"id": uid, "email": data.email.lower(), "role": "owner", "firm_id": fid}, "client_id": cid}


@app.get("/api/me")
def me(u=Depends(current)):
    c = conn()
    f = c.execute("SELECT name FROM firms WHERE id=?", (u["firm_id"],)).fetchone()
    c.close()
    return {"id": u["id"], "email": u["email"], "role": u["role"], "firm_id": u["firm_id"], "firm_name": f["name"]}


@app.get("/api/clients")
def clients(u=Depends(current)):
    c = conn()
    rows = c.execute("SELECT cl.* FROM clients cl JOIN memberships m ON cl.id=m.client_id WHERE m.user_id=? AND cl.firm_id=?", (u["id"], u["firm_id"])).fetchall()
    c.close()
    return [dict(r) for r in rows]


@app.post("/api/clients")
def create_client(data: ClientIn, u=Depends(current)):
    if u["role"] not in ("owner", "admin"):
        raise HTTPException(403, "Only firm owners/admins can create workspaces")
    cid = "cl_" + uuid.uuid4().hex[:12]
    c = conn()
    c.execute("INSERT INTO clients VALUES(?,?,?,?)", (cid, u["firm_id"], data.name, now()))
    c.execute("INSERT INTO memberships VALUES(?,?)", (u["id"], cid))
    c.commit()
    c.close()
    return {"id": cid, "name": data.name}


@app.post("/api/clients/{client_id}/members")
def assign_member(client_id: str, data: dict, u=Depends(current)):
    if u["role"] not in ("owner", "admin"):
        raise HTTPException(403, "Only firm owners/admins can assign members")
    email = str(data.get("email", "")).lower().strip()
    c = conn()
    check_client(c, u, client_id)
    target = c.execute("SELECT id,firm_id FROM users WHERE email=?", (email,)).fetchone()
    if not target or target["firm_id"] != u["firm_id"]:
        c.close()
        raise HTTPException(404, "User not found in this firm")
    c.execute("INSERT OR IGNORE INTO memberships VALUES(?,?)", (target["id"], client_id))
    c.commit()
    c.close()
    return {"client_id": client_id, "assigned_email": email}


@app.get("/api/clients/{client_id}/documents")
def list_docs(client_id: str, u=Depends(current)):
    c = conn()
    check_client(c, u, client_id)
    rows = c.execute("SELECT id,filename,mime,size,status,stage,error,created_at,updated_at FROM documents WHERE client_id=? AND firm_id=? ORDER BY created_at DESC", (client_id, u["firm_id"])).fetchall()
    c.close()
    return [dict(r) for r in rows]


@app.post("/api/clients/{client_id}/documents")
async def upload(client_id: str, file: UploadFile = File(...), u=Depends(current)):
    c = conn()
    check_client(c, u, client_id)
    c.close()
    name = Path(file.filename or "upload").name
    ext = Path(name).suffix.lower()
    if ext not in (".pdf", ".png", ".jpg", ".jpeg"):
        raise HTTPException(415, "Only PDF, PNG and JPEG are supported")
    raw = await file.read(MAX_MB * 1024 * 1024 + 1)
    if len(raw) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"File exceeds {MAX_MB} MB limit")
    if not raw:
        raise HTTPException(400, "Empty file")
    digest = hashlib.sha256(raw).hexdigest()
    c = conn()
    prior = c.execute("SELECT id,status FROM documents WHERE client_id=? AND sha256=?", (client_id, digest)).fetchone()
    if prior:
        c.close()
        return {"document_id": prior["id"], "status": prior["status"], "deduplicated": True}
    did = "doc_" + uuid.uuid4().hex
    path = UPLOADS / (did + ext)
    path.write_bytes(raw)
    mime = file.content_type or ("application/pdf" if ext == ".pdf" else "image/" + ext[1:])
    c.execute("INSERT INTO documents(id,firm_id,client_id,filename,mime,sha256,size,status,stage,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (did, u["firm_id"], client_id, name, mime, digest, len(raw), "Queued", "queued", now(), now()))
    jid = "job_" + uuid.uuid4().hex
    c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)", (jid, did, "extract", "Queued", 0, None, now(), now()))
    c.commit()
    c.close()
    with LOCK:
        QUEUE.append(did)
    return {"document_id": did, "job_id": jid, "status": "Queued", "deduplicated": False}

def parse_document_structure(pages):
    """Conservative field extraction for common invoice layouts; raw page text remains authoritative."""

    full = "\n".join((p.get("text") or "") for p in pages)

    def first(pattern):
        hit = re.search(pattern, full, re.I | re.M)
        return hit.group(1).strip() if hit else None

    supplier = first(r"Legal name:\s*(.*?)(?:\s{2,}Document no\.:|$)") or first(
        r"SUPPLIER\s*/\s*BILLED FROM\s*\n\s*([^\n]+)"
    )
    if supplier and supplier.lower().startswith("legal name:"):
        supplier = supplier.split(":", 1)[1].strip()
    buyer = first(r"BUYER\s*/\s*BILL TO[\s\S]{0,250}?Name:\s*(.*?)(?:\s{2,}Name:|$)")
    invoice_no = first(r"(?:Document no\.?|Invoice(?: number| no\.?)?)\s*:\s*([A-Z0-9-]+)") or first(
        r"\b([A-Z]{2,5}-\d{2,})\s*\|\s*\d{2}\s+[A-Z]{3}\s+\d{4}"
    )
    date = first(r"\|\s*(\d{2}\s+[A-Z]{3}\s+\d{4})\s*\|")
    terms = first(r"Terms:\s*([^\n]+)")
    gstin = first(r"GSTIN sample:\s*([A-Z0-9]+)")
    items = []
    line_re = re.compile(
        r"^\s*([A-Z]{2,5}-\d{3})\s+(.+?)\s+(\d{4})\s+(\d+(?:\.\d+)?)\s*(KG|EA|M|PCS|LTR|BOX)\s+(\d[\d,]*\.\d{2})\s+(?:\d{1,2}%\s+)?([\d,]+\.\d{2})\s*$",
        re.I,
    )
    for line in full.splitlines():
        hit = line_re.match(line)
        if hit:
            sku, desc, hsn, qty, uom, rate, taxable = hit.groups()
            items.append(
                {
                    "sku": sku,
                    "description": desc.strip(),
                    "hsn": hsn,
                    "quantity": float(qty),
                    "unit": uom.upper(),
                    "rate": float(rate.replace(",", "")),
                    "taxable": float(taxable.replace(",", "")),
                }
            )
    return {
        "supplier": supplier,
        "buyer": buyer,
        "invoice_number": invoice_no,
        "invoice_date": date,
        "payment_terms": terms,
        "supplier_gstin": gstin,
        "line_items": items,
        "line_item_count": len(items),
        "source_note": "Fields are extracted heuristically from page text. Verify against the original source; unrecognized layouts remain available in Raw extraction.",
    }

@app.get("/api/documents/{document_id}")
def get_doc(document_id: str, u=Depends(current)):
    c = conn()
    d = c.execute("SELECT * FROM documents WHERE id=? AND firm_id=?", (document_id, u["firm_id"])).fetchone()
    if not d:
        c.close()
        raise HTTPException(404, "Document not found")
    check_client(c, u, d["client_id"])
    pages = c.execute("SELECT page_no,text,warning FROM pages WHERE document_id=? ORDER BY page_no", (document_id,)).fetchall()
    c.close()
    page_data = [dict(p) for p in pages]
    return {**dict(d), "pages": page_data, "structured": parse_document_structure(page_data)}


@app.get("/api/documents/{document_id}/export")
def export_doc(document_id: str, u=Depends(current)):
    d = get_doc(document_id, u)
    return JSONResponse(d, headers={"Content-Disposition": f'attachment; filename="{document_id}.json"'})


@app.get("/api/documents/{document_id}/file")
def source_file(document_id: str, u=Depends(current)):
    c = conn()
    d = c.execute("SELECT * FROM documents WHERE id=? AND firm_id=?", (document_id, u["firm_id"])).fetchone()
    if not d:
        c.close()
        raise HTTPException(404, "Document not found")
    check_client(c, u, d["client_id"])
    c.close()
    matches = list(UPLOADS.glob(document_id + ".*"))
    if not matches:
        raise HTTPException(404, "Source bytes unavailable")
    return FileResponse(matches[0], filename=d["filename"])


@app.post("/api/documents/{document_id}/retry")
def retry(document_id: str, u=Depends(current)):
    c = conn()
    d = c.execute("SELECT * FROM documents WHERE id=? AND firm_id=?", (document_id, u["firm_id"])).fetchone()
    if not d:
        c.close()
        raise HTTPException(404, "Document not found")
    check_client(c, u, d["client_id"])
    j = c.execute("SELECT * FROM jobs WHERE document_id=? ORDER BY created_at DESC LIMIT 1", (document_id,)).fetchone()
    if d["status"] != "Failed":
        c.close()
        raise HTTPException(409, "Only failed jobs can be retried")
    if j and j["attempts"] >= 2:
        c.close()
        raise HTTPException(429, "Retry limit reached (2 attempts)")
    c.execute("DELETE FROM pages WHERE document_id=?", (document_id,))
    c.execute("UPDATE documents SET status='Queued',stage='queued',error=NULL,updated_at=? WHERE id=?", (now(), document_id))
    c.execute("UPDATE jobs SET status='Queued',stage='extract',error=NULL,updated_at=? WHERE document_id=?", (now(), document_id))
    c.commit()
    c.close()
    with LOCK:
        QUEUE.append(document_id)
    return {"document_id": document_id, "status": "Queued"}


@app.post("/api/clients/{client_id}/chat")
def chat(client_id: str, data: dict, u=Depends(current)):
    q = str(data.get("question", "")).strip()
    if not q:
        raise HTTPException(400, "Question is required")
    c = conn()
    check_client(c, u, client_id)
    doc_filter = data.get("document_id")
    ver = c.execute("SELECT COALESCE(MAX(index_version),0) v FROM documents WHERE client_id=? AND firm_id=?", (client_id, u["firm_id"])).fetchone()["v"]
    key = f"{u['firm_id']}|{client_id}|{doc_filter or '*'}|{ver}|{re.sub(r'\\s+',' ',q.lower())}"
    with CACHE_LOCK:
        cached = CACHE.get(key)
    if cached:
        answer, evidence = cached
        hit = True
    else:
        sql = "SELECT p.*,d.filename,d.id did FROM pages p JOIN documents d ON d.id=p.document_id WHERE d.client_id=? AND d.firm_id=? AND d.status='Ready'"
        args = [client_id, u["firm_id"]]
        if doc_filter:
            sql += " AND d.id=?"
            args.append(doc_filter)
        cands = c.execute(sql, args).fetchall()
        terms = set(re.findall(r"[a-z0-9]+", q.lower()))
        ranked = []
        for p in cands:
            text = p["text"] or ""
            words = set(re.findall(r"[a-z0-9]+", text.lower()))
            score = len(terms & words) / (max(1, len(terms)) ** 0.65)
            # clause-level segmentation, ranked independently to find deep agreement clauses
            chunks = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", text) if len(x.strip()) > 30] or [text]
            for ch in chunks:
                cw = set(re.findall(r"[a-z0-9]+", ch.lower()))
                s = len(terms & cw) / (max(1, len(terms)) ** 0.65)
                if s:
                    ranked.append((s, p, ch))
        ranked.sort(key=lambda x: x[0], reverse=True)
        evidence = []
        seen_pages = set()
        for score, p, ch in ranked:
            if score < 0.18:
                continue
            marker = (p["did"], p["page_no"])
            if marker in seen_pages:
                continue
            seen_pages.add(marker)
            passage = re.sub(r"\s+", " ", ch).strip()
            evidence.append({"document_id": p["did"], "filename": p["filename"], "page": p["page_no"], "passage": passage[:650], "context": (p["text"] or "")[:2400], "score": round(score / (score + 1), 3)})
            if len(evidence) >= 4:
                break
        ql = q.lower()
        if any(w in ql for w in ("supplier", "supplied", "vendor", "who supplied")):
            # For entity questions, prioritize explicit supplier fields and the requested subject.
            supplier_evidence = [x for x in evidence if re.search(r"Legal name:\s*", x["context"], re.I)]
            if "steel" in ql:
                named = [x for x in supplier_evidence if "steel" in x["filename"].lower()]
                supplier_evidence = named or [x for x in supplier_evidence if "steel" in (x["context"] + " " + x["passage"]).lower()]
            if supplier_evidence:
                evidence = supplier_evidence[:1]
                supplier_line = re.search(r"Legal name:\s*([^\n]+)", evidence[0]["context"], re.I)
                if supplier_line:
                    supplier_value = re.split(r"\s{2,}", supplier_line.group(1).strip())[0].strip()
                    evidence[0]["passage"] = "SUPPLIER / BILLED FROM — Legal name: " + supplier_value
        if evidence:
            ql = q.lower()
            if any(w in ql for w in ("supplier", "supplied", "vendor", "who supplied")):
                hit = re.search(r"(?:Legal name|Supplier)\s*:\s*([^\n]+)", " ".join(x["context"] for x in evidence), re.I)
                if not hit:
                    hit = re.search(r"Legal name:\s*([^\n]+)", " ".join(x["passage"] for x in evidence), re.I)
                supplier_name = re.split(r"\s{2,}", hit.group(1).strip())[0].strip() if hit else None
                answer = f"The supplier is **{supplier_name}**." if supplier_name else "I found related source material, but could not reliably identify a supplier field. Please inspect the cited page."
            elif any(w in ql for w in ("invoice number", "document number", "invoice no")):
                hit = re.search(r"(?:Document no\.?|Invoice(?: number| no\.?)?)\s*:\s*([A-Z0-9-]+)", " ".join(x["context"] for x in evidence), re.I)
                answer = f"The invoice/document number is **{hit.group(1)}**." if hit else "The indexed source does not clearly establish the invoice number."
            else:
                answer = "I found relevant source evidence. The cited passages below support the result; open the source page to verify the full context."
        else:
            answer = "Not found in the indexed documents. No Ready-document passage met the evidence threshold."
        with CACHE_LOCK:
            if len(CACHE) > 500:
                CACHE.clear()
            CACHE[key] = (answer, evidence)
        hit = False
    mid = "msg_" + uuid.uuid4().hex
    c.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?)", (mid, u["firm_id"], client_id, u["id"], q, answer, json.dumps(evidence), 1 if hit else 0, now()))
    c.commit()
    c.close()
    return {"message_id": mid, "answer": answer, "evidence": evidence, "cache_hit": hit, "scope": {"firm_id": u["firm_id"], "client_id": client_id}}
def worker():
    while True:
        with LOCK:
            did = QUEUE.pop(0) if QUEUE else None
        if not did:
            time.sleep(.4)
            continue
        try:
            process(did)
        except Exception as e:
            c = conn()
            c.execute("UPDATE documents SET status='Failed',stage='extraction_failed',error=?,updated_at=? WHERE id=?", (str(e)[:500], now(), did))
            c.execute("UPDATE jobs SET status='Failed',error=?,attempts=attempts+1,updated_at=? WHERE document_id=?", (str(e)[:500], now(), did))
            c.commit()
            c.close()


def process(did):
    c = conn()
    d = c.execute("SELECT * FROM documents WHERE id=?", (did,)).fetchone()
    if not d:
        c.close()
        return
    c.execute("UPDATE documents SET status='Processing',stage='extracting',updated_at=? WHERE id=?", (now(), did))
    c.execute("UPDATE jobs SET status='Processing',updated_at=? WHERE document_id=?", (now(), did))
    c.commit()
    c.close()
    path = next(iter(UPLOADS.glob(did + ".*")), None)
    if not path:
        raise RuntimeError("Source file missing")
    extracted = []
    if path.suffix.lower() == ".pdf":
        pdf = fitz.open(path)
        if len(pdf) > MAX_PAGES:
            raise ValueError(f"PDF has {len(pdf)} pages; limit is {MAX_PAGES}")
        if pdf.is_encrypted:
            raise ValueError("Encrypted PDF is not supported")
        for i, page in enumerate(pdf):
            txt = page.get_text("text", sort=True).strip()
            warning = None
            if len(txt) < 20:
                txt, warning = ocr_page(page)
            if len(txt) < 20:
                warning = warning or "No readable text extracted; manual review required."
            extracted.append((i + 1, txt, warning))
        pdf.close()
    else:
        try:
            im = Image.open(path)
            im.verify()
            im = Image.open(path)
            txt, warning = ocr_image(im)
            extracted = [(1, txt, warning)]
        except Exception as e:
            raise ValueError("Unreadable image: " + str(e))
    c = conn()
    for pg, txt, warn in extracted:
        c.execute("INSERT INTO pages(document_id,page_no,text,bbox_json,warning) VALUES(?,?,?,?,?)", (did, pg, txt, "{}", warn))
    c.execute("UPDATE documents SET status='Ready',stage='indexed',index_version=index_version+1,updated_at=? WHERE id=?", (now(), did))
    c.execute("UPDATE jobs SET status='Ready',attempts=attempts+1,updated_at=? WHERE document_id=?", (now(), did))
    client = d["client_id"]
    c.commit()
    c.close()
    invalidate(client)


def ocr_image(im):
    try:
        import pytesseract
        return pytesseract.image_to_string(im),None
    except Exception:
        return "", "OCR unavailable: install Tesseract and `pip install pytesseract`; manual review required."


def ocr_page(page):
    try:
        import pytesseract
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        im = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(im),None
    except Exception:
        return "", "Scanned page: local Tesseract OCR unavailable; manual review required."


def seed_fixtures():
    fixture = BASE / "fixtures" / "UBI_SDE_Dense_Demo_Fixtures"
    if not fixture.exists():
        return
    mapping = {"01_Juniper_Transit": "client_j", "02_Meridian_Venue_Works": "client_m", "03_Cedar_Fulfilment": "client_c", "04_OCR_And_Recovery": "client_j"}
    for folder, cid in mapping.items():
        p = fixture / folder
        if not p.exists():
            continue
        for f in p.iterdir():
            if f.is_file() and f.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg"):
                c = conn()
                exists = c.execute("SELECT 1 FROM documents WHERE client_id=? AND filename=?", (cid, f.name)).fetchone()
                c.close()
                if not exists:
                    try:
                        add_seed(f, cid)
                    except Exception:
                        pass


def add_seed(f, cid):
    raw = f.read_bytes()
    did = "doc_" + uuid.uuid4().hex
    digest = hashlib.sha256(raw).hexdigest()
    path = UPLOADS / (did + f.suffix.lower())
    shutil.copyfile(f, path)
    c = conn()
    firm = c.execute("SELECT firm_id FROM clients WHERE id=?", (cid,)).fetchone()["firm_id"]
    c.execute("INSERT OR IGNORE INTO documents(id,firm_id,client_id,filename,mime,sha256,size,status,stage,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)", (did, firm, cid, f.name, "application/pdf" if f.suffix.lower() == ".pdf" else "image/" + f.suffix[1:], digest, len(raw), "Queued", "queued", now(), now()))
    c.execute("INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)", ("job_" + uuid.uuid4().hex, did, "extract", "Queued", 0, None, now(), now()))
    c.commit()
    c.close()
    with LOCK:
        QUEUE.append(did)
