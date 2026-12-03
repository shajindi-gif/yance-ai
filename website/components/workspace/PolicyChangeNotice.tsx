"use client";

import { useEffect, useState } from "react";
import { InlineAlert } from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, { type PolicyChange } from "@/lib/api";

/** Shown only when the policy behind this opportunity has a newer version than the one matched. */
export default function PolicyChangeNotice({ opportunityId }: { opportunityId: string }) {
  const [change, setChange] = useState<PolicyChange | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .getOpportunityPolicyChanges(opportunityId)
      .then((data) => {
        if (!cancelled) setChange(data);
      })
      .catch(() => {
        // Older API builds have no such endpoint; the notice is optional.
      });
    return () => {
      cancelled = true;
    };
  }, [opportunityId]);

  if (!change?.changed || !change.diff) return null;
  const { diff } = change;

  return (
    <section className={content.section} aria-labelledby="policy-change-title">
      <div className={content.card}>
        <h2 id="policy-change-title">政策已更新</h2>
        <InlineAlert tone="info">
          这条政策在匹配之后更新到第 {change.latest_version} 版，本页的资格判断基于第 {change.tracked_version} 版。
          建议重新扫描后再决定是否申报；以发布部门原文为准。
        </InlineAlert>
        {diff.fields.length > 0 && (
          <dl className={flow.definitionList}>
            {diff.fields.map((field) => (
              <div key={field.field}>
                <dt>{field.label}</dt>
                <dd>{field.old || "未写明"} → {field.new || "未写明"}</dd>
              </div>
            ))}
          </dl>
        )}
        <details>
          <summary className={content.meta}>
            查看文字变化（新增 {diff.added.length} 句，删除 {diff.removed.length} 句{diff.truncated ? "，只列出前 20 句" : ""}）
          </summary>
          {diff.removed.map((sentence, index) => (
            <blockquote className={`${flow.evidenceQuote} ${flow.diffRemoved}`} key={`r${index}`}>
              <p><span className={content.meta}>删除：</span>{sentence}</p>
            </blockquote>
          ))}
          {diff.added.map((sentence, index) => (
            <blockquote className={flow.evidenceQuote} key={`a${index}`}>
              <p><span className={content.meta}>新增：</span>{sentence}</p>
            </blockquote>
          ))}
        </details>
        {change.source_url && (
          <p className={content.meta}>
            <a className={flow.link} href={change.source_url} target="_blank" rel="noreferrer">打开最新原文</a>
          </p>
        )}
      </div>
    </section>
  );
}
