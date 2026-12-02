import { expect, test } from "@playwright/test";

const token = process.env.YANCE_E6_SYNTHETIC_TOKEN ?? "";
const companyId = process.env.YANCE_E6_SYNTHETIC_COMPANY ?? "";
const recognitionDate = process.env.YANCE_E6_RECOGNITION_DATE ?? "";

test("reviews a formal list, links to its row, and saves just the sourced date", async ({ page, baseURL }) => {
  test.skip(!token || !companyId || !recognitionDate, "Requires the isolated E6 service and fixtures");
  const origin = new URL(baseURL ?? "http://127.0.0.1:3000");
  expect(["localhost", "127.0.0.1"]).toContain(origin.hostname);
  await page.route("**/*", route =>
    new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
  await page.addInitScript(value => localStorage.setItem("yance_token", value), token);
  await page.setViewportSize({ width: 390, height: 900 });
  await page.goto(`/companies/${encodeURIComponent(companyId)}`);

  const lists = page.getByRole("region", { name: "政府认定名单" });
  const formal = lists.getByRole("article").filter({ hasText: "正式名单" }).filter({ hasText: "合成资质体检企业" });
  await expect(formal.getByRole("link", { name: "名单原文（第 1 表 · 第 2 行）" })).toHaveAttribute(
    "href", /stcsm\.sh\.gov\.cn\/synthetic\//,
  );
  await expect(lists.getByText("浦东新区 · 1 家")).toBeVisible();
  const confirm = formal.getByRole("button", { name: "确认名单条目" });
  await expect(confirm).toBeDisabled();
  const identityCheck = formal.getByRole("checkbox");
  await identityCheck.focus();
  await page.keyboard.press("Space");
  await confirm.click();
  await expect(formal.getByText(/客户已确认/)).toBeVisible();
  await formal.getByRole("button", { name: "将认定日期填入画像草稿" }).click();

  const dateField = page.getByLabel("高企认定日期");
  await expect(dateField).toBeFocused();
  await expect(dateField).toHaveValue(recognitionDate);
  await expect(page.getByLabel("高新技术企业情况")).toHaveValue("");
  await page.getByRole("button", { name: "保存并下一步" }).click();
  await expect(page.getByText(/本步草稿已保存/)).toBeVisible();
  await page.reload();
  await expect(lists.getByText(/客户已确认/)).toBeVisible();
  await page.getByRole("button", { name: /认定资质/ }).click();
  await expect(dateField).toHaveValue(recognitionDate);
});
