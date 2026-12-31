// Single source of truth for staging canonical repository Markdown into the site.
// Imported by astro.config.mjs (navigation) and the staging and checking scripts, so
// routes, sidebar targets, and repository URLs cannot drift apart.

export const SITE_ORIGIN = 'https://hvckfy.github.io';
export const SITE_BASE = '/Rattle-Fang';
export const REPO_URL = 'https://github.com/hvckfy/Rattle-Fang';
export const RAW_REPO_URL = 'https://raw.githubusercontent.com/hvckfy/Rattle-Fang';
// Default branch of the Fang repository (origin/HEAD); source links must match it.
export const REPO_BRANCH = 'master';

// Canonical sources and their known route IDs. `docs/benchmarks.md` is staged
// only when the tracked file exists; the site never fabricates benchmark output.
export const DOCS = [
  { source: 'README.md', id: 'index', fallbackTitle: 'Fang', splash: true },
  { source: 'docs/README.md', id: 'docs/index', fallbackTitle: 'Fang documentation' },
  { source: 'docs/GETTING_STARTED.md', id: 'getting-started', fallbackTitle: 'Getting started' },
  { source: 'docs/ERROR_HANDLING.md', id: 'error-handling', fallbackTitle: 'Handle errors' },
  { source: 'docs/FORM_INPUT.md', id: 'form-input', fallbackTitle: 'Read form data' },
  { source: 'docs/ROUTE_GROUPS.md', id: 'route-groups', fallbackTitle: 'Group routes' },
  { source: 'docs/ASYNC_HANDLERS.md', id: 'async-handlers', fallbackTitle: 'Defer a response' },
  { source: 'docs/HTTPS_EVALUATION.md', id: 'https', fallbackTitle: 'HTTPS evaluation' },
  { source: 'docs/HTTP2_EVALUATION.md', id: 'http2', fallbackTitle: 'HTTP/2 and gRPC evaluation' },
  { source: 'docs/DESIGN.md', id: 'design', fallbackTitle: 'Design direction' },
  { source: 'docs/STATUS.md', id: 'status', fallbackTitle: 'Status' },
  { source: 'docs/GUARANTEES.md', id: 'guarantees', fallbackTitle: 'Guarantee and evidence matrix' },
  { source: 'PLAN.md', id: 'roadmap', fallbackTitle: 'Fang project plan' },
  { source: 'CONTRIBUTING.md', id: 'contributing', fallbackTitle: 'Contributing to Fang' },
  { source: 'docs/benchmarks.md', id: 'benchmarks', fallbackTitle: 'Benchmarks', optional: true },
  { source: 'docs/BUILT_WITH_FANG.md', id: 'built-with-fang', fallbackTitle: 'Built with Fang' },
];

// FANG-027 is a task list item in PLAN.md, not an ATX heading, so it has no
// GitHub-style heading anchor. Staging injects this stable anchor into the
// staged roadmap page so the Benchmarks nav entry can target the FANG-027
// section until docs/benchmarks.md is tracked. Canonical files are not edited.
export const ROADMAP_BENCHMARKS_ANCHOR = 'establish-reproducible-performance-and-robustness-baselines';
export const ROADMAP_BENCHMARKS_TASK = 'FANG-027';

// Route path without the site base. Starlight prefixes sidebar links with the
// configured base itself; staged Markdown links need the base baked in.
function routePath(id) {
  if (id === 'index') return '/';
  if (id.endsWith('/index')) return `/${id.slice(0, -'/index'.length)}/`;
  return `/${id}/`;
}

/** Base-prefixed site URL for a staged route ID (used in staged Markdown and the hero). */
export function routeFor(id) {
  return `${SITE_BASE}${routePath(id)}`;
}

/** Base-less sidebar link for a staged route ID, optionally targeting a section anchor. */
export function sidebarLinkFor(id, anchor) {
  const pathname = routePath(id);
  return anchor ? `${pathname}#${anchor}` : pathname;
}

