import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const token = process.env.YANCE_E4_SYNTHETIC_TOKEN ?? "";
const company = process.env.YANCE_E4_SYNTHETIC_COMPANY ?? "";
const fixture = process.env.YANCE_E4_IMPORT_FILE ?? "";

test("reconciles a month from recorded and imported RD expenses", async ({page, baseURL}) => {
  test.skip(!token || !company || !fixture, "Requires the isolated E4 service and workbook");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
  await page.addInitScript(session => localStorage.setItem("yance_token", session), token);
  await page.setViewportSize({width: 390, height: 900});
  await page.goto(`/companies/${encodeURIComponent(company)}`);
  const ledger = page.getByRole("region", {name: "研发项目与费用台账"});
  await ledger.getByLabel("会计月份").fill("2026-12");
  await ledger.getByRole("button", {name: "新建研发项目"}).click();
  await ledger.getByLabel("项目代码").fill("RD01");
  await ledger.getByLabel("项目名称").fill("合成研发项目");
  await ledger.getByLabel("开始日期").fill("2026-12-01");
  await ledger.getByRole("button", {name: "保存台账记录"}).click();
  await ledger.getByRole("button", {name: "登记月度费用"}).click();
  await ledger.getByLabel("费用金额（元）").fill("0.10");
  await ledger.getByLabel("凭证行号").fill("001");
  await ledger.getByRole("button", {name: "保存台账记录"}).click();
  await ledger.getByRole("button", {name: "确认费用明细"}).click();
  await expect(ledger.getByText(/客户已确认 ¥0.10/)).toBeVisible();

  await ledger.getByRole("button", {name: "登记工时分摊"}).click();
  await ledger.getByLabel("人员内部代号").fill("STAFF-01");
  await ledger.getByLabel("工时分摊比例（%）").fill("60.00");
  await ledger.getByRole("button", {name: "保存台账记录"}).click();
  await expect(ledger.getByText("STAFF-01 · RD01 · 60.00%")).toBeVisible();

  await ledger.getByText("批量导入费用 Excel").click();
  await ledger.getByLabel("选择费用文件").setInputFiles(fixture);
  await ledger.getByRole("button", {name: "预检文件"}).click();
  await expect(ledger.getByText("第 2 行 · 可导入")).toBeVisible();
  await ledger.getByRole("button", {name: "确认导入费用"}).click();
  await expect(ledger.getByText(/原始归集 ¥0.30 · 客户已确认 ¥0.10 · 待核对 ¥0.20/)).toBeVisible();
  await page.reload();
  await ledger.getByLabel("会计月份").fill("2026-12");
  await expect(ledger.getByText(/原始归集 ¥0.30/)).toBeVisible();
  await expect(ledger.getByText("高企认定口径 · 待核对")).toBeVisible();
  await expect(ledger.getByText("加计扣除口径 · 待核对")).toBeVisible();

  const [download] = await Promise.all([
    page.waitForEvent("download"), ledger.getByRole("button", {name: "导出辅助账 Excel"}).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/2026-12\.xlsx$/);
  const exported = await download.path();
  expect((await readFile(exported!)).subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04]));
});
