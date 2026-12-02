import { expect, test } from "@playwright/test";

const token = process.env.YANCE_E2_SYNTHETIC_TOKEN ?? "";
const company = process.env.YANCE_E2_SYNTHETIC_COMPANY ?? "";

test("reviews company evidence from a qualification and returns to the source file", async ({page, baseURL}) => {
  test.skip(!token || !company, "Requires the isolated E2 server and synthetic company");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route => new URL(route.request().url()).origin === origin.origin
    ? route.continue() : route.abort());
  await page.addInitScript(session => localStorage.setItem("yance_token", session), token);
  await page.setViewportSize({width: 390, height: 900});
  await page.goto(`/companies/${encodeURIComponent(company)}`);
  const card = page.getByRole("article").filter({has: page.getByRole("heading", {name: "高新技术企业", exact: true})});
  const criterion = card.getByText("科技人员占职工总数比例", {exact: true}).locator("xpath=../..");
  await criterion.getByRole("button", {name: "创建补证任务"}).click();
  await criterion.getByRole("link", {name: "查看补证任务"}).click();
  await page.getByRole("link", {name: "返回企业资料"}).click();
  await criterion.getByText("缺企业证据 · 管理企业证据").click();
  await criterion.getByLabel("选择证明").selectOption({label: "建议 · 合成企业证明.pdf · 第 2 页"});
  await criterion.getByRole("button", {name: "提交关联"}).click();
  await expect(criterion.getByText("证据待确认", {exact: true})).toBeVisible();
  await criterion.getByRole("button", {name: "确认关联"}).click();
  await expect(criterion.getByText("证据已确认", {exact: true})).toBeVisible();
  await page.reload();
  await criterion.getByText("证据已确认 · 管理企业证据").click();
  await criterion.getByText("查看已定位原文").click();
  await expect(criterion.getByText("合成文件：科技人员比例 8%", {exact: true})).toBeVisible();
  await criterion.getByRole("link", {name: "查看企业文件"}).click();
  await expect(page).toHaveURL(/\/documents\?document=/);
  await expect(page.getByRole("heading", {name: "解析与企业智能"})).toBeVisible();
  await expect(page.getByText(/合成企业证明\.pdf · .*候选信息/)).toBeVisible();
});
