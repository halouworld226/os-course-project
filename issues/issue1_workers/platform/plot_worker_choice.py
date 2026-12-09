"""Draw a focused worker-selection chart from randomized repeat summaries."""
import argparse
import csv
from html import escape
from pathlib import Path


def draw(source, destination):
    rows = [{key: float(value) if key != "workers" and key != "repeats" else int(value)
             for key, value in row.items()}
            for row in csv.DictReader(source.open(encoding="utf-8-sig"))]
    by_count = {row["workers"]: row for row in rows}
    first, balanced, fastest = by_count[4], by_count[32], by_count[50]
    x0, xspan = 100, 730
    def x(worker):
        return x0 + (worker - 4) / 46 * xspan
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="850" viewBox="0 0 1200 850">',
             '<rect width="1200" height="850" fill="#f7fafb"/>',
             '<style>text{font-family:"Microsoft YaHei","Noto Sans CJK SC",sans-serif;fill:#173b4a} .small{font-size:12px;fill:#526d79} .title{font-size:21px;font-weight:bold} .panel{font-size:16px;font-weight:bold}</style>',
             '<text x="35" y="35" class="title">2 核 4 GB：80 张混合优先级图片，worker 数量如何选</text>',
             '<text x="35" y="60" class="small">每档 5 次，随机顺序复测；青线为中位数，平均完成时间的细竖线为五次实测范围。橙点：32 worker；红点：50 worker。</text>']
    panels = [
        ("整批平均完成时间 / 秒（低更好）", "completion_median_s", .84, 1.38, [0.9, 1.0, 1.1, 1.2, 1.3]),
        ("P95 完成时间 / 秒（低更好）", "p95_median_s", 2.53, 2.89, [2.6, 2.7, 2.8]),
        ("吞吐量 / 张每秒（高更好）", "throughput_median", 24.5, 27.1, [25, 26, 27]),
    ]
    for panel, (title, key, low, high, ticks) in enumerate(panels):
        top = 115 + panel * 240
        bottom = top + 165
        def y(value):
            return bottom - (value - low) / (high - low) * (bottom - top)
        parts.append(f'<text x="80" y="{top-20}" class="panel">{escape(title)}</text>')
        parts.append(f'<path d="M {x0} {top} V {bottom} H {x0+xspan}" fill="none" stroke="#a6bac3"/>')
        for tick in ticks:
            yy = y(tick)
            parts.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+xspan}" y2="{yy:.1f}" stroke="#e2eaee"/>')
            parts.append(f'<text x="{x0-10}" y="{yy+4:.1f}" text-anchor="end" class="small">{tick:g}</text>')
        if panel == 0:
            for row in rows:
                xx = x(row["workers"])
                parts.append(f'<line x1="{xx:.1f}" y1="{y(row["completion_min_s"]):.1f}" x2="{xx:.1f}" y2="{y(row["completion_max_s"]):.1f}" stroke="#91b8b5" stroke-width="2"/>')
        point_string = " ".join(f'{x(row["workers"]):.1f},{y(row[key]):.1f}' for row in rows)
        parts.append(f'<polyline points="{point_string}" fill="none" stroke="#008577" stroke-width="3"/>')
        for row in rows:
            color = "#b02432" if row["workers"] == 50 else "#cb7d1a" if row["workers"] == 32 else "#008577"
            radius = 6 if row["workers"] in (32, 50) else 3
            parts.append(f'<circle cx="{x(row["workers"]):.1f}" cy="{y(row[key]):.1f}" r="{radius}" fill="{color}"/>')
        for worker in (4, 16, 24, 32, 36, 40, 50):
            parts.append(f'<text x="{x(worker):.1f}" y="{bottom+20}" text-anchor="middle" class="small">{worker}</text>')
        parts.append(f'<text x="{x0+xspan}" y="{bottom+39}" text-anchor="end" class="small">worker 数</text>')
    notes = [
        ("候选配置", 105),
        (f"4 worker：{first['completion_median_s']:.3f} 秒", 145),
        (f"32 worker：{balanced['completion_median_s']:.3f} 秒", 175),
        (f"50 worker：{fastest['completion_median_s']:.3f} 秒", 205),
        ("32 相对 4：平均快 29.8%", 260),
        ("32 相对 4：吞吐低 5.6%", 290),
        ("32 相对 4：P95 高 6.0%", 320),
        ("32 已取得 4→50", 385),
        ("平均改善量的 89.4%", 415),
        ("32 与 36 的平均时间", 485),
        ("差 0.3%，小于实测波动", 515),
        ("严格追求平均时间：50", 590),
        ("兼顾吞吐和尾部：32", 620),
    ]
    for value, yy in notes:
        font = ' class="panel"' if yy in (105, 385, 590) else ' class="small"'
        parts.append(f'<text x="875" y="{yy}"{font}>{escape(value)}</text>')
    parts.append('</svg>')
    destination.write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    output = args.output or args.summary.with_name("choice.svg")
    draw(args.summary, output)
    print(output)