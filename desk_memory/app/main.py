"""Desk Memory: web server, scanner and AI note-filing for the Home Assistant add-on."""
import base64
import copy
import hashlib
import json
import mimetypes
import os
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import ai
from net import HttpError, request
from sources import Microsoft, SourceError, Zoho
from store import Store

DATA = Path(os.environ.get("DATA_DIR", "/data"))
STATIC = Path(__file__).parent / "static"
PORT = int(os.environ.get("PORT", "8099"))
INGRESS_IP = "172.30.32.2"
DAY = 86400 * 1000

DATA.mkdir(parents=True, exist_ok=True)
store = Store(str(DATA / "desk_memory.db"))

DEFAULTS = {
    "ai": {"provider": "none", "model": "", "api_key": "", "base_url": "", "temperature": 0.2, "context": 16384},
    "microsoft": {"client_id": "", "tenant": "organizations", "teams": True, "mail": True},
    "zoho": {"dc": "eu", "client_id": "", "client_secret": "", "org_id": "", "read_comments": True},
    "my_name": "",
    "stale_days": 14,
    "scan_interval": 15,
    "first_scan_days": 14,
    "notify": True,
}
SECRETS = [("ai", "api_key"), ("zoho", "client_secret")]


def log(*a):
    print("[desk_memory]", *a, flush=True)


def now_ms():
    return int(time.time() * 1000)


def merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge(out[k], v)
        else:
            out[k] = v
    return out


def settings():
    return merge(DEFAULTS, store.get("settings", {}))


def apply_addon_options():
    """Values from the add-on's Configuration tab win when they change, then the Settings page can edit them."""
    try:
        opts = json.loads((DATA / "options.json").read_text())
    except (OSError, ValueError):
        return
    h = hashlib.sha256(json.dumps(opts, sort_keys=True).encode()).hexdigest()
    if store.get("options_hash") == h:
        return
    s = store.get("settings", {})
    a = s.setdefault("ai", {})
    for opt, key in (("ai_provider", "provider"), ("ai_model", "model"), ("ai_api_key", "api_key"), ("ai_base_url", "base_url")):
        if opts.get(opt):
            a[key] = opts[opt]
    if "scan_interval_minutes" in opts:
        s["scan_interval"] = int(opts["scan_interval_minutes"])
    store.set("settings", s)
    store.set("options_hash", h)
    log("Applied add-on configuration options")


def addon_option(name, default=None):
    try:
        return json.loads((DATA / "options.json").read_text()).get(name, default)
    except (OSError, ValueError):
        return default


def public_settings():
    s = settings()
    for sec, key in SECRETS:
        s[sec]["has_" + key] = bool(s[sec].get(key))
        s[sec][key] = ""
    return s


def save_settings(new):
    cur = store.get("settings", {})
    for sec, key in SECRETS:  # blank secret = keep the stored one
        if isinstance(new.get(sec), dict) and not new[sec].get(key):
            new[sec][key] = (cur.get(sec) or {}).get(key, "")
        if isinstance(new.get(sec), dict):
            new[sec].pop("has_" + key, None)
    store.set("settings", merge(merge(DEFAULTS, cur), new))


ms = Microsoft(store, settings)
zoho = Zoho(store, settings)

# ------------------------------------------------------------------ AI note filing
CATS = {"rule", "opportunity", "task", "followup", "fyi"}
RULES = """You are the memory of a support engineer at OptimiDoc who works customer tickets in Zoho Desk. Their name is {me}.
From the items (Teams chats, emails, Zoho ticket comments, or things they typed), keep only what is worth remembering later:
- rule: an instruction about how things should be done from now on (formats, processes, naming, who to escalate to).
- opportunity: a sales rep or customer raising a new deal, pilot, quote, trial or prospect.
- task: work someone has to do, or a handover. owner = who is doing it ("Me" if {me} is asked or promised to do it).
- followup: someone chasing progress on a ticket, or a promise to come back to someone.
- fyi: useful facts that are none of the above.
Skip greetings, chit-chat, newsletters, marketing and automated notifications. One message can hold several notes, e.g. a rule followed by an unrelated question: file them separately.
Put Zoho ticket numbers into "tickets" as "#number". If an item continues an existing open note, set updatesNoteId to that note's id instead of creating a duplicate.
Whenever you are not sure whether something should be kept, what exactly the rule is, or who owns the work, set confidence below 0.7 and write one short question for {me}.
Return JSON only, in this form:
{{"notes":[{{"itemKey":"key in [brackets] of the item it came from","category":"rule|opportunity|task|followup|fyi","title":"max 10 words","detail":"1-3 sentences: the actual instruction or fact, with names","from":"who said it and where (Teams/Email/Zoho)","owner":"Me | a person's name | empty","status":"open|waiting|done","tickets":["#1234"],"confidence":0.0,"question":"short question if unsure, else empty","updatesNoteId":"id of an existing open note, else empty"}}]}}
Return {{"notes":[]}} if nothing is worth keeping."""


