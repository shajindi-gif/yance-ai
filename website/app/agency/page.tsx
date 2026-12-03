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
import api, {type AgencyContext, type AgencyGrantDetails, type AgencyGrantPage, type Company} from '@/lib/api';

const status = {active:'有效', revoked:'已撤销', expired:'已到期', paused:'已暂停'};
const formatTime = (value: string) => new Date(value).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai'});
const message = (error: unknown) => error instanceof Error ? error.message : '请求未完成，请重试。';

function GrantList({companyId, canGrant, selectedId, choose}: {
  companyId: string | null; canGrant: boolean; selectedId?: string; choose?: (id: string) => void;
}) {
  const [page, setPage] = useState<AgencyGrantPage>();
  const [agencyId, setAgencyId] = useState('');
  const [recipient, setRecipient] = useState<{id: string; name: string}>();
  const [expires, setExpires] = useState('');
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState('');
  const [readError, setReadError] = useState('');
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const loadingAction = useRef(false);

  useEffect(() => {
    const controller = new AbortController();
    api.agencyGrants(companyId, undefined, controller.signal).then(result => {
      setPage(result);
      setReadError('');
    }).catch(failure => { if (!controller.signal.aborted) setReadError(message(failure)); });
    return () => controller.abort();
  }, [companyId, revision]);

  async function perform(action: () => Promise<void>) {
    if (loadingAction.current) return;
    loadingAction.current = true;
    setBusy(true); setError('');
    try { await action(); }
    catch (failure) { setError(message(failure)); }
    finally { loadingAction.current = false; setBusy(false); }
  }

  return <div className={styles.stack}>
    {companyId && canGrant && <form className={styles.stack} onSubmit={event => {
      event.preventDefault();
      if (!recipient || !confirmed || !expires) return;
      void perform(async () => {
        await api.grantAgency(companyId, {agency_id: recipient.id, recipient_name: recipient.name,
          expires_at: new Date(expires).toISOString(), confirmed:true});
        setRecipient(undefined); setAgencyId(''); setConfirmed(false); setExpires('');
        setRevision(value => value + 1);
      });
    }}>
      <div className={flow.field}>
        <label htmlFor="agency-recipient-id">机构授权编号</label>
        <input id="agency-recipient-id" value={agencyId} disabled={busy} maxLength={36}
          onChange={event => {setAgencyId(event.target.value); setRecipient(undefined); setConfirmed(false);}} />
      </div>
      <Button type="button" variant="secondary" disabled={!agencyId.trim() || busy} onClick={() => void perform(async () => {
        setRecipient(await api.agencyRecipient(agencyId.trim()));
        setConfirmed(false);
      })}>核对接收机构</Button>
      {recipient && <>
        <p>接收机构：<strong>{recipient.name}</strong></p>
        <div className={flow.field}>
          <label htmlFor="agency-expires">到期时间（本机时区，最长 90 天）</label>
          <input id="agency-expires" type="datetime-local" value={expires} required disabled={busy}
            onChange={event => setExpires(event.target.value)} />
        </div>
        <label><input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />
          {' '}我同意该机构查看所选企业的准备度与项目汇总</label>
        <Button type="submit" disabled={!confirmed || !expires || busy}>授予只读权限</Button>
      </>}
    </form>}
    {error && <InlineAlert>{error}</InlineAlert>}
    {readError && <InlineAlert>{readError} <Button type="button" variant="secondary"
      onClick={() => setRevision(value => value + 1)}>重新加载</Button></InlineAlert>}
    {!page && !readError && <LoadingState label="正在读取授权" />}
    {page && page.items.length === 0 && <p>{companyId ? '该企业暂无委托。' : '当前没有可查看的客户委托。'}</p>}
    {page?.items.map(item => <div key={item.id} className={styles.listCard}>
      <strong>{companyId ? item.counterparty_name : item.company_name}</strong>
      <p className={styles.meta}>{!companyId && `${item.counterparty_name} · `}{status[item.status]} · {formatTime(item.expires_at)} 到期（北京时间）</p>
      {companyId && (item.status === 'active' || item.status === 'paused') &&
        <Button type="button" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
          await api.revokeAgency(companyId, item.id);
          setPage(current => current ? {...current, items: current.items.map(row =>
            row.id === item.id ? {...row, status:'revoked'} : row)} : current);
        })}>撤销授权</Button>}
      {choose && <Button type="button" variant="secondary" aria-pressed={selectedId === item.id}
        onClick={() => choose(item.id)}>查看{item.company_name}摘要</Button>}
    </div>)}
    {page?.next_cursor && <Button type="button" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
      const more = await api.agencyGrants(companyId, page.next_cursor ?? undefined);
      setPage(current => ({items:[...(current?.items ?? []), ...more.items], next_cursor:more.next_cursor}));
    })}>加载更多授权</Button>}
  </div>;
}

