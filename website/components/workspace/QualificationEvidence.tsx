"use client";

import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, { type EvidenceLinkStatus, type QualificationEvidenceLink, type QualificationEvidenceOption } from "@/lib/api";

export const EVIDENCE_STATUS: Record<EvidenceLinkStatus, string> = {
  missing: "缺企业证据", suggested: "证据待确认", confirmed: "证据已确认",
  rejected: "关联已拒绝", revoked: "关联已撤回", expired: "证据已到期", invalid: "证据已失效",
};

export default function QualificationEvidence({ companyId, qualification, criterion, onStatus }: {
  companyId: string; qualification: string; criterion: string; onStatus: (status: EvidenceLinkStatus) => void;
}) {
  const [data, setData] = useState<{links: QualificationEvidenceLink[]; options: QualificationEvidenceOption[]; can_review: boolean}>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [choice, setChoice] = useState("");
  const [expiry, setExpiry] = useState("");
  const [renew, setRenew] = useState(false);
  const requestPending = useRef(false);

  useEffect(() => {
    let active = true;
    api.getQualificationEvidence(companyId, qualification, criterion).then(
      result => { if (active) setData(result); },
      failure => { if (active) setError(failure instanceof Error ? failure.message : "暂时无法读取企业证据。"); },
    );
    return () => { active = false; };
  }, [companyId, qualification, criterion, revision]);

  const selected = data?.options.find(option => (option.candidate_id || option.reference_id) === choice);
  async function save(operation: () => Promise<QualificationEvidenceLink>) {
    if (requestPending.current) return;
    requestPending.current = true;
    setBusy(true);
    setError("");
    try {
      const link = await operation();
      const links = [link, ...(data?.links ?? []).filter(other => other.id !== link.id)];
      setData(current => current ? {...current, links} : current);
      onStatus((["confirmed", "suggested", "expired", "invalid"] as const).find(
        status => links.some(item => item.status === status),
      ) ?? "missing");
      setChoice("");
      setExpiry("");
      setRenew(false);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "保存失败，请重试。");
    } finally {
      requestPending.current = false;
      setBusy(false);
    }
  }

  return <div className={content.stack}>
    {error && <div>
      <InlineAlert>{error}</InlineAlert>
      <Button type="button" variant="secondary" disabled={busy} onClick={() => {
        setError("");
        setRevision(value => value + 1);
      }}>重新读取证据</Button>
    </div>}
    {!data && !error && <p role="status">正在读取企业证据…</p>}
    {data && <>
      {!data.links.length && <p className={content.meta}>还没有关联的企业证据。</p>}
      {data.links.map(link => <article key={link.id} className={content.card}>
        <strong>{link.label}</strong>
        <div className={flow.inlineMeta}>
          <Badge tone={link.status === "confirmed" ? "success" : "neutral"}>{EVIDENCE_STATUS[link.status]}</Badge>
          <span>{link.origin === "user_asserted" ? "企业自报事实" : link.locator.page ? `第 ${link.locator.page} 页` : "未定位页码"}</span>
          {link.valid_until && <span>有效期至 {link.valid_until}</span>}
        </div>
        {link.invalid_reason && <p className={content.meta}>{link.invalid_reason === "document_unavailable"
          ? "源文件已失效或解析版本已变更。" : "该事实已被企业资料的新版本替换。"}</p>}
        {link.excerpt && <details><summary>查看已定位原文</summary><blockquote className={flow.evidenceQuote}>{link.excerpt}</blockquote></details>}
        {link.document_id && <a className={flow.link} href={`/documents?document=${encodeURIComponent(link.document_id)}`}>查看企业文件</a>}
        {data.can_review && <div className={flow.inlineMeta}>
          {link.status === "suggested" && <Button type="button" disabled={busy}
            onClick={() => void save(() => api.reviewQualificationEvidence(companyId, link.id, "confirmed"))}>确认关联</Button>}
          {link.review_status === "suggested" && <Button type="button" variant="secondary" disabled={busy}
            onClick={() => void save(() => api.reviewQualificationEvidence(companyId, link.id, "rejected"))}>拒绝关联</Button>}
          {link.review_status === "confirmed" && <Button type="button" variant="secondary" disabled={busy}
            onClick={() => void save(() => api.reviewQualificationEvidence(companyId, link.id, "revoked"))}>撤回关联</Button>}
        </div>}
      </article>)}
      {data.can_review && <div className={content.stack}>
        <a className={flow.link} href={`/documents?company=${encodeURIComponent(companyId)}`}>上传企业文件</a>
        <label className={flow.field}>选择证明
          <select value={choice} onChange={event => setChoice(event.target.value)} disabled={busy}>
            <option value="">请选择</option>
            {data.options.map(option => <option key={option.candidate_id || option.reference_id} value={option.candidate_id || option.reference_id}>
              {option.origin === "suggested_document" ? "建议 · " : ""}{option.label}
              {option.fact_key ? ` · ${option.fact_key === "annual_revenue" ? "年营收" : "当前条件所需事实"}` : ""}
              {option.locator?.page ? ` · 第 ${option.locator.page} 页` : ""}
            </option>)}
          </select>
        </label>
        {selected?.conflict && <InlineAlert tone="info">同一字段存在不同文档记录，请核对原文和填报期。</InlineAlert>}
        {selected?.excerpt && <blockquote className={flow.evidenceQuote}>{selected.excerpt}</blockquote>}
        <label className={flow.field}>证据有效期（选填）
          <input type="date" value={expiry} onChange={event => setExpiry(event.target.value)} disabled={busy} />
        </label>
        {data.links.some(link => ["rejected", "revoked", "expired", "invalid"].includes(link.status)) && (
          <label><input type="checkbox" checked={renew} onChange={event => setRenew(event.target.checked)} disabled={busy} />
            重新提交已有的失效或已结束关联
          </label>
        )}
        <Button type="button" disabled={!selected || busy} onClick={() => {
          if (selected) void save(() => api.proposeQualificationEvidence(companyId, qualification, criterion, selected, expiry || null, renew));
        }}>提交关联</Button>
        <p className={content.meta}>证据关联后由企业确认。此操作只更新企业证明记录。</p>
      </div>}
    </>}
  </div>;
}
