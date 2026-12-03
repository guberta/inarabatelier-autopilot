#!/usr/bin/env python3
"""One-time Etsy login (OAuth 2.0 + PKCE).

Reads the app keystring and shared secret from the macOS Keychain, sends you
to Etsy to approve access, then stores the resulting refresh token in the
Keychain and copies all three values into encrypted GitHub Actions secrets.

Run:  python3 scripts/etsy_login.py
"""
import base64
import hashlib
import json
import secrets
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser

REPO = "guberta/inarabatelier-autopilot"
REDIRECT_URI = "https://guberta.github.io/inarabatelier-autopilot/callback.html"
# Read/write listings and shop texts only. No orders, no buyer data.
SCOPES = "listings_r listings_w shops_r shops_w"
KC_KEYSTRING = "inara-etsy-keystring"
KC_SECRET = "inara-etsy-shared-secret"
KC_REFRESH = "inara-etsy-refresh-token"


def kc_get(service):
    r = subprocess.run(["security", "find-generic-password", "-s", service, "-w"],
                       capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def kc_set(service, value):
    subprocess.run(["security", "add-generic-password", "-U", "-a", "inarabatelier",
                    "-s", service, "-w", value], check=True, capture_output=True)


def gh_secret(name, value):
    subprocess.run(["gh", "secret", "set", name, "--repo", REPO],
                   input=value, text=True, check=True, capture_output=True)


def post_form(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(),
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def get_json(url, keystring, secret, token):
    req = urllib.request.Request(url, headers={
        "x-api-key": f"{keystring}:{secret}",
        "Authorization": f"Bearer {token}",
    })
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def main():
    keystring, secret = kc_get(KC_KEYSTRING), kc_get(KC_SECRET)
    if not keystring or not secret:
        sys.exit("Keystring or shared secret not found in the Keychain. Run the two "
                 "'security add-generic-password' commands first.")

    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)

    auth_url = "https://www.etsy.com/oauth/connect?" + urllib.parse.urlencode({
        "response_type": "code",
        "client_id": keystring,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    print("\nOpening Etsy in your browser. Click 'Allow access'.")
    print("If nothing opens, copy this link into your browser:\n\n" + auth_url + "\n")
    webbrowser.open(auth_url)

    pasted = input("Paste the line shown on the 'Almost done' page here, then press Enter:\n> ").strip()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(pasted).query)
    if q.get("state", [""])[0] != state:
        sys.exit("That line does not match this login attempt. Run the script again.")
    code = q.get("code", [""])[0]
    if not code:
        sys.exit("No code found in what you pasted. Run the script again.")

    tok = post_form("https://api.etsy.com/v3/public/oauth/token", {
        "grant_type": "authorization_code",
        "client_id": keystring,
        "redirect_uri": REDIRECT_URI,
        "code": code,
        "code_verifier": verifier,
    })
    access, refresh = tok["access_token"], tok["refresh_token"]
    user_id = access.split(".")[0]

    shop = get_json(f"https://api.etsy.com/v3/application/users/{user_id}/shops",
                    keystring, secret, access)
    print(f"\nConnected to shop: {shop.get('shop_name')} "
          f"(id {shop.get('shop_id')}, {shop.get('listing_active_count')} active listings)")

    kc_set(KC_REFRESH, refresh)
    gh_secret("ETSY_KEYSTRING", keystring)
    gh_secret("ETSY_SHARED_SECRET", secret)
    gh_secret("ETSY_REFRESH_TOKEN", refresh)
    gh_secret("ETSY_SHOP_ID", str(shop.get("shop_id")))
    print("Saved: refresh token in your Keychain, and 4 encrypted GitHub secrets. Done.")


if __name__ == "__main__":
    main()