function AgencySummary({id}: {id: string}) {
  const [summary, setSummary] = useState<AgencyGrantDetails>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    function onVisibility() {
      if (document.visibilityState === 'visible') {
        setSummary(undefined); setError(''); setRevision(value => value + 1);
      }
    }
    document.addEventListener('visibilitychange', onVisibility);
    return () => document.removeEventListener('visibilitychange', onVisibility);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    api.agencyGrantDetails(id, controller.signal).then(setSummary)
      .catch(failure => { if (!controller.signal.aborted) setError(message(failure)); });
    return () => controller.abort();
  }, [id, revision]);
  if (error) return <InlineAlert>{error}</InlineAlert>;
  if (!summary) return <LoadingState label="正在核对委托有效性" />;
  return <section className={styles.card} aria-labelledby="agency-summary-heading">
    <h2 id="agency-summary-heading">{summary.company_name} · 只读摘要</h2>
    <dl className={flow.definitionList}>
      <div><dt>画像准备度</dt><dd>{summary.summary.profile_published ? `${summary.summary.profile_completeness}%` : '尚未发布画像'}</dd></div>
      <div><dt>项目数</dt><dd>{summary.summary.project_total}</dd></div>
      <div><dt>复核中</dt><dd>{summary.summary.project_in_review}</dd></div>
      <div><dt>已提交</dt><dd>{summary.summary.project_submitted}</dd></div>
      <div><dt>待补材料项</dt><dd>{summary.summary.pending_requirements}</dd></div>
    </dl>
  </section>;
}

export default function AgencyPage() {
  const router = useRouter();
  const [context, setContext] = useState<AgencyContext>();
  const [companies, setCompanies] = useState<Company[]>([]);
  const [companyId, setCompanyId] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [error, setError] = useState('');
  useEffect(() => {
    if (!api.isAuthenticated()) {router.replace('/login?next=%2Fagency'); return;}
    const controller = new AbortController();
    api.agencyContext(controller.signal).then(async data => {
      if (controller.signal.aborted) return;
      const own = data.can_manage ? await api.getCompanies() : [];
      if (controller.signal.aborted) return;
      setCompanies(own); setCompanyId(own[0]?.id ?? ''); setContext(data);
      if (data.can_receive) setSelectedId(new URLSearchParams(window.location.search).get('grant') || '');
    }).catch(failure => {if (!controller.signal.aborted) setError(message(failure));});
    return () => controller.abort();
  }, [router]);

  return <AppShell><PageHeader title="服务机构协作" description="企业自行授权和撤销，机构查看指定企业的准备度和项目汇总。" />
    <div className={styles.stack}>
      {error && <InlineAlert>{error}</InlineAlert>}
      {!context && !error && <LoadingState label="正在核对协作权限" />}
      {context && !context.can_manage && !context.can_receive && <p>当前工作区尚未开放机构协作。</p>}
      {context?.can_manage && <section className={styles.card} aria-labelledby="agency-outgoing-heading">
        <div className={styles.stack}>
          <h2 id="agency-outgoing-heading">我发出的委托</h2>
          <div className={flow.field}>
            <label htmlFor="agency-company">授权企业</label>
            <select id="agency-company" value={companyId} onChange={event => setCompanyId(event.target.value)}>
              {!companies.length && <option value="">暂无企业</option>}
              {companies.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
            </select>
          </div>
          {companyId && <GrantList key={companyId} companyId={companyId} canGrant={context.can_grant} />}
        </div>
      </section>}
      {context?.can_receive && <section className={styles.card} aria-labelledby="agency-incoming-heading">
        <div className={styles.stack}>
          <h2 id="agency-incoming-heading">客户委托</h2>
          {context.recipient_id && <div className={flow.field}>
            <label htmlFor="agency-own-id">本机构授权编号</label>
            <input id="agency-own-id" value={context.recipient_id} readOnly />
          </div>}
          <GrantList companyId={null} canGrant={false} selectedId={selectedId} choose={id => {
            const url = new URL(window.location.href);
            url.searchParams.set('grant', id);
            window.history.replaceState(null, '', url);
            setSelectedId(id);
          }} />
        </div>
      </section>}
      {context?.can_receive && selectedId && <AgencySummary key={selectedId} id={selectedId} />}
    </div>
  </AppShell>;
}
