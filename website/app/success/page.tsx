'use client';

import { Suspense, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import Link from 'next/link';
import api, { type Order } from '@/lib/api';
import pageStyles from './page.module.css';

function PaymentResult() {
  const params = useSearchParams();
  const id = params.get('order');
  const outTradeNo = params.get('out_trade_no');
  const reference = id || outTradeNo;
  const [resolvedReference, setResolvedReference] = useState<string | null>(null);
  const [order, setOrder] = useState<Order | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setLoading(true); setError('');
    const signedIn = api.isAuthenticated();
    setAuthenticated(signedIn);
    if (!signedIn) { setLoading(false); return; }
    const lookup = id
      ? api.getOrders().then(rows => rows.find(row => row.id === id) ?? null)
      : outTradeNo ? api.getOrderByNumber(outTradeNo) : Promise.resolve(null);
    lookup.then(async current => {
      if (!active) return;
      if (current && ['created', 'pending'].includes(current.status)) {
        try {
          const checkout = await api.getCheckoutState(current.id);
          if (checkout.provider === 'alipay') {
            const result = await api.queryAlipayOrder(current.id);
            if (result.status === 'paid') current = {...current, status: 'paid'};
          }
        } catch {
          // Keep a pending order visible while the signed query is unavailable.
        }
      }
      if (!active) return;
      setResolvedReference(reference);
      setOrder(current ?? null);
      if (current && ['created','pending'].includes(current.status) && retry < 20) timer = setTimeout(() => setRetry(v=>v+1), 3000);
      if (!current) setError('未找到当前账号可查看的这笔订单，请前往订单列表核对。');
    }).catch(() => { if (active) setError('暂时无法读取付款结果，请稍后刷新；请勿重复付款。'); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; if (timer) clearTimeout(timer); };
  }, [id, outTradeNo, reference, retry]);
  const currentOrder = reference && resolvedReference === reference ? order : null;
  const paid = currentOrder?.status === 'paid';
  const materialProject = currentOrder?.resource_type === "b1_material_pack" ? currentOrder.resource_id : null;
  const isAnnual = currentOrder?.resource_type === "company_subscription";
  const labels: Record<string,string> = {created:'等待付款确认',pending:'等待付款确认',expired:'付款时限已过',cancelled:'订单已取消',refunded:'订单已退款',failed:'付款未完成'};
  return <main className={pageStyles.section}>
    <section className={pageStyles.section2} aria-busy={loading}>
      <h1 className={pageStyles.heading}>{loading && !currentOrder ? '正在核对付款结果…' : paid ? '付款已确认' : labels[currentOrder?.status ?? ''] ?? '核对订单结果'}</h1>
      {error && <p role="alert">{error}</p>}
      {authenticated === null ? <p role="status">正在读取登录状态…</p> : !authenticated ? <p><Link href={`/login?next=${encodeURIComponent('/success?' + params.toString())}`}>登录后查看订单</Link></p> : <>
        {currentOrder && <p>订单号：{currentOrder.order_no} · ¥{Number(currentOrder.amount).toFixed(2)}</p>}
        <p role="status">{paid ? (isAnnual ? '请前往账务页查看本企业的年付服务期限，或申请开票。' : materialProject ? '材料包权益已生效，请回到申报项目生成工作稿。' : '可以前往报告页获取本订单授权的交付物，并在发票页申请开票。') : '若已完成付款，请稍后刷新确认。返回此页本身不会更改订单或授予权益。'}</p>
        {!paid && <button type="button" className="yc-btn-primary" disabled={loading} onClick={()=>setRetry(v=>v+1)}>{loading ? '正在核对…' : '刷新付款结果'}</button>}
      </>}
      <div className={pageStyles.layout}>
        <Link href="/orders">查看订单</Link>
        {paid && <>{isAnnual ? <Link href="/billing">查看年付服务</Link> : materialProject ? <Link href={`/applications/${encodeURIComponent(materialProject)}`}>进入申报项目</Link> : <Link href="/reports">获取报告 →</Link>}<Link href="/billing">申请开票</Link></>}
      </div>
    </section>
  </main>;
}
export default function PaymentReturnPage() { return <Suspense fallback={<p role="status">正在读取订单…</p>}><PaymentResult /></Suspense>; }
