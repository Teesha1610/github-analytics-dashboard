#!/usr/bin/env node
/**
 * gh-metrics: terminal view of the same analytics the dashboard renders.
 *
 * Zero dependencies. Uses the fetch and parseArgs built into Node 18+, so
 * there is no install step and no supply chain to audit.
 *
 *   node cli/gh-metrics.js repo facebook/react
 *   node cli/gh-metrics.js owner vercel --limit 50
 *   node cli/gh-metrics.js repo torvalds/linux --json > linux.json
 *   node cli/gh-metrics.js rate
 */

const API_DEFAULT = process.env.ANALYTICS_API || "http://127.0.0.1:8090";

const C = {
  reset: "\x1b[0m",
  dim: "\x1b[2m",
  bold: "\x1b[1m",
  cyan: "\x1b[36m",
  amber: "\x1b[33m",
  red: "\x1b[31m",
};

const useColor = process.stdout.isTTY;
const paint = (text, color) => (useColor ? `${color}${text}${C.reset}` : String(text));

const SPARK = "▁▂▃▄▅▆▇█";

function sparkline(values) {
  if (!values.length) return "";
  const max = Math.max(...values);
  if (max === 0) return SPARK[0].repeat(values.length);
  return values
    .map((v) => SPARK[Math.min(SPARK.length - 1, Math.round((v / max) * (SPARK.length - 1)))])
    .join("");
}

function table(rows, columns) {
  if (!rows.length) return paint("  (none)", C.dim);
  const widths = columns.map((col) =>
    Math.max(col.label.length, ...rows.map((r) => String(col.value(r) ?? "").length))
  );
  const line = (cells) =>
    "  " + cells.map((cell, i) => String(cell ?? "").padEnd(widths[i])).join("  ");

  const header = paint(line(columns.map((c) => c.label)), C.dim);
  const body = rows.map((row) => line(columns.map((c) => c.value(row))));
  return [header, ...body].join("\n");
}

function heading(text) {
  return "\n" + paint(text, C.bold);
}

function hours(value) {
  if (value === null || value === undefined) return "n/a";
  if (value < 48) return `${value}h`;
  return `${(value / 24).toFixed(1)}d`;
}

function bar(pct, width = 20) {
  const filled = Math.round((pct / 100) * width);
  return "█".repeat(filled) + paint("·".repeat(width - filled), C.dim);
}

async function call(path, api) {
  let response;
  try {
    response = await fetch(`${api}${path}`);
  } catch (err) {
    throw new Error(
      `cannot reach the analytics server at ${api}\n` +
        `start it with: python -m server.app`
    );
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body.detail || `server returned ${response.status}`);
  }
  return body;
}

function renderRepo(data) {
  const r = data.repo;
  const out = [];

  out.push(heading(r.full_name));
  if (r.description) out.push("  " + paint(r.description, C.dim));
  out.push(
    "  " +
      [
        `${r.stars} stars`,
        `${r.forks} forks`,
        `${r.open_issues} open issues`,
        r.license || "no license",
        r.primary_language || "unknown language",
      ].join(paint("  ·  ", C.dim))
  );
  out.push(
    "  " + paint(`created ${r.age_days}d ago, last push ${r.days_since_push}d ago`, C.dim)
  );

  const act = data.commit_activity;
  if (act.available) {
    out.push(heading("Commit activity, 52 weeks"));
    const weekly = act.weeks.map((w) => w.total);
    out.push("  " + paint(sparkline(weekly), C.cyan));
    const trend =
      act.trend_pct === null
        ? "no prior period"
        : `${act.trend_pct > 0 ? "+" : ""}${act.trend_pct}% vs previous 4 weeks`;
    out.push(
      "  " +
        [
          `${act.total_commits} commits`,
          `${act.weekly_mean}/week avg`,
          `${act.last_4_weeks} in last 4 weeks`,
          trend,
        ].join(paint("  ·  ", C.dim))
    );
    if (act.silent_weeks) {
      out.push("  " + paint(`${act.silent_weeks} weeks with no commits`, C.dim));
    }
  }

  const c = data.contributors;
  if (c.available) {
    out.push(heading(`Contributors (${c.total_contributors} total)`));
    out.push(
      table(c.contributors, [
        { label: "author", value: (p) => p.login },
        { label: "commits", value: (p) => p.commits },
        { label: "share", value: (p) => `${p.share_pct}%` },
        { label: "weeks active", value: (p) => p.active_weeks },
        { label: "", value: (p) => bar(p.share_pct, 16) },
      ])
    );
    const risk = c.bus_factor <= 2 ? C.amber : C.dim;
    out.push(
      "  " +
        paint(
          `bus factor ${c.bus_factor}: that many people account for half the commits`,
          risk
        )
    );
  }

  const p = data.pull_requests;
  if (p.available) {
    out.push(heading(`Pull requests (last ${p.sample_size})`));
    out.push(
      "  " +
        [
          `${p.merged} merged`,
          `${p.open} open`,
          `${p.closed_unmerged} closed unmerged`,
          `${p.merge_rate_pct}% merge rate`,
        ].join(paint("  ·  ", C.dim))
    );
    out.push(
      "  " +
        [
          `median cycle ${hours(p.median_cycle_hours)}`,
          `p90 ${hours(p.p90_cycle_hours)}`,
          `median open age ${hours(p.median_open_age_hours)}`,
        ].join(paint("  ·  ", C.dim))
    );
    if (p.stale_open_over_30d) {
      out.push("  " + paint(`${p.stale_open_over_30d} open PRs older than 30 days`, C.amber));
    }
  }

  const i = data.issues;
  if (i.available) {
    out.push(heading(`Issues (last ${i.sample_size})`));
    out.push(
      "  " +
        [
          `${i.open} open`,
          `${i.closed} closed`,
          `median time to close ${hours(i.median_close_hours)}`,
        ].join(paint("  ·  ", C.dim))
    );
  }

  const punch = data.punch_card;
  if (punch.available) {
    out.push(heading("When work happens"));
    out.push(
      "  " +
        [
          `peak ${punch.peak.day} at ${String(punch.peak.hour).padStart(2, "0")}:00 UTC`,
          `${punch.weekend_pct}% on weekends`,
          `${punch.after_hours_pct}% outside 08:00-19:00`,
        ].join(paint("  ·  ", C.dim))
    );
    out.push(
      table(punch.by_day, [
        { label: "day", value: (d) => d.day },
        { label: "commits", value: (d) => d.commits },
        {
          label: "",
          value: (d) =>
            bar(punch.total ? (100 * d.commits) / punch.total : 0, 24),
        },
      ])
    );
  }

  const langs = data.languages;
  if (langs.available) {
    out.push(heading("Languages"));
    out.push(
      table(langs.languages, [
        { label: "language", value: (l) => l.name },
        { label: "share", value: (l) => `${l.share_pct}%` },
        { label: "", value: (l) => bar(l.share_pct, 24) },
      ])
    );
  }

  const meta = data.meta.rate_limit;
  const quota = meta.known
    ? `quota ${meta.remaining}/${meta.limit} remaining, resets in ${meta.reset_in_seconds}s`
    : "quota unchanged, every response came from cache";
  out.push(
    "\n" +
      paint(
        `${quota}  ·  ${data.meta.counters.api_requests} api calls, ` +
          `${data.meta.counters.cache_hits} cache hits`,
        C.dim
      )
  );

  return out.join("\n");
}

