#!/usr/bin/env python3
"""Fetches GitHub profile stats via GraphQL and renders matching-theme SVGs.

Uses only the Python standard library so it runs cleanly in GitHub Actions
(ubuntu-latest) with GITHUB_TOKEN and zero third-party API dependencies.

Usage:
    GITHUB_TOKEN=... python3 scripts/build_stats.py
    python3 scripts/build_stats.py --user suryaanshs007
"""
from __future__ import annotations

import argparse
import html
import json
import math
import os
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets"

MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace"
SANS = "Verdana,Geneva,DejaVu Sans,sans-serif"
BG, BAR, FG, DIM = "#0b0f14", "#11171f", "#c9d6df", "#5c6f7c"
BORDER = "#1c2530"
TEAL, PURPLE = "#8ab4c8", "#a58bd6"

GRAPHQL_URL = "https://api.github.com/graphql"
QUERY = """
query($login: String!) {
  user(login: $login) {
    allRepos: repositories(ownerAffiliations: OWNER, privacy: PUBLIC) {
      totalCount
    }
    ownedRepos: repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100) {
      nodes {
        stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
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
    pullRequests(first: 1) {
      totalCount
    }
    issues(first: 1) {
      totalCount
    }
    repositoriesContributedTo(
      contributionTypes: [COMMIT, ISSUE, PULL_REQUEST, REPOSITORY]
      first: 1
    ) {
      totalCount
    }
  }
}
"""


def get_token() -> str:
    for var in ("GITHUB_TOKEN", "GH_TOKEN"):
        tok = os.environ.get(var, "").strip()
        if tok:
            return tok
    try:
        res = subprocess.run(
            ["gh", "auth", "token"], check=True, capture_output=True, text=True
        )
        tok = res.stdout.strip()
        if tok:
            return tok
    except (FileNotFoundError, subprocess.CalledProcessError):
        pass
    raise SystemExit("error: set GITHUB_TOKEN (or log in with `gh auth login`)")


