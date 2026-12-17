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
        if (process.env.READING_TEST) {
            await checkReading(page);
            assert.deepEqual(errors, []);
            return;
        }
        if (process.env.DASHBOARD_TEST) {
            await checkDashboard(page);
            assert.deepEqual(errors, []);
            return;
        }
        await page.locator('.side-nav').getByRole('button', { name: '复习模式', exact: true }).click();
        await page.getByRole('button', { name: '开始复习', exact: true }).click();
        await page.locator('.review-question-item').first().click();
        await page.getByLabel('本次答案或解题思路').waitFor();
        assert.equal(await page.getByText('答案解析：外层求导后还需乘以内层导数 2。', { exact: true }).count(), 0);
        await page.getByLabel('本次答案或解题思路').fill('外层乘内层，得到 6(2x+1)^2');
        await page.getByRole('button', { name: '对照答案', exact: true }).click();
        await page.getByText('答案解析：外层求导后还需乘以内层导数 2。', { exact: true }).waitFor();
        assert.equal(await page.getByLabel('本次答案或解题思路').count(), 0);
        await page.locator('.review-detail-text').getByText('外层乘内层，得到 6(2x+1)^2', { exact: true }).waitFor();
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
        const cards = page.locator('.trace-evidence-card');
        assert.equal(await cards.locator('input[type=text]').count(), 0);
        const firstCard = await cards.first().innerText();
        await cards.nth(1).getByRole('button', { name: '修正' }).click();
        assert.equal(await cards.locator('input[type=text]').count(), 1);
        await cards.nth(1).locator('textarea').fill('修正后：核对内层导数。');
        const nameInput = page.locator('.trace-evidence-card').nth(1).locator('input[type=text]');
        await nameInput.fill('复合函数求导');
        await nameInput.blur();
        assert.equal(await cards.first().innerText(), firstCard);
        await page.screenshot({ path: path.join(output, 'features-trace-desktop.png'), fullPage: true });
        await page.getByRole('button', { name: '确认知识点并生成导图', exact: true }).click();
        await page.getByRole('dialog').getByRole('button', { name: '确定', exact: true }).click();
        await page.getByRole('heading', { name: '知识溯源思维导图', exact: true }).waitFor();
        const mapResponse = await page.request.get(process.env.APP_URL + '/api/questions/1/mindmap');
        const map = (await mapResponse.json()).mindmap;
        const corrected = map.nodes.find(node => node.label === '复合函数求导');
        assert.equal(corrected.detail, '修正后：核对内层导数。');
        assert.equal(corrected.sources.length, 0);
        assert.equal(map.nodes.find(node => node.label === '函数').sources[0].page, '第 23 页');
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

