"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import api, { type RDStatementBoard } from "@/lib/api";
import styles from "./WorkspaceContent.module.css";

export default function RDStatementPanel({ applicationId }: { applicationId: string }) {
  const [board, setBoard] = useState<RDStatementBoard | null>(null);
  const [project, setProject] = useState("");
  const [checked, setChecked] = useState(false);
  const [busy, setBusy] = useState(false);
  const [readError, setReadError] = useState("");
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const pending = useRef(false);

  useEffect(() => {
    let mounted = true;
    api.getRDStatement(applicationId).then(result => {
      if (mounted) {
        setBoard(result);
        setReadError("");
        setProject(result?.artifact?.content.project.id ?? "");
        setChecked(false);
      }
    }).catch(error => {
      if (mounted) setReadError(error instanceof Error ? error.message : "暂时无法读取研发工作稿");
    });
    return () => { mounted = false; };
  }, [applicationId, attempt]);

  async function perform(action: () => Promise<void>) {
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "操作未完成，请重试");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const artifact = board?.artifact;
  const canSign = board?.can_sign && artifact?.current && !artifact.signed_at
    && !artifact.content.blockers.length && !artifact.content.conflicts.length;
  if (!board && !readError) return null;

  function download(deliverable: boolean) {
    if (!artifact) return;
    void perform(async () => {
      const blob = await api.downloadRDStatement(applicationId, artifact.id, deliverable);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = `研发项目说明-v${artifact.version}-${deliverable ? "可交付稿" : "内部工作稿"}.docx`;
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  return (
    <section className={styles.card} aria-labelledby="rd-statement-title">
      <div className={styles.stack}>
        <h2 id="rd-statement-title">研发项目说明</h2>
        <p className={styles.meta}>引用已确认的企业材料与固定版本政策原文。复核由客户团队完成。</p>
        {readError && <><InlineAlert>{readError}</InlineAlert><Button disabled={busy} variant="secondary" onClick={() => setAttempt(value => value + 1)}>重新读取</Button></>}
        {error && <InlineAlert>{error}</InlineAlert>}
        {board && !board.projects.length && <p>请先在企业画像的研发台账登记项目。</p>}
        {!!board?.projects.length && (
          <div>
            <label>选择研发项目 <select value={project} disabled={!board.can_generate || busy}
              onChange={event => setProject(event.target.value)}>
              <option value="">请选择</option>
              {board.projects.map(item => <option key={item.id} value={item.id}>{item.name}（{item.code}）</option>)}
            </select></label>
            <Button disabled={!board.can_generate || !project || busy} onClick={() => void perform(async () => {
              const result = await api.generateRDStatement(applicationId, project);
              setBoard(current => current ? { ...current, artifact: result } : current);
              setChecked(false);
            })}>生成并核对</Button>
          </div>
        )}
        {artifact && (
          <article className={styles.stack}>
            <h3>v{artifact.version} · {artifact.content.project.name}</h3>
            <p role="status">{artifact.deliverable ? "客户已签署，可下载可交付稿" : artifact.current ? "内部工作稿" : "依据已变化，请重新生成并复核"}</p>
            {!!artifact.content.blockers.length && <ul>{artifact.content.blockers.map(item => <li key={item}>{item}</li>)}</ul>}
            {artifact.content.conflicts.map(conflict => (
              <details key={`${conflict.metric}-${conflict.period}`}>
                <summary>{conflict.metric} · {conflict.period}存在冲突</summary>
                <ul>{conflict.sources.map((item, index) => <li key={`${item.document_id ?? item.source}-${index}`}>{item.source}：{item.quote ?? item.value}{item.start !== undefined ? `（字符 ${item.start}–${item.end}）` : ""}</li>)}</ul>
              </details>
            ))}
            <details>
              <summary>查看工作稿及来源</summary>
              <ul>{artifact.content.requirements.map((item, index) => <li key={index}>{item.title}：{item.description}（{item.status}）</li>)}</ul>
              {artifact.content.evidence.map((item, index) => <blockquote key={index}>{item.source_title} {item.article} · 字符 {item.start}–{item.end}：{item.quote}</blockquote>)}
            </details>
            {canSign && (
              <div>
                <label><input type="checkbox" checked={checked} disabled={busy} onChange={event => setChecked(event.target.checked)} /> 我已核对项目事实与原文</label>
                <Button disabled={!checked || busy} onClick={() => void perform(async () => {
                  const signed = await api.signRDStatement(applicationId, artifact.id);
                  setBoard(current => current ? { ...current, artifact: signed } : current);
                  setChecked(false);
                })}>客户复核签署</Button>
              </div>
            )}
            <div>
              <Button variant="secondary" disabled={busy} onClick={() => download(false)}>下载内部工作稿</Button>
              <Button disabled={!artifact.deliverable || busy} onClick={() => download(true)}>下载可交付稿</Button>
            </div>
          </article>
        )}
      </div>
    </section>
  );
}
