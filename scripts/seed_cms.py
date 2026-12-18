"""Load a folder of markdown files into a CMS space, published.

    CMS_EMAIL=you@example.com CMS_PASSWORD=... \
    python scripts/seed_cms.py --cms http://127.0.0.1:8001 --space aegisscale \
        ../AegisScale/README.md ../AegisScale/ARCHITECTURE.md ../AegisScale/docs/adr/*.md

Idempotent: an existing slug is updated (if changed) instead of duplicated.
"""

import argparse
import os
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from documind.adapters.file_source import read_markdown


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cms", default="http://127.0.0.1:8001")
    parser.add_argument("--space", required=True)
    parser.add_argument("--type", default="article")
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()

    client = httpx.Client(base_url=args.cms, timeout=10)
    token = client.post(
        "/api/v1/auth/token",
        data={"username": os.environ["CMS_EMAIL"], "password": os.environ["CMS_PASSWORD"]},
    )
    token.raise_for_status()
    client.headers["Authorization"] = f"Bearer {token.json()['access_token']}"

    spaces = {s["key"] for s in client.get("/api/v1/spaces").json()}
    if args.space not in spaces:
        client.post(
            "/api/v1/spaces", json={"key": args.space, "name": args.space}
        ).raise_for_status()

    base = f"/api/v1/spaces/{args.space}/content"
    for path in args.files:
        slug, title, body = read_markdown(path)
        existing = client.get(f"{base}/{slug}")
        if existing.status_code == 404:
            created = client.post(
                base, json={"slug": slug, "title": title, "body": body, "type": args.type}
            )
            created.raise_for_status()
            client.post(f"{base}/{slug}/transitions", json={"to": "published"}).raise_for_status()
            print(f"created   {slug}")
            continue
        existing.raise_for_status()
        current = existing.json()
        if (current["title"], current["body"]) == (title, body):
            print(f"unchanged {slug}")
            continue
        client.patch(
            f"{base}/{slug}", json={"version": current["version"], "title": title, "body": body}
        ).raise_for_status()
        print(f"updated   {slug}")


if __name__ == "__main__":
    sys.exit(main())