def fetch_stats(login: str, token: str) -> dict:
    payload = json.dumps({"query": QUERY, "variables": {"login": login}}).encode("utf-8")
    req = urllib.request.Request(
        GRAPHQL_URL,
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{login}-readme-stats",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("errors"):
        raise SystemExit(f"GraphQL error: {data['errors']}")
    user = data["data"]["user"]

    days = [
        day
        for week in user["contributionsCollection"]["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
    ]
    last_31 = days[-31:]

    stars = sum(r["stargazerCount"] for r in user["ownedRepos"]["nodes"])
    lang_bytes: dict[str, int] = {}
    lang_colors: dict[str, str] = {}
    for repo in user["ownedRepos"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            lang_bytes[name] = lang_bytes.get(name, 0) + edge["size"]
            if edge["node"].get("color"):
                lang_colors[name] = edge["node"]["color"]

    total_bytes = sum(lang_bytes.values()) or 1
    top_langs = [
        {
            "name": name,
            "bytes": size,
            "pct": size * 100.0 / total_bytes,
            "color": lang_colors.get(name, TEAL),
        }
        for name, size in sorted(lang_bytes.items(), key=lambda kv: -kv[1])[:6]
    ]

    return {
        "login": login,
        "public_repos": user["allRepos"]["totalCount"],
        "contributions": user["contributionsCollection"]["contributionCalendar"]["totalContributions"],
        "commits_year": user["contributionsCollection"]["totalCommitContributions"],
        "stars": stars,
        "prs": user["pullRequests"]["totalCount"],
        "issues": user["issues"]["totalCount"],
        "contributed_to": user["repositoriesContributedTo"]["totalCount"],
        "last_31": last_31,
        "top_langs": top_langs,
    }


def _esc(s: object) -> str:
    return html.escape(str(s), quote=True)


def badge_svg(label: str, value: str, color: str) -> str:
    """Flat-square badge matching shields.io proportions (20px tall)."""
    # Approximate Verdana 11px width (generous enough to avoid clipping)
    def text_w(s: str) -> int:
        return max(20, int(round(sum(4.0 if c in "il1.,:| " else 6.8 if c.isdigit() else 6.6 for c in s))))

    lw = text_w(label) + 12
    vw = text_w(value) + 12
    w = lw + vw
    h = 20
    lx = lw / 2
    vx = lw + vw / 2
    title = f"{label}: {value}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
        f'viewBox="0 0 {w} {h}" role="img" aria-label="{_esc(title)}">\n'
        f'  <title>{_esc(title)}</title>\n'
        f'  <rect width="{lw}" height="{h}" fill="{BAR}"/>\n'
        f'  <rect x="{lw}" width="{vw}" height="{h}" fill="{color}"/>\n'
        f'  <g text-anchor="middle" font-family="{SANS}" font-size="11" '
        f'text-rendering="geometricPrecision">\n'
        f'    <text x="{lx:.1f}" y="14" fill="#ffffff">{_esc(label)}</text>\n'
        f'    <text x="{vx:.1f}" y="14" fill="{BG}" font-weight="600">{_esc(value)}</text>\n'
        f'  </g>\n'
        f'</svg>\n'
    )


def _monotone_path(pts: list[tuple[float, float]]) -> str:
    """Fritsch-Carlson monotone cubic Bezier SVG path (never overshoots baseline)."""
    n = len(pts)
    if n == 0:
        return ""
    if n == 1:
        return f"M{pts[0][0]:.2f},{pts[0][1]:.2f}"

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    dxs = [xs[i + 1] - xs[i] for i in range(n - 1)]
    dys = [ys[i + 1] - ys[i] for i in range(n - 1)]
    ms = [dys[i] / dxs[i] if dxs[i] else 0.0 for i in range(n - 1)]

    c1s = [ms[0]]
    for i in range(n - 2):
        m0, m1 = ms[i], ms[i + 1]
        if m0 * m1 <= 0:
            c1s.append(0.0)
        else:
            dx0, dx1 = dxs[i], dxs[i + 1]
            common = dx0 + dx1
            c1s.append(3 * common / ((common + dx1) / m0 + (common + dx0) / m1))
    c1s.append(ms[-1])

    parts = [f"M{xs[0]:.2f},{ys[0]:.2f}"]
    for i in range(n - 1):
        dx = dxs[i] / 3.0
        x1, y1 = xs[i] + dx, ys[i] + c1s[i] * dx
        x2, y2 = xs[i + 1] - dx, ys[i + 1] - c1s[i + 1] * dx
        parts.append(f"C{x1:.2f},{y1:.2f} {x2:.2f},{y2:.2f} {xs[i + 1]:.2f},{ys[i + 1]:.2f}")
    return " ".join(parts)


def _nice_ticks(max_val: int) -> tuple[int, list[int]]:
    if max_val <= 4:
        return 4, [0, 2, 4]
    raw_step = max_val / 4.0
    mag = 10 ** math.floor(math.log10(raw_step))
    norm = raw_step / mag
    step = (1 if norm <= 1 else 2 if norm <= 2 else 5 if norm <= 5 else 10) * mag
    top = int(math.ceil(max_val / step) * step)
    ticks = list(range(0, top + 1, int(step)))
    return top, ticks


def activity_svg(stats: dict) -> str:
    w, h = 840, 232
    pad_l, pad_r, pad_t, pad_b = 48, 28, 56, 38
    plot_w = w - pad_l - pad_r
    plot_h = h - pad_t - pad_b

    days = stats["last_31"]
    counts = [d["contributionCount"] for d in days]
    total_31 = sum(counts)
    y_max, ticks = _nice_ticks(max(counts) if counts else 0)

    n = len(days)
    pts: list[tuple[float, float]] = []
    for i, c in enumerate(counts):
        x = pad_l + (plot_w * i / (n - 1) if n > 1 else plot_w / 2)
        y = pad_t + plot_h - (c / y_max) * plot_h
        pts.append((x, y))

    line_d = _monotone_path(pts)
    base_y = pad_t + plot_h
    area_d = (
        f"{line_d} L{pts[-1][0]:.2f},{base_y:.2f} L{pts[0][0]:.2f},{base_y:.2f} Z"
        if pts
        else ""
    )

    grid_lines = []
    for t in ticks:
        y = pad_t + plot_h - (t / y_max) * plot_h
        dash = ' stroke-dasharray="3 4"' if t > 0 else ""
        grid_lines.append(
            f'  <line x1="{pad_l}" y1="{y:.2f}" x2="{w - pad_r}" y2="{y:.2f}" '
            f'stroke="{BORDER}" stroke-width="1"{dash}/>'
        )
        grid_lines.append(
            f'  <text x="{pad_l - 10}" y="{y + 3.5:.2f}" text-anchor="end" '
            f'font-size="10.5" fill="{DIM}">{t}</text>'
        )

    # X-axis labels every 5 days plus the last day if spaced nicely
    x_labels = []
    label_idxs = list(range(0, n, 5))
    if n - 1 - label_idxs[-1] >= 3:
        label_idxs.append(n - 1)
    elif label_idxs[-1] != n - 1:
        label_idxs[-1] = n - 1
    for i in label_idxs:
        dt = datetime.strptime(days[i]["date"], "%Y-%m-%d")
        lbl = dt.strftime("%b %-d") if os.name != "nt" else dt.strftime("%b %d").replace(" 0", " ")
        anchor = "start" if i == 0 else "end" if i == n - 1 else "middle"
        x_labels.append(
            f'  <text x="{pts[i][0]:.2f}" y="{h - 14}" text-anchor="{anchor}" '
            f'font-size="10.5" fill="{DIM}">{lbl}</text>'
        )

    dots = []
    for (x, y), c in zip(pts, counts):
        if c > 0:
            dots.append(
                f'  <circle cx="{x:.2f}" cy="{y:.2f}" r="3.2" fill="{FG}" '
                f'stroke="{PURPLE}" stroke-width="1.5"/>'
            )
        else:
            dots.append(
                f'  <circle cx="{x:.2f}" cy="{y:.2f}" r="1.8" fill="{DIM}" opacity="0.65"/>'
            )

    summary = f"{total_31} contribution{'s' if total_31 != 1 else ''}"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}" font-family="{MONO}" role="img" '
        f'aria-label="contributions last 31 days: {_esc(summary)}">\n'
        f'  <title>contributions · last 31 days ({_esc(summary)})</title>\n'
        f'  <defs>\n'
        f'    <linearGradient id="area" x1="0" y1="0" x2="0" y2="1">\n'
        f'      <stop offset="0%" stop-color="{PURPLE}" stop-opacity="0.34"/>\n'
        f'      <stop offset="100%" stop-color="{PURPLE}" stop-opacity="0.0"/>\n'
        f'    </linearGradient>\n'
        f'  </defs>\n'
        f'  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="8" '
        f'fill="{BG}" stroke="{BORDER}"/>\n'
        f'  <text x="{pad_l - 20}" y="30" font-size="14" font-weight="600" fill="{FG}">'
        f'contributions <tspan fill="{DIM}">·</tspan> last 31 days</text>\n'
        f'  <text x="{w - pad_r}" y="30" text-anchor="end" font-size="11.5" fill="{TEAL}">'
        f'{_esc(summary)}</text>\n'
        + "\n".join(grid_lines) + "\n"
        + "\n".join(x_labels) + "\n"
        f'  <path d="{area_d}" fill="url(#area)"/>\n'
        f'  <path d="{line_d}" fill="none" stroke="{PURPLE}" stroke-width="2.2" '
        f'stroke-linejoin="round" stroke-linecap="round"/>\n'
        + "\n".join(dots) + "\n"
        f'</svg>\n'
    )