async function checkDashboard(page) {
    const home = page.locator('.home-review');
    const navHome = () => page.locator('.side-nav').getByRole('button', { name: '首页', exact: true }).click();
    const get = async path => (await page.request.get(process.env.APP_URL + path)).json();
    const assertFits = () => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
    const reveal = () => page.getByRole('button', { name: '暂时不会，查看答案' }).click();
    const saveWrong = async () => {
        await page.getByRole('button', { name: '仍需加强', exact: true }).click();
        await page.getByRole('dialog').getByRole('button', { name: '确定' }).click();
        await page.getByText('本次作答与自评结果已保存。', { exact: true }).waitFor();
    };
    const plans = (await get('/api/review/plans')).plans;
    const selected = plans.find(plan => plan.question_text.startsWith('已知'));
    assert.notEqual(selected.id, selected.question_id);
    assert.equal(await home.locator('.q-item').count(), 3);
    await page.setViewportSize({ width: 360, height: 800 });
    assert.ok(await assertFits());
    assert.equal(await home.locator('.katex').count(), 1);
    await home.locator('.q-item').nth(1).click();
    await page.locator('.review-detail').getByText(selected.question_text, { exact: true }).waitFor();
    await page.getByLabel('本次答案或解题思路').fill('核对不等号方向');
    await page.getByRole('button', { name: '对照答案', exact: true }).click();
    const reason = '可能在除以负数时忘了改变不等号方向，正确结果是 x < −3';
    async function trace(label, quote, root, expectedReason) {
        await page.getByRole('button', { name: '知识溯源', exact: true }).click();
        const card = page.locator('.trace-evidence-card').first();
        assert.ok((await card.innerText()).includes(label), await card.innerText());
        if (quote) assert.equal(await card.locator('blockquote').innerText(), quote);
        else assert.equal(await card.locator('blockquote').count(), 0);
        if (expectedReason) await card.getByText(expectedReason, { exact: true }).waitFor();
        const analysis = page.locator('.trace-block').filter({ has: page.getByText('根因分析', { exact: true }) });
        await analysis.getByText(root, { exact: true }).waitFor();
        if (label === '我的作答原文') assert.equal(await analysis.locator('blockquote').innerText(), quote);
        else assert.equal(await page.getByText('我的作答原文', { exact: true }).count(), 0);
        assert.ok(await assertFits());
        assert.ok(await card.evaluate(el => el.scrollWidth <= el.clientWidth + 1));
        console.log('PASS: ' + label + ' ' + (quote || '') + ' / 根因分析：' + root);
        await page.keyboard.press('Escape');
    }
    const insufficient = '没有可单独定位到作答步骤的引文，暂无法确认错因。';
    await trace('输入中核对到的原文', '−2x > 6', insufficient, reason);
    await trace('我的作答原文', 'x > −3', reason, reason);
    await trace('原文证据不足', '', insufficient, reason);
    await saveWrong();
    await page.setViewportSize({ width: 1366, height: 960 });
    await navHome();
    await home.getByText('今日到期 1 条计划 · 逾期 1 条计划').waitFor();
    const history = await get('/api/questions/' + selected.question_id + '/reviews');
    assert.equal(history.total, 1);
    assert.equal(history.entries[0].attempt_text, '核对不等号方向');
    assert.equal(history.entries[0].result, 0);
    assert.equal((await get('/api/review/plans')).plans.find(p => p.id === selected.id).status, 'done');
    await home.getByRole('button', { name: '开始本轮复习' }).click();
    await reveal();
    await saveWrong();
    await page.getByRole('button', { name: '下一题', exact: true }).click();
    await reveal();
    await trace('题干原文', '求函数的导数', '尚无学生作答，补充作答后可进一步分析。', '这道题考查求导规则。');
    await saveWrong();
    await page.getByRole('button', { name: '查看本轮结果' }).click();
    await page.getByText(/计划 2 题，已完成 2 题/).waitFor();
    await navHome();
    await home.getByRole('button', { name: '自主复习' }).waitFor();
    const remaining = (await get('/api/review/plans')).plans.filter(p => p.status === 'pending');
    assert.equal(remaining.length, 1);
    const emptyContext = await page.context().browser().newContext({ serviceWorkers: 'block' });
    try {
        const emptyPage = await emptyContext.newPage();
        await emptyPage.goto(process.env.APP_URL);
        await emptyPage.getByLabel('账号', { exact: true }).fill('emptyuser');
        await emptyPage.getByLabel('密码', { exact: true }).fill('pass11');
        await emptyPage.getByRole('button', { name: '登录', exact: true }).click();
        await emptyPage.getByRole('button', { name: '跳过引导' }).click();
        await emptyPage.locator('.home-review').getByRole('button', { name: '录入第一道错题' }).click();
        await emptyPage.getByRole('button', { name: /手动输入/ }).click();
        const form = emptyPage.locator('.input-workspace .form');
        await form.locator('textarea').first().fill('保留这次录入的题干');
        await form.getByRole('button', { name: '新建学科' }).click();
        await emptyPage.getByPlaceholder('例如：高中数学').fill('数学入门');
        await emptyPage.getByRole('button', { name: '确认添加' }).click();
        await form.locator('option:checked').filter({ hasText: '数学入门' }).waitFor({ state: 'attached' });
        assert.equal(await form.locator('textarea').first().inputValue(), '保留这次录入的题干');
        await form.getByRole('button', { name: '保存错题' }).click();
        await emptyPage.getByRole('dialog').getByRole('button', { name: '确定' }).click();
        await emptyPage.getByRole('dialog').getByText('保存成功').waitFor();
        await emptyPage.getByRole('dialog').getByRole('button', { name: '知道了' }).click();
        await emptyPage.locator('.library-workspace .q-item').filter({ hasText: '数学入门' }).getByRole('button', { name: '保留这次录入的题干' }).waitFor();
    } finally {
        await emptyContext.close();
    }
    console.log('PASS: 首页第二道题、仅更新所选计划、连续队列、无到期待办、手机长题名与公式');
}

