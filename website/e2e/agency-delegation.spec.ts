import {expect, test} from '@playwright/test';

const customer = process.env.YANCE_E9_CUSTOMER_TOKEN ?? '';
const agency = process.env.YANCE_E9_AGENCY_TOKEN ?? '';

test('customer grants and revokes an agency summary through two isolated sessions', async ({browser, baseURL}) => {
  test.skip(!customer || !agency, 'Requires the isolated E9 service and synthetic users');
  const origin = new URL(baseURL ?? 'http://127.0.0.1:3000');
  expect(['localhost', '127.0.0.1']).toContain(origin.hostname);
  const clientContext = await browser.newContext({viewport:{width:390, height:900}});
  const agencyContext = await browser.newContext({viewport:{width:1440, height:900}});
  try {
    for (const [context, token] of [[clientContext, customer], [agencyContext, agency]] as const) {
      await context.route('**/*', route => new URL(route.request().url()).origin === origin.origin ? route.continue() : route.abort());
      await context.addInitScript(value => localStorage.setItem('yance_token', value), token);
    }
    const clientPage = await clientContext.newPage();
    const agentPage = await agencyContext.newPage();
    await Promise.all([clientPage.goto(`${origin.origin}/dashboard`), agentPage.goto(`${origin.origin}/agency`)]);
    const recipient = agentPage.getByLabel('本机构授权编号');
    await expect(recipient).toHaveValue(/^[a-f0-9-]{36}$/);
    await clientPage.getByRole('link', {name:'打开服务机构协作'}).click();
    await clientPage.getByLabel('机构授权编号').fill(await recipient.inputValue());
    await clientPage.getByRole('button', {name:'核对接收机构'}).click();
    await clientPage.getByLabel(/到期时间/).fill(new Date(Date.now() + 7 * 86400 * 1000).toISOString().slice(0,16));
    const submit = clientPage.getByRole('button', {name:'授予只读权限'});
    await expect(submit).toBeDisabled();
    const consent = clientPage.getByRole('checkbox');
    await consent.focus();
    await clientPage.keyboard.press('Space');
    await submit.click();
    await expect(clientPage.getByRole('button', {name:'撤销授权'})).toBeVisible();

    await agentPage.reload();
    await agentPage.getByRole('button', {name:/查看.+摘要/}).click();
    await expect(agentPage.getByRole('heading', {name:/只读摘要/})).toBeVisible();
    await expect(agentPage.getByText('尚未发布画像')).toBeVisible();
    const oldLink = agentPage.url();
    expect(new URL(oldLink).searchParams.get('grant')).toBeTruthy();

    await clientPage.getByRole('button', {name:'撤销授权'}).click();
    await expect(clientPage.getByText(/已撤销 ·/)).toBeVisible();
    await agentPage.goto(oldLink);
    await expect(agentPage.getByText('授权不存在、已撤销或已到期')).toBeVisible();
    await expect(agentPage.getByRole('heading', {name:/只读摘要/})).toHaveCount(0);
    expect(await clientPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  } finally {
    await Promise.all([clientContext.close(), agencyContext.close()]);
  }
});