# Minimal 16x16 Octicon-style paths (rendered in PURPLE)
ICONS = {
    "star": (
        '<path d="M8 .25a.75.75 0 0 1 .673.418l1.882 3.815 4.21.612a.75.75 0 0 1 '
        '.416 1.279l-3.046 2.97.719 4.192a.751.751 0 0 1-1.088.791L8 12.347l-3.766 '
        '1.98a.75.75 0 0 1-1.088-.79l.72-4.194L.818 6.374a.75.75 0 0 1 .416-1.28'
        'l4.21-.611L7.327.668A.75.75 0 0 1 8 .25Z"/>'
    ),
    "commit": (
        '<path d="M11.93 8.5a4.002 4.002 0 0 1-7.86 0H.75a.75.75 0 0 1 0-1.5h3.32'
        'a4.002 4.002 0 0 1 7.86 0h3.32a.75.75 0 0 1 0 1.5Zm-1.43-.75a2.5 2.5 0 '
        '1 0-5 0 2.5 2.5 0 0 0 5 0Z"/>'
    ),
    "pr": (
        '<path d="M1.5 3.25a2.25 2.25 0 1 1 3 2.122v5.256a2.251 2.251 0 1 1-1.5 0'
        'V5.372A2.25 2.25 0 0 1 1.5 3.25Zm5.677-.177L9.573.677A.25.25 0 0 1 10 '
        '.854V2.5h1A2.5 2.5 0 0 1 13.5 5v5.628a2.251 2.251 0 1 1-1.5 0V5a1 1 0 '
        '0 0-1-1h-1v1.646a.25.25 0 0 1-.427.177L7.177 3.427a.25.25 0 0 1 0-.354Z'
        'M3.75 2.5a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Zm0 9.5a.75.75 0 1 0 0 1.5'
        '.75.75 0 0 0 0-1.5Zm8.25.75a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Z"/>'
    ),
    "issue": (
        '<path d="M8 9.5a1.5 1.5 0 1 0 0-3 1.5 1.5 0 0 0 0 3Z"/>'
        '<path d="M8 0a8 8 0 1 1 0 16A8 8 0 0 1 8 0ZM1.5 8a6.5 6.5 0 1 0 13 0 '
        '6.5 6.5 0 0 0-13 0Z"/>'
    ),
    "repo": (
        '<path d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 '
        '0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 '
        '0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708'
        'A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 '
        '0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.249.249 0 0 0-.3 0L5.4 '
        '15.7a.25.25 0 0 1-.4-.2Z"/>'
    ),
}


