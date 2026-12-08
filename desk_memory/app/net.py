"""Tiny HTTP client on the standard library."""
import json
import urllib.error
import urllib.parse
import urllib.request


class HttpError(Exception):
    def __init__(self, status, body, url):
        self.status, self.body, self.url = status, body, url
        super().__init__(f"HTTP {status} from {urllib.parse.urlsplit(url).netloc}: {str(body)[:300]}")


def request(method, url, headers=None, body=None, form=None, timeout=90):
    headers = dict(headers or {})
    data = None
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif body is not None:
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    headers.setdefault("Accept", "application/json")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = raw
        raise HttpError(e.code, parsed, url) from None
    except urllib.error.URLError as e:
        raise HttpError(0, f"could not reach server ({e.reason})", url) from None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw
