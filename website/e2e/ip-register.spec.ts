import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const token = process.env.YANCE_E3_SYNTHETIC_TOKEN ?? "";
const company = process.env.YANCE_E3_SYNTHETIC_COMPANY ?? "";

test("records company IP, links the source and exports the register", async ({page, baseURL}) => {
  test.skip(!token || !company, "Requires the isolated E3 server and synthetic company");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
  await page.addInitScript(session => localStorage.setItem("yance_token", session), token);
  await page.setViewportSize({width: 390, height: 900});
  await page.goto(`/companies/${encodeURIComponent(company)}`);
  const register = page.getByRole("region", {name: "知识产权台账"});
  await register.getByRole("button", {name: "登记知识产权"}).click();
  await register.getByLabel("权利编号").fill("0002026.01");
  await register.getByLabel("权利名称").fill("合成知识产权");
  await register.getByLabel("登记状态").selectOption("active");
  await register.getByLabel("来源证书文件").selectOption({label: "合成企业证明.pdf"});
  await register.getByRole("checkbox", {name: "合成研发平台"}).check();
  await register.getByRole("button", {name: "确认保存记录"}).click();
  await expect(register.getByRole("heading", {name: "合成知识产权"})).toBeVisible();
  await page.reload();
  const entry = register.getByRole("article").filter({has: page.getByRole("heading", {name: "合成知识产权"})});
  await expect(entry.getByText("关联产品 合成研发平台")).toBeVisible();
  await expect(entry.getByRole("link", {name: "查看证书文件"})).toHaveAttribute("href", /\/documents\?document=/);
  await expect(entry.getByText(/年费 暂无登记/)).toBeVisible();
  const [download] = await Promise.all([
    page.waitForEvent("download"), register.getByRole("button", {name: "导出台账 Excel"}).click(),
  ]);
  const downloadedPath = await download.path();
  expect(downloadedPath).toBeTruthy();
  expect((await readFile(downloadedPath!)).subarray(0, 4)).toEqual(Buffer.from([0x50, 0x4b, 0x03, 0x04]));
  await entry.getByRole("link", {name: "查看证书文件"}).click();
  await expect(page.getByRole("heading", {name: "解析与企业智能"})).toBeVisible();
});
