"use client";

import { useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { InlineAlert } from "@/components/ui/InlineAlert";
import flow from "@/components/workspace/CoreWorkflow.module.css";
import content from "@/components/workspace/WorkspaceContent.module.css";
import api, { type IPAsset, type IPAssetData, type IPImportResult, type IPRegisterData } from "@/lib/api";

export const IP_KIND: Record<string, string> = {
  invention: "发明专利", utility_model: "实用新型", design: "外观设计",
  software: "软件著作权", layout: "集成电路布图设计", other: "其他",
};
export const IP_ACQUISITION: Record<string, string> = {
  self: "自主研发", assigned: "受让", donated: "受赠", merger: "并购", other: "其他",
};
const PATENTS = new Set(["invention", "utility_model", "design"]);
const STATUS: Record<string, string> = {pending: "申请中", active: "有效", expired: "已到期", inactive: "已失效"};
const DATE_FIELDS = [
  ["filed_on", "申请日期"], ["granted_on", "授权日期"],
  ["expires_on", "到期日期"], ["next_fee_due_on", "下次年费日期"],
] as const;
const EMPTY: IPAssetData = {
  kind: "invention", number: "", title: "", status: "pending", acquisition: null,
  filed_on: null, granted_on: null, expires_on: null, next_fee_due_on: null,
  source_document_id: null, products: [],
};

export default function IPRegister({ companyId, refreshKey, onChanged }: {
  companyId: string; refreshKey: number; onChanged: () => void;
}) {
  const [data, setData] = useState<IPRegisterData | null>();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [revision, setRevision] = useState(0);
  const [edited, setEdited] = useState<IPAsset | null>(null);
  const [draft, setDraft] = useState<IPAssetData | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<IPImportResult | null>(null);
  const running = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let active = true;
    api.getIPRegister(companyId).then(
      result => { if (active) setData(result); },
      failure => { if (active) setError(failure instanceof Error ? failure.message : "台账暂不可用。"); },
    );
    return () => { active = false; };
  }, [companyId, refreshKey, revision]);

  async function execute(operation: () => Promise<void>) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await operation();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法操作台账，请重试。");
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  function setField<K extends keyof IPAssetData>(key: K, value: IPAssetData[K]) {
    setDraft(current => current ? {...current, [key]: value} : current);
  }

  async function save() {
    if (!draft) return;
    await api.saveIPAsset(companyId, draft, edited ?? undefined);
    setDraft(null);
    setEdited(null);
    setNotice("知识产权记录已保存。");
    onChanged();
  }

  async function importFile(confirm: boolean) {
    if (!file) return;
    const result = await api.importIPWorkbook(companyId, file, confirm ? preview?.sha256 : undefined);
    setPreview(result);
    if (confirm) {
      setNotice(`导入完成，新增 ${result.inserted} 条。`);
      setFile(null);
      setPreview(null);
      if (fileInput.current) fileInput.current.value = "";
      onChanged();
    }
  }

  async function download(version: "template" | "export") {
    const blob = await api.downloadIPWorkbook(companyId, version);
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = version === "template" ? "知识产权台账模板.xlsx" : "知识产权台账.xlsx";
    document.body.append(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  if (data === null || (!data && !error)) return null;

  return <section className={content.section} aria-labelledby="ip-register-title">
    <div className={content.sectionHeading}>
      <h2 id="ip-register-title">知识产权台账</h2>
      <p>登记权利、关联产品和证书，按登记的到期及年费日期提醒。</p>
    </div>
    {error && <div>
      <InlineAlert>{error}</InlineAlert>
      <Button type="button" variant="secondary" disabled={busy} onClick={() => {
        setError("");
        setRevision(value => value + 1);
      }}>重新读取台账</Button>
    </div>}
    {notice && <InlineAlert tone="info">{notice}</InlineAlert>}
    {data && <>
      {data.can_edit && <div className={flow.toolbarActions}>
        <Button type="button" disabled={busy || !!draft} onClick={() => {setEdited(null); setDraft(EMPTY);}}>登记知识产权</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={() => void execute(() => download("template"))}>下载导入模板</Button>
        <Button type="button" variant="secondary" disabled={busy} onClick={() => void execute(() => download("export"))}>导出台账 Excel</Button>
      </div>}
      {draft && data.can_edit && <form className={content.card} onSubmit={event => {event.preventDefault(); void execute(save);}}>
        <h3>{edited ? "编辑知识产权" : "登记知识产权"}</h3>
        <div className={content.stack}>
          <label className={flow.field}>类别<select value={draft.kind} onChange={event => {
            const kind = event.target.value;
            setDraft({...draft, kind, next_fee_due_on: PATENTS.has(kind) ? draft.next_fee_due_on : null});
          }}>
            {Object.entries(IP_KIND).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label>
          <label className={flow.field}>权利编号<input required maxLength={100} value={draft.number} onChange={event => setField("number", event.target.value)} /></label>
          <label className={flow.field}>权利名称<input required maxLength={240} value={draft.title} onChange={event => setField("title", event.target.value)} /></label>
          <label className={flow.field}>登记状态<select value={draft.status} onChange={event => {
            const status = event.target.value;
            setDraft({...draft, status, next_fee_due_on: status === "active" ? draft.next_fee_due_on : null});
          }}>
            {Object.entries(STATUS).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label>
          <label className={flow.field}>取得方式<select value={draft.acquisition ?? ""} onChange={event => setField("acquisition", event.target.value || null)}>
            <option value="">待补充</option>{Object.entries(IP_ACQUISITION).map(([key, label]) => <option value={key} key={key}>{label}</option>)}</select></label>
          {DATE_FIELDS.map(([key, label]) => <label className={flow.field} key={key}>{label}<input type="date"
            disabled={busy || (key === "next_fee_due_on" && (!PATENTS.has(draft.kind) || draft.status !== "active"))}
            value={draft[key] ?? ""} onChange={event => setField(key, event.target.value || null)} /></label>)}
          <label className={flow.field}>来源证书文件<select value={draft.source_document_id ?? ""} onChange={event => setField("source_document_id", event.target.value || null)}>
            <option value="">待补充</option>
            {data.documents.map(doc => <option value={doc.id} key={doc.id}>{doc.label}</option>)}
          </select></label>
          {data.documents.find(doc => doc.id === draft.source_document_id)?.candidate_titles?.map(title => (
            <Button type="button" variant="secondary" key={title} onClick={() => setField("title", title)}>带入已复核名称「{title}」</Button>
          ))}
          <fieldset>
            <legend>关联主营产品或服务</legend>
            {data.products.length ? data.products.map(product => <div key={product}>
              <label><input type="checkbox" checked={draft.products.includes(product)} onChange={event => {
                setField("products", event.target.checked ? [...draft.products, product] : draft.products.filter(value => value !== product));
              }} /> {product}</label>
            </div>) : <p className={content.meta}>在企业资料的研发与产品步骤中保存产品后即可关联。</p>}
          </fieldset>
          <div className={flow.toolbarActions}>
            <Button type="submit" disabled={busy}>确认保存记录</Button>
            <Button type="button" variant="secondary" disabled={busy} onClick={() => {setDraft(null); setEdited(null);}}>取消</Button>
          </div>
        </div>
      </form>}
      {data.can_edit && <details className={content.card}>
        <summary>批量导入 Excel</summary>
        <label className={flow.field}>选择台账文件<input type="file" accept=".xlsx" ref={fileInput} disabled={busy}
          onChange={event => {setFile(event.target.files?.[0] ?? null); setPreview(null);}} /></label>
        <div className={flow.toolbarActions}>
          <Button type="button" variant="secondary" disabled={!file || busy} onClick={() => void execute(() => importFile(false))}>预检文件</Button>
          {preview?.can_commit && <Button type="button" disabled={!file || busy}
            onClick={() => void execute(() => importFile(true))}>确认导入</Button>}
        </div>
        {preview && <ul>
          {!preview.rows.length && <li>模板中暂无数据。</li>}
          {preview.rows.map(row => <li key={row.row}>第 {row.row} 行 · {row.status === "ready" ? "可导入" : row.status === "unchanged" ? "已存在" : row.message}</li>)}
        </ul>}
      </details>}
      {!data.items.length && <p className={content.meta}>暂无登记。可从一件正在使用的权利开始。</p>}
      <div className={content.stack}>{data.items.map(asset => <article className={content.card} key={asset.id}>
        <h3>{asset.title}</h3>
        <div className={flow.inlineMeta}>
          <Badge tone="neutral">{STATUS[asset.effective_status] ?? asset.status}</Badge>
          <span>{IP_KIND[asset.kind]} · {asset.number}</span>
          {asset.acquisition && <span>{IP_ACQUISITION[asset.acquisition]}</span>}
        </div>
        <p>到期 {asset.expires_on || "待补充"} · 年费 {asset.next_fee_due_on || "暂无登记"}</p>
        {asset.products.length > 0 && <p>关联产品 {asset.products.join("、")}</p>}
        {asset.source_document_id ? <a className={flow.link} href={`/documents?document=${encodeURIComponent(asset.source_document_id)}`}>查看证书文件</a>
          : <p className={content.meta}>{asset.source_status === "unavailable" ? "证书来源已失效" : "证书来源待补充"}</p>}
        {data.can_edit && <Button type="button" variant="secondary" disabled={busy || !!draft}
          onClick={() => {
            const {id, updated_at, source_status, effective_status, ...values} = asset;
            setEdited({...values, id, updated_at, source_status, effective_status});
            setDraft({...values, products: values.products.filter(product => data.products.includes(product))});
          }}>编辑记录</Button>}
      </article>)}</div>
    </>}
  </section>;
}
