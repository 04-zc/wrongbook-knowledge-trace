const assert = require('node:assert/strict');
const {chromium} = require(process.env.PW_CORE);
(async () => {
    const browser = await chromium.launch({channel:'msedge',headless:true});
    try {
        const page = await browser.newPage({serviceWorkers:'block'});
        page.setDefaultTimeout(6500);
        await page.goto(process.env.APP_URL);
        await page.getByLabel('账号',{exact:true}).fill('audituser');
        await page.getByLabel('密码',{exact:true}).fill('pass11');
        await page.getByRole('button',{name:'登录',exact:true}).click();
        await page.getByRole('button',{name:'跳过引导'}).click();
        await page.getByRole('button',{name:/测试题/}).first().click();
        await page.getByRole('button',{name:'针对错因练一道验证题'}).click();
        // 新流程只保留选填地区；学段、年级、难度和已学范围由 AI/后端自动处理。
        await page.getByLabel('省份').fill('广东省');
        await page.getByLabel('地市').fill('广州市');
        await page.getByRole('button',{name:'确认错因并选一道题'}).click();
        await page.getByRole('link',{name:'查看原卷'}).waitFor();
        assert.equal(await page.getByText('x ≤ -5，对应左侧。',{exact:true}).count(),0);
        await page.getByLabel('本次答案或解题思路').fill('向左');
        await page.getByRole('button',{name:'对照答案',exact:true}).click();
        await page.getByText('x ≤ -5，对应左侧。',{exact:true}).waitFor();
        await page.getByRole('button',{name:'本次答对'}).click();
        await page.getByRole('button',{name:'返回原错题查看验证记录'}).click();
        await page.getByText('错因验证记录',{exact:true}).waitFor();
        console.log('PASS: 推荐、出处、独立作答、对照答案、自评、原题验证记录');
    } finally { await browser.close(); }
})().catch(err=>{console.error(err);process.exitCode=1;});
