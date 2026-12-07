import { consumeAskStream, type AskEvent, type Citation } from './ask-stream';
import { apiErrorMessage } from './api-errors';

// Yance.ai API Client
// Connects the Next.js frontend to the FastAPI backend

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || '/api/v1';

export interface WorkspaceHome {
  tenant: {id: string; name: string}; user_id: string;
  companies: {id: string; name: string}[]; company: {id: string; name: string} | null;
  ask_enabled: boolean; can_ask: boolean; local_evidence_enabled?: boolean; agency_delegation_enabled?: boolean; park_aggregates_enabled?: boolean;
  cards: {eligible_count: number; highest_amount_wan: number | null; deadline_count: number; nearest_deadline: string | null; missing_evidence_count: number};
  projects: {id: string; title: string; status: string}[];
  conversations: {id: string; title: string; status: string}[];
  next_action: {title: string; href: string};
}
export type OutcomeResult = "pending" | "approved" | "not_approved";
export interface OutcomeRecord {
  id: string; revision: number; result: OutcomeResult; decided_on: string | null;
  amount: string | null; note: string | null; proof_id: string | null;
  proof_available: boolean; evaluation_allowed: boolean; evaluation_reviewed: boolean;
}
export interface OutcomeBoard {
  can_record: boolean; policy_version_id: string | null; current: OutcomeRecord | null;
  documents: {id: string; name: string}[];
  history: {revision: number; result: OutcomeResult; decided_on: string | null; change_reason: string | null}[];
  confirmed_received_amount: string | null;
}
export interface OutcomeInput {
  expected_revision: number; policy_version_id: string | null; result: OutcomeResult;
  decided_on: string | null; amount: string | null; proof_id: string | null;
  note: string | null; change_reason: string | null;
}

export interface ParkAggregateContext {
  can_manage: boolean;
  parks: {id: string; name: string}[];
}
export interface ParkConsent {
  park_id: string; park_name: string; expires_at: string | null; can_grant: boolean;
  status: "active" | "expired" | "revoked" | "verified";
}
export interface ParkAggregateBoard {
  park_id: string; park_name: string; published_at: string | null;
  status: "awaiting_publication" | "released" | "suspended";
  bands: Record<string, string | null> | null;
}

export interface AgencyContext {
  can_grant: boolean; can_receive: boolean; can_manage: boolean; recipient_id: string | null;
}
export interface AgencyGrant {
  id: string; company_id: string; company_name: string; counterparty_name: string;
  scope: "readiness_project_summary"; status: "active" | "expired" | "revoked" | "paused";
  expires_at: string; revoked_at: string | null;
}
export interface AgencyGrantPage { items: AgencyGrant[]; next_cursor: string | null }
export interface AgencyGrantDetails extends AgencyGrant {
  summary: {
    profile_published: boolean; profile_completeness: number | null;
    project_total: number; project_in_review: number; project_submitted: number; pending_requirements: number;
  };
}

export interface SavedConversation {
  id: string; company_id: string; status: string;
  messages: {role: string; content: string; citations: Citation[]}[];
}

export interface AuthConfig {
  email_login_enabled: boolean;
  sms_login_enabled?: boolean;
  logout_all_devices_enabled?: boolean;
  agent_cancellation_enabled?: boolean;
  district_profile_enabled?: boolean;
  application_workspace_revision?: number;
  feedback_revision?: number;
  sales_request_revision?: number;
  checkout_idempotency_revision?: number;
  checkout_resume_revision?: number;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
}

export interface Tenant {
  id: string;
  name: string;
  slug: string;
  is_active: boolean;
  account_stage: string;
}

export interface User {
  id: string;
  tenant_id: string;
  email: string | null;
  phone?: string | null;
  role: string;
  is_active: boolean;
  is_platform_admin: boolean;
}

export interface AdminTotals {
  total_users: number;
  active_users_30d: number;
  organizations: number;
  companies: number;
  policy_scans: number;
  applications: number;
  reports_generated: number;
  agent_runs: number;
  successful_runs: number;
  failed_runs: number;
  documents_generated: number;
  poc_accounts: number;
  paying_customers: number;
  llm_cost_usd: number;
  cost_per_run_usd: number | null;
}

export interface AdminFunnelStep {
  event: string;
  label: string;
  organizations: number;
  conversion_from_previous: number | null;
}

export interface AgentTrendPoint {
  date: string;
  runs: number;
  successful: number;
  failed: number;
  cost_usd: number;
}

export interface AdminSystemHealth {
  checked_at: string;
  database: string;
  agent_queue: { queued: number; running: number; stale_running: number; failed_24h: number };
  workflow_runs: { running: number; failed_24h: number };
  documents: { pending_ingestion: number; failed_ingestion: number };
  errors_24h: number;
  open_feedback: number;
  api_latency_history: { available: boolean; reason: string };
}

export interface AdminOverview {
  generated_at: string;
  totals: AdminTotals;
  revenue_by_currency: Array<{ currency: string; amount: number }>;
  funnel: AdminFunnelStep[];
  agent_trend_30d: AgentTrendPoint[];
  system_health: AdminSystemHealth;
  resources: Record<string, number>;
  capabilities: Record<string, { available: boolean; message: string }>;
}

export interface InvestorMetrics extends Omit<AdminOverview, 'system_health' | 'resources' | 'capabilities'> {
  scope: string;
  window: Record<string, string>;
  definitions: Record<string, string>;
  availability: Record<string, boolean>;
}

export interface AdminResourcePage {
  total: number;
  limit: number;
  offset: number;
  items: Array<Record<string, unknown>>;
  available?: boolean;
  message?: string;
}

export type EvalType =
  | 'policy_retrieval_eval'
  | 'eligibility_eval'
  | 'citation_eval'
  | 'hallucination_eval'
  | 'document_generation_eval';

export interface EvalRunSummary {
  id: string;
  batch_id: string;
  eval_type: EvalType;
  status: string;
  target_key: string;
  target_version: string;
  scorer_version: string;
  model: string | null;
  requested_cases: number;
  completed_cases: number;
  passed_cases: number;
  error_cases: number;
  total_latency_ms: number;
  total_cost_usd: number;
  release_gate_passed: boolean | null;
  created_at: string;
  finished_at: string | null;
}

export interface EvaluationOverview {
  available: boolean;
  message: string | null;
  generated_at: string;
  scope: string;
  cards: {
    accuracy: number | null;
    citation_accuracy: number | null;
    hallucination_rate: number | null;
    pass_rate: number | null;
    average_latency_ms: number | null;
    average_cost_usd: number | null;
  };
  counts: { requested: number; completed: number; passed: number; errors: number };
  dimensions: Array<{ dimension: string; score: number | null; sample_size: number }>;
  runs: Array<EvalRunSummary & {
    dataset: string;
    dataset_key: string;
    dataset_version: string;
    review_status: string;
    data_classification: string;
  }>;
  investor_quality_eligible: boolean;
}

export interface EvalRunDetail {
  run: EvalRunSummary;
  dataset: {
    key: string;
    name: string;
    description: string;
    version: string;
    content_sha256: string;
    review_status: string;
    data_classification: string;
    case_count: number;
    card: Record<string, unknown>;
  };
  cases: Array<{
    case_id: string;
    question: string;
    risk_tier: string;
    tags: string[];
    ground_truth: Record<string, unknown>;
    model_answer: Record<string, unknown>;
    status: string;
    overall_score: number | null;
    passed: boolean;
    latency_ms: number;
    cost_usd: number;
    error_types: string[];
    dimensions: Array<{
      dimension: string;
      score: number | null;
      is_applicable: boolean;
      scorer: string;
      scorer_version: string;
      rationale: string;
    }>;
    evidence: Array<{
      expectation: string;
      observed: string;
      source_reference: string | null;
      passed: boolean;
    }>;
    errors: Array<{ code: string; error_type: string; safe_message: string }>;
  }>;
}

export interface Company {
  id: string;
  tenant_id: string;
  name: string;
  unified_credit_code?: string;
  province?: string;
  city?: string;
  industry?: string;
  metadata_json?: Record<string, unknown>;
  created_at: string;
}

export interface Policy {
  id: string;
  tenant_id: string | null;
  title: string;
  source_url?: string;
  jurisdiction?: string;
  content: string;
  status: string;
  created_at: string;
  issuing_authority?: string | null;
  level?: string | null;
  province?: string | null;
  city?: string | null;
  district?: string | null;
  industry?: string | null;
  policy_type?: string | null;
  support_amount?: string | null;
  support_type?: string | null;
  funding_type?: string | null;
  funding_amount_min?: number | null;
  funding_amount_max?: number | null;
  funding_ratio?: number | null;
  deadline?: string | null;
  published_at?: string | null;
}

// ── Funding OS types ─────────────────────────────────────────────────
export interface NotificationItem {
  id: string;
  kind: string;
  severity: 'info' | 'warning' | 'critical';
  title: string;
  body: string | null;
  entity_type: string | null;
  entity_id: string | null;
  read_at: string | null;
  created_at: string;
}

