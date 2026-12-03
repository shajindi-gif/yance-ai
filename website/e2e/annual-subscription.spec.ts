import { expect, test } from "@playwright/test";

test("annual billing is gated and company checkout can recover a confirmed payment", async ({ page }) => {
  let enabled = false;
  let paid = false;
  let orderRequests = 0;
  const order = {
    id: "synthetic-annual-order", order_no: "SYNTHETIC", product_code: "QUALIFICATION_TRACKING_ANNUAL",
    amount: 2980, currency: "CNY", resource_type: "company_subscription", resource_id: "company-b", status: "created",
  };

  await page.addInitScript(() => localStorage.setItem("yance_token", "synthetic-annual-contract"));
  await page.route("**/*", route => {
    const target = new URL(route.request().url());
    return ["127.0.0.1", "localhost"].includes(target.hostname) ? route.continue() : route.abort();
  });
  await page.route("**/api/v1/**", async route => {
    const path = new URL(route.request().url()).pathname;
    if (path === "/api/v1/billing/overview") return route.fulfill({json: {
      annual_pilot_enabled: enabled, paid_plan_checkout_available: false,
      usage: [], orders: [], plan: {code: "free", name: "免费"},
      subscription: {status: "active", current_period_start: "2026-12-01T00:00:00Z", current_period_end: "2027-01-01T00:00:00Z"},
    }});
    if (path === "/api/v1/billing/annual") return route.fulfill({json: {
      companies: [{id: "company-a", name: "合成企业甲"}, {id: "company-b", name: "合成企业乙"}],
      offer: {plan_code: "qualification_tracking", amount: 2980, currency: "CNY"},
      open_orders: orderRequests && !paid ? [order] : [],
      terms: paid ? [{company_id: "company-b", order_id: order.id, plan_name: "资质陪跑",
                      starts_at: "2026-12-01T00:00:00Z", expires_at: "2027-12-01T00:00:00Z", status: "active"}] : [],
    }});
    if (path === "/api/v1/billing/annual/orders") {
      orderRequests++;
      expect(route.request().postDataJSON().company_id).toBe("company-b");
      return route.fulfill({status: 201, json: order});
    }
    if (path === "/api/v1/payments/wechat/native") return route.fulfill({json: {
      code_url: "weixin://wxpay/bizpayurl?pr=synthetic-annual-qr", expires_at: "2026-12-01T12:00:00Z",
    }});
    if (path === "/api/v1/payments/wechat/query") {
      paid = true;
      return route.fulfill({json: {status: "paid"}});
    }
    if (path === "/api/v1/billing/plans") return route.fulfill({json: {items: []}});
    if (path === "/api/v1/invoices") return route.fulfill({json: []});
    return route.fulfill({status: 404, json: {}});
  });

  await page.goto("/billing");
  await expect(page.getByRole("heading", {name: "用量与账单"})).toBeVisible();
  await expect(page.getByRole("region", {name: "企业年付服务"})).toHaveCount(0);
  enabled = true;
  await page.reload();
  const panel = page.getByRole("region", {name: "企业年付服务"});
  await panel.getByRole("combobox").selectOption("company-b");
  await expect(panel.getByText(/合成企业乙 · 资质陪跑一年/)).toBeVisible();
  expect(orderRequests).toBe(0);
  await panel.getByRole("button", {name: "用微信付款"}).click();
  await expect(panel.getByRole("img", {name: "微信支付的二维码"})).toBeVisible();
  await page.reload();
  await panel.getByRole("combobox").selectOption("company-b");
  await expect(panel.getByRole("link", {name: "核对已有订单"})).toHaveAttribute("href", "/success?order=synthetic-annual-order");
  await panel.getByRole("button", {name: "用微信付款"}).click();
  await expect(panel.getByRole("img", {name: "微信支付的二维码"})).toBeVisible();
  await panel.getByRole("button", {name: "核对微信付款"}).click();
  await expect(panel.getByText(/资质陪跑 · 有效/)).toBeVisible();
  expect(orderRequests).toBe(1);
});
