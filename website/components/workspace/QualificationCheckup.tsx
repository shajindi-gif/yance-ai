"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { ButtonLink } from "@/components/ui/ButtonLink";
import { Badge } from "@/components/ui/Badge";
import { InlineAlert } from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import { IP_ACQUISITION, IP_KIND } from "./IPRegister";
import QualificationEvidence, { EVIDENCE_STATUS } from "./QualificationEvidence";
import api, { type CheckupStatus, type EvidenceLinkStatus, type QualificationCheckup as Checkup } from "@/lib/api";

const STATUS: Record<CheckupStatus, { label: string; tone: "success" | "danger" | "warning" | "info" | "neutral" }> = {
  met: { label: "已满足", tone: "success" },
  gap: { label: "有差距", tone: "danger" },
  missing_info: { label: "缺信息", tone: "warning" },
  needs_review: { label: "需人工判断", tone: "info" },
  source_unverified: { label: "原文未核验", tone: "neutral" },
};

const SOURCE_NOTE: Record<string, string> = {
  policy_not_found: "政策库中尚未收录这份认定办法的原文，本项暂不判断。",
  integrity_failed: "政策原文校验未通过，本项暂不判断。",
  policy_inactive: "当前政策版本未生效或已失效，本项暂不判断。",
  policy_superseded: "旧版认定规则已被替代，请核对主管部门当年通知。",
  source_conflict: "政策库中有多个不同的候选原文，本项等待复核。",
};

type State =
  | { phase: "loading" }
  | { phase: "hidden" }
  | { phase: "error"; message: string }
  | { phase: "ready"; data: Checkup };

