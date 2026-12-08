"""Microsoft 365 (Teams chats + Outlook) via Microsoft Graph, and Zoho Desk."""
import html
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone

from net import HttpError, request

GRAPH = "https://graph.microsoft.com/v1.0"
# Microsoft's public "Microsoft Graph Command Line Tools" app. Works for device sign-in
# without registering your own app; replace it in Settings if your IT team prefers.
DEFAULT_MS_CLIENT = "14d82eec-204b-4c2f-b7e8-296a70dab67e"
MS_SCOPES = "offline_access User.Read Mail.Read Chat.Read"

ZOHO_DC = {
    "eu": ("https://accounts.zoho.eu", "https://desk.zoho.eu"),
    "com": ("https://accounts.zoho.com", "https://desk.zoho.com"),
    "in": ("https://accounts.zoho.in", "https://desk.zoho.in"),
    "com.au": ("https://accounts.zoho.com.au", "https://desk.zoho.com.au"),
    "jp": ("https://accounts.zoho.jp", "https://desk.zoho.jp"),
    "ca": ("https://accounts.zohocloud.ca", "https://desk.zohocloud.ca"),
}


def iso(ms):
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_ms(s):
    if not s:
        return None
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return None


def strip_html(s):
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s or "")
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- Microsoft
class Microsoft:
    def __init__(self, store, settings_fn):
        self.store, self.settings = store, settings_fn
        self.flow = None  # current device-code sign-in

    def _cfg(self):
        s = self.settings().get("microsoft", {})
        return s.get("client_id") or DEFAULT_MS_CLIENT, s.get("tenant") or "organizations"

    def status(self):
        t = self.store.get("ms_tokens")
        f = self.flow
        return {
            "connected": bool(t),
            "account": self.store.get("ms_me"),
            "signing_in": f and {k: f.get(k) for k in ("user_code", "verification_uri", "state", "error")},
        }

    def start_sign_in(self):
        client, tenant = self._cfg()
        r = request("POST", f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/devicecode",
                    form={"client_id": client, "scope": MS_SCOPES})
        self.flow = {"user_code": r["user_code"], "verification_uri": r["verification_uri"], "state": "waiting",
                     "device_code": r["device_code"], "interval": int(r.get("interval", 5)),
                     "expires": time.time() + int(r.get("expires_in", 900))}
        threading.Thread(target=self._poll, args=(self.flow, client, tenant), daemon=True).start()
        return self.status()

    def _poll(self, flow, client, tenant):
        while time.time() < flow["expires"] and self.flow is flow:
            time.sleep(flow["interval"])
            try:
                r = request("POST", f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                            form={"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                  "client_id": client, "device_code": flow["device_code"]})
            except HttpError as e:
                err = e.body.get("error") if isinstance(e.body, dict) else ""
                if err == "authorization_pending":
                    continue
                if err == "slow_down":
                    flow["interval"] += 5
                    continue
                desc = e.body.get("error_description", "") if isinstance(e.body, dict) else str(e.body)
                flow.update(state="failed", error=desc.split("\r\n")[0][:300] or err)
                return
            self._save_tokens(r)
            try:
                me = request("GET", GRAPH + "/me?$select=displayName,mail,userPrincipalName", headers=self._auth())
                self.store.set("ms_me", {"name": me.get("displayName"), "email": me.get("mail") or me.get("userPrincipalName")})
            except HttpError:
                pass
            flow["state"] = "done"
            self.flow = None
            return
        if self.flow is flow:
            flow.update(state="failed", error="The sign-in code expired. Start again.")

    def disconnect(self):
        self.store.delete("ms_tokens")
        self.store.delete("ms_me")
        self.flow = None

    def _save_tokens(self, r):
        old = self.store.get("ms_tokens") or {}
        self.store.set("ms_tokens", {"access": r["access_token"], "refresh": r.get("refresh_token") or old.get("refresh"),
                                     "exp": time.time() + int(r.get("expires_in", 3600)) - 120})

    def _auth(self):
        t = self.store.get("ms_tokens")
        if not t:
            raise SourceError("Microsoft 365 isn't connected. Sign in on the Connections tab.")
        if time.time() > t["exp"]:
            client, tenant = self._cfg()
            try:
                r = request("POST", f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                            form={"grant_type": "refresh_token", "client_id": client,
                                  "refresh_token": t["refresh"], "scope": MS_SCOPES})
            except HttpError as e:
                raise SourceError("Your Microsoft sign-in has expired. Sign in again on the Connections tab. (" + str(e)[:160] + ")") from None
            self._save_tokens(r)
            t = self.store.get("ms_tokens")
        return {"Authorization": "Bearer " + t["access"]}

    def _get(self, url):
        try:
            return request("GET", url if url.startswith("http") else GRAPH + url, headers=self._auth())
        except HttpError as e:
            msg = e.body.get("error", {}).get("message") if isinstance(e.body, dict) else str(e.body)
            if e.status == 403:
                raise SourceError("Microsoft refused access (403). Your organisation may need an admin to allow Mail.Read / Chat.Read for this app. " + str(msg)[:200]) from None
            raise SourceError(f"Microsoft Graph error {e.status}: {str(msg)[:200]}") from None

    def mail(self, since_ms):
        """New emails in Inbox and Sent Items since since_ms. Returns items for the AI."""
        items = []
        sel = "id,subject,from,toRecipients,receivedDateTime,bodyPreview,body,webLink,conversationId"
        for folder in ("inbox", "sentitems"):
            f = urllib.parse.quote(f"receivedDateTime ge {iso(since_ms)}")
            r = self._get(f"/me/mailFolders/{folder}/messages?$top=40&$orderby=receivedDateTime%20desc&$filter={f}&$select={sel}")
            for m in r.get("value", []):
                frm = ((m.get("from") or {}).get("emailAddress") or {})
                to = ", ".join(((x.get("emailAddress") or {}).get("name") or "") for x in m.get("toRecipients", []))
                body = strip_html((m.get("body") or {}).get("content", "")) or m.get("bodyPreview", "")
                items.append({"key": "mail:" + m["id"], "when": m.get("receivedDateTime"),
                              "link": m.get("webLink") if str(m.get("webLink", "")).startswith("https://") else "",
                              "text": f"EMAIL ({'sent by me' if folder == 'sentitems' else 'received'}) {m.get('receivedDateTime')}\n"
                                      f"From: {frm.get('name')} <{frm.get('address')}>\nTo: {to}\nSubject: {m.get('subject')}\n{body[:2500]}"})
        return items

    def chats(self, since_ms):
        """New Teams chat messages since since_ms, grouped per chat so the AI sees the conversation."""
        items = []
        r = self._get("/me/chats?$expand=lastMessagePreview&$top=50")
        chats = [c for c in r.get("value", [])
                 if (to_ms((c.get("lastMessagePreview") or {}).get("createdDateTime")) or 0) > since_ms]
        for c in chats[:25]:
            msgs = self._get(f"/me/chats/{c['id']}/messages?$top=40").get("value", [])
            new = []
            for m in msgs:
                if m.get("messageType") != "message" or (to_ms(m.get("createdDateTime")) or 0) <= since_ms:
                    continue
                who = (((m.get("from") or {}).get("user") or {}).get("displayName")) or "Someone"
                text = strip_html((m.get("body") or {}).get("content", ""))
                if text:
                    new.append((m["createdDateTime"], who, text[:1500], m["id"]))
            if not new:
                continue
            new.sort()
            name = c.get("topic") or ("Group chat" if c.get("chatType") == "group" else "1:1 chat")
            link = c.get("webUrl") if str(c.get("webUrl", "")).startswith("https://") else ""
            body = "\n".join(f"[{t}] {w}: {x}" for t, w, x, _ in new)
            items.append({"key": "teams:" + c["id"] + ":" + new[-1][3], "when": new[-1][0], "link": link,
                          "text": f"TEAMS CHAT '{name}'\n{body[:6000]}", "msg_keys": ["teamsmsg:" + i for *_, i in new]})
        return items


# ---------------------------------------------------------------- Zoho Desk
class Zoho:
    def __init__(self, store, settings_fn):
        self.store, self.settings = store, settings_fn

    def _cfg(self):
        z = self.settings().get("zoho", {})
        acc, desk = ZOHO_DC.get(z.get("dc") or "eu", ZOHO_DC["eu"])
        return z, acc, desk

    def status(self):
        t = self.store.get("zoho_tokens")
        return {"connected": bool(t), "org": self.store.get("zoho_org")}

    def connect(self, grant_code):
        z, acc, desk = self._cfg()
        if not z.get("client_id") or not z.get("client_secret"):
            raise SourceError("Save your Zoho client ID and client secret first.")
        try:
            r = request("POST", acc + "/oauth/v2/token",
                        form={"code": grant_code.strip(), "client_id": z["client_id"], "client_secret": z["client_secret"],
                              "grant_type": "authorization_code"})
        except HttpError as e:
            raise SourceError(f"Zoho rejected the code: {e}") from None
        if not isinstance(r, dict) or "refresh_token" not in r:
            err = r.get("error") if isinstance(r, dict) else r
            raise SourceError(f"Zoho didn't return a refresh token ({err}). Codes expire after a few minutes; generate a new one.")
        self.store.set("zoho_tokens", {"refresh": r["refresh_token"], "access": r["access_token"],
                                       "exp": time.time() + int(r.get("expires_in", 3600)) - 120})
        orgs = self._get("/api/v1/organizations").get("data", [])
        if not orgs:
            raise SourceError("Connected, but no Zoho Desk organisation was found for this account.")
        want = str(z.get("org_id") or "")
        org = next((o for o in orgs if str(o.get("id")) == want), orgs[0])
        self.store.set("zoho_org", {"id": str(org["id"]), "name": org.get("companyName") or org.get("portalName"),
                                    "all": [{"id": str(o["id"]), "name": o.get("companyName")} for o in orgs]})
        return self.status()

    def disconnect(self):
        self.store.delete("zoho_tokens")
        self.store.delete("zoho_org")

    def _auth(self):
        t = self.store.get("zoho_tokens")
        if not t:
            raise SourceError("Zoho Desk isn't connected. Set it up on the Connections tab.")
        if time.time() > t["exp"]:
            z, acc, _ = self._cfg()
            try:
                r = request("POST", acc + "/oauth/v2/token",
                            form={"refresh_token": t["refresh"], "client_id": z.get("client_id"),
                                  "client_secret": z.get("client_secret"), "grant_type": "refresh_token"})
            except HttpError as e:
                raise SourceError(f"Couldn't refresh the Zoho sign-in: {e}") from None
            if "access_token" not in (r or {}):
                raise SourceError(f"Zoho sign-in has expired ({(r or {}).get('error')}). Connect Zoho again.")
            t.update(access=r["access_token"], exp=time.time() + int(r.get("expires_in", 3600)) - 120)
            self.store.set("zoho_tokens", t)
        h = {"Authorization": "Zoho-oauthtoken " + t["access"]}
        org = self.store.get("zoho_org")
        if org:
            h["orgId"] = org["id"]
        return h

    def _get(self, path):
        _, _, desk = self._cfg()
        try:
            return request("GET", desk + path, headers=self._auth()) or {}
        except HttpError as e:
            msg = e.body.get("message") if isinstance(e.body, dict) else str(e.body)
            raise SourceError(f"Zoho Desk error {e.status}: {str(msg)[:200]}") from None

    def tickets(self, limit=100):
        out = []
        for t in self._get(f"/api/v1/tickets?limit={min(limit, 100)}&sortBy=-modifiedTime&include=assignee").get("data", []):
            a = t.get("assignee") or {}
            url = t.get("webUrl") if str(t.get("webUrl", "")).startswith("https://") else ""
            out.append({"id": str(t["id"]), "number": "#" + str(t.get("ticketNumber") or t["id"]),
                        "subject": t.get("subject") or "", "status": t.get("status") or t.get("statusType") or "",
                        "assignee": " ".join(x for x in (a.get("firstName"), a.get("lastName")) if x),
                        "lastActivity": t.get("modifiedTime") or t.get("customerResponseTime") or t.get("createdTime"),
                        "url": url})
        return out

    def comments(self, ticket, since_ms):
        r = self._get(f"/api/v1/tickets/{ticket['id']}/comments?limit=20&sortBy=-commentedTime")
        new = []
        for c in r.get("data", []):
            if (to_ms(c.get("commentedTime")) or 0) <= since_ms:
                continue
            who = (c.get("commenter") or {}).get("name") or "Someone"
            text = strip_html(c.get("content", ""))
            if text:
                new.append((c.get("commentedTime"), who, text[:1500], str(c.get("id"))))
        if not new:
            return None
        new.sort()
        body = "\n".join(f"[{t}] {w}: {x}" for t, w, x, _ in new)
        return {"key": f"zoho:{ticket['id']}:{new[-1][3]}", "when": new[-1][0], "link": ticket.get("url", ""),
                "text": f"ZOHO DESK TICKET {ticket['number']} '{ticket['subject']}' (status {ticket['status']}, assignee {ticket['assignee'] or 'none'}) internal comments:\n{body[:6000]}"}
