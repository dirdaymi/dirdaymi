#!/usr/bin/env python3
"""Generate dynamic Nothing-style clear-tech SVGs for current-month GitHub contributions."""

from __future__ import annotations

import calendar
import datetime as dt
import json
import math
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GH_USERNAME", "dirdaymi")
TOKEN = (
    os.environ.get("PROFILE_STATS_TOKEN")
    or os.environ.get("GITHUB_TOKEN")
    or os.environ.get("GH_TOKEN")
    or ""
)
IS_EXTENDED_SCOPE = bool(os.environ.get("PROFILE_STATS_TOKEN"))

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"
README_PATH = ROOT / "README.md"

GRAPHQL_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
      totalRepositoryContributions
      restrictedContributionsCount
      commitContributionsByRepository(maxRepositories: 100) {
        repository { isPrivate }
        contributions { totalCount }
      }
      pullRequestContributionsByRepository(maxRepositories: 100) {
        repository { isPrivate }
        contributions { totalCount }
      }
      pullRequestReviewContributionsByRepository(maxRepositories: 100) {
        repository { isPrivate }
        contributions { totalCount }
      }
      issueContributionsByRepository(maxRepositories: 100) {
        repository { isPrivate }
        contributions { totalCount }
      }
      repositoryContributions(first: 100) {
        nodes {
          repository { isPrivate }
        }
      }
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
""".strip()

THEMES = {
    "light": {
        "surface": "#FFFFFF",
        "border": "#DCDCE0",
        "dot_bg": "#E4E4E7",
        "ink": "#0A0A0C",
        "ink_soft": "#3F3F46",
        "muted": "#71717A",
        "slot_empty": "#E4E4E7",
        "slot_future": "#D4D4D8",
        "accent": "#D71921",
        "bar_track": "#ECECEF",
        "cross": "#C4C4CC",
        "pill_bg": "#FFFFFF",
        "grad_a": "#FFFFFF",
        "grad_b": "#F6F6F8",
        "top_hi_op": "0.7",
    },
    "dark": {
        "surface": "#111114",
        "border": "#26262B",
        "dot_bg": "#1F1F24",
        "ink": "#F4F4F5",
        "ink_soft": "#D4D4D8",
        "muted": "#8E8E98",
        "slot_empty": "#26262B",
        "slot_future": "#34343B",
        "accent": "#FF2A33",
        "bar_track": "#1E1E23",
        "cross": "#3B3B44",
        "pill_bg": "#16161A",
        "grad_a": "#16161A",
        "grad_b": "#0C0C0F",
        "top_hi_op": "0.06",
    },
}

MONO = "ui-monospace, 'SFMono-Regular', 'JetBrains Mono', 'Cascadia Mono', 'Menlo', 'Consolas', monospace"
MONTH_ABBR = [
    "", "JAN", "FEB", "MAR", "APR", "MAY", "JUN",
    "JUL", "AUG", "SEP", "OCT", "NOV", "DEC",
]


def fetch_month_contributions(login: str, year: int, month: int, token: str) -> dict:
    if not token:
        raise RuntimeError("Missing GitHub token (set PROFILE_STATS_TOKEN or GITHUB_TOKEN).")

    last_day = calendar.monthrange(year, month)[1]
    from_iso = f"{year:04d}-{month:02d}-01T00:00:00Z"
    to_iso = f"{year:04d}-{month:02d}-{last_day:02d}T23:59:59Z"

    payload = json.dumps({
        "query": GRAPHQL_QUERY,
        "variables": {"login": login, "from": from_iso, "to": to_iso},
    }).encode("utf-8")

    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{login}-profile-telemetry",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {detail}") from exc

    if data.get("errors"):
        raise RuntimeError(f"GitHub GraphQL errors: {data['errors']}")

    return data["data"]["user"]["contributionsCollection"]


def crosshair(x: float, y: float, color: str, r: float = 3.0) -> str:
    return (
        f'<line x1="{x - r}" y1="{y}" x2="{x + r}" y2="{y}" stroke="{color}" stroke-width="1"/>'
        f'<line x1="{x}" y1="{y - r}" x2="{x}" y2="{y + r}" stroke="{color}" stroke-width="1"/>'
    )


def map_dots(count: int, peak: int, max_dots: int = 10) -> int:
    if count <= 0:
        return 0
    if peak <= max_dots:
        return count
    if count <= 2:
        return count
    if count <= 4 and peak >= 12:
        return 3
    return min(max_dots, max(3, round(math.sqrt(count / float(peak)) * max_dots)))


def compute_stats(cc: dict, today: dt.date) -> dict:
    year, month = today.year, today.month
    total_days = calendar.monthrange(year, month)[1]
    days = {d: 0 for d in range(1, total_days + 1)}

    for week in cc["contributionCalendar"]["weeks"]:
        for entry in week["contributionDays"]:
            d_obj = dt.date.fromisoformat(entry["date"])
            if d_obj.year == year and d_obj.month == month:
                days[d_obj.day] = int(entry["contributionCount"])

    total = int(cc["contributionCalendar"]["totalContributions"])
    commits = int(cc["totalCommitContributions"])
    prs = int(cc["totalPullRequestContributions"])
    reviews = int(cc.get("totalPullRequestReviewContributions") or 0)
    issues = int(cc["totalIssueContributions"])
    repos = int(cc["totalRepositoryContributions"])
    restricted = int(cc["restrictedContributionsCount"])

    def split_by_privacy(items: list[dict]) -> tuple[int, int]:
        pub = 0
        priv = 0
        for item in items or []:
            if not item:
                continue
            repo = item.get("repository") or {}
            cnt = int((item.get("contributions") or {}).get("totalCount") or 0)
            if repo.get("isPrivate"):
                priv += cnt
            else:
                pub += cnt
        return pub, priv

    pub_commits, priv_commits = split_by_privacy(cc.get("commitContributionsByRepository") or [])
    pub_prs, priv_prs = split_by_privacy(cc.get("pullRequestContributionsByRepository") or [])
    pub_reviews, priv_reviews = split_by_privacy(cc.get("pullRequestReviewContributionsByRepository") or [])
    pub_issues, priv_issues = split_by_privacy(cc.get("issueContributionsByRepository") or [])

    repo_nodes = [n for n in ((cc.get("repositoryContributions") or {}).get("nodes") or []) if n]
    priv_repos = sum(1 for n in repo_nodes if (n.get("repository") or {}).get("isPrivate"))
    pub_repos = sum(1 for n in repo_nodes if not (n.get("repository") or {}).get("isPrivate"))

    # If commit breakdown wasn't populated (unlikely), fall back cleanly to total commits
    if pub_commits == 0 and priv_commits == 0 and commits > 0:
        pub_commits = commits

    # When using a read:user-only token for the account owner, GitHub includes
    # private totals in total*Contributions while omitting private nodes from
    # *ByRepository / repositoryContributions (leaving restrictedContributionsCount=0).
    # Subtracting the visible public counts recovers the EXACT private activity!
    priv_commits = max(priv_commits, max(0, commits - pub_commits))
    priv_prs = max(priv_prs, max(0, prs - pub_prs))
    priv_reviews = max(priv_reviews, max(0, reviews - pub_reviews))
    priv_issues = max(priv_issues, max(0, issues - pub_issues))
    priv_repos = max(priv_repos, max(0, repos - pub_repos))

    private_total = priv_commits + priv_prs + priv_reviews + priv_issues + priv_repos + restricted
    public_other = max(0, total - pub_commits - private_total)

    today_day = min(today.day, total_days)
    active_days = sum(1 for d, c in days.items() if d <= today_day and c > 0)
    peak_day, peak_count = max(days.items(), key=lambda kv: (kv[1], -kv[0]))

    max_streak = 0
    cur = 0
    for d in range(1, today_day + 1):
        if days[d] > 0:
            cur += 1
            max_streak = max(max_streak, cur)
        else:
            cur = 0

    return {
        "year": year,
        "month": month,
        "month_label": f"{MONTH_ABBR[month]} {year}",
        "total_days": total_days,
        "today_day": today_day,
        "snapshot_iso": today.isoformat(),
        "snapshot_label": f"{today_day:02d} {MONTH_ABBR[month]} {year}",
        "days": days,
        "total": total,
        "commits": commits,
        "pub_commits": pub_commits,
        "priv_commits": priv_commits,
        "private_total": private_total,
        "public_other": public_other,
        "prs": prs,
        "reviews": reviews,
        "issues": issues,
        "repos": repos,
        "pub_repos": pub_repos,
        "priv_repos": priv_repos,
        "restricted": restricted,
        "active_days": active_days,
        "peak_day": peak_day if peak_count > 0 else 0,
        "peak_count": peak_count,
        "max_streak": max_streak,
        "current_streak": cur,
        "has_private": private_total > 0 or IS_EXTENDED_SCOPE,
    }


def render_contributions_svg(stats: dict, theme_name: str) -> str:
    t = THEMES[theme_name]
    w, h = 880, 356
    pattern_id = f"dotGridContrib_{theme_name}"
    glass_id = f"glassContrib_{theme_name}"

    total_days = stats["total_days"]
    today_day = stats["today_day"]
    peak_day = stats["peak_day"]
    peak_count = stats["peak_count"]
    total = stats["total"]
    days = stats["days"]

    # Fill inner width evenly regardless of 28/29/30/31-day month
    chart_x0 = 53.0
    chart_x1 = 827.0
    chart_step = (chart_x1 - chart_x0) / max(1, total_days - 1)
    baseline_y = 253.0
    dot_pitch = 9.0
    dot_r = 3.2
    max_rows = 10

    chart_elems = []
    for rail in (5, 10):
        ry = baseline_y - rail * dot_pitch
        chart_elems.append(
            f'<line x1="40" y1="{ry:.1f}" x2="840" y2="{ry:.1f}" stroke="{t["border"]}" stroke-width="0.7" stroke-dasharray="2 4" opacity="0.8"/>'
        )

    tick_days = {1, 5, 10, 15, 20, 25, total_days, today_day}
    if peak_count > 0:
        tick_days.add(peak_day)

    # Remove ticks too close to each other except today/peak
    priority = {today_day, peak_day, 1, total_days}
    filtered_ticks = set()
    for d in sorted(tick_days):
        if any(abs(d - existing) == 1 for existing in filtered_ticks):
            if d in priority:
                filtered_ticks = {x for x in filtered_ticks if abs(d - x) != 1 or x in priority}
                filtered_ticks.add(d)
        else:
            filtered_ticks.add(d)

    for day in range(1, total_days + 1):
        cx = chart_x0 + (day - 1) * chart_step
        cnt = days[day]
        is_future = day > today_day
        is_today = day == today_day
        is_peak = peak_count > 0 and day == peak_day

        if is_future:
            chart_elems.append(
                f'<circle cx="{cx:.1f}" cy="{baseline_y:.1f}" r="2.2" fill="none" stroke="{t["slot_future"]}" stroke-width="0.9" stroke-dasharray="1.5 1.5"/>'
            )
        elif cnt == 0:
            chart_elems.append(
                f'<circle cx="{cx:.1f}" cy="{baseline_y:.1f}" r="2.2" fill="{t["slot_empty"]}"/>'
            )
        else:
            n_dots = map_dots(cnt, max(peak_count, 1), max_rows)
            for row in range(n_dots):
                cy = baseline_y - row * dot_pitch
                if is_today or (is_peak and row >= n_dots - 2):
                    fill = t["accent"]
                else:
                    fill = t["ink"]
                chart_elems.append(
                    f'<circle cx="{cx:.1f}" cy="{cy:.1f}" r="{dot_r}" fill="{fill}"/>'
                )
            if is_peak or is_today or cnt >= max(10, math.ceil(peak_count * 0.45)):
                ly = baseline_y - (n_dots - 1) * dot_pitch - 8.5
                lcolor = t["accent"] if (is_today or is_peak) else t["ink_soft"]
                chart_elems.append(
                    f'<text x="{cx:.1f}" y="{ly:.1f}" font-family="{MONO}" font-size="8.5" font-weight="700" fill="{lcolor}" text-anchor="middle">{cnt}</text>'
                )

        if is_today:
            chart_elems.append(
                f'<circle cx="{cx:.1f}" cy="{baseline_y + 10:.1f}" r="2" fill="{t["accent"]}"/>'
            )

        if day in filtered_ticks:
            lbl_color = t["accent"] if (is_today or is_peak) else t["muted"]
            fw = "700" if (is_today or is_peak) else "500"
            chart_elems.append(
                f'<text x="{cx:.1f}" y="{baseline_y + 24:.1f}" font-family="{MONO}" font-size="9" font-weight="{fw}" fill="{lbl_color}" text-anchor="middle">{day:02d}</text>'
            )

    def seg_meter(x: float, label: str, value: int, denom: int, color: str) -> str:
        pct = (value / denom * 100.0) if denom > 0 else 0.0
        n_segs = 20
        filled = round(n_segs * (value / denom)) if denom > 0 else 0
        segs = [
            f'<rect x="{x + i * 11.4:.1f}" y="326" width="8" height="6" rx="1.8" fill="{color if i < filled else t["bar_track"]}"/>'
            for i in range(n_segs)
        ]
        return (
            f'<text x="{x}" y="315" font-family="{MONO}" font-size="8.8" letter-spacing="1.0" fill="{t["muted"]}">{label}</text>'
            f'<text x="{x + 225}" y="315" font-family="{MONO}" font-size="9.2" font-weight="700" fill="{t["ink"]}" text-anchor="end">{value} ({pct:.0f}%)</text>'
            + "".join(segs)
        )

    if stats["has_private"]:
        m2_label, m2_val = "PRIVATE ACTIVITY", stats["private_total"]
        m3_label, m3_val = "PUBLIC REPOS / OTHER", stats["public_other"]
    else:
        m2_label, m2_val = "PULL REQUESTS &amp; ISSUES", stats["prs"] + stats["issues"]
        m3_label, m3_val = "NEW REPOSITORIES", stats["repos"]

    meters = (
        seg_meter(38, "PUBLIC COMMITS", stats["pub_commits"], total, t["ink"])
        + seg_meter(328, m2_label, m2_val, total, t["accent"])
        + seg_meter(618, m3_label, m3_val, total, t["ink_soft"])
    )

    elapsed_pct = round(today_day / total_days * 100)
    peak_sub = f"{peak_day:02d} {MONTH_ABBR[stats['month']]}" if peak_count > 0 else "—"
    total_dot_x = 38 + max(1, len(str(total))) * 22 + 12
    peak_sub_x = 462 + max(1, len(str(peak_count))) * 22 + 14

    aria = (
        f"GitHub contributions for {stats['month_label']}: "
        f"{total} total contributions, {stats['active_days']} active days, "
        f"peak {peak_count} on {peak_sub}"
    )

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-label="{aria}">
  <defs>
    <pattern id="{pattern_id}" width="16" height="16" patternUnits="userSpaceOnUse">
      <circle cx="1.5" cy="1.5" r="0.85" fill="{t["dot_bg"]}"/>
    </pattern>
    <linearGradient id="{glass_id}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="{t["grad_a"]}"/>
      <stop offset="100%" stop-color="{t["grad_b"]}"/>
    </linearGradient>
  </defs>

  <!-- Clear-tech container -->
  <rect x="0.75" y="0.75" width="{w - 1.5}" height="{h - 1.5}" rx="18" fill="url(#{glass_id})" stroke="{t["border"]}" stroke-width="1.2"/>
  <rect x="1.5" y="1.5" width="{w - 3}" height="{h - 3}" rx="17" fill="url(#{pattern_id})" opacity="0.45"/>
  <line x1="22" y1="2.2" x2="{w - 22}" y2="2.2" stroke="#FFFFFF" stroke-width="1" opacity="{t["top_hi_op"]}"/>

  <!-- Header bar -->
  <line x1="0.75" y1="44" x2="{w - 0.75}" y2="44" stroke="{t["border"]}" stroke-width="1"/>
  <circle cx="38" cy="22.5" r="4" fill="{t["accent"]}"/>
  <text x="50" y="26.5" font-family="{MONO}" font-size="11" font-weight="600" letter-spacing="1.6" fill="{t["ink"]}">ACTIVITY.TELEMETRY // {stats["month_label"]}</text>

  <text x="646" y="26.5" font-family="{MONO}" font-size="10" letter-spacing="1.1" fill="{t["muted"]}" text-anchor="end">MONTH PROGRESS {today_day}/{total_days} ({elapsed_pct}%)</text>
  <rect x="662" y="11" width="188" height="23" rx="11.5" fill="{t["pill_bg"]}" stroke="{t["border"]}" stroke-width="1"/>
  <text x="756" y="26" font-family="{MONO}" font-size="9.8" font-weight="600" letter-spacing="1.0" fill="{t["ink"]}" text-anchor="middle">UPDATED · {stats["snapshot_label"]}</text>

  <!-- KPI row (4 cells) -->
  <line x1="0.75" y1="128" x2="{w - 0.75}" y2="128" stroke="{t["border"]}" stroke-width="1"/>
  <line x1="220" y1="44" x2="220" y2="128" stroke="{t["border"]}" stroke-width="1"/>
  <line x1="440" y1="44" x2="440" y2="128" stroke="{t["border"]}" stroke-width="1"/>
  <line x1="660" y1="44" x2="660" y2="128" stroke="{t["border"]}" stroke-width="1"/>

  <!-- KPI 1: Total -->
  <text x="38" y="68" font-family="{MONO}" font-size="9.2" letter-spacing="1.4" fill="{t["muted"]}">TOTAL CONTRIBUTIONS</text>
  <text x="38" y="109" font-family="{MONO}" font-size="38" font-weight="700" letter-spacing="-1.5" fill="{t["ink"]}">{total}</text>
  <circle cx="{total_dot_x}" cy="96" r="3.5" fill="{t["accent"]}"/>
  <text x="{total_dot_x + 11}" y="100" font-family="{MONO}" font-size="9.5" letter-spacing="0.8" fill="{t["muted"]}">{MONTH_ABBR[stats["month"]]}</text>

  <!-- KPI 2: Active days -->
  <text x="242" y="68" font-family="{MONO}" font-size="9.2" letter-spacing="1.4" fill="{t["muted"]}">ACTIVE DAYS</text>
  <text x="242" y="109" font-family="{MONO}" font-size="38" font-weight="700" letter-spacing="-1.5" fill="{t["ink"]}">{stats["active_days"]:02d}</text>
  <text x="302" y="100" font-family="{MONO}" font-size="11" letter-spacing="0.6" fill="{t["muted"]}">/ {today_day} ELAPSED</text>

  <!-- KPI 3: Peak day -->
  <text x="462" y="68" font-family="{MONO}" font-size="9.2" letter-spacing="1.4" fill="{t["muted"]}">PEAK DAY</text>
  <text x="462" y="109" font-family="{MONO}" font-size="38" font-weight="700" letter-spacing="-1.5" fill="{t["accent"]}">{peak_count}</text>
  <text x="{peak_sub_x}" y="100" font-family="{MONO}" font-size="11" letter-spacing="0.6" fill="{t["muted"]}">{peak_sub}</text>

  <!-- KPI 4: Streaks -->
  <text x="682" y="68" font-family="{MONO}" font-size="9.2" letter-spacing="1.4" fill="{t["muted"]}">MAX STREAK</text>
  <text x="682" y="109" font-family="{MONO}" font-size="38" font-weight="700" letter-spacing="-1.5" fill="{t["ink"]}">{stats["max_streak"]:02d}<tspan font-size="16" font-weight="600" fill="{t["muted"]}">D</tspan></text>
  <text x="760" y="100" font-family="{MONO}" font-size="10" letter-spacing="0.6" fill="{t["muted"]}">CUR {stats["current_streak"]:02d}D</text>

  <!-- Dot-matrix daily pulse chart -->
  <text x="38" y="148" font-family="{MONO}" font-size="9" letter-spacing="1.4" fill="{t["muted"]}">DAILY PULSE MATRIX  //  DAY 01 — {total_days:02d}</text>
  <circle cx="690" cy="145" r="2.8" fill="{t["ink"]}"/>
  <text x="698" y="148" font-family="{MONO}" font-size="8.6" letter-spacing="0.9" fill="{t["muted"]}">ACTIVE</text>
  <circle cx="752" cy="145" r="2.8" fill="{t["accent"]}"/>
  <text x="760" y="148" font-family="{MONO}" font-size="8.6" letter-spacing="0.9" fill="{t["muted"]}">PEAK / TODAY</text>

  {"".join(chart_elems)}

  <!-- Bottom breakdown strip -->
  <line x1="0.75" y1="292" x2="{w - 0.75}" y2="292" stroke="{t["border"]}" stroke-width="1"/>
  <line x1="294" y1="292" x2="294" y2="{h - 0.75}" stroke="{t["border"]}" stroke-width="1"/>
  <line x1="586" y1="292" x2="586" y2="{h - 0.75}" stroke="{t["border"]}" stroke-width="1"/>
  {meters}

  {crosshair(18, h - 18, t["cross"], 3.0)}
  {crosshair(w - 18, h - 18, t["cross"], 3.0)}
</svg>
'''


def update_readme_block(stats: dict) -> None:
    if not README_PATH.exists():
        return
    text = README_PATH.read_text(encoding="utf-8")
    start_marker = "<!-- TELEMETRY:START -->"
    end_marker = "<!-- TELEMETRY:END -->"
    if start_marker not in text or end_marker not in text:
        return

    scope_label = "INCLUDES PRIVATE CONTRIBUTIONS" if stats["has_private"] else "PUBLIC ACTIVITY"
    peak_sub = f"{stats['peak_day']:02d} {MONTH_ABBR[stats['month']]}" if stats["peak_count"] > 0 else "—"
    block = f"""{start_marker}
