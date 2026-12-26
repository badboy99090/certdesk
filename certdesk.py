#!/usr/bin/env python3
"""CertDesk — AU product certification, IP and install-compliance tracker.

Licence: MIT — see LICENSE.

GUI: http://127.0.0.1:9381    CLI: certdesk.py serve|status|expiring|selftest
Design: see DESIGN.md. Rules knowledge base: rules/*.yaml (one file per framework).
"""
import hashlib
import html
import json
import sqlite3
import subprocess
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from flask import Flask, abort, g, has_request_context, jsonify, render_template, request, send_file

BASE = Path(__file__).resolve().parent
RULES_DIR = BASE / "rules"
DATA = BASE / "data"
VAULT = BASE / "vault"
DB_PATH = DATA / "certdesk.db"
CONFIG_PATH = DATA / "config.json"
PORT = 9381

PROFILE_FIELDS = {
    # field: (label, type, choices-or-None)
    "product_type": ("Product type", "choice", ["manufactured", "imported", "installed_only"]),
    "electronic": ("Contains electronic circuit", "bool", None),
    "mains_230v": ("Direct 230 V mains connection", "bool", None),
    "dc_above_selv": ("DC rails above SELV (>50 VAC / >120 VDC ripple-free)", "bool", None),
    "transmitters": ("Contains radio transmitter (Wi-Fi/BLE/LoRa/RF)", "bool", None),
    "li_ion": ("Contains lithium-ion cells/pack", "bool", None),
    "button_cell": ("Contains or ships button/coin cells", "bool", None),
    "ships_adapter": ("Ships with 230 V wall adapter", "bool", None),
    "connectable": ("Network/internet connectable product", "bool", None),
    "collects_personal_data": ("App/product collects personal data", "bool", None),
    "sold_consumers": ("Sold to consumers (not trade-only)", "bool", None),
    "installed_by_us": ("Installed by us", "bool", None),
    "vessel_install": ("Installed on vessels", "bool", None),
    "vhf_radio": ("VHF radio part of install", "bool", None),
    "has_default_passwords": ("Firmware ships default/universal passwords", "bool", None),
}
RF_BANDS = ["wifi_2g4", "ble", "ism_915", "other"]

# ---------------------------------------------------------------- config

def load_config():
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {"company": "", "supplier_code": ""}


def save_config(cfg):
    DATA.mkdir(exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))

# ---------------------------------------------------------------- rules engine

def load_rules():
    rules = []
    for f in sorted(RULES_DIR.glob("*.yaml")):
        r = yaml.safe_load(f.read_text())
        r["_file"] = f.name
        rules.append(r)
    return rules


def eval_cond(value, cond):
    if isinstance(cond, dict):
        op, val = next(iter(cond.items()))
        ops = {
            "eq": lambda: value == val,
            "ne": lambda: value != val,
            "in": lambda: value in val,
            "not_in": lambda: value not in val,
            "exists": lambda: value is not None,
            "true": lambda: bool(value),
            "false": lambda: not value,
        }
        return ops[op]()
    return value == cond


def eval_pred(profile, pred):
    if "any" in pred:
        return any(eval_pred(profile, p) for p in pred["any"])
    if "all" in pred:
        return all(eval_pred(profile, p) for p in pred["all"])
    return all(eval_cond(profile.get(k), c) for k, c in pred.items())


def rule_applies(rule, profile):
    return all(eval_pred(profile, p) for p in rule.get("applies_when", []))


def rule_obligations(rule, profile):
    """Obligations of a rule that apply to this profile (obligation-level conditions)."""
    out = []
    for o in rule.get("obligations", []):
        if all(eval_pred(profile, p) for p in o.get("applies_when", [])):
            out.append(o)
    return out

# ---------------------------------------------------------------- database