def my_name():
    s = settings()
    return s.get("my_name") or (store.get("ms_me") or {}).get("name") or "the user"


def context_json():
    notes = [n for n in store.notes() if n.get("status") != "done"]
    notes.sort(key=lambda n: n.get("lastTouched", 0))
    tix = sorted(store.tickets(), key=lambda t: t.get("lastActivity") or "")[-60:]
    return json.dumps({"openNotes": [{"id": n["id"], "category": n["category"], "title": n["title"], "tickets": n.get("tickets", [])} for n in notes[-40:]],
                       "knownTickets": [{"number": t["number"], "subject": t["subject"]} for t in tix]})


def file_items(items, source_label):
    """Ask the AI to turn items into notes. Returns saved notes. Raises ai.AiError."""
    cfg = settings()["ai"]
    saved, batch, size = [], [], 0
    batches = []
    for it in items:
        if batch and size + len(it["text"]) > 14000:
            batches.append(batch)
            batch, size = [], 0
        batch.append(it)
        size += len(it["text"])
    if batch:
        batches.append(batch)
    for b in batches:
        user = "Existing context: " + context_json() + f"\n\nItems from {source_label}:\n" + \
               "\n\n".join(f"[{it['key']}]\n{it['text']}" for it in b)
        out = ai.chat(cfg, RULES.format(me=my_name()), user)
        by_key = {it["key"]: it for it in b}
        for r in (out.get("notes") or []) if isinstance(out, dict) else []:
            if not isinstance(r, dict) or not r.get("title"):
                continue
            src = by_key.get(str(r.get("itemKey")), b[0])
            tickets = [("#" + str(x).lstrip("#")) for x in (r.get("tickets") or []) if str(x).strip()][:10]
            existing = store.note(str(r.get("updatesNoteId") or "")) if r.get("updatesNoteId") else None
            if existing:
                existing["detail"] = (existing.get("detail", "") + "\n" + time.strftime("%d %b") + ": " + str(r.get("detail", ""))).strip()
                existing["tickets"] = sorted(set(existing.get("tickets", []) + tickets))
                existing["lastTouched"] = now_ms()
                if r.get("status") in ("open", "waiting", "done"):
                    existing["status"] = r["status"]
                saved.append(store.put_note(existing))
                continue
            try:
                conf = float(r.get("confidence", 0))
            except (TypeError, ValueError):
                conf = 0
            saved.append(store.put_note({
                "id": str(uuid.uuid4()), "category": r.get("category") if r.get("category") in CATS else "fyi",
                "title": str(r["title"])[:140], "detail": str(r.get("detail", "")), "from": str(r.get("from") or source_label),
                "owner": str(r.get("owner") or ""), "status": r.get("status") if r.get("status") in ("open", "waiting", "done") else "open",
                "tickets": tickets, "needsReview": conf < 0.7, "question": str(r.get("question") or ""),
                "createdAt": now_ms(), "lastTouched": now_ms(), "source": source_label, "link": src.get("link", "")}))
    return saved


# ------------------------------------------------------------------ scanning
scan_lock = threading.Lock()
scan_state = {k: {"state": "idle"} for k in ("teams", "mail", "zoho")}
scan_running = {"on": False, "started": 0}


def last_scan(key):
    s = store.get("last_scan", {})
    return s.get(key) or now_ms() - settings()["first_scan_days"] * DAY


def set_last_scan(key, ms_):
    s = store.get("last_scan", {})
    s[key] = ms_
    store.set("last_scan", s)


