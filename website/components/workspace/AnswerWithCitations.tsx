'use client';

import { useEffect, useRef, useState } from 'react';
import api from '@/lib/api';
import {findQuoteSpan, type Citation} from '@/lib/ask-stream';
import { EvidencePassage } from './PolicyEvidenceSearch';
import styles from './AskWorkspace.module.css';

function SourceDialog({citation, close}: {citation: Citation; close: () => void}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [content, setContent] = useState(''); const [error, setError] = useState('');
  const local = Boolean(citation.conversation_id);
  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    let active = true;
    const node = dialog.current;
    node?.showModal();
    const overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    async function load() {
      if (citation.conversation_id) {
        const session = await api.getConversation(citation.conversation_id);
        const fresh = session.messages.findLast(item => item.role === "assistant")?.citations.find(
          item => item.index === citation.index && item.source_sha256 === citation.source_sha256,
        );
        if (!fresh) throw new Error('原文依据已失效或无权读取。');
        return fresh.policy_quote;
      }
      if (citation.source_type === "document") throw new Error('缺少材料定位。');
      return (await api.getPolicyVersion(citation.policy_id, citation.version_id)).content;
    }
    load().then(value => { if (active) setContent(value); })
      .catch(() => { if (active) setError('原文读取失败或依据已失效，请重新提问后核对。'); });
    return () => { active = false; node?.close(); document.body.style.overflow = overflow; previous?.focus(); };
  }, [citation]);
  const span = findQuoteSpan(content, citation.policy_quote, citation.char_start);
  let url: string | undefined;
  try { const parsed = new URL(citation.source_url || ''); if (parsed.protocol === 'https:') url = parsed.href; } catch { /* untrusted sources never become executable links */ }
  return <dialog ref={dialog} className={styles.dialog} aria-labelledby="ask-source-title" onClose={() => { if (!dialog.current?.open) close(); }}>
    <button type="button" className={styles.secondary} onClick={close} autoFocus>关闭原文</button>
    <h2 id="ask-source-title">{citation.title}</h2>
    <p>{citation.source_type === 'document'
      ? `本企业材料 · 原文字符 ${citation.char_start}–${citation.char_end}`
      : `固定版本政策原文 · ${citation.version_id}`}</p>
    <p>{citation.source_type === 'document' ? '摘录自企业上传的已解析材料。' : citation.review_state === 'unreviewed'
      ? '采集资料 · 尚未复核。摘录不是资格认定。'
      : citation.review_state === 'dates_unverified'
        ? '已收录原文 · 日期未核实。摘录不是资格认定。'
        : '原文存在不等于企业符合资格。'}</p>
    {url && (!local || !!content) && <p><a href={url} target="_blank" rel="noopener noreferrer">打开发布来源</a></p>}
    {error ? <p role="alert">{error}</p> : !content ? <p role="status">正在读取原文…</p> : local ? <blockquote>{content}</blockquote> : <>
      <p>引文位置以保存的政策版本为准。</p>
      {!span ? <p role="alert">引文无法在当前版本逐字定位，请返回项目核对。</p> : null}
      <EvidencePassage content={content} start={span?.start ?? -1} end={span?.end ?? 0} />
    </>}
  </dialog>;
}

export default function AnswerWithCitations({text, citations}: {text: string; citations: Citation[]}) {
  const [selected, setSelected] = useState<Citation | null>(null);
  const localSources = citations.filter(item => item.conversation_id);
  return <section className={styles.answer} aria-label="回答与政策依据">
    <h3>回答与依据</h3>
    <p>{text.split(/(\[\d+\])/g).map((part, i) => {
      const index = /^\[(\d+)\]$/.exec(part);
      const citation = index && citations.find(item => item.index === Number(index[1]));
      return citation ? <button type="button" key={i} className={styles.citation} aria-label={`查看引用 ${citation.index}：${citation.title}`} onClick={() => setSelected(citation)}>{part}</button> : <span key={i}>{part}</span>;
    })}</p>
    {(['document', 'policy'] as const).map(kind => {
      const sources = localSources.filter(item => item.source_type === kind);
      if (!sources.length) return null;
      return <div key={kind}>
        <h4>{kind === 'document' ? '本企业材料' : '政策原文'}</h4>
        <ul>{sources.map(item => <li key={item.index}>
          <button type="button" className={styles.secondary} onClick={() => setSelected(item)}>
            查看{kind === 'document' ? '材料' : '政策'}引用 {item.index}：{item.title}
          </button>
        </li>)}</ul>
      </div>;
    })}
    {selected && <SourceDialog key={selected.index} citation={selected} close={() => setSelected(null)} />}
  </section>;
}
