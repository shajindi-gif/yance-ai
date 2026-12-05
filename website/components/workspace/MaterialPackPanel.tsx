"use client";

import {useEffect, useState} from "react";
import api, {type MaterialPackPreview} from "@/lib/api";
import {Button} from "@/components/ui/Button";
import {InlineAlert} from "@/components/ui/InlineAlert";
import {LoadingState} from "@/components/ui/LoadingState";
import styles from "./WorkspaceContent.module.css";

export default function MaterialPackPanel({applicationId}: {applicationId: string}) {
  const [preview, setPreview] = useState<MaterialPackPreview>();
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    api.getMaterialPack(applicationId, controller.signal)
      .then(data => {
        if (!controller.signal.aborted) setPreview(data);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError("材料来源读取失败，请重试。");
      });
    return () => controller.abort();
  }, [applicationId, attempt]);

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
    </div>
  </section>;
}