SCHEMA = """
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY, name TEXT, model TEXT, hw_rev TEXT,
  status TEXT DEFAULT 'draft', demo INTEGER DEFAULT 0,
  profile_json TEXT NOT NULL, created TEXT DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS obligations(
  id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL,
  rule_file TEXT, rule_id TEXT, framework TEXT,
  what TEXT, evidence TEXT, fee TEXT, notes TEXT, verify INTEGER DEFAULT 0,
  status TEXT DEFAULT 'open',   -- open|in_progress|compliant|not_applicable
  due TEXT, expiry TEXT,
  FOREIGN KEY(product_id) REFERENCES products(id)
);
CREATE TABLE IF NOT EXISTS evidence(
  id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL, obligation_id INTEGER,
  filename TEXT, path TEXT, sha256 TEXT, issued TEXT, expires TEXT,
  note TEXT, uploaded TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS ip_items(
  id INTEGER PRIMARY KEY,
  type TEXT,  -- disclosure|provisional|pct|standard|design|trademark
  title TEXT, reference_no TEXT,
  priority_date TEXT, filed_date TEXT, stage TEXT,
  annuity_due TEXT, next_deadline TEXT, next_deadline_label TEXT,
  notes TEXT
);
CREATE TABLE IF NOT EXISTS installs(
  id INTEGER PRIMARY KEY, client TEXT, site TEXT, vessel TEXT,
  product_id INTEGER, install_date TEXT,
  checklist_json TEXT DEFAULT '{}', sheet_json TEXT DEFAULT '{}',
  result TEXT DEFAULT 'in_progress', notes TEXT
);
CREATE TABLE IF NOT EXISTS licences(
  id INTEGER PRIMARY KEY, kind TEXT, holder TEXT, number TEXT,
  expires TEXT, notes TEXT
);
CREATE TABLE IF NOT EXISTS watch_stamps(
  rule_file TEXT PRIMARY KEY, checked_at TEXT, note TEXT
);
"""


def db():
    if has_request_context() and "certdesk_db" in g:
        return g.certdesk_db
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    if has_request_context():
        g.certdesk_db = conn
    return conn


def init_db():
    DATA.mkdir(exist_ok=True)
    VAULT.mkdir(exist_ok=True)
    conn = db()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()

# ---------------------------------------------------------------- obligations expansion

def expand_obligations(conn, product_id):
    """Re-run rules against stored profile; upsert obligation rows.
    Removed obligations become 'not_applicable' (audit trail kept)."""
    prod = conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
    profile = json.loads(prod["profile_json"])
    wanted = {}  # (rule_file, rule_id) -> obligation dict
    for rule in load_rules():
        if not rule_applies(rule, profile):
            continue
        for o in rule_obligations(rule, profile):
            wanted[(rule["_file"], o["id"])] = (rule, o)

    existing = {  # (rule_file, rule_id) -> (row_id, status)
        (r["rule_file"], r["rule_id"]): (r["id"], r["status"], r["due"], r["expiry"])
        for r in conn.execute("SELECT * FROM obligations WHERE product_id=?", (product_id,))
    }

    for key, (rule, o) in wanted.items():
        if key in existing:
            # refresh descriptive text, keep status/dates
            conn.execute(
                "UPDATE obligations SET framework=?, what=?, evidence=?, fee=?, notes=?, verify=? WHERE id=?",
                (rule["framework"], o.get("what", ""), o.get("evidence", ""),
                 o.get("fee", ""), o.get("notes", ""), int(bool(o.get("verify"))), existing[key][0]),
            )
        else:
            conn.execute(
                "INSERT INTO obligations(product_id, rule_file, rule_id, framework, what, evidence, fee, notes, verify)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (product_id, key[0], key[1], rule["framework"], o.get("what", ""),
                 o.get("evidence", ""), o.get("fee", ""), o.get("notes", ""), int(bool(o.get("verify")))),
            )
    for key, entry in existing.items():
        row_id, status = entry[0], entry[1]
        if key not in wanted and status != "not_applicable":
            conn.execute("UPDATE obligations SET status='not_applicable' WHERE id=?", (row_id,))
    conn.commit()

# ---------------------------------------------------------------- deadlines

def add_months(d, months):
    month = d.month - 1 + months
    year = d.year + month // 12
    month = month % 12 + 1
    day = min(d.day, [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
                      31, 30, 31, 30, 31, 31, 30, 31, 30, 31][month - 1])
    return date(year, month, day)


def parse_date(s):
    return date.fromisoformat(s) if s else None


def ip_computed_deadlines(item):
    """Statutory clocks derived from priority/filing dates."""
    out = []
    p = parse_date(item["priority_date"])
    t = item["type"]
    if p:
        if t in ("provisional", "disclosure"):
            out.append((add_months(p, 12), "File complete application or PCT (12-month priority window)"))
        if t == "pct":
            out.append((add_months(p, 30), "PCT national phase entry (~30 months from priority)"))
    if t == "design" and item["filed_date"]:
        f = parse_date(item["filed_date"])
        out.append((add_months(f, 60), "Design registration renewal (5 years + optional 5)"))
    if item["annuity_due"]:
        out.append((parse_date(item["annuity_due"]), "Patent annuity fee due"))
    if item["next_deadline"]:
        out.append((parse_date(item["next_deadline"]), item["next_deadline_label"] or "Manual deadline"))
    return [d for d in out if d[0]]


