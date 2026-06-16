"""A minimal read-only activity dashboard.

The pilot's value surface: a single server-rendered page showing what's in the
shared palace and *who wrote it* — the attribution that the lightweight identity
makes possible. No JavaScript framework, no build step; just an HTML table.

The "who" column comes from the same ``owner`` field the write path stamps, so it
works identically once enforcement (verified Okta identity) is switched on — the
identities just become trustworthy. Under enforcement the page is disabled,
because it would need an authenticated browser session (a later piece).
"""

from __future__ import annotations

import html


def recent_activity(engine, *, where=None, limit: int = 100) -> list[dict]:
    """Return recent records (newest first) as flat rows for the dashboard."""
    rows = engine.get_where(where=where, limit=limit)

    def _when(r):
        m = r.get("metadata", {})
        return m.get("created") or m.get("filed_at") or ""

    rows.sort(key=_when, reverse=True)
    out = []
    for r in rows[:limit]:
        m = r.get("metadata", {})
        content = r.get("content", "") or ""
        out.append(
            {
                "when": _when(r),
                "who": m.get("owner", ""),
                "scope": m.get("scope", ""),
                "type": m.get("type", "drawer"),
                "wing": m.get("wing", ""),
                "room": m.get("room", ""),
                "preview": (content[:160] + "…") if len(content) > 160 else content,
            }
        )
    return out


def render_dashboard(rows: list[dict], label: str, *, enforced: bool = False) -> str:
    """Render the activity rows as a standalone HTML page."""
    if enforced:
        return _PAGE.format(
            label=html.escape(label or ""),
            count=0,
            body="<p class='note'>Dashboard is disabled under enforcement "
            "(it needs an authenticated browser session — a later piece). "
            "Run in pilot mode to use it.</p>",
        )

    if not rows:
        body = "<p class='note'>Nothing filed yet. Add a drawer and refresh.</p>"
    else:
        cells = []
        for r in rows:
            cells.append(
                "<tr>"
                f"<td class='mono'>{html.escape(r['when'])}</td>"
                f"<td>{html.escape(r['who'])}</td>"
                f"<td><span class='tag'>{html.escape(r['scope'])}</span></td>"
                f"<td>{html.escape(r['type'])}</td>"
                f"<td class='mono'>{html.escape(r['wing'])} / {html.escape(r['room'])}</td>"
                f"<td>{html.escape(r['preview'])}</td>"
                "</tr>"
            )
        body = (
            "<table><thead><tr>"
            "<th>When</th><th>Who</th><th>Scope</th><th>Type</th>"
            "<th>Wing / Room</th><th>What</th>"
            "</tr></thead><tbody>" + "".join(cells) + "</tbody></table>"
        )

    return _PAGE.format(label=html.escape(label or ""), count=len(rows), body=body)


_PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="15">
<title>MemPalace for Teams — activity</title>
<style>
  body {{ font: 14px/1.5 system-ui, sans-serif; margin: 2rem; color: #1a1a1a; }}
  h1 {{ font-size: 1.2rem; margin: 0 0 .25rem; }}
  .sub {{ color: #666; margin: 0 0 1.5rem; }}
  table {{ border-collapse: collapse; width: 100%; }}
  th, td {{ text-align: left; padding: .5rem .75rem; border-bottom: 1px solid #eee; vertical-align: top; }}
  th {{ font-size: .8rem; text-transform: uppercase; letter-spacing: .04em; color: #888; }}
  .mono {{ font-family: ui-monospace, monospace; font-size: .85em; color: #555; }}
  .tag {{ background: #eef; border-radius: 4px; padding: .05rem .4rem; font-size: .8em; }}
  .note {{ color: #666; }}
</style></head><body>
<h1>MemPalace for Teams — shared activity</h1>
<p class="sub">{label} · {count} recent items · auto-refreshes</p>
{body}
</body></html>
"""
