#!/usr/bin/env python3
"""Render a daily cost report beside its JSON input, replacing the previous HTML."""

import argparse
from collections import Counter
from datetime import datetime
from html import escape
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo


def count(value):
    return "Unknown" if value is None else f"{value:,}"


def money(value):
    return "Unknown" if value is None else f"${value:,.2f}"


def display_cell(value):
    if isinstance(value, datetime):
        return f'<time datetime="{escape(value.isoformat())}">{value:%Y-%m-%d %H:%M %Z}</time>'
    return escape(str(value))


def table(headers, rows):
    heading = "".join(f'<th scope="col">{escape(label)}</th>' for label in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{display_cell(value)}</td>" for value in row) + "</tr>"
        for row in rows
    )
    return f'<div class="table"><table><thead><tr>{heading}</tr></thead><tbody>{body}</tbody></table></div>'


def render(report):
    week = report["prior_7_local_days"]
    timezone = report["timezone"]
    stamp = datetime.fromisoformat(report["generated_at"])
    zone = ZoneInfo(timezone)
    local = stamp.astimezone(zone)

    def local_time(value, missing="Unknown"):
        return datetime.fromisoformat(value).astimezone(zone) if value else missing

    compaction = week.get("native_compaction", {})
    shared = week.get("shared_operations", {})
    undated = report.get("undated_evidence", {})
    undated_note = (
        f"<p>Outside the dated subtotal: {count(undated['item_turns'])} undated item turns, "
        f"with {money(undated.get('item_priced_usd'))} in known costs.</p>"
        if undated.get("item_turns") else ""
    )
    rate = compaction.get("turn_rate")
    coverage = week["item_attribution_and_pricing_coverage"]
    coverage_note = (
        "Coverage is incomplete. This subtotal includes priced item work assigned to the reporting dates."
        if coverage != "complete" else "Item attribution and pricing coverage is complete."
    )
    daily = table(
        ("Date", "Priced item cost", "Items", "Turns", "Unpriced or unallocated turns"),
        (
            (day["day"], money(day["spend_usd"]) if day["turn_count"] else "—",
             count(day["item_count"]), count(day["turn_count"]),
             count(day["unpriced_item_turns"] + day["unallocated_turns"]))
            for day in week["days"]
        ),
    )

    cohorts = report["prework_cohorts"]
    cohort_details = table(
        ("Work", "Complexity", "Components", "Integration", "Verification", "Samples",
         "Mean", "Sample std. dev.", "Median", "75th percentile", "Confidence"),
        (
            (row["type"], row["complexity"], row["components"], row["integration_burden"],
             row["verification_burden"], count(row["n"]), money(row["mean_usd"]),
             money(row["sample_standard_deviation_usd"]), money(row["median_usd"]),
             money(row["p75_usd"]), row["confidence"])
            for row in cohorts
        ),
    ) if cohorts else "<p>No comparable groups have enough verified evidence for a cost estimate.</p>"
    size_costs = report.get("tshirt_costs", {})
    ranges = size_costs.get("ranges", [])
    size_details = table(
        ("Size", "Samples", "Mean", "Sample std. dev.", "Typical cost range"),
        (
            (row["label"], count(row["n"]), money(row["mean_usd"]),
             money(row["sample_standard_deviation_usd"]),
             f"{money(row['low_usd'])} – {money(row['high_usd'])}"
             if row["low_usd"] is not None else "Need at least two samples")
            for row in ranges
        ),
    ) if ranges else "<p>No accepted items in this window have both a recorded size and complete cost coverage.</p>"
    unclassified = size_costs.get("unclassified_samples", 0)
    size_note = (
        f"<p>{count(unclassified)} otherwise eligible items have no recorded size and are excluded.</p>"
        if unclassified else ""
    )
    completed = report["completed_full_lifecycle_last_7_local_days"]
    completed_details = table(
        ("Work item", "Completed", "Outcome", "Actual cost", "Coverage"),
        ((row["item_id"], local_time(row["completed_at"]), row["outcome"],
          money(row["actual_usd"]), row["telemetry_coverage"])
         for row in completed),
    ) if completed else "<p>No completed lifecycle records in this reporting window.</p>"

    items = report["items"]
    states = Counter(item["state"] for item in items)
    state_summary = ", ".join(f"{count(n)} {state}" for state, n in sorted(states.items(), key=lambda pair: str(pair[0])))
    amounts = (
        ("cap_usd", "Budget"), ("spent_usd", "Measured spend"), ("remaining_usd", "Remaining"),
        ("cost_to_finish_usd", "Forecast to finish"),
    )
    amount_columns = [(key, label) for key, label in amounts if any(row.get(key) is not None for row in items)]
    reason_column = any(row.get("reason") for row in items)
    size_column = any(row.get("size") for row in items)
    delivered_column = any(row.get("delivered_at") for row in items)
    item_table = table(
        ("Work item", "Lifecycle", "Completed", *(("Delivered",) if delivered_column else ()),
         *(("Size",) if size_column else ()), *(label for _, label in amount_columns),
         *(("Review reason",) if reason_column else ())),
        (
            (row["item_id"], row["state"],
             local_time(row.get("completed_at"), "Unknown" if row["state"] in {"Completed", "Accepted"} else "—"),
             *((local_time(row.get("delivered_at"), "—"),) if delivered_column else ()),
             *((row.get("size") or "—",) if size_column else ()),
             *(money(row.get(key)) for key, _ in amount_columns),
             *((row["reason"].replace("_", " ") if row.get("reason") else "—",) if reason_column else ()))
            for row in sorted(
                items, key=lambda row: (not bool(row.get("reforecast_required")), row["item_id"])
            )
        ),
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Development cost report</title>
<style>
  :root {{ color-scheme: light dark; font-family: system-ui, sans-serif; }}
  body {{ max-width: 68rem; margin: 2rem auto; padding: 0 1.25rem; line-height: 1.5; }}
  h1, h2, p {{ margin-block: .55rem; }}
  section, details {{ margin-block: 1.6rem; }}
  .summary {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr)); gap: .75rem; }}
  .card {{ border: 1px solid GrayText; border-radius: .5rem; padding: .85rem 1rem; }}
  .card strong {{ display: block; font-size: 1.55rem; margin-top: .15rem; }}
  .table {{ overflow-x: auto; }}
  table {{ width: 100%; border-collapse: collapse; }}
  th, td {{ text-align: left; padding: .5rem .65rem; border-bottom: 1px solid GrayText; }}
  td {{ font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }}
  summary {{ cursor: pointer; font-weight: 650; }}
  footer {{ border-top: 1px solid GrayText; margin-top: 2rem; padding-top: .75rem; }}