def run_source(key):
    st = scan_state[key] = {"state": "running", "at": now_ms()}
    started = now_ms()
    since = last_scan(key) - 5 * 60 * 1000  # small overlap; duplicates are skipped by the seen table
    s = settings()
    try:
        if key == "zoho":
            if not zoho.status()["connected"]:
                scan_state[key] = {"state": "off", "message": "Not connected"}
                return 0
            tickets = zoho.tickets()
            for t in tickets:
                store.put_ticket(t)
            items = []
            if s["zoho"].get("read_comments"):
                changed = [t for t in tickets if (t.get("lastActivity") or "") and _ms(t["lastActivity"]) > since][:15]
                for t in changed:
                    it = zoho.comments(t, since)
                    if it:
                        items.append(it)
            found = len(tickets)
            label = "Zoho Desk"
        else:
            if not ms.status()["connected"]:
                scan_state[key] = {"state": "off", "message": "Not connected"}
                return 0
            if not s["microsoft"].get(key, True):
                scan_state[key] = {"state": "off", "message": "Turned off in Settings"}
                return 0
            items = ms.chats(since) if key == "teams" else ms.mail(since)
            found = len(items)
            label = "Teams" if key == "teams" else "Outlook"
        fresh_keys = set(store.unseen([it["key"] for it in items]))
        fresh = [it for it in items if it["key"] in fresh_keys]
        new_notes = []
        if fresh and s["ai"]["provider"] != "none":
            new_notes = file_items(fresh, label)
            store.mark_seen([it["key"] for it in fresh])
        elif fresh:
            st_msg = f"{len(fresh)} new items, but AI is off so nothing was filed."
            scan_state[key] = {"state": "ok", "at": now_ms(), "found": found, "new": 0, "message": st_msg}
            set_last_scan(key, started)
            return 0
        set_last_scan(key, started)
        scan_state[key] = {"state": "ok", "at": now_ms(), "found": found, "new": len(new_notes),
                           "review": sum(1 for n in new_notes if n.get("needsReview"))}
        return len(new_notes)
    except (SourceError, ai.AiError, HttpError) as e:
        scan_state[key] = {"state": "error", "at": now_ms(), "message": str(e)}
        log(key, "scan failed:", e)
    except Exception as e:  # keep the scanner alive
        scan_state[key] = {"state": "error", "at": now_ms(), "message": f"Unexpected error: {e}"}
        traceback.print_exc()
    return 0


def _ms(s):
    from sources import to_ms
    return to_ms(s) or 0


def scan_all(keys=("teams", "mail", "zoho")):
    if not scan_lock.acquire(blocking=False):
        return False
    scan_running.update(on=True, started=now_ms())
    try:
        for k in keys:
            scan_state[k] = {"state": "queued"}
        for k in keys:
            run_source(k)
        store.set("last_full_scan", now_ms())
        notify_if_needed()
    finally:
        scan_running["on"] = False
        scan_lock.release()
    return True


def notify_if_needed():
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token or not settings().get("notify"):
        return
    review = sum(1 for n in store.notes() if n.get("needsReview"))
    if review == store.get("notified_review", 0):
        return
    store.set("notified_review", review)
    try:
        if review:
            request("POST", "http://supervisor/core/api/services/persistent_notification/create",
                    headers={"Authorization": "Bearer " + token},
                    body={"notification_id": "desk_memory_review", "title": "Desk Memory",
                          "message": f"{review} note{'s' if review != 1 else ''} need you to check them. Open Desk Memory from the sidebar."})
        else:
            request("POST", "http://supervisor/core/api/services/persistent_notification/dismiss",
                    headers={"Authorization": "Bearer " + token}, body={"notification_id": "desk_memory_review"})
    except HttpError as e:
        log("notification failed:", e)


def scheduler():
    time.sleep(20)
    while True:
        try:
            iv = int(settings().get("scan_interval") or 0)
            last = store.get("last_full_scan", 0)
            if iv > 0 and now_ms() - last >= iv * 60 * 1000 and (ms.status()["connected"] or zoho.status()["connected"]):
                log("Scheduled scan")
                scan_all()
        except Exception:
            traceback.print_exc()
        time.sleep(30)


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "DeskMemory"

    def log_message(self, fmt, *args):
        pass

    def _allowed(self):
        if self.client_address[0] == INGRESS_IP:
            return True
        pw = addon_option("access_password") or os.environ.get("ACCESS_PASSWORD", "")
        if not pw:
            return os.environ.get("DEV_OPEN") == "1"
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, _, given = base64.b64decode(h[6:]).decode().partition(":")
                return given == pw
            except ValueError:
                return False
        return False

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(min(n, 2_000_000)))
        except ValueError:
            return {}

    def _guard(self):
        if self._allowed():
            return True
        if self.client_address[0] != INGRESS_IP and (addon_option("access_password") or os.environ.get("ACCESS_PASSWORD")):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Desk Memory"')
            self.end_headers()
        else:
            self._send(403, b"Open Desk Memory from the Home Assistant sidebar, or set access_password to use the port directly.", "text/plain")
        return False

    def do_GET(self):
        if not self._guard():
            return
        path = self.path.split("?")[0]
        if path.startswith("/api/"):
            return self._api("GET", path[5:], {})
        rel = "index.html" if path in ("/", "") else path.lstrip("/")
        f = (STATIC / rel).resolve()
        if not str(f).startswith(str(STATIC.resolve())) or not f.is_file():
            f = STATIC / "index.html"
        self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")

    def do_POST(self):
        if not self._guard():
            return
        path = self.path.split("?")[0]
        if not path.startswith("/api/"):
            return self._send(404, {"error": "not found"})
        self._api("POST", path[5:], self._body())

    def do_DELETE(self):
        if not self._guard():
            return
        self._api("DELETE", self.path.split("?")[0][5:], {})

    def _api(self, method, route, body):
        try:
            res = route_api(method, route, body)
            if res is None:
                return self._send(404, {"error": "not found"})
            self._send(200, res)
        except (ai.AiError, SourceError, HttpError) as e:
            self._send(400, {"error": str(e)})
        except Exception as e:
            traceback.print_exc()
            self._send(500, {"error": f"Unexpected error: {e}"})


def state():
    return {"notes": store.notes(), "tickets": store.tickets(), "settings": public_settings(),
            "providers": {k: v["label"] for k, v in ai.PROVIDERS.items()},
            "microsoft": ms.status(), "zoho": zoho.status(), "me": my_name(),
            "scan": {"running": scan_running["on"], "sources": scan_state, "last": store.get("last_scan", {})},
            "lastVisit": store.get("last_visit")}


def ai_cfg_from(body):
    """Use unsaved AI settings from the form, falling back to the stored key."""
    cfg = merge(settings()["ai"], body.get("ai") or {})
    if not (body.get("ai") or {}).get("api_key"):
        cfg["api_key"] = settings()["ai"].get("api_key", "")
    return cfg


def route_api(method, route, body):
    if method == "GET" and route == "state":
        return state()
    if method == "GET" and route == "status":
        return {"running": scan_running["on"], "sources": scan_state, "microsoft": ms.status(), "zoho": zoho.status()}
    if method == "POST" and route == "visit":
        prev = store.get("last_visit")
        store.set("last_visit", now_ms())
        return {"previous": prev}
    if method == "POST" and route == "notes":
        n = body.get("note") or {}
        if not n.get("id"):
            n["id"] = str(uuid.uuid4())
        n.setdefault("createdAt", now_ms())
        n["category"] = n.get("category") if n.get("category") in CATS else "fyi"
        saved = store.put_note(n)
        notify_if_needed()
        return {"note": saved}
    if method == "DELETE" and route.startswith("notes/"):
        store.del_note(route[6:])
        notify_if_needed()
        return {"ok": True}
    if method == "POST" and route == "capture":
        text = str(body.get("text") or "").strip()
        if not text:
            raise ai.AiError("Nothing to file.")
        notes = file_items([{"key": "manual", "text": "TYPED BY ME:\n" + text[:8000], "link": ""}], "Captured by me")
        notify_if_needed()
        return {"notes": notes}
    if method == "POST" and route == "scan":
        keys = [k for k in (body.get("sources") or ["teams", "mail", "zoho"]) if k in scan_state]
        if scan_running["on"]:
            return {"started": False, "message": "A scan is already running."}
        threading.Thread(target=scan_all, args=(tuple(keys),), daemon=True).start()
        return {"started": True}
    if method == "POST" and route == "settings":
        save_settings(body.get("settings") or {})
        return {"settings": public_settings()}
    if method == "POST" and route == "ai/models":
        return {"models": ai.list_models(ai_cfg_from(body))}
    if method == "POST" and route == "ai/test":
        cfg = ai_cfg_from(body)
        t = time.time()
        ai.test(cfg)
        return {"ok": True, "seconds": round(time.time() - t, 1)}
    if method == "POST" and route == "microsoft/start":
        return ms.start_sign_in()
    if method == "POST" and route == "microsoft/disconnect":
        ms.disconnect()
        return ms.status()
    if method == "POST" and route == "zoho/connect":
        return zoho.connect(str(body.get("code") or ""))
    if method == "POST" and route == "zoho/disconnect":
        zoho.disconnect()
        return zoho.status()
    return None


if __name__ == "__main__":
    import signal
    import sys
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # stop promptly when Home Assistant stops the add-on
    apply_addon_options()
    threading.Thread(target=scheduler, daemon=True).start()
    log(f"Web app listening on port {PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
