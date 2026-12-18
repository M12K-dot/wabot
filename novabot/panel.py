# -*- coding: utf-8 -*-
"""
NOVA Control Panel — tableau de bord web local (stdlib uniquement).
Lancement :  python panel.py   puis ouvre http://localhost:8099
"""
import json
import mimetypes
import os
import subprocess
import sys
import threading
import urllib.request
import urllib.error
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import novastore as ns
import plugins

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = ns.HERE
PORT = 8099

MEDIA_PER_PAGE = 60
_MEDIA_TYPES = ("image", "video", "audio", "document", "sticker")
_MEDIA_CTYPE = {
    "image": "image/jpeg",
    "video": "video/mp4",
    "audio": "audio/ogg",
    "sticker": "image/webp",
    "document": "application/octet-stream",
}

LOG = deque(maxlen=800)
BRAIN = {"proc": None, "mode": None}
LOCK = threading.Lock()


# ---------------- sante des services ----------------
def http_ok(url, timeout=3):
    try:
        urllib.request.urlopen(url, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def ollama_models():
    try:
        with urllib.request.urlopen(ns.ollama_url() + "/api/tags", timeout=4) as r:
            data = json.loads(r.read().decode("utf-8"))
        return [m.get("name") for m in data.get("models", []) if m.get("name")]
    except Exception:
        return []


# ---------------- contacts / messages ----------------
def _initials(name):
    name = (name or "").strip()
    if not name:
        return "?"
    if name.replace(" ", "").isdigit():
        return name[-2:]
    parts = [p for p in name.split() if p]
    if len(parts) >= 2:
        return (parts[0][0] + parts[1][0]).upper()
    return parts[0][:2].upper()


def list_contacts(q="", sort="recent"):
    contacts = ns.load_contacts()
    stats = ns.load_stats().get("per_contact", {})
    lm = ns.load_lidmap()
    names = ns.load_wa_names()
    out = []
    try:
        con = ns.db_connect()
        rows = con.execute(
            "SELECT jid, name, last_message_time FROM chats ORDER BY last_message_time DESC LIMIT 400"
        ).fetchall()
        con.close()
    except Exception as e:
        LOG.append("contacts erreur: " + str(e))
        rows = []
    ql = q.lower()
    for r in rows:
        jid = r["jid"]
        if not ns.is_dm(jid):
            continue
        name = _display_name(jid, r["name"], names, lm)
        if ql and ql not in name.lower() and ql not in jid.lower():
            continue
        canon = ns.send_recipient(jid, lm)
        ccfg = {}
        for j in ns.equiv_jids(jid, lm):
            if j in contacts:
                ccfg = contacts[j]
                break
        st = stats.get(canon, {})
        out.append({
            "jid": jid,
            "name": name,
            "number": canon.split("@")[0],
            "initials": _initials(name),
            "last": r["last_message_time"],
            "enabled": bool(ccfg.get("enabled")) if ccfg else False,
            "tone": ccfg.get("tone", "") if ccfg else "",
            "notes": ccfg.get("notes", "") if ccfg else "",
            "length": ccfg.get("length", "auto") if ccfg else "auto",
            "received": st.get("received", 0),
            "sent": st.get("sent", 0),
        })
    if sort == "name":
        out.sort(key=lambda c: c["name"].lower())
    elif sort == "enabled":
        out.sort(key=lambda c: (not c["enabled"], c["name"].lower()))
    return out


def conversation(jid, limit=40):
    lm = ns.load_lidmap()
    jids = list(ns.equiv_jids(jid, lm))
    msgs = []
    name = jid.split("@")[0]
    try:
        con = ns.db_connect()
        name = ns.chat_name(con, jid)
        ph = ",".join("?" for _ in jids)
        rows = con.execute(
            "SELECT content, is_from_me, timestamp FROM messages WHERE chat_jid IN (%s) AND content<>'' "
            "ORDER BY timestamp DESC LIMIT ?" % ph, tuple(jids) + (limit,)).fetchall()
        con.close()
        for r in reversed(rows):
            msgs.append({"from_me": bool(r["is_from_me"]), "content": r["content"], "timestamp": r["timestamp"]})
    except Exception as e:
        LOG.append("conversation erreur: " + str(e))
    return {"name": name, "messages": msgs}


# ---------------- vue "Discussions" facon WhatsApp (lecture seule) ----------------
_MEDIA_LABEL = {"image": "📷 Photo", "video": "🎥 Vidéo", "audio": "🎤 Note vocale",
                "document": "📄 Document", "sticker": "🩹 Sticker"}


def _media_preview(media_type):
    return _MEDIA_LABEL.get((media_type or "").lower(), "📎 Média")


def _display_name(jid, raw, names, lm):
    """Nom a afficher : carnet d'adresses prioritaire, sinon nom du chat, sinon numero.
    Pour les groupes on garde le sujet du groupe (raw)."""
    if ns.is_group(jid):
        return raw or jid.split("@")[0]
    nm = ns.name_for(jid, names, lm)
    if nm and not nm.isdigit():
        return nm
    return raw or (jid.split("@")[0])


def chats_list(q="", limit=120):
    """Liste des conversations recentes (DM + groupes) avec apercu du dernier message."""
    out = []
    ql = (q or "").strip().lower()
    names = ns.load_wa_names()
    lm = ns.load_lidmap()
    try:
        con = ns.db_connect()
        rows = con.execute(
            "SELECT jid, name, last_message_time FROM chats "
            "ORDER BY last_message_time DESC LIMIT 400"
        ).fetchall()
        for r in rows:
            jid = r["jid"]
            if not jid or jid == "status@broadcast" or jid.endswith("@newsletter"):
                continue
            name = _display_name(jid, r["name"], names, lm)
            if ql and ql not in name.lower() and ql not in jid.lower():
                continue
            grp = ns.is_group(jid)
            prev = con.execute(
                "SELECT content, media_type, is_from_me FROM messages "
                "WHERE chat_jid = ? ORDER BY timestamp DESC LIMIT 1", (jid,)
            ).fetchone()
            if prev:
                body = (prev["content"] or "").strip() or _media_preview(prev["media_type"])
                preview = ("Moi : " if prev["is_from_me"] else "") + body
            else:
                preview = ""
            out.append({
                "jid": jid, "name": name, "initials": _initials(name),
                "last": r["last_message_time"], "preview": preview[:90],
                "is_group": grp,
            })
            if len(out) >= limit:
                break
        con.close()
    except Exception as e:
        LOG.append("chats_list erreur: " + str(e))
    return {"chats": out}


def _sender_name(con, sender, lm, names=None):
    """Nom lisible d'un expediteur de groupe : carnet WhatsApp, sinon chats DM, sinon numero."""
    if not sender:
        return ""
    nm = ns.name_for(sender, names if names is not None else ns.load_wa_names(), lm)
    if nm and not nm.isdigit():
        return nm
    try:
        canon = ns.send_recipient(sender, lm)
    except Exception:
        canon = sender
    try:
        r = con.execute("SELECT name FROM chats WHERE jid = ?", (canon,)).fetchone()
        if r and r["name"]:
            return r["name"]
    except Exception:
        pass
    return canon.split("@")[0]


def thread_messages(jid, limit=60):
    """Fil d'une conversation avec placeholders media + noms d'expediteur en groupe."""
    lm = ns.load_lidmap()
    names = ns.load_wa_names()
    jids = list(ns.equiv_jids(jid, lm))
    name = jid.split("@")[0]
    grp = ns.is_group(jid)
    msgs = []
    try:
        limit = max(1, min(300, int(limit)))
    except (TypeError, ValueError):
        limit = 60
    try:
        con = ns.db_connect()
        name = _display_name(jid, ns.chat_name(con, jid), names, lm)
        ph = ",".join("?" for _ in jids)
        rows = con.execute(
            "SELECT id, sender, content, timestamp, is_from_me, media_type "
            "FROM messages WHERE chat_jid IN (%s) ORDER BY timestamp DESC LIMIT ?" % ph,
            tuple(jids) + (limit,)
        ).fetchall()
        for r in reversed(rows):
            mine = bool(r["is_from_me"])
            mtype = (r["media_type"] or "").lower()
            msgs.append({
                "id": r["id"],
                "mine": mine,
                "sender": ("" if (mine or not grp) else _sender_name(con, r["sender"], lm, names)),
                "content": r["content"] or "",
                "media": _media_preview(mtype) if mtype else "",
                "media_type": mtype,
                "ts": r["timestamp"] or "",
            })
        con.close()
    except Exception as e:
        LOG.append("thread erreur: " + str(e))
    return {"jid": jid, "name": name, "is_group": grp, "messages": msgs}


# ---------------- galerie media (lecture seule) ----------------
def media_list(type_filter="", q="", page=0, per_page=MEDIA_PER_PAGE):
    """Liste paginee des medias (messages.media_type non vide) de la base (ro)."""
    try:
        page = max(0, int(page))
    except (TypeError, ValueError):
        page = 0
    try:
        per_page = max(1, min(200, int(per_page)))
    except (TypeError, ValueError):
        per_page = MEDIA_PER_PAGE
    tf = (type_filter or "").strip().lower()
    params = []
    if tf == "statut":
        # Statuts WhatsApp : tout le chat status@broadcast (texte + media), sans filtre media_type.
        where = ["m.chat_jid = 'status@broadcast'"]
    else:
        where = ["m.media_type IS NOT NULL", "m.media_type <> ''"]
        if tf in _MEDIA_TYPES:
            where.append("m.media_type = ?")
            params.append(tf)
    ql = (q or "").strip()
    if ql:
        where.append("(c.name LIKE ? OR m.chat_jid LIKE ?)")
        like = "%" + ql + "%"
        params += [like, like]
    wsql = " AND ".join(where)
    items, total = [], 0
    try:
        con = ns.db_connect()
        total = con.execute(
            "SELECT COUNT(*) AS n FROM messages m "
            "LEFT JOIN chats c ON c.jid = m.chat_jid WHERE " + wsql, tuple(params)
        ).fetchone()["n"]
        rows = con.execute(
            "SELECT m.id, m.chat_jid, m.sender, m.media_type, m.filename, m.file_length, "
            "m.timestamp, m.content, c.name AS cname FROM messages m "
            "LEFT JOIN chats c ON c.jid = m.chat_jid WHERE " + wsql +
            " ORDER BY m.timestamp DESC LIMIT ? OFFSET ?",
            tuple(params) + (per_page, page * per_page)
        ).fetchall()
        con.close()
        for r in rows:
            name = r["cname"] or (r["chat_jid"] or "").split("@")[0]
            items.append({
                "chat_jid": r["chat_jid"], "id": r["id"], "sender": r["sender"] or "",
                "name": name, "type": r["media_type"] or "",
                "filename": r["filename"] or "", "size": r["file_length"] or 0,
                "time": r["timestamp"] or "", "content": r["content"] or "",
            })
    except Exception as e:
        LOG.append("media_list erreur: " + str(e))
    return {"items": items, "page": page, "total": total}


def media_meta(chat_jid, msg_id):
    """Retourne (media_type, filename) d'un message precis (ro), ou ('','')."""
    try:
        con = ns.db_connect()
        r = con.execute(
            "SELECT media_type, filename FROM messages WHERE chat_jid = ? AND id = ?",
            (chat_jid, msg_id)
        ).fetchone()
        con.close()
        if r:
            return (r["media_type"] or ""), (r["filename"] or "")
    except Exception as e:
        LOG.append("media_meta erreur: " + str(e))
    return "", ""


def bridge_download(msg_id, chat_jid, timeout=60):
    """Appelle le bridge POST /api/download (meme contrat que brain.py).
    Retourne (chemin_local, None) ou (None, message_erreur)."""
    payload = json.dumps({"message_id": msg_id, "chat_jid": chat_jid}).encode("utf-8")
    req = urllib.request.Request(
        ns.bridge_url() + "/api/download", data=payload,
        headers={"content-type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8", "replace"))
            return None, body.get("message", "download: HTTP %s" % e.code)
        except Exception:
            return None, "download: HTTP %s" % e.code
    except Exception as e:
        return None, "download: %s" % e
    if not out.get("success") or not out.get("path"):
        return None, out.get("message", "download echoue")
    return out["path"], None


def media_ctype(media_type, filename):
    if filename:
        guess = mimetypes.guess_type(filename)[0]
        if guess:
            return guess
    return _MEDIA_CTYPE.get((media_type or "").lower(), "application/octet-stream")


def safe_filename(name):
    name = os.path.basename(str(name or "")).replace('"', "").replace("\\", "")
    name = name.replace("\r", "").replace("\n", "").strip()
    return name or "media"


# ---------------- controle du demon ----------------
def brain_running():
    p = BRAIN["proc"]
    return p is not None and p.poll() is None


def _pump(proc):
    try:
        for line in iter(proc.stdout.readline, ""):
            if not line:
                break
            LOG.append(line.rstrip("\n"))
    except Exception:
        pass


def start_brain(mode):
    with LOCK:
        if brain_running():
            return False, "deja demarre"
        args = [sys.executable, "-u", str(HERE / "brain.py")]
        if mode == "dry":
            args.append("--dry-run")
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        try:
            proc = subprocess.Popen(
                args, cwd=str(HERE), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", env=env,
            )
        except Exception as e:
            return False, str(e)
        BRAIN["proc"], BRAIN["mode"] = proc, mode
        threading.Thread(target=_pump, args=(proc,), daemon=True).start()
        LOG.append("=== bot demarre (mode %s) ===" % mode)
        return True, "ok"


def stop_brain():
    with LOCK:
        p = BRAIN["proc"]
        if p and p.poll() is None:
            try:
                p.terminate()
            except Exception as e:
                return False, str(e)
            LOG.append("=== bot arrete ===")
        BRAIN["proc"], BRAIN["mode"] = None, None
        return True, "ok"


def state():
    s = ns.load_settings()
    return {
        "bridge": http_ok(ns.bridge_url() + "/", 3),
        "ollama": http_ok(ns.ollama_url() + "/api/tags", 3),
        "models": ollama_models(),
        "settings": s,
        "brainRunning": brain_running(),
        "brainMode": BRAIN["mode"],
        "paused": s["paused"],
        "enabledCount": len(ns.enabled_jids()),
        "stats": ns.load_stats(),
        "log": list(LOG)[-300:],
    }


PAGE = r"""<!doctype html>
<html lang="fr"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>NOVA — Control Panel</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500&display=swap" rel="stylesheet">
<style>
:root{
  --bg:#f3f5fa;--bg2:#e9edf6;--elev:#ffffff;--card:#ffffff;--line:#e4e9f2;--line2:#eef2f8;
  --fg:#0f172a;--muted:#5b6b85;--faint:#94a3b8;
  --accent:#10b981;--accent-2:#0ea47a;--accent-ink:#ffffff;--blue:#3b82f6;
  --danger:#ef4444;--warn:#d97706;--ok:#16a34a;
  --ring:rgba(16,185,129,.45);
  --sh-sm:0 1px 2px rgba(16,24,40,.06);
  --sh:0 1px 3px rgba(16,24,40,.08),0 1px 2px rgba(16,24,40,.04);
  --sh-md:0 6px 20px rgba(16,24,40,.09),0 2px 6px rgba(16,24,40,.05);
  --sh-lg:0 24px 60px rgba(16,24,40,.22);
  --me:#d6f6e8;--them:#eef2f7;--radius:16px;--grad:linear-gradient(135deg,#10b981,#3b82f6);
}
:root[data-theme="dark"]{
  --bg:#070b12;--bg2:#0d131e;--elev:#131b28;--card:#141c2a;--line:#243348;--line2:#1b2534;
  --fg:#e9eef6;--muted:#9fb0c7;--faint:#64748b;
  --accent:#2dd4a7;--accent-2:#34d399;--accent-ink:#04120d;--blue:#60a5fa;
  --danger:#f87171;--warn:#fbbf24;--ok:#34d399;
  --ring:rgba(45,212,167,.5);
  --sh-sm:0 1px 2px rgba(0,0,0,.35);
  --sh:0 1px 3px rgba(0,0,0,.45);
  --sh-md:0 10px 28px rgba(0,0,0,.5);
  --sh-lg:0 28px 70px rgba(0,0,0,.65);
  --me:#113a2c;--them:#1b2536;--grad:linear-gradient(135deg,#2dd4a7,#60a5fa);
}
*{box-sizing:border-box}
html,body{margin:0}
html{scroll-behavior:smooth}
body{background:var(--bg);color:var(--fg);font-family:Inter,system-ui,Segoe UI,Roboto,sans-serif;line-height:1.5;-webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
body::before{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;background:
  radial-gradient(900px 500px at 12% -8%,color-mix(in srgb,var(--accent) 12%,transparent),transparent 60%),
  radial-gradient(900px 500px at 100% 0%,color-mix(in srgb,var(--blue) 10%,transparent),transparent 55%)}
a{color:var(--blue)}
::selection{background:color-mix(in srgb,var(--accent) 30%,transparent)}
.wrap{max-width:1000px;margin:0 auto;padding:0 16px 80px}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.skip{position:absolute;left:12px;top:-50px;z-index:60;background:var(--accent);color:var(--accent-ink);padding:8px 14px;border-radius:10px;font-weight:600;transition:top .15s}
.skip:focus{top:10px}

/* ---------- header ---------- */
header{position:sticky;top:0;z-index:30;background:color-mix(in srgb,var(--bg) 82%,transparent);backdrop-filter:blur(14px) saturate(1.3);-webkit-backdrop-filter:blur(14px) saturate(1.3);border-bottom:1px solid var(--line)}
.hd{max-width:1000px;margin:0 auto;padding:11px 16px;display:flex;align-items:center;gap:12px}
.logo{display:flex;align-items:center;gap:11px;font-weight:800;font-size:1.18rem;letter-spacing:-.03em}
.logo .mark{width:34px;height:34px;border-radius:11px;background:var(--grad);display:grid;place-items:center;color:#fff;font-weight:800;font-size:1.05rem;box-shadow:0 4px 14px color-mix(in srgb,var(--accent) 45%,transparent)}
.logo small{display:block;font-size:.6rem;font-weight:600;letter-spacing:.14em;color:var(--muted);text-transform:uppercase;margin-top:-3px}
.spacer{flex:1}
.gstatus{display:flex;align-items:center;gap:8px;font-size:.8rem;font-weight:600;color:var(--muted);background:var(--card);border:1px solid var(--line);border-radius:999px;padding:6px 13px;box-shadow:var(--sh-sm)}
.gstatus .dot{width:9px;height:9px}
.hd-actions{display:flex;align-items:center;gap:8px}
.iconbtn{background:var(--card);border:1px solid var(--line);color:var(--fg);border-radius:11px;width:40px;height:38px;cursor:pointer;font-size:1rem;display:grid;place-items:center;transition:.15s;box-shadow:var(--sh-sm)}
.iconbtn:hover{border-color:color-mix(in srgb,var(--accent) 50%,var(--line));transform:translateY(-1px)}
.iconbtn:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.pause-pill{display:inline-flex;align-items:center;gap:9px;background:var(--card);border:1px solid var(--line);border-radius:999px;padding:6px 14px 6px 11px;font-size:.84rem;font-weight:600;cursor:pointer;box-shadow:var(--sh-sm);transition:.15s}
.pause-pill:hover{border-color:color-mix(in srgb,var(--warn) 45%,var(--line))}
.pause-pill.active{background:color-mix(in srgb,var(--warn) 14%,transparent);border-color:color-mix(in srgb,var(--warn) 40%,transparent);color:var(--warn)}
.tabs{display:flex;gap:2px;max-width:1000px;margin:0 auto;padding:0 10px;overflow-x:auto;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tab{appearance:none;border:0;background:transparent;color:var(--muted);font:inherit;font-weight:600;font-size:.9rem;padding:12px 15px;cursor:pointer;border-bottom:2.5px solid transparent;white-space:nowrap;transition:.15s;position:relative}
.tab:hover{color:var(--fg)}
.tab[aria-selected="true"]{color:var(--fg);border-bottom-color:var(--accent)}
.tab:focus-visible{outline:2px solid var(--ring);outline-offset:-3px;border-radius:7px}
main{padding-top:22px}
.panel{animation:fade .22s ease}
.panel[hidden]{display:none}
@keyframes fade{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important;scroll-behavior:auto}}

/* ---------- cards / grid ---------- */
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(168px,1fr));gap:13px}
.card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:18px;box-shadow:var(--sh);margin-bottom:14px}
.card:last-child{margin-bottom:0}
.card h2{font-size:1rem;margin:0 0 16px;letter-spacing:-.01em;display:flex;align-items:center;gap:9px}
.card h2 .i{color:var(--accent);display:inline-flex}
.stat{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:15px 16px;box-shadow:var(--sh);position:relative;overflow:hidden}
.stat .stat-top{display:flex;align-items:center;gap:8px;color:var(--muted)}
.stat .stat-ic{width:30px;height:30px;border-radius:9px;display:grid;place-items:center;background:color-mix(in srgb,var(--accent) 14%,transparent);color:var(--accent);flex:none}
.stat .stat-ic.blue{background:color-mix(in srgb,var(--blue) 14%,transparent);color:var(--blue)}
.stat .stat-k{font-size:.74rem;letter-spacing:.03em;font-weight:600;text-transform:uppercase;color:var(--muted)}
.stat .stat-v{font-size:1.55rem;font-weight:800;margin-top:11px;display:flex;align-items:center;gap:9px;letter-spacing:-.02em;line-height:1}
.stat .stat-v.sm{font-size:1.02rem;font-weight:700}
.stat .stat-sub{font-size:.76rem;color:var(--faint);margin-top:6px}
.dot{width:10px;height:10px;border-radius:50%;flex:none;position:relative}
.dot.on{background:var(--ok);box-shadow:0 0 0 3px color-mix(in srgb,var(--ok) 22%,transparent)}
.dot.off{background:var(--danger);box-shadow:0 0 0 3px color-mix(in srgb,var(--danger) 22%,transparent)}
.dot.idle{background:var(--faint);box-shadow:0 0 0 3px color-mix(in srgb,var(--faint) 22%,transparent)}
.dot.on::after{content:"";position:absolute;inset:0;border-radius:50%;background:var(--ok);animation:pulse 1.8s ease-out infinite}
@keyframes pulse{0%{opacity:.6;transform:scale(1)}100%{opacity:0;transform:scale(2.6)}}
.section-title{font-size:.76rem;letter-spacing:.09em;text-transform:uppercase;color:var(--faint);font-weight:700;margin:28px 2px 12px;display:flex;align-items:center;gap:8px}
.section-title::after{content:"";flex:1;height:1px;background:var(--line)}

/* ---------- buttons ---------- */
.controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.btn{font:inherit;font-weight:600;font-size:.92rem;cursor:pointer;border:1px solid transparent;border-radius:12px;padding:10px 17px;display:inline-flex;align-items:center;gap:8px;transition:.15s;box-shadow:var(--sh-sm)}
.btn:hover{transform:translateY(-1px);box-shadow:var(--sh)}
.btn:active{transform:translateY(0)}
.btn:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.btn-primary{background:var(--accent);color:var(--accent-ink)}
.btn-primary:hover{background:var(--accent-2)}
.btn-blue{background:var(--blue);color:#fff}
.btn-danger{background:var(--danger);color:#fff}
.btn-ghost{background:var(--card);border-color:var(--line);color:var(--fg)}
.btn-ghost:hover{border-color:color-mix(in srgb,var(--accent) 45%,var(--line))}
.btn:disabled{opacity:.42;cursor:not-allowed;transform:none;box-shadow:none}

/* ---------- badges ---------- */
.badge{font-size:.74rem;font-weight:700;padding:4px 11px;border-radius:999px;border:1px solid var(--line);background:var(--bg2);color:var(--muted);display:inline-flex;align-items:center;gap:6px;letter-spacing:.01em}
.badge.live{background:color-mix(in srgb,var(--ok) 16%,transparent);color:var(--ok);border-color:transparent}
.badge.dry{background:color-mix(in srgb,var(--blue) 16%,transparent);color:var(--blue);border-color:transparent}
.badge.warnb{background:color-mix(in srgb,var(--warn) 16%,transparent);color:var(--warn);border-color:transparent}
.badge .bd{width:7px;height:7px;border-radius:50%;background:currentColor}
.warnbox{margin-top:14px;font-size:.84rem;color:var(--warn);background:color-mix(in srgb,var(--warn) 9%,transparent);border:1px solid color-mix(in srgb,var(--warn) 28%,transparent);border-radius:12px;padding:11px 14px;display:flex;gap:10px;align-items:flex-start}
.warnbox .i{flex:none;margin-top:1px}

/* ---------- toolbar / forms ---------- */
.toolbar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:14px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
input,select,textarea{font:inherit;background:var(--bg2);color:var(--fg);border:1px solid var(--line);border-radius:11px;padding:10px 12px;width:100%;transition:.15s}
input::placeholder,textarea::placeholder{color:var(--faint)}
input:hover,select:hover,textarea:hover{border-color:color-mix(in srgb,var(--accent) 35%,var(--line))}
input:focus,select:focus,textarea:focus{outline:2px solid var(--ring);outline-offset:1px;border-color:transparent;background:var(--card)}
.search{flex:1;min-width:190px;position:relative}
.search input{padding-left:38px}
.search .mag{position:absolute;left:12px;top:50%;transform:translateY(-50%);color:var(--faint);pointer-events:none}
label{font-size:.82rem;color:var(--muted);display:block;margin-bottom:6px;font-weight:600}
.field{margin-bottom:15px}
.grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:0 18px}
.toggle-row{display:flex;align-items:flex-start;gap:12px;cursor:pointer;padding:9px 0;border-top:1px solid var(--line2)}
.toggle-row:first-of-type{border-top:0}
.toggle-row .tx{flex:1}
.toggle-row .tx b{font-weight:600;font-size:.92rem;color:var(--fg);display:block}
.toggle-row .tx small{color:var(--muted);font-size:.8rem}

/* ---------- switch ---------- */
.switch{position:relative;width:46px;height:26px;flex:none;display:inline-block}
.switch input{position:absolute;opacity:0;width:100%;height:100%;margin:0;cursor:pointer}
.switch span{position:absolute;inset:0;background:#aab6c8;border-radius:999px;transition:.18s}
:root[data-theme="dark"] .switch span{background:#374252}
.switch span::before{content:"";position:absolute;width:20px;height:20px;left:3px;top:3px;background:#fff;border-radius:50%;transition:.18s;box-shadow:0 1px 3px rgba(0,0,0,.35)}
.switch input:checked+span{background:var(--accent)}
.switch input:checked+span::before{transform:translateX(20px)}
.switch input:focus-visible+span{outline:2px solid var(--ring);outline-offset:3px}

/* ---------- list rows ---------- */
.contact{display:flex;align-items:center;gap:13px;padding:12px 14px;border:1px solid var(--line);border-radius:14px;background:var(--card);margin-bottom:10px;box-shadow:var(--sh);transition:.15s}
.contact:hover{border-color:color-mix(in srgb,var(--accent) 40%,var(--line));box-shadow:var(--sh-md)}
.contact.on{border-color:color-mix(in srgb,var(--accent) 50%,var(--line));background:linear-gradient(90deg,color-mix(in srgb,var(--accent) 5%,var(--card)),var(--card) 40%)}
.ava{width:44px;height:44px;border-radius:13px;flex:none;display:grid;place-items:center;font-weight:700;color:#fff;font-size:.95rem;letter-spacing:.02em;box-shadow:inset 0 0 0 1px rgba(255,255,255,.14)}
.contact .meta{flex:1;min-width:0}
.contact .nm{font-weight:600;display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.tag{font-size:.64rem;font-weight:700;letter-spacing:.04em;color:var(--accent);border:1px solid color-mix(in srgb,var(--accent) 40%,transparent);background:color-mix(in srgb,var(--accent) 10%,transparent);border-radius:6px;padding:1px 6px}
.contact .jd{font-size:.78rem;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:2px}
.contact .acts{display:flex;align-items:center;gap:6px;flex:none}
.miniicon{background:var(--bg2);border:1px solid var(--line);color:var(--muted);border-radius:10px;width:36px;height:36px;cursor:pointer;display:grid;place-items:center;font-size:.95rem;transition:.15s}
.miniicon:hover{color:var(--fg);border-color:color-mix(in srgb,var(--accent) 45%,var(--line));background:var(--card)}
.miniicon:focus-visible{outline:2px solid var(--ring);outline-offset:2px}
.miniicon.danger:hover{color:var(--danger);border-color:color-mix(in srgb,var(--danger) 45%,var(--line))}

/* ---------- log ---------- */
#log{background:#060a11;color:#cfe0f0;border:1px solid var(--line);border-radius:14px;padding:14px;height:420px;overflow:auto;font-family:"JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,monospace;font-size:.78rem;line-height:1.6;white-space:pre-wrap;word-break:break-word}
#log::-webkit-scrollbar{width:9px}
#log::-webkit-scrollbar-thumb{background:#223049;border-radius:9px}

/* ---------- empty / loading ---------- */
.empty{color:var(--faint);text-align:center;padding:42px 16px;border:1.5px dashed var(--line);border-radius:14px;background:var(--card)}
.empty .ei{font-size:1.9rem;display:block;margin-bottom:10px;opacity:.65}
.empty b{display:block;color:var(--muted);font-weight:600;margin-bottom:3px}
.empty small{font-size:.82rem}
.skel{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:10px;box-shadow:var(--sh)}
.sk{height:12px;border-radius:7px;background:linear-gradient(90deg,var(--line2) 25%,var(--bg2) 37%,var(--line2) 63%);background-size:400% 100%;animation:shim 1.3s ease infinite}
.sk.av{width:44px;height:44px;border-radius:13px}
@keyframes shim{0%{background-position:100% 0}100%{background-position:-100% 0}}
.spin{display:inline-block;width:17px;height:17px;border:2.5px solid var(--line);border-top-color:var(--accent);border-radius:50%;animation:sp .7s linear infinite;vertical-align:-3px}
@keyframes sp{to{transform:rotate(360deg)}}
.hint{font-size:.8rem;color:var(--muted);margin:8px 0 12px}
.hint code{background:var(--bg2);border:1px solid var(--line);border-radius:6px;padding:1px 6px;font-family:"JetBrains Mono",monospace;font-size:.76rem;color:var(--fg)}

/* ---------- galerie media ---------- */
.mediagrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(148px,1fr));gap:12px}
.mitem{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;box-shadow:var(--sh);display:flex;flex-direction:column;transition:.15s}
.mitem:hover{border-color:color-mix(in srgb,var(--accent) 40%,var(--line));box-shadow:var(--sh-md);transform:translateY(-1px)}
.mthumb{position:relative;aspect-ratio:1/1;background:var(--bg2);display:grid;place-items:center;overflow:hidden}
.mthumb img{width:100%;height:100%;object-fit:cover;display:block}
.mthumb .mph{font-size:2.3rem;opacity:.6;display:grid;place-items:center;width:100%;height:100%}
.mbadge{position:absolute;top:7px;left:7px;font-size:.6rem;font-weight:700;letter-spacing:.04em;text-transform:uppercase;background:#10b981;color:#fff;border-radius:6px;padding:2px 7px;box-shadow:var(--sh-sm)}
.mbadge.image{background:#10b981}.mbadge.video{background:#8b5cf6}.mbadge.audio{background:#f59e0b}.mbadge.document{background:#64748b}.mbadge.sticker{background:#ec4899}
.mbody{padding:9px 11px}
.mbody .mnm{font-weight:600;font-size:.82rem;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mbody .mmeta{font-size:.71rem;color:var(--muted);margin-top:2px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mbody .mdl{margin-top:9px;display:flex;gap:6px}
.mdl a{flex:1;text-align:center;font-size:.76rem;font-weight:600;text-decoration:none;background:var(--bg2);border:1px solid var(--line);border-radius:9px;padding:6px 4px;color:var(--fg);transition:.15s}
.mdl a:hover{border-color:color-mix(in srgb,var(--accent) 45%,var(--line));color:var(--accent)}
.skmedia{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;box-shadow:var(--sh)}
.skmedia .skt{height:148px;background:linear-gradient(90deg,var(--line2) 25%,var(--bg2) 37%,var(--line2) 63%);background-size:400% 100%;animation:shim 1.3s ease infinite}
.skmedia .skb{padding:10px 11px}

/* ---------- modal ---------- */
.modal-bg{position:fixed;inset:0;background:rgba(4,9,18,.6);backdrop-filter:blur(3px);display:none;align-items:center;justify-content:center;z-index:50;padding:16px}
.modal-bg.open{display:flex;animation:fade .15s ease}
.modal{background:var(--card);border:1px solid var(--line);border-radius:20px;width:100%;max-width:540px;max-height:88vh;overflow:auto;box-shadow:var(--sh-lg);animation:pop .18s ease}
@keyframes pop{from{opacity:0;transform:scale(.96) translateY(10px)}to{opacity:1;transform:none}}
.modal .mh{display:flex;align-items:center;gap:10px;padding:17px 18px;border-bottom:1px solid var(--line);position:sticky;top:0;background:color-mix(in srgb,var(--card) 92%,transparent);backdrop-filter:blur(6px);z-index:1}
.modal .mh h3{margin:0;font-size:1.05rem;flex:1;letter-spacing:-.01em}
.modal .mb{padding:18px}
.bubbles{display:flex;flex-direction:column;gap:8px}
.bub{max-width:82%;padding:9px 13px;border-radius:15px;font-size:.88rem;white-space:pre-wrap;word-break:break-word;box-shadow:var(--sh-sm)}
.bub.them{background:var(--them);align-self:flex-start;border-bottom-left-radius:5px}
.bub.me{background:var(--me);align-self:flex-end;border-bottom-right-radius:5px}
.bub .t{font-size:.64rem;color:var(--muted);margin-top:4px;opacity:.85}
.previewbox{background:var(--me);border-radius:14px;padding:13px 15px;font-size:.95rem;white-space:pre-wrap;min-height:50px;line-height:1.55}

/* ---------- confirm ---------- */
.cfm{text-align:center}
.cfm .ci{width:54px;height:54px;border-radius:16px;display:grid;place-items:center;margin:4px auto 14px;font-size:1.5rem;background:color-mix(in srgb,var(--warn) 15%,transparent);color:var(--warn)}
.cfm .ci.danger{background:color-mix(in srgb,var(--danger) 15%,transparent);color:var(--danger)}
.cfm p{color:var(--muted);font-size:.9rem;margin:0 0 20px;line-height:1.55}
.cfm .controls{justify-content:center}

/* ---------- toasts ---------- */
.toasts{position:fixed;right:18px;bottom:18px;z-index:70;display:flex;flex-direction:column;gap:10px;max-width:calc(100vw - 36px)}
.toast{background:var(--card);border:1px solid var(--line);border-left:4px solid var(--accent);border-radius:12px;padding:12px 15px;box-shadow:var(--sh-lg);font-size:.88rem;font-weight:500;display:flex;align-items:center;gap:10px;min-width:220px;animation:tin .25s cubic-bezier(.2,.8,.2,1)}
.toast.err{border-left-color:var(--danger)}
.toast.warn{border-left-color:var(--warn)}
.toast .ti{flex:none;font-size:1.05rem}
.toast.out{animation:tout .25s ease forwards}
@keyframes tin{from{opacity:0;transform:translateX(30px)}to{opacity:1;transform:none}}
@keyframes tout{to{opacity:0;transform:translateX(30px)}}

@media(max-width:620px){
  .hd{padding:10px 13px;gap:9px}
  .logo small{display:none}
  .gstatus .gtxt{display:none}
  .gstatus{padding:7px 9px}
  .stat .stat-v{font-size:1.3rem}
  .toasts{right:12px;bottom:12px;left:12px}
  .toast{min-width:0}
}

/* ---------- futuristic polish (neon/glass accent) ---------- */
:root[data-theme="dark"]{
  --accent:#22e3c3;--accent-2:#38f0cf;--blue:#7aa2ff;--ring:rgba(34,227,195,.55);
  --grad:linear-gradient(135deg,#22e3c3,#7aa2ff 55%,#a970ff);
}
:root[data-theme="dark"] body::before{background:
  radial-gradient(900px 520px at 10% -10%,color-mix(in srgb,var(--accent) 16%,transparent),transparent 60%),
  radial-gradient(820px 520px at 100% -4%,color-mix(in srgb,var(--blue) 14%,transparent),transparent 55%),
  radial-gradient(700px 520px at 50% 115%,color-mix(in srgb,#a970ff 12%,transparent),transparent 60%)}
:root[data-theme="dark"] .logo .mark{box-shadow:0 0 18px color-mix(in srgb,var(--accent) 60%,transparent)}
:root[data-theme="dark"] .tab[aria-selected="true"]{text-shadow:0 0 14px color-mix(in srgb,var(--accent) 55%,transparent)}
:root[data-theme="dark"] .card,:root[data-theme="dark"] .stat{background:color-mix(in srgb,var(--card) 86%,transparent);backdrop-filter:blur(8px)}

/* ---------- vue Discussions (WhatsApp-like) ---------- */
.wa{display:grid;grid-template-columns:320px 1fr;gap:14px;height:calc(100vh - 210px);min-height:440px}
.wa-list{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--sh);display:flex;flex-direction:column;overflow:hidden}
.wa-search{display:flex;align-items:center;gap:8px;padding:11px 13px;border-bottom:1px solid var(--line)}
.wa-search .mag{color:var(--faint)}
.wa-search input{flex:1;border:0;background:transparent;color:var(--fg);font:inherit;outline:none}
.wa-chats{overflow-y:auto;flex:1}
.wa-row{display:flex;align-items:center;gap:11px;padding:11px 13px;cursor:pointer;border-bottom:1px solid var(--line2);transition:.12s}
.wa-row:hover{background:var(--bg2)}
.wa-row[aria-current="true"]{background:color-mix(in srgb,var(--accent) 12%,transparent)}
.wa-ava{width:42px;height:42px;border-radius:50%;flex:none;display:grid;place-items:center;font-weight:700;font-size:.9rem;color:#fff;background:var(--grad);box-shadow:0 2px 10px color-mix(in srgb,var(--accent) 35%,transparent)}
.wa-ava.grp{background:linear-gradient(135deg,#7aa2ff,#a970ff)}
.wa-row .wa-rc{min-width:0;flex:1}
.wa-row .wa-rt{display:flex;justify-content:space-between;gap:8px;align-items:baseline}
.wa-row .wa-rn{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.wa-row .wa-rtime{font-size:.68rem;color:var(--faint);flex:none}
.wa-row .wa-rp{font-size:.8rem;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:2px}
.wa [hidden]{display:none!important}
.wa-thread{position:relative;background:var(--card);border:1px solid var(--line);border-radius:var(--radius);box-shadow:var(--sh);display:flex;flex-direction:column;overflow:hidden}
.wa-empty{position:absolute;inset:0;display:grid;place-items:center;color:var(--faint);font-weight:500;padding:24px;text-align:center}
.wa-head{display:flex;align-items:center;gap:11px;padding:10px 13px;border-bottom:1px solid var(--line);background:color-mix(in srgb,var(--bg) 70%,transparent);backdrop-filter:blur(8px)}
.wa-head .wa-meta{min-width:0;flex:1;display:flex;flex-direction:column;line-height:1.25}
.wa-head .wa-meta small{color:var(--muted);font-size:.72rem}
.wa-back{display:none}
.wa-bubbles{flex:1;overflow-y:auto;padding:16px;display:flex;flex-direction:column;gap:7px;scroll-behavior:smooth}
.wa-b{max-width:78%;padding:8px 12px;border-radius:14px;font-size:.9rem;line-height:1.4;word-wrap:break-word;white-space:pre-wrap;box-shadow:var(--sh-sm);position:relative}
.wa-b.them{align-self:flex-start;background:var(--them);border-bottom-left-radius:5px}
.wa-b.me{align-self:flex-end;background:var(--me);border-bottom-right-radius:5px}
.wa-b .wa-who{display:block;font-size:.72rem;font-weight:700;color:var(--accent);margin-bottom:2px}
.wa-b .wa-md{display:inline-block;font-weight:600;opacity:.92}
.wa-b .wa-t{display:block;text-align:right;font-size:.63rem;color:var(--faint);margin-top:3px}
.wa-day{align-self:center;font-size:.68rem;color:var(--muted);background:var(--bg2);border:1px solid var(--line);padding:3px 11px;border-radius:999px;margin:6px 0}
@media(max-width:720px){
  .wa{grid-template-columns:1fr;height:calc(100vh - 190px)}
  .wa.open .wa-list{display:none}
  .wa:not(.open) .wa-thread{display:none}
  .wa-back{display:grid}
}
.wa-compose{display:flex;gap:8px;padding:10px;border-top:1px solid var(--line);background:var(--card)}
.wa-compose input{flex:1}
.wa-compose .iconbtn{flex:none;background:var(--accent);color:var(--accent-ink);border-color:transparent}

/* ---------- festive 3D layer ---------- */
.card,.stat{transform-style:preserve-3d;transition:transform .25s cubic-bezier(.2,.7,.3,1),box-shadow .25s}
.card:hover,.stat:hover{transform:perspective(900px) translateY(-4px) rotateX(2.5deg);box-shadow:var(--sh-lg)}
.stat::after{content:"";position:absolute;top:0;left:0;right:0;height:3px;background:var(--grad);opacity:.8}
.logo .mark{background:linear-gradient(135deg,var(--accent),var(--blue),var(--warn),var(--accent));background-size:300% 300%;animation:festgrad 7s ease infinite}
@keyframes festgrad{0%{background-position:0% 50%}50%{background-position:100% 50%}100%{background-position:0% 50%}}
.logo .mark:hover{animation-duration:2s}
/* drifting festive bokeh lights */
body::after{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;opacity:.5;background:
  radial-gradient(120px 120px at 20% 30%,color-mix(in srgb,var(--accent) 22%,transparent),transparent 70%),
  radial-gradient(160px 160px at 80% 70%,color-mix(in srgb,var(--blue) 20%,transparent),transparent 70%),
  radial-gradient(100px 100px at 60% 15%,color-mix(in srgb,var(--warn) 18%,transparent),transparent 70%);
  animation:floatlights 18s ease-in-out infinite alternate}
@keyframes floatlights{from{transform:translateY(0) scale(1)}to{transform:translateY(-26px) scale(1.06)}}
</style></head>
<body>
<a href="#main" class="skip">Aller au contenu</a>
<header>
  <div class="hd">
    <div class="logo"><span class="mark">N</span><span>NOVA<small>Control Panel</small></span></div>
    <div class="spacer"></div>
    <div class="gstatus" id="globalStatus" title="Etat global" aria-live="polite"><span class="dot idle"></span><span class="gtxt">Connexion…</span></div>
    <div class="hd-actions">
      <label class="pause-pill" id="pausePill" title="Suspendre les reponses sans arreter le bot">
        <span class="switch" style="width:38px;height:22px"><input type="checkbox" id="pauseTgl" aria-label="Pause des reponses"><span></span></span>
        <span>Pause</span>
      </label>
      <button class="iconbtn" id="themeBtn" aria-label="Changer de theme" title="Theme clair / sombre">🌓</button>
    </div>
  </div>
  <nav class="tabs" role="tablist" aria-label="Sections">
    <button class="tab" role="tab" id="tab-overview" aria-controls="p-overview" data-tab="overview" aria-selected="true">Vue d'ensemble</button>
    <button class="tab" role="tab" id="tab-chats" aria-controls="p-chats" data-tab="chats" aria-selected="false">Discussions</button>
    <button class="tab" role="tab" id="tab-contacts" aria-controls="p-contacts" data-tab="contacts" aria-selected="false">Contacts</button>
    <button class="tab" role="tab" id="tab-settings" aria-controls="p-settings" data-tab="settings" aria-selected="false">Reglages</button>
    <button class="tab" role="tab" id="tab-plugins" aria-controls="p-plugins" data-tab="plugins" aria-selected="false">Plugins</button>
    <button class="tab" role="tab" id="tab-automations" aria-controls="p-automations" data-tab="automations" aria-selected="false">Automations</button>
    <button class="tab" role="tab" id="tab-media" aria-controls="p-media" data-tab="media" aria-selected="false">Médias</button>
    <button class="tab" role="tab" id="tab-log" aria-controls="p-log" data-tab="log" aria-selected="false">Journal</button>
  </nav>
</header>

<main class="wrap" id="main">
  <!-- OVERVIEW -->
  <section class="panel" id="p-overview" role="tabpanel" aria-labelledby="tab-overview">
    <div class="section-title">Etat des services</div>
    <div class="cards" id="statusCards"></div>

    <div class="section-title">Controle du bot</div>
    <div class="card">
      <div class="controls">
        <button class="btn btn-blue" id="bDry">▶ Test (dry-run)</button>
        <button class="btn btn-primary" id="bReal">▶ Mode reel</button>
        <button class="btn btn-danger" id="bStop">■ Arreter</button>
        <span class="badge" id="botBadge" style="margin-left:auto">Arrete</span>
      </div>
      <div class="warnbox"><span class="i">⚠</span><span>En mode <b>reel</b>, NOVA envoie de vrais messages aux contacts actives. Liste blanche vide par defaut — commence toujours par un <b>test</b>.</span></div>
    </div>

    <div class="section-title">Statistiques</div>
    <div class="cards" id="statsCards"></div>
  </section>

  <!-- DISCUSSIONS (facon WhatsApp) -->
  <section class="panel" id="p-chats" role="tabpanel" aria-labelledby="tab-chats" hidden>
    <div class="wa" id="waRoot">
      <aside class="wa-list" id="waList" aria-label="Liste des conversations">
        <div class="wa-search"><span class="mag">🔍</span><input id="waQ" placeholder="Rechercher une discussion…" aria-label="Rechercher une discussion"></div>
        <div id="waChats" class="wa-chats"></div>
      </aside>
      <div class="wa-thread" id="waThread">
        <div class="wa-empty" id="waEmpty">💬 Sélectionne une discussion pour l'ouvrir</div>
        <div class="wa-head" id="waHead" hidden>
          <button class="wa-back iconbtn" id="waBack" aria-label="Retour aux discussions">←</button>
          <span class="wa-ava" id="waAva"></span>
          <div class="wa-meta"><strong id="waName"></strong><small id="waSub"></small></div>
          <button class="iconbtn" id="waReload" aria-label="Rafraichir la discussion" title="Rafraichir">⟳</button>
        </div>
        <div class="wa-bubbles" id="waBubbles" aria-live="polite"></div>
        <form class="wa-compose" id="waCompose" hidden>
          <input id="waInput" placeholder="Message…" autocomplete="off" aria-label="Message a envoyer">
          <button type="submit" class="iconbtn" id="waSendBtn" title="Envoyer" aria-label="Envoyer">➤</button>
        </form>
      </div>
    </div>
  </section>

  <!-- CONTACTS -->
  <section class="panel" id="p-contacts" role="tabpanel" aria-labelledby="tab-contacts" hidden>
    <div class="toolbar">
      <span class="search"><span class="mag">🔍</span><input id="q" placeholder="Rechercher un contact…" aria-label="Rechercher un contact"></span>
      <select id="sort" style="width:auto" aria-label="Trier les contacts">
        <option value="recent">Plus recents</option>
        <option value="name">Nom (A→Z)</option>
        <option value="enabled">Actives d'abord</option>
      </select>
      <span class="badge" id="cCount">—</span>
    </div>
    <div id="contacts"></div>
  </section>

  <!-- SETTINGS -->
  <section class="panel" id="p-settings" role="tabpanel" aria-labelledby="tab-settings" hidden>
    <div class="card">
      <h2><span class="i">👤</span>Identite &amp; modele</h2>
      <div class="grid2">
        <div class="field"><label for="s_owner">Ton nom (signature du style)</label><input id="s_owner"></div>
        <div class="field"><label for="s_model">Modele Ollama</label><select id="s_model"></select></div>
        <div class="field"><label for="s_hist">Historique injecte (messages)</label><input id="s_hist" type="number" min="5" max="200"></div>
        <div class="field"><label for="s_poll">Intervalle de verification (s)</label><input id="s_poll" type="number" min="1" max="30"></div>
      </div>
    </div>
    <div class="card">
      <h2><span class="i">🧠</span>Comportement humain</h2>
      <div class="grid2">
        <div class="field"><label for="s_dmin">Delai min avant reponse (s)</label><input id="s_dmin" type="number" min="0" max="120"></div>
        <div class="field"><label for="s_dmax">Delai max avant reponse (s)</label><input id="s_dmax" type="number" min="0" max="300"></div>
      </div>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_typing"><span></span></span><span class="tx"><b>Simuler le temps de frappe</b><small>Delai proportionnel a la longueur de la reponse</small></span></label>
    </div>
    <div class="card">
      <h2><span class="i">🕑</span>Disponibilite</h2>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_hours"><span></span></span><span class="tx"><b>Limiter a une plage horaire</b><small>NOVA ne repond qu'entre ces heures</small></span></label>
      <div class="grid2" style="margin-top:12px">
        <div class="field"><label for="s_start">Debut</label><input id="s_start" type="time"></div>
        <div class="field"><label for="s_end">Fin</label><input id="s_end" type="time"></div>
      </div>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_vac"><span></span></span><span class="tx"><b>Mode vacances</b><small>Reponse automatique fixe</small></span></label>
      <div class="field" style="margin-top:12px"><label for="s_vacmsg">Message de vacances</label><textarea id="s_vacmsg" rows="2" placeholder="ex: suis pas dispo la, je te rappelle 👋"></textarea></div>
    </div>
    <div class="card">
      <h2><span class="i">🛡</span>Securite &amp; limites</h2>
      <div class="field"><label for="s_rate">Reponses max par contact et par heure</label><input id="s_rate" type="number" min="1" max="120"></div>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_groups"><span></span></span><span class="tx"><b>Autoriser les groupes</b><small>Deconseille</small></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_all"><span></span></span><span class="tx"><b>Repondre a TOUTES les discussions privees</b><small>Ignore la liste blanche</small></span></label>
      <div class="warnbox"><span class="i">⚠</span><span>« Toutes les discussions » repond a tout le monde. A utiliser avec prudence.</span></div>
    </div>
    <div class="card">
      <h2><span class="i">✨</span>Fiabilite &amp; intelligence</h2>
      <div class="grid2">
        <div class="field"><label for="s_turns">Tours de conversation envoyes au modele</label><input id="s_turns" type="number" min="4" max="60"></div>
        <div class="field"><label for="s_deb">Regroupement des rafales / debounce (s)</label><input id="s_deb" type="number" min="0" max="60"></div>
      </div>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_skipu"><span></span></span><span class="tx"><b>Garde-fou « pas sur »</b><small>Ne rien envoyer si incertain (recommande)</small></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_skipq"><span></span></span><span class="tx"><b>Laisser les questions factuelles</b><small>Prix, rdv, adresse… te sont laisses</small></span></label>
    </div>
    <div class="card">
      <h2><span class="i">⚙</span>Comportement (Levanter)</h2>
      <div class="grid2">
        <div class="field" style="max-width:170px"><label for="s_warn">Warn limit (auto-kick)</label><input id="s_warn" type="number" min="1" max="20"></div>
        <div class="field"><label for="s_pack">Nom du pack sticker</label><input id="s_pack"></div>
      </div>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_creact"><span></span></span><span class="tx"><b>Reagir aux commandes</b><small>cmd-reaction</small></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="s_mentauto"><span></span></span><span class="tx"><b>Auto-mention</b><small>Mentionne automatiquement</small></span></label>
    </div>
    <div class="controls" style="position:sticky;bottom:14px;margin-top:4px">
      <button class="btn btn-primary" id="bSave">💾 Enregistrer les reglages</button>
      <span id="saveMsg" class="badge live" hidden>Enregistre ✓</span>
    </div>
  </section>

  <!-- PLUGINS -->
  <section class="panel" id="p-plugins" role="tabpanel" aria-labelledby="tab-plugins" hidden>
    <div class="card">
      <h2><span class="i">⌨</span>Commandes</h2>
      <div class="field" style="max-width:170px"><label for="pf_prefix">Prefixe de commande</label><input id="pf_prefix" maxlength="3"></div>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="pf_enabled"><span></span></span><span class="tx"><b>Activer le systeme de commandes</b></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="pf_owner"><span></span></span><span class="tx"><b>Commandes reservees au proprietaire</b><small>Toi uniquement</small></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="pf_others"><span></span></span><span class="tx"><b>Autoriser les autres contacts actives</b></span></label>
      <div class="controls" style="margin-top:14px"><button class="btn btn-primary" id="pfSave">💾 Enregistrer</button><span id="pfMsg" class="badge live" hidden>Enregistre ✓</span></div>
    </div>
    <div class="toolbar"><span class="search"><span class="mag">🔍</span><input id="plugq" placeholder="Rechercher une commande…" aria-label="Rechercher une commande"></span><span class="badge" id="plugCount">—</span></div>
    <div id="pluglist"></div>
  </section>

  <!-- AUTOMATIONS -->
  <section class="panel" id="p-automations" role="tabpanel" aria-labelledby="tab-automations" hidden>
    <div class="card">
      <h2><span class="i">🌙</span>AFK (absence)</h2>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="afk_on"><span></span></span><span class="tx"><b>Je suis absent</b><small>Auto-reponse aux messages</small></span></label>
      <div class="grid2" style="margin-top:12px">
        <div class="field"><label for="afk_reason">Raison</label><input id="afk_reason" placeholder="ex: en reunion, je reviens"></div>
        <div class="field" style="max-width:180px"><label for="afk_cd">Anti-spam (min / contact)</label><input id="afk_cd" type="number" min="1" max="1440"></div>
      </div>
      <button class="btn btn-primary" id="afkSave">💾 Enregistrer AFK</button>
      <div class="hint" style="margin-top:10px">Se desactive automatiquement des que tu envoies un message.</div>
    </div>

    <div class="card">
      <h2><span class="i">🔁</span>Filtres (auto-reponses par mot-cle)</h2>
      <div class="grid2">
        <div class="field"><label for="flt_trig">Declencheur</label><input id="flt_trig" placeholder="bonjour"></div>
        <div class="field"><label for="flt_rep">Reponse</label><input id="flt_rep" placeholder="salut 👋"></div>
      </div>
      <div class="row" style="margin-bottom:12px">
        <select id="flt_mode" style="width:auto"><option value="contains">contient</option><option value="exact">exact</option></select>
        <button class="btn btn-primary" id="fltAdd">+ Ajouter (global)</button>
      </div>
      <div id="fltList"></div>
    </div>

    <div class="card">
      <h2><span class="i">⏰</span>Rappels programmes</h2>
      <div class="hint">Cree-les depuis un chat : <code>.reminder 10m message</code></div>
      <div id="remList"></div>
    </div>

    <div class="card">
      <h2><span class="i">🔑</span>Sudo (numeros autorises)</h2>
      <div class="row" style="margin-bottom:12px">
        <span class="search" style="min-width:170px"><input id="sudo_num" placeholder="237xxxxxxxxx" style="padding-left:12px"></span>
        <button class="btn btn-primary" id="sudoAdd">+ Ajouter</button>
      </div>
      <div id="sudoList"></div>
    </div>

    <div class="card">
      <h2><span class="i">🚫</span>Anti-suppression / Anti-edition</h2>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="ad_on"><span></span></span><span class="tx"><b>Antidelete</b><small>Recuperer les messages supprimes</small></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="ad_chat"><span></span></span><span class="tx"><b>Poster dans le chat</b><small>Sinon : en prive, a toi</small></span></label>
      <label class="toggle-row"><span class="switch"><input type="checkbox" id="ae_on"><span></span></span><span class="tx"><b>Antiedit</b><small>Notifier les messages modifies</small></span></label>
      <div class="hint" style="margin-top:10px">Necessite le journal d'evenements du bridge (events.jsonl).</div>
    </div>

    <div class="card">
      <h2><span class="i">👋</span>Welcome / Goodbye (par groupe)</h2>
      <div class="hint">Depuis le groupe : <code>.welcome on bienvenue {user} dans {group}</code> · <code>.goodbye on</code></div>
      <div id="greetList"></div>
    </div>
  </section>

  <!-- MEDIA -->
  <section class="panel" id="p-media" role="tabpanel" aria-labelledby="tab-media" hidden>
    <div class="toolbar">
      <span class="search"><span class="mag">🔍</span><input id="mq" placeholder="Rechercher un contact / discussion…" aria-label="Rechercher un media"></span>
      <select id="mtype" style="width:auto" aria-label="Filtrer par type">
        <option value="">Tous les types</option>
        <option value="image">Images</option>
        <option value="video">Vidéos</option>
        <option value="audio">Audio</option>
        <option value="document">Documents</option>
        <option value="sticker">Stickers</option>
        <option value="statut">📢 Statuts (live)</option>
      </select>
      <button class="btn btn-ghost" id="mAll" title="Télécharger tous les médias de la page">⬇ Tout (page)</button>
      <span class="badge" id="mCount">—</span>
    </div>
    <div id="mediaGrid" class="mediagrid"></div>
    <div class="controls" id="mPager" style="justify-content:center;margin-top:18px"></div>
  </section>

  <!-- LOG -->
  <section class="panel" id="p-log" role="tabpanel" aria-labelledby="tab-log" hidden>
    <div class="toolbar">
      <span class="search"><span class="mag">🔍</span><input id="logFilter" placeholder="Filtrer le journal…" aria-label="Filtrer le journal"></span>
      <button class="btn btn-ghost" id="logPause">⏸ Pause defilement</button>
      <button class="btn btn-ghost" id="logClear">Effacer l'affichage</button>
    </div>
    <div id="log" role="log" aria-live="polite" aria-label="Journal en direct"></div>
  </section>
</main>

<!-- MODAL -->
<div class="modal-bg" id="modalBg" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
  <div class="modal">
    <div class="mh"><h3 id="modalTitle">—</h3><button class="iconbtn" id="modalClose" aria-label="Fermer">✕</button></div>
    <div class="mb" id="modalBody"></div>
  </div>
</div>

<!-- CONFIRM -->
<div class="modal-bg" id="cfmBg" role="dialog" aria-modal="true" aria-labelledby="cfmTitle">
  <div class="modal" style="max-width:420px">
    <div class="mb cfm">
      <div class="ci" id="cfmIcon">⚠</div>
      <h3 id="cfmTitle" style="margin:0 0 8px">—</h3>
      <p id="cfmMsg">—</p>
      <div class="controls">
        <button class="btn btn-ghost" id="cfmNo">Annuler</button>
        <button class="btn btn-primary" id="cfmYes">Confirmer</button>
      </div>
    </div>
  </div>
</div>

<div class="toasts" id="toasts" aria-live="polite" aria-atomic="false"></div>

<script>
const $=s=>document.querySelector(s), $$=s=>document.querySelectorAll(s);
const esc=s=>(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function api(p,opt){try{const r=await fetch(p,opt);return await r.json();}catch(e){return {};}}
function avatarColor(s){let h=0;for(let i=0;i<(s||'').length;i++)h=(h*31+s.charCodeAt(i))>>>0;return 'linear-gradient(135deg,hsl('+(h%360)+' 62% 48%),hsl('+((h*7)%360)+' 58% 40%))';}
function fmtTime(ts){try{const d=new Date((ts||'').replace(' ','T'));if(isNaN(d))return ts||'';return d.toLocaleString('fr-FR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});}catch(e){return ts||'';}}

/* TOASTS */
function toast(msg,type){
  const el=document.createElement('div');el.className='toast'+(type?(' '+type):'');
  const ic=type==='err'?'⛔':type==='warn'?'⚠':'✅';
  el.innerHTML='<span class="ti">'+ic+'</span><span>'+esc(msg)+'</span>';
  $('#toasts').appendChild(el);
  setTimeout(()=>{el.classList.add('out');setTimeout(()=>el.remove(),260);},2600);
}

/* CONFIRM (promise-based, remplace window.confirm) */
function confirmDialog(opts){
  return new Promise(res=>{
    $('#cfmTitle').textContent=opts.title||'Confirmer';
    $('#cfmMsg').textContent=opts.msg||'';
    $('#cfmYes').textContent=opts.yes||'Confirmer';
    $('#cfmYes').className='btn '+(opts.danger?'btn-danger':'btn-primary');
    const ic=$('#cfmIcon');ic.textContent=opts.icon||'⚠';ic.className='ci'+(opts.danger?' danger':'');
    const bg=$('#cfmBg');bg.classList.add('open');$('#cfmYes').focus();
    const done=v=>{bg.classList.remove('open');$('#cfmYes').onclick=null;$('#cfmNo').onclick=null;res(v);};
    $('#cfmYes').onclick=()=>done(true);
    $('#cfmNo').onclick=()=>done(false);
    bg.onclick=e=>{if(e.target===bg)done(false);};
  });
}

/* ICONS (inline svg, suivent currentColor) */
const SV='viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="17" height="17"';
const ICON={
  chat:'<svg '+SV+'><path d="M21 11.5a8.4 8.4 0 0 1-8.5 8.5 8.6 8.6 0 0 1-4-.9L3 20l1-5a8.5 8.5 0 1 1 17-3.5z"/></svg>',
  cpu:'<svg '+SV+'><rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/></svg>',
  power:'<svg '+SV+'><path d="M12 2v10"/><path d="M18.4 6.6a9 9 0 1 1-12.8 0"/></svg>',
  users:'<svg '+SV+'><path d="M17 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9.5" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.9"/></svg>',
  dn:'<svg '+SV+'><path d="M12 5v14"/><path d="m6 13 6 6 6-6"/></svg>',
  up:'<svg '+SV+'><path d="M12 19V5"/><path d="m6 11 6-6 6 6"/></svg>',
  inbox:'<svg '+SV+'><path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.5 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.5A2 2 0 0 0 16.8 4H7.2a2 2 0 0 0-1.7 1.5z"/></svg>',
  send:'<svg '+SV+'><path d="m22 2-7 20-4-9-9-4z"/><path d="M22 2 11 13"/></svg>'
};

/* THEME */
const root=document.documentElement;
function setTheme(t){root.setAttribute('data-theme',t);try{localStorage.setItem('nova-theme',t);}catch(e){}$('#themeBtn').textContent=t==='dark'?'🌙':'☀';}
(function(){let t='dark';try{t=localStorage.getItem('nova-theme')|| (matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');}catch(e){}setTheme(t);})();
$('#themeBtn').onclick=()=>setTheme(root.getAttribute('data-theme')==='dark'?'light':'dark');

/* TABS */
let loadedOnce={};
$$('.tab').forEach(t=>t.onclick=()=>{
  $$('.tab').forEach(x=>x.setAttribute('aria-selected',x===t));
  $$('.panel').forEach(p=>p.hidden=true);
  $('#p-'+t.dataset.tab).hidden=false;
  const d=t.dataset.tab;
  if(d==='chats')loadChats();
  if(d==='contacts')loadContacts();
  if(d==='plugins')loadPlugins();
  if(d==='automations')loadAutomations();
  if(d==='media'){loadMedia(true);mediaLive(true);}else{mediaLive(false);}
});

/* ---------- DISCUSSIONS (facon WhatsApp) ---------- */
let WA_CUR=null, WA_CHATS=[];
function waTime(ts){try{const d=new Date((ts||'').replace(' ','T'));if(isNaN(d))return '';const n=new Date();const sameDay=d.toDateString()===n.toDateString();return sameDay?d.toLocaleTimeString('fr-FR',{hour:'2-digit',minute:'2-digit'}):d.toLocaleDateString('fr-FR',{day:'2-digit',month:'2-digit'});}catch(e){return '';}}
async function loadChats(){
  const d=await api('/api/chats');WA_CHATS=d.chats||[];renderChats();
  if(WA_CUR){const c=WA_CHATS.find(x=>x.jid===WA_CUR);if(c)openThread(c);}
}
function renderChats(){
  const q=($('#waQ').value||'').toLowerCase();
  const box=$('#waChats');box.innerHTML='';
  const list=WA_CHATS.filter(c=>!q||c.name.toLowerCase().includes(q)||(c.jid||'').toLowerCase().includes(q));
  if(!list.length){box.innerHTML='<div class="wa-empty" style="position:static;padding:30px">Aucune discussion</div>';return;}
  list.forEach(c=>{
    const row=document.createElement('div');row.className='wa-row';row.setAttribute('role','button');row.tabIndex=0;
    if(c.jid===WA_CUR)row.setAttribute('aria-current','true');
    row.innerHTML='<span class="wa-ava'+(c.is_group?' grp':'')+'">'+esc(c.initials||(c.is_group?'#':'?'))+'</span>'+
      '<div class="wa-rc"><div class="wa-rt"><span class="wa-rn">'+esc(c.name)+'</span><span class="wa-rtime">'+waTime(c.last)+'</span></div>'+
      '<div class="wa-rp">'+esc(c.preview||'')+'</div></div>';
    const go=()=>openThread(c);
    row.onclick=go;row.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();go();}};
    box.appendChild(row);
  });
}
async function openThread(c){
  WA_CUR=c.jid;$('#waRoot').classList.add('open');
  $$('#waChats .wa-row').forEach(r=>r.removeAttribute('aria-current'));
  $('#waEmpty').hidden=true;$('#waHead').hidden=false;$('#waCompose').hidden=false;
  $('#waAva').className='wa-ava'+(c.is_group?' grp':'');$('#waAva').textContent=c.initials||(c.is_group?'#':'?');
  $('#waName').textContent=c.name;$('#waSub').textContent=c.is_group?'Groupe':'';
  const bb=$('#waBubbles');bb.innerHTML='<div class="wa-empty" style="position:static">Chargement…</div>';
  const d=await api('/api/thread?jid='+encodeURIComponent(c.jid)+'&limit=80');
  if(WA_CUR!==c.jid)return;
  $('#waName').textContent=d.name||c.name;$('#waSub').textContent=d.is_group?'Groupe':'';
  renderBubbles(d.messages||[]);
}
function renderBubbles(msgs){
  const bb=$('#waBubbles');bb.innerHTML='';
  if(!msgs.length){bb.innerHTML='<div class="wa-empty" style="position:static">Aucun message</div>';return;}
  let lastDay='';
  msgs.forEach(m=>{
    const day=(m.ts||'').slice(0,10);
    if(day&&day!==lastDay){lastDay=day;const sep=document.createElement('div');sep.className='wa-day';sep.textContent=waDayLabel(day);bb.appendChild(sep);}
    const b=document.createElement('div');b.className='wa-b '+(m.mine?'me':'them');
    let html='';
    if(m.sender)html+='<span class="wa-who">'+esc(m.sender)+'</span>';
    if(m.media)html+='<span class="wa-md">'+esc(m.media)+'</span>'+(m.content?' ':'');
    if(m.content)html+=esc(m.content);
    html+='<span class="wa-t">'+waTime(m.ts)+'</span>';
    b.innerHTML=html;bb.appendChild(b);
  });
  bb.scrollTop=bb.scrollHeight;
}
function waDayLabel(day){try{const d=new Date(day+'T00:00');const n=new Date();const y=new Date(n);y.setDate(n.getDate()-1);if(d.toDateString()===n.toDateString())return "Aujourd'hui";if(d.toDateString()===y.toDateString())return 'Hier';return d.toLocaleDateString('fr-FR',{weekday:'long',day:'2-digit',month:'long'});}catch(e){return day;}}
$('#waQ').oninput=renderChats;
$('#waBack').onclick=()=>{WA_CUR=null;$('#waRoot').classList.remove('open');$('#waCompose').hidden=true;};
$('#waCompose').onsubmit=async e=>{e.preventDefault();const t=$('#waInput').value.trim();if(!t||!WA_CUR)return;$('#waSendBtn').disabled=true;const r=await api('/api/send',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({jid:WA_CUR,message:t})});$('#waSendBtn').disabled=false;if(r&&r.ok){$('#waInput').value='';toast('Message envoye','ok');const c=WA_CHATS.find(x=>x.jid===WA_CUR);if(c)openThread(c);}else{toast((r&&r.msg)||'Echec envoi','warn');}};
$('#waReload').onclick=()=>{if(WA_CUR){const c=WA_CHATS.find(x=>x.jid===WA_CUR);if(c)openThread(c);}};

/* STATE */
let MODELS=[], SETTINGS={}, firstLoad=true;
function svcCard(label,ok,icon){
  return '<div class="stat"><div class="stat-top"><span class="stat-ic">'+icon+'</span><span class="stat-k">'+label+'</span></div>'+
    '<div class="stat-v sm"><span class="dot '+(ok?'on':'off')+'"></span>'+(ok?'En ligne':'Hors ligne')+'</div></div>';
}
function botCard(s){
  const run=s.brainRunning;
  const badge=run?(s.brainMode==='dry'?'<span class="badge dry"><span class="bd"></span>Test</span>':'<span class="badge live"><span class="bd"></span>Reel</span>'):'<span class="badge">Arrete</span>';
  return '<div class="stat"><div class="stat-top"><span class="stat-ic blue">'+ICON.power+'</span><span class="stat-k">Bot</span></div>'+
    '<div class="stat-v sm"><span class="dot '+(run?'on':'idle')+'"></span>'+badge+'</div></div>';
}
function numCard(label,val,icon,blue){
  return '<div class="stat"><div class="stat-top"><span class="stat-ic'+(blue?' blue':'')+'">'+icon+'</span><span class="stat-k">'+label+'</span></div>'+
    '<div class="stat-v">'+(val||0)+'</div></div>';
}
function skelCards(n){let h='';for(let i=0;i<n;i++)h+='<div class="skel"><div class="sk" style="width:40%"></div><div class="sk" style="width:60%;height:20px;margin-top:12px"></div></div>';return h;}
async function refresh(){
  const s=await api('/api/state'); if(!s.settings)return; SETTINGS=s.settings; MODELS=s.models||[];
  $('#statusCards').innerHTML=
    svcCard('Bridge WhatsApp',s.bridge,ICON.chat)+
    svcCard('Ollama',s.ollama,ICON.cpu)+
    botCard(s)+
    numCard('Contacts actifs',s.enabledCount,ICON.users);
  const st=s.stats||{};
  $('#statsCards').innerHTML=
    numCard("Recus aujourd'hui",st.today_received||0,ICON.dn)+
    numCard("Envoyes aujourd'hui",st.today_sent||0,ICON.up,true)+
    numCard('Total recus',st.total_received||0,ICON.inbox)+
    numCard('Total envoyes',st.total_sent||0,ICON.send,true);
  // etat global dans le header
  const gs=$('#globalStatus');const allok=s.bridge&&s.ollama;
  let gt,gd;
  if(s.paused){gt='En pause';gd='idle';}
  else if(s.brainRunning){gt=(s.brainMode==='dry'?'Actif · test':'Actif · reel');gd='on';}
  else if(allok){gt='Pret';gd='on';}
  else{gt='Services hors ligne';gd='off';}
  gs.innerHTML='<span class="dot '+gd+'"></span><span class="gtxt">'+gt+'</span>';
  $('#botBadge').innerHTML=s.brainRunning?(s.brainMode==='dry'?'Test (dry-run)':'Reel — envoie'):'Arrete';
  $('#bDry').disabled=s.brainRunning;$('#bReal').disabled=s.brainRunning;$('#bStop').disabled=!s.brainRunning;
  if($('#pauseTgl')!==document.activeElement)$('#pauseTgl').checked=!!s.paused;
  $('#pausePill').classList.toggle('active',!!s.paused);
  fillSettings(s.settings);
  renderLog(s.log||[]);
  firstLoad=false;
}

/* SETTINGS FORM */
let settingsDirty=false;
['s_owner','s_model','s_hist','s_poll','s_dmin','s_dmax','s_typing','s_hours','s_start','s_end','s_vac','s_vacmsg','s_rate','s_groups','s_all','s_turns','s_deb','s_skipu','s_skipq','s_warn','s_pack','s_creact','s_mentauto']
  .forEach(id=>{const el=$('#'+id);if(el)el.addEventListener('input',()=>settingsDirty=true);});
function fillSettings(s){
  const sel=$('#s_model');const j=MODELS.join();if(sel.dataset.m!==j){sel.innerHTML='';(MODELS.length?MODELS:[s.model]).forEach(m=>{const o=document.createElement('option');o.value=o.textContent=m;sel.appendChild(o);});sel.dataset.m=j;}
  if(settingsDirty)return; // ne pas ecraser la saisie en cours
  $('#s_owner').value=s.owner_name;sel.value=s.model;$('#s_hist').value=s.history_limit;$('#s_poll').value=s.poll_seconds;
  $('#s_dmin').value=s.delay_min;$('#s_dmax').value=s.delay_max;$('#s_typing').checked=s.simulate_typing;
  $('#s_hours').checked=s.active_hours_enabled;$('#s_start').value=s.active_start;$('#s_end').value=s.active_end;
  $('#s_vac').checked=s.vacation_mode;$('#s_vacmsg').value=s.vacation_message;$('#s_rate').value=s.rate_per_hour;
  $('#s_groups').checked=s.allow_groups;$('#s_all').checked=s.persona_all;
  $('#s_turns').value=s.transcript_turns;$('#s_deb').value=s.debounce_seconds;
  $('#s_skipu').checked=s.skip_uncertain;$('#s_skipq').checked=s.skip_question_heuristic;
  $('#s_warn').value=s.warn_limit;$('#s_pack').value=s.sticker_packname||'';$('#s_creact').checked=s.cmd_reaction;$('#s_mentauto').checked=s.auto_mention;
}
$('#bSave').onclick=async()=>{
  const body={owner_name:$('#s_owner').value,model:$('#s_model').value,history_limit:$('#s_hist').value,poll_seconds:$('#s_poll').value,
    delay_min:$('#s_dmin').value,delay_max:$('#s_dmax').value,simulate_typing:$('#s_typing').checked,
    active_hours_enabled:$('#s_hours').checked,active_start:$('#s_start').value,active_end:$('#s_end').value,
    vacation_mode:$('#s_vac').checked,vacation_message:$('#s_vacmsg').value,rate_per_hour:$('#s_rate').value,
    allow_groups:$('#s_groups').checked,persona_all:$('#s_all').checked,
    transcript_turns:$('#s_turns').value,debounce_seconds:$('#s_deb').value,
    skip_uncertain:$('#s_skipu').checked,skip_question_heuristic:$('#s_skipq').checked,
    warn_limit:$('#s_warn').value,sticker_packname:$('#s_pack').value,cmd_reaction:$('#s_creact').checked,auto_mention:$('#s_mentauto').checked};
  await api('/api/settings',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});
  settingsDirty=false;const m=$('#saveMsg');if(m){m.hidden=false;setTimeout(()=>m.hidden=true,1500);}toast('Reglages enregistres');refresh();
};
$('#pauseTgl').onchange=async e=>{await api('/api/pause',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({paused:e.target.checked})});toast(e.target.checked?'Reponses en pause':'Reponses reprises',e.target.checked?'warn':'ok');refresh();};

/* BOT CONTROL */
$('#bDry').onclick=()=>brain('start','dry');
$('#bReal').onclick=async()=>{
  const ok=await confirmDialog({title:'Activer le mode reel ?',msg:'NOVA enverra de VRAIS messages WhatsApp aux contacts actives. Assure-toi d\'avoir teste en dry-run avant.',yes:'Oui, mode reel',danger:true,icon:'📤'});
  if(ok)brain('start','real');
};
$('#bStop').onclick=()=>brain('stop');
async function brain(action,mode){const r=await api('/api/brain',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action,mode})});
  if(action==='start')toast(mode==='dry'?'Bot demarre en test':'Bot demarre en mode reel',mode==='dry'?'ok':'warn');else toast('Bot arrete');refresh();}

/* CONTACTS */
let contactsCache=[];
async function loadContacts(){
  if(!loadedOnce.contacts){$('#contacts').innerHTML=skelCards(5);loadedOnce.contacts=true;}
  const q=$('#q').value, sort=$('#sort').value;
  const list=await api('/api/contacts?q='+encodeURIComponent(q)+'&sort='+sort);
  contactsCache=list;
  const en=list.filter(c=>c.enabled).length;
  $('#cCount').textContent=list.length+' discussions · '+en+' actives';
  if(!list.length){$('#contacts').innerHTML='<div class="empty"><span class="ei">👥</span><b>Aucun contact</b><small>'+(q?'Aucun resultat pour cette recherche.':'Les discussions apparaitront ici.')+'</small></div>';return;}
  $('#contacts').innerHTML=list.map(c=>{
    const col=avatarColor(c.jid);
    return '<div class="contact '+(c.enabled?'on':'')+'" data-jid="'+esc(c.jid)+'">'+
      '<div class="ava" style="background:'+col+'">'+esc(c.initials)+'</div>'+
      '<div class="meta"><div class="nm">'+esc(c.name)+(c.enabled?' <span class="tag">ACTIF</span>':'')+'</div>'+
      '<div class="jd">'+esc(c.number)+' · '+(c.received||0)+' reçus / '+(c.sent||0)+' envoyes'+(c.last?(' · '+esc(fmtTime(c.last))):'')+'</div></div>'+
      '<div class="acts">'+
        '<button class="miniicon act-view" title="Voir la conversation" aria-label="Voir la conversation">💬</button>'+
        '<button class="miniicon act-prev" title="Apercu de reponse" aria-label="Apercu de reponse">👁</button>'+
        '<button class="miniicon act-edit" title="Reglages du contact" aria-label="Reglages du contact">⚙</button>'+
        '<label class="switch" title="Activer ce contact"><input type="checkbox" class="act-tgl" aria-label="Activer ce contact" '+(c.enabled?'checked':'')+'><span></span></label>'+
      '</div></div>';
  }).join('');
  $$('#contacts .contact').forEach(row=>{
    const jid=row.dataset.jid;
    row.querySelector('.act-tgl').onchange=async e=>{await api('/api/toggle',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({jid,enabled:e.target.checked})});toast(e.target.checked?'Contact active':'Contact desactive');loadContacts();refresh();};
    row.querySelector('.act-view').onclick=()=>viewConversation(jid);
    row.querySelector('.act-prev').onclick=()=>previewReply(jid);
    row.querySelector('.act-edit').onclick=()=>editContact(jid);
  });
}
let ct;$('#q').oninput=()=>{clearTimeout(ct);ct=setTimeout(loadContacts,250);};
$('#sort').onchange=loadContacts;

/* MODAL */
let lastFocus=null;
function openModal(title,html){lastFocus=document.activeElement;$('#modalTitle').textContent=title;$('#modalBody').innerHTML=html;$('#modalBg').classList.add('open');$('#modalClose').focus();}
function closeModal(){$('#modalBg').classList.remove('open');if(lastFocus&&lastFocus.focus)lastFocus.focus();}
$('#modalClose').onclick=closeModal;$('#modalBg').onclick=e=>{if(e.target===$('#modalBg'))closeModal();};
document.addEventListener('keydown',e=>{if(e.key==='Escape'){closeModal();$('#cfmBg').classList.remove('open');}});

async function viewConversation(jid){
  openModal('Conversation','<div class="empty"><span class="spin"></span> chargement…</div>');
  const d=await api('/api/messages?jid='+encodeURIComponent(jid));
  $('#modalTitle').textContent=d.name||'Conversation';
  if(!d.messages||!d.messages.length){$('#modalBody').innerHTML='<div class="empty"><span class="ei">💬</span><b>Aucun message</b></div>';return;}
  $('#modalBody').innerHTML='<div class="bubbles">'+d.messages.map(m=>
    '<div class="bub '+(m.from_me?'me':'them')+'">'+esc(m.content)+'<div class="t">'+esc(fmtTime(m.timestamp))+'</div></div>').join('')+'</div>';
  const mb=$('#modalBody');mb.scrollTop=mb.scrollHeight;
}
async function previewReply(jid){
  const c=contactsCache.find(x=>x.jid===jid)||{};
  openModal('Apercu — '+(c.name||''),'<div class="hint">Reponse que NOVA genererait au dernier message (non envoyee).</div><div class="previewbox"><span class="spin"></span> generation… (peut prendre ~20s)</div>');
  const d=await api('/api/preview?jid='+encodeURIComponent(jid));
  $('#modalBody').querySelector('.previewbox').textContent=d.reply||'(pas de reponse generee)';
}
function editContact(jid){
  const c=contactsCache.find(x=>x.jid===jid)||{tone:'',notes:'',length:'auto',enabled:false};
  openModal('Reglages — '+(c.name||''),
    '<div class="field"><label>Notes sur ce contact (faits, contexte injectes au modele)</label><textarea id="c_notes" rows="3" placeholder="ex: mon cousin, vit a Douala, on parle foot et jeux">'+esc(c.notes||'')+'</textarea></div>'+
    '<div class="field"><label>Instruction de ton perso</label><textarea id="c_tone" rows="2" placeholder="ex: toujours un peu taquin avec lui">'+esc(c.tone||'')+'</textarea></div>'+
    '<div class="field"><label>Longueur des reponses</label><select id="c_len">'+
      ['auto','court','long'].map(v=>'<option value="'+v+'" '+(c.length===v?'selected':'')+'>'+v+'</option>').join('')+'</select></div>'+
    '<label class="toggle-row" style="margin:6px 0 16px"><span class="switch"><input type="checkbox" id="c_en" '+(c.enabled?'checked':'')+'><span></span></span><span class="tx"><b>Active pour ce contact</b></span></label>'+
    '<button class="btn btn-primary" id="c_save">💾 Enregistrer</button>');
  $('#c_save').onclick=async()=>{
    await api('/api/contact',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({jid,tone:$('#c_tone').value,notes:$('#c_notes').value,length:$('#c_len').value,enabled:$('#c_en').checked})});
    closeModal();toast('Contact mis a jour');loadContacts();refresh();
  };
}

/* LOG */
let logPaused=false, logHidden=0;
$('#logPause').onclick=()=>{logPaused=!logPaused;$('#logPause').textContent=logPaused?'▶ Reprendre':'⏸ Pause defilement';};
$('#logClear').onclick=()=>{logHidden=lastLog.length;renderLog(lastLog);};
$('#logFilter').oninput=()=>renderLog(lastLog);
let lastLog=[];
function renderLog(lines){
  lastLog=lines;
  const f=$('#logFilter').value.toLowerCase();
  let arr=lines.slice(logHidden);
  if(f)arr=arr.filter(l=>l.toLowerCase().includes(f));
  const el=$('#log');const atBottom=el.scrollTop+el.clientHeight>=el.scrollHeight-24;
  el.textContent=arr.length?arr.join('\n'):'(journal vide)';
  if(!logPaused&&atBottom)el.scrollTop=el.scrollHeight;
}

/* PLUGINS */
let PLUGINS=[];
async function loadPlugins(){
  if(!loadedOnce.plugins){$('#pluglist').innerHTML=skelCards(4);loadedOnce.plugins=true;}
  const d=await api('/api/plugins');if(!d.plugins)return;PLUGINS=d.plugins;
  if(document.activeElement!==$('#pf_prefix'))$('#pf_prefix').value=d.prefix;
  $('#pf_enabled').checked=d.commands_enabled;$('#pf_owner').checked=d.owner_only;$('#pf_others').checked=d.allow_others;
  renderPlugins();
}
function renderPlugins(){
  const q=($('#plugq').value||'').toLowerCase();const cats={};let n=0,on=0;
  PLUGINS.forEach(p=>{if(q&&!(p.name.toLowerCase().includes(q)||(p.desc||'').toLowerCase().includes(q)||p.category.toLowerCase().includes(q)))return;(cats[p.category]=cats[p.category]||[]).push(p);n++;if(p.enabled)on++;});
  $('#plugCount').textContent=n+' commandes · '+on+' actives';
  let html='';
  Object.keys(cats).sort().forEach(cat=>{
    html+='<div class="section-title">'+esc(cat)+'</div>';
    cats[cat].sort((a,b)=>a.name.localeCompare(b.name)).forEach(p=>{
      const al=(p.aliases&&p.aliases.length)?' <span class="jd" style="display:inline;margin:0">('+esc(p.aliases.join(', '))+')</span>':'';
      html+='<div class="contact '+(p.enabled?'on':'')+'"><div class="meta"><div class="nm">'+esc(p.name)+al+(p.enabled?' <span class="tag">ON</span>':'')+'</div><div class="jd">'+esc(p.desc||'')+'</div></div>'+
        '<label class="switch" title="Activer la commande"><input type="checkbox" aria-label="Activer '+esc(p.name)+'" data-p="'+esc(p.name)+'" '+(p.enabled?'checked':'')+'><span></span></label></div>';
    });
  });
  $('#pluglist').innerHTML=html||'<div class="empty"><span class="ei">⌨</span><b>Aucune commande</b><small>'+(q?'Aucun resultat.':'')+'</small></div>';
  $$('#pluglist input[data-p]').forEach(cb=>cb.onchange=async()=>{await api('/api/plugin',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({name:cb.dataset.p,enabled:cb.checked})});toast(cb.checked?'Commande activee':'Commande desactivee');loadPlugins();});
}
$('#plugq').oninput=()=>renderPlugins();
$('#pfSave').onclick=async()=>{await api('/api/settings',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({command_prefix:$('#pf_prefix').value||'.',commands_enabled:$('#pf_enabled').checked,commands_owner_only:$('#pf_owner').checked,commands_allow_others:$('#pf_others').checked})});const m=$('#pfMsg');if(m){m.hidden=false;setTimeout(()=>m.hidden=true,1400);}toast('Reglages commandes enregistres');loadPlugins();};

/* AUTOMATIONS */
async function loadAutomations(){
  const d=await api('/api/automations');if(!d)return;
  if(document.activeElement!==$('#afk_reason')){$('#afk_on').checked=!!d.afk;$('#afk_reason').value=d.afk_reason||'';$('#afk_cd').value=d.afk_cooldown_min;}
  // filtres
  const fl=d.filters||[];
  $('#fltList').innerHTML=fl.length?fl.map(f=>{
    const sc=f.scope==='__global__'?'🌍 global':('💬 '+esc((f.scope||'').split('@')[0]));
    return '<div class="contact"><div class="meta"><div class="nm">'+esc(f.trigger)+' <span class="tag">'+esc(f.mode)+'</span></div><div class="jd">'+sc+' → '+esc((f.reply||'').slice(0,50))+'</div></div>'+
      '<button class="miniicon danger" data-ft="'+esc(f.trigger)+'" data-fs="'+esc(f.scope)+'" title="Supprimer" aria-label="Supprimer le filtre">🗑</button></div>';
  }).join(''):'<div class="empty"><span class="ei">🔁</span><b>Aucun filtre</b><small>Ajoute un declencheur ci-dessus.</small></div>';
  $$('#fltList [data-ft]').forEach(b=>b.onclick=async()=>{await api('/api/filter',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action:'remove',scope:b.dataset.fs,trigger:b.dataset.ft})});toast('Filtre supprime');loadAutomations();});
  // rappels
  const rm=d.reminders||[];
  $('#remList').innerHTML=rm.length?rm.map(r=>{
    const t=new Date((r.due||0)*1000).toLocaleString('fr-FR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
    return '<div class="contact"><div class="meta"><div class="nm">#'+esc(r.id)+' · '+esc(t)+'</div><div class="jd">'+esc((r.message||'').slice(0,60))+'</div></div>'+
      '<button class="miniicon danger" data-rid="'+esc(r.id)+'" title="Annuler" aria-label="Annuler le rappel">🗑</button></div>';
  }).join(''):'<div class="empty"><span class="ei">⏰</span><b>Aucun rappel</b><small>Cree-les depuis un chat avec .reminder</small></div>';
  $$('#remList [data-rid]').forEach(b=>b.onclick=async()=>{await api('/api/reminder',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action:'cancel',id:b.dataset.rid})});toast('Rappel annule');loadAutomations();});
  // sudo
  const su=d.sudo||[];
  $('#sudoList').innerHTML=su.length?su.map(n=>'<div class="contact"><div class="meta"><div class="nm">'+esc(n)+'</div></div><button class="miniicon danger" data-sn="'+esc(n)+'" title="Retirer" aria-label="Retirer le numero">🗑</button></div>').join(''):'<div class="empty"><span class="ei">🔑</span><b>Aucun sudo</b></div>';
  $$('#sudoList [data-sn]').forEach(b=>b.onclick=async()=>{await api('/api/sudo',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action:'del',number:b.dataset.sn})});toast('Numero retire');loadAutomations();});
  // anti-delete / anti-edit
  if(document.activeElement!==$('#ad_on')){$('#ad_on').checked=!!d.antidelete;$('#ad_chat').checked=!!d.antidelete_in_chat;$('#ae_on').checked=!!d.antiedit;}
  $('#ad_on').onchange=()=>{api('/api/settings',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({antidelete:$('#ad_on').checked})});toast('Antidelete '+($('#ad_on').checked?'active':'desactive'));};
  $('#ad_chat').onchange=()=>{api('/api/settings',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({antidelete_in_chat:$('#ad_chat').checked})});toast('Preference enregistree');};
  $('#ae_on').onchange=()=>{api('/api/settings',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({antiedit:$('#ae_on').checked})});toast('Antiedit '+($('#ae_on').checked?'active':'desactive'));};
  // welcome / goodbye
  const gr=d.greets||[];
  $('#greetList').innerHTML=gr.length?gr.map((x,i)=>
    '<div class="contact" data-gi="'+i+'"><div class="meta"><div class="nm">'+(x.kind==='welcome'?'👋 Welcome':'🚪 Goodbye')+' · '+esc((x.group||'').split('@')[0])+'</div>'+
    '<input class="gmsg" style="margin-top:7px" value="'+esc(x.msg||'')+'" placeholder="message ({user} {group})" aria-label="Message"></div>'+
    '<label class="switch" title="Activer"><input type="checkbox" class="gon" aria-label="Activer" '+(x.on?'checked':'')+'><span></span></label></div>'
  ).join(''):'<div class="empty"><span class="ei">👋</span><b>Aucun groupe configure</b><small>Utilise .welcome / .goodbye dans le groupe.</small></div>';
  $$('#greetList .contact').forEach((row,idx)=>{const x=gr[idx];const save=()=>{api('/api/greet',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({kind:x.kind,group:x.group,on:row.querySelector('.gon').checked,msg:row.querySelector('.gmsg').value})});toast('Message enregistre');};row.querySelector('.gon').onchange=save;row.querySelector('.gmsg').onchange=save;});
}
$('#afkSave').onclick=async()=>{await api('/api/afk',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({enabled:$('#afk_on').checked,reason:$('#afk_reason').value,cooldown:$('#afk_cd').value})});toast('AFK enregistre');loadAutomations();refresh();};
$('#fltAdd').onclick=async()=>{const t=$('#flt_trig').value.trim(),r=$('#flt_rep').value.trim();if(!t||!r){toast('Declencheur et reponse requis','warn');return;}await api('/api/filter',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({scope:'__global__',trigger:t,reply:r,mode:$('#flt_mode').value})});$('#flt_trig').value='';$('#flt_rep').value='';toast('Filtre ajoute');loadAutomations();};
$('#sudoAdd').onclick=async()=>{const n=$('#sudo_num').value.trim();if(!n){toast('Numero requis','warn');return;}await api('/api/sudo',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({action:'add',number:n})});$('#sudo_num').value='';toast('Numero ajoute');loadAutomations();};

/* MEDIA */
const MPER=60;
const MICON={image:'🖼',video:'🎬',audio:'🎵',document:'📄',sticker:'🩷'};
let mediaPage=0, mediaTotal=0;
function fmtSize(n){n=+n||0;if(!n)return '';if(n<1024)return n+' o';if(n<1048576)return (n/1024).toFixed(0)+' Ko';return (n/1048576).toFixed(1)+' Mo';}
function mSkel(){let h='';for(let i=0;i<8;i++)h+='<div class="skmedia"><div class="skt"></div><div class="skb"><div class="sk" style="width:70%"></div><div class="sk" style="width:45%;margin-top:7px"></div></div></div>';return h;}
async function loadMedia(reset){
  if(reset)mediaPage=0;
  const grid=$('#mediaGrid');grid.innerHTML=mSkel();
  const type=$('#mtype').value, q=$('#mq').value;
  const d=await api('/api/media?type='+encodeURIComponent(type)+'&q='+encodeURIComponent(q)+'&page='+mediaPage);
  const items=d.items||[]; mediaTotal=d.total||0;
  const unit=(type==='statut')?'statut':'média';
  $('#mCount').textContent=mediaTotal+' '+unit+(mediaTotal>1?'s':'');
  if(!items.length){
    grid.innerHTML='<div class="empty" style="grid-column:1/-1"><span class="ei">🖼</span><b>Aucun média</b><small>'+((q||type)?'Aucun résultat pour ce filtre.':'Les médias échangés apparaîtront ici.')+'</small></div>';
    $('#mPager').innerHTML='';return;
  }
  grid.innerHTML=items.map(m=>{
    const base='/api/media/file?chat='+encodeURIComponent(m.chat_jid)+'&id='+encodeURIComponent(m.id);
    if(!m.type){ // statut texte (pas de media)
      return '<div class="mitem"><div class="mthumb"><span class="mph">💬</span></div>'+
        '<div class="mbody"><div class="mnm" title="'+esc(m.name)+'">'+esc((m.sender||'').split('@')[0]||m.name)+'</div>'+
        '<div class="mmeta">'+esc(fmtTime(m.time))+'</div>'+
        '<div class="mmeta" style="white-space:normal;-webkit-line-clamp:unset">'+esc(m.content||'—')+'</div>'+
        '</div></div>';
    }
    const t=esc(m.type||'document');
    const isImg=(m.type==='image'||m.type==='sticker');
    const thumb=isImg
      ? '<img loading="lazy" src="'+base+'&inline=1" alt="'+esc(m.filename||m.type)+'" onerror="this.onerror=null;this.outerHTML=\'<span class=\\\'mph\\\'>🚫</span>\'">'
      : '<span class="mph">'+(MICON[m.type]||'📎')+'</span>';
    const meta=esc((m.sender||'').split('@')[0]||'—')+' · '+esc(fmtTime(m.time))+(m.size?(' · '+esc(fmtSize(m.size))):'');
    return '<div class="mitem">'+
      '<div class="mthumb"><span class="mbadge '+t+'">'+t+'</span>'+thumb+'</div>'+
      '<div class="mbody"><div class="mnm" title="'+esc(m.name)+'">'+esc(m.name)+'</div>'+
      '<div class="mmeta" title="'+(esc(m.filename||''))+'">'+meta+'</div>'+
      '<div class="mdl">'+(isImg?'<a href="'+base+'&inline=1" target="_blank" rel="noopener">👁 Voir</a>':'')+
      '<a href="'+base+'" download>⬇ Charger</a></div>'+
      '</div></div>';
  }).join('');
  renderMediaPager();
}
function renderMediaPager(){
  const pages=Math.max(1,Math.ceil(mediaTotal/MPER)); const cur=mediaPage+1;
  $('#mPager').innerHTML=
    '<button class="btn btn-ghost" id="mPrev" '+(mediaPage<=0?'disabled':'')+'>← Précédent</button>'+
    '<span class="badge">Page '+cur+' / '+pages+'</span>'+
    '<button class="btn btn-ghost" id="mNext" '+(cur>=pages?'disabled':'')+'>Suivant →</button>';
  const p=$('#mPrev'),n=$('#mNext');
  if(p)p.onclick=()=>{if(mediaPage>0){mediaPage--;loadMedia();window.scrollTo({top:0,behavior:'smooth'});}};
  if(n)n.onclick=()=>{if(cur<pages){mediaPage++;loadMedia();window.scrollTo({top:0,behavior:'smooth'});}};
}
let mqt;$('#mq').oninput=()=>{clearTimeout(mqt);mqt=setTimeout(()=>loadMedia(true),280);};
$('#mtype').onchange=()=>loadMedia(true);
let mediaTimer=null;
function mediaLive(on){
  if(mediaTimer){clearInterval(mediaTimer);mediaTimer=null;}
  if(on){mediaTimer=setInterval(()=>{if(!document.hidden && !$('#p-media').hidden)loadMedia();},10000);}
}
$('#mAll').onclick=()=>{
  const links=$$('#mediaGrid .mdl a[download]');
  if(!links.length){toast('Rien à télécharger','warn');return;}
  toast('Téléchargement de '+links.length+' média'+(links.length>1?'s':'')+'…');
  let i=0;const step=()=>{if(i>=links.length)return;const a=links[i++];const tmp=document.createElement('a');tmp.href=a.getAttribute('href');tmp.download='';document.body.appendChild(tmp);tmp.click();tmp.remove();setTimeout(step,750);};step();
};

refresh();setInterval(refresh,3000);
</script>
</body></html>"""


# ---------------- serveur ----------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    _ALLOWED_HOSTS = ("127.0.0.1:8099", "localhost:8099")

    def _csrf_ok(self):
        # Anti-CSRF / anti DNS-rebinding : Host local, Content-Type JSON, Origin local
        host = (self.headers.get("Host") or "").lower()
        if host not in self._ALLOWED_HOSTS:
            return False
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return False
        origin = self.headers.get("Origin")
        if origin and origin.rstrip("/") not in ("http://127.0.0.1:8099", "http://localhost:8099"):
            return False
        return True

    def _body(self):
        try:
            n = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            return {}
        if n < 0 or n > 65536:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except Exception:
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        qs = parse_qs(urlparse(self.path).query)
        if path == "/" or path.startswith("/index"):
            return self._send(200, PAGE, "text/html")
        if path == "/api/state":
            return self._send(200, state())
        if path == "/api/contacts":
            return self._send(200, list_contacts(qs.get("q", [""])[0], qs.get("sort", ["recent"])[0]))
        if path == "/api/messages":
            jid = qs.get("jid", [""])[0]
            return self._send(200, conversation(jid) if jid else {"name": "", "messages": []})
        if path == "/api/chats":
            return self._send(200, chats_list(qs.get("q", [""])[0]))
        if path == "/api/thread":
            jid = qs.get("jid", [""])[0]
            limit = qs.get("limit", ["60"])[0]
            return self._send(200, thread_messages(jid, limit) if jid
                              else {"jid": "", "name": "", "is_group": False, "messages": []})
        if path == "/api/preview":
            jid = qs.get("jid", [""])[0]
            reply = None
            try:
                import brain
                reply = brain.preview_reply(jid) if jid else None
            except Exception as e:
                reply = "erreur: " + str(e)
            return self._send(200, {"reply": reply})
        if path == "/api/plugins":
            s = ns.load_settings()
            dis = set(s.get("plugins_disabled", []) or [])
            items = [dict(p, enabled=(p["name"] not in dis)) for p in plugins.all_plugins()]
            return self._send(200, {
                "prefix": s.get("command_prefix", "."),
                "commands_enabled": s.get("commands_enabled", True),
                "owner_only": s.get("commands_owner_only", True),
                "allow_others": s.get("commands_allow_others", False),
                "plugins": items,
            })
        if path == "/api/automations":
            s = ns.load_settings()
            a = ns.load_automations()
            flat = []
            for scope, lst in a.get("filters", {}).items():
                for f in lst:
                    flat.append({"scope": scope, "trigger": f.get("trigger"), "reply": f.get("reply"), "mode": f.get("mode", "contains")})
            greets = []
            for kind in ("welcome", "goodbye"):
                for grp, cfg in (a.get(kind, {}) or {}).items():
                    greets.append({"kind": kind, "group": grp, "on": bool(cfg.get("on")), "msg": cfg.get("msg", "")})
            return self._send(200, {
                "afk": s.get("afk"), "afk_reason": s.get("afk_reason", ""), "afk_cooldown_min": s.get("afk_cooldown_min", 30),
                "sudo": s.get("sudo", []), "broadcast_limit": s.get("broadcast_limit", 30),
                "filters_before_persona": s.get("filters_before_persona", True),
                "antidelete": s.get("antidelete", False), "antiedit": s.get("antiedit", False),
                "antidelete_in_chat": s.get("antidelete_in_chat", False),
                "filters": flat, "reminders": a.get("reminders", []), "greets": greets,
            })
        if path == "/api/media":
            return self._send(200, media_list(
                qs.get("type", [""])[0], qs.get("q", [""])[0], qs.get("page", ["0"])[0]))
        if path == "/api/media/file":
            return self._serve_media_file(qs)
        self._send(404, {"error": "not found"})

    def _media_unavailable(self, inline, msg):
        if inline:
            svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="140" height="140">'
                   '<rect width="100%" height="100%" fill="#d7dde6"/>'
                   '<text x="50%" y="46%" font-size="44" text-anchor="middle" dy=".35em" '
                   'fill="#8a97aa">?</text>'
                   '<text x="50%" y="74%" font-size="12" text-anchor="middle" '
                   'fill="#8a97aa">indisponible</text></svg>')
            data = svg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except Exception:
                pass
        else:
            self._send(502, {"error": "indisponible", "msg": msg})

    def _serve_media_file(self, qs):
        chat = qs.get("chat", [""])[0]
        msg_id = qs.get("id", [""])[0]
        inline = qs.get("inline", ["0"])[0].lower() in ("1", "true", "yes", "on")
        if not chat or not msg_id:
            return self._send(400, {"error": "chat/id requis"})
        media_type, filename = media_meta(chat, msg_id)
        try:
            local, err = bridge_download(msg_id, chat)
        except Exception as e:
            local, err = None, str(e)
        if not local or not os.path.exists(local):
            LOG.append("media file indisponible (%s): %s" % (msg_id, err))
            return self._media_unavailable(inline, err or "media indisponible")
        try:
            with open(local, "rb") as f:
                data = f.read()
        except Exception as e:
            return self._media_unavailable(inline, str(e))
        ctype = media_ctype(media_type, filename or local)
        name = safe_filename(filename or os.path.basename(local) or ("media_" + str(msg_id)))
        disp = "inline" if inline else "attachment"
        try:
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", '%s; filename="%s"' % (disp, name))
            self.send_header("Cache-Control", "private, max-age=300")
            self.end_headers()
            self.wfile.write(data)
        except Exception:
            pass

    def do_POST(self):
        if not self._csrf_ok():
            return self._send(403, {"ok": False, "error": "forbidden"})
        b = self._body()
        path = urlparse(self.path).path
        if path == "/api/toggle":
            ns.set_contact(b.get("jid"), {"enabled": bool(b.get("enabled"))})
            return self._send(200, {"ok": True})
        if path == "/api/contact":
            patch = {}
            if "enabled" in b:
                patch["enabled"] = bool(b["enabled"])
            if "tone" in b:
                patch["tone"] = str(b["tone"])[:400]
            if "notes" in b:
                patch["notes"] = str(b["notes"])[:800]
            if "length" in b and b["length"] in ("auto", "court", "long"):
                patch["length"] = b["length"]
            ns.set_contact(b.get("jid"), patch)
            return self._send(200, {"ok": True})
        if path == "/api/settings":
            allowed = {}
            m = {
                "owner_name": str, "model": str, "history_limit": int, "poll_seconds": int,
                "delay_min": int, "delay_max": int, "simulate_typing": bool,
                "active_hours_enabled": bool, "active_start": str, "active_end": str,
                "vacation_mode": bool, "vacation_message": str, "rate_per_hour": int,
                "allow_groups": bool, "persona_all": bool,
                "transcript_turns": int, "debounce_seconds": int,
                "skip_uncertain": bool, "skip_question_heuristic": bool,
                "command_prefix": str, "commands_enabled": bool,
                "commands_owner_only": bool, "commands_allow_others": bool,
                "afk": bool, "afk_reason": str, "afk_cooldown_min": int,
                "filters_before_persona": bool, "broadcast_limit": int,
                "antidelete": bool, "antiedit": bool, "antidelete_in_chat": bool,
                "warn_limit": int, "sticker_packname": str, "timezone": str,
                "cmd_reaction": bool, "auto_mention": bool, "alwaysonline": bool,
                "rejectcall": bool, "send_read": bool, "antibot": bool,
            }
            for k, caster in m.items():
                if k in b:
                    try:
                        allowed[k] = caster(b[k]) if caster is not bool else bool(b[k])
                    except Exception:
                        pass
            ns.save_settings(allowed)
            return self._send(200, {"ok": True})
        if path == "/api/pause":
            ns.save_settings({"paused": bool(b.get("paused"))})
            return self._send(200, {"ok": True})
        if path == "/api/plugin":
            name = b.get("name")
            s = ns.load_settings()
            dis = set(s.get("plugins_disabled", []) or [])
            if b.get("enabled"):
                dis.discard(name)
            else:
                dis.add(name)
            ns.save_settings({"plugins_disabled": sorted(dis)})
            return self._send(200, {"ok": True})
        if path == "/api/afk":
            up = {"afk": bool(b.get("enabled"))}
            if "reason" in b:
                up["afk_reason"] = str(b["reason"])[:300]
            if "cooldown" in b:
                try:
                    up["afk_cooldown_min"] = int(b["cooldown"])
                except Exception:
                    pass
            ns.save_settings(up)
            return self._send(200, {"ok": True})
        if path == "/api/filter":
            scope = b.get("scope") or ns.GLOBAL_KEY
            if b.get("action") == "remove":
                n = ns.remove_filter(scope, b.get("trigger", ""))
                return self._send(200, {"ok": True, "removed": n})
            trig = (b.get("trigger") or "").strip()
            rep = (b.get("reply") or "").strip()
            if not trig or not rep:
                return self._send(200, {"ok": False, "msg": "trigger/reply requis"})
            ns.add_filter(scope, trig, rep, b.get("mode", "contains"))
            return self._send(200, {"ok": True})
        if path == "/api/reminder":
            if b.get("action") == "cancel":
                n = ns.cancel_reminder(b.get("id", ""))
                return self._send(200, {"ok": True, "removed": n})
            return self._send(200, {"ok": False})
        if path == "/api/sudo":
            num = "".join(c for c in str(b.get("number", "")) if c.isdigit())
            cur = set(ns.load_settings().get("sudo", []))
            if b.get("action") == "del":
                cur.discard(num)
            elif num:
                cur.add(num)
            ns.save_settings({"sudo": sorted(cur)})
            return self._send(200, {"ok": True})
        if path == "/api/greet":
            kind = b.get("kind")
            if kind in ("welcome", "goodbye") and b.get("group"):
                ns.set_greet(kind, b.get("group"), on=b.get("on"),
                             msg=(b.get("msg") if "msg" in b else None))
                return self._send(200, {"ok": True})
            return self._send(200, {"ok": False})
        if path == "/api/brain":
            if b.get("action") == "start":
                ok, msg = start_brain("dry" if b.get("mode") == "dry" else "real")
            else:
                ok, msg = stop_brain()
            return self._send(200, {"ok": ok, "msg": msg})
        if path == "/api/send":
            jid = (b.get("jid") or "").strip()
            msg = (b.get("message") or "").strip()[:4096]
            if not jid or not msg:
                return self._send(200, {"ok": False, "msg": "jid/message requis"})
            try:
                rcpt = ns.send_recipient(jid, ns.load_lidmap())
                payload = json.dumps({"recipient": rcpt, "message": msg}).encode("utf-8")
                req = urllib.request.Request(ns.bridge_url() + "/api/send", data=payload,
                                             headers={"content-type": "application/json"}, method="POST")
                with urllib.request.urlopen(req, timeout=15) as r:
                    r.read()
                return self._send(200, {"ok": True})
            except Exception as e:
                return self._send(200, {"ok": False, "msg": str(e)})
        self._send(404, {"error": "not found"})


def main():
    print("NOVA Control Panel  ->  http://localhost:%d" % PORT)
    print("(Ctrl+C pour arreter le panneau)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
