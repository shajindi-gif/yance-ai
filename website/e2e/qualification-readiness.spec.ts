import { expect, test } from "@playwright/test";

const token = process.env.YANCE_E1_SYNTHETIC_TOKEN ?? "";
const company = process.env.YANCE_E1_SYNTHETIC_COMPANY ?? "";

test("opens the evidence from a qualification, creates a task and marks it complete", async ({page, baseURL}) => {
  test.skip(!token || !company, "Requires the isolated E1 server and synthetic company");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route => {
    const target = new URL(route.request().url());
    return target.origin === origin.origin ? route.continue() : route.abort();
  });
  await page.addInitScript(session => localStorage.setItem("yance_token", session), token);
  await page.setViewportSize({width: 390, height: 900});
  await page.goto(`/companies/${encodeURIComponent(company)}`);
  const qualification = page.getByRole("article").filter({has: page.getByRole("heading", {name: "创新型中小企业", exact: true})});
  const criterion = qualification.getByText("股权融资直通路径（单项）", {exact: true}).locator("../..");
  await expect(qualification.getByText("未经专家复核")).toBeVisible();
  await expect(qualification.getByText(/缺信息 1 项/)).toBeVisible();
  await criterion.getByText("查看政策原文", {exact: true}).click();
  await expect(criterion.locator("blockquote")).toBeVisible();
  await criterion.getByRole("button", {name: "创建补证任务"}).click();
  await criterion.getByRole("link", {name: "查看补证任务"}).click();
  await expect(page).toHaveURL(/\/tasks\/[^/?]+$/);
  await page.getByText("查看任务创建时的原文依据").click();
  await expect(page.locator("blockquote")).toContainText("500万元以上");
  await page.getByRole("button", {name: "标记补证完成"}).click();
  await expect(page.getByText("已完成", {exact: true})).toBeVisible();
  await page.reload();
  await expect(page.getByText("已完成", {exact: true})).toBeVisible();
  await expect(page.getByRole("button", {name: "标记补证完成"})).toHaveCount(0);
});
