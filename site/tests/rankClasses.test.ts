import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { leaderboardProps } from '../src/lib/islandProps';
import {
  assessDiff,
  headlineLeader,
  isClearRank,
  measuredVersions,
  metricValue,
  rankClasses,
  rankNote,
  rankText,
  rankValue,
  relativeDiff,
  scenarioWinners,
} from '../src/lib/model';
import type { Better, DomainData, Metric, Run, Value } from '../src/lib/types';
import { packRun, runSlice, unpackRun } from '../src/lib/view';

/** The cases tests/test_report.py runs against report.rank_classes, so the website and the Markdown agree. */
const shared = JSON.parse(readFileSync(new URL('../../tests/fixtures/rank-classes.json', import.meta.url), 'utf-8')) as {
  cases: Array<{
    name: string;
    better: Better;
    entries: Array<{ id: string; value: Value | null }>;
    expected: Record<string, { rank: number; lo: number; hi: number; tied: string[]; assessed: boolean }>;
  }>;
};

describe('rankClasses', () => {
  it.each(shared.cases.map((c) => [c.name, c] as const))('%s (the same as report.rank_classes)', (_, c) => {
    expect(Object.fromEntries(rankClasses(c.entries, c.better))).toEqual(c.expected);
  });

  it('reads a class as one rank or a range', () => {
    expect(rankText({ rank: 1, lo: 1, hi: 1, tied: [], assessed: true })).toBe('1');
    expect(rankText({ rank: 2, lo: 1, hi: 3, tied: ['a', 'c'], assessed: true })).toBe('1–3');
    expect(rankText(null)).toBeNull();
    expect(isClearRank({ rank: 1, lo: 1, hi: 2, tied: ['b'], assessed: true }, 1)).toBe(false);
    expect(isClearRank({ rank: 1, lo: 1, hi: 1, tied: [], assessed: true }, 1)).toBe(true);
  });

  it('says whom a value is not separated from, or that nothing was tested', () => {
    const up = (id: string) => id.toUpperCase();
    expect(rankNote({ rank: 2, lo: 1, hi: 3, tied: ['a', 'c'], assessed: true }, up)).toMatch(/^Not separated from A and C/);
    expect(rankNote({ rank: 1, lo: 1, hi: 1, tied: [], assessed: false }, up)).toMatch(/median only/);
    expect(rankNote({ rank: 1, lo: 1, hi: 1, tied: [], assessed: true }, up)).toMatch(/^Separated from every other/);
  });
});

const metric = (id: string, extra: Partial<Metric> = {}): Metric => ({
  id,
  label: id,
  unit: 'req/s',
  better: 'higher',
  group: 'throughput',
  decimals: 0,
  visibility: 'primary',
  ...extra,
});
const stat = (m: number, spread = 0.02) => ({ m, lo: m * (1 - spread), hi: m * (1 + spread), min: m * (1 - spread), max: m * (1 + spread), n: 5, cv: 0.01 });

function fixture(): DomainData {
  const run: Run = {
    id: 'r',
    created: '2026-11-18T00:00:00Z',
    machine: 'm',
    passes: 5,
    results: {
      a: { db: { rps: stat(1000) } },
      b: { db: { rps: stat(1010) } },
      c: { db: { rps: stat(2000) } },
    },
    // c leads the index clearly; a and b are within each other's per-pass interval.
    derived: { a: { index: 50 }, b: { index: 50.5 }, c: { index: 100 } },
    derived_per_pass: {
      a: { index: stat(50, 0.03) },
      b: { index: stat(50.5, 0.03) },
      c: { index: stat(100, 0.01) },
    },
    best: { index: { db: { value: 2000, by: ['c'] } } },
    flags: [],
    implementations: {},
  } as unknown as Run;
  return {
    schema: 'benchcore.dataset/v1',
    domain: {
      id: 'd',
      title: 'D',
      summary: '',
      headline: [
        { metric: 'index', label: 'Index' },
        { scenario: 'db', metric: 'rps', label: 'Single query' },
      ],
    },
    metrics: { rps: metric('rps'), index: metric('index', { unit: 'index', group: 'summary' }) },
    derived: [{ id: 'index', kind: 'geomean_relative', metric: 'rps', scenarios: ['db'] }],
    scenarios: [{ id: 'db', title: 'Single query', kind: 'http', order: 1 }],
    implementations: ['a', 'b', 'c'].map((id) => ({ id, name: id.toUpperCase(), language: 'Go', category: 'micro' })),
    machines: {},
    runs: [run],
    default_run: 'r',
  } as unknown as DomainData;
}

describe('rank classes on the website', () => {
  it('rank a derived index by its per-pass interval, which is never displayed as its own', () => {
    const d = fixture();
    const run = d.runs[0]!;
    expect(rankValue(run, null, 'index', 'a')).toEqual({ m: 50, derived: true, lo: 48.5, hi: 51.5, n: 5 });
    expect(rankValue(run, 'db', 'rps', 'a')).toEqual(run.results.a!.db!.rps); // a scenario value as it is
  });

  it('give the leaderboard classes instead of places, and no medal to a tie', () => {
    const d = fixture();
    const lb = leaderboardProps(d, d.runs[0]!, '/');
    const byId = Object.fromEntries(lb.rows.map((r) => [r.impl.id, r]));
    expect(rankText(byId.c!.ranks[0])).toBe('1');
    expect(rankText(byId.b!.ranks[0])).toBe('2–3');
    expect(byId.b!.ranks[0]!.tied).toEqual(['a']);
    expect(byId.b!.rankNotes[0]).toMatch(/^Not separated from A/);
    expect(rankText(byId.a!.ranks[1])).toBe('2–3'); // the scenario column has its own classes
  });

  it('name who a leader is not separated from', () => {
    const d = fixture();
    const run = d.runs[0]!;
    run.results.b!.db!.rps = stat(1990);
    run.derived_per_pass!.b!.index = stat(99.5, 0.01);
    expect(headlineLeader(d, run, { metric: 'index', label: 'Index' })).toMatchObject({ winners: ['c'], tied: ['b'] });
    expect(scenarioWinners(d, run, 'index')[0]).toMatchObject({ winners: ['c'], tied: ['b'] });
  });

  it('carry the per-pass intervals through the island payload', () => {
    const slice = runSlice(fixture().runs[0]!);
    expect(slice.derived_per_pass).toEqual({ a: { index: { lo: 48.5, hi: 51.5, n: 5 } }, b: expect.any(Object), c: expect.any(Object) });
    expect(unpackRun(packRun(slice))).toEqual(slice);
  });
});

describe('the compare view and the ranks agree', () => {
  it('calls a separated index pair better, not an observed difference', () => {
    const run = fixture().runs[0]!;
    const diff = relativeDiff(100, 50, 'higher')!;
    expect(assessDiff(diff, rankValue(run, null, 'index', 'c'), rankValue(run, null, 'index', 'a'))).toMatchObject({
      tone: 'better',
      observed: false,
    });
    const close = relativeDiff(50.5, 50, 'higher')!;
    expect(assessDiff(close, rankValue(run, null, 'index', 'b'), rankValue(run, null, 'index', 'a')).word).toBe('95 % intervals overlap');
    // The displayed value of an index still has no interval of its own.
    expect(metricValue(run, null, 'index', 'c')).toEqual({ m: 100, derived: true });
  });

  it('treats five identical passes as an interval, like the ranks', () => {
    const same = (m: number) => ({ m, lo: m, hi: m, min: m, max: m, n: 5, cv: 0 });
    expect(assessDiff(relativeDiff(12, 10, 'higher')!, same(12), same(10))).toMatchObject({ tone: 'better', observed: false });
  });

  it('never shows today\'s versions for a run that recorded none', () => {
    const d = fixture();
    (d.implementations[0] as { versions?: Record<string, string> }).versions = { language: '9.9.9' };
    expect(measuredVersions(d, 'a', d.runs[0])).toEqual({});
    expect(measuredVersions(d, 'a')).toEqual({ language: '9.9.9' });
  });
});