def stats_svg(stats: dict) -> str:
    w, h = 412, 184
    pad = 24
    rows = [
        ("star", "Total Stars", stats["stars"]),
        ("commit", "Commits (last year)", stats["commits_year"]),
        ("pr", "Pull Requests", stats["prs"]),
        ("issue", "Issues", stats["issues"]),
        ("repo", "Contributed to", stats["contributed_to"]),
    ]

    row_svg = []
    y0, dy = 66, 25
    for i, (icon, label, val) in enumerate(rows):
        y = y0 + i * dy
        row_svg.append(
            f'  <g transform="translate({pad}, {y - 11}) scale(0.82)" fill="{PURPLE}">'
            f'{ICONS[icon]}</g>\n'
            f'  <text x="{pad + 22}" y="{y}" font-size="12" fill="{TEAL}">{_esc(label)}</text>\n'
            f'  <text x="{w - pad}" y="{y}" text-anchor="end" font-size="12" '
            f'font-weight="600" fill="{FG}">{val:,}</text>'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}" font-family="{MONO}" role="img" '
        f'aria-label="git stats for {_esc(stats["login"])}">\n'
        f'  <title>git stats — {_esc(stats["login"])}</title>\n'
        f'  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="8" '
        f'fill="{BG}" stroke="{BORDER}"/>\n'
        f'  <text x="{pad}" y="32" font-size="14" font-weight="600" fill="{FG}">git stats</text>\n'
        f'  <text x="{w - pad}" y="32" text-anchor="end" font-size="11" fill="{DIM}">'
        f'@{_esc(stats["login"])}</text>\n'
        + "\n".join(row_svg) + "\n"
        f'</svg>\n'
    )


