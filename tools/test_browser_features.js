// 由 test_browser_features.py 启动，浏览器只操作临时演示账号。
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require(process.env.PW_CORE);

(async () => {
    const browser = await chromium.launch({ headless: true, channel: 'msedge' });
    try {
        const context = await browser.newContext({ viewport: { width: 1366, height: 960 }, serviceWorkers: 'block' });
        const page = await context.newPage();
        const errors = [];
        page.on('pageerror', error => errors.push(error.message));
        const output = path.join(__dirname, '../output/playwright');
        fs.mkdirSync(output, { recursive: true });
        await page.goto(process.env.APP_URL);
        await page.getByLabel('账号', { exact: true }).fill('browseruser');
        await page.getByLabel('密码', { exact: true }).fill('pass11');
        await page.getByRole('button', { name: '登录', exact: true }).click();
        await page.locator('.loading-mask').waitFor({ state: 'hidden' });
        const skipOnboarding = page.getByRole('button', { name: '跳过引导', exact: true });
        await skipOnboarding.waitFor({ state: 'visible' });
        await skipOnboarding.click();
        await page.locator('.side-nav').getByRole('button', { name: '复习模式', exact: true }).click();
        await page.getByRole('button', { name: '开始复习', exact: true }).click();
        await page.locator('.review-question-item').first().click();
        await page.getByLabel('本次答案或解题思路').waitFor();
        assert.equal(await page.getByText('答案解析：外层求导后还需乘以内层导数 2。', { exact: true }).count(), 0);
        await page.getByLabel('本次答案或解题思路').fill('外层乘内层，得到 6(2x+1)^2');
        await page.getByRole('button', { name: '对照答案', exact: true }).click();
        await page.getByText('答案解析：外层求导后还需乘以内层导数 2。', { exact: true }).waitFor();
        assert.equal(await page.getByLabel('本次答案或解题思路').getAttribute('readonly'), '');
        await page.getByRole('button', { name: '本次答对', exact: true }).click();
        await page.getByRole('dialog').getByRole('button', { name: '确定', exact: true }).click();
        await page.getByText('本次作答与自评结果已保存。', { exact: true }).waitFor();
        await page.locator('.review-progress summary').click();
        await page.locator('.review-history-entry').first().waitFor();
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
        await page.screenshot({ path: path.join(output, 'features-review-desktop.png'), fullPage: true });
        console.log('PASS: 先作答、隐藏解析、保存自评、显示历史与效果');

        await page.getByRole('button', { name: '知识溯源', exact: true }).click();
        await page.locator('.trace-evidence-card').first().waitFor();
        assert.ok(await page.locator('.trace-evidence-quote').count() >= 1);
        assert.ok((await page.locator('.trace-source-list').innerText()).includes('第 23 页'));
        const nameInput = page.locator('.trace-evidence-card').nth(1).locator('input[type=text]');
        await nameInput.fill('复合函数求导');
        await nameInput.blur();
        await page.screenshot({ path: path.join(output, 'features-trace-desktop.png'), fullPage: true });
        await page.getByRole('button', { name: '确认知识点并生成导图', exact: true }).click();
        await page.getByRole('dialog').getByRole('button', { name: '确定', exact: true }).click();
        await page.getByRole('heading', { name: '知识溯源思维导图', exact: true }).waitFor();
        console.log('PASS: 溯源证据、教材来源、修改知识点和生成导图');
        await page.keyboard.press('Escape');

        await page.locator('.side-nav').getByRole('button', { name: '错题录入', exact: true }).click();
        await page.getByRole('button', { name: /手动输入/ }).click();
        await page.locator('.form textarea').first().fill('求函数 f(x)=(2x+1)^3 的导数，并写出求导步骤');
        await page.getByRole('button', { name: '保存错题', exact: true }).click();
        await page.getByRole('dialog').getByText(/找到 1 道相同或相似错题/).waitFor();
        await page.getByRole('dialog').getByRole('button', { name: '取消', exact: true }).click();
        await page.locator('.duplicate-notice').getByRole('button').click();
        await page.getByRole('heading', { name: '错题详情', exact: true }).waitFor();
        await page.keyboard.press('Escape');
        console.log('PASS: 重复题提示、取消保存、查看已有题目');

        await page.setViewportSize({ width: 390, height: 844 });
        await page.locator('.mobile-bottom-nav').getByRole('button', { name: '复习模式', exact: true }).click();
        // 切页会保留复习进度，返回后从已有详情开始下一次练习。
        await page.getByRole('button', { name: '再练一次', exact: true }).click();
        await page.getByLabel('本次答案或解题思路').waitFor();
        await page.getByRole('button', { name: '暂时不会，查看答案', exact: true }).click();
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
        await page.screenshot({ path: path.join(output, 'features-review-mobile.png'), fullPage: true });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
        assert.deepEqual(errors, []);
        console.log('PASS: 手机布局无横向溢出，浏览器无未捕获异常');
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
