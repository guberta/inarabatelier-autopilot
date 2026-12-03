#!/usr/bin/env python3
"""Snapshot the whole shop into backups/<YYYY-MM-DD>/.

Saves shop texts, sections and every listing (all states) with images,
translations and inventory. Photos are downloaded once into backups/images/
(named by Etsy image id) and reused by later snapshots.

No orders, receipts or buyer data are requested. Fields that could reveal a
private address or contact detail are removed before anything is written,
because this repository is public.

Run:  python3 scripts/backup.py [--label before-seo]
"""
import argparse
import datetime as dt
import json
import pathlib
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from etsy_client import Etsy  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKUPS = ROOT / "backups"
IMAGES = BACKUPS / "images"
STATES = ["active", "inactive", "sold_out", "draft", "expired"]
# policy_seller_info holds the legal seller details (name, address) for EU shops.
PRIVATE_HINTS = ("postal", "zip", "address", "email", "phone", "street", "city", "origin",
                 "seller_info")


def scrub(obj):
    if isinstance(obj, dict):
        return {k: scrub(v) for k, v in obj.items()
                if not any(h in k.lower() for h in PRIVATE_HINTS)}
    if isinstance(obj, list):
        return [scrub(v) for v in obj]
    return obj


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def download_image(img):
    url = img.get("url_fullxfull") or img.get("url_570xN")
    if not url:
        return None
    ext = url.rsplit(".", 1)[-1].split("?")[0].lower()
    dest = IMAGES / f"{img['listing_image_id']}.{ext if len(ext) <= 4 else 'jpg'}"
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "inarabatelier-autopilot"})
        with urllib.request.urlopen(req, timeout=120) as r:
            dest.write_bytes(r.read())
    return dest.relative_to(ROOT).as_posix()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="", help="suffix for the folder, e.g. before-seo")
    args = ap.parse_args()

    etsy = Etsy()
    sid = etsy.shop_id
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
    folder = BACKUPS / (stamp + (f"-{args.label}" if args.label else ""))

    shop = scrub(etsy.get(f"/shops/{sid}"))
    sections = scrub(etsy.get(f"/shops/{sid}/sections"))
    write_json(folder / "shop.json", shop)
    write_json(folder / "sections.json", sections)

    total, photos = 0, 0
    for state in STATES:
        listings = etsy.paginate(f"/shops/{sid}/listings",
                                 {"state": state, "includes": ["Images", "Translations", "Inventory"]})
        for lst in listings:
            lst = scrub(lst)
            # The bulk "includes=Images" often comes back empty; ask per listing.
            lst["images"] = scrub(etsy.get(f"/listings/{lst['listing_id']}/images")["results"])
            for img in lst["images"]:
                img["local_file"] = download_image(img)
                photos += 1
            write_json(folder / "listings" / f"{lst['listing_id']}.json", lst)
            total += 1

    write_json(folder / "summary.json", {
        "taken_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "shop_name": shop.get("shop_name"),
        "listings": total,
        "photos": photos,
        "sections": len((sections or {}).get("results", [])),
    })
    print(f"Backup saved to {folder.relative_to(ROOT)}: {total} listings, {photos} photos.")


if __name__ == "__main__":
    main()