async function checkReading(page) {
    const home = page.locator('.dashboard-section');
    const review = page.locator('.review-detail');
    const detail = page.locator('.detail-modal');
    const confirm = () => page.getByRole('dialog').getByRole('button', { name: '确定', exact: true }).click();
    const fits = async () => assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    const keyboardOpen = async button => {
        await button.focus();
        await page.keyboard.press('Shift+Tab');
        await page.keyboard.press('Tab');
        assert.ok(await button.evaluate(el => el === document.activeElement && getComputedStyle(el).outlineStyle !== 'none'));
        await page.keyboard.press('Enter');
    };
    for (const width of [1366, 360]) {
        await page.setViewportSize({ width, height: 900 });
        const scheduled = home.locator('.home-review');
        const recent = home.locator('.panel').filter({ has: page.getByRole('heading', { name: '最近错题' }) });
        const nav = page.locator(width === 360 ? '.mobile-bottom-nav' : '.side-nav');
        await scheduled.locator('.mfrac').first().waitFor();
        assert.equal(await recent.locator('.mfrac').count(), 2);
        for (const list of [scheduled, recent]) {
            const photo = list.getByRole('button', { name: /图片题/ });
            await photo.locator('img').waitFor();
            assert.ok(await photo.locator('img').evaluate(img => img.complete && img.naturalWidth > 0));
        }
        await keyboardOpen(recent.getByRole('button', { name: /计算/ }));
        assert.equal(await detail.locator('.mfrac:visible').count(), 4);
        assert.equal(await detail.locator('details').evaluate(el => el.open), false);
        await detail.locator('summary').click();
        assert.equal(await detail.locator('details .mfrac:visible').count(), 1);
        await fits();
        await page.keyboard.press('Escape');
        await nav.getByRole('button', { name: '错题库', exact: true }).click();
        const library = page.locator('.library-workspace');
        await library.locator('.mfrac').first().waitFor();
        await keyboardOpen(library.getByRole('button', { name: '图片题', exact: true }));
        await detail.getByRole('button', { name: '放大查看详情图片' }).click();
        await page.getByRole('dialog', { name: '题目图片预览' }).waitFor();
        await fits();
        await page.keyboard.press('Escape');
        await page.keyboard.press('Escape');
        await nav.getByRole('button', { name: '首页', exact: true }).click();
        await keyboardOpen(scheduled.locator('.q-item').nth(1));
        await review.getByRole('button', { name: '放大查看复习图片' }).waitFor();
        assert.ok(!(await review.innerText()).includes('商为六'));
        await fits();
        await nav.getByRole('button', { name: '首页', exact: true }).click();
    }
    await home.getByRole('button', { name: '开始本轮复习' }).click();
    await review.locator('.mfrac').first().waitFor();
    assert.equal(await review.locator('.mfrac').count(), 2);
    assert.equal(await review.getByRole('button', { name: '知识溯源' }).count(), 0);
    assert.equal(await review.getByRole('button', { name: '本次答对' }).count(), 0);
    await review.getByLabel('本次答案或解题思路').fill('这次写下的答案');
    await review.getByRole('button', { name: '对照答案', exact: true }).click();
    await review.getByText('这次写下的答案', { exact: true }).waitFor();
    assert.ok(!(await review.innerText()).includes('录题答案'));
    const toolsRow = review.locator('.review-detail-actions').filter({ has: page.getByRole('button', { name: '知识溯源' }) });
    const tops = await toolsRow.getByRole('button').evaluateAll(buttons => buttons.map(button => button.offsetTop));
    assert.ok(new Set(tops).size > 1, '窄屏辅助按钮应分行显示');
    await fits();
    const evaluateRight = review.getByRole('button', { name: '本次答对' });
    await page.route('**/api/questions/*/review', route => route.fulfill({
        status: 503, contentType: 'application/json', body: JSON.stringify({ error: '临时保存失败' })
    }), { times: 1 });
    await evaluateRight.click();
    await confirm();
    await page.getByRole('dialog').getByText('临时保存失败').waitFor();
    await page.getByRole('dialog').getByRole('button', { name: '知道了' }).click();
    await review.getByText('这次写下的答案', { exact: true }).waitFor();
    await evaluateRight.click();
    await confirm();
    await review.getByRole('button', { name: '下一题' }).click();
    await review.getByRole('button', { name: '暂时不会，查看答案' }).click();
    await review.getByText('商为六', { exact: true }).waitFor();
    await review.getByRole('button', { name: '仍需加强' }).click();
    await confirm();
    await review.getByRole('button', { name: '查看本轮结果' }).click();
    await page.getByText(/计划 2 题，已完成 2 题/).waitFor();
    for (const [qid, expected] of [[1, 2], [2, 1]]) {
        const response = await page.request.get(process.env.APP_URL + '/api/questions/' + qid + '/reviews');
        assert.equal((await response.json()).total, expected);
    }
    await fits();
    await page.route('**/uploads/division.png', route => route.fulfill({ status: 404, body: '' }));
    await page.reload();
    await page.locator('.mobile-bottom-nav').getByRole('button', { name: '错题库', exact: true }).click();
    const row = page.locator('.library-workspace .q-item').filter({ has: page.getByRole('button', { name: '图片题', exact: true }) });
    await row.locator('img').evaluate(img => img.decode().catch(() => {}));
    assert.equal(await row.locator('img').evaluate(img => img.naturalWidth), 0);
    await keyboardOpen(row.getByRole('button', { name: '图片题', exact: true }));
    await detail.getByText('商为六', { exact: true }).waitFor();
    await page.keyboard.press('Escape');
    await row.getByRole('button', { name: '删除', exact: true }).click();
    await page.getByRole('dialog').getByRole('button', { name: '取消', exact: true }).click();
    assert.equal(await detail.count(), 0);
    console.log('PASS: 缩略图缺失时仍可打开题目，删除入口单独响应');
    console.log('PASS: 分式和图片题的三个入口、桌面和手机的键盘焦点、详情、独立复习、保存失败重试与两题汇总');
}
