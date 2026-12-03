'use client';

import {useEffect, useRef, useState} from 'react';
import {useRouter} from 'next/navigation';
import {Button} from '@/components/ui/Button';
import {InlineAlert} from '@/components/ui/InlineAlert';
import {LoadingState} from '@/components/ui/LoadingState';
import {PageHeader} from '@/components/ui/PageHeader';
import AppShell from '@/components/workspace/AppShell';
import flow from '@/components/workspace/CoreWorkflow.module.css';
import styles from '@/components/workspace/WorkspaceContent.module.css';
import api, {type Company, type ParkAggregateBoard, type ParkAggregateContext, type ParkConsent} from '@/lib/api';

const labels: Record<string, string> = {
  tech_sme:'科技型中小企业', innovative_sme:'创新型中小企业', specialized_sme:'专精特新中小企业',
  little_giant:'专精特新小巨人', high_tech:'高新技术企业', qualification_unknown:'资质信息不全',
  expiry_unknown:'部分资质有效期未知', expires_90_days:'有资质将在 90 天内到期',
  funding_opportunity:'有可核对资金机会', funding_approved:'有已确认获批凭证', funding_received:'有已确认到账凭证',
};
const statuses = {active:'已授权', expired:'已到期', revoked:'已撤回', verified:'归属已核验，等待授权'};
const errorText = (error: unknown) => error instanceof Error ? error.message : '请求未完成，请重试。';

function ConsentPanel({companyId}: {companyId: string}) {
  const [consent, setConsent] = useState<ParkConsent | null>();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [days, setDays] = useState(30);
  const inFlight = useRef(false);
  useEffect(() => {
    const controller = new AbortController();
    api.parkConsent(companyId, controller.signal).then(result => setConsent(result.consent))
      .catch(failure => {if (!controller.signal.aborted) setError(errorText(failure));});
    return () => controller.abort();
  }, [companyId]);

  async function save(duration?: number) {
    if (!consent || inFlight.current || (duration !== undefined && !confirmed)) return;
    inFlight.current = true;
    setBusy(true); setError('');
    try {setConsent(await api.writeParkConsent(companyId, consent.park_id, duration)); setConfirmed(false);}
    catch (failure) {setError(errorText(failure));}
    finally {inFlight.current = false; setBusy(false);}
  }

  return <div className={styles.stack}>
    {error && <InlineAlert>{error}</InlineAlert>}
    {consent === undefined && !error && <LoadingState label="正在查阅园区归属" />}
    {consent === null && <p>该企业暂无已核验的园区归属。</p>}
    {consent && <>
      <h3>{consent.park_name}</h3>
      <p role="status">{statuses[consent.status]}</p>
      {consent.expires_at && <p>到期时间 {new Date(consent.expires_at).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'})}（北京时间）</p>}
      {consent.can_grant && <form className={styles.stack} onSubmit={event => {event.preventDefault(); void save(days);}}>
        <label>授权期限 <select value={days} disabled={busy} onChange={event => setDays(Number(event.target.value))}>
          {[7,30,60,90].map(day => <option key={day} value={day}>{day} 天</option>)}
        </select></label>
        <label><input type="checkbox" disabled={busy} checked={confirmed} onChange={event => setConfirmed(event.target.checked)} />
          {' '}同意将本企业数据用于该园区的资质、到期及资金状态区间汇总</label>
        <Button type="submit" disabled={!confirmed || busy}>授权参与园区汇总</Button>
      </form>}
      {consent.status === 'active' && <Button type="button" variant="secondary" disabled={busy}
        onClick={() => void save()}>撤回园区授权</Button>}
    </>}
  </div>;
}

function OperatorBoard({parkId}: {parkId: string}) {
  const [board, setBoard] = useState<ParkAggregateBoard>();
  const [error, setError] = useState('');
  const [version, setVersion] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    api.parkAggregateBoard(parkId, controller.signal).then(setBoard)
      .catch(failure => {if (!controller.signal.aborted) setError(errorText(failure));});
    return () => controller.abort();
  }, [parkId, version]);
  function refresh() {setBoard(undefined); setError(''); setVersion(value => value + 1);}
  useEffect(() => {
    function recheck() {if (document.visibilityState === 'visible') refresh();}
    document.addEventListener('visibilitychange', recheck);
    return () => document.removeEventListener('visibilitychange', recheck);
  }, []);
  return <section className={styles.card} aria-labelledby="park-board-heading">
    <div className={styles.stack}>
      <h2 id="park-board-heading">园区汇总看板</h2>
      <Button type="button" variant="secondary" onClick={refresh}>重新核对汇总</Button>
      {error && <InlineAlert>{error}</InlineAlert>}
      {!board && !error && <LoadingState label="正在读取汇总" />}
      {board?.status === 'awaiting_publication' && <InlineAlert tone="info">本期汇总待发布。</InlineAlert>}
      {board?.status === 'suspended' && <InlineAlert tone="info">本期汇总已暂停。授权或统计依据发生变化。</InlineAlert>}
      {board?.status === 'released' && <>
        <p>{board.park_name} · 固定发布批次</p>
        <p className={styles.meta}>资质使用企业已发布画像填报状态。资金按证据状态统计。显示区间的指标须满足小样本保护。</p>
        <dl className={flow.definitionList}>
          {Object.entries(labels).map(([key, label]) => <div key={key}>
            <dt>{label}</dt><dd>{board.bands?.[key] ? `${board.bands[key]} 家` : '暂无可展示区间'}</dd>
          </div>)}
        </dl>
      </>}
    </div>
  </section>;
}

export default function ParkAggregatesPage() {
  const router = useRouter();
  const [context, setContext] = useState<ParkAggregateContext>();
  const [companies, setCompanies] = useState<Company[]>([]);
  const [companyId, setCompanyId] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    if (!api.isAuthenticated()) {router.replace('/login?next=%2Fpark-aggregates'); return;}
    const controller = new AbortController();
    api.parkAggregateContext(controller.signal).then(async info => {
      const records = info.can_manage && !controller.signal.aborted ? await api.getCompanies() : [];
      if (controller.signal.aborted) return;
      setContext(info); setCompanies(records); setCompanyId(records[0]?.id || '');
    }).catch(failure => {if (!controller.signal.aborted) setError(errorText(failure));});
    return () => controller.abort();
  }, [router]);
  return <AppShell>
    <PageHeader title="园区汇总试点" description="企业自主决定是否参与。园区运营账号查看已授权企业的区间汇总。" />
    <div className={styles.stack}>
      {error && <InlineAlert>{error}</InlineAlert>}
      {!context && !error && <LoadingState label="正在核对园区试点" />}
      {context && !context.can_manage && !context.parks.length && <p>当前工作区暂无园区汇总试点。</p>}
      {context?.can_manage && <section className={styles.card}>
        <div className={styles.stack}>
          <h2>企业园区授权</h2>
          <div className={flow.field}>
            <label htmlFor="park-company">当前企业</label>
            <select id="park-company" value={companyId} onChange={event => setCompanyId(event.target.value)}>
              {!companies.length && <option value="">暂无企业</option>}
              {companies.map(company => <option key={company.id} value={company.id}>{company.name}</option>)}
            </select>
          </div>
          {companyId && <ConsentPanel key={companyId} companyId={companyId} />}
        </div>
      </section>}
      {context?.parks.map(park => <OperatorBoard key={park.id} parkId={park.id} />)}
    </div>
  </AppShell>;
}
