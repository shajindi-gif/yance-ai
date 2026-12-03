"use client";

import {useEffect, useRef, useState} from "react";
import {Badge} from "@/components/ui/Badge";
import {Button} from "@/components/ui/Button";
import {ButtonLink} from "@/components/ui/ButtonLink";
import {InlineAlert} from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, {type FundingPipelineData, type FundingPipelineItem, type FundingStage} from "@/lib/api";

const STAGES: Record<FundingStage, string> = {
  discovered: "已发现", preparing: "准备中", submitted: "已提交",
  approved: "已获批", rejected: "未获批", received: "已到账",
};
const BLOCKED: Record<string, string> = {
  profile_unpublished: "待发布企业资料", unreviewed: "规则待复核", region_unconfirmed: "属地未确认",
  qualification_unconfirmed: "资质待核对", source_unavailable: "原文未收录",
  policy_region_mismatch: "政策地域不一致", policy_inactive: "政策已失效或版本变化",
  source_conflict: "来源冲突", window_conflict: "申报窗口冲突", window_unconfirmed: "申报窗口待核对",
  window_inactive: "当前申报期未开放", anchor_missing: "未找到原文依据", integrity_failed: "原文校验失败",
};
const STAGE_KEYS = Object.keys(STAGES) as FundingStage[];
const funds = (amount: string | null) => amount === null ? "待确认" : `¥${amount}`;
const deadline = (value: string) => new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "medium", timeStyle: "short",
}).format(new Date(value));

type Transition = {id: string; stage: FundingStage; occurred_on: string; reference: string; amount: string; document_id: string};

