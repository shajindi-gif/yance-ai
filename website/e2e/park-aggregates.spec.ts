import {expect, test} from '@playwright/test';

const customer = process.env.YANCE_E10_CUSTOMER_TOKEN ?? '';
const operator = process.env.YANCE_E10_OPERATOR_TOKEN ?? '';
const admin = process.env.YANCE_E10_ADMIN_TOKEN ?? '';

test('park shows a safe fixed band and pauses it when a company revokes', async ({browser, baseURL, request}) => {
  test.skip(!customer || !operator || !admin, 'Requires the isolated E10 service and synthetic cohort');
  const origin = new URL(baseURL ?? 'http://127.0.0.1:3000');
  expect(['localhost', '127.0.0.1']).toContain(origin.hostname);
  const customerBrowser = await browser.newContext({viewport:{width:390, height:900}});
  const operatorBrowser = await browser.newContext({viewport:{width:1440, height:900}});
  try {
    for (const [context, token] of [[customerBrowser, customer], [operatorBrowser, operator]] as const) {
      await context.route('**/*', route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
      await context.addInitScript(value => localStorage.setItem('yance_token', value), token);
    }
    const client = await customerBrowser.newPage();
    const board = await operatorBrowser.newPage();
    await Promise.all([client.goto(`${origin.origin}/dashboard`), board.goto(`${origin.origin}/park-aggregates`)]);
    await client.getByRole('link', {name:'打开园区汇总试点'}).click();
    await client.getByLabel('当前企业').selectOption({label:'合成园区企业 9'});
    await expect(board.getByText('本期汇总待发布。')).toBeVisible();
    const grant = client.getByRole('button', {name:'授权参与园区汇总'});
    await expect(grant).toBeDisabled();
    await client.getByRole('checkbox').check();
    await grant.click();
    const revoke = client.getByRole('button', {name:'撤回园区授权'});
    await expect(revoke).toBeVisible();
    const publish = await request.post(`${origin.origin}/api/v1/park-aggregates/admin/browser-e10/publish`,
      {headers:{Authorization:`Bearer ${admin}`}});
    expect(publish.status()).toBe(200);
    await board.getByRole('button', {name:'重新核对汇总'}).click();
    await expect(board.getByText('5–9 家').first()).toBeVisible();
    await expect(board.getByText('暂无可展示区间').first()).toBeVisible();
    await expect(board.getByText('合成园区企业 9')).toHaveCount(0);
    await revoke.click();
    await expect(client.getByText('已撤回', {exact:true})).toBeVisible();
    await board.getByRole('button', {name:'重新核对汇总'}).click();
    await expect(board.getByText('本期汇总已暂停。授权或统计依据发生变化。')).toBeVisible();
    await expect(board.getByText('5–9 家')).toHaveCount(0);
    expect(await client.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    await Promise.all([customerBrowser.close(), operatorBrowser.close()]);
  }
});