export interface MilestoneItem {
  id: string;
  application_id: string;
  kind: string;
  title: string;
  description: string | null;
  owner_user_id: string | null;
  due_at: string | null;
  status: 'todo' | 'doing' | 'done' | 'blocked';
  completion_note: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConsultantBlock {
  kind: string;
  title: string;
  detail?: Record<string, unknown> | null;
  citation?: Record<string, unknown> | null;
}

export interface ConsultantAnswer {
  intent: string;
  insufficient: boolean;
  summary: string;
  blocks: ConsultantBlock[];
  missing_evidence?: string[];
  next_actions: string[];
  company_id: string;
  asked_at: string;
}

export interface FundingSummary {
  company_id: string;
  company_name: string;
  estimated_funding_available_wan: number;
  funding_amount_coverage: { eligible: number; with_official_amount: number };
  eligible_count: number;
  high_match_count: number;
  deadlines_in_30_days: number;
  applications_in_progress: number;
  missing_evidence_count: number;
  profile_completeness: number;
  pipeline: Record<string, number>;
  upcoming_tasks: Array<{
    id: string;
    title: string;
    due_at: string | null;
    status: string;
    application_id: string;
  }>;
  recommended_opportunities: Array<{
    id: string;
    title: string;
    score: number | null;
    eligibility: string;
  }>;
  unread_notifications: number;
}

export interface TeamMember {
  id: string;
  tenant_id: string;
  email: string | null;
  phone?: string | null;
  full_name: string;
  role: string;
  is_active: boolean;
  is_platform_admin: boolean;
}

export interface CompanyProfileData {
  industry: string | null;
  province: string | null;
  city: string | null;
  district?: string | null;
  registered_address: string | null;
  founded_date: string | null;
  company_scale: string | null;
  employee_count: number | null;
  revenue_stage: string | null;
  annual_revenue: number | null;
  funding_stage: string | null;
  high_tech_status: string | null;
  tech_sme_status: string | null;
  specialized_sme_status: string | null;
  intellectual_property: string[];
  core_products: string[];
  rd_summary: string | null;
  rd_expense_ratio: number | null;
  niche_market_since?: string | null;
  qualified_equity_financing_3y?: number | null;
  tech_staff_ratio?: number | null;
  high_tech_revenue_ratio?: number | null;
  total_assets?: number | null;
  rd_expense_amount?: number | null;
  high_tech_certified_at?: string | null;
  specialized_sme_certified_at?: string | null;
  talent_summary: string | null;
  projects: string[];
  current_needs: string[];
}

export type CheckupStatus = 'met' | 'gap' | 'missing_info' | 'needs_review' | 'source_unverified';

export type QualificationReviewStatus = "draft" | "expert_reviewed";

export type FundingStage = "discovered" | "preparing" | "submitted" | "approved" | "rejected" | "received";
export interface FundingPipelineItem {
  id: string;
  updated_at: string;
  stage: FundingStage;
  stage_dates: Partial<Record<FundingStage, string>>;
  opportunity_id: string | null;
  application_id: string | null;
  policy_version_id: string;
  source: {
    title: string; url: string | null; version: number; anchor: string | null;
    effective_on?: string | null; expires_on?: string | null;
  };
  origin: "qualification" | "opportunity";
  deadline: string | null;
  approved_amount: string | null;
  received_amount: string | null;
  amount_text: string | null;
  amount_max: string | null;
  amount_min: string | null;
  approved_document_id: string | null;
  received_document_id: string | null;
  proof_unavailable: boolean;
  allowed_stages: FundingStage[];
}
export interface FundingPipelineData {
  company_id: string;
  totals: {approved: string | null; received: string | null};
  stages: Record<FundingStage, {count: number; confirmed_amount: string | null}>;
  items?: FundingPipelineItem[];
  can_edit?: boolean;
  rules_configured?: boolean;
  opportunities?: {id: string; title: string}[];
  applications?: {id: string; title: string; policy_version_id: string}[];
  documents?: {id: string; title: string}[];
}

export interface RDProjectData {
  code: string;
  name: string;
  started_on: string;
  ended_on: string | null;
  budget: string | null;
  status: string;
  description: string | null;
}

export interface RDExpenseData {
  project_id: string;
  month: string;
  category: string;
  amount: string;
  voucher_ref: string;
  source_document_id: string | null;
}

export interface RDStaffData {
  project_id: string;
  month: string;
  staff_code: string;
  percentage: string;
}

export interface RDLedgerData {
  month: string;
  can_edit: boolean;
  can_review: boolean;
  categories: Record<string, string>;
  totals: {recorded: string; confirmed: string; pending: string};
  review: Record<"high_tech" | "additional_deduction", {status: "pending"; version: string; reason: string; amount: null}>;
  documents: {id: string; label: string}[];
  projects: (RDProjectData & {id: string; updated_at: string})[];
  expenses: (RDExpenseData & {id: string; updated_at: string; source: "manual" | "excel"; status: "draft" | "confirmed" | "source_unavailable" | "void"})[];
  staff: (Omit<RDStaffData, "month"> & {id: string})[];
}

export interface IPAssetData {
  kind: string;
  number: string;
  title: string;
  status: string;
  acquisition: string | null;
  filed_on: string | null;
  granted_on: string | null;
  expires_on: string | null;
  next_fee_due_on: string | null;
  source_document_id: string | null;
  products: string[];
}

export interface IPAsset extends IPAssetData {
  id: string;
  updated_at: string;
  effective_status: string;
  source_status: "available" | "unavailable" | "not_provided";
}

export interface IPRegisterData {
  can_edit: boolean;
  products: string[];
  documents: {id: string; label: string; candidate_titles?: string[]}[];
  items: IPAsset[];
}

export interface IPImportResult {
  sha256: string;
  can_commit: boolean;
  inserted: number;
  rows: {row: number; status: "ready" | "error" | "unchanged"; message: string | null}[];
}

export type EvidenceLinkStatus = "missing" | "suggested" | "confirmed" | "rejected" | "revoked" | "expired" | "invalid";
type EvidenceLocator = {page?: number; character_start?: number; character_end?: number};
export interface QualificationEvidenceOption {
  kind: "document" | "company_fact";
  reference_id: string;
  candidate_id?: string;
  label: string;
  fact_key?: string;
  origin: "suggested_document" | "manual" | "published_fact";
  locator?: EvidenceLocator;
  conflict?: boolean;
  excerpt?: string;
}
export interface QualificationEvidenceLink {
  id: string;
  status: EvidenceLinkStatus;
  review_status: "suggested" | "confirmed" | "rejected" | "revoked";
  origin: "document" | "user_asserted";
  label: string;
  document_id: string | null;
  valid_until: string | null;
  invalid_reason: string | null;
  locator: EvidenceLocator;
  excerpt: string | null;
}

export interface QualificationCriterion {
  key: string;
  name: string;
  status: CheckupStatus;
  evidence_status?: EvidenceLinkStatus;
  ip_register?: {total: number; items: (Pick<IPAssetData, "title" | "kind" | "acquisition" | "products" | "source_document_id"> & {id: string})[]};
  review_status?: QualificationReviewStatus;
  reason: string;
  source: { anchor: string; quote: string; char_start: number; char_end: number } | null;
}

export interface QualificationResult {
  key: string;
  name: string;
  reference: string;
  source_status: 'verified' | 'policy_not_found' | 'integrity_failed' | 'policy_superseded' | 'policy_inactive' | 'source_conflict';
  policy: { id: string; title: string; version: number; source_url: string | null } | null;
  held: boolean;
  certified_at: string | null;
  estimated_expiry: string | null;
  criteria: QualificationCriterion[];
  counts: Partial<Record<CheckupStatus, number>>;
  review_status?: QualificationReviewStatus;
  readiness?: Record<"met" | "assessable" | "missing_info" | "needs_review" | "source_unverified", number>;
  notes: string[];
}

export type RoadmapSource = 'internal' | 'official' | 'estimated' | 'suggested' | 'obligation';

export interface RoadmapItem {
  date: string;
  kind: 'application_due' | 'milestone' | 'policy_deadline' | 'renewal_prep' | 'qualification_expiry' | 'annual_obligation';
  source: RoadmapSource;
  title: string;
  detail: string;
  entity_type: string | null;
  entity_id: string | null;
  review_status?: QualificationReviewStatus;
  source_url?: string | null;
}

export interface AnnualRoadmap {
  company_id: string;
  generated_on: string;
  horizon_end: string;
  items: RoadmapItem[];
  obligations_pending?: Omit<RoadmapItem, "date">[];
}

export interface PolicyChangeField {
  field: string;
  label: string;
  old: string | null;
  new: string | null;
}

export interface PolicyChange {
  changed: boolean;
  tracked_version: number | null;
  latest_version: number | null;
  latest_version_id?: string;
  latest_published_on?: string | null;
  source_url?: string | null;
  diff: { added: string[]; removed: string[]; fields: PolicyChangeField[]; truncated: boolean } | null;
}

export interface RDStatementFact {
  metric: string; period: string; value: string; unit: string; source: string;
  quote?: string; start?: number; end?: number; document_id?: string;
}
export interface RDStatement {
  id: string; version: number; signed_at: string | null; current: boolean; deliverable: boolean;
  content: {
    title: string; company_name: string; project: { id: string; name: string; code: string };
    requirements: { title: string; description: string; status: string }[];
    facts: RDStatementFact[]; blockers: string[];
    conflicts: { metric: string; period: string; sources: RDStatementFact[] }[];
    evidence: { source_title: string; article: string | null; quote: string; start: number; end: number }[];
  };
}
export interface RDStatementBoard {
  projects: { id: string; name: string; code: string }[];
  can_generate: boolean; can_sign: boolean; artifact: RDStatement | null;
}

export interface RecognitionSource {
  year: number;
  batch: number | null;
  notice_number: string | null;
  revision: number;
  published_on: string;
  observed_at: string;
  institution: string;
  source_url: string;
}

export interface RecognitionMatch extends RecognitionSource {
  entry_id: string;
  company_name: string;
  phase: "proposed" | "formal";
  district: string | null;
  list_url: string;
  locator: { page?: number; table: number; row: number };
  list_sha256: string;
  recognized_on: string | null;
  identity: "credit_code" | "name_only";
  customer_confirmed: boolean;
}

export interface RecognitionBoard {
  in_region: boolean;
  can_confirm: boolean;
  has_previous_review: boolean;
  matches: RecognitionMatch[];
  benchmark: { year: number; district: string | null; count: number | null; sources: RecognitionSource[] };
}

export interface QualificationCheckup {
  company_id: string;
  disclaimer: string;
  generated_on: string;
  qualifications: QualificationResult[];
  readiness_enabled?: boolean;
  evidence_library_enabled?: boolean;
  can_create_evidence_tasks?: boolean;
}

export interface CompanyProfile {
  id: string;
  tenant_id: string;
  company_id: string;
  status: string;
  draft_json: CompanyProfileData;
  completeness_score: number;
  published_version: number | null;
  published_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CompanyProfileVersion {
  id: string;
  tenant_id: string;
  profile_id: string;
  company_id: string;
  version: number;
  snapshot_json: CompanyProfileData;
  completeness_score: number;
  created_by: string | null;
  published_at: string;
}

export interface DocumentRecord {
  id: string;
  tenant_id: string;
  company_id: string | null;
  filename: string;
  content_type: string;
  object_key: string;
  status: string;
  size_bytes: number | null;
  checksum_sha256: string | null;
  metadata_json: Record<string, unknown>;
  source_type: string;
  ingestion_status: string;
  ingestion_error: string | null;
  ingested_at: string | null;
  created_at: string;
}

export interface DocumentFactCandidate {
  id: string;
  document_id: string;
  company_id: string;
  field_key: keyof CompanyProfileData;
  value_json: { value: unknown };
  confidence: number;
  evidence_excerpt: string;
  source_locator_json: Record<string, unknown>;
  extraction_method: string;
  extraction_version: string;
  status: 'pending_review' | 'accepted' | 'rejected';
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface DocumentDetail {
  document: DocumentRecord;
  content: null | {
    parser: string;
    parser_version: string;
    text_sha256: string;
    character_count: number;
    page_count: number | null;
    language: string | null;
    metadata_json: Record<string, unknown>;
    preview: string;
  };
  chunk_count: number;
  candidates: DocumentFactCandidate[];
  ingestion_runs: Array<{
    id: string;
    document_id: string;
    attempt: number;
    status: string;
    parser_version: string;
    error_code: string | null;
    safe_message: string | null;
    metrics_json: Record<string, unknown>;
    started_at: string | null;
    finished_at: string | null;
    created_at: string;
  }>;
}

export interface PolicyScan {
  id: string;
  company_id: string;
  profile_version_id: string;
  task_id: string | null;
  workflow_run_id: string | null;
  status: string;
  total_opportunities: number;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  error_code: string | null;
}

export type EligibilityStatus =
  | 'ELIGIBLE'
  | 'POTENTIALLY_ELIGIBLE'
  | 'NOT_ELIGIBLE'
  | 'NEED_MORE_INFORMATION';

export interface Opportunity {
  id: string;
  tenant_id: string;
  company_id: string;
  policy_id: string | null;
  policy_version_id: string | null;
  scan_id: string | null;
  profile_version_id: string | null;
  title: string;
  score: number | null;
  status: string;
  evidence_json: {
    score_breakdown?: Record<string, number>;
    missing_materials?: string[];
    gap_analysis_status?: string;
    [key: string]: unknown;
  };
  policy_snapshot_json: {
    title?: string;
    issuing_authority?: string | null;
    jurisdiction?: string | null;
    level?: string | null;
    province?: string | null;
    city?: string | null;
    district?: string | null;
    industry?: string | null;
    policy_type?: string | null;
    source_url?: string | null;
    published_at?: string | null;
    effective_at?: string | null;
    deadline?: string | null;
    support_amount?: string | null;
    support_type?: string | null;
  };
  eligibility_status: EligibilityStatus;
  eligibility_confidence: number | null;
  created_at: string;
  policy_content_available?: boolean;
  eligibility_result?: {
    id: string;
    policy_version_id: string | null;
    status: EligibilityStatus;
    confidence: number;
    summary: string;
    criteria: Array<{
      rule_id: string;
      name: string;
      fact_key: string;
      operator: string;
      expected: unknown;
      actual: unknown;
      is_hard_gate: boolean;
      status: 'PASS' | 'FAIL' | 'MISSING' | 'UNSUPPORTED' | 'UNVERIFIED_SOURCE';
      article: string | null;
    }>;
    missing_information: string[];
    engine_version: string;
    review_status: string;
    verified_at: string | null;
  } | null;
  evidence?: Array<{
    id: string;
    source_title: string;
    source_url: string | null;
    issuer: string | null;
    article: string | null;
    quote: string;
    confidence: number;
    verifier: string;
    verified: boolean;
  }>;
  required_materials?: Array<{
    id: string;
    name: string;
    description: string | null;
    is_hard_gate: boolean;
    article: string | null;
  }>;
  benefits?: Array<{
    id: string;
    benefit_type: string;
    description: string;
    amount_text: string | null;
    article: string | null;
  }>;
}

export interface ApplicationSummary {
  id: string;
  tenant_id: string;
  company_id: string;
  opportunity_id: string | null;
  title: string;
  status: string;
  form_data: Record<string, unknown>;
  owner_user_id: string | null;
  due_at: string | null;
  progress: number;
  review_status: string;
  created_at: string;
}

export interface ApplicationRequirement {
  id: string;
  title: string;
  description: string | null;
  category: string;
  status: string;
  is_hard_gate: boolean;
  source: Record<string, unknown>;
  sort_order: number;
}

export interface ApplicationActivity {
  id: string;
  action: string;
  summary: string;
  occurred_at: string;
}

export interface EvidenceMatrix {
  status: string;
  context_issues: string[];
  missing_information: string[];
  rows: Array<{
    rule_id?: string; name: string; fact_key?: string; actual?: unknown; expected?: unknown;
    status: string; is_hard_gate?: boolean; fact_source: string; profile_version_id: string | null;
    policy_evidence: Array<{ id: string; quote: string; article: string | null; source_url: string | null; verified: boolean }>;
  }>;
}

export interface MaterialPackArtifact {
  id: string;
  version: number;
  checksum_sha256: string;
  current: boolean;
  signed_at: string | null;
  content: {
    blockers: string[];
    conflicts: {metric: string; period: string}[];
    facts: {candidate_id: string; metric: string; period: string; value: string; unit: string; source: string; quote: string}[];
  };
}

export interface MaterialPackDraftBoard {
  quote: {amount: string; currency: string} | null;
  pending_order_id: string | null;
  entitled: boolean;
  can_generate: boolean;
  can_sign: boolean;
  projects: {id: string; name: string}[];
  artifact: MaterialPackArtifact | null;
}

export interface MaterialPackPreview {
  batch: {
    title: string;
    source_url: string;
    deadline: string;
  } | null;
  materials: {
    id: string;
    name: string;
    quote: string;
    required: boolean;
    template: 'rd_statement' | null;
  }[];
  blockers: string[];
}

export interface ApplicationDetail extends ApplicationSummary {
  material_pack_enabled?: boolean;
  evidence_matrix?: EvidenceMatrix;
  company_name: string;
  opportunity: Opportunity | null;
  requirements: ApplicationRequirement[];
  activities: ApplicationActivity[];
  readiness: {
    requirement_total: number;
    requirement_ready: number;
    hard_gate_blockers: string[];
    missing_requirements: string[];
    linked_documents: number;
    verified_evidence: number;
    blockers: string[];
    can_submit_for_review: boolean;
  };
  evidence: Array<{
    id: string;
    source_title: string;
    source_url: string | null;
    issuer: string | null;
    article: string | null;
    quote: string;
    confidence: number;
    verified: boolean;
  }>;
  documents: Array<{
    link_id: string;
    document_id: string;
    requirement_id: string | null;
    filename: string;
    content_type: string;
    status: string;
    ingestion_status: string;
    created_at: string;
  }>;
  generated: ApplicationArtifact[];
  tasks: Array<{
    id: string;
    title: string;
    status: string;
    progress: number;
    current_stage: string | null;
  }>;
  comments: Array<{
    proposed_summary?: string | null;
    resolution?: { decision: "accept" | "reject"; artifact_id: string | null } | null;
    artifact_id?: string | null;
    id: string;
    user_id: string | null;
    body: string;
    created_at: string;
  }>;
}

export interface ApplicationArtifact {
  id: string;
  artifact_type?: string;
  title: string;
  version: number;
  status: string;
  generation_method: string;
  checksum_sha256: string;
  source_snapshot: Record<string, unknown>;
  source_state?: { current: boolean; reasons: string[] };
  content: {
    executive_summary?: string;
    disclaimer?: string;
    [key: string]: unknown;
  };
  review_note: string | null;
  reviewed_at?: string | null;
  created_at: string;
}

export interface ApplicationAgentResponse {
  action: 'ask' | 'generate' | 'check' | 'fix' | 'explain';
  engine: string;
  message: string;
  readiness?: ApplicationDetail['readiness'];
  citations?: Array<{ source_title: string; article: string | null; quote: string; verified: boolean }>;
  artifact: ApplicationArtifact | null;
}

export interface Order {
  id: string;
  tenant_id: string;
  order_no?: string;
  product_code: string;
  amount: number;
  currency: string;
  resource_type?: string;
  resource_id?: string;
  status: string;
  created_at: string;
  expires_at?: string | null;
}

export interface InvoiceItem {
  id: string;
  order_id: string;
  tenant_id: string;
  invoice_no: string | null;
  title: string;
  tax_number: string;
  amount: number;
  tax_amount: number;
  total_amount: number;
  invoice_type: string;
  pdf_path: string | null;
  status: string; // requested / issued / rejected / generated / sent
  voucher_filename: string | null;
  issued_at: string | null;
  review_note: string | null;
  created_at: string;
}

export interface AdminInvoicePage {
  total: number;
  limit: number;
  offset: number;
  items: Array<InvoiceItem & { tenant_id: string; tenant_name: string }>;
}

export interface AnnualSubscriptionMetrics {
  active_paid_companies: number;
  managed_companies_confirmed_facts_only: number;
  published_profiles: number;
  confirmed_facts_30d: number;
  qualification_checkup_views_30d: number;
  arr_by_currency: Record<string, string>;
  arpa_by_currency: Record<string, string>;
  unavailable: Record<string, string>;
}

export interface AnnualBilling {
  companies: {id: string; name: string}[];
  open_orders: Order[];
  offer: {plan_code: string; amount: number; currency: string} | null;
  terms: {company_id: string; order_id: string; plan_name: string; starts_at: string; expires_at: string; status: string}[];
}

export interface BillingOverview {
  subscription: {
    id: string;
    status: string;
    provider: string;
    current_period_start: string;
    current_period_end: string;
    cancel_at_period_end: boolean;
    grace_ends_at: string | null;
  };
  plan: {
    code: string;
    name: string;
    sales_motion: string;
    limits: Record<string, number | null>;
    features: string[];
  };
  usage: Array<{ meter: string; used: number; limit: number | null; remaining: number | null }>;
  budgets: Array<{ id: string; scope_type: string; scope_id: string; meter_key: string; hard_limit: number; warning_threshold: number | null }>;
  orders: Order[];
  tax_invoices: Array<{ id: string; order_id: string; invoice_no: string | null; total_amount: number; status: string; created_at: string }>;
  metering_policy?: { revision: number; manual_artifact_revisions_consume_generation: boolean };
  annual_pilot_enabled?: boolean;
  paid_plan_checkout_available: boolean;
  paid_plan_checkout_message: string;
}

export interface PlanCatalogItem {
  code: string;
  name: string;
  description: string;
  tier: number;
  sales_motion: string;
  limits: Record<string, number | null>;
  features: string[];
  price: null | { version: number; currency: string; unit_amount: number; billing_interval: string; provider: string | null; checkout_available: boolean };
}

export interface EnterpriseSettings {
  apiKeys: Array<{ id: string; name: string; prefix: string; scopes: string[]; expires_at: string | null; last_used_at: string | null; revoked_at: string | null; created_at: string }>;
  retention: { document_days: number; agent_trace_days: number; analytics_days: number; audit_days: number; legal_hold: boolean; legal_hold_reason: string | null; enforcement_worker_available: boolean };
  exports: Array<{ id: string; status: string; format: string; scope: string; checksum_sha256: string | null; record_counts: Record<string, number>; created_at: string; completed_at: string | null }>;
  deletion: { request: null | { id: string; status: string; scheduled_for: string; reason: string | null; blockers: string[] }; execution_worker_available: boolean };
  flags: Record<string, boolean>;
}

export interface Report {
  id: string;
  company_id: string;
  content: string;
  model?: string;
  status: string;
  created_at: string;
}

export interface FeedbackItem {
  id: string; category: string; message: string; status: string; created_at: string; updated_at: string;
}

export interface ProductCatalogItem {
  id: string;
  code: string;
  name: string;
  description: string;
  product_type: string;
  price: number;
  original_price: number | null;
  promotional_price: number | null;
  entitlement_type: string;
  purchase_available?: boolean;
  purchase_unavailable_reason?: string | null;
}

export interface Entitlement {
  id: string;
  order_id?: string;
  product_code: string;
  product_name: string;
  resource_type: string;
  resource_id: string | null;
  status: string;
  created_at: string;
}

export interface TaskSummary {
  id: string;
  task_type?: string;
  title: string;
  status: string;
  progress?: number | null;
  current_stage?: string | null;
  created_at: string;
}

export interface TaskDeliverable {
  id: string;
  type: string;
  title: string;
  version: number;
  status: string;
  quality_score: number | null;
  pdf_url?: string | null;
  generated_at: string | null;
}

export interface TaskRunSummary {
  id: string;
  agent: string;
  status: string;
  prompt_version?: string | null;
  total_tokens: number;
  cost_usd: number;
  latency_ms?: number | null;
}

export interface AgentDefinitionSummary {
  id: string;
  key: string;
  name: string;
  description: string;
  version: string;
  status: string;
  run_count: number;
  completed_runs: number;
  failed_runs: number;
  success_rate: number | null;
  average_latency_ms: number | null;
  tasks_completed: number;
  last_run_at: string | null;
}

export interface AgentRunSummary {
  id: string;
  workflow_run_id: string | null;
  task_id: string | null;
  agent_key: string | null;
  agent_name: string;
  status: string;
  current_step: string | null;
  model: string;
  prompt_version: string | null;
  total_tokens: number;
  cost_usd: number;
  latency_ms: number | null;
  retry_count: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
}

export interface AgentStepTrace {
  id: string;
  sequence: number;
  agent_id: string | null;
  step_type: string;
  status: string;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  verification: Record<string, unknown>;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  latency_ms: number | null;
  started_at: string | null;
  finished_at: string | null;
  error_code: string | null;
}

export interface AgentRunDetail extends AgentRunSummary {
  workflow_key: string | null;
  workflow_version: string | null;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  steps: AgentStepTrace[];
  tool_calls: Array<{
    id: string;
    agent_step_id: string;
    tool_name: string;
    status: string;
    arguments: Record<string, unknown>;
    result: Record<string, unknown>;
    latency_ms: number | null;
    started_at: string;
    finished_at: string | null;
    error_code: string | null;
  }>;
  errors: Array<{
    id: string;
    agent_step_id: string | null;
    code: string;
    category: string;
    safe_message: string;
    details: Record<string, unknown>;
    retryable: boolean;
    occurred_at: string;
  }>;
  retries: Array<{
    id: string;
    retry_number: number;
    reason_code: string;
    scheduled_at: string;
    started_at: string | null;
  }>;
  artifacts: Array<{
    id: string;
    task_id: string | null;
    application_id: string | null;
    artifact_type: string;
    title: string;
    version: number;
    status: string;
    mime_type: string | null;
    created_at: string;
  }>;
}

export interface TaskDetail extends TaskSummary {
  qualification_evidence?: { company_id: string | null; due_on: string | null; source: QualificationCriterion["source"] };
  company_name: string;
  description?: string | null;
  payment_status?: string | null;
  deliverables: TaskDeliverable[];
  agent_runs: TaskRunSummary[];
}

export interface NextAction {
  action: string;
  desc: string;
  product_code: string | null;
  price: number;
  cta: string;
  href?: string | null;
}

export interface DemoScenarioSummary {
  key: string;
  title: string;
  industry: string;
  persona: string;
  summary: string;
  next_best_action: string;
  display_order: number;
}

export interface DemoScenarioList {
  dataset_version: string | null;
  data_classification: 'synthetic';
  data_notice: string;
  items: DemoScenarioSummary[];
}

export interface DemoScenarioDetail extends DemoScenarioSummary {
  dataset_version: string;
  data_classification: 'synthetic';
  data_notice: string;
  company: {
    id: string; name: string; industry: string; province: string; city: string;
    profile_version: number; completeness_score: number; profile: Record<string, unknown>;
  };
  document: {
    id: string; filename: string; content_type: string; ingestion_status: string;
    metadata: Record<string, unknown>;
  };
  scan: { id: string; status: string; provider: string; total_opportunities: number; completed_at: string };
  opportunity: {
    id: string; title: string; match_score: number; eligibility: string; confidence: number;
    potential_benefit: string; deadline: string; region: string; authority: string;
    policy_type: string; evidence_count: number;
  };
  eligibility: {
    id: string; status: string; confidence: number; summary: string;
    criteria: Array<Record<string, unknown>>; missing_information: string[];
    engine_version: string; review_status: string; verified_at: string;
  };
  evidence: Array<{
    id: string; conclusion: string; source_title: string; source_url: string; issuer: string;
    article: string; quote: string; publish_date: string; effective_date: string;
    expiry_date: string; region: string; confidence: number; verified: boolean; verifier: string;
  }>;
  application: {
    id: string; title: string; status: string; progress: number; review_status: string; due_at: string;
    requirements: Array<{ id: string; title: string; description: string; status: string; is_hard_gate: boolean }>;
    tasks: Array<{ id: string; title: string; status: string; priority: string; progress: number }>;
  };
  agent_run: {
    id: string; status: string; agent_name: string; model: string; latency_ms: number;
    tokens: number; cost_usd: number;
    steps: Array<{ sequence: number; type: string; status: string; output: Record<string, unknown>; verification: Record<string, unknown> }>;
    tool_calls: Array<{ tool_name: string; status: string; latency_ms: number; result: Record<string, unknown> }>;
  };
  artifact: {
    id: string; title: string; version: number; status: string; generation_method: string;
    checksum_sha256: string; content: Record<string, unknown>; formats: Array<'docx' | 'pdf' | 'xlsx' | 'json'>;
  };
}

class ApiClient {
  private token: string | null = null;