export default function FundingPipeline({companyId, compact = false, refreshKey = 0}: {
  companyId: string; compact?: boolean; refreshKey?: number;
}) {
  const [data, setData] = useState<FundingPipelineData | null>();
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [opportunity, setOpportunity] = useState("");
  const [bindings, setBindings] = useState<Record<string, string>>({});
  const [transition, setTransition] = useState<Transition | null>(null);
  const request = useRef(false);

  useEffect(() => {
    let active = true;
    api.getFundingPipeline(companyId, compact).then(
      value => { if (active) setData(value); },
      failure => { if (active) setError(failure instanceof Error ? failure.message : "暂时无法读取资金管线。"); },
    );
    return () => { active = false; };
  }, [companyId, compact, refreshKey, revision]);

  async function run(operation: () => Promise<string>) {
    if (request.current) return;
    request.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      setNotice(await operation());
      setRevision(value => value + 1);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "未保存，可核对后重试。");
    } finally {
      request.current = false;
      setBusy(false);
    }
  }

  function start(item: FundingPipelineItem, stage: FundingStage) {
    setTransition({
      id: item.id, stage, occurred_on: item.stage_dates[stage] ?? "", reference: "",
      amount: (stage === "approved" ? item.approved_amount : stage === "received" ? item.received_amount : null) ?? "",
      document_id: (stage === "approved" ? item.approved_document_id : stage === "received" ? item.received_document_id : null) ?? "",
    });
  }

  if (data === null || (!data && !error)) return null;
  return <section id={compact ? undefined : "funding-pipeline"} className={content.section} aria-label="企业资金管线">
    <div className={content.sectionHeading}>
      <h2>资金管线</h2>
      <p>跟踪申报进展、获批确认及实际到账。</p>
    </div>
    {error && <div><InlineAlert>{error}</InlineAlert>
      <Button type="button" variant="secondary" disabled={busy} onClick={() => {setError(""); setRevision(value => value + 1);}}>重新读取资金管线</Button>
    </div>}
    {notice && <InlineAlert tone="info">{notice}</InlineAlert>}
    {data && <div className={content.stack}>
      <div className={content.card}>
        <h3>客户已核对金额</h3>
        <p>获批 {funds(data.totals.approved)} · 累计到账 {funds(data.totals.received)}</p>
        <div className={flow.inlineMeta}>
          {STAGE_KEYS.map(stage => <Badge key={stage} tone="neutral">{STAGES[stage]} {data.stages[stage].count} 项</Badge>)}
        </div>
        {compact && <ButtonLink variant="secondary" href={`/companies/${encodeURIComponent(companyId)}#funding-pipeline`}>查看资金事项</ButtonLink>}
      </div>
      {!compact && data.can_edit && <div className={content.card}>
        <h3>登记申报机会</h3>
        <p className={content.meta}>{data.rules_configured ? "可根据已发布的企业资料核对资质联动。" : "本租户暂无已核验的地区奖补联动，仍可从已有政策机会登记。"}</p>
        {data.rules_configured && <Button type="button" variant="secondary" disabled={busy} onClick={() => void run(async () => {
          const outcome = await api.discoverFundingBenefits(companyId);
          const reasons = Object.entries(outcome.blocked).map(([key, count]) => `${BLOCKED[key] ?? "待核对"} ${count} 项`);
          return [`新增 ${outcome.created} 个待核对机会。`, ...reasons].join(" ");
        })}>核对资质奖补</Button>}
        <label className={flow.field}>已有政策机会<select value={opportunity} onChange={event => setOpportunity(event.target.value)} disabled={busy}>
          <option value="">请选择</option>{data.opportunities?.map(option => <option key={option.id} value={option.id}>{option.title}</option>)}
        </select></label>
        <Button type="button" disabled={busy || !opportunity} onClick={() => void run(async () => {
          await api.writeFundingPipeline(companyId, "opportunities", {opportunity_id: opportunity});
          setOpportunity("");
          return "已登记资金事项。";
        })}>加入资金管线</Button>
      </div>}
      {!compact && !data.items?.length && <p className={content.meta}>暂无资金事项。可从已有政策机会开始。</p>}
      {!compact && data.items?.map(item => (
        <article className={content.card} key={item.id}>
          <div className={content.cardHeader}>
            <h3>{item.source.title}</h3><Badge tone={item.stage === "received" ? "success" : "neutral"}>{STAGES[item.stage]}</Badge>
          </div>
          {item.origin === "qualification" && <p className={content.meta}>资质联动 · 待企业核对</p>}
          <p>申报截止 {item.deadline ? deadline(item.deadline) : "待核对"} · 政策版本 {item.source.version}</p>
          <p className={content.meta}>政策生效 {item.source.effective_on ?? "待核对"} · 失效 {item.source.expires_on ?? "待核对"}</p>
          <details><summary>查看阶段日期</summary><ul>
            {STAGE_KEYS.filter(stage => item.stage_dates[stage]).map(stage => (
              <li key={stage}>{STAGES[stage]} · {item.stage_dates[stage]}</li>
            ))}
          </ul></details>
          {item.source.url && <a className={flow.link} href={item.source.url} target="_blank" rel="noreferrer">查看政策原文</a>}
          {item.source.anchor && <blockquote className={flow.evidenceQuote}>{item.source.anchor}</blockquote>}
          {item.amount_text && <details><summary>查看政策金额原文</summary>
            <p>{item.amount_text}{item.amount_max && ` · 政策上限 ¥${item.amount_max}`}</p>
          </details>}
          {item.proof_unavailable && <InlineAlert>有凭证失效，相应金额暂不计入汇总。可补充独立凭证后更正。</InlineAlert>}
          {(item.stage === "approved" || item.stage === "received") &&
            <p>获批 {funds(item.approved_amount)} · 已到账 {funds(item.received_amount)}</p>}
          <div className={flow.inlineMeta}>
            {item.opportunity_id && <a className={flow.link} href={`/opportunities/${encodeURIComponent(item.opportunity_id)}`}>打开政策机会</a>}
            {item.application_id && <a className={flow.link} href={`/applications/${encodeURIComponent(item.application_id)}`}>打开关联申报</a>}
            {item.approved_document_id && <a className={flow.link} href={`/documents?document=${encodeURIComponent(item.approved_document_id)}`}>查看获批凭证</a>}
            {item.received_document_id && <a className={flow.link} href={`/documents?document=${encodeURIComponent(item.received_document_id)}`}>查看到账凭证</a>}
          </div>
          {(item.stage === "discovered" || item.stage === "preparing") && data.can_edit && <div className={flow.inlineMeta}>
            <label className={flow.field}>关联企业申报<select disabled={busy} value={bindings[item.id] ?? item.application_id ?? ""}
              onChange={event => setBindings(current => ({...current, [item.id]: event.target.value}))}>
              <option value="">请选择同版本申报</option>
              {data.applications?.filter(option => option.policy_version_id === item.policy_version_id)
                .map(option => <option value={option.id} key={option.id}>{option.title}</option>)}
            </select></label>
            <Button type="button" variant="secondary" disabled={busy || !bindings[item.id]} onClick={() => void run(async () => {
              await api.writeFundingPipeline(companyId, `${encodeURIComponent(item.id)}/application`, {
                application_id: bindings[item.id], expected_updated_at: item.updated_at,
              }, "PUT");
              setBindings(current => ({...current, [item.id]: ""}));
              return "已关联申报。";
            })}>保存关联</Button>
          </div>}
          <div className={flow.toolbarActions}>
            {item.allowed_stages.map(stage => <Button type="button" variant="secondary" key={stage}
              disabled={busy || (stage === "submitted" && !item.application_id)} onClick={() => start(item, stage)}>
              {stage === item.stage || (item.stage === "received" && stage === "approved")
                ? `更正${STAGES[stage].slice(1)}记录` : `登记${STAGES[stage]}`}
            </Button>)}
          </div>
          {transition?.id === item.id && <form className={content.card} onSubmit={event => {
            event.preventDefault();
            void run(async () => {
              const {id, ...body} = transition;
              await api.writeFundingPipeline(companyId, `${encodeURIComponent(id)}/transitions`, {
                ...body, amount: body.amount || null, document_id: body.document_id || null,
                expected_updated_at: item.updated_at,
              });
              setTransition(null);
              return "资金阶段已保存。";
            });
          }}>
            <h4>核对{STAGES[transition.stage]}记录</h4>
            <label className={flow.field}>业务发生日期<input required type="date" value={transition.occurred_on} disabled={busy}
              onChange={event => setTransition({...transition, occurred_on: event.target.value})} /></label>
            <label className={flow.field}>核对说明<input required minLength={2} maxLength={240} value={transition.reference} disabled={busy}
              onChange={event => setTransition({...transition, reference: event.target.value})} /></label>
            {(transition.stage === "received" || transition.stage === "approved") && <>
              <label className={flow.field}>{transition.stage === "received" ? "累计到账金额（元）" : "确认获批金额（元）"}
                <input inputMode="decimal" required={transition.stage === "received"} value={transition.amount} disabled={busy}
                  onChange={event => setTransition({...transition, amount: event.target.value})} /></label>
              <label className={flow.field}>核对凭证<select required value={transition.document_id} disabled={busy}
                onChange={event => setTransition({...transition, document_id: event.target.value})}>
                <option value="">请选择本企业文件</option>{data.documents?.map(option => <option value={option.id} key={option.id}>{option.title}</option>)}
              </select></label>
            </>}
            <div className={flow.toolbarActions}>
              <Button type="submit" disabled={busy}>保存资金阶段</Button>
              <Button type="button" variant="secondary" disabled={busy} onClick={() => setTransition(null)}>取消</Button>
            </div>
          </form>}
        </article>
      ))}
    </div>}
  </section>;
}
