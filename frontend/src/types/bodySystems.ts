/** Local shapes for report-grouping helpers. The HTTP routes that returned these were removed. */

export type ReportRef = {
  report_id: string;
  report_date: string;
  source_line?: string | null;
};

export type StatusBreakdown = {
  normal: number;
  low: number;
  high: number;
  critical: number;
  no_range: number;
  no_value: number;
};

export type BiomarkerResult = {
  result_id: string;
  original_name: string;
  display_name: string;
  canonical_id?: string | null;
  cura_key?: string | null;
  value?: number | null;
  unit?: string | null;
  reference_low?: number | null;
  reference_high?: number | null;
  status: string;
  history: Array<{ date: string; value: number; status?: string }>;
  secondary_system_ids?: string[];
  conflicting_values?: number[];
};

export type SystemSummary = {
  id: string;
  name: string;
  scope: "primary" | "related_only";
  available_count: number;
  abnormal_count: number;
  status_breakdown: StatusBreakdown;
  state: string;
  result_ids?: string[];
};

export type BodySystemOverview = {
  state: string;
  registry_version: string;
  report?: ReportRef | null;
  totals: { unique_results: number };
  systems: SystemSummary[];
  results: BiomarkerResult[];
};

export type RiskResult = {
  code: string;
  name: string;
  display_name?: string;
  status?: string | null;
  score?: number | null;
  kind?: string;
};

export type RiskGroupSummary = {
  id: string;
  name: string;
  topic?: string;
  risk_count: number;
  raised_count: number;
};

export type RiskOverview = {
  state: string;
  disclaimer: string;
  totals: { risk_count: number };
  groups: RiskGroupSummary[];
  risks: RiskResult[];
};