/** Free qualification self-check. Hidden entirely when the feature is off. */
export default function QualificationCheckup({ companyId, refreshKey, onReadiness }: {
  companyId: string; refreshKey: number; onReadiness: (enabled: boolean) => void;
}) {
  const [state, setState] = useState<State>({ phase: "loading" });
  const [tasks, setTasks] = useState<Record<string, string>>({});
  const [taskError, setTaskError] = useState("");
  const [busy, setBusy] = useState("");
  const taskRequest = useRef(false);
  const [openEvidence, setOpenEvidence] = useState("");
  const [evidenceStatuses, setEvidenceStatuses] = useState<Record<string, EvidenceLinkStatus>>({});

  useEffect(() => {
    let cancelled = false;
    api
      .getQualificationCheckup(companyId)
      .then((data) => {
        if (!cancelled) {
          setState(data ? { phase: "ready", data } : { phase: "hidden" });
          onReadiness(data?.readiness_enabled === true);
          setEvidenceStatuses({});
        }
      })
      .catch((error: unknown) => {
        if (!cancelled) setState({ phase: "error", message: error instanceof Error ? error.message : "资质体检暂不可用" });
      });
    return () => {
      cancelled = true;
    };
  }, [companyId, refreshKey, onReadiness]);

  async function createTask(qualification: string, criterion: string, key: string) {
    if (taskRequest.current) return;
    taskRequest.current = true;
    setBusy(key);
    setTaskError("");
    try {
      const result = await api.createQualificationEvidenceTask(companyId, qualification, criterion);
      setTasks(current => ({...current, [key]: result.task_id}));
    } catch (error) {
      setTaskError(error instanceof Error ? error.message : "暂时无法创建补证任务，可以重试。");
    } finally {
      taskRequest.current = false;
      setBusy("");
    }
  }

  if (state.phase === "hidden" || state.phase === "loading") return null;

  return (
    <section className={content.section} aria-labelledby="qualification-checkup-title">
      <div className={content.sectionHeading}>
        <h2 id="qualification-checkup-title">资质体检（免费）</h2>
      </div>
      {state.phase === "error" ? (
        <InlineAlert>{state.message}</InlineAlert>
      ) : (
        <div className={content.stack}>
          <InlineAlert tone="info">{state.data.disclaimer}</InlineAlert>
          {taskError && <InlineAlert>{taskError}</InlineAlert>}
          {state.data.qualifications.map((qualification) => (
            <article className={content.card} key={qualification.key}>
              <div className={content.cardHeader}>
                <div>
                  <h3>{qualification.name}</h3>
                  <p className={content.meta}>
                    依据：{qualification.policy?.source_url ? (
                      <a className={flow.link} href={qualification.policy.source_url} target="_blank" rel="noreferrer">
                        {qualification.policy.title}
                      </a>
                    ) : (
                      qualification.policy?.title ?? qualification.reference
                    )}
                  </p>
                </div>
                <div className={flow.inlineMeta}>
                  {qualification.review_status === "draft" && qualification.readiness && <Badge tone="warning">未经专家复核</Badge>}
                  {qualification.held && <Badge tone="success">已持有</Badge>}
                  {qualification.estimated_expiry && <Badge tone="info">预计 {qualification.estimated_expiry} 到期</Badge>}
                </div>
              </div>
              {SOURCE_NOTE[qualification.source_status] && (
                <p className={content.cardIntro}>{SOURCE_NOTE[qualification.source_status]}</p>
              )}
              {qualification.readiness && <p className={content.cardIntro}>
                已满足 {qualification.readiness.met} 项 · 可判断 {qualification.readiness.assessable} 项 · 缺信息 {qualification.readiness.missing_info} 项 · 需人工判断 {qualification.readiness.needs_review} 项 · 原文未核验 {qualification.readiness.source_unverified} 项
                <br />可判断包含已满足和有差距的分项。
              </p>}
              <div className={flow.criteriaList}>
                {qualification.criteria.map((criterion) => {
                  const taskKey = `${companyId}:${qualification.key}:${criterion.key}`;
                  const eligibleForTask = state.data.can_create_evidence_tasks && criterion.source &&
                    (criterion.status === "gap" || criterion.status === "missing_info");
                  return (
                  <div className={flow.criterion} key={criterion.key}>
                    <div>
                      <strong>{criterion.name}</strong>
                      <p>{criterion.reason}</p>
                      {criterion.ip_register && <details>
                        <summary>知识产权台账 · {criterion.ip_register.total} 条有效记录</summary>
                        {criterion.ip_register.items.map(item => <div key={item.id}>
                          <p>{item.title} · {IP_KIND[item.kind]} · {item.acquisition ? IP_ACQUISITION[item.acquisition] : "取得方式待补充"}</p>
                          <p>关联产品 {item.products.length ? item.products.join("、") : "待补充"}</p>
                          {item.source_document_id && <a className={flow.link}
                            href={`/documents?document=${encodeURIComponent(item.source_document_id)}`}>查看证书文件</a>}
                        </div>)}
                        {criterion.ip_register.total > criterion.ip_register.items.length && <p>更多记录见知识产权台账。</p>}
                      </details>}
                      {criterion.source && (
                        <details>
                          <summary className={content.meta}>查看政策原文</summary>
                          <blockquote className={flow.evidenceQuote}><p>{criterion.source.quote}</p></blockquote>
                        </details>
                      )}
                      {state.data.evidence_library_enabled && (
                        <details open={openEvidence === taskKey} onToggle={event => {
                          const open = event.currentTarget.open;
                          setOpenEvidence(value => open ? taskKey : value === taskKey ? "" : value);
                        }}>
                          <summary>{EVIDENCE_STATUS[evidenceStatuses[taskKey] ?? criterion.evidence_status ?? "missing"]} · 管理企业证据</summary>
                          {openEvidence === taskKey && <QualificationEvidence key={taskKey} companyId={companyId}
                            qualification={qualification.key} criterion={criterion.key}
                            onStatus={status => setEvidenceStatuses(current => ({...current, [taskKey]: status}))} />}
                        </details>
                      )}
                    </div>
                    <div className={flow.inlineMeta}>
                      <Badge tone={STATUS[criterion.status].tone}>{STATUS[criterion.status].label}</Badge>
                      {qualification.review_status === "expert_reviewed" && criterion.review_status === "draft" && <Badge tone="warning">分项待复核</Badge>}
                      {tasks[taskKey] ? (
                        <ButtonLink href={`/tasks/${encodeURIComponent(tasks[taskKey])}`} variant="secondary">查看补证任务</ButtonLink>
                      ) : eligibleForTask && (
                        <Button type="button" variant="secondary" disabled={!!busy}
                          onClick={() => void createTask(qualification.key, criterion.key, taskKey)}>
                          {busy === taskKey ? "正在创建…" : "创建补证任务"}
                        </Button>
                      )}
                    </div>
                  </div>
                  );
                })}
              </div>
              {qualification.notes.map((note) => (
                <p className={content.meta} key={note}>{note}</p>
              ))}
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
