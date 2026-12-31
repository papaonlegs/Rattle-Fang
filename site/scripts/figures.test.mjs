import assert from 'node:assert/strict';
import test from 'node:test';
import { figures } from './figures.mjs';

const { render } = figures.get('routine');
const data = `| Payload | Mode | Clients | Fang req/s | Gin req/s | Axum req/s | Keratine req/s | Fang P99 ms | Gin P99 ms | Axum P99 ms | Keratine P99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A & B | New TCP | 1 | 1,000.00 | 500 | 250 | 750 | 0.10 | 0.20 | 0.05 | 0.15 |`;

test('take all four servers from the adjacent table and scale each metric from zero', () => {
  for (const name of ['routine', 'extended']) {
    const { svg } = figures.get(name).render(`\n\n${data}\n\n${data.replace('500', '999')}`);
    assert.match(svg, /A &amp; B/);
    assert.match(svg, />1,000\.00</);
    assert.doesNotMatch(svg, />999</);
    const series = Array.from(svg.matchAll(/class="s\d"\/><text [^>]+>([^<]+)<\/text>/g), (m) => m[1]);
    assert.deepEqual(series.slice(0, 4), ['Fang', 'Gin', 'Axum', 'Keratine']);
    const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
    assert.deepEqual(widths.map((w) => w / widths[0]), [1, 0.5, 0.25, 0.75, 0.5, 1, 0.25, 0.75]);
  }
});

test('zero-only columns produce finite zero widths', () => {
  const { svg } = render(data.replace('0.10 | 0.20 | 0.05 | 0.15', '0 | 0 | 0 | 0'));
  assert.equal(svg.match(/width="0\.00"/g)?.length, 4);
});

test('reject altered units, reordered headers, missing series and malformed numeric cells', () => {
  assert.throws(() => render(data.replace('P99 ms', 'P99 s')), /Expected a benchmark table/);
  assert.throws(() => render(data.replace('Gin req/s | Axum req/s', 'Axum req/s | Gin req/s')), /Expected a benchmark table/);
  assert.throws(() => render(data.replace(' | 0.20', '')), /Malformed chart row/);
  for (const bad of ['5,00', 'NaN', '1e5', '-1', '']) {
    assert.throws(() => render(data.replace('500', bad)), /Invalid chart value/);
  }
});

test('sync comparison keeps throughput and tail latency in separate columns', () => {
  const { render } = figures.get('sync-traffic');
  const source = `| Workload | Clients | Base req/s | PR req/s | Axum req/s | Base P99 ms | PR P99 ms | Axum P99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Static JSON | 256 | 80,000 | 100,000 | 70,000 | 6.00 | 3.00 | 4.00 |`;
  const { svg } = render(source);
  assert.match(svg, />256 clients</);
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 6);
  assert.equal(widths[0], 0.8 * widths[1]);
  assert.equal(widths[3], 2 * widths[4]);
  const diagnostic = source.replace('Static JSON | 256', 'Diagnostic JSON KA | 1024')
    .replace('100,000', '900,000').replace('4.00', '800.00');
  const withDiagnostic = `${source}\n\n#### Diagnostic only\n\n${diagnostic}`;
  assert.equal(render(withDiagnostic).svg, svg);
  assert.throws(() => render(source.replace('Base P99 ms', 'Base P99 µs')), /Expected a benchmark table/);
});

const showcaseData = `| Metric | Unit | RattleForge | Forgejo |
| --- | --- | ---: | ---: |
| Operations/s | ops/s | 8 | 1 |
| P99 latency | ms | 1.00 | 8.00 |
| CPU time per operation | µs/op | 2 | 4 |
| Idle process-tree RSS | MiB | 1 | 8 |
| Peak process-tree RSS | MiB | 5 | 10 |
| Executable size | MiB | 9 | 8 |`;

test('showcase metrics preserve units, exact labels and separate zero-based row scales', () => {
  const { render } = figures.get('rattleforge-showcase');
  const { svg } = render(showcaseData);
  assert.match(svg, />Operations\/s</);
  assert.match(svg, />P99 latency</);
  assert.match(svg, />1\.00</);
  assert.match(svg, />8\.00</);
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 12);
  assert.equal(widths[0], widths[3]);
  assert.equal(widths[3], 8 * widths[2]);
  assert.ok(widths[10] > widths[11]); // preserve a larger compared value
  assert.equal(render(`${showcaseData}\n\n${showcaseData.replace(' | 9 | 8 |', ' | 100 | 8 |')}`).svg, svg);
  assert.throws(() => render(showcaseData.replace('P99 latency | ms', 'P99 latency | s')), /Unexpected metric rows/);
  assert.throws(() => render(showcaseData.replace(' | 9 | 8 |', ' | 0 | 8 |')), /Unexpected metric values/);
  assert.throws(() => render(showcaseData.replace(' | 9 | 8 |', ' | unavailable | 8 |')), /Invalid chart value/);
  assert.throws(() => render(showcaseData.replace(/\n\| Peak process-tree RSS[^\n]+/, '')), /Unexpected metric rows/);
});

test('record-sync showcase preserves all workloads and uses separate metric scales', () => {
  const { render } = figures.get('atuin-showcase-traffic');
  const source = `| Workload | Fang-Atuin ops/s | Atuin ops/s | Fang-Atuin P99 ms | Atuin P99 ms |
| --- | ---: | ---: | ---: | ---: |
| Upload | 100 | 100 | 8 | 8 |
| Download | 400 | 200 | 2 | 4 |
| Mixed | 200 | 100 | 4 | 8 |`;
  const { svg } = render(source);
  for (const name of ['Upload', 'Download', 'Mixed']) assert.ok(svg.includes(`>${name}<`));
  const widths = Array.from(svg.matchAll(/width="([\d.]+)" height="11"/g), (m) => Number(m[1]));
  assert.equal(widths.length, 12);
  assert.equal(widths[4], 2 * widths[5]);
  assert.equal(widths[7], 2 * widths[6]);
  assert.throws(() => render(source.replace('P99 ms', 'P99 s')), /Expected a benchmark table/);
  assert.throws(() => render(source.replace('Download', 'Upload')), /Unexpected workload rows/);
  const resource = figures.get('atuin-showcase-resource').render(`| Workload | Fang-Atuin CPU µs/op | Atuin CPU µs/op | Fang-Atuin peak RSS MiB | Atuin peak RSS MiB |
| --- | ---: | ---: | ---: | ---: |
| Upload | 10 | 20 | 2 | 4 |
| Download | 20 | 40 | 3 | 6 |
| Mixed | 12 | 24 | 4 | 8 |`);
  assert.match(resource.svg, /CPU \(µs\/op\)/);
  assert.match(resource.svg, /Peak RSS \(MiB\)/);
});
