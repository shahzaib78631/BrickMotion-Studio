#!/usr/bin/env tsx
/**
 * Phase 0 connector-gap dashboard.
 *
 * Consumes the frozen inventory and the app-effective shadow-gap analysis, then
 * produces a reviewable audit: status totals, reusable-file clusters, a per-part
 * review queue, stale supplementary keys, and integrity checks.
 *
 * This is an audit, not a coverage claim. It never writes runtime connector data.
 */
import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { wheelSeats } from '../src/data/wheelSeats.generated';
import { connectorLibrary, rimSeats } from '../src/data/connectorLibrary';
import { STUDIO_CONNECTORS } from '../src/data/studioConnectors.generated';
import { bricknetConnectors } from '../src/data/bricknetConnectors.generated';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const GAP_DIR = join(ROOT, 'docs', 'diagnostics', 'shadow-gaps');
const OUT_DIR = join(ROOT, 'docs', 'diagnostics', 'connector-coverage');
const COVERAGE_PATH = join(ROOT, '.cache', 'measurements', 'coverage.json');
const PARTS_CSV = join(GAP_DIR, 'parts.csv');
const SUMMARY_JSON = join(GAP_DIR, 'summary.json');

type Row = Record<string, string>;
type ReviewStatus = 'covered' | 'redirect/alias' | 'flexible' | 'no connectors expected' | 'inheritance gap' | 'geometry-only gap' | 'unknown' | 'target missing';
type ClusterKind = 'primitive' | 'annotation' | 'geometry' | 'flexible-candidate' | 'unknown' | 'target-missing';

interface Coverage { inventoryHash: string; parts: { id: string }[] }
interface GapSummary {
  totals: { parts: number; statusWithSupplementary: Record<string, number> };
  inputs: Record<string, unknown>;
}
interface Check { name: string; ok: boolean; detail: string }
interface PrimitiveSource { family: string; file: string; count: number }
interface TopPart { id: string; title: string; instances: number }
interface Cluster {
  key: string; kind: ClusterKind; family: string; file: string; missing: string; action: string;
  parts: Set<string>; instances: number; modelPairs: number; shortcuts: number; aliases: number;
  statuses: Set<string>; top: TopPart[];
}
interface QueueRow { row: Row; status: ReviewStatus; candidate: boolean; cluster: Cluster; priority: number }
interface SuppRecord {
  source: string; key: string; target: string; targetStatus: string;
  targetHasSameSource: boolean; issue: string; severity: 'ok' | 'low' | 'high';
}

function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"') {
        if (text[i + 1] === '"') { field += '"'; i++; } else quoted = false;
      } else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') { row.push(field); field = ''; }
    else if (c === '\n') { row.push(field); rows.push(row); row = []; field = ''; }
    else if (c !== '\r') field += c;
  }
  if (field.length || row.length) { row.push(field); rows.push(row); }
  return rows;
}

function csv(rows: (string | number)[][]): string {
  return rows.map((r) => r.map((v) => {
    const s = String(v ?? '');
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  }).join(',')).join('\n') + '\n';
}

const pct = (n: number, d: number): string => (d ? `${(100 * n / d).toFixed(1)}%` : '0.0%');
const num = (n: number): string => n.toLocaleString('en-US');
const slug = (s: string): string => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'uncategorized';
const sha256 = (s: string): string => createHash('sha256').update(s).digest('hex');

function mdTable(head: string[], rows: (string | number)[][]): string {
  const all = [head, ...rows.map((r) => r.map((v) => String(v)))];
  const widths = head.map((_, i) => Math.max(...all.map((r) => (r[i] ?? '').length)));
  const line = (r: string[]) => `| ${r.map((v, i) => (v ?? '').padEnd(widths[i])).join(' | ')} |`;
  return [line(head), `| ${widths.map((w) => '-'.repeat(w)).join(' | ')} |`, ...rows.map((r) => line(r.map(String)))].join('\n');
}

const coverage = JSON.parse(readFileSync(COVERAGE_PATH, 'utf8')) as Coverage;
const summary = JSON.parse(readFileSync(SUMMARY_JSON, 'utf8')) as GapSummary;
const partsText = readFileSync(PARTS_CSV, 'utf8');
const partsTable = parseCsv(partsText);
const header = partsTable[0];
const rows: Row[] = partsTable.slice(1)
  .filter((r) => r.some((v) => v.length > 0))
  .map((r) => Object.fromEntries(header.map((h, i) => [h, r[i] ?? ''])));
const rowById = new Map(rows.map((r) => [r.id.toLowerCase(), r]));
const coverageIds = new Set(coverage.parts.map((p) => p.id.toLowerCase()));
const csvIds = new Set(rows.map((r) => r.id.toLowerCase()));
const checks: Check[] = [];
const check = (name: string, ok: boolean, detail: string): void => { checks.push({ name, ok, detail }); };

check('parts.csv row count matches frozen inventory', rows.length === coverage.parts.length, `${num(rows.length)} vs ${num(coverage.parts.length)}`);
check('parts.csv ids are unique', csvIds.size === rows.length, `${num(csvIds.size)} unique of ${num(rows.length)}`);
check('parts.csv has no id outside the frozen inventory', [...csvIds].every((id) => coverageIds.has(id)), `${[...csvIds].filter((id) => !coverageIds.has(id)).length} missing`);
check('frozen inventory is fully represented in parts.csv', [...coverageIds].every((id) => csvIds.has(id)), `${[...coverageIds].filter((id) => !csvIds.has(id)).length} absent`);
check('gap summary part count matches', summary.totals.parts === rows.length, `${num(summary.totals.parts)} vs ${num(rows.length)}`);
check('gap summary links the same inventory hash', String(summary.inputs.coverageInventoryHash ?? '') === coverage.inventoryHash, `${String(summary.inputs.coverageInventoryHash ?? '(none)')} vs ${coverage.inventoryHash}`);
check('gap summary links the same inventory part count', Number(summary.inputs.coverageParts ?? 0) === coverage.parts.length, `${num(Number(summary.inputs.coverageParts ?? 0))} vs ${num(coverage.parts.length)}`);

const rawStatusCounts = new Map<string, number>();
for (const r of rows) rawStatusCounts.set(r.status_with_supp, (rawStatusCounts.get(r.status_with_supp) ?? 0) + 1);
for (const [status, expected] of Object.entries(summary.totals.statusWithSupplementary)) {
  check(`status total: ${status}`, (rawStatusCounts.get(status) ?? 0) === expected, `${num(rawStatusCounts.get(status) ?? 0)} vs ${num(expected)}`);
}
const summaryStatusSum = Object.values(summary.totals.statusWithSupplementary).reduce((a, b) => a + b, 0);
check('status totals sum to the inventory', summaryStatusSum === rows.length, `${num(summaryStatusSum)} vs ${num(rows.length)}`);

const FLEXIBLE_RE = /\b(?:hose|string|cloth|rubber|fabric|flex(?:ible)?|net|sail|rope)\b/i;

function isPureShortcut(r: Row): boolean {
  return r.is_shortcut === 'yes' && r.is_moved !== 'yes' && r.is_alias !== 'yes' && r.is_physical_colour !== 'yes';
}

function reviewStatus(r: Row): ReviewStatus {
  // A genuinely missing redirect target is a data error, not an alias to skip.
  if (r.status_with_supp === 'target missing') return 'target missing';
  // Moved/alias/physical-colour rows inherit a target status; reviewing them
  // separately would double-count the target. Only a pure shortcut is a
  // distinct shipped part.
  if (r.is_moved === 'yes' || r.is_alias === 'yes' || r.is_physical_colour === 'yes') return 'redirect/alias';
  if (r.bucket_with_supp === 'redirect/alias' && r.is_shortcut !== 'yes') return 'redirect/alias';
  if (r.status_with_supp === 'geometry-only gap' && r.flexible_kind) return 'flexible';
  return r.status_with_supp as ReviewStatus;
}
function flexibleCandidate(r: Row): boolean {
  if (r.flexible_kind) return false;
  return FLEXIBLE_RE.test(`${r.title} ${r.category}`);
}
function partFamily(r: Row): string {
  const category = (r.category ?? '').trim();
  if (category && category.toLowerCase() !== 'moved') return category;
  // !CATEGORY is optional in LDraw. For a normal part with no category, use
  // the first title word for grouping; for a malformed header (no !LDRAW_ORG
  // or a leading "0 FILE"), keep it in the metadata-repair bucket.
  const org = (r.org_type ?? '').trim();
  const title = (r.title ?? '').replace(/^[~=_]\s*/, '').trim();
  if (!org || /^FILE\s+\S+\.dat$/i.test(title)) return 'metadata-missing';
  const m = /^([A-Za-z][A-Za-z0-9/+.-]*)/.exec(title);
  if (!m) return 'uncategorized';
  const word = m[1];
  return word === word.toUpperCase() ? word[0].toUpperCase() + word.slice(1).toLowerCase() : word;
}
function parsePrimitives(value: string): { family: string; count: number }[] {
  return value.split(';').map((x) => x.trim()).filter(Boolean).map((x) => {
    const i = x.lastIndexOf(':');
    return { family: x.slice(0, i), count: Number(x.slice(i + 1)) || 0 };
  });
}
function parseMissing(value: string): { label: string; effective: number; expected: number }[] {
  return value.split(';').map((x) => x.trim()).filter(Boolean).map((x) => {
    const m = /^(.*?)\s+(\d+)\/(\d+)$/.exec(x);
    return m ? { label: m[1], effective: Number(m[2]), expected: Number(m[3]) } : { label: x, effective: 0, expected: 0 };
  });
}
function parseUnannotated(value: string): PrimitiveSource[] {
  return value.split(';').map((x) => x.trim()).filter(Boolean).map((x) => {
    const i = x.indexOf(':');
    const j = x.lastIndexOf(':');
    return { family: x.slice(0, i), file: x.slice(i + 1, j), count: Number(x.slice(j + 1)) || 0 };
  }).sort((a, b) => b.count - a.count || a.file.localeCompare(b.file));
}

function clusterFor(r: Row, status: ReviewStatus, candidate: boolean): Pick<Cluster, 'key' | 'kind' | 'family' | 'file' | 'missing' | 'action'> {
  if (status === 'target missing') {
    return { key: 'target-missing', kind: 'target-missing', family: 'redirect target', file: r.redirect_target ?? '', missing: '', action: 'Restore the redirect target or fix the redirect before review.' };
  }
  if (candidate) {
    return { key: 'triage/flexible-candidate', kind: 'flexible-candidate', family: partFamily(r), file: '', missing: '', action: 'Confirm flexible classification from title/category; exclude from rigid-connector review only after sign-off.' };
  }
  const sources = parseUnannotated(r.unannotated_sources ?? '');
  if (sources.length) {
    const s = sources[0];
    return { key: `primitive/${s.family}/${s.file}`, kind: 'primitive', family: s.family, file: s.file, missing: '', action: `Add or repair SNAP annotations on ${s.file} (${s.family}); verify both genders, CLEAR/INCL and inheritance.` };
  }
  if (status === 'inheritance gap') {
    const missing = parseMissing(r.missing_feature_types ?? '').map((m) => m.label).join('+') || 'unspecified';
    const families = [...new Set(parsePrimitives(r.connection_primitives ?? '').map((p) => p.family))].sort().join('+') || 'none';
    return { key: `annotation/${slug(missing)}/${families}`, kind: 'annotation', family: families, file: '', missing, action: `Inspect ${missing} with families ${families}; likely a dropped/consolidated snap, not a missing primitive.` };
  }
  const family = partFamily(r);
  if (status === 'unknown') {
    const action = family === 'metadata-missing'
      ? 'Repair the LDraw header (!LDRAW_ORG, leading 0 FILE) before connector triage.'
      : `Triage this ${family} family: classify as decorative, flexible, or connector-bearing.`;
    return { key: `unknown/${slug(family)}`, kind: 'unknown', family, file: '', missing: '', action };
  }
  return { key: `geometry/${slug(family)}`, kind: 'geometry', family, file: '', missing: '', action: `No connector primitive evidence; hand-measure this ${family} family or classify it as non-connecting.` };
}

const clusters = new Map<string, Cluster>();
const clusterKeyById = new Map<string, string>();
const queue: QueueRow[] = [];
const reviewCounts = new Map<ReviewStatus, number>();

for (const r of rows) {
  const status = reviewStatus(r);
  reviewCounts.set(status, (reviewCounts.get(status) ?? 0) + 1);
  const isGap = status === 'inheritance gap' || status === 'geometry-only gap' || status === 'unknown' || status === 'target missing';
  if (!isGap) continue;
  const candidate = flexibleCandidate(r);
  const proto = clusterFor(r, status, candidate);
  let c = clusters.get(proto.key);
  if (!c) {
    c = { ...proto, parts: new Set(), instances: 0, modelPairs: 0, shortcuts: 0, aliases: 0, statuses: new Set(), top: [] };
    clusters.set(proto.key, c);
  }
  c.parts.add(r.id.toLowerCase());
  c.instances += Number(r.usage_instances) || 0;
  c.modelPairs += Number(r.usage_models) || 0;
  if (r.is_shortcut === 'yes') c.shortcuts += 1;
  c.statuses.add(status);
  c.top.push({ id: r.id, title: r.title, instances: Number(r.usage_instances) || 0 });
  clusterKeyById.set(r.id.toLowerCase(), proto.key);
  queue.push({ row: r, status, candidate, cluster: c, priority: 0 });
}

for (const r of rows) {
  if (r.bucket_with_supp !== 'redirect/alias') continue;
  if (isPureShortcut(r)) continue;
  const key = clusterKeyById.get((r.redirect_target ?? '').toLowerCase());
  if (key) clusters.get(key)!.aliases += 1;
}

for (const c of clusters.values()) {
  c.top.sort((a, b) => b.instances - a.instances || a.id.localeCompare(b.id));
  c.top = c.top.slice(0, 6);
}

const gapReviewTotal = (reviewCounts.get('inheritance gap') ?? 0) + (reviewCounts.get('geometry-only gap') ?? 0) + (reviewCounts.get('target missing') ?? 0);
const unknownReviewTotal = reviewCounts.get('unknown') ?? 0;
const reviewTotal = gapReviewTotal + unknownReviewTotal;
const rawRankableGaps = rows.filter((r) => r.rankable === 'yes' && (r.status_with_supp === 'inheritance gap' || r.status_with_supp === 'geometry-only gap')).length;
const flexibleGeometryOnly = rows.filter((r) => r.rankable === 'yes' && r.status_with_supp === 'geometry-only gap' && r.flexible_kind).length;
const flexibleInheritance = rows.filter((r) => r.rankable === 'yes' && r.status_with_supp === 'inheritance gap' && r.flexible_kind).length;
check('review gap count reconciles with rankable gaps', gapReviewTotal === rawRankableGaps - flexibleGeometryOnly + (reviewCounts.get('target missing') ?? 0), `${num(gapReviewTotal)} review vs ${num(rawRankableGaps)} rankable - ${num(flexibleGeometryOnly)} flexible geometry`);
const clusterPartTotal = [...clusters.values()].reduce((a, c) => a + c.parts.size, 0);
check('every reviewable gap lands in exactly one cluster', clusterPartTotal === reviewTotal, `${num(clusterPartTotal)} clustered vs ${num(reviewTotal)} reviewable`);

const suppSources: { name: string; ids: string[] }[] = [
  { name: 'wheelSeats', ids: wheelSeats.map((s) => s.part) },
  { name: 'connectorLibrary', ids: connectorLibrary.map((e) => e.part) },
  { name: 'rimSeats', ids: rimSeats.flatMap((r) => [r.tyre, r.rim]) },
  { name: 'studio', ids: Object.keys(STUDIO_CONNECTORS) },
  { name: 'bricknet', ids: Object.keys(bricknetConnectors) },
];
const suppSets = new Map(suppSources.map((s) => [s.name, new Set(s.ids.map((id) => id.toLowerCase()))]));
for (const s of suppSources) {
  const absent = [...new Set(s.ids.map((id) => id.toLowerCase()))].filter((id) => !coverageIds.has(id));
  check(`supplementary source ${s.name}: every key is a frozen part`, absent.length === 0, absent.length ? `${absent.length} absent: ${absent.slice(0, 5).join(', ')}` : 'ok');
}

function ultimateTarget(id: string): string | null {
  let cur = id.toLowerCase();
  const seen = new Set<string>();
  for (let i = 0; i < 12; i++) {
    if (seen.has(cur)) return cur;
    seen.add(cur);
    const r = rowById.get(cur);
    if (!r) return null;
    const next = (r.redirect_target ?? '').toLowerCase();
    if (!next) return cur;
    if (!rowById.has(next)) return null;
    cur = next;
  }
  return cur;
}

const suppRecords: SuppRecord[] = [];
for (const source of suppSources) {
  const ids = suppSets.get(source.name)!;
  for (const key of [...ids].sort()) {
    const r = rowById.get(key);
    if (!r) continue;
    // A pure shortcut is a distinct shipped part; its ref is a component, not
    // a redirect. Moved/alias/physical-colour shortcuts are still redirects.
    if (isPureShortcut(r)) continue;
    const direct = (r.redirect_target ?? '').toLowerCase();
    if (!direct) continue;
    const target = ultimateTarget(direct);
    if (!target) {
      // The target is a reusable subpart/primitive: the alias itself carries
      // the source data, so there is no canonical top-level part losing it.
      if (r.status_with_supp !== 'target missing') continue;
      suppRecords.push({
        source: source.name, key, target: direct, targetStatus: 'target missing',
        targetHasSameSource: false, issue: 'redirect target is absent from the inventory', severity: 'high',
      });
      continue;
    }
    const t = rowById.get(target);
    const targetHasSameSource = ids.has(target);
    const targetStatus = t?.status_with_supp ?? 'target missing';
    let issue: string;
    let severity: SuppRecord['severity'];
    if (!t) { issue = 'redirect target is absent from the inventory'; severity = 'high'; }
    else if (targetHasSameSource) { issue = 'both the redirect and the target are keyed'; severity = 'ok'; }
    else if (targetStatus === 'covered') { issue = 'redirect-only key; target is covered without this source'; severity = 'low'; }
    else { issue = `redirect-only key; target is ${targetStatus}`; severity = 'high'; }
    suppRecords.push({ source: source.name, key, target, targetStatus, targetHasSameSource, issue, severity });
  }
}
const suppCounts = { high: 0, low: 0, ok: 0 };
for (const r of suppRecords) suppCounts[r.severity] += 1;
const suppUniqueKeys = new Set(suppRecords.map((r) => r.key)).size;
const highGroups = new Map<string, SuppRecord[]>();
for (const r of suppRecords.filter((x) => x.severity === 'high')) {
  const list = highGroups.get(r.key) ?? [];
  list.push(r);
  highGroups.set(r.key, list);
}
const suppKeyTotal = suppSources.reduce((n, s) => n + new Set(s.ids.map((id) => id.toLowerCase())).size, 0);
check('stale supplementary audit covers all sources', suppRecords.length <= suppKeyTotal, `${num(suppRecords.length)} redirect-keyed of ${num(suppKeyTotal)} distinct source keys`);

function priorityFor(q: QueueRow): number {
  if (q.status === 'target missing') return 0;
  if (q.cluster.kind === 'primitive') return 1;
  if (q.status === 'inheritance gap') return 2;
  if (q.cluster.kind === 'flexible-candidate') return 3;
  if (q.status === 'geometry-only gap') return 3;
  return 4;
}
for (const q of queue) q.priority = priorityFor(q);
queue.sort((a, b) => a.priority - b.priority
  || (Number(b.row.usage_instances) || 0) - (Number(a.row.usage_instances) || 0)
  || a.row.id.localeCompare(b.row.id));

mkdirSync(OUT_DIR, { recursive: true });

const clusterOrder: ClusterKind[] = ['target-missing', 'primitive', 'annotation', 'geometry', 'flexible-candidate', 'unknown'];
const sortedClusters = [...clusters.values()].sort((a, b) => {
  const k = clusterOrder.indexOf(a.kind) - clusterOrder.indexOf(b.kind);
  return k || b.instances - a.instances || b.parts.size - a.parts.size || a.key.localeCompare(b.key);
});
const gapInstances = sortedClusters.reduce((n, c) => n + c.instances, 0);
const byKind = (kind: ClusterKind): Cluster[] => sortedClusters.filter((c) => c.kind === kind);
const topExamples = (c: Cluster): string => c.top.slice(0, 3).map((p) => `${p.id}(${p.instances})`).join(', ');
const kindStats = new Map<ClusterKind, { clusters: number; parts: number; instances: number }>();
for (const c of sortedClusters) {
  const v = kindStats.get(c.kind) ?? { clusters: 0, parts: 0, instances: 0 };
  v.clusters += 1; v.parts += c.parts.size; v.instances += c.instances;
  kindStats.set(c.kind, v);
}

suppRecords.sort((a, b) => {
  const s = { high: 0, low: 1, ok: 2 };
  return s[a.severity] - s[b.severity] || a.source.localeCompare(b.source) || a.key.localeCompare(b.key);
});

writeFileSync(join(OUT_DIR, 'clusters.csv'), csv([
  ['cluster_key', 'kind', 'family', 'file', 'missing', 'parts', 'shortcuts', 'redirect_aliases', 'usage_instances', 'usage_model_pairs', 'share_of_gap_instances', 'top_parts', 'statuses', 'action'],
  ...sortedClusters.map((c) => [
    c.key, c.kind, c.family, c.file, c.missing, c.parts.size, c.shortcuts, c.aliases, c.instances, c.modelPairs,
    gapInstances ? `${(100 * c.instances / gapInstances).toFixed(1)}%` : '0.0%',
    c.top.map((p) => `${p.id}(${p.instances})`).join(' '), [...c.statuses].join('; '), c.action,
  ]),
]));

writeFileSync(join(OUT_DIR, 'review-queue.csv'), csv([
  ['priority', 'part_id', 'title', 'category', 'org_type', 'is_shortcut', 'flexible_kind', 'flexible_candidate', 'status', 'bucket', 'expected_total', 'effective_with_supp', 'missing_feature_types', 'connection_primitives', 'unannotated_sources', 'snap_sources', 'usage_instances', 'usage_models', 'cluster_key', 'cluster_kind', 'cluster_family', 'cluster_file', 'action'],
  ...queue.map((q) => [
    q.priority, q.row.id, q.row.title, q.row.category, q.row.org_type, q.row.is_shortcut, q.row.flexible_kind,
    q.candidate ? 'yes' : 'no', q.status, q.row.bucket_with_supp, q.row.expected_total, q.row.effective_with_supp,
    q.row.missing_feature_types, q.row.connection_primitives, q.row.unannotated_sources, q.row.snap_sources,
    q.row.usage_instances, q.row.usage_models, q.cluster.key, q.cluster.kind, q.cluster.family, q.cluster.file, q.cluster.action,
  ]),
]));

writeFileSync(join(OUT_DIR, 'stale-supplementary.csv'), csv([
  ['source', 'key', 'redirect_target', 'target_status', 'target_has_same_source', 'issue', 'severity'],
  ...suppRecords.map((r) => [r.source, r.key, r.target, r.targetStatus, r.targetHasSameSource ? 'yes' : 'no', r.issue, r.severity]),
]));

const statusOrder: ReviewStatus[] = ['covered', 'redirect/alias', 'flexible', 'no connectors expected', 'inheritance gap', 'geometry-only gap', 'unknown', 'target missing'];
const statusRows = statusOrder.map((s) => ({ status: s, parts: reviewCounts.get(s) ?? 0 }));
const flexibleRows = rows.filter((r) => r.flexible_kind);
const flexibleByKind = new Map<string, number>();
for (const r of flexibleRows) flexibleByKind.set(r.flexible_kind, (flexibleByKind.get(r.flexible_kind) ?? 0) + 1);
const flexCandidates = queue.filter((q) => q.candidate);
const suppHigh = suppRecords.filter((r) => r.severity === 'high');
const suppLow = suppRecords.filter((r) => r.severity === 'low');
const suppOk = suppRecords.filter((r) => r.severity === 'ok');
const integrityOk = checks.every((c) => c.ok);

const dashboard = {
  scope: 'Phase 0 audit of app-effective connector coverage over the frozen shipped LDraw library. Not a validation or coverage claim.',
  generatedAt: new Date().toISOString(),
  inputs: {
    inventoryHash: coverage.inventoryHash,
    inventoryParts: coverage.parts.length,
    partsCsvSha256: sha256(partsText),
    gapSummaryParts: summary.totals.parts,
    shadowPackCommit: summary.inputs.shadowPackCommit,
    shadowFilesInPack: summary.inputs.shadowFilesInPack,
    vendorShadowCommit: summary.inputs.vendorShadowCommit,
    upstreamHead: summary.inputs.upstreamHead,
    upstreamStatus: summary.inputs.upstreamStatus,
  },
  rawStatus: summary.totals.statusWithSupplementary,
  reviewStatus: Object.fromEntries(statusRows.map((r) => [r.status, { parts: r.parts, share: pct(r.parts, rows.length) }])),
  metadata: {
    blankCategory: rows.filter((r) => !(r.category ?? '').trim()).length,
    blankOrgType: rows.filter((r) => !(r.org_type ?? '').trim()).length,
    fileHeader: rows.filter((r) => /^FILE\s+\S+\.dat$/i.test((r.title ?? '').trim())).length,
  },
  reviewStatusDetail: {
    shortcutFiles: rows.filter((r) => r.is_shortcut === 'yes').length,
    pureShortcuts: rows.filter(isPureShortcut).length,
    movedOrAlias: reviewCounts.get('redirect/alias') ?? 0,
  },
  reviewable: {
    parts: reviewTotal,
    gaps: gapReviewTotal,
    rawRankableGaps,
    flexibleGeometryOnly,
    flexibleInheritance,
    unknown: unknownReviewTotal,
    clusters: sortedClusters.length,
    gapInstances,
    byKind: Object.fromEntries([...kindStats.entries()].map(([k, v]) => [k, v])),
    top: sortedClusters.slice(0, 40).map((c) => ({
      key: c.key, kind: c.kind, parts: c.parts.size, aliases: c.aliases, instances: c.instances,
      modelPairs: c.modelPairs, top: c.top.map((p) => p.id), action: c.action,
    })),
  },
  staleSupplementary: {
    records: suppRecords.length,
    uniqueKeys: suppUniqueKeys,
    high: suppHigh.length,
    highUniqueKeys: highGroups.size,
    low: suppLow.length,
    ok: suppOk.length,
    highRows: suppHigh.map((r) => ({ source: r.source, key: r.key, target: r.target, targetStatus: r.targetStatus, issue: r.issue })),
    highGroups: [...highGroups.entries()].map(([key, rs]) => ({
      key, target: rs[0].target, targetStatus: rs[0].targetStatus,
      sources: rs.map((r) => r.source).sort(), issue: rs[0].issue,
    })),
  },
  flexible: { classified: flexibleRows.length, byKind: Object.fromEntries(flexibleByKind), candidates: flexCandidates.length },
  integrity: { ok: integrityOk, checks },
};
writeFileSync(join(OUT_DIR, 'summary.json'), JSON.stringify(dashboard, null, 2) + '\n');

const lines: string[] = [];
lines.push('# Connector coverage gap dashboard');
lines.push('');
lines.push('**Phase 0 audit.** This establishes the review workload over the frozen shipped library. It is **not** a coverage claim, a validation result, or a runtime data change.');
lines.push('');
lines.push('## Inputs');
lines.push('');
lines.push(mdTable(['input', 'value'], [
  ['Inventory hash', coverage.inventoryHash],
  ['Inventory parts', num(coverage.parts.length)],
  ['parts.csv SHA-256', sha256(partsText)],
  ['LDCad shadow pack', `${String(summary.inputs.shadowFilesInPack ?? '?')} files, commit ${String(summary.inputs.shadowPackCommit ?? '?')}`],
  ['Vendor shadow checkout', `${String(summary.inputs.vendorShadowCommit ?? '?')} (${String(summary.inputs.upstreamStatus ?? '?')})`],
  ['Generated', new Date().toISOString()],
]));
lines.push('');
lines.push('## Library metadata');
lines.push('');
lines.push(mdTable(['issue', 'parts', 'share'], [
  ['blank !LDRAW_ORG', num(rows.filter((r) => !(r.org_type ?? '').trim()).length), pct(rows.filter((r) => !(r.org_type ?? '').trim()).length, rows.length)],
  ['0 FILE header, no org metadata', num(rows.filter((r) => /^FILE\s+\S+\.dat$/i.test((r.title ?? '').trim())).length), pct(rows.filter((r) => /^FILE\s+\S+\.dat$/i.test((r.title ?? '').trim())).length, rows.length)],
  ['blank !CATEGORY (optional; title fallback)', num(rows.filter((r) => !(r.category ?? '').trim()).length), pct(rows.filter((r) => !(r.category ?? '').trim()).length, rows.length)],
]));
lines.push('');
lines.push('`!CATEGORY` is optional, so blank values are not a defect; they are grouped by the first title word instead. The real header issues are missing `!LDRAW_ORG` and a leading `0 FILE` line without org metadata; these are concentrated in the `unknown` triage bucket.');
lines.push('');
lines.push('## Review status');
lines.push('');
lines.push(mdTable(['status', 'parts', 'share'], statusRows.map((r) => [r.status, num(r.parts), pct(r.parts, rows.length)])));
lines.push('');
lines.push(`Flexible parts are separated from \`geometry-only gap\` (${num(reviewCounts.get('flexible') ?? 0)} parts) because they have no rigid connectors by design. The raw app status still counts them as geometry-only.`);
lines.push('');
const pureShortcutCount = rows.filter(isPureShortcut).length;
const movedAliasCount = reviewCounts.get('redirect/alias') ?? 0;
lines.push(`Moved/alias/physical-colour parts (${num(movedAliasCount)}) are excluded from review as aliases; ${num(pureShortcutCount)} pure shortcuts are distinct shipped parts and keep their component-derived status.`);
lines.push('');
const raw = summary.totals.statusWithSupplementary;
lines.push(`Raw analyzer status (redirects resolved to target): covered ${num(raw.covered ?? 0)}; inheritance ${num(raw['inheritance gap'] ?? 0)}; geometry-only ${num(raw['geometry-only gap'] ?? 0)}; no connectors ${num(raw['no connectors expected'] ?? 0)}; unknown ${num(raw.unknown ?? 0)}; target missing ${num(raw['target missing'] ?? 0)}.`);
lines.push('');
lines.push('## Review workload');
lines.push('');
lines.push(mdTable(['kind', 'clusters', 'parts', 'usage instances'], [...kindStats.entries()]
  .sort((a, b) => clusterOrder.indexOf(a[0]) - clusterOrder.indexOf(b[0]))
  .map(([k, v]) => [k, num(v.clusters), num(v.parts), num(v.instances)])));
lines.push('');
lines.push(`Connector gaps: **${num(gapReviewTotal)} parts** (inheritance, geometry-only, missing target). Unknown triage: **${num(unknownReviewTotal)} parts**.`);
lines.push('');
lines.push(`The raw analyzer reports **${num(rawRankableGaps)} rankable gaps**. The queue removes ${num(flexibleGeometryOnly)} flexible geometry-only parts; the ${num(flexibleInheritance)} flexible inheritance gaps stay in review. Moved/alias rows are not rankable.`);
lines.push('');
lines.push(`Total review queue: **${num(reviewTotal)} parts** in **${num(sortedClusters.length)} clusters**, ${num(gapInstances)} local-corpus instances.`);
lines.push('');
lines.push('## Top reusable-file clusters');
lines.push('');
lines.push(mdTable(['cluster', 'kind', 'parts', 'aliases', 'instances', 'top examples'], sortedClusters
  .filter((c) => c.kind !== 'target-missing')
  .slice(0, 30)
  .map((c) => [c.key, c.kind, num(c.parts.size), num(c.aliases), num(c.instances), topExamples(c)])));
lines.push('');
lines.push('## Review batches');
lines.push('');
const batch = (title: string, kind: ClusterKind, limit = 12): void => {
  const rowsForKind = byKind(kind);
  if (!rowsForKind.length) return;
  lines.push(`### ${title}`);
  lines.push('');
  lines.push(mdTable(['cluster', 'parts', 'instances', 'top examples', 'action'], rowsForKind.slice(0, limit)
    .map((c) => [c.key, num(c.parts.size), num(c.instances), topExamples(c), c.action])));
  lines.push('');
};
batch('Batch 1 - primitive annotation (highest confidence)', 'primitive');
batch('Batch 2 - inheritance / dropped-snap review', 'annotation');
batch('Batch 3 - geometry-only and flexible triage', 'geometry');
batch('Batch 4 - flexible-candidate triage', 'flexible-candidate');
batch('Batch 5 - unknown classification', 'unknown');
if (byKind('target-missing').length) batch('Batch 0 - missing redirect targets', 'target-missing');
lines.push('## Stale supplementary keys');
lines.push('');
lines.push(`Redirect-keyed supplementary records: **${num(suppRecords.length)}** across **${num(suppUniqueKeys)}** distinct keys (high ${num(suppHigh.length)} records / ${num(highGroups.size)} keys, low ${num(suppLow.length)}, both-keyed ${num(suppOk.length)}). A high row means the canonical target loses that source\'s connector data.`);
lines.push('');
if (highGroups.size) {
  lines.push(mdTable(['redirect key', 'target', 'target status', 'sources', 'issue'], [...highGroups.entries()].map(([key, rs]) => [key, rs[0].target, rs[0].targetStatus, rs.map((r) => r.source).sort().join(', '), rs[0].issue])));
  lines.push('');
}
lines.push('## Flexible parts');
lines.push('');
lines.push(mdTable(['kind', 'parts'], [...flexibleByKind.entries()].sort((a, b) => b[1] - a[1]).map(([k, n]) => [k, num(n)])));
if (flexCandidates.length) {
  lines.push('');
  lines.push(`Flexible candidates outside the generated table: **${num(flexCandidates.length)}** parts. They are in the review queue under \`triage/flexible-candidate\`; confirm before excluding them.`);
}
lines.push('');
lines.push('## Integrity checks');
lines.push('');
const failed = checks.filter((c) => !c.ok);
lines.push(`**${failed.length === 0 ? 'PASS' : 'FAIL'}** - ${num(checks.length - failed.length)}/${num(checks.length)} checks passed.`);
if (failed.length) {
  lines.push('');
  lines.push(mdTable(['check', 'detail'], failed.map((c) => [c.name, c.detail])));
}
lines.push('');
lines.push('## Limits');
lines.push('');
lines.push('- Local usage corpus only: the instance ranking is a prioritisation aid, not full-model coverage.');
lines.push('- Cluster membership is one row per part: a part with several unannotated primitives is placed under its highest-count source; the full list stays in `review-queue.csv`.');
lines.push('- Redirects/aliases are not separate review rows; they are counted as `aliases` on the canonical target cluster.');
lines.push('- No connector data has been authored, validated, or shipped by this dashboard.');
lines.push('');

writeFileSync(join(OUT_DIR, 'dashboard.md'), lines.join('\n'));
console.log(`reviewable parts: ${reviewTotal} in ${sortedClusters.length} clusters`);
console.log(`status: ${statusRows.map((r) => `${r.status}=${r.parts}`).join(', ')}`);
console.log(`integrity: ${integrityOk ? 'PASS' : 'FAIL'} (${checks.filter((c) => !c.ok).length} failures)`);
console.log(`stale supplementary: high=${suppCounts.high} low=${suppCounts.low} ok=${suppCounts.ok}`);
console.log(`wrote ${OUT_DIR}`);

