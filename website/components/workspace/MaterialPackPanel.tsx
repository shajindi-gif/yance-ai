"use client";

import {useEffect, useRef, useState} from "react";
import {useRouter} from "next/navigation";
import api, {type MaterialPackDraftBoard, type MaterialPackPreview} from "@/lib/api";
import {Button} from "@/components/ui/Button";
import {InlineAlert} from "@/components/ui/InlineAlert";
import {LoadingState} from "@/components/ui/LoadingState";
import styles from "./WorkspaceContent.module.css";

export default function MaterialPackPanel({applicationId}: {applicationId: string}) {
  const router = useRouter();
  const requestId = useRef("");
  const [preview, setPreview] = useState<MaterialPackPreview>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [board, setBoard] = useState<MaterialPackDraftBoard>();
  const [project, setProject] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    Promise.all([
      api.getMaterialPack(applicationId, controller.signal),
      api.getMaterialPackDraft(applicationId, controller.signal),
    ]).then(([source, draft]) => {
      if (!controller.signal.aborted) {
        setPreview(source);
        setBoard(draft);
      }
    })
      .catch(() => {
        if (!controller.signal.aborted) setError("材料来源读取失败，请重试。");
      });
    return () => controller.abort();
  }, [applicationId, attempt]);

  async function run(action: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "操作未完成，请重试。");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const artifact = board?.artifact;
  const pendingOrderId = board?.pending_order_id;
  const clear = artifact?.current && !artifact.content.blockers.length && !artifact.content.conflicts.length;
  return <section className={styles.card} aria-labelledby="material-pack-title">
    <div className={styles.stack}>
      <h2 id="material-pack-title">高企材料清单</h2>
      {!preview && !error && <LoadingState label="核对申报批次与材料来源" />}
      {error && <InlineAlert>{error} <Button type="button" variant="secondary" onClick={() => {
        setError("");
        setAttempt(value => value + 1);
      }}>重试</Button></InlineAlert>}
      {preview?.batch && <div>
        <h3>{preview.batch.title}</h3>
        <p>申报截止 {new Date(preview.batch.deadline).toLocaleString("zh-CN", {timeZone:"Asia/Shanghai"})}</p>
        <a href={preview.batch.source_url} target="_blank" rel="noreferrer">查看申报通知原文</a>
      </div>}
      {preview && preview.blockers.length > 0 &&
        <ul aria-label="待核验事项">{preview.blockers.map(item => <li key={item}>{item}</li>)}</ul>}
      {preview?.materials.map(item => <details key={item.id}>
        <summary>{item.name} · {item.required ? "必需材料" : "清单材料"}</summary>
        <blockquote>{item.quote}</blockquote>
        <p>{item.template ? "已识别对应工作稿模板" : "模板待核验"}</p>
      </details>)}
      {board && !board.entitled && <p>当前项目暂无材料包权益，可先核对上方篇目和原文。</p>}
      {pendingOrderId && <div>
        <p>此项目已有一笔待付款订单。可在结账页查看当前状态及可用操作。</p>
        <Button onClick={() => router.push(`/checkout?order=${encodeURIComponent(pendingOrderId)}`)}>
          查看待付款订单
        </Button>
      </div>}
      {board?.quote && preview?.batch && <div>
        <p>当前企业项目材料包 · ¥{Number(board.quote.amount).toFixed(2)}</p>
        <Button disabled={busy} onClick={() => void run(async () => {
          requestId.current ||= crypto.randomUUID();
          const order = await api.createOrder({
            product_code: "APPLICATION_PLAN", resource_id: applicationId, client_request_id: requestId.current,
          });
          router.push(`/checkout?order=${encodeURIComponent(order.id)}`);
        })}>核对订单并付款</Button>
        <a href="/orders">查看已有订单</a>
      </div>}
      {board?.can_generate && <div>
        <label htmlFor="material-pack-project">选择研发项目</label>
        <select id="material-pack-project" disabled={busy} value={project} onChange={event => setProject(event.target.value)}>
          <option value="">请选择</option>
          {board.projects.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select>
        <Button disabled={busy || !project || !preview?.batch} onClick={() => void run(async () => {
          const result = await api.generateMaterialPack(applicationId, project);
          setBoard(value => value && {...value, artifact: result});
          setConfirmed(false);
        })}>{busy ? "处理中…" : "生成工作稿"}</Button>
      </div>}
      {artifact && <div className={styles.stack}>
        <h3>材料工作稿 v{artifact.version}</h3>
        <p role="status">{!artifact.current ? "依据已变化，请重新生成" : artifact.signed_at ? "客户已复核" : "等待客户复核"}</p>
        {artifact.content.blockers.length > 0 && <ul aria-label="待补项">
          {artifact.content.blockers.map(item => <li key={item}>{item}</li>)}
        </ul>}
        {artifact.content.conflicts.length > 0 && <ul aria-label="数字冲突">
          {artifact.content.conflicts.map(item => <li key={`${item.metric}-${item.period}`}>{item.period} · {item.metric}不一致</li>)}
        </ul>}
        {artifact.content.facts.map(fact => <details key={fact.candidate_id}>
          <summary>{fact.period} · {fact.metric} {fact.value} {fact.unit}</summary>
          <p>{fact.source}</p>
          <blockquote>{fact.quote}</blockquote>
        </details>)}
        {board?.can_sign && clear && !artifact.signed_at && <div>
          <label><input type="checkbox" disabled={busy} checked={confirmed} onChange={event => setConfirmed(event.target.checked)} /> 我已按原文核对本版材料</label>
          <Button disabled={busy || !confirmed} onClick={() => void run(async () => {
            const signed = await api.signMaterialPack(applicationId, artifact);
            setBoard(value => value && {...value, artifact: signed});
          })}>确认本版</Button>
        </div>}
        {clear && artifact.signed_at && <Button disabled={busy} onClick={() => void run(async () => {
          const file = await api.downloadMaterialPack(applicationId, artifact.id);
          const url = URL.createObjectURL(file);
          const link = document.createElement("a");
          link.href = url;
          link.download = `高企申报材料工作稿-v${artifact.version}.docx`;
          link.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        })}>下载 DOCX</Button>}
      </div>}
    </div>
  </section>;
}
