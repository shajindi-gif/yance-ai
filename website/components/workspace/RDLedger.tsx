"use client";

import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, {type IPImportResult, type RDExpenseData, type RDLedgerData, type RDProjectData, type RDStaffData} from "@/lib/api";

const PROJECT_STATUS = {planned: "计划中", active: "进行中", completed: "已完成", paused: "暂停"};
const EXPENSE_STATUS = {draft: "待客户确认", confirmed: "已确认", source_unavailable: "凭证失效", void: "已作废"};

type Edit = {id: string; updated_at: string};
type Form =
  | {type: "project"; values: RDProjectData; edit?: Edit}
  | {type: "expense"; values: RDExpenseData; edit?: Edit}
  | {type: "staff"; values: RDStaffData};

const initialProject: RDProjectData = {
  code: "", name: "", started_on: "", ended_on: null, budget: null, status: "active", description: null,
};

export default function RDLedger({companyId}: {companyId: string}) {
  const [data, setData] = useState<RDLedgerData | null>();
  const [month, setMonth] = useState("");
  const [revision, setRevision] = useState(0);
  const [form, setForm] = useState<Form | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<IPImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const activeMutation = useRef(false);
  const upload = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let active = true;
    api.getRDLedger(companyId, month).then(
      result => { if (active) setData(result); },
      failure => { if (active) setError(failure instanceof Error ? failure.message : "暂时无法读取研发台账。"); },
    );
    return () => { active = false; };
  }, [companyId, month, revision]);

  async function execute(operation: () => Promise<void>) {
    if (activeMutation.current) return;
    activeMutation.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await operation();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "操作失败，请重新读取后再试。");
    } finally {
      activeMutation.current = false;
      setBusy(false);
    }
  }

  function refreshed(message: string) {
    setRevision(value => value + 1);
    setNotice(message);
  }

  async function save() {
    if (!form) return;
    if (form.type === "staff") {
      await api.writeRD(companyId, "staff", form.values, "PUT");
    } else {
      const prefix = form.type === "project" ? "projects" : "expenses";
      const edit = form.edit;
      await api.writeRD(
        companyId, edit ? `${prefix}/${encodeURIComponent(edit.id)}` : prefix,
        edit ? {...form.values, expected_updated_at: edit.updated_at} : form.values,
        edit ? "PUT" : "POST",
      );
    }
    setForm(null);
    refreshed(form.type === "expense" ? "费用已保存，等待企业确认。" : "台账已保存。");
  }

  async function importFile(confirm: boolean) {
    if (!file || !data) return;
    const result = await api.importRDWorkbook(companyId, data.month, file, confirm ? preview?.sha256 : undefined);
    setPreview(result);
    if (confirm) {
      setFile(null);
      setPreview(null);
      if (upload.current) upload.current.value = "";
      refreshed(`导入完成，新增 ${result.inserted} 条待确认费用。`);
    }
  }

  async function download(target: "template" | "export") {
    if (!data) return;
    const blob = await api.downloadRDWorkbook(companyId, target, data.month);
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = target === "template" ? "研发费用导入模板.xlsx" : `研发支出辅助账-${data.month}.xlsx`;
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  if (data === null || (!data && !error)) return null;
  const inMonth = data && (!month || month === data.month);
  const projects = new Map(data?.projects.map(project => [project.id, project]));
  const projectOptions = data?.projects.map(project => <option value={project.id} key={project.id}>{project.code} · {project.name}</option>);

  return <section className={content.section} aria-labelledby="rd-ledger-title">
    <div className={content.sectionHeading}>
      <h2 id="rd-ledger-title">研发项目与费用台账</h2>
      <p>按会计月份登记费用和工时，核对凭证后确认。</p>
    </div>
    {error && <div>
      <InlineAlert>{error}</InlineAlert>
      <Button type="button" variant="secondary" disabled={busy} onClick={() => {
        setError("");
        setRevision(value => value + 1);
      }}>刷新研发台账</Button>
    </div>}
    {notice && <InlineAlert tone="info">{notice}</InlineAlert>}
    {data && <label className={flow.field}>会计月份<input type="month" value={month || data.month} disabled={busy || !!form}
      onChange={event => {
        if (!event.target.value) return;
        setMonth(event.target.value);
        setPreview(null);
        setNotice("");
      }} /></label>}
    {data && !inMonth && <p role="status">正在读取所选月份…</p>}
    {data && inMonth && <div className={content.stack}>
      <div className={content.card}>
        <h3>月度费用核对</h3>
        <p>原始归集 ¥{data.totals.recorded} · 客户已确认 ¥{data.totals.confirmed} · 待核对 ¥{data.totals.pending}</p>
        <p>高企认定口径 · 待核对</p>
        <p>加计扣除口径 · 待核对</p>
        <p className={content.meta}>{data.review.high_tech.reason}</p>
      </div>
      {data.can_edit && <div className={flow.toolbarActions}>
        <Button type="button" disabled={busy || !!form} onClick={() => setForm({type: "project", values: initialProject})}>新建研发项目</Button>
        <Button type="button" variant="secondary" disabled={busy || !!form || !data.projects.length}
          onClick={() => setForm({type: "expense", values: {project_id: data.projects[0].id, month: data.month,
            category: "personnel", amount: "", voucher_ref: "", source_document_id: null}})}>登记月度费用</Button>
        <Button type="button" variant="secondary" disabled={busy || !!form || !data.projects.length}
          onClick={() => setForm({type: "staff", values: {project_id: data.projects[0].id, month: data.month, staff_code: "", percentage: ""}})}>登记工时分摊</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={() => void execute(() => download("export"))}>导出辅助账 Excel</Button>
      </div>}
      {form && <form className={content.card} onSubmit={event => {event.preventDefault(); void execute(save);}}>
        <div className={content.stack}>
          {form.type === "project" && <>
            <h3>{form.edit ? "编辑研发项目" : "新建研发项目"}</h3>
            {(["code", "name"] as const).map(key => <label className={flow.field} key={key}>{key === "code" ? "项目代码" : "项目名称"}
              <input required maxLength={key === "code" ? 40 : 200} value={form.values[key]}
                onChange={event => setForm({...form, values: {...form.values, [key]: event.target.value}})} /></label>)}
            {(["started_on", "ended_on"] as const).map(key => <label className={flow.field} key={key}>{key === "started_on" ? "开始日期" : "结束日期"}
              <input type="date" required={key === "started_on"} value={form.values[key] || ""}
                onChange={event => setForm({...form, values: {...form.values, [key]: key === "ended_on" ? event.target.value || null : event.target.value}})} /></label>)}
            <label className={flow.field}>项目预算（元）<input inputMode="decimal" value={form.values.budget ?? ""}
              onChange={event => setForm({...form, values: {...form.values, budget: event.target.value || null}})} /></label>
            <label className={flow.field}>项目状态<select value={form.values.status}
              onChange={event => setForm({...form, values: {...form.values, status: event.target.value}})}>
              {Object.entries(PROJECT_STATUS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select></label>
            <label className={flow.field}>项目说明<input maxLength={1200} value={form.values.description || ""}
              onChange={event => setForm({...form, values: {...form.values, description: event.target.value || null}})} /></label>
          </>}
          {form.type !== "project" && <label className={flow.field}>归属项目<select value={form.values.project_id}
            onChange={event => setForm({...form, values: {...form.values, project_id: event.target.value}} as Form)}>{projectOptions}</select></label>}
          {form.type === "expense" && <>
            <label className={flow.field}>费用类别<select value={form.values.category}
              onChange={event => setForm({...form, values: {...form.values, category: event.target.value}})}>
              {Object.entries(data.categories).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select></label>
            <label className={flow.field}>费用金额（元）<input required inputMode="decimal" value={form.values.amount}
              onChange={event => setForm({...form, values: {...form.values, amount: event.target.value}})} /></label>
            <label className={flow.field}>凭证行号<input required maxLength={120} value={form.values.voucher_ref}
              onChange={event => setForm({...form, values: {...form.values, voucher_ref: event.target.value}})} /></label>
            <label className={flow.field}>企业凭证文件<select value={form.values.source_document_id || ""}
              onChange={event => setForm({...form, values: {...form.values, source_document_id: event.target.value || null}})}>
              <option value="">暂不关联</option>{data.documents.map(doc => <option value={doc.id} key={doc.id}>{doc.label}</option>)}
            </select></label>
          </>}
          {form.type === "staff" && <>
            <label className={flow.field}>人员内部代号<input required maxLength={24} value={form.values.staff_code}
              onChange={event => setForm({...form, values: {...form.values, staff_code: event.target.value}})} /></label>
            <label className={flow.field}>工时分摊比例（%）<input required inputMode="decimal" value={form.values.percentage}
              onChange={event => setForm({...form, values: {...form.values, percentage: event.target.value}})} /></label>
            <p className={content.meta}>同一人员代号在本月跨项目合计不得超过 100%。</p>
          </>}
          <div className={flow.toolbarActions}>
            <Button type="submit" disabled={busy}>保存台账记录</Button>
            <Button type="button" variant="secondary" disabled={busy} onClick={() => setForm(null)}>取消编辑</Button>
          </div>
        </div>
      </form>}
      <div className={content.card}>
        <h3>研发项目</h3>
        {!data.projects.length && <p className={content.meta}>暂无项目。费用和工时须关联本企业项目。</p>}
        {data.projects.map(({id, updated_at, ...project}) => <div className={flow.inlineMeta} key={id}>
          <strong>{project.code} · {project.name}</strong>
          {data.can_edit && <Button type="button" variant="secondary" disabled={busy || !!form}
            onClick={() => setForm({type: "project", values: project, edit: {id, updated_at}})}>编辑项目</Button>}
        </div>)}
      </div>
      {data.can_edit && <details className={content.card}>
        <summary>批量导入费用 Excel</summary>
        <div className={flow.toolbarActions}>
          <Button type="button" variant="secondary" disabled={busy} onClick={() => void execute(() => download("template"))}>下载费用模板</Button>
        </div>
        <label className={flow.field}>选择费用文件<input type="file" accept=".xlsx" ref={upload} disabled={busy}
          onChange={event => {setFile(event.target.files?.[0] || null); setPreview(null);}} /></label>
        <div className={flow.toolbarActions}>
          <Button type="button" variant="secondary" disabled={busy || !file} onClick={() => void execute(() => importFile(false))}>预检文件</Button>
          {preview?.can_commit && <Button type="button" disabled={busy || !file}
            onClick={() => void execute(() => importFile(true))}>确认导入费用</Button>}
        </div>
        {preview && <ul>{preview.rows.length ? preview.rows.map(row => (
          <li key={row.row}>第 {row.row} 行 · {row.status === "ready" ? "可导入" : row.status === "unchanged" ? "已存在" : row.message}</li>
        )) : <li>文件没有可核对的费用数据。</li>}</ul>}
      </details>}
      <div className={content.card}>
        <h3>当月费用明细</h3>
        {!data.expenses.length && <p className={content.meta}>当月暂无费用。</p>}
        {data.expenses.map(({id, updated_at, status, source, ...expense}) => <article className={content.card} key={id}>
          <strong>{expense.voucher_ref} · ¥{expense.amount}</strong>
          <p>{projects.get(expense.project_id)?.code} · {data.categories[expense.category]} · {source === "excel" ? "Excel" : "手工"}</p>
          <Badge tone={status === "confirmed" ? "success" : "neutral"}>{EXPENSE_STATUS[status]}</Badge>
          {expense.source_document_id && <a className={flow.link}
            href={`/documents?document=${encodeURIComponent(expense.source_document_id)}`}>查看凭证</a>}
          {status !== "void" && <div className={flow.toolbarActions}>
            {data.can_edit && <Button type="button" variant="secondary" disabled={busy || !!form}
              onClick={() => setForm({type: "expense", values: expense, edit: {id, updated_at}})}>更正费用</Button>}
            {data.can_review && status === "draft" && <Button type="button" disabled={busy} onClick={() => void execute(async () => {
              await api.writeRD(companyId, `expenses/${encodeURIComponent(id)}/review`, {status: "confirmed", expected_updated_at: updated_at});
              refreshed("已确认该笔费用。");
            })}>确认费用明细</Button>}
            {data.can_review && <Button type="button" variant="secondary" disabled={busy} onClick={() => {
              if (!window.confirm("本条费用作废后保留历史记录，并退出月度合计。确认作废？")) return;
              void execute(async () => {
                await api.writeRD(companyId, `expenses/${encodeURIComponent(id)}/review`, {status: "void", expected_updated_at: updated_at});
                refreshed("费用已作废。");
              });
            }}>作废费用</Button>}
          </div>}
        </article>)}
      </div>
      <div className={content.card}>
        <h3>当月工时分摊</h3>
        {!data.staff.length && <p className={content.meta}>当月暂无工时分摊。</p>}
        {data.staff.map(item => <div className={flow.inlineMeta} key={item.id}>
          <span>{item.staff_code} · {projects.get(item.project_id)?.code} · {item.percentage}%</span>
          {data.can_edit && <Button type="button" variant="secondary" disabled={busy || !!form}
            onClick={() => setForm({type: "staff", values: {project_id: item.project_id, month: data.month,
              staff_code: item.staff_code, percentage: item.percentage}})}>更新分摊</Button>}
        </div>)}
      </div>
    </div>}
  </section>;
}
