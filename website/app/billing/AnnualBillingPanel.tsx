"use client";

import { useEffect, useRef, useState } from "react";
import PaymentQr from "@/components/PaymentQr";
import { Button } from "@/components/ui/Button";
import { ButtonLink } from "@/components/ui/ButtonLink";
import { InlineAlert } from "@/components/ui/InlineAlert";
import styles from "@/components/workspace/Enterprise.module.css";
import api, { type AnnualBilling, type Order } from "@/lib/api";

const statusLabel: Record<string, string> = { active: "有效", scheduled: "待续期", expired: "已到期", refunded: "已退款" };
const money = (amount: number, currency: string) => new Intl.NumberFormat("zh-CN", { style: "currency", currency }).format(amount);
const date = (value: string) => new Date(value).toLocaleString("zh-CN", {
  timeZone: "Asia/Shanghai", dateStyle: "medium", timeStyle: "short",
});

export function AnnualBillingPanel() {
  const [data, setData] = useState<AnnualBilling | null>(null);
  const [companyId, setCompanyId] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [qr, setQr] = useState<{orderId: string; url: string; expiresAt: string} | null>(null);
  const [notice, setNotice] = useState("");
  const [refresh, setRefresh] = useState(0);
  const inFlight = useRef(false);
  const attempts = useRef<Record<string, string>>({});
  const localOrders = useRef<Record<string, Order>>({});

  useEffect(() => {
    let active = true;
    api.getAnnualBilling().then(
      result => {
        if (!active) return;
        for (const [company, order] of Object.entries(localOrders.current)) {
          if (!result.open_orders.some(open => open.id === order.id)) {
            delete localOrders.current[company];
            delete attempts.current[company];
          }
        }
        setData(result);
      },
      failure => { if (active) setError(failure instanceof Error ? failure.message : "暂时无法读取年付资料"); },
    );
    return () => { active = false; };
  }, [refresh]);

  const activeCompany = companyId || data?.companies[0]?.id || "";
  const company = data?.companies.find(item => item.id === activeCompany);
  const pending = data?.open_orders.find(order => order.resource_id === activeCompany);
  const prepare = async (provider: "alipay" | "wechat") => {
    if (!data?.offer || !activeCompany || inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError(""); setNotice(""); setQr(null);
    try {
      const key = attempts.current[activeCompany] ?? crypto.randomUUID();
      attempts.current[activeCompany] = key;
      const order = pending ?? localOrders.current[activeCompany] ?? await api.createAnnualOrder(activeCompany, key);
      localOrders.current[activeCompany] = order;
      setRefresh(value => value + 1);
      if (!pending && (Number(order.amount) !== Number(data.offer.amount) || order.currency !== data.offer.currency)) {
        setNotice("服务端报价已更新，请核对订单金额后再确认付款。");
        return;
      }
      if (provider === "alipay") {
        const checkout = await api.openAnnualAlipay(order.id);
        window.location.assign(checkout.url);
      } else {
        const payment = await api.createWechatNativeOrder(order.id);
        setQr({orderId: order.id, url: payment.code_url, expiresAt: payment.expires_at});
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法启动付款");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  const verify = async () => {
    if (!qr || inFlight.current) return;
    inFlight.current = true;
    setBusy(true); setError("");
    try {
      const result = await api.queryWechatOrder(qr.orderId);
      if (result.status === "paid") {
        delete attempts.current[activeCompany];
        delete localOrders.current[activeCompany];
        setQr(null); setNotice("付款已确认，正在更新本企业的服务期限。");
        setRefresh(value => value + 1);
      } else {
        setNotice("付款暂未确认，请稍后核对。");
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "暂时无法核对付款");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  };

  return <section className={styles.panel} aria-label="企业年付服务">
    <div className={styles.panelHeader}><div><h2>企业年付服务</h2><p>有效期和提醒按所选企业计算。续费由企业管理员手动确认。</p></div></div>
    {error ? <InlineAlert tone="error">{error}</InlineAlert> : null}
    {notice ? <InlineAlert tone="info">{notice}</InlineAlert> : null}
    {!data && !error ? <p role="status">正在读取企业年付服务…</p> : null}
    {data?.companies.length ? <>
      <label>选择企业 <select value={activeCompany} disabled={busy} onChange={event => {
        setCompanyId(event.target.value); setQr(null); setNotice(""); setError("");
      }}>
        {data.companies.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
      </select></label>
      <ul className={styles.featureList}>{data.terms.filter(term => term.company_id === activeCompany).map(term => (
        <li key={term.order_id}>{term.plan_name} · {statusLabel[term.status] ?? term.status} · {date(term.starts_at)} 至 {date(term.expires_at)}</li>
      ))}</ul>
      {data.offer && company ? <>
        <p>{company.name} · 资质陪跑一年 · {money(Number(pending?.amount ?? data.offer.amount), pending?.currency ?? data.offer.currency)}</p>
        {pending ? <ButtonLink variant="secondary" href={`/success?order=${encodeURIComponent(pending.id)}`}>核对已有订单</ButtonLink> : null}
        <Button disabled={busy || !!qr} onClick={() => void prepare("alipay")}>用支付宝付款</Button>
        <Button disabled={busy || !!qr} variant="secondary" onClick={() => void prepare("wechat")}>用微信付款</Button>
      </> : null}
      {qr ? <div><PaymentQr value={qr.url} /><p>付款码有效至 {date(qr.expiresAt)}</p>
        <Button disabled={busy} onClick={() => void verify()}>核对微信付款</Button>
        <Button disabled={busy} variant="secondary" onClick={() => setQr(null)}>返回付款选项</Button>
      </div> : null}
    </> : null}
    {error ? <Button variant="secondary" disabled={busy} onClick={() => { setError(""); setRefresh(value => value + 1); }}>刷新年付服务</Button> : null}
  </section>;
}