function renderOwner(data) {
  const s = data.summary;
  const out = [heading(`${data.owner}: ${s.active_repos} active repos, ${s.archived_repos} archived`)];
  out.push(
    "  " +
      [
        `${s.total_stars} stars total`,
        `${s.total_open_issues} open issues`,
        `${s.dormant_over_180d} dormant over 180d`,
      ].join(paint("  ·  ", C.dim))
  );
  out.push(heading("Repositories by stars"));
  out.push(
    table(s.repos, [
      { label: "repo", value: (r) => r.name },
      { label: "stars", value: (r) => r.stars },
      { label: "issues", value: (r) => r.open_issues },
      { label: "language", value: (r) => r.language || "-" },
      { label: "last push", value: (r) => (r.days_since_push === null ? "n/a" : `${r.days_since_push}d`) },
    ])
  );
  out.push(heading("Language spread"));
  out.push(
    table(s.languages, [
      { label: "language", value: (l) => l.name },
      { label: "repos", value: (l) => l.repos },
    ])
  );
  return out.join("\n");
}

function usage() {
  return `gh-metrics

  node cli/gh-metrics.js repo <owner>/<name> [--json] [--no-prs]
  node cli/gh-metrics.js owner <owner> [--limit 100] [--json]
  node cli/gh-metrics.js rate

options
  --api <url>   analytics server, default ${API_DEFAULT}
  --json        raw JSON instead of tables
`;
}

async function main() {
  const argv = process.argv.slice(2);
  if (!argv.length || argv.includes("--help") || argv.includes("-h")) {
    console.log(usage());
    return 0;
  }

  const flag = (name, fallback = null) => {
    const idx = argv.indexOf(`--${name}`);
    return idx !== -1 && argv[idx + 1] ? argv[idx + 1] : fallback;
  };
  const has = (name) => argv.includes(`--${name}`);

  const command = argv[0];
  const target = argv[1] && !argv[1].startsWith("--") ? argv[1] : null;
  const api = flag("api", API_DEFAULT).replace(/\/$/, "");

  try {
    if (command === "rate") {
      const data = await call("/api/rate-limit", api);
      console.log(JSON.stringify(data, null, 2));
      return 0;
    }

    if (command === "repo") {
      if (!target || !target.includes("/")) {
        console.error("expected owner/name, for example facebook/react");
        return 1;
      }
      const [owner, name] = target.split("/");
      const query = has("no-prs") ? "?include_prs=false" : "";
      const data = await call(`/api/repo/${owner}/${name}${query}`, api);
      console.log(has("json") ? JSON.stringify(data, null, 2) : renderRepo(data));
      return 0;
    }

    if (command === "owner") {
      if (!target) {
        console.error("expected an owner, for example vercel");
        return 1;
      }
      const data = await call(`/api/owner/${target}?limit=${flag("limit", "100")}`, api);
      console.log(has("json") ? JSON.stringify(data, null, 2) : renderOwner(data));
      return 0;
    }

    console.error(`unknown command: ${command}\n`);
    console.log(usage());
    return 1;
  } catch (err) {
    console.error(paint(err.message, C.red));
    return 1;
  }
}

main().then((code) => process.exit(code));