// Navigation targets the canonical source sections. Labels for Installation and
// API reference match the canonical headings in GETTING_STARTED.md and DESIGN.md.
// check-dist.mjs compares the rendered sidebar with this list and checks its anchors.
export const SIDEBAR = [
  {
    label: 'Overview',
    items: [
      { label: 'Documentation', id: 'docs/index' },
      { label: 'Built with Fang', id: 'built-with-fang' },
      { label: 'Status', id: 'status' },
      { label: 'Guarantees and evidence', id: 'guarantees' },
      { label: 'Roadmap', id: 'roadmap' },
    ],
  },
  {
    label: 'Getting started',
    items: [
      { label: 'Serve a health endpoint', id: 'getting-started' },
      { label: 'Installation', id: 'getting-started', anchor: 'installation' },
      { label: 'One-shot health example', id: 'getting-started', anchor: 'one-shot-health-example' },
      { label: 'Run the consumer test', id: 'getting-started', anchor: 'run-the-consumer-test' },
      { label: 'Read and write metadata', id: 'getting-started', anchor: 'read-and-write-metadata' },
    ],
  },
  {
    label: 'Guides and evaluations',
    items: [
      { label: 'Handle errors', id: 'error-handling' },
      { label: 'Read form data', id: 'form-input' },
      { label: 'Group routes', id: 'route-groups' },
      { label: 'Defer a response', id: 'async-handlers' },
      { label: 'HTTPS evaluation', id: 'https' },
      { label: 'HTTP/2 and gRPC evaluation', id: 'http2' },
    ],
  },
  {
    label: 'Framework reference',
    items: [
      { label: 'Design direction', id: 'design' },
      { label: 'API reference (unstable)', id: 'design', anchor: 'api-reference-unstable' },
      { label: 'Application setup', id: 'design', anchor: 'application-setup' },
      { label: 'Routing and handlers', id: 'design', anchor: 'routing-and-handlers-implemented-api-not-stable' },
      { label: 'Compiled pattern routing', id: 'design', anchor: 'compiled-pattern-routing-implemented-hosted-verification-passed' },
      { label: 'Middleware and errors', id: 'design', anchor: 'middleware-and-error-handling-implemented-api-not-stable' },
      { label: 'Core HTTP exchange', id: 'design', anchor: 'core-http-exchange-implemented' },
      { label: 'Request bodies', id: 'design', anchor: 'chunked-request-bodies' },
      { label: 'Response metadata', id: 'design', anchor: 'response-metadata' },
      { label: 'Server configuration', id: 'design', anchor: 'serial-standalone-server-implemented-hosted-verification-passed' },
      { label: 'Persistent connections', id: 'design', anchor: 'persistent-connections' },
    ],
  },
  {
    label: 'Examples',
    items: [
      { label: 'Examples and guides', id: 'design', anchor: 'examples-and-guides-verified' },
      { label: 'Consumer example sources', href: `${REPO_URL}/tree/${REPO_BRANCH}/tests/consumer` },
    ],
  },
  { label: 'Contributing', id: 'contributing' },
];

/** Benchmarks nav entry: the canonical page when tracked, otherwise the FANG-027 roadmap section. */
function benchmarksEntry(benchmarksStaged) {
  return benchmarksStaged
    ? {
        label: 'Benchmarks',
        items: [
          { label: 'Read the results', id: 'benchmarks' },
          { label: 'Scale to 1,024 clients', id: 'benchmarks', anchor: 'extended-scaling-matrix' },
          { label: 'Compare Fang revisions', id: 'benchmarks', anchor: 'controlled-core-comparison' },
          { label: 'Compare at a fixed rate', id: 'benchmarks', anchor: 'fixed-rate-matrix' },
          { label: 'Worker capacity', id: 'benchmarks', anchor: 'explicit-worker-capacity-evidence' },
          { label: 'Workload', id: 'benchmarks', anchor: 'workload' },
          { label: 'Reproduce a run', id: 'benchmarks', anchor: 'reproduce-on-hosted-linux' },
        ],
      }
    : { label: 'Benchmarks (planned)', id: 'roadmap', anchor: ROADMAP_BENCHMARKS_ANCHOR };
}

function toStarlightSidebarItem(item) {
  if (item.items) return { label: item.label, items: item.items.map(toStarlightSidebarItem) };
  if (item.href) return { label: item.label, link: item.href };
  return { label: item.label, link: sidebarLinkFor(item.id, item.anchor) };
}

/** Starlight sidebar config. Links are base-less; Starlight adds the configured base. */
export function buildSidebar({ benchmarksStaged }) {
  const entries = [];
  for (const item of SIDEBAR) {
    if (item.id === 'contributing') entries.push(benchmarksEntry(benchmarksStaged));
    entries.push(item);
  }
  return entries.map(toStarlightSidebarItem);
}

/** The href of every sidebar link in order, as the site must render it. */
export function sidebarHrefs({ benchmarksStaged }) {
  const hrefs = ({ items, link }) =>
    items ? items.flatMap(hrefs) : [link.startsWith('/') ? `${SITE_BASE}${link}` : link];
  return buildSidebar({ benchmarksStaged }).flatMap(hrefs);
}
