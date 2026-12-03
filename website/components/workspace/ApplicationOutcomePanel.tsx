'use client';

import {useEffect, useRef, useState} from 'react';
import {Button} from '@/components/ui/Button';
import {InlineAlert} from '@/components/ui/InlineAlert';
import api, {type OutcomeBoard, type OutcomeRecord, type OutcomeResult} from '@/lib/api';
import flow from './CoreWorkflow.module.css';
import styles from './WorkspaceContent.module.css';

const labels = {pending:'待反馈', approved:'已获批', not_approved:'未获批'};
const describe = (error: unknown) => error instanceof Error ? error.message : '操作未完成，请重试。';

export default function ApplicationOutcomePanel({applicationId}: {applicationId: string}) {
  const [board, setBoard] = useState<OutcomeBoard | null>(null);
  const [result, setResult] = useState<OutcomeResult>('pending');
  const [date, setDate] = useState('');
  const [amount, setAmount] = useState('');
  const [proof, setProof] = useState('');
  const [note, setNote] = useState('');
  const [reason, setReason] = useState('');
  const [consent, setConsent] = useState(false);
  const [error, setError] = useState('');
  const [status, setStatus] = useState('');
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const busy = useRef(false);

  function populate(current: OutcomeRecord | null) {
    setResult(current?.result ?? 'pending'); setDate(current?.decided_on ?? '');
    setAmount(current?.amount ?? ''); setProof(current?.proof_available ? current.proof_id ?? '' : '');
    setNote(current?.note ?? ''); setReason(''); setConsent(false);
  }
  useEffect(() => {
    const controller = new AbortController();
    api.getApplicationOutcome(applicationId, controller.signal).then(data => {
      if (!controller.signal.aborted) {
        setBoard(data); populate(data?.current ?? null); setError('');
      }
    }).catch(failure => {if (!controller.signal.aborted) setError(describe(failure));});
    return () => controller.abort();
  }, [applicationId, revision]);

  async function perform(action: () => Promise<void>) {
    if (busy.current) return;
    busy.current = true;
    setLoading(true); setError(''); setStatus('');
    try {await action();}
    catch (failure) {setError(describe(failure));}
    finally {busy.current = false; setLoading(false);}
  }

  if (!board && !error) return null;
  const current = board?.current;
  return <section className={styles.card} aria-labelledby="application-outcome-heading">
    <div className={styles.stack}>
      <h2 id="application-outcome-heading">申报结果</h2>
      <p className={styles.meta}>企业自行登记主管部门反馈。到账金额取自已核对凭证的资金管线。</p>
      {error && <InlineAlert>{error} <Button type="button" variant="secondary" disabled={loading}
        onClick={() => setRevision(value => value + 1)}>重新读取</Button></InlineAlert>}
      {status && <p role="status">{status}</p>}
      <p>当前版本 {current ? `v${current.revision} · ${labels[current.result]}` : '待反馈'}</p>
      <p>已确认到账 {board?.confirmed_received_amount === null || !board
        ? '暂无有效凭证' : `¥${board.confirmed_received_amount}`}</p>
      {board?.can_record && <form className={styles.stack} onSubmit={event => {
        event.preventDefault();
        void perform(async () => {
          const updated = await api.saveApplicationOutcome(applicationId, {
            expected_revision: current?.revision ?? 0, policy_version_id: board.policy_version_id,
            result, decided_on: result === 'pending' ? null : date || null,
            amount: result === 'approved' ? amount.trim() || null : null,
            proof_id: result === 'pending' ? null : proof || null, note:note.trim() || null,
            change_reason:reason.trim() || null,
          });
          setBoard(previous => previous === null ? previous : {...previous, current:updated,
            history:previous.history.some(item => item.revision === updated.revision) ? previous.history :
              [{revision:updated.revision, result:updated.result, decided_on:updated.decided_on, change_reason:reason || null},
                ...previous.history].slice(0, 20)});
          populate(updated); setStatus(`已保存结果 v${updated.revision}`);
        });
      }}>
        <div className={flow.field}>
          <label htmlFor="outcome-result">主管部门结果</label>
          <select id="outcome-result" value={result} disabled={loading} onChange={event => setResult(event.target.value as OutcomeResult)}>
            <option value="pending">待反馈</option><option value="approved">已获批</option><option value="not_approved">未获批</option>
          </select>
        </div>
        {result !== 'pending' && <>
          <div className={flow.field}><label htmlFor="outcome-date">结果日期</label>
            <input id="outcome-date" type="date" required value={date} disabled={loading} onChange={event => setDate(event.target.value)} /></div>
          {result === 'approved' && <div className={flow.field}><label htmlFor="outcome-amount">获批金额（元，选填）</label>
            <input id="outcome-amount" inputMode="decimal" value={amount} disabled={loading}
              pattern="[0-9]+([.][0-9]{1,2})?" maxLength={17} onChange={event => setAmount(event.target.value)} /></div>}
          <div className={flow.field}><label htmlFor="outcome-proof">企业结果证明（选填）</label>
            <select id="outcome-proof" value={proof} disabled={loading} onChange={event => setProof(event.target.value)}>
              <option value="">暂不关联</option>
              {board.documents.map(doc => <option key={doc.id} value={doc.id}>{doc.name}</option>)}
            </select></div>
        </>}
        <div className={flow.field}><label htmlFor="outcome-note">企业私有备注（选填）</label>
          <textarea id="outcome-note" rows={3} value={note} maxLength={1500} disabled={loading} onChange={event => setNote(event.target.value)} /></div>
        {current && <div className={flow.field}><label htmlFor="outcome-reason">更正原因</label>
          <input id="outcome-reason" value={reason} maxLength={300} disabled={loading} onChange={event => setReason(event.target.value)} /></div>}
        <Button type="submit" disabled={loading || !!current && !reason.trim()}>{current ? '保存为新版本' : '保存申报结果'}</Button>
      </form>}
      {current && <section aria-labelledby="outcome-consent-heading" className={styles.stack}>
        <h3 id="outcome-consent-heading">评测授权</h3>
        <p className={styles.meta}>可单独授权使用本版本的结果做脱敏聚合评测。企业备注、证明正文和金额仅保留在企业内。</p>
        {current.evaluation_allowed ? <>
          <p>{current.evaluation_reviewed ? '已授权，本版本已复核' : '已授权，等待复核'}</p>
          <Button type="button" variant="secondary" disabled={loading} onClick={() => void perform(async () => {
            const updated = await api.outcomeEvaluationConsent(applicationId, current.revision, false);
            setBoard(previous => previous ? {...previous, current:updated} : previous);
            setStatus('已撤回评测授权');
          })}>撤回评测授权</Button>
        </> : <>
          <p>当前未授权评测</p>
          {board?.can_record && board.policy_version_id && current.result !== 'pending' && current.proof_available && <>
            <label><input type="checkbox" checked={consent} disabled={loading} onChange={event => setConsent(event.target.checked)} />
              {' '}同意将该结果纳入经复核的脱敏聚合评测</label>
            <Button type="button" variant="secondary" disabled={loading || !consent} onClick={() => void perform(async () => {
              const updated = await api.outcomeEvaluationConsent(applicationId, current.revision, true);
              setBoard(previous => previous ? {...previous, current:updated} : previous);
              setConsent(false); setStatus('评测授权已保存');
            })}>授权脱敏评测</Button>
          </>}
        </>}
      </section>}
      {!!board?.history.length && <details>
        <summary>结果版本</summary>
        <ul>{board.history.map(item => <li key={item.revision}>v{item.revision} · {labels[item.result]}
          {item.decided_on ? ` · ${item.decided_on}` : ''}{item.change_reason ? ` · ${item.change_reason}` : ''}</li>)}</ul>
      </details>}
    </div>
  </section>;
}
