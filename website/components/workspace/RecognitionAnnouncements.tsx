"use client";

import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import api, { type RecognitionBoard, type RecognitionMatch } from "@/lib/api";
import flow from "./CoreWorkflow.module.css";
import content from "./WorkspaceContent.module.css";

export default function RecognitionAnnouncements({ companyId, refreshKey, currentDate, onUseDate }: {
  companyId: string;
  refreshKey: number;
  currentDate: string | null;
  onUseDate: (date: string) => void;
}) {
  const [board, setBoard] = useState<RecognitionBoard | null>(null);
  const [readError, setReadError] = useState("");
  const [writeError, setWriteError] = useState("");
  const [retry, setRetry] = useState(0);
  const [checked, setChecked] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const request = useRef(false);

  useEffect(() => {
    let active = true;
    api.getRecognitionBoard(companyId).then((result) => {
      if (!active) return;
      setBoard(result);
      setReadError("");
    }).catch(() => {
      if (active) {
        setBoard(null);
        setReadError("认定名单暂时无法读取。");
      }
    });
    return () => { active = false; };
  }, [companyId, refreshKey, retry]);

  async function act(item: RecognitionMatch, action: "confirm" | "use_date") {
    if (request.current) return;
    request.current = true;
    setBusy(item.entry_id);
    setWriteError("");
    try {
      const result = action === "confirm"
        ? await api.confirmRecognition(companyId, item.entry_id)
        : await api.getRecognitionBoard(companyId);
      setBoard(result);
      if (action === "confirm") setChecked(null);
      if (action === "use_date") {
        const current = result?.matches.find(match => match.entry_id === item.entry_id);
        if (current?.customer_confirmed && current.recognized_on) onUseDate(current.recognized_on);
        else setWriteError("名单已变更，请重新核对正式认定原文。");
      }
    } catch (error) {
      setWriteError(error instanceof Error ? error.message : "操作未完成，请重试。");
    } finally {
      setBusy(null);
      request.current = false;
    }
  }

  if (!board && !readError) return null;

  return (
    <section className={content.section} aria-labelledby="recognition-list-title">
      <div className={content.sectionHeading}>
        <h2 id="recognition-list-title">政府认定名单</h2>
        <p>上海高新技术企业试点，展示已核验批次及原文位置。</p>
      </div>
      <div className={content.stack}>
        {readError && (
          <div>
            <InlineAlert>{readError}</InlineAlert>
            <Button variant="secondary" onClick={() => setRetry(value => value + 1)}>重新读取</Button>
          </div>
        )}
        {writeError && <InlineAlert>{writeError}</InlineAlert>}
        {board?.has_previous_review && (
          <InlineAlert tone="info">有已确认条目不再出现在当前匹配中。若曾带入画像，请核对新版名单和已保存日期。</InlineAlert>
        )}
        {board && board.matches.length === 0 && (
          <InlineAlert tone="info">{board.in_region
            ? "已核验批次中暂未找到匹配条目。"
            : "暂未确认该企业属于上海试点范围。"}</InlineAlert>
        )}
        {board?.matches.map((item) => {
          const reference = item.batch === null ? item.notice_number : `${item.year} 年第 ${item.batch} 批`;
          const label = item.phase === "proposed" ? "拟认定公示" : "正式名单";
          const locator = [item.locator.page && `第 ${item.locator.page} 页`,
            `第 ${item.locator.table} 表`, `第 ${item.locator.row} 行`].filter(Boolean).join(" · ");
          const listUrl = item.locator.page ? `${item.list_url}#page=${item.locator.page}` : item.list_url;
          return (
            <article className={content.card} key={item.entry_id}>
              <div className={content.cardHeader}>
                <div>
                  <h3>{item.company_name}</h3>
                  <p className={content.meta}>{reference} · 版本 {item.revision} · {item.published_on} 发布</p>
                </div>
                <Badge tone={item.phase === "proposed" ? "warning" : "info"}>{label}</Badge>
              </div>
              <p className={content.meta}>
                {item.identity === "credit_code" ? "统一社会信用代码一致" : "名单无信用代码，请核对同名企业"}
                {item.customer_confirmed ? " · 客户已确认" : ""}
                {item.recognized_on ? ` · 原文认定日期 ${item.recognized_on}` : " · 原文未列认定日期"}
              </p>
              <p className={content.meta}>{item.institution} · <a className={flow.link} href={item.source_url} target="_blank" rel="noreferrer">查看公告</a>
                {" · "}<a className={flow.link} href={listUrl} target="_blank" rel="noreferrer">名单原文（{locator}）</a>
              </p>
              {board?.can_confirm && item.phase === "formal" && !item.customer_confirmed && (
                <div className={content.stack}>
                  <label>
                    <input type="checkbox" checked={checked === item.entry_id}
                      onChange={event => setChecked(event.target.checked ? item.entry_id : null)} />
                    {" "}我已核对原文，此条目属于本企业
                  </label>
                  <Button variant="secondary" disabled={checked !== item.entry_id || busy !== null}
                    onClick={() => void act(item, "confirm")}>
                    {busy === item.entry_id ? "确认中…" : "确认名单条目"}
                  </Button>
                </div>
              )}
              {board?.can_confirm && item.customer_confirmed && item.recognized_on && !currentDate && (
                <Button variant="secondary" disabled={busy !== null} onClick={() => void act(item, "use_date")}>
                  {busy === item.entry_id ? "核对中…" : "将认定日期填入画像草稿"}
                </Button>
              )}
            </article>
          );
        })}
        {board?.in_region && (
          <article className={content.card}>
            <h3>{board.benchmark.year} 年同区正式认定样本</h3>
            <p className={content.meta}>{board.benchmark.count === null ? "暂无可核验的同区计数。"
              : `${board.benchmark.district} · ${board.benchmark.count} 家`}</p>
            <p className={content.meta}>统计已核验名单中区属明确、信用代码有效的企业。区属取自已发布企业画像。</p>
            {board.benchmark.sources.map(source => (
              <p className={content.meta} key={`${source.year}-${source.batch}`}>
                <a className={flow.link} href={source.source_url} target="_blank" rel="noreferrer">
                  第 {source.batch} 批公告 · {source.published_on}
                </a>
              </p>
            ))}
          </article>
        )}
      </div>
    </section>
  );
}