  constructor() {
    if (typeof window !== 'undefined') {
      this.token = localStorage.getItem('yance_token');
    }
  }

  setToken(token: string) {
    this.token = token;
    if (typeof window !== 'undefined') {
      localStorage.setItem('yance_token', token);
    }
  }

  clearToken() {
    this.token = null;
    if (typeof window !== 'undefined') {
      localStorage.removeItem('yance_token');
    }
  }

  async cancelAgentRun(id: string): Promise<void> {
    await this.request(`/agent-runs/${id}/cancel`, { method: 'POST' });
  }

  async logout(revokeAllDevices = true): Promise<void> {
    if (revokeAllDevices) {
      await this.request<void>('/auth/logout', {
        method: 'POST', signal: AbortSignal.timeout(15000),
      });
    }
    this.clearToken();
  }

  getToken(): string | null {
    return this.token;
  }

  isAuthenticated(): boolean {
    return !!this.token;
  }

  private async request<T>(
    path: string,
    options: RequestInit = {}
  ): Promise<T> {
    const headers: Record<string, string> = {
      ...(options.headers as Record<string, string>),
    };

    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }

    // Don't set Content-Type for FormData
    if (!(options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
    }

    const response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers,
    });

    if (response.status === 401) {
      this.clearToken();
      throw new Error('认证已过期，请重新登录');
    }

    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '请求失败' }));
      throw new Error(apiErrorMessage(error.detail, `HTTP ${response.status}`));
    }

    if (response.status === 204) return undefined as T;
    return response.json();
  }

  private async requestBlob(path: string): Promise<Blob> {
    const headers: Record<string, string> = {};
    if (this.token) {
      headers.Authorization = `Bearer ${this.token}`;
    }
    const response = await fetch(`${API_BASE}${path}`, { headers });
    if (response.status === 401) {
      this.clearToken();
      throw new Error('认证已过期，请重新登录');
    }
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '下载失败' }));
      throw new Error(apiErrorMessage(error.detail, '下载失败'));
    }
    return response.blob();
  }

  // Auth
  async login(email: string, password: string): Promise<LoginResponse> {
    const formData = new URLSearchParams();
    formData.append('username', email);
    formData.append('password', password);

    const response = await fetch(`${API_BASE}/auth/login`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: formData.toString(),
    });

    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '登录失败' }));
      throw new Error(apiErrorMessage(error.detail, '登录失败'));
    }

    const data = await response.json();
    this.setToken(data.access_token);
    return data;
  }

  async register(data: {
    company_name: string;
    industry?: string;
    province?: string;
    city?: string;
    owner_name: string;
    owner_email: string;
    owner_password: string;
    agreed_terms_version?: string;
  }): Promise<LoginResponse> {
    const response = await fetch(`${API_BASE}/auth/register`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '注册失败' }));
      throw new Error(apiErrorMessage(error.detail, '注册失败'));
    }
    const result = await response.json();
    if (result.access_token) this.setToken(result.access_token);
    return result;
  }

  async getMe(): Promise<User> {
    return this.request<User>('/auth/me');
  }

  // ── Email code login（验证码登录，未注册邮箱自动建号）──────────
  async getAuthConfig(): Promise<AuthConfig> {
    try {
      return await this.request<AuthConfig>('/auth/config', { signal: AbortSignal.timeout(10_000) });
    } catch {
      // 配置接口不可用时保守回退：只显示密码登录
      return { email_login_enabled: false };
    }
  }

  async smsAction(action: 'send' | 'verify' | 'bind/send' | 'bind', data: { phone: string; code?: string; owner_name?: string; company_name?: string; agreed_terms_version?: string }): Promise<{ access_token?: string; message?: string }> {
    const response = await fetch(`${API_BASE}/auth/sms/${action}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', ...(action.startsWith('bind') && this.token ? { Authorization: `Bearer ${this.token}` } : {}) },
      body: JSON.stringify(data), signal: AbortSignal.timeout(20_000),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(apiErrorMessage(result.detail, '短信操作失败，请稍后重试'));
    return result;
  }

  async sendEmailCode(email: string): Promise<void> {
    const response = await fetch(`${API_BASE}/auth/email/send`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '验证码发送失败' }));
      throw new Error(apiErrorMessage(error.detail, `验证码发送失败（HTTP ${response.status}）`));
    }
  }

  async verifyEmailCode(data: {
    email: string;
    code: string;
    owner_name?: string;
    company_name?: string;
    agreed_terms_version?: string;
  }): Promise<LoginResponse> {
    const response = await fetch(`${API_BASE}/auth/email/verify`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '验证码校验失败' }));
      throw new Error(apiErrorMessage(error.detail, '验证码校验失败'));
    }
    const result = await response.json();
    if (result.access_token) this.setToken(result.access_token);
    return result;
  }

  // ── 找回密码（邮箱验证码重置）────────────────────────────────────
  async requestPasswordReset(email: string): Promise<void> {
    const response = await fetch(`${API_BASE}/auth/password/reset/request`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '重置邮件发送失败' }));
      throw new Error(apiErrorMessage(error.detail, `重置邮件发送失败（HTTP ${response.status}）`));
    }
  }

  async resetPassword(data: {
    email: string;
    code: string;
    new_password: string;
  }): Promise<LoginResponse> {
    const response = await fetch(`${API_BASE}/auth/password/reset/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '密码重置失败' }));
      throw new Error(apiErrorMessage(error.detail, '密码重置失败'));
    }
    const result = await response.json();
    if (result.access_token) this.setToken(result.access_token);
    return result;
  }

  async getAdminOverview(): Promise<AdminOverview> {
    return this.request<AdminOverview>('/admin/overview');
  }

  async getInvestorMetrics(): Promise<InvestorMetrics> {
    return this.request<InvestorMetrics>('/admin/investor-metrics');
  }

  async getEvaluationOverview(evalType?: EvalType): Promise<EvaluationOverview> {
    const query = evalType ? `?eval_type=${encodeURIComponent(evalType)}` : '';
    return this.request<EvaluationOverview>(`/admin/evals/overview${query}`);
  }

  async runEvaluations(evalType: EvalType | 'all' = 'all'): Promise<{
    batch_id: string;
    runs: EvalRunSummary[];
    release_gate_passed: boolean;
  }> {
    return this.request('/admin/evals/runs', {
      method: 'POST',
      body: JSON.stringify({ eval_type: evalType }),
    });
  }

  async getEvaluationRun(runId: string): Promise<EvalRunDetail> {
    return this.request<EvalRunDetail>(`/admin/evals/runs/${encodeURIComponent(runId)}`);
  }

  async getAdminResource(resource: string, offset: number = 0): Promise<AdminResourcePage> {
    return this.request<AdminResourcePage>(
      `/admin/resources/${encodeURIComponent(resource)}?limit=25&offset=${offset}`,
    );
  }

  async updateOrganizationStage(tenantId: string, accountStage: string): Promise<void> {
    await this.request(`/admin/organizations/${encodeURIComponent(tenantId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ account_stage: accountStage }),
    });
  }

  async updateFeedbackStatus(feedbackId: string, status: string): Promise<void> {
    await this.request(`/admin/feedback/${encodeURIComponent(feedbackId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status }),
    });
  }

  async recordOpportunityOpened(opportunityId: string): Promise<void> {
    await this.request(`/opportunities/${encodeURIComponent(opportunityId)}/opened`, {
      method: 'POST',
    });
  }

  // Tenant
  async parkAggregateContext(signal?: AbortSignal) {
    return this.request<ParkAggregateContext>("/park-aggregates/context", {signal, cache:"no-store"});
  }

  async parkConsent(companyId: string, signal?: AbortSignal) {
    return this.request<{consent: ParkConsent | null}>(`/park-aggregates/customer/${encodeURIComponent(companyId)}`, {signal, cache:"no-store"});
  }

  async writeParkConsent(companyId: string, parkId: string, days?: number) {
    return this.request<ParkConsent>(`/park-aggregates/customer/${encodeURIComponent(companyId)}/${encodeURIComponent(parkId)}/${days === undefined ? "revoke" : "grant"}`, {
      method:"POST", body: days === undefined ? undefined : JSON.stringify({days, confirmed:true}),
    });
  }

  async parkAggregateBoard(parkId: string, signal?: AbortSignal) {
    return this.request<ParkAggregateBoard>(`/park-aggregates/operator/${encodeURIComponent(parkId)}`, {signal, cache:"no-store"});
  }

  async agencyContext(signal?: AbortSignal) {
    return this.request<AgencyContext>("/agency-delegations/context", {signal, cache:"no-store"});
  }

  async agencyRecipient(id: string) {
    return this.request<{id: string; name: string}>(`/agency-delegations/recipient/${encodeURIComponent(id)}`, {cache:"no-store"});
  }

  async agencyGrants(companyId: string | null, cursor?: string, signal?: AbortSignal) {
    const location = companyId ? `outgoing/${encodeURIComponent(companyId)}` : "incoming";
    return this.request<AgencyGrantPage>(`/agency-delegations/${location}${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ""}`, {signal, cache:"no-store"});
  }

  async grantAgency(companyId: string, input: {agency_id: string; recipient_name: string; expires_at: string; confirmed: true}) {
    return this.request<AgencyGrant>(`/agency-delegations/outgoing/${encodeURIComponent(companyId)}`, {
      method: "POST", body: JSON.stringify(input),
    });
  }

  async revokeAgency(companyId: string, id: string) {
    return this.request(`/agency-delegations/outgoing/${encodeURIComponent(companyId)}/${encodeURIComponent(id)}/revoke`, {method: "POST"});
  }

  async agencyGrantDetails(id: string, signal?: AbortSignal) {
    return this.request<AgencyGrantDetails>(`/agency-delegations/incoming/${encodeURIComponent(id)}`, {signal, cache:"no-store"});
  }

  async getWorkspaceHome(companyId?: string, signal?: AbortSignal): Promise<WorkspaceHome> {
    return this.request(`/workspace/home${companyId ? `?company_id=${encodeURIComponent(companyId)}` : ''}`, {signal});
  }

  async getConversation(id: string): Promise<SavedConversation> {
    return this.request(`/workspace/conversations/${encodeURIComponent(id)}`);
  }

  async askWorkspace(payload: {company_id: string; question: string; mode: 'fast' | 'deep'; request_id: string; local_evidence?: boolean}, receive: (event: AskEvent) => void, signal: AbortSignal): Promise<void> {
    const response = await fetch(`${API_BASE}/ask`, {method: 'POST', signal,
      headers: {'Content-Type': 'application/json', ...(this.token ? {Authorization: `Bearer ${this.token}`} : {})}, body: JSON.stringify(payload)});
    if (response.status === 401) this.clearToken();
    if (!response.ok) {
      const data = await response.json().catch(() => ({detail: '问答暂不可用'}));
      throw new Error(apiErrorMessage(data.detail, `HTTP ${response.status}`));
    }
    if (!response.body) throw new Error('浏览器不支持流式回答');
    await consumeAskStream(response.body, receive);
  }

  async getTenant(): Promise<Tenant> {
    return this.request<Tenant>('/tenant');
  }

  // Companies
  async getCompanies(): Promise<Company[]> {
    return this.request<Company[]>('/companies');
  }

  async getCompany(companyId: string): Promise<Company> {
    return this.request<Company>(`/companies/${encodeURIComponent(companyId)}`);
  }

  async createCompany(data: Partial<Company>): Promise<Company> {
    return this.request<Company>('/companies', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }

  async updateCompany(companyId: string, data: Partial<Company>): Promise<Company> {
    return this.request<Company>(`/companies/${encodeURIComponent(companyId)}`, {
      method: 'PUT',
      body: JSON.stringify(data),
    });
  }

  async getCompanyProfile(companyId: string): Promise<CompanyProfile> {
    return this.request<CompanyProfile>(
      `/companies/${encodeURIComponent(companyId)}/profile`,
    );
  }

  async updateCompanyProfile(
    companyId: string,
    data: CompanyProfileData,
  ): Promise<CompanyProfile> {
    return this.request<CompanyProfile>(
      `/companies/${encodeURIComponent(companyId)}/profile`,
      { method: 'PUT', body: JSON.stringify(data) },
    );
  }

  async publishCompanyProfile(companyId: string): Promise<CompanyProfileVersion> {
    return this.request<CompanyProfileVersion>(
      `/companies/${encodeURIComponent(companyId)}/profile/publish`,
      { method: 'POST' },
    );
  }

  /** Free self-check; null when the feature is not switched on for this workspace. */
  async getQualificationCheckup(companyId: string): Promise<QualificationCheckup | null> {
    try {
      return await this.request<QualificationCheckup>(`/companies/${companyId}/qualification-checkup`);
    } catch (error) {
      if (error instanceof Error && error.message === 'Not found') return null;
      throw error;
    }
  }

  async createQualificationEvidenceTask(companyId: string, qualificationKey: string, criterionKey: string) {
    return this.request<{task_id: string; status: string}>(`/companies/${encodeURIComponent(companyId)}/qualification-evidence-tasks`, {
      method: "POST", body: JSON.stringify({qualification_key: qualificationKey, criterion_key: criterionKey}),
    });
  }

  async getRecognitionBoard(companyId: string): Promise<RecognitionBoard | null> {
    try {
      return await this.request<RecognitionBoard>(`/companies/${encodeURIComponent(companyId)}/recognition-announcements`);
    } catch (error) {
      if (error instanceof Error && ["认定公示尚未开放", "Not Found"].includes(error.message)) return null;
      throw error;
    }
  }

  async confirmRecognition(companyId: string, entryId: string): Promise<RecognitionBoard> {
    return this.request<RecognitionBoard>(
      `/companies/${encodeURIComponent(companyId)}/recognition-announcements/${encodeURIComponent(entryId)}/confirm`,
      { method: "POST", body: JSON.stringify({ verified_same_company: true }) },
    );
  }

  async getFundingPipeline(companyId: string, compact: boolean): Promise<FundingPipelineData | null> {
    try {
      return await this.request<FundingPipelineData>(`/companies/${encodeURIComponent(companyId)}/funding-pipeline${compact ? "?compact=true" : ""}`);
    } catch (error) {
      if (error instanceof Error && ["资金管线尚未开放", "Not Found"].includes(error.message)) return null;
      throw error;
    }
  }

  async discoverFundingBenefits(companyId: string) {
    return this.request<{created: number; configured: boolean; blocked: Record<string, number>}>(
      `/companies/${encodeURIComponent(companyId)}/funding-pipeline/discover`, {method: "POST"},
    );
  }

  async writeFundingPipeline(companyId: string, action: string, data: object, method: "POST" | "PUT" = "POST") {
    return this.request(`/companies/${encodeURIComponent(companyId)}/funding-pipeline/${action}`, {
      method, body: JSON.stringify(data),
    });
  }

  async getRDLedger(companyId: string, month: string): Promise<RDLedgerData | null> {
    try {
      return await this.request<RDLedgerData>(`/companies/${encodeURIComponent(companyId)}/rd-ledger${month ? `?month=${encodeURIComponent(month)}` : ""}`);
    } catch (error) {
      if (error instanceof Error && ["研发台账尚未开放", "Not Found"].includes(error.message)) return null;
      throw error;
    }
  }

  async writeRD(companyId: string, endpoint: string, data: object, method: "POST" | "PUT" = "POST") {
    return this.request(`/companies/${encodeURIComponent(companyId)}/rd-ledger/${endpoint}`, {
      method, body: JSON.stringify(data),
    });
  }

  async importRDWorkbook(companyId: string, month: string, file: File, digest?: string): Promise<IPImportResult> {
    const form = new FormData();
    form.append("file", file);
    form.append("month", month);
    if (digest) form.append("confirmed_sha256", digest);
    return this.request<IPImportResult>(`/companies/${encodeURIComponent(companyId)}/rd-ledger/import`, {method: "POST", body: form});
  }

  async downloadRDWorkbook(companyId: string, target: "template" | "export", month: string) {
    return this.requestBlob(`/companies/${encodeURIComponent(companyId)}/rd-ledger/${target}?month=${encodeURIComponent(month)}`);
  }

  async getIPRegister(companyId: string): Promise<IPRegisterData | null> {
    try {
      return await this.request<IPRegisterData>(`/companies/${encodeURIComponent(companyId)}/ip-assets`);
    } catch (error) {
      if (error instanceof Error && ["知识产权台账尚未开放", "Not Found"].includes(error.message)) return null;
      throw error;
    }
  }

  async saveIPAsset(companyId: string, values: IPAssetData, edit?: {id: string; updated_at: string}) {
    const path = `/companies/${encodeURIComponent(companyId)}/ip-assets`;
    return this.request<{id: string}>(edit ? `${path}/${encodeURIComponent(edit.id)}` : path, {
      method: edit ? "PUT" : "POST",
      body: JSON.stringify(edit ? {...values, expected_updated_at: edit.updated_at} : values),
    });
  }

  async importIPWorkbook(companyId: string, file: File, digest?: string): Promise<IPImportResult> {
    const form = new FormData();
    form.append("file", file);
    if (digest) form.append("confirmed_sha256", digest);
    return this.request<IPImportResult>(`/companies/${encodeURIComponent(companyId)}/ip-assets/import`, {method: "POST", body: form});
  }

  async downloadIPWorkbook(companyId: string, version: "template" | "export") {
    return this.requestBlob(`/companies/${encodeURIComponent(companyId)}/ip-assets/${version}`);
  }

  async getQualificationEvidence(companyId: string, qualification: string, criterion: string) {
    const path = [companyId, "qualification-evidence", qualification, criterion].map(encodeURIComponent).join("/");
    return this.request<{links: QualificationEvidenceLink[]; options: QualificationEvidenceOption[]; can_review: boolean}>(`/companies/${path}`);
  }

  async proposeQualificationEvidence(companyId: string, qualification: string, criterion: string,
    option: QualificationEvidenceOption, expires: string | null, renew: boolean) {
    const path = [companyId, "qualification-evidence", qualification, criterion].map(encodeURIComponent).join("/");
    return this.request<QualificationEvidenceLink>(`/companies/${path}`, {
      method: "POST",
      body: JSON.stringify({
        kind: option.kind, reference_id: option.reference_id, candidate_id: option.candidate_id,
        valid_until: expires, renew,
      }),
    });
  }

  async reviewQualificationEvidence(companyId: string, linkId: string, status: "confirmed" | "rejected" | "revoked") {
    return this.request<QualificationEvidenceLink>(
      `/companies/${encodeURIComponent(companyId)}/qualification-evidence/${encodeURIComponent(linkId)}`,
      {method: "PATCH", body: JSON.stringify({status})},
    );
  }

  async getAnnualRoadmap(companyId: string): Promise<AnnualRoadmap | null> {
    try {
      return await this.request<AnnualRoadmap>(`/companies/${encodeURIComponent(companyId)}/annual-roadmap`);
    } catch (error) {
      if (error instanceof Error && error.message === 'Not found') return null;
      throw error;
    }
  }

  async getCompanyProfileVersions(companyId: string): Promise<CompanyProfileVersion[]> {
    return this.request<CompanyProfileVersion[]>(
      `/companies/${encodeURIComponent(companyId)}/profile/versions`,
    );
  }

  // Documents
  async getDocuments(): Promise<DocumentRecord[]> {
    return this.request<DocumentRecord[]>('/documents');
  }

  async presignDocumentUpload(data: {
    filename: string;
    content_type: string;
    company_id: string;
    size_bytes: number;
  }): Promise<{
    document: DocumentRecord;
    upload_url: string;
    method: string;
    expires_in: number;
    required_headers: Record<string, string>;
  }> {
    return this.request('/documents/presign-upload', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }

  async completeDocumentUpload(documentId: string): Promise<DocumentRecord> {
    return this.request<DocumentRecord>(
      `/documents/${encodeURIComponent(documentId)}/complete`,
      { method: 'POST', body: JSON.stringify({}) },
    );
  }

  async getDocument(documentId: string): Promise<DocumentDetail> {
    return this.request<DocumentDetail>(`/documents/${encodeURIComponent(documentId)}`);
  }

  async importDocumentUrl(companyId: string, url: string): Promise<DocumentDetail> {
    return this.request<DocumentDetail>('/documents/url', {
      method: 'POST',
      body: JSON.stringify({ company_id: companyId, url }),
    });
  }

  async ingestDocument(documentId: string, force: boolean = false): Promise<DocumentDetail> {
    return this.request<DocumentDetail>(`/documents/${encodeURIComponent(documentId)}/ingest`, {
      method: 'POST',
      body: JSON.stringify({ force }),
    });
  }

  async reviewDocumentFacts(
    documentId: string,
    decisions: Array<{
      candidate_id: string;
      decision: 'accept' | 'reject';
      value_json?: { value: unknown };
    }>,
  ): Promise<{ accepted: number; rejected: number; profile: CompanyProfile }> {
    return this.request(`/documents/${encodeURIComponent(documentId)}/facts/review`, {
      method: 'POST',
      body: JSON.stringify({ decisions }),
    });
  }

  async uploadDocument(companyId: string, file: File): Promise<DocumentRecord> {
    const presigned = await this.presignDocumentUpload({
      filename: file.name,
      content_type: file.type,
      company_id: companyId,
      size_bytes: file.size,
    });
    const upload = await fetch(presigned.upload_url, {
      method: presigned.method,
      headers: presigned.required_headers,
      body: file,
    });
    if (!upload.ok) throw new Error(`对象存储上传失败（HTTP ${upload.status}）`);
    const completed = await this.completeDocumentUpload(presigned.document.id);
    const detail = await this.ingestDocument(completed.id);
    return detail.document;
  }

  // Core workflow
  async getPolicyScans(companyId?: string): Promise<PolicyScan[]> {
    const query = companyId ? `?company_id=${encodeURIComponent(companyId)}` : '';
    return this.request<PolicyScan[]>(`/policy-scans${query}`);
  }

  async createPolicyScan(companyId: string, idempotencyKey: string): Promise<PolicyScan> {
    return this.request<PolicyScan>('/policy-scans', {
      method: 'POST',
      headers: { 'Idempotency-Key': idempotencyKey },
      body: JSON.stringify({ company_id: companyId }),
    });
  }

  async getOpportunities(filters?: {
    companyId?: string;
    scanId?: string;
  }): Promise<Opportunity[]> {
    const params = new URLSearchParams();
    if (filters?.companyId) params.set('company_id', filters.companyId);
    if (filters?.scanId) params.set('scan_id', filters.scanId);
    const query = params.size ? `?${params.toString()}` : '';
    return this.request<Opportunity[]>(`/opportunities${query}`);
  }

  async getOpportunity(opportunityId: string): Promise<Opportunity> {
    return this.request<Opportunity>(`/opportunities/${encodeURIComponent(opportunityId)}`);
  }

  async getOpportunityPolicyChanges(opportunityId: string): Promise<PolicyChange> {
    return this.request<PolicyChange>(`/opportunities/${encodeURIComponent(opportunityId)}/policy-changes`);
  }

  async getApplications(): Promise<ApplicationSummary[]> {
    return this.request<ApplicationSummary[]>('/applications');
  }

  async createApplication(data: {
    company_id: string;
    opportunity_id: string;
    title: string;
  }): Promise<ApplicationSummary> {
    return this.request<ApplicationSummary>('/applications', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }

  async getApplication(applicationId: string): Promise<ApplicationDetail> {
    return this.request<ApplicationDetail>(
      `/applications/${encodeURIComponent(applicationId)}`,
    );
  }

  async updateApplicationStatus(applicationId: string, status: string): Promise<ApplicationSummary> {
    return this.request<ApplicationSummary>(
      `/applications/${encodeURIComponent(applicationId)}/status`,
      { method: 'PATCH', body: JSON.stringify({ status }) },
    );
  }

  async updateRequirementStatus(
    applicationId: string,
    requirementId: string,
    status: string,
  ): Promise<void> {
    await this.request(
      `/applications/${encodeURIComponent(applicationId)}/requirements/${encodeURIComponent(requirementId)}`,
      { method: 'PATCH', body: JSON.stringify({ status }) },
    );
  }

  async linkApplicationDocument(applicationId: string, documentId: string, requirementId?: string): Promise<{ id: string; status: string }> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/documents`, {
      method: 'POST',
      body: JSON.stringify({ document_id: documentId, requirement_id: requirementId || null }),
    });
  }

  async addApplicationComment(applicationId: string, body: string, artifactId?: string, proposedSummary?: string, clientRequestId?: string): Promise<void> {
    await this.request(`/applications/${encodeURIComponent(applicationId)}/comments`, {
      method: 'POST', body: JSON.stringify({ body, artifact_id: artifactId, proposed_summary: proposedSummary, client_request_id: clientRequestId }),
    });
  }

  async decideSuggestion(applicationId: string, commentId: string, decision: 'accept' | 'reject'): Promise<void> {
    await this.request(`/applications/${encodeURIComponent(applicationId)}/comments/${encodeURIComponent(commentId)}/decision`, { method: 'POST', body: JSON.stringify({ decision }) });
  }

  async createEvidenceTasks(applicationId: string): Promise<{ created_requirement_ids: string[] }> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/evidence-tasks`, { method: 'POST' });
  }

  async runApplicationAction(applicationId: string, action: ApplicationAgentResponse['action'], input?: { question?: string; instruction?: string }): Promise<ApplicationAgentResponse> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/agent-actions`, {
      method: 'POST', body: JSON.stringify({ action, ...input }),
    });
  }

  async reviewApplicationArtifact(applicationId: string, artifactId: string, decision: 'approve' | 'reject', note?: string): Promise<ApplicationArtifact> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/artifacts/${encodeURIComponent(artifactId)}/review`, {
      method: 'POST', body: JSON.stringify({ decision, note: note || null }),
    });
  }

  async editApplicationArtifact(applicationId: string, artifactId: string, executiveSummary: string): Promise<ApplicationArtifact> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/artifacts/${encodeURIComponent(artifactId)}/edit`, {
      method: 'POST', body: JSON.stringify({ executive_summary: executiveSummary }),
    });
  }

  async getApplicationOutcome(applicationId: string, signal?: AbortSignal) {
    try {
      const board = await this.request<OutcomeBoard>(`/applications/${encodeURIComponent(applicationId)}/outcome`, {signal, cache:"no-store"});
      if (!Array.isArray(board?.history) || !Array.isArray(board?.documents)) {
        throw new Error("暂时无法读取申报结果，请重试。");
      }
      return board;
    } catch (error) {
      if (error instanceof Error && ["申报结果尚未开放", "Not Found"].includes(error.message)) return null;
      throw error;
    }
  }

  async saveApplicationOutcome(applicationId: string, data: OutcomeInput) {
    return this.request<OutcomeRecord>(`/applications/${encodeURIComponent(applicationId)}/outcome`, {
      method:"PUT", body:JSON.stringify(data),
    });
  }

  async outcomeEvaluationConsent(applicationId: string, revision: number, allowed: boolean) {
    return this.request<OutcomeRecord>(`/applications/${encodeURIComponent(applicationId)}/outcome/evaluation-consent`, {
      method:"PUT", body:JSON.stringify({revision, allowed}),
    });
  }

  async getMaterialPack(applicationId: string, signal: AbortSignal): Promise<MaterialPackPreview> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/material-pack`, {signal, cache: 'no-store'});
  }

  async getMaterialPackDraft(applicationId: string, signal: AbortSignal): Promise<MaterialPackDraftBoard> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/material-pack/draft`, {signal, cache: 'no-store'});
  }

  async generateMaterialPack(applicationId: string, projectId: string): Promise<MaterialPackArtifact> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/material-pack`, {
      method: 'POST', body: JSON.stringify({project_id: projectId}),
    });
  }

  async signMaterialPack(applicationId: string, artifact: MaterialPackArtifact): Promise<MaterialPackArtifact> {
    return this.request(`/applications/${encodeURIComponent(applicationId)}/material-pack/${artifact.id}/sign`, {
      method: 'POST', body: JSON.stringify({confirmed: true, checksum_sha256: artifact.checksum_sha256}),
    });
  }

  async downloadMaterialPack(applicationId: string, artifactId: string): Promise<Blob> {
    return this.requestBlob(`/applications/${encodeURIComponent(applicationId)}/material-pack/${artifactId}/download`);
  }

  async getRDStatement(applicationId: string): Promise<RDStatementBoard | null> {
    try {
      const board = await this.request<RDStatementBoard>(`/applications/${encodeURIComponent(applicationId)}/rd-statement`);
      if (!Array.isArray(board?.projects)) {
        throw new Error("暂时无法读取研发工作稿，请重试。");
      }
      return board;
    } catch (error) {
      if (error instanceof Error && ["研发工作稿尚未开放", "Not Found"].includes(error.message)) return null;
      throw error;
    }
  }

  async generateRDStatement(applicationId: string, projectId: string) {
    return this.request<RDStatement>(`/applications/${applicationId}/rd-statement`, {
      method: "POST", body: JSON.stringify({ project_id: projectId }),
    });
  }

  async signRDStatement(applicationId: string, artifactId: string) {
    return this.request<RDStatement>(`/applications/${applicationId}/rd-statement/${artifactId}/sign`, {
      method: "POST", body: JSON.stringify({ confirmed: true }),
    });
  }

  async downloadRDStatement(applicationId: string, artifactId: string, deliverable: boolean) {
    const kind = deliverable ? "deliverable" : "draft";
    return this.requestBlob(`/applications/${applicationId}/rd-statement/${artifactId}/download?kind=${kind}`);
  }

  async downloadApplicationArtifact(applicationId: string, artifactId: string, format: 'docx' | 'pdf' | 'xlsx' | 'json'): Promise<Blob> {
    return this.requestBlob(`/applications/${encodeURIComponent(applicationId)}/artifacts/${encodeURIComponent(artifactId)}/download?format=${format}`);
  }

  // Policies
  async searchPolicyEvidence(query: string, level = '') {
    const params = new URLSearchParams({ q: query, limit: '20' });
    if (level) params.set('level', level);
    return this.request<{ hits: EvidenceHit[] }>(`/policies/evidence-search?${params}`);
  }

  async getPolicyVersion(policyId: string, versionId: string) {
    return this.request<{ content: string; title: string; content_sha256: string }>(
      `/policies/${encodeURIComponent(policyId)}/versions/${encodeURIComponent(versionId)}`);
  }

  async getPolicies(): Promise<Policy[]> {
    return this.request<Policy[]>('/policies');
  }

  async searchPolicies(query: string, limit: number = 5): Promise<Policy[]> {
    const formData = new FormData();
    formData.append('query', query);
    formData.append('limit', limit.toString());

    const headers: Record<string, string> = {};
    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }

    const response = await fetch(`${API_BASE}/policies/search`, {
      method: 'POST',
      headers,
      body: formData,
    });

    if (!response.ok) {
      throw new Error('政策搜索失败');
    }

    return response.json();
  }

  // Reports
  async generateReport(companyId: string, query: string): Promise<Report> {
    const formData = new FormData();
    formData.append('company_id', companyId);
    formData.append('query', query);

    const headers: Record<string, string> = {};
    if (this.token) {
      headers['Authorization'] = `Bearer ${this.token}`;
    }

    const response = await fetch(`${API_BASE}/reports/generate`, {
      method: 'POST',
      headers,
      body: formData,
    });

    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '报告生成失败' }));
      throw new Error(apiErrorMessage(error.detail, '报告生成失败'));
    }

    return response.json();
  }

  // Orders
  async getCheckoutState(id: string): Promise<{order:Order; provider:string|null; can_continue:boolean; reason:string|null}> {
    return this.request(`/orders/${encodeURIComponent(id)}/checkout`);
  }

  async getOrderByNumber(orderNo: string): Promise<Order> {
    return this.request<Order>(`/orders/by-no/${encodeURIComponent(orderNo)}`);
  }

  async getOrders(): Promise<Order[]> {
    return this.request<Order[]>('/orders');
  }

  async getPlans(): Promise<PlanCatalogItem[]> {
    const result = await this.request<{ items: PlanCatalogItem[] }>('/billing/plans');
    return result.items;
  }

  async getAnnualSubscriptionMetrics(): Promise<AnnualSubscriptionMetrics> {
    return this.request<AnnualSubscriptionMetrics>('/admin/subscription-metrics');
  }

  async getAnnualBilling(): Promise<AnnualBilling> {
    return this.request<AnnualBilling>('/billing/annual');
  }

  async createAnnualOrder(companyId: string, requestId: string): Promise<Order> {
    return this.request<Order>('/billing/annual/orders', {
      method: 'POST', body: JSON.stringify({company_id: companyId, request_id: requestId}),
    });
  }

  async openAnnualAlipay(orderId: string): Promise<{url: string}> {
    return this.request<{url: string}>(`/payments/alipay/page-pay?order_id=${encodeURIComponent(orderId)}`, {method: 'POST'});
  }

  async getBillingOverview(): Promise<BillingOverview> {
    return this.request<BillingOverview>('/billing/overview');
  }

  async getEnterpriseSettings(): Promise<EnterpriseSettings> {
    const [keys, retention, exports, deletion, flags] = await Promise.all([
      this.request<{ items: EnterpriseSettings['apiKeys'] }>('/enterprise/api-keys'),
      this.request<EnterpriseSettings['retention']>('/enterprise/retention'),
      this.request<{ items: EnterpriseSettings['exports'] }>('/enterprise/exports'),
      this.request<EnterpriseSettings['deletion']>('/enterprise/deletion-request'),
      this.request<{ flags: Record<string, boolean> }>('/enterprise/feature-flags'),
    ]);
    return { apiKeys: keys.items, retention, exports: exports.items, deletion, flags: flags.flags };
  }

  async createApiKey(name: string, scopes: string[]): Promise<{ secret: string }> {
    return this.request('/enterprise/api-keys', {
      method: 'POST',
      body: JSON.stringify({ name, scopes }),
    });
  }

  async revokeApiKey(keyId: string): Promise<void> {
    await this.request(`/enterprise/api-keys/${encodeURIComponent(keyId)}/revoke`, { method: 'POST' });
  }

  async createWorkspaceExport(): Promise<{ id: string }> {
    return this.request('/enterprise/exports', { method: 'POST' });
  }

  async downloadWorkspaceExport(jobId: string): Promise<Blob> {
    return this.requestBlob(`/enterprise/exports/${encodeURIComponent(jobId)}/download`);
  }

  async scheduleWorkspaceDeletion(reason?: string): Promise<{ id: string }> {
    return this.request('/enterprise/deletion-request', {
      method: 'POST',
      body: JSON.stringify({ reason: reason || null }),
    });
  }

  async cancelWorkspaceDeletion(requestId: string): Promise<void> {
    await this.request(`/enterprise/deletion-request/${encodeURIComponent(requestId)}/cancel`, { method: 'POST' });
  }

  async submitFeedback(category: string, message: string, clientRequestId?: string): Promise<{ id: string; status: string }> {
    return this.request('/feedback', {
      method: 'POST',
      body: JSON.stringify({ category, message, route: typeof window !== 'undefined' ? window.location.pathname : null, ...(clientRequestId ? { client_request_id: clientRequestId } : {}) }),
      signal: AbortSignal.timeout(15_000),
    });
  }

  async getMyFeedback(): Promise<FeedbackItem[]> {
    return this.request<FeedbackItem[]>('/feedback', { signal: AbortSignal.timeout(15_000) });
  }

  async getProducts(): Promise<ProductCatalogItem[]> {
    return this.request<ProductCatalogItem[]>('/products');
  }

  async getEntitlements(): Promise<Entitlement[]> {
    return this.request<Entitlement[]>('/entitlements');
  }

  async createOrder(data: {
    product_code: string;
    resource_id: string;
    client_request_id?: string;
  }): Promise<Order> {
    return this.request<Order>('/orders', {
      method: 'POST',
      body: JSON.stringify(data),
    });
  }

  async createCheckout(orderId: string): Promise<{ url: string }> {
    return this.request<{ url: string }>(
      `/payments/checkout?order_id=${encodeURIComponent(orderId)}`,
      {
        method: 'POST',
      },
    );
  }

  // WeChat Pay Native: returns a code_url to render as a QR, plus the merchant
  // order number used for active-query compensation.
  async createWechatNativeOrder(orderId: string): Promise<{ code_url: string; out_trade_no: string; amount_fen: number; expires_at: string }> {
    return this.request<{ code_url: string; out_trade_no: string; amount_fen: number; expires_at: string }>(
      `/payments/wechat/native?order_id=${encodeURIComponent(orderId)}`,
      { method: 'POST' },
    );
  }

  async queryAlipayOrder(orderId: string): Promise<{status: string; queried: boolean}> {
    return this.request(`/payments/alipay/query?order_id=${encodeURIComponent(orderId)}`, {method: 'POST'});
  }

  async queryWechatOrder(orderId: string): Promise<{ status: string; queried: boolean; trade_state?: string }> {
    return this.request<{ status: string; queried: boolean; trade_state?: string }>(
      `/payments/wechat/query?order_id=${encodeURIComponent(orderId)}`,
      { method: 'POST' },
    );
  }

  // Demo: Match Report (with multi-model)
  async matchReport(companyId: string, provider: string = 'qwen'): Promise<{
    company_name: string;
    total_matches: number;
    preview: Record<string, unknown>[];
    full: Record<string, unknown>[];
    ai_summary: string;
    provider_used: string;
  }> {
    return this.request('/reports/match', {
      method: 'POST',
      body: JSON.stringify({ company_id: companyId, provider }),
    });
  }

  // Authorized report download
  async downloadReport(companyId: string, orderId?: string): Promise<Blob> {
    return this.requestBlob(`/reports/${companyId}/download${orderId ? `?order_id=${encodeURIComponent(orderId)}` : ""}`);
  }

  // Tasks
  async getTasks(): Promise<TaskSummary[]> {
    return this.request<TaskSummary[]>('/tasks');
  }

  async completeQualificationEvidence(taskId: string) {
    return this.request<{task_id: string; status: string}>(`/tasks/${encodeURIComponent(taskId)}/complete-qualification-evidence`, {method: "POST"});
  }

  async getTask(taskId: string): Promise<TaskDetail> {
    return this.request<TaskDetail>(`/tasks/${encodeURIComponent(taskId)}`);
  }

  // Agent operations
  async getAgents(): Promise<AgentDefinitionSummary[]> {
    return this.request<AgentDefinitionSummary[]>('/agents');
  }

  async getAgentRuns(limit: number = 50): Promise<AgentRunSummary[]> {
    return this.request<AgentRunSummary[]>(`/agent-runs?limit=${limit}`);
  }

  async getAgentRun(runId: string): Promise<AgentRunDetail> {
    return this.request<AgentRunDetail>(`/agent-runs/${encodeURIComponent(runId)}`);
  }

  async getNextActions(taskId: string): Promise<NextAction[]> {
    const result = await this.request<{ actions: NextAction[] }>(
      `/tasks/${encodeURIComponent(taskId)}/next-actions`,
    );
    return result.actions;
  }

  async downloadTask(taskId: string): Promise<Blob> {
    return this.requestBlob(`/tasks/${encodeURIComponent(taskId)}/download`);
  }

  async acceptTask(taskId: string): Promise<void> {
    await this.request(`/tasks/${encodeURIComponent(taskId)}/accept`, { method: 'POST' });
  }

  async requestTaskRevision(taskId: string, deliverableId: string, request: string): Promise<void> {
    await this.request(`/tasks/${encodeURIComponent(taskId)}/revision`, {
      method: 'POST',
      body: JSON.stringify({ deliverable_id: deliverableId, request }),
    });
  }

  // Analytics: Stats (data flywheel)
  async getStats(): Promise<{
    period: string;
    total_events: number;
    searches: number;
    reports_generated: number;
    payments: number;
    downloads: number;
    provider_usage: Record<string, number>;
    available_models: Record<string, string>;
  }> {
    return this.request('/analytics/stats');
  }

  // Public investor demo. The API exposes only published synthetic tenants.
  async getDemoScenarios(): Promise<DemoScenarioList> {
    return this.request<DemoScenarioList>('/demo/scenarios');
  }

  async getDemoScenario(key: string): Promise<DemoScenarioDetail> {
    return this.request<DemoScenarioDetail>(`/demo/scenarios/${encodeURIComponent(key)}`);
  }

  async downloadDemoArtifact(
    key: string,
    artifactId: string,
    format: 'docx' | 'pdf' | 'xlsx' | 'json',
  ): Promise<Blob> {
    return this.requestBlob(
      `/demo/scenarios/${encodeURIComponent(key)}/artifacts/${encodeURIComponent(artifactId)}/download?format=${format}`,
    );
  }

  // Health
  async health(): Promise<{ status: string; version: string }> {
    const response = await fetch(`${API_BASE.replace('/api/v1', '')}/health`);
    return response.json();
  }

  // ── Funding OS: notifications ──────────────────────────────────────
  async getNotifications(unreadOnly = false): Promise<NotificationItem[]> {
    return this.request<NotificationItem[]>(
      `/notifications?unread_only=${unreadOnly ? 'true' : 'false'}`,
    );
  }

  async getUnreadNotificationCount(): Promise<{ unread: number }> {
    return this.request<{ unread: number }>('/notifications/unread-count');
  }

  async markNotificationRead(id: string): Promise<NotificationItem> {
    return this.request<NotificationItem>(
      `/notifications/${encodeURIComponent(id)}/read`,
      { method: 'POST' },
    );
  }

  async markAllNotificationsRead(): Promise<{ updated: number }> {
    return this.request<{ updated: number }>('/notifications/read-all', { method: 'POST' });
  }

  async scanDeadlineNotifications(): Promise<{ created: number }> {
    return this.request<{ created: number }>('/notifications/scan', { method: 'POST' });
  }

  // ── Funding OS: AI consultant ──────────────────────────────────────
  async askConsultant(companyId: string, question: string): Promise<ConsultantAnswer> {
    return this.request<ConsultantAnswer>('/consultant/ask', {
      method: 'POST',
      body: JSON.stringify({ company_id: companyId, question }),
    });
  }

  // ── Funding OS: command center summary ─────────────────────────────
  async getFundingSummary(companyId?: string): Promise<FundingSummary> {
    const query = companyId ? `?company_id=${encodeURIComponent(companyId)}` : '';
    return this.request<FundingSummary>(`/funding/summary${query}`);
  }

  // ── Funding OS: milestones ─────────────────────────────────────────
  async listMilestones(applicationId: string): Promise<MilestoneItem[]> {
    return this.request<MilestoneItem[]>(
      `/applications/${encodeURIComponent(applicationId)}/milestones`,
    );
  }

  async createMilestone(
    applicationId: string,
    body: { title: string; description?: string; kind?: string; due_at?: string | null },
  ): Promise<MilestoneItem> {
    return this.request<MilestoneItem>(
      `/applications/${encodeURIComponent(applicationId)}/milestones`,
      { method: 'POST', body: JSON.stringify(body) },
    );
  }

  async updateMilestone(
    id: string,
    body: { status?: string; title?: string; due_at?: string | null; completion_note?: string | null },
  ): Promise<MilestoneItem> {
    return this.request<MilestoneItem>(`/milestones/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify(body),
    });
  }

  async deleteMilestone(id: string): Promise<void> {
    await this.request<void>(`/milestones/${encodeURIComponent(id)}`, { method: 'DELETE' });
  }

  // ── Team ───────────────────────────────────────────────────────────
  async getUsers(): Promise<TeamMember[]> {
    return this.request<TeamMember[]>('/users');
  }

  // ── 发票（数电票人工闭环）─────────────────────────────────────────
  async getInvoices(): Promise<InvoiceItem[]> {
    return this.request<InvoiceItem[]>('/invoices');
  }

  async createInvoice(data: { order_id: string; title: string; tax_number: string; invoice_type?: string }): Promise<InvoiceItem> {
    return this.request<InvoiceItem>('/invoices', { method: 'POST', body: JSON.stringify(data) });
  }

  async downloadInvoiceVoucher(invoiceId: string): Promise<Blob> {
    return this.requestBlob(`/invoices/${encodeURIComponent(invoiceId)}/voucher`);
  }

  async getAdminInvoices(status?: string): Promise<AdminInvoicePage> {
    const query = status ? `?status=${encodeURIComponent(status)}` : '';
    return this.request<AdminInvoicePage>(`/admin/invoices${query}`);
  }

  async issueInvoice(invoiceId: string, file: File, note?: string): Promise<{ status: string }> {
    const form = new FormData();
    form.append('file', file);
    if (note) form.append('note', note);
    const headers: Record<string, string> = {};
    if (this.token) headers.Authorization = `Bearer ${this.token}`;
    const response = await fetch(`${API_BASE}/admin/invoices/${encodeURIComponent(invoiceId)}/issue`, {
      method: 'POST',
      headers,
      body: form,
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: '开具失败' }));
      throw new Error(typeof error.detail === 'string' ? error.detail : '开具失败');
    }
    return response.json();
  }

  async rejectInvoice(invoiceId: string, reason: string): Promise<{ status: string }> {
    return this.request(`/admin/invoices/${encodeURIComponent(invoiceId)}/reject`, {
      method: 'POST',
      body: JSON.stringify({ reason }),
    });
  }

  async createUser(body: {
    email: string;
    full_name: string;
    password: string;
  }): Promise<TeamMember> {
    return this.request<TeamMember>('/users', { method: 'POST', body: JSON.stringify(body) });
  }
}

export const api = new ApiClient();
export default api;

export interface EvidenceHit {
  policy_id: string; version_id: string; chunk_id: string; title: string;
  snippet: string; version_no: number; char_start: number; char_end: number;
  jurisdiction: string | null; issuing_authority: string | null;
  published_at: string | null; deadline: string | null; expires_at: string | null;
  source_url: string | null; review_state: string; metadata_gaps: string[];
}
