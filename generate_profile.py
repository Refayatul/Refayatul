#!/usr/bin/env python3
"""Generate theme-aware GitHub profile waveform SVGs from live GraphQL data."""
import datetime
import html
import json
import math
import os
import pathlib
import re
import sys
import urllib.request

PALETTES = {
    "dark": {
        "bg": "#0d1117",
        "line": "#2d262b",
        "line_soft": "#1d181c",
        "fg": "#efe9ec",
        "muted": "#9c8f95",   # ~5.7:1 on #0d1117 (WCAG AA)
        "tick_zero": "#4a3f45",  # decorative non-text only
        "rose": "#d07080",    # ~5.7:1 on #0d1117 (sampled from avatar)
        "rose_hi": "#f2bcc5", # ~11.6:1 on #0d1117 (WCAG AAA)
        "rose_mid": "#a95a69",
    },
    "light": {
        "bg": "#ffffff",
        "line": "#e4dce0",
        "line_soft": "#f1ebee",
        "fg": "#1e191b",
        "muted": "#61545a",   # ~7.3:1 on #ffffff (WCAG AAA)
        "tick_zero": "#c7bcc1",  # decorative non-text only
        "rose": "#a83e54",    # ~6.2:1 on #ffffff (WCAG AA+)
        "rose_hi": "#7d2336", # ~9.8:1 on #ffffff (WCAG AAA)
        "rose_mid": "#c46c7f",
    },
}