def all_deadlines(conn, horizon_days=90):
    """Union of every dated thing: obligations due/expiry, evidence expiry, licences, IP clocks."""
    today = date.today()
    items = []

    def add(d, label, kind, ref):
        if d is not None and -3650 <= (d - today).days <= horizon_days:
            items.append({"date": d.isoformat(), "days": (d - today).days,
                          "label": label, "kind": kind, "ref": ref})

    for r in conn.execute("SELECT o.*, p.name FROM obligations o JOIN products p ON p.id=o.product_id"):
        add(parse_date(r["due"]), f"{r['name']}: {r['what'][:60]} ({r['rule_id']})", "obligation", r["id"])
        if r["status"] == "compliant":
            add(parse_date(r["expiry"]), f"{r['name']}: renewal/expiry ({r['rule_id']})", "obligation-renewal", r["id"])
    for r in conn.execute("SELECT e.*, p.name FROM evidence e JOIN products p ON p.id=e.product_id"):
        add(parse_date(r["expires"]), f"{r['name']}: evidence expires ({r['filename']})", "evidence", r["id"])
    for r in conn.execute("SELECT * FROM licences"):
        add(parse_date(r["expires"]), f"Licence {r['kind']} {r['number']} expires", "licence", r["id"])
    for r in conn.execute("SELECT * FROM ip_items"):
        for d, label in ip_computed_deadlines(dict(r)):
            add(d, f"IP [{r['type']}] {r['title']}: {label}", "ip", r["id"])
    items.sort(key=lambda x: x["date"])
    return items

# ---------------------------------------------------------------- matrix + label

def matrix(conn):
    """products x frameworks cell status: green/amber/red/grey."""
    rules = load_rules()
    frameworks = [r["framework"] for r in rules]
    out = {}
    for p in conn.execute("SELECT * FROM products"):
        profile = json.loads(p["profile_json"])
        row = {}
        for rule in rules:
            if not rule_applies(rule, profile):
                row[rule["framework"]] = "grey"
                continue
            obs = conn.execute(
                "SELECT * FROM obligations WHERE product_id=? AND rule_file=?",
                (p["id"], rule["_file"]),
            ).fetchall()
            today = date.today()
            statuses = []
            for o in obs:
                s = o["status"]
                exp = parse_date(o["expiry"]) if o["expiry"] else None
                if s == "compliant" and exp is not None and exp < today:
                    s = "expired"
                statuses.append(s)
            if not statuses or all(s in ("not_applicable",) for s in statuses):
                row[rule["framework"]] = "grey"
            elif any(s in ("expired",) for s in statuses):
                row[rule["framework"]] = "red"
            elif any(s in ("open", "in_progress") for s in statuses):
                row[rule["framework"]] = "amber"
            else:
                row[rule["framework"]] = "green"
        out[p["id"]] = row
    return {"frameworks": frameworks, "cells": out}


def rcm_label_svg(name, model, supplier_code):
    """Print-layout label. Uses official ACMA artwork from vault/brand/rcm-official.svg
    if present, else a placeholder triangle - swap before production."""
    official = VAULT / "brand" / "rcm-official.svg"
    mark = ""
    if official.exists():
        mark = official.read_text()
    else:
        mark = ('<path d="M8 34 L20 12 L32 34 Z" fill="none" stroke="currentColor" stroke-width="2.4"/>'
                '<text x="20" y="31" font-size="7.5" font-weight="700" text-anchor="middle" '
                'font-family="Arial" fill="currentColor">RCM</text>')
    safe_name = html.escape(str(name), quote=True)
    safe_model = html.escape(str(model), quote=True)
    code = html.escape(str(supplier_code or "N########"), quote=True)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="200" height="76" viewBox="0 0 200 76">
