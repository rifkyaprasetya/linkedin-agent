"""Read-only smoke test for the LinkedIn agent's PostgreSQL connection.

Run from PowerShell:
    .\\.venv\\Scripts\\python.exe check_db.py
"""

from __future__ import annotations

import sys

from db import check_connection, get_active_pillars, get_recent_posts


def main() -> int:
    try:
        info = check_connection()
    except Exception as exc:
        print(f"Connection failed: {exc}", file=sys.stderr)
        return 1

    print(f"Database : {info.database}")
    print(f"Server   : {info.server_time:%Y-%m-%d %H:%M:%S %Z}")
    print(
        "Rows     : "
        f"content_pillars={info.content_pillars}, linkedin_posts={info.linkedin_posts}"
    )

    pillars = get_active_pillars()
    print(f"\nActive pillars ({len(pillars)}):")
    for pillar in pillars:
        print(f"  [{pillar.id}] {pillar.pillar_name} (created {pillar.created_at:%Y-%m-%d})")

    posts = get_recent_posts()
    print(f"\nRecent posts ({len(posts)}):")
    for post in posts:
        topic = post.topic if len(post.topic) <= 70 else post.topic[:67] + "..."
        print(f"  [{post.id}] {topic} - {post.status}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
