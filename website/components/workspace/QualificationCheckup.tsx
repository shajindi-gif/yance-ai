"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { InlineAlert } from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, { type CheckupStatus, type QualificationCheckup as Checkup } from "@/lib/api";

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
};

type State =
  | { phase: "loading" }
  | { phase: "hidden" }
  | { phase: "error"; message: string }
  | { phase: "ready"; data: Checkup };

/** Free qualification self-check. Hidden entirely when the feature is off. */
export default function QualificationCheckup({ companyId, refreshKey }: { companyId: string; refreshKey: number }) {
  const [state, setState] = useState<State>({ phase: "loading" });

  useEffect(() => {
    let cancelled = false;
    api
      .getQualificationCheckup(companyId)
      .then((data) => {
        if (!cancelled) setState(data ? { phase: "ready", data } : { phase: "hidden" });
      })
      .catch((error: unknown) => {
        if (!cancelled) setState({ phase: "error", message: error instanceof Error ? error.message : "资质体检暂不可用" });
      });
    return () => {
      cancelled = true;
    };
  }, [companyId, refreshKey]);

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
                  {qualification.held && <Badge tone="success">已持有</Badge>}
                  {qualification.estimated_expiry && <Badge tone="info">预计 {qualification.estimated_expiry} 到期</Badge>}
                </div>
              </div>
              {SOURCE_NOTE[qualification.source_status] && (
                <p className={content.cardIntro}>{SOURCE_NOTE[qualification.source_status]}</p>
              )}
              <div className={flow.criteriaList}>
                {qualification.criteria.map((criterion) => (
                  <div className={flow.criterion} key={criterion.key}>
                    <div>
                      <strong>{criterion.name}</strong>
                      <p>{criterion.reason}</p>
                      {criterion.source && (
                        <details>
                          <summary className={content.meta}>查看政策原文</summary>
                          <blockquote className={flow.evidenceQuote}><p>{criterion.source.quote}</p></blockquote>
                        </details>
                      )}
                    </div>
                    <div className={flow.inlineMeta}>
                      <Badge tone={STATUS[criterion.status].tone}>{STATUS[criterion.status].label}</Badge>
                    </div>
                  </div>
                ))}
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
