// 运行：python tools/test_browser_features.py --comfort，使用临时数据。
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
        const nav = name => page.locator('.side-nav').getByRole('button', { name, exact: true }).click();
        const confirm = () => page.getByRole('dialog').getByRole('button', { name: '确定', exact: true }).click();
        async function login(username) {
            await page.getByLabel('账号', { exact: true }).fill(username);
            await page.getByLabel('密码', { exact: true }).fill('pass11');
            await page.getByRole('button', { name: '登录', exact: true }).click();
            await page.locator('.side-username').getByText(username, { exact: true }).waitFor();
            await page.locator('.loading-mask').waitFor({ state: 'hidden' });
        }
        async function waitForDraft(userId, title) {
            await page.waitForFunction(({ userId, title }) => {
                const raw = localStorage.getItem('wrongbook_entry_draft_' + userId);
                return raw && JSON.parse(raw).form.title_text === title;
            }, { userId, title });
        }
        await page.goto(process.env.APP_URL);
        await login('browseruser');
        const onboarding = page.getByRole('dialog', { name: '先建立学科和知识点' });
        await onboarding.waitFor();
        await page.getByRole('button', { name: '下一步', exact: true }).click();
        await page.getByRole('heading', { name: '录入第一道错题' }).waitFor();
        await page.getByRole('button', { name: '下一步', exact: true }).click();
        await page.getByRole('heading', { name: '开始复习，形成学习闭环' }).waitFor();
        await page.getByRole('dialog').getByRole('button', { name: '开始复习', exact: true }).click();
        assert.ok((await page.locator('.side-nav button.active').innerText()).includes('复习模式'));
        assert.equal(await page.evaluate(() => localStorage.getItem('wrongbook_onboarding_1')), 'done');
        console.log('PASS: 新手引导按步骤跳转并按账号记住完成状态');
        await nav('错题录入');
        await page.getByRole('button', { name: /手动输入/ }).click();
        const draft = '尚未提交的独立草稿，刷新后应完整恢复。';
        await page.locator('.form textarea').first().fill(draft);
        await waitForDraft(1, draft);
        await page.reload();
        await page.getByRole('button', { name: '继续处理草稿', exact: true }).click();
        await page.getByRole('button', { name: '恢复草稿', exact: true }).click();
        assert.equal(await page.locator('.form textarea').first().inputValue(), draft);
        await page.screenshot({ path: path.join(output, 'comfort-draft-desktop.png'), fullPage: true });
        await nav('错题库');
        await page.getByRole('button', { name: '编辑', exact: true }).first().click();
        await page.getByRole('heading', { name: '编辑错题', exact: true }).waitFor();
        await page.keyboard.press('Escape');
        await nav('错题录入');
        await page.getByRole('button', { name: /手动输入/ }).click();
        assert.equal(await page.locator('.form textarea').first().inputValue(), draft);
        await page.getByRole('button', { name: '保存错题', exact: true }).click();
        await confirm();
        await page.getByRole('dialog').getByText('保存成功', { exact: true }).waitFor();
        assert.equal(await page.evaluate(() => localStorage.getItem('wrongbook_entry_draft_1')), null);
        await page.getByRole('button', { name: '知道了', exact: true }).click();
        console.log('PASS: 草稿自动保存、刷新恢复、编辑隔离、正式保存后清除');

        await nav('错题录入');
        const manualPicker = page.getByRole('button', { name: /手动输入/ });
        if (await manualPicker.isVisible()) await manualPicker.click();
        await page.locator('.form textarea').first().fill('账号一的私有草稿');
        await waitForDraft(1, '账号一的私有草稿');
        await page.getByRole('button', { name: '切换用户', exact: true }).click();
        await login('otheruser');
        const otherOnboarding = page.getByRole('dialog');
        if (await otherOnboarding.isVisible()) await otherOnboarding.getByRole('button', { name: '跳过引导', exact: true }).click();
        assert.equal(await page.locator('.error-toast').count(), 0);
        await page.getByRole('button', { name: '模型与 OCR 配置', exact: true }).click();
        assert.equal(await page.getByPlaceholder('DeepSeek / 通义千问 Key', { exact: true }).inputValue(), '');
        await page.keyboard.press('Escape');
        await nav('错题录入');
        assert.equal(await page.getByRole('button', { name: '恢复草稿', exact: true }).count(), 0);
        await page.getByRole('button', { name: /手动输入/ }).click();
        assert.equal(await page.locator('.form textarea').first().inputValue(), '');
        await page.locator('.form textarea').first().fill('账号二的私有草稿');
        await waitForDraft(2, '账号二的私有草稿');
        await page.getByRole('button', { name: '切换用户', exact: true }).click();
        await login('browseruser');
        await page.getByRole('button', { name: '继续处理草稿', exact: true }).click();
        await page.getByRole('button', { name: '恢复草稿', exact: true }).click();
        assert.equal(await page.locator('.form textarea').first().inputValue(), '账号一的私有草稿');
        console.log('PASS: 切换账号后草稿互不覆盖、互不显示');

        await nav('复习模式');
        await page.getByRole('button', { name: '开始复习', exact: true }).click();
        await page.getByRole('button', { name: '连续复习这 2 题', exact: true }).click();
        await page.getByLabel('本次答案或解题思路').fill('本轮独立作答');
        await page.getByRole('button', { name: '对照答案', exact: true }).click();
        await page.getByRole('button', { name: '本次答对', exact: true }).click();
        await confirm();
        await page.getByRole('button', { name: '下一题', exact: true }).click();
        assert.ok((await page.locator('.review-session-progress').innerText()).includes('第 2 / 2 题'));
        assert.equal(await page.getByLabel('本次答案或解题思路').inputValue(), '');
        await page.getByRole('button', { name: '暂时不会，查看答案', exact: true }).click();
        await page.getByRole('button', { name: '仍需加强', exact: true }).click();
        await confirm();
        await page.getByRole('button', { name: '查看本轮结果', exact: true }).click();
        const summary = await page.locator('.review-session-summary').innerText();
        assert.ok(summary.includes('已完成 2 题'));
        assert.ok(summary.includes('50%'));
        await page.evaluate(() => window.scrollTo({ top: 0, behavior: 'instant' }));
        await page.screenshot({ path: path.join(output, 'comfort-session-desktop.png'), fullPage: true });
        await page.getByRole('button', { name: '再来一轮', exact: true }).click();
        await page.getByRole('button', { name: '结束本轮', exact: true }).click();
        await confirm();
        assert.ok((await page.locator('.review-session-summary').innerText()).includes('不计算正确率'));
        console.log('PASS: 连续两题、作答重置、50% 汇总和提前结束');

        await page.getByRole('button', { name: '返回错题列表', exact: true }).click();
        await page.locator('.review-question-item').filter({ hasText: 'f(x)' }).click();
        await page.getByRole('button', { name: '放大查看复习图片', exact: true }).click();
        const preview = page.getByRole('dialog', { name: '题目图片预览', exact: true });
        await preview.getByRole('button', { name: '放大', exact: true }).click();
        assert.ok((await preview.locator('[role=status]').innerText()).includes('125%'));
        await preview.getByRole('button', { name: '向右旋转', exact: true }).click();
        assert.ok((await preview.locator('img').getAttribute('style')).includes('rotate(90deg)'));
        await preview.getByRole('button', { name: '适应窗口', exact: true }).click();
        await page.screenshot({ path: path.join(output, 'comfort-image-desktop.png'), fullPage: true });
        await page.keyboard.press('Escape');
        await preview.waitFor({ state: 'hidden' });
        assert.equal(await page.getByRole('button', { name: '放大查看复习图片', exact: true }).evaluate(element => document.activeElement === element), true);
        await page.setViewportSize({ width: 390, height: 844 });
        await page.getByRole('button', { name: '放大查看复习图片', exact: true }).click();
        await preview.getByRole('button', { name: '向右旋转', exact: true }).click();
        await preview.getByRole('button', { name: '放大', exact: true }).click();
        await page.screenshot({ path: path.join(output, 'comfort-image-mobile.png'), fullPage: true });
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1));
        await preview.getByRole('button', { name: '关闭预览', exact: true }).click();
        assert.deepEqual(errors, []);
        console.log('PASS: 图片缩放、旋转、适应窗口、Esc 返回和手机布局');
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode = 1; });
