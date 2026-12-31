import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { SITE_BASE } from './docs-manifest.mjs';

const escape = (s) => String(s).replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;');

function text(x, y, label, style = '', anchor = 'start') {
  return `<text x="${x}" y="${y}" class="${style}" text-anchor="${anchor}">${escape(label)}</text>`;
}

function image(title, width, height, content) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img">
<title>${escape(title)}</title>
<style>
  svg { background:#fff; --ink:#192f2c; --soft:#47645e; --rule:#e4eeea; --a:#047857; --b:#2563b6; --c:#96530b; --d:#8846ad }
  @media (prefers-color-scheme:dark) {
    svg { background:#14201d; --ink:#f2faf7; --soft:#b5cbc4; --rule:#30433f; --a:#57d8a6; --b:#82baff; --c:#ffc474; --d:#d8a6ff }
  }
  text { font:15px system-ui,sans-serif; fill:var(--ink); font-variant-numeric:tabular-nums }
  .label { font-weight:650 }
  .detail { fill:var(--soft); font-size:14px }
  .rule { fill:var(--rule) }
  .s0 { fill:var(--a) }
  .s1 { fill:var(--b) }
  .s2 { fill:var(--c) }
  .s3 { fill:var(--d) }
</style>
${content}
</svg>\n`;
  return { width, height, svg };
}

// Only simple pipe tables with plain numeric cells are valid chart sources.
function table(source, header) {
  const [first, divider, ...rows] = source.trimStart().split(/\n\s*\n/, 1)[0].split('\n');
  if (first !== header || !divider || !rows.length ||
      divider.split('|').length !== header.split('|').length ||
      !/^\|(?: :?-{3,}:? \|)+$/.test(divider)) {
    throw new Error(`Expected a benchmark table starting with ${header}`);
  }
  return rows.map((row) => {
    const cells = row.split('|');
    if (cells.length !== first.split('|').length || cells[0] !== '' || cells.at(-1) !== '') {
      throw new Error(`Malformed chart row: ${row}`);
    }
    return cells.slice(1, -1).map((cell) => cell.trim());
  });
}

function number(value) {
  if (!/^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$/.test(value)) {
    throw new Error(`Invalid chart value: ${value}`);
  }
  const n = Number(value.replaceAll(',', ''));
  if (!Number.isFinite(n)) throw new Error(`Out of range: ${value}`);
  return n;
}

// Each column has its own zero-based scale. Keep the table's precision and
// series order alongside the bars so short bars and colors are never the only key.
function bars(title, series, metrics, rows, { sharedScale = false } = {}) {
  const left = 180;
  const col = metrics.length === 1 ? 420 : Math.floor(544 / metrics.length);
  const step = 20 * series.length + 18;
  const width = left + metrics.length * col;
  const maxima = metrics.map((_, i) => Math.max(...rows.flatMap(({ values }) => {
    if (values[i].length !== series.length) throw new Error(`Unexpected series in ${title}`);
    return values[i].map(number);
  })));
  if (sharedScale) maxima.fill(Math.max(...maxima));
  let content = text(16, 28, title, 'label');
  series.forEach((name, i) => {
    const x = 16 + i * 172;
    content += `<rect x="${x}" y="46" width="16" height="10" rx="2" class="s${i}"/>`;
    content += text(x + 24, 56, name);
  });
  metrics.forEach((name, i) => {
    content += text(left + i * col, 90, name, 'label');
  });
  rows.forEach(({ label, detail, values }, r) => {
    const top = 102 + r * step;
    content += `<rect x="16" y="${top}" width="${width - 32}" height="1" class="rule"/>`;
    content += text(16, top + step / 2 + (detail ? -4 : 5), label, 'label');
    if (detail) content += text(16, top + step / 2 + 16, detail, 'detail');
    values.forEach((group, i) => group.forEach((value, j) => {
      const x = left + i * col;
      const y = top + 14 + j * 20;
      const track = col - (sharedScale ? 72 : 114);
      const length = maxima[i] ? number(value) / maxima[i] * track : 0;
      content += `<rect x="${x}" y="${y}" width="${length.toFixed(2)}" height="11" rx="2" class="s${j}"/>`;
      content += text(x + col - 16, y + 11, value, '', 'end');
    }));
  });
  return image(title, width, 108 + step * rows.length, content);
}

function comparison(title, source) {
  const series = ['Fang', 'Gin', 'Axum', 'Keratine'];
  const header = ['Payload', 'Mode', 'Clients',
    ...series.map((name) => `${name} req/s`), ...series.map((name) => `${name} P99 ms`)];
  const rows = table(source, `| ${header.join(' | ')} |`);
  return bars(title, series, ['Requests/s ↑', 'P99 latency (ms) ↓'],
    rows.map(([payload, mode, clients, ...values]) => ({
      label: `${payload} · ${clients}`, detail: mode,
      values: [values.slice(0, series.length), values.slice(series.length)],
    })));
}

function flow(title, steps) {
  let content = text(18, 30, title, 'label');
  steps.forEach(([label, detail], i) => {
    const y = 70 + 68 * i;
    if (i < steps.length - 1) {
      content += `<path class="s0" d="M29 ${y + 17}h2v23h5l-6 8-6-8h5z"/>`;
    }
    content += `<circle cx="30" cy="${y}" r="16" class="rule"/>`;
    content += text(30, y + 5, i + 1, 'label s0', 'middle');
    content += text(60, y - 2, label, 'label') + text(60, y + 19, detail, 'detail');
  });
  return image(title, 484, 44 + 68 * steps.length, content);
}

// Application metrics have different units, so each pair has its own zero-based
// scale. The table remains the authoritative source of every displayed value.
function showcaseMetrics(title, series, header, metrics, source) {
  const rows = table(source, header);
  if (rows.length !== metrics.length ||
      rows.some(([label, unit], i) => label !== metrics[i][0] || unit !== metrics[i][1])) {
    throw new Error(`Unexpected metric rows in ${title}`);
  }
  const width = 640, left = 220, track = 270, step = 60;
  let content = text(16, 28, title, 'label');
  series.forEach((name, i) => {
    const x = 16 + i * 210;
    content += `<rect x="${x}" y="46" width="16" height="10" rx="2" class="s${i}"/>`;
    content += text(x + 24, 56, name);
  });
  rows.forEach(([label, unit, ...values], i) => {
    const numbers = values.map(number);
    if (numbers.length !== series.length || numbers.some((n) => n <= 0)) {
      throw new Error(`Unexpected metric values in ${title}: ${label}`);
    }
    const maximum = Math.max(...numbers);
    const top = 76 + i * step;
    content += `<rect x="16" y="${top}" width="${width - 32}" height="1" class="rule"/>`;
    content += text(16, top + 23, label, 'label');
    content += text(16, top + 42, `${unit} ${metrics[i][2]}`, 'detail');
    values.forEach((value, j) => {
      const y = top + 12 + j * 20;
      const length = numbers[j] / maximum * track;
      content += `<rect x="${left}" y="${y}" width="${length.toFixed(2)}" height="11" rx="2" class="s${j}"/>`;
      content += text(width - 18, y + 11, value, '', 'end');
    });
  });
  return image(title, width, 82 + step * rows.length, content);
}

function atuinWorkloads(title, header, metrics, source) {
  const rows = table(source, header);
  const workloads = ['Upload', 'Download', 'Mixed'];
  if (rows.length !== workloads.length || rows.some(([label], i) => label !== workloads[i])) {
    throw new Error(`Unexpected workload rows in ${title}`);
  }
  return bars(title, ['Fang-Atuin', 'Atuin'], metrics,
    rows.map(([label, a, b, c, d]) => {
      const values = [[a, b], [c, d]];
      if (values.flat().some((value) => number(value) <= 0)) {
        throw new Error(`Unexpected metric values in ${title}: ${label}`);
      }
      return { label, values };
    }));
}

export const figures = new Map([
  ['rattleforge-showcase', {
    page: 'built-with-fang',
    alt: 'RattleForge and Forgejo mixed 32-client throughput, P99 latency, CPU time and peak resident memory, plus separately measured idle memory and executable size. Each row has an independent zero-based scale.',
    render(source) {
      return showcaseMetrics('Mixed · 32 clients + footprint', ['RattleForge alpha.11', 'Forgejo 17.0.5'],
        '| Metric | Unit | RattleForge | Forgejo |', [
          ['Operations/s', 'ops/s', '↑'],
          ['P99 latency', 'ms', '↓'],
          ['CPU time per operation', 'µs/op', '↓'],
          ['Idle process-tree RSS', 'MiB', '↓'],
          ['Peak process-tree RSS', 'MiB', '↓'],
          ['Executable size', 'MiB', '↓'],
        ], source);
    },
  }],
  ['atuin-showcase-traffic', {
    page: 'built-with-fang',
    alt: 'Fang-Atuin and original Atuin throughput and P99 latency for upload, download and mixed record synchronization. Upload tail latency is similar in this test.',
    render(source) {
      return atuinWorkloads('Record sync · four clients', '| Workload | Fang-Atuin ops/s | Atuin ops/s | Fang-Atuin P99 ms | Atuin P99 ms |',
        ['Operations/s ↑', 'P99 latency (ms) ↓'], source);
    },
  }],
  ['atuin-showcase-resource', {
    page: 'built-with-fang',
    alt: 'Server CPU time per operation and peak resident memory for the same three record synchronization workloads.',
    render(source) {
      return atuinWorkloads('Record sync · server resources', '| Workload | Fang-Atuin CPU µs/op | Atuin CPU µs/op | Fang-Atuin peak RSS MiB | Atuin peak RSS MiB |',
        ['CPU (µs/op) ↓', 'Peak RSS (MiB) ↓'], source);
    },
  }],

  ['routine', {
    page: 'benchmarks',
    alt: 'Throughput and P99 latency of Fang, Gin, Axum and Keratine with one and sixteen clients. Each group uses the same payload and connection mode.',
    render: (source) => comparison('Routine workload · 1 and 16 clients', source),
  }],
  ['extended', {
    page: 'benchmarks',
    alt: 'Throughput and P99 latency of the four HTTP servers with 64, 256 and 1,024 clients. Higher throughput and lower P99 are preferable.',
    render: (source) => comparison('Extended workload · 64 to 1,024 clients', source),
  }],
  ['sync-traffic', {
    page: 'benchmarks',
    alt: 'Loopback traffic before and after the sync changes. Each group compares Fang before and after the change with Axum at the same concurrency. Higher throughput and lower P99 are preferable.',
    render(source) {
      const rows = table(source, '| Workload | Clients | Base req/s | PR req/s | Axum req/s | Base P99 ms | PR P99 ms | Axum P99 ms |');
      return bars('HTTP traffic · paired Debian runs', ['Fang base', 'Fang PR', 'Axum'],
        ['Requests / second', 'P99 (ms)'], rows.map(([label, clients, base, head, axum, p99, next, axumP99]) => ({
          label, detail: `${clients} clients`, values: [[base, head, axum], [p99, next, axumP99]],
        })));
    },
  }],
  ['memory', {
    page: 'benchmarks',
    alt: 'Resident and proportional memory after the requests, grouped by server. Each group shows increasing client counts.',
    render(source) {
      const rows = table(source, '| Server | RSS, MiB | PSS, MiB | P99 shared, ms | P99 split, ms |');
      return bars('Keep-alive · split CPUs at 80% rate', ['64 clients', '256 clients', '1,024 clients'],
        ['RSS (MiB)', 'PSS (MiB)'], rows.map(([label, rss, pss]) => ({
          label, values: [rss.split(' / '), pss.split(' / ')],
        })));
    },
  }],
  ['rate', {
    page: 'benchmarks',
    alt: 'Median P99 of the four servers on shared CPUs at 80% rate. Compare the same run and client count within each column.',
    render(source) {
      const rows = table(source, '| Placement | Clients | Requests per second | Fang | Axum | Gin | Keratine |');
      const shared = rows.filter(([placement]) => placement === 'Shared');
      if (shared.length !== 3) throw new Error('Expected three shared-CPU client counts');
      const servers = ['Fang', 'Axum', 'Gin', 'Keratine'];
      return bars('P99 latency (ms) · shared CPUs at 80% rate', ['Run 1 · Xeon', 'Run 2 · Xeon', 'Run 3 · EPYC'],
        shared.map(([, clients]) => `${clients} clients`), servers.map((label, i) => ({
          label, values: shared.map((row) => row[i + 3].split(' / ')),
        })), { sharedScale: true });
    },
  }],
  ['client', {
    page: 'benchmarks',
    alt: 'Fang P99 with two load generators at the same rate. The revised client staggers reconnects.',
    render(source) {
      const rows = table(source, '| Placement | Clients | Earlier client, ms | This client, ms | Change |');
      return bars('Fang · 80% rate before the timer change', ['Earlier client', 'Revised client'],
        ['P99 latency (ms) ↓'], rows.map(([placement, clients, a, b]) => ({
          label: `${placement} CPUs`, detail: `${clients} clients`, values: [[a, b]],
        })));
    },
  }],
  ['workers', {
    page: 'benchmarks',
    alt: 'Fang throughput and peak resident memory by worker count. The table also gives P99 latency.',
    render(source) {
      const rows = table(source, '| Workers | Req/s | P99 ms | Peak RSS MiB |');
      return bars('Waiting handlers · 1,024 clients · 20 ms delay', ['Fang'],
        ['Requests/s ↑', 'Peak RSS (MiB)'], rows.map(([workers, rate, , rss]) => ({
          label: `${workers} workers`, values: [[rate], [rss]],
        })));
    },
  }],
  ['middleware', {
    page: 'route-groups',
    alt: 'A matched route reaches the handler only when all four pre-handlers continue. An early response skips the remaining steps.',
    render() {
      const steps = ['Global', 'Outer group', 'Nested group', 'Route', 'Handler'];
      let content = text(18, 30, 'Matched route · legacy pre-handlers', 'label');
      content += text(18, 60, 'Continue ↓', 'detail') + text(255, 60, 'Early response →', 'detail');
      steps.forEach((step, i) => {
        const y = 93 + i * 58;
        content += `<rect x="18" y="${y - 19}" width="158" height="38" rx="6" class="rule"/>`;
        content += text(97, y + 5, step, 'label', 'middle');
        if (i < steps.length - 1) {
          content += `<path class="s0" d="M96 ${y + 20}h2v10h5l-6 7-6-7h5z"/>`;
          content += `<path class="s1" d="M182 ${y - 1}h56v-4l8 5-8 5v-4h-56z"/>`;
          content += text(255, y + 5, 'Return here');
        } else {
          content += text(195, y + 5, 'Build the response', 'detail');
        }
      });
      return image('Legacy middleware order', 408, 364, content);
    },
  }],
  ['health', {
    page: 'getting-started',
    alt: 'A loopback request passes through the compiled router to the health handler and returns a text response.',
    render: () => flow('GET /healthz · serial server', [
      ['Client', 'Connect to 127.0.0.1:8080 and send GET /healthz.'],
      ['Router', 'Match the request method and path.'],
      ['Handler', 'Build a text response with a trailing newline.'],
      ['Client', 'Read the response body and check for “ready”.'],
    ]),
  }],
  ['sample', {
    page: 'benchmarks',
    alt: 'One ordinary HTTP sample starts a fresh server, warms it up, measures the batch and checks shutdown.',
    render: () => flow('One sample · routine and extended HTTP workloads', [
      ['Start a fresh process', 'Wait for its port and check the readiness response.'],
      ['Warm up', 'Send at least 1,024 requests and four per client.'],
      ['Measure 4,096 requests', 'Divide the batch equally among sequential clients.'],
      ['Validate and stop', 'Check responses, counts and clean server exit.'],
    ]),
  }],
]);

/** Base-prefixed site URL of a generated figure. */
export function figureUrl(name) {
  return `${SITE_BASE}/figures/${name}.svg`;
}

/** Names of the figures that a page must show. */
export function figuresOf(page) {
  return [...figures].filter(([, figure]) => figure.page === page).map(([name]) => name);
}

/** Check the generated diagrams of the given pages. `readDiagram` returns '' for a missing file. */
export function diagramFailures(pages, readDiagram) {
  const isValid = (svg) =>
    svg.startsWith('<svg ') && svg.includes('<title>') && !/NaN|Infinity|undefined/.test(svg);
  return pages
    .flatMap(figuresOf)
    .filter((name) => !isValid(readDiagram(name)))
    .map((name) => `Missing or invalid diagram: ${figureUrl(name)}`);
}

export async function stageFigures(page, body, directory) {
  const seen = new Set();
  const source = body;
  for (const match of source.matchAll(/^<!-- figure: ([\w-]+) -->$/gm)) {
    const [marker, name] = match;
    const figure = figures.get(name);
    if (figure?.page !== page || seen.has(name)) throw new Error(`Unexpected ${marker} in ${page}`);
    seen.add(name);
    const { width, height, svg } = figure.render(source.slice(match.index + marker.length));
    await mkdir(directory, { recursive: true });
    await writeFile(path.join(directory, `${name}.svg`), svg);
    const url = figureUrl(name);
    const html = [
      `<figure class="fang-figure" style="--figure-min:${Math.round(width * 0.9)}px">`,
      '<div class="figure-scroll" tabindex="0" role="region" aria-label="Scrollable figure">',
      `<img src="${url}" width="${width}" height="${height}" loading="lazy" alt="${escape(figure.alt)}">`,
      '</div>',
      `<figcaption><a href="${url}">Open full-size image (SVG)</a></figcaption>`,
      '</figure>',
    ].join('');
    body = body.replace(marker, html);
  }
  for (const name of figuresOf(page)) {
    if (!seen.has(name)) throw new Error(`Missing figure: ${name} in ${page}`);
  }
  return body;
}
