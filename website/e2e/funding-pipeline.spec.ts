import {expect, test} from "@playwright/test";

const token = process.env.YANCE_E5_SYNTHETIC_TOKEN ?? "";
const companyId = process.env.YANCE_E5_SYNTHETIC_COMPANY ?? "";
const date = process.env.YANCE_E5_BUSINESS_DATE ?? "";

test("records a funding opportunity, application, award, and receipt", async ({page, baseURL}) => {
  test.skip(!token || !companyId || !date, "Requires the isolated E5 service and fixtures");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
  await page.addInitScript(session => localStorage.setItem("yance_token", session), token);
  await page.setViewportSize({width: 390, height: 900});
  await page.goto(`/companies/${encodeURIComponent(companyId)}`);
  const pipeline = page.getByRole("region", {name: "企业资金管线"});
  await pipeline.getByLabel("已有政策机会").selectOption({label: "合成资金政策"});
  await pipeline.getByRole("button", {name: "加入资金管线"}).click();
  const item = pipeline.getByRole("article").filter({has: page.getByRole("heading", {name: "合成资金政策"})});
  await item.getByLabel("关联企业申报").selectOption({label: "合成资金政策的申报"});
  await item.getByRole("button", {name: "保存关联"}).click();
  await expect(item.getByRole("link", {name: "打开关联申报"})).toBeVisible();

  for (const stage of ["准备中", "已提交", "已获批", "已到账"]) {
    await item.getByRole("button", {name: `登记${stage}`, exact: true}).click();
    await item.getByLabel("业务发生日期").fill(date);
    await item.getByLabel("核对说明").fill("合成业务核对");
    if (stage === "已获批") {
      await item.getByLabel("确认获批金额（元）").fill("100.10");
      await item.getByLabel("核对凭证").selectOption({label: "合成获批证明.pdf"});
    }
    if (stage === "已到账") {
      await item.getByLabel("累计到账金额（元）").fill("20.05");
      await item.getByLabel("核对凭证").selectOption({label: "合成到账凭证.pdf"});
    }
    await item.getByRole("button", {name: "保存资金阶段"}).click();
    await expect(item.getByText(stage, {exact: true})).toBeVisible();
  }
  await page.reload();
  await expect(pipeline.getByText("获批 ¥100.10 · 累计到账 ¥20.05")).toBeVisible();
  await item.getByRole("link", {name: "查看到账凭证"}).click();
  await expect(page.getByRole("heading", {name: "解析与企业智能"})).toBeVisible();
});