<rect x="0.5" y="0.5" width="199" height="75" fill="white" stroke="#999"/>
<g transform="translate(6,6) scale(1.1)" color="#000">{mark}</g>
<text x="52" y="26" font-size="13" font-weight="700" font-family="Arial" fill="#000">{safe_name}</text>
<text x="52" y="44" font-size="11" font-family="Arial" fill="#000">{safe_model}</text>
<text x="52" y="62" font-size="11" font-family="monospace" fill="#000">{code}</text>
</svg>'''

# ---------------------------------------------------------------- flask app

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024


@app.teardown_appcontext
def close_request_db(_error=None):
    """Close the request-scoped SQLite handle deterministically."""
    conn = g.pop("certdesk_db", None)
    if conn is not None:
        conn.close()


@app.before_request
def enforce_local_request_boundary():
    """Keep local compliance records same-origin and reject malformed writes."""
    hostname = urlsplit(f"//{request.host}").hostname
    if hostname not in {"127.0.0.1", "localhost", "::1"}:
        abort(400)

    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return None
    if request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
        abort(403)

    origin = request.headers.get("Origin")
    if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
        abort(403)

    if request.method in {"POST", "PUT", "PATCH"} and not request.path.endswith("/evidence"):
        if not request.is_json:
            abort(415)
        if not isinstance(request.get_json(silent=True), dict):
            abort(400)
    return None


@app.after_request
def add_browser_boundary_headers(response):
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
    )
    return response


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/state")
def api_state():
    conn = db()
    cfg = load_config()
    products = [dict(r) for r in conn.execute("SELECT * FROM products ORDER BY name")]
    m = matrix(conn)
    for p in products:
        p["profile"] = json.loads(p.pop("profile_json"))
    return jsonify({
        "config": cfg,
        "products": products,
        "matrix": m,
        "deadlines": all_deadlines(conn),
        "profile_fields": {k: {"label": v[0], "type": v[1], "choices": v[2]} for k, v in PROFILE_FIELDS.items()},
        "rf_bands": RF_BANDS,
    })


@app.post("/api/products")
def api_product_create():
    conn = db()
    body = request.get_json(force=True)
    profile = {k: body.get(k) for k in PROFILE_FIELDS}
    profile["rf_bands"] = body.get("rf_bands", [])
    cur = conn.execute(
        "INSERT INTO products(name, model, hw_rev, status, profile_json) VALUES(?,?,?,?,?)",
        (body.get("name", ""), body.get("model", ""), body.get("hw_rev", ""),
         body.get("status", "draft"), json.dumps(profile)),
    )
    conn.commit()
    expand_obligations(conn, cur.lastrowid)
    return jsonify({"id": cur.lastrowid})


@app.get("/api/products/<int:pid>")
def api_product_get(pid):
    conn = db()
    p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    prod = dict(p)
    prod["profile"] = json.loads(prod.pop("profile_json"))
    obs = [dict(r) for r in conn.execute(
        "SELECT * FROM obligations WHERE product_id=? AND status != 'not_applicable' ORDER BY framework, rule_id", (pid,))]
    na = conn.execute("SELECT COUNT(*) c FROM obligations WHERE product_id=? AND status='not_applicable'", (pid,)).fetchone()["c"]
    ev = [dict(r) for r in conn.execute("SELECT * FROM evidence WHERE product_id=? ORDER BY uploaded DESC", (pid,))]
    return jsonify({"product": prod, "obligations": obs, "not_applicable_count": na, "evidence": ev})


@app.post("/api/products/<int:pid>")
def api_product_update(pid):
    conn = db()
    body = request.get_json(force=True)
    p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    if "profile" in body or any(k in body for k in PROFILE_FIELDS):
        profile = json.loads(p["profile_json"])
        for k in list(PROFILE_FIELDS) + ["rf_bands"]:
            if k in body:
                profile[k] = body[k]
        conn.execute("UPDATE products SET profile_json=? WHERE id=?", (json.dumps(profile), pid))
        expand_obligations(conn, pid)
    for col in ("name", "model", "hw_rev", "status"):
        if col in body:
            conn.execute(f"UPDATE products SET {col}=? WHERE id=?", (body[col], pid))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/products/<int:pid>")
def api_product_delete(pid):
    conn = db()
    conn.execute("DELETE FROM evidence WHERE product_id=?", (pid,))
    conn.execute("DELETE FROM obligations WHERE product_id=?", (pid,))
    conn.execute("DELETE FROM products WHERE id=?", (pid,))
    conn.commit()
    return jsonify({"ok": True})


@app.post("/api/obligations/<int:oid>")
def api_obligation_update(oid):
    conn = db()
    body = request.get_json(force=True)
    cols = [c for c in ("status", "due", "expiry") if c in body]
    if cols:
        conn.execute(
            f"UPDATE obligations SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
            [body[c] for c in cols] + [oid],
        )
        conn.commit()
    return jsonify({"ok": True})


@app.post("/api/products/<int:pid>/evidence")
def api_evidence_upload(pid):
    conn = db()
    f = request.files.get("file")
    if not f:
        abort(400)
    obligation_id = request.form.get("obligation_id") or None
    h = hashlib.sha256()
    chunk = 1024 * 64
    while True:
        b = f.stream.read(chunk)
        if not b:
            break
        h.update(b)
    sha = h.hexdigest()
    fname = Path(f.filename or "evidence").name
    dest = VAULT / str(pid)
    dest.mkdir(parents=True, exist_ok=True)
    stored = dest / f"{sha[:12]}_{fname}"
    f.stream.seek(0)
    stored.write_bytes(f.stream.read())
    conn.execute(
        "INSERT INTO evidence(product_id, obligation_id, filename, path, sha256, issued, expires, note)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (pid, obligation_id, fname, str(stored.relative_to(BASE)), sha,
         request.form.get("issued") or None, request.form.get("expires") or None,
         request.form.get("note") or None),
    )
    conn.commit()
    return jsonify({"ok": True, "sha256": sha})


@app.get("/api/evidence/<int:eid>/file")
def api_evidence_file(eid):
    conn = db()
    r = conn.execute("SELECT * FROM evidence WHERE id=?", (eid,)).fetchone()
    if not r:
        abort(404)
    return send_file(BASE / r["path"], as_attachment=True, download_name=r["filename"])


@app.get("/product/<int:pid>/label.svg")
def api_label(pid):
    conn = db()
    p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    svg = rcm_label_svg(p["name"], p["model"] + (f" rev {p['hw_rev']}" if p["hw_rev"] else ""),
                        load_config().get("supplier_code", ""))
    return svg, 200, {"Content-Type": "image/svg+xml"}


@app.get("/product/<int:pid>/dossier")
def api_dossier(pid):
    conn = db()
    p = conn.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
    if not p:
        abort(404)
    prod = dict(p)
    prod["profile"] = json.loads(prod["profile_json"])
    obs = [dict(r) for r in conn.execute(
        "SELECT * FROM obligations WHERE product_id=? ORDER BY framework, rule_id", (pid,))]
    ev = {}
    for r in conn.execute("SELECT * FROM evidence WHERE product_id=?", (pid,)):
        ev.setdefault(r["obligation_id"], []).append(dict(r))
    return render_template("dossier.html", product=prod, obligations=obs,
                           evidence=ev, config=load_config(), today=date.today().isoformat())

# ---- IP

@app.get("/api/ip")
def api_ip():
    conn = db()
    items = [dict(r) for r in conn.execute("SELECT * FROM ip_items ORDER BY priority_date DESC")]
    for it in items:
        it["computed"] = [{"date": d.isoformat(), "label": l} for d, l in ip_computed_deadlines(it)]
    return jsonify({"items": items})


@app.post("/api/ip")
def api_ip_create():
    conn = db()
    b = request.get_json(force=True)
    cur = conn.execute(
        "INSERT INTO ip_items(type,title,reference_no,priority_date,filed_date,stage,annuity_due,"
        "next_deadline,next_deadline_label,notes) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (b.get("type", "disclosure"), b.get("title", ""), b.get("reference_no"),
         b.get("priority_date"), b.get("filed_date"), b.get("stage"),
         b.get("annuity_due"), b.get("next_deadline"), b.get("next_deadline_label"), b.get("notes")),
    )
    conn.commit()
    return jsonify({"id": cur.lastrowid})


@app.post("/api/ip/<int:iid>")
def api_ip_update(iid):
    conn = db()
    b = request.get_json(force=True)
    cols = [c for c in ("type", "title", "reference_no", "priority_date", "filed_date", "stage",
                        "annuity_due", "next_deadline", "next_deadline_label", "notes") if c in b]
    if cols:
        conn.execute(f"UPDATE ip_items SET {', '.join(f'{c}=?' for c in cols)} WHERE id=?",
                     [b[c] for c in cols] + [iid])
        conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/ip/<int:iid>")
def api_ip_delete(iid):
    conn = db()
    conn.execute("DELETE FROM ip_items WHERE id=?", (iid,))
    conn.commit()
    return jsonify({"ok": True})

# ---- installs

CHECKLIST_TEMPLATE = [
    ("Cable sizing correct for load and run length (marine-grade cable)", False),
    ("Overcurrent protection fitted at source, correct rating", False),
    ("Batteries: secured, ventilated, terminals insulated, location per 3004", False),
    ("DC negative bus / bonding continuity verified", False),
    ("Power and data cables segregated; drip loops and chafe protection", False),
    ("Fuses and terminals accessible and labelled", False),
    ("Voltage drop within limits on critical loads (3% critical / 10% max)", False),
    ("Water ingress measures at deck penetrations and connections", False),
    ("Post-install function test: all channels, comms, alarms", False),
]
SHEET_SECTIONS = ["dead", "bump", "live", "limits", "nameplate", "handover"]
SHEET_LABELS = {
    "dead": "Dead checks (no power): insulation, continuity, fusing verified before first energisation",
    "bump": "Bump: power-on, no-load currents within spec, comms up, no faults",
    "live": "Live: full functional test, all inputs/outputs exercised",
    "limits": "Limits: sensor ranges, alarm setpoints verified against design",
    "nameplate": "Nameplate: serial, model, RCM label applied, asset register entry",
    "handover": "Handover: docs + spares given, client walkthrough, sign-off",
}


@app.get("/api/installs")
def api_installs():
    conn = db()
    items = [dict(r) for r in conn.execute(
        "SELECT i.*, p.name product_name FROM installs i LEFT JOIN products p ON p.id=i.product_id"
        " ORDER BY i.install_date DESC")]
    for it in items:
        it["checklist"] = json.loads(it.pop("checklist_json") or "{}")
        it["sheet"] = json.loads(it.pop("sheet_json") or "{}")
    return jsonify({"items": items, "checklist_template": CHECKLIST_TEMPLATE,
                    "sheet_sections": SHEET_SECTIONS, "sheet_labels": SHEET_LABELS})


@app.post("/api/installs")
def api_install_create():
    conn = db()
    b = request.get_json(force=True)
    cur = conn.execute(
        "INSERT INTO installs(client, site, vessel, product_id, install_date, notes)"
        " VALUES(?,?,?,?,?,?)",
        (b.get("client", ""), b.get("site", ""), b.get("vessel"), b.get("product_id"),
         b.get("install_date") or date.today().isoformat(), b.get("notes")),
    )
    conn.commit()
    return jsonify({"id": cur.lastrowid})


@app.post("/api/installs/<int:iid>")
def api_install_update(iid):
    conn = db()
    b = request.get_json(force=True)
    if "checklist" in b:
        conn.execute("UPDATE installs SET checklist_json=? WHERE id=?", (json.dumps(b["checklist"]), iid))
    if "sheet" in b:
        conn.execute("UPDATE installs SET sheet_json=? WHERE id=?", (json.dumps(b["sheet"]), iid))
    if "result" in b:
        conn.execute("UPDATE installs SET result=? WHERE id=?", (b["result"], iid))
    for col in ("client", "site", "vessel", "notes"):
        if col in b:
            conn.execute(f"UPDATE installs SET {col}=? WHERE id=?", (b[col], iid))
    conn.commit()
    return jsonify({"ok": True})


@app.delete("/api/installs/<int:iid>")
def api_install_delete(iid):
    conn = db()
    conn.execute("DELETE FROM installs WHERE id=?", (iid,))
    conn.commit()
    return jsonify({"ok": True})


@app.get("/installs/<int:iid>/edit")
def api_install_edit(iid):
    conn = db()
    r = conn.execute(
        "SELECT i.*, p.name product_name, p.model product_model FROM installs i"
        " LEFT JOIN products p ON p.id=i.product_id WHERE i.id=?", (iid,)).fetchone()
    if not r:
        abort(404)
    it = dict(r)
    checklist = json.loads(it.pop("checklist_json") or "{}")
    sheet = json.loads(it.pop("sheet_json") or "{}")
    return render_template("edit_install.html", install=it, checklist=checklist, sheet=sheet,
                           sheet_sections=SHEET_SECTIONS, sheet_labels=SHEET_LABELS,
                           checklist_template=CHECKLIST_TEMPLATE)


@app.get("/installs/<int:iid>/sheet")
def api_install_sheet(iid):
    conn = db()
    r = conn.execute(
        "SELECT i.*, p.name product_name, p.model product_model FROM installs i"
        " LEFT JOIN products p ON p.id=i.product_id WHERE i.id=?", (iid,)).fetchone()
    if not r:
        abort(404)
    it = dict(r)
    checklist = json.loads(it.pop("checklist_json") or "{}")
    sheet = json.loads(it.pop("sheet_json") or "{}")
    return render_template("sheet.html", install=it, checklist=checklist, sheet=sheet,
                           sheet_sections=SHEET_SECTIONS, sheet_labels=SHEET_LABELS,
                           checklist_template=CHECKLIST_TEMPLATE, today=date.today().isoformat())

# ---- licences / watch / settings

@app.get("/api/licences")
def api_licences():
    conn = db()
    return jsonify({"items": [dict(r) for r in conn.execute("SELECT * FROM licences ORDER BY expires")]})


@app.post("/api/licences")
def api_licence_create():
    conn = db()
    b = request.get_json(force=True)
    cur = conn.execute("INSERT INTO licences(kind,holder,number,expires,notes) VALUES(?,?,?,?,?)",
                       (b.get("kind", ""), b.get("holder", ""), b.get("number", ""),
                        b.get("expires"), b.get("notes")))
    conn.commit()
    return jsonify({"id": cur.lastrowid})


@app.delete("/api/licences/<int:lid>")
def api_licence_delete(lid):
    conn = db()
    conn.execute("DELETE FROM licences WHERE id=?", (lid,))
    conn.commit()
    return jsonify({"ok": True})


@app.get("/api/watch")
def api_watch():
    conn = db()
    stamps = {r["rule_file"]: dict(r) for r in conn.execute("SELECT * FROM watch_stamps")}
    rows = []
    for rule in load_rules():
        rows.append({"rule_file": rule["_file"], "framework": rule["framework"],
                     "version": rule.get("version", ""), "source": rule.get("source", ""),
                     "stamp": stamps.get(rule["_file"])})
    return jsonify({"items": rows})


@app.post("/api/watch/<path:rule_file>")
def api_watch_stamp(rule_file):
    conn = db()
    b = request.get_json(force=True)
    conn.execute(
        "INSERT INTO watch_stamps(rule_file, checked_at, note) VALUES(?,?,?)"
        " ON CONFLICT(rule_file) DO UPDATE SET checked_at=excluded.checked_at, note=excluded.note",
        (rule_file, date.today().isoformat(), b.get("note", "")),
    )
    conn.commit()
    return jsonify({"ok": True})


@app.post("/api/config")
def api_config():
    cfg = load_config()
    cfg.update(request.get_json(force=True))
    save_config(cfg)
    return jsonify({"ok": True})

# ---------------------------------------------------------------- CLI

def cli_status():
    conn = db()
    m = matrix(conn)
    prods = list(conn.execute("SELECT * FROM products ORDER BY name"))
    print(f"{'PRODUCT':32} " + " ".join(f"{f[:10]:>10}" for f in m["frameworks"]))
    for p in prods:
        cells = m["cells"][p["id"]]
        print(f"{(p['name'] + ' ' + p['model'])[:32]:32} " +
              " ".join(f"{ {'green':'OK','amber':'TODO','red':'LATE','grey':'-'}[cells[f]]:>10}"
                       for f in m["frameworks"]))
    dl = all_deadlines(conn)
    print(f"\nDeadlines within 90 days / overdue: {len(dl)}")
    for d in dl[:20]:
        print(f"  {d['date']} ({d['days']:+4d}d) [{d['kind']:18}] {d['label']}")


def cli_expiring(notify=True):
    init_db()
    conn = db()
    dl = all_deadlines(conn, horizon_days=30)
    overdue = [d for d in dl if d["days"] <= 0]
    lines = [f"CertDesk: {len(dl)} deadlines within 30 days, {len(overdue)} overdue"]
    for d in dl:
        lines.append(f"  {d['date']} ({d['days']:+d}d) {d['label']}")
    print("\n".join(lines))
    if notify and dl:
        try:
            subprocess.run(["notify-send", "-u", "critical" if overdue else "normal",
                            lines[0], "\n".join(lines[1:6])], timeout=10, check=False)
        except Exception:
            pass  # no display on the timer path - dashboard still shows it
    log = DATA / "alerts.log"
    log.write_text("\n".join(lines) + "\n")


DEMO_PROFILE = {
    "product_type": "manufactured", "electronic": True, "mains_230v": False,
    "dc_above_selv": False, "transmitters": True, "rf_bands": ["wifi_2g4", "ble"],
    "li_ion": True, "button_cell": True, "ships_adapter": False, "connectable": True,
    "collects_personal_data": False, "sold_consumers": True, "installed_by_us": True,
    "vessel_install": True, "vhf_radio": False, "has_default_passwords": False,
}


def seed_demo():
    conn = db()
    if conn.execute("SELECT COUNT(*) c FROM products WHERE demo=1").fetchone()["c"]:
        return
    cur = conn.execute(
        "INSERT INTO products(name, model, hw_rev, status, demo, profile_json)"
        " VALUES('Example 12 V hub (DEMO example)','EX-HUB-B','B1','draft',1,?)",
        (json.dumps(DEMO_PROFILE),),
    )
    conn.commit()
    expand_obligations(conn, cur.lastrowid)


def cli_selftest():
    """One runnable check: rules load, applicability on known profiles, expansion, label, clocks."""
    rules = load_rules()
    assert len(rules) == 11, f"expected 11 rule files, got {len(rules)}"
    fw = {r["framework"] for r in rules}

    # Example-hub profile (DESIGN.md section 6)
    fired = {r["framework"] for r in rules if rule_applies(r, DEMO_PROFILE)}
    expect = {"ACMA EMC (RCM)", "ACMA Radiocommunications (RCM)", "Button/coin battery mandatory standard",
              "Lithium battery transport (UN 38.3)", "Cyber Security Act 2024 (connectable products)",
              "ACL + ACCC product safety", "Labelling and origin", "Installation compliance (marine/general)"}
    assert fired == expect, f"example-hub fired mismatch:\n extra={fired - expect}\n missing={expect - fired}"
    # default-password obligation only fires when flag set
    cyber = next(r for r in rules if r["framework"].startswith("Cyber"))
    assert not any(o["id"] == "no-default-passwords" for o in rule_obligations(cyber, DEMO_PROFILE))
    assert any(o["id"] == "no-default-passwords"
               for o in rule_obligations(cyber, {**DEMO_PROFILE, "has_default_passwords": True}))

    # 230V gadget profile: electrical safety + GEMS fire, radio does not
    mains = {**DEMO_PROFILE, "transmitters": False, "mains_230v": True, "ships_adapter": True,
             "button_cell": False, "li_ion": False, "connectable": False, "vessel_install": False,
             "vhf_radio": False}
    fired2 = {r["framework"] for r in rules if rule_applies(r, mains)}
    assert "Electrical safety (QLD ESR 2013 / NEESS)" in fired2
    assert "GEMS (energy efficiency)" in fired2
    assert "ACMA Radiocommunications (RCM)" not in fired2

    # DB roundtrip: create, expand, update status, re-expand keeps status
    import tempfile, shutil
    tmp = tempfile.mkdtemp()
    global DB_PATH, VAULT
    old_db, old_vault = DB_PATH, VAULT
    DB_PATH = Path(tmp) / "t.db"
    VAULT = Path(tmp) / "vault"
    VAULT.mkdir()
    try:
        init_db()
        conn = db()
        cur = conn.execute("INSERT INTO products(name, profile_json) VALUES('t', ?)",
                           (json.dumps(mains),))
        conn.commit()
        expand_obligations(conn, cur.lastrowid)
        n1 = conn.execute("SELECT COUNT(*) c FROM obligations WHERE product_id=? AND status='open'",
                          (cur.lastrowid,)).fetchone()["c"]
        assert n1 > 5, f"expected >5 obligations, got {n1}"
        row = conn.execute("SELECT * FROM obligations WHERE product_id=? LIMIT 1", (cur.lastrowid,)).fetchone()
        conn.execute("UPDATE obligations SET status='compliant' WHERE id=?", (row["id"],))
        conn.commit()
        expand_obligations(conn, cur.lastrowid)  # re-expand: status must survive
        assert conn.execute("SELECT status FROM obligations WHERE id=?", (row["id"],)).fetchone()["status"] == "compliant"
        # drop mains from profile -> obligation becomes not_applicable
        conn.execute("UPDATE products SET profile_json=? WHERE id=?",
                     (json.dumps({**mains, "mains_230v": False, "ships_adapter": False}), cur.lastrowid))
        conn.commit()
        expand_obligations(conn, cur.lastrowid)
        assert conn.execute("SELECT COUNT(*) c FROM obligations WHERE product_id=? AND status='not_applicable'",
                            (cur.lastrowid,)).fetchone()["c"] >= 2

        # clocks
        d = ip_computed_deadlines({"type": "provisional", "priority_date": "2026-10-12",
                                   "filed_date": None, "annuity_due": None,
                                   "next_deadline": None, "next_deadline_label": None})[0][0]
        assert (d.year, d.month) == (2027, 10), f"12-month clock wrong: {d}"

        # label
        svg = rcm_label_svg("Example 12 V hub", "EX-HUB-B", "N123")
        assert "RCM" in svg and "N123" in svg
    finally:
        DB_PATH, VAULT = old_db, old_vault
        shutil.rmtree(tmp, ignore_errors=True)
    assert fw  # silence unused warning
    print("SELFTEST OK - rules, engine, expansion, clocks, label all pass")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serve"
    init_db()
    if cmd == "serve":
        seed_demo()
        app.run(host="127.0.0.1", port=PORT, debug=False)
    elif cmd == "status":
        cli_status()
    elif cmd == "expiring":
        cli_expiring()
    elif cmd == "selftest":
        cli_selftest()
    elif cmd == "seed":
        seed_demo()
        print("demo seeded")
    else:
        print(__doc__)
        sys.exit(2)


if __name__ == "__main__":
    main()
