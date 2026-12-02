import {expect, test} from '@playwright/test';

const token = process.env.YANCE_E8_SYNTHETIC_TOKEN ?? '';

for (const width of [390, 1440]) {
  test(`local evidence and saved citations at ${width}px`, async ({page, baseURL}) => {
    test.skip(!token, 'Requires the isolated E8 service');
    const origin = new URL(baseURL ?? 'http://127.0.0.1:3000');
    expect(['localhost', '127.0.0.1']).toContain(origin.hostname);
    await page.route('**/*', route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
    await page.addInitScript(value => localStorage.setItem('yance_token', value), token);
    await page.setViewportSize({width, height: 900});
    await page.goto('/dashboard');
    await expect(page.getByText('在本地核对当前企业的已解析材料和政策原文。')).toBeVisible();
    await page.getByRole('textbox', {name: '向衍策提问'}).fill('请查合成光伏组件检测');
    await page.getByRole('button', {name: '发送问题', exact: true}).click();
    const citation = page.getByRole('button', {name: /查看材料引用.*合成证据/});
    await citation.click();
    const dialog = page.getByRole('dialog');
    await expect(dialog.getByText('合成光伏组件检测结果：已记录。')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(dialog).toHaveCount(0);
    await expect(citation).toBeFocused();
    await page.reload();
    await page.getByRole('button', {name: /请查合成光伏组件检测/}).first().click();
    await expect(page.getByText('已保存本次核对的引用。查看引用时将重新验证来源。')).toBeVisible();
    await expect(citation).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  });
}