def langs_svg(stats: dict) -> str:
    w, h = 412, 184
    pad = 24
    bar_w = w - 2 * pad
    bar_h = 9
    bar_y = 54
    langs = stats["top_langs"]
    top_sum = sum(l["pct"] for l in langs) or 1.0

    segs = []
    cx = float(pad)
    for i, lang in enumerate(langs):
        sw = bar_w * (lang["pct"] / top_sum)
        if i == len(langs) - 1:
            sw = (pad + bar_w) - cx
        if sw > 0.2:
            segs.append(
                f'    <rect x="{cx:.2f}" y="{bar_y}" width="{sw:.2f}" height="{bar_h}" '
                f'fill="{_esc(lang["color"])}"/>'
            )
        cx += sw

    # 2-column x 3-row legend
    col_w = (w - 2 * pad - 18) / 2
    legend = []
    for i, lang in enumerate(langs):
        col = i % 2
        row = i // 2
        lx = pad + col * (col_w + 18)
        ly = 92 + row * 30
        name = lang["name"]
        if len(name) > 16:
            name = name[:15] + "…"
        legend.append(
            f'  <circle cx="{lx + 4:.1f}" cy="{ly - 4}" r="4" fill="{_esc(lang["color"])}"/>\n'
            f'  <text x="{lx + 15:.1f}" y="{ly}" font-size="11" fill="{TEAL}">{_esc(name)}</text>\n'
            f'  <text x="{lx + col_w:.1f}" y="{ly}" text-anchor="end" font-size="11" '
            f'fill="{DIM}">{lang["pct"]:.1f}%</text>'
        )

    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        f'width="{w}" height="{h}" font-family="{MONO}" role="img" '
        f'aria-label="top languages for {_esc(stats["login"])}">\n'
        f'  <title>top languages — {_esc(stats["login"])}</title>\n'
        f'  <defs>\n'
        f'    <clipPath id="bar-clip">\n'
        f'      <rect x="{pad}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="4.5"/>\n'
        f'    </clipPath>\n'
        f'  </defs>\n'
        f'  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" rx="8" '
        f'fill="{BG}" stroke="{BORDER}"/>\n'
        f'  <text x="{pad}" y="32" font-size="14" font-weight="600" fill="{FG}">languages</text>\n'
        f'  <text x="{w - pad}" y="32" text-anchor="end" font-size="11" fill="{DIM}">top {len(langs)}</text>\n'
        f'  <rect x="{pad}" y="{bar_y}" width="{bar_w}" height="{bar_h}" rx="4.5" fill="{BAR}"/>\n'
        f'  <g clip-path="url(#bar-clip)">\n'
        + "\n".join(segs) + "\n"
        f'  </g>\n'
        + "\n".join(legend) + "\n"
        f'</svg>\n'
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="suryaanshs007", help="GitHub username")
    args = parser.parse_args()

    token = get_token()
    stats = fetch_stats(args.user, token)

    OUT.mkdir(exist_ok=True)
    outputs = {
        "badge-repos.svg": badge_svg("repos", str(stats["public_repos"]), TEAL),
        "badge-contributions.svg": badge_svg("contributions", str(stats["contributions"]), PURPLE),
        "activity.svg": activity_svg(stats),
        "stats.svg": stats_svg(stats),
        "langs.svg": langs_svg(stats),
    }
    for name, content in outputs.items():
        path = OUT / name
        path.write_text(content, encoding="utf-8")
        print(f"wrote assets/{name} ({len(content)} bytes)")


if __name__ == "__main__":
    main()