### `[ 00 ]` TELEMETRY // CURRENT MONTH CONTRIBUTIONS (`{stats["month_label"]}`)

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./assets/contributions-month-dark.svg" />
  <source media="(prefers-color-scheme: light)" srcset="./assets/contributions-month-light.svg" />
  <img alt="{stats["month_label"]} GitHub contributions: {stats["total"]} total, {stats["active_days"]} active days, peak {stats["peak_count"]} on {peak_sub}" src="./assets/contributions-month-light.svg" width="100%" />
</picture>

<sub>`AUTO-UPDATED DAILY` &nbsp;·&nbsp; `WINDOW: {stats["year"]:04d}-{stats["month"]:02d}-01 → {stats["year"]:04d}-{stats["month"]:02d}-{stats["total_days"]:02d}` &nbsp;·&nbsp; `SNAPSHOT: {stats["snapshot_iso"]}` &nbsp;·&nbsp; `{scope_label}`</sub>

</div>
{end_marker}"""

    updated = re.sub(
        re.escape(start_marker) + r".*?" + re.escape(end_marker),
        block,
        text,
        flags=re.DOTALL,
    )
    if updated != text:
        README_PATH.write_text(updated, encoding="utf-8")


def main() -> int:
    today = dt.datetime.now(dt.timezone.utc).date()
    override = os.environ.get("TELEMETRY_DATE")
    if override:
        today = dt.date.fromisoformat(override)

    cc = fetch_month_contributions(USERNAME, today.year, today.month, TOKEN)
    stats = compute_stats(cc, today)

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for theme in ("light", "dark"):
        svg = render_contributions_svg(stats, theme)
        (ASSETS_DIR / f"contributions-month-{theme}.svg").write_text(svg, encoding="utf-8")

    update_readme_block(stats)
    print(
        f"Updated {stats['month_label']}: total={stats['total']}, "
        f"pub_commits={stats['pub_commits']}, private_total={stats['private_total']} "
        f"(priv_commits={stats['priv_commits']}, priv_repos={stats['priv_repos']}, restricted={stats['restricted']}), "
        f"pub_other={stats['public_other']}, "
        f"active={stats['active_days']}/{stats['today_day']}, "
        f"peak={stats['peak_count']}@{stats['peak_day']}, "
        f"streak={stats['max_streak']}d (cur {stats['current_streak']}d), "
        f"has_private={stats['has_private']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