FONT_MONO = "ui-monospace, 'IBM Plex Mono', 'SFMono-Regular', Menlo, Monaco, Consolas, monospace"


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def load_data(json_path: str | None = None) -> dict:
    if json_path:
        return json.loads(pathlib.Path(json_path).read_text())["data"]["user"]

    token = os.environ["GITHUB_TOKEN"]
    user = os.environ.get("GITHUB_USER", "Refayatul")
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          restrictedContributionsCount
          contributionCalendar {
            totalContributions
            weeks {
              firstDay
              contributionDays {
                contributionCount
                date
                weekday
              }
            }
          }
        }
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
          totalCount
          nodes {
            name
            stargazerCount
            latestRelease {
              tagName
              publishedAt
              isDraft
              isPrerelease
            }
          }
        }
      }
    }
    """
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": {"login": user}}).encode(),
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "refayatul-profile-gen",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode())
    if "errors" in payload or not payload.get("data", {}).get("user"):
        raise RuntimeError(f"GitHub GraphQL error: {payload.get('errors', 'missing user')}")
    return payload["data"]["user"]


def compute_stats(user: dict) -> dict:
    cal = user["contributionsCollection"]["contributionCalendar"]
    all_days = sorted(
        (d for w in cal["weeks"] for d in w["contributionDays"]),
        key=lambda d: d["date"],
    )
    if not all_days:
        raise ValueError("Contribution calendar returned zero days")
    days = all_days[-365:]

    # Sum strictly over the drawn 365-day slice so headline matches bars 1:1
    total = sum(int(d["contributionCount"]) for d in days)
    if total < 0:
        raise ValueError(f"Invalid contribution total: {total}")

    longest = cur = 0
    for d in days:
        if d["contributionCount"] > 0:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 0

    nonzero_dates = [d["date"] for d in days if d["contributionCount"] > 0]
    last_active = nonzero_dates[-1] if nonzero_dates else days[-1]["date"]

    repos = user["repositories"]["nodes"]
    public_repos = int(user["repositories"].get("totalCount", len(repos)))
    releases = []
    for r in repos:
        rel = r.get("latestRelease")
        if rel and rel.get("publishedAt") and not rel.get("isDraft"):
            releases.append((rel["publishedAt"], r["name"], rel["tagName"]))
    releases.sort(reverse=True)
    latest_rel = f"{releases[0][1]} {releases[0][2]}" if releases else "none"

    return {
        "days": days,
        "total": total,
        "public_repos": public_repos,
        "release_count": len(releases),
        "latest_rel": latest_rel,
        "longest_streak": longest,
        "last_active": last_active,
        "restricted": int(user["contributionsCollection"].get("restrictedContributionsCount", 0)),
    }


def read_previous_total(svg_path: pathlib.Path) -> int | None:
    if not svg_path.exists():
        return None
    m = re.search(r'data-total="(\d+)"', svg_path.read_text())
    return int(m.group(1)) if m else None


def render_svg(st: dict, theme: str = "dark") -> str:
    p = PALETTES[theme]
    W, H = 820, 296

    days = st["days"]
    n = len(days)
    chart_x = 24
    chart_w = 556
    top_grid = 110
    bot_grid = 228
    mid_y = (top_grid + bot_grid) / 2.0
    max_half = (bot_grid - top_grid) / 2.0 - 4
    step = chart_w / max(n - 1, 1)

    max_count = max(d["contributionCount"] for d in days)
    max_log = math.log1p(max_count or 1)

    month_marks = []
    seen = set()
    last_label_x = -999.0
    for i, d in enumerate(days):
        ym = d["date"][:7]
        if ym not in seen and d["date"][8:] <= "07":
            mx = chart_x + i * step
            if mx - last_label_x < 34:
                continue
            seen.add(ym)
            last_label_x = mx
            label = datetime.date.fromisoformat(d["date"]).strftime("%b").upper()
            month_marks.append(
                f'<line x1="{mx:.1f}" y1="{top_grid}" x2="{mx:.1f}" y2="{bot_grid}" '
                f'stroke="{p["line_soft"]}" stroke-width="1"/>'
            )
            month_marks.append(
                f'<text x="{mx + 2:.1f}" y="{bot_grid + 18}" fill="{p["muted"]}" '
                f'font-size="9.5" letter-spacing="0.06em">{esc(label)}</text>'
            )

    bars = []
    for i, d in enumerate(days):
        c = d["contributionCount"]
        bx = chart_x + i * step
        if c == 0:
            bars.append(
                f'<line x1="{bx:.1f}" y1="{mid_y - 1.1:.1f}" x2="{bx:.1f}" y2="{mid_y + 1.1:.1f}" '
                f'stroke="{p["tick_zero"]}" stroke-width="0.9" opacity="0.65"/>'
            )
            continue
        norm = math.log1p(c) / max_log
        half = max(3.5, (norm ** 0.90) * max_half)
        if norm > 0.72:
            col, sw = p["rose_hi"], 1.55
        elif norm > 0.35:
            col, sw = p["rose"], 1.35
        else:
            col, sw = p["rose_mid"], 1.2
        bars.append(
            f'<line x1="{bx:.1f}" y1="{mid_y - half:.1f}" x2="{bx:.1f}" y2="{mid_y + half:.1f}" '
            f'stroke="{col}" stroke-width="{sw}" stroke-linecap="round"/>'
        )

    rx = 616
    rows = [
        ("CONTRIBUTIONS", f"{st['total']:,}"),
        ("PUBLIC REPOS", f"{st['public_repos']}"),
        ("RELEASES", f"{st['release_count']} tagged"),
        ("LATEST TAG", st["latest_rel"]),
        ("LONGEST STREAK", f"{st['longest_streak']}d"),
    ]
    stat_svg = []
    sy = 94
    for idx, (k, v) in enumerate(rows):
        stat_svg.append(
            f'<text x="{rx}" y="{sy}" fill="{p["muted"]}" font-size="9.5" letter-spacing="0.09em">{esc(k)}</text>'
        )
        val_color = p["rose_hi"] if idx == 0 else p["fg"]
        val_size = "22" if idx == 0 else "12.5"
        stat_svg.append(
            f'<text x="{rx}" y="{sy + (24 if idx == 0 else 16)}" fill="{val_color}" font-size="{val_size}" '
            f'font-weight="{"600" if idx == 0 else "400"}">{esc(v)}</text>'
        )
        sy += 42 if idx == 0 else 32

    mark_heights = [8, 16, 24, 14, 7]
    mark_svg = "".join(
        f'<rect x="{24 + i * 5}" y="{37 - h / 2:.1f}" width="2.6" height="{h}" rx="1.3" '
        f'fill="{p["rose_hi"] if i == 2 else (p["rose"] if i in (1, 3) else p["rose_mid"])}"/>'
        for i, h in enumerate(mark_heights)
    )

    title = esc(f"Refayatul: {st['total']:,} contributions over the last {n} days")
    desc = esc(
        f"Log-scaled daily contribution waveform across {n} days; "
        f"{st['public_repos']} public non-fork repositories, {st['release_count']} tagged releases, "
        f"latest {st['latest_rel']}, last active {st['last_active']}."
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="t d" data-total="{st['total']}">
  <title id="t">{title}</title>
  <desc id="d">{desc}</desc>
  <style>
    text {{ font-family: {FONT_MONO}; }}
    @media (prefers-reduced-motion: no-preference) {{
      .pulse {{ animation: pulse 3s ease-in-out infinite; }}
    }}
    @keyframes pulse {{
      0%, 100% {{ opacity: 1; }}
      50% {{ opacity: 0.35; }}
    }}
  </style>

  <rect width="{W}" height="{H}" fill="{p['bg']}"/>

  {mark_svg}
  <text x="59" y="34" fill="{p['fg']}" font-size="15.5" font-weight="600" letter-spacing="0.06em">REFAYATUL<tspan fill="{p['rose']}">(1)</tspan></text>
  <text x="59" y="51" fill="{p['muted']}" font-size="10.5" letter-spacing="0.03em">on-device voice ai · local-first tools · mirpur, dhaka</text>

  <circle cx="{W - 178}" cy="36" r="3" fill="{p['rose']}" class="pulse"/>
  <text x="{W - 24}" y="40" fill="{p['muted']}" font-size="9.5" text-anchor="end" letter-spacing="0.08em">LAST ACTIVE {esc(st['last_active'])}</text>

  <line x1="20" y1="68" x2="{W - 20}" y2="68" stroke="{p['line']}" stroke-width="1"/>

  <text x="{chart_x}" y="92" fill="{p['muted']}" font-size="9.5" letter-spacing="0.1em">ACTIVITY ENVELOPE · LOG1P(DAILY) · {n}D</text>

  <line x1="{chart_x}" y1="{top_grid}" x2="{chart_x + chart_w}" y2="{top_grid}" stroke="{p['line_soft']}" stroke-dasharray="2 4" stroke-width="0.9"/>
  <line x1="{chart_x}" y1="{mid_y:.1f}" x2="{chart_x + chart_w}" y2="{mid_y:.1f}" stroke="{p['line']}" stroke-width="0.8"/>
  <line x1="{chart_x}" y1="{bot_grid}" x2="{chart_x + chart_w}" y2="{bot_grid}" stroke="{p['line_soft']}" stroke-dasharray="2 4" stroke-width="0.9"/>

  {"".join(month_marks)}
  {"".join(bars)}

  <line x1="598" y1="84" x2="598" y2="{H - 42}" stroke="{p['line']}" stroke-width="1"/>
  {"".join(stat_svg)}

  <line x1="20" y1="{H - 28}" x2="{W - 20}" y2="{H - 28}" stroke="{p['line_soft']}" stroke-width="1"/>
  <text x="24" y="{H - 10}" fill="{p['muted']}" font-size="9" letter-spacing="0.08em">GITHUB ACTIONS · LIVE GRAPHQL · NO THIRD-PARTY WIDGETS</text>
  <text x="{W - 24}" y="{H - 10}" fill="{p['muted']}" font-size="9" text-anchor="end" letter-spacing="0.08em">UTC+06:00</text>
</svg>
'''


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--force"]
    force = "--force" in sys.argv[1:]
    json_path = args[0] if args else None

    out_dir = pathlib.Path("assets")
    out_dir.mkdir(parents=True, exist_ok=True)
    st = compute_stats(load_data(json_path))

    prev_total = read_previous_total(out_dir / "dark_mode.svg")
    if prev_total and prev_total >= 50 and st["total"] < prev_total * 0.4 and not force:
        raise SystemExit(
            f"Refusing to overwrite SVGs: total plunged from {prev_total} to {st['total']} "
            f"(restricted={st['restricted']}). Check PROFILE_GH_TOKEN read:user scope or pass --force."
        )

    for theme in ("dark", "light"):
        (out_dir / f"{theme}_mode.svg").write_text(render_svg(st, theme))

    print(
        f"Wrote assets/dark_mode.svg & assets/light_mode.svg "
        f"(total={st['total']}, restricted={st['restricted']}, "
        f"repos={st['public_repos']}, releases={st['release_count']}, latest={st['latest_rel']}, "
        f"last_active={st['last_active']})"
    )


if __name__ == "__main__":
    main()
