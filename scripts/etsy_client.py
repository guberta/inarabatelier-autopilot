"""Minimal Etsy Open API v3 client (stdlib only).

Credentials come from environment variables (GitHub Actions) or, when those
are missing, from the macOS Keychain (local runs). When Etsy rotates the
refresh token, the new one is written back to wherever it came from so the
connection never expires.
"""
import json
import os
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.etsy.com/v3/application"
TOKEN_URL = "https://api.etsy.com/v3/public/oauth/token"
REPO = "guberta/inarabatelier-autopilot"

KC = {
    "ETSY_KEYSTRING": "inara-etsy-keystring",
    "ETSY_SHARED_SECRET": "inara-etsy-shared-secret",
    "ETSY_REFRESH_TOKEN": "inara-etsy-refresh-token",
}


def _kc_get(service):
    r = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def _cred(name):
    return os.environ.get(name) or (_kc_get(KC[name]) if name in KC else None)


def _save_refresh_token(token):
    """Persist a rotated refresh token to the Keychain (local) and GitHub secrets."""
    if not os.environ.get("GITHUB_ACTIONS"):
        subprocess.run(["security", "add-generic-password", "-U", "-a", "inarabatelier",
                        "-s", KC["ETSY_REFRESH_TOKEN"], "-w", token],
                       check=True, capture_output=True)
    env = dict(os.environ)
    if os.environ.get("GITHUB_ACTIONS"):
        # GITHUB_TOKEN cannot write secrets; a repo-scoped PAT is required.
        if not env.get("SECRETS_PAT"):
            raise RuntimeError("Etsy rotated the refresh token but SECRETS_PAT is not set.")
        env["GH_TOKEN"] = env["SECRETS_PAT"]
    subprocess.run(["gh", "secret", "set", "ETSY_REFRESH_TOKEN", "--repo", REPO],
                   input=token, text=True, check=True, capture_output=True, env=env)


class Etsy:
    def __init__(self):
        self.keystring = _cred("ETSY_KEYSTRING")
        self.secret = _cred("ETSY_SHARED_SECRET")
        refresh = _cred("ETSY_REFRESH_TOKEN")
        if not (self.keystring and self.secret and refresh):
            raise RuntimeError("Missing Etsy credentials. Run scripts/etsy_login.py first.")
        tok = self._post_form(TOKEN_URL, {
            "grant_type": "refresh_token",
            "client_id": self.keystring,
            "refresh_token": refresh,
        })
        self.access = tok["access_token"]
        self.user_id = self.access.split(".")[0]
        new_refresh = tok.get("refresh_token")
        if new_refresh and new_refresh != refresh:
            _save_refresh_token(new_refresh)
        self.shop_id = os.environ.get("ETSY_SHOP_ID") or str(
            self.get(f"/users/{self.user_id}/shops")["shop_id"])

    @staticmethod
    def _post_form(url, data):
        req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)

    def request(self, method, path, params=None, body=None, allow_404=False):
        url = API + path + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        headers = {"x-api-key": f"{self.keystring}:{self.secret}",
                   "Authorization": f"Bearer {self.access}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            data = urllib.parse.urlencode(body, doseq=True).encode()
        for attempt in range(5):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    raw = r.read()
                    return json.loads(raw) if raw else None
            except urllib.error.HTTPError as e:
                if e.code == 404 and allow_404:
                    return None
                if e.code == 429 and attempt < 4:
                    time.sleep(float(e.headers.get("retry-after", 2)))
                    continue
                detail = e.read().decode(errors="replace")[:500]
                raise RuntimeError(f"{method} {path} -> HTTP {e.code}: {detail}") from None
        raise RuntimeError(f"{method} {path}: rate limited too many times")

    def get(self, path, params=None, allow_404=False):
        return self.request("GET", path, params=params, allow_404=allow_404)

    def paginate(self, path, params=None, limit=100):
        offset, out = 0, []
        while True:
            page = self.get(path, {**(params or {}), "limit": limit, "offset": offset})
            out.extend(page["results"])
            offset += limit
            if offset >= page["count"] or not page["results"]:
                return out
