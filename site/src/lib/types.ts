/**
 * Types for the website dataset written by `publish` (schema benchcore.dataset/v1).
 *
 * Only the fields the site relies on are required; everything else is optional so a newer engine can
 * add fields without breaking the build. See README.md for the contract summary.
 */

export type Better = 'higher' | 'lower' | 'neutral';
export type Visibility = 'primary' | 'secondary' | 'diagnostic';

export interface Project {
  name: string;
  slug: string;
  tagline: string;
  description: string;
  repository: string;
  site_url?: string;
  license?: string;
  data_license?: string;
}

/** One entry of a domain's headline list: what the site shows first. */
export interface HeadlineEntry {
  metric: string;
  /** Without a scenario the metric is a derived metric from `run.derived`. */
  scenario?: string;
  /** Optional in domain.toml; the dataset loader fills in the metric's label when it is missing. */
  label: string;
  hint?: string;
}

export interface DomainSummary {
  id: string;
  title: string;
  summary: string;
  status: string;
  service?: Record<string, unknown>;
  headline: HeadlineEntry[];
  description?: string;
  /** Short caveat shown directly above every ranking of the domain (`ranking_note`); empty or absent: none. */
  ranking_note?: string;
  /** Comparisons the domain suggests, most important first (`[[compare]]` in domain.toml). */
  compare?: DeclaredComparison[];
  /** The domain's own part of the methodology; engine-wide rules are described by the site. */
  methodology?: DomainMethodology;
  runs?: number;
  implementations?: number;
  scenarios?: number;
  machines?: number;
  default_run?: string | null;
}

export interface DeclaredComparison {
  title: string;
  /** Two to four implementation ids. */
  ids: string[];
  /** What is compared and how fair it is. */
  note?: string;
}

export interface DomainMethodology {
  /** Path of the domain's methodology document, relative to the repository root. */
  document?: string;
  /** What each CPU role of the layout is in this domain (service, environment, loadgen). */
  roles?: Record<string, string>;
  /** Domain-specific quality controls. */
  checks?: Array<{ check: string; effect: string }>;
  limitations?: string[];
  /** Methodology version -> what it measures and changed. */
  versions?: Record<string, string>;
}

export interface DatasetIndex {
  schema: string;
  generated: string;
  project: Project;
  domains: DomainSummary[];
}

export interface Metric {
  id: string;
  label: string;
  unit: string;
  better: Better;
  group: string;
  description?: string;
  decimals?: number;
  visibility?: Visibility;
}

export interface DerivedDefinition {
  id: string;
  kind: string;
  metric: string;
  scenarios: string[] | '*';
  /** An implementation gets the derived value only if this metric stays at or below `max` in every scenario. */
  valid_when?: { metric: string; max: number };
}

export interface Scenario {
  id: string;
  title: string;
  kind: string;
  order: number;
  description?: string;
  params?: Record<string, unknown>;
}

export interface Implementation {
  id: string;
  name: string;
  language: string;
  category: string;
  runtime?: string;
  framework?: string;
  variant?: string;
  description?: string;
  notes?: string[];
  maintainers?: string[];
  versions?: Record<string, string>;
  /** Path relative to the implementation directory, e.g. "../../sources/aspnet". */
  source?: string;
  [key: string]: unknown;
}

export interface Machine {
  id: string;
  label?: string;
  cpu?: {
    model?: string;
    vendor?: string;
    logical?: number;
    physical_cores?: number;
    sockets?: number;
    smt?: boolean;
    governor?: string | null;
    driver?: string | null;
    max_mhz?: number | null;
    turbo?: boolean | null;
  };
  memory_gib?: number;
  kernel?: string;
  arch?: string;
  os?: { name?: string; source?: string };
  virtualization?: string;
  rapl?: unknown;
  /** Set for machines the maintainers operate and measure on (results/reference-runs.toml). */
  reference?: { label?: string; operator?: string } | null;
  docker?: {
    version?: string | null;
    cgroup_driver?: string | null;
    cgroup_version?: string | null;
    storage_driver?: string | null;
    rootless?: boolean | null;
  };
  [key: string]: unknown;
}

/** Summary of one metric over the passes of a run. */
export interface Stat {
  /** median */
  m: number;
  /** 95 % bootstrap confidence interval of the median; null below five passes (older datasets: min..max) */
  lo: number | null;
  hi: number | null;
  min: number;
  max: number;
  /** number of passes the metric was available in */
  n: number;
  /** coefficient of variation between passes */
  cv: number;
}

export interface Flag {
  level: 'info' | 'warning' | 'error' | string;
  /** "run", "<implementation>" (the whole measurement of it) or "<implementation>/<scenario>" */
  scope: string;
  message: string;
  pass?: number;
  /** Set when the flag is about this one metric only; without it the flag covers everything measured in its scope. */
  metric?: string;
}

export interface RunImplementation {
  image?: { size_bytes?: number | null; [key: string]: unknown };
  check?: string | string[] | null;
  manifest?: Partial<Implementation> & { versions_note?: string };
}

export interface CpuLayout {
  service?: number[];
  environment?: number[];
  loadgen?: number[];
  idle?: number[];
  smt?: boolean;
  warnings?: string[];
}

/** "reference": measured by the maintainers, run id listed in results/reference-runs.toml; "community": every other run. */
export type Provenance = 'reference' | 'community';

export interface Run {
  id: string;
  created: string;
  finished?: string | null;
  status?: string | null;
  methodology?: string | null;
  provenance?: Provenance | string | null;
  machine: string;
  options?: { passes?: number; quick?: boolean; note?: string; [key: string]: unknown };
  layout?: CpuLayout;
  tool?: { name?: string; engine_version?: string; git?: unknown };
  passes: number;
  implementations: Record<string, RunImplementation>;
  results: Record<string, Record<string, Record<string, Stat>>>;
  derived: Record<string, Record<string, number>>;
  /** implementation → derived metric → why the publisher withheld the value */
  withheld?: Record<string, Record<string, string>>;
  /**
   * derived metric → scenario → the reference of a `geomean_relative` index: the value that counts as 100 and the
   * eligible implementations that measured exactly it (ties: several). Absent for scenarios left out of the index.
   */
  best?: Record<string, Record<string, { value: number; by: string[] }>>;
  /**
   * implementation → index → the index computed per pass (each pass against the run's reference), summarized like a
   * measured metric. Only decides which indices are separated (rankClasses); it is not the interval of the published
   * index and is never displayed as one. Absent in older datasets.
   */
  derived_per_pass?: Record<string, Record<string, Stat>>;
  flags: Flag[];
}

/** implementation → index → the interval of its per-pass indices (what rankClasses needs of Run.derived_per_pass) */
export type PerPassIntervals = Record<string, Record<string, { lo: number | null; hi: number | null; n: number }>>;

export interface DomainData {
  schema: string;
  domain: DomainSummary;
  metrics: Record<string, Metric>;
  derived: DerivedDefinition[];
  scenarios: Scenario[];
  implementations: Implementation[];
  machines: Record<string, Machine>;
  runs: Run[];
  default_run: string | null;
}

/** A value shown for one implementation: either a summarized metric or a derived number. */
export interface Value {
  m: number;
  lo?: number | null;
  hi?: number | null;
  min?: number;
  max?: number;
  n?: number;
  cv?: number;
  /** true for derived metrics (computed from medians, no interval) */
  derived?: boolean;
}
