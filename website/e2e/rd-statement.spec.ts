import { expect, test } from "@playwright/test";

const token = process.env.YANCE_E7_SYNTHETIC_TOKEN ?? "";
const application = process.env.YANCE_E7_SYNTHETIC_APPLICATION ?? "";

test("generates a grounded R&D statement and signs before requesting its deliverable", async ({ page, baseURL }) => {
  test.skip(!token || !application, "Requires the isolated E7 service and synthetic case");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route =>
    new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
  await page.addInitScript(value => localStorage.setItem("yance_token", value), token);
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto(`/applications/${encodeURIComponent(application)}`);
  await page.getByRole("tab", { name: "工作稿" }).click();
  const statement = page.getByRole("region", { name: "研发项目说明" });
  await statement.getByLabel("选择研发项目").selectOption({ label: "合成研发项目（RD-1）" });
  await statement.getByRole("button", { name: "生成并核对" }).click();
  await expect(statement.getByText("内部工作稿", { exact: true })).toBeVisible();
  const deliver = statement.getByRole("button", { name: "下载可交付稿" });
  await expect(deliver).toBeDisabled();
  await statement.getByText("查看工作稿及来源").click();
  await expect(statement.getByText(/合成政策第一条：支持人工智能企业/)).toBeVisible();
  const identity = statement.getByRole("checkbox");
  await identity.focus();
  await page.keyboard.press("Space");
  await statement.getByRole("button", { name: "客户复核签署" }).click();
  await expect(deliver).toBeEnabled();
  const download = page.waitForEvent("download");
  await deliver.click();
  expect((await download).suggestedFilename()).toBe("研发项目说明-v1-可交付稿.docx");
  await page.reload();
  await page.getByRole("tab", { name: "工作稿" }).click();
  await expect(statement.getByText("客户已签署，可下载可交付稿")).toBeVisible();
});