</style></head>
<body><main>
<h1>Development cost report</h1>
<p>{escape(week['from'])} through {escape(week['through'])}
 · Seven completed calendar days in {escape(timezone)}</p>
<div class="summary">
  <div class="card">Priced item subtotal<strong>{money(week['spend_usd'])}</strong></div>
  <div class="card">Priced shared operations<strong>{money(shared.get('priced_usd'))}</strong></div>
</div>
<p>{coverage_note} {count(week["unknown_or_unallocated_turns"])} turns are unpriced or unallocated.</p>
{undated_note}
<p>Shared operations coverage: {escape(str(shared.get("source_coverage", "unknown")))}.</p>
<section><h2>Daily item costs</h2>{daily}</section>
<section><h2>Compaction frequency</h2>
<p>{count(compaction.get('verified_turns_with_markers'))} of
{count(compaction.get('verified_turns'))} verified turns had a compaction
({f'{rate:.1%}' if rate is not None else 'rate unknown'}).
Coverage is unknown for {count(compaction.get('unknown_turns'))} turns.
Compaction markers count context compactions, separate from worker restarts.</p></section>
<section><h2>Typical costs by T-shirt size</h2>
<p>Ranges use accepted work with a recorded size and complete cost coverage. They show the mean plus or minus one sample standard deviation, with a floor of $0.
Only completed items with a recorded size and complete cost coverage are included.</p>
{size_details}{size_note}</section>
<details><summary>Detailed cost groups</summary>{cohort_details}</details>
<section><h2>Completed work</h2>{completed_details}</section>
<details><summary>Work item budgets ({count(len(items))})</summary>
<p>{escape(state_summary)}</p>{item_table}</details>
<footer><p>{escape(report['rate_basis'])}.</p>
<p>Generated <time datetime="{escape(stamp.isoformat())}">{local:%Y-%m-%d %H:%M %Z}</time>.</p></footer>
</main>
<script>
  const localTime = new Intl.DateTimeFormat(undefined, {{
    year: 'numeric', month: 'short', day: 'numeric',
    hour: 'numeric', minute: '2-digit', timeZoneName: 'short'
  }});
  for (const stamp of document.querySelectorAll('time')) {{
    stamp.textContent = localTime.format(new Date(stamp.dateTime));
  }}
</script>
</body></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="Input JSON report")
    args = parser.parse_args()
    output = args.report.with_suffix(".html")
    if output.resolve() == args.report.resolve():
        parser.error("The input and output paths must be different.")
    html = render(json.loads(args.report.read_text(encoding="utf-8")))
    # Replace only a complete render. A failed refresh leaves the last report readable.
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(html)
        temporary.replace(output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    print(output.resolve())


if __name__ == "__main__":
    main()
