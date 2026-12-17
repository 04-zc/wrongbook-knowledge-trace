// 不依赖浏览器或新增库，检查页面事件绑定和本地日期边界。
// 运行：node tools/test_frontend.js
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

let options;
const browserStorage = new Map();
const localStorage = {
    getItem: key => browserStorage.get(key) || null,
    setItem: (key, value) => browserStorage.set(key, value),
    removeItem: key => browserStorage.delete(key)
};
class MorningDate extends Date {
    constructor(...args) {
        super(...(args.length ? args : ['2026-11-11T01:00:00+08:00']));
    }
    getFullYear() { return 2026; }
    getMonth() { return 10; }
    getDate() { return 11; }
}
const context = {
    Vue: { createApp(value) {
        options = value;
        return { component() {}, mount() {} };
    } },
    axios: { interceptors: { request: { use() {} }, response: { use() {} } } },
    window: { confirm: () => true, alert() {}, addEventListener() {}, removeEventListener() {} }, navigator: {}, CSS: { supports: () => true },
    localStorage, setTimeout, clearTimeout, document: { activeElement: null, querySelector: () => null },
    Date: MorningDate, console: { log() {} }
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8'), context);
const state = options.data();
const directory = {
    subjects: [{id: 1, name: '数学'}, {id: 2, name: '英语'}],
    knowledgePoints: [{id: 1, subject_id: 1, parent_id: null, name: '函数'},
        {id: 2, subject_id: 1, parent_id: 1, name: '一次函数'},
        {id: 3, subject_id: 2, parent_id: null, name: '语法'}],
    dirExpanded: {s1: true, s2: true, 1: true, 2: true, 3: true}, kpSearch: '', lastAddedKpId: null
};
for (let round = 0; round < 100; round++) {
    directory.dirExpanded[1] = round % 2 === 0;
    const rows = options.computed.kpRows.call(directory);
    assert.equal(rows.find(row => row.key === 's1').count, 1);
    assert.equal(rows.find(row => row.key === 'k1').count, 1);
    assert.equal(rows.filter(row => row.key === 'k2').length, round % 2 === 0 ? 1 : 0);
    assert.equal(new Set(rows.map(row => row.key)).size, rows.length);
}
directory.kpSearch = '一次函数';
assert.ok(options.computed.kpRows.call(directory).some(row => row.key === 'k2'));
console.log('PASS: 学科与知识点同编号时反复展开 100 次无重复或递归，搜索正确');
const template = fs.readFileSync(path.join(__dirname, '../static/index.html'), 'utf8');
const handlers = [...template.matchAll(/@[\w.]+="([A-Za-z]\w*)(?=\(|")/g)];
for (const match of handlers) {
    assert.equal(typeof options.methods[match[1]], 'function', '页面事件缺少方法：' + match[1]);
}
console.log('PASS: ' + handlers.length + ' 个直接页面事件均有对应方法');
assert.equal(state.planDate, '2026-11-11', '凌晨默认复习日期应为本地今天');
assert.equal(options.methods.weakLabel(0), '扎实');
assert.equal(options.methods.weakLabel(2.75), '基本掌握');
assert.equal(options.methods.weakLabel(4.5), '需要巩固');
assert.equal(options.methods.weakLabel(6.5), '比较薄弱');
assert.equal(options.methods.weakLabel(8.5), '重点突破');
assert.equal(options.methods.weakLevel(5.9), 'mid');
assert.equal(options.methods.weakLevel(6), 'high');
    assert.equal(typeof options.methods.confirmBackupImport, 'function');
    assert.equal(typeof options.methods.cancelAiGeneration, 'function');
    assert.equal(typeof options.methods.cancelOcr, 'function');
    assert.equal(typeof options.methods.restoreMindMapDraft, 'function');
    const hasOnboardingHandler = [...template.matchAll(/@click="([A-Za-z]\w*)/g)].some(match => match[1] === 'onboardingOpenRecommendedAction');
    assert.equal(hasOnboardingHandler, true);
const groups = options.computed.reviewPlanGroups.call({
    reviewPlans: [{ status: 'pending', plan_date: '2026-11-11' }]
});
assert.equal(groups.today.length, 1, '凌晨今日计划不能被分到未来计划');
console.log('PASS: 凌晨的复习日期和计划分组正确');

function instance(userId) {
    const value = options.data();
    for (const [name, method] of Object.entries(options.methods)) value[name] = method.bind(value);
    value.authUser = { id: userId };
    value.subjects = [{ id: 1 }];
    value.knowledgePoints = [{ id: 10 }];
    value.$refs = {};
    value.$nextTick = callback => Promise.resolve().then(callback);
    value.prepareEntryDraft();
    return value;
}

(async () => {
    const first = instance(1);
    first.form.title_text = '尚未提交的题干';
    first.form.user_answer = '独立思路';
    first.form.subject_id = 1;
    first.form.knowledge_points = [{ id: 10 }];
    first.form.password = '不应写入草稿的字段';
    first.inputMode = 'manual';
    first.scheduleEntryDraft();
    first.flushEntryDraft();
    const saved = browserStorage.get('wrongbook_entry_draft_1');
    assert.equal(JSON.parse(saved).form.password, undefined);
    const reloaded = instance(1);
    assert.equal(reloaded.draftAvailable, true);
    reloaded.flushEntryDraft();
    assert.equal(browserStorage.get('wrongbook_entry_draft_1'), saved, '未恢复的草稿不能被空表单覆盖');
    await reloaded.restoreEntryDraft();
    assert.equal(reloaded.form.title_text, '尚未提交的题干');
    assert.equal(reloaded.form.user_answer, '独立思路');
    const second = instance(2);
    assert.equal(second.draftAvailable, false);
    second.form.title_text = '另一个账号的草稿';
    second.flushEntryDraft();
    assert.equal(JSON.parse(browserStorage.get('wrongbook_entry_draft_1')).form.title_text, '尚未提交的题干');
    second.graphFilter.subject_id = 1;
    second.settings.llm_api_key = '旧账号的配置';
    second.leaveDraftAccount();
    assert.equal(second.form.title_text, '');
    assert.equal(second.graphFilter.subject_id, null);
    assert.equal(second.settings.llm_api_key, '');
    console.log('PASS: 草稿白名单、刷新恢复、空表单保护和账号隔离');

    reloaded.editQuestion({ id: 99, title_text: '编辑旧题', updated_at: 'version' });
    reloaded.flushEntryDraft();
    assert.equal(JSON.parse(browserStorage.get('wrongbook_entry_draft_1')).form.title_text, '尚未提交的题干');
    reloaded.dismissAllOverlays();
    assert.equal(reloaded.form.title_text, '尚未提交的题干', '编辑结束后应还原原录入表单');
    const setItem = localStorage.setItem;
    localStorage.setItem = () => { throw new Error('存储空间不足'); };
    reloaded.flushEntryDraft();
    assert.ok(reloaded.draftStorageError);
    assert.equal(reloaded.form.title_text, '尚未提交的题干');
    localStorage.setItem = setItem;
    await reloaded.resetForm(false);
    assert.equal(browserStorage.has('wrongbook_entry_draft_1'), false);
    browserStorage.set('wrongbook_entry_draft_3', '{broken');
    const broken = instance(3);
    assert.equal(broken.draftAvailable, true);
    assert.equal(broken.savedEntryDraft, null);
    await broken.discardEntryDraft();
    assert.equal(browserStorage.has('wrongbook_entry_draft_3'), false);
    console.log('PASS: 编辑不覆盖草稿、存储失败保留输入、清空与损坏草稿处理');

    const camera = instance(5);
    camera.inputMode = 'camera';
    camera.form.title_text = '识别出的题干';
    camera.form.title_images = ['/uploads/u5/ocr.png'];
    camera.form.title_image = '/uploads/u5/ocr.png';
    camera.ocrSession = { image: '/uploads/u5/ocr.png', text: '识别出的题干' };
    camera.exitInputMode();
    assert.equal(camera.form.title_text, '', '退出拍照重选应自动删除上次 OCR 题干');
    assert.deepEqual(camera.form.title_images, [], '退出拍照重选应自动删除上次 OCR 图片');
    camera.form.title_text = '手动前缀\n识别出的题干';
    camera.form.title_images = ['/uploads/u5/ocr.png', '/uploads/u5/keep.png'];
    camera.ocrSession = { image: '/uploads/u5/ocr.png', text: '识别出的题干' };
    camera.discardOcrSession();
    assert.equal(camera.form.title_text, '手动前缀', '只撤销 OCR 写入部分，不误删手动文本');
    assert.deepEqual(camera.form.title_images, ['/uploads/u5/keep.png'], '保留手动添加的其他图片');
    console.log('PASS: 拍照重选/退出自动撤销上一次 OCR 文字与图片，保留手动内容');

    const removeOcr = instance(6);
    removeOcr.form.title_text = 'cos\n2\ny';
    removeOcr.form.title_images = ['/uploads/u6/ocr.png', '/uploads/u6/manual.png'];
    removeOcr.form.title_image = '/uploads/u6/ocr.png';
    removeOcr.ocrSession = { image: '/uploads/u6/ocr.png', text: 'cos\n2\ny', beforeText: '' };
    removeOcr.removeFormImage('title_images', 1);
    assert.equal(removeOcr.form.title_text, 'cos\n2\ny', '移除普通配图不能误删 OCR 题干');
    removeOcr.removeFormImage('title_images', 0);
    assert.equal(removeOcr.form.title_text, '', '手动移除 OCR 照片时应同步删除识别题干');
    assert.deepEqual(removeOcr.form.title_images, [], 'OCR 照片已移除');
    assert.equal(removeOcr.ocrSession.image, '', 'OCR 会话应清空');
    removeOcr.form.title_text = '我手写的开头\n错误识别文字';
    removeOcr.form.title_images = ['/uploads/u6/ocr2.png'];
    removeOcr.ocrSession = { image: '/uploads/u6/ocr2.png', text: '错误识别文字', beforeText: '我手写的开头' };
    removeOcr.removeFormImage('title_images', 0);
    assert.equal(removeOcr.form.title_text, '我手写的开头', '移除 OCR 照片后保留识别前手写题干');
    console.log('PASS: 手动移除 OCR 照片时同步撤销该照片的识别题干');

    const session = instance(4);
    session.reviewQuestions = [{ id: 1, title_text: '第一题' }, { id: 2, title_text: '第二题' }];
    session.loadReviewHistory = () => {};
    session.startReviewSession();
    assert.equal(session.reviewSelectedQuestion.id, 1);
    session.nextSessionQuestion();
    assert.equal(session.reviewSession.index, 0, '未保存结果不能跳到下一题');
    session.reviewSession.results.push({ id: 1, title_text: '第一题', result: 1 });
    session.reviewRecorded = true;
    session.reviewQuestions.reverse();
    session.nextSessionQuestion();
    assert.equal(session.reviewSelectedQuestion.id, 2, '列表重排不能改变本轮队列');
    assert.equal(session.reviewAttemptText, '');
    session.reviewSession.results.push({ id: 2, title_text: '第二题', result: 0 });
    session.reviewRecorded = true;
    session.nextSessionQuestion();
    assert.equal(session.reviewView, 'summary');
    const summary = options.computed.reviewSessionSummary.call(session);
    assert.equal(summary.completed, 2);
    assert.equal(summary.correct, 1);
    assert.equal(summary.accuracy, 50);
    session.startReviewSession();
    session.finishReviewSession();
    assert.equal(options.computed.reviewSessionSummary.call(session).accuracy, null);
    console.log('PASS: 连续复习顺序、保存后继续、结果汇总和未完成题不计错');

    session.imagePreview.naturalWidth = 2000;
    session.imagePreview.naturalHeight = 1000;
    session.imagePreview.stageWidth = 600;
    session.imagePreview.stageHeight = 400;
    session.rotatePreviewImage();
    const size = options.computed.imagePreviewSize.call(session);
    assert.equal(size.canvasWidth, 200);
    assert.equal(size.canvasHeight, 400);
    session.zoomPreviewImage(10);
    assert.equal(session.imagePreview.scale, 4);
    session.zoomPreviewImage(-10);
    assert.equal(session.imagePreview.scale, 0.5);
    session.resetPreviewImage();
    assert.equal(session.imagePreview.rotation, 0);
    assert.equal(session.imagePreview.scale, 1);
    console.log('PASS: 图片旋转尺寸、缩放上下限和适应窗口');
    const preference = instance(5);
    preference.filter = { subject_id: 1, kp_id: 10, status: 0, keyword: '函数' };
    preference.saveLibraryFilters();
    preference.restoreLibraryFilters();
    assert.equal(preference.filter.keyword, '函数');
    assert.equal(preference.filter.status, 0);
    const another = instance(6);
    another.restoreLibraryFilters();
    assert.equal(another.filter.keyword, '');
    preference.knowledgePoints = [];
    preference.restoreLibraryFilters();
    assert.equal(preference.filter.kp_id, null);
    preference.loadLibraryPage = () => {};
    preference.resetLibraryFilters();
    assert.equal(preference.filter.keyword, '');
    console.log('PASS: 筛选记忆、账号隔离、失效知识点和一键重置');
    preference.currentNav = 'review';
    preference.reviewView = 'detail';
    let reveals = 0, next = 0;
    preference.revealReviewAnswer = () => { reveals += 1; };
    preference.nextSessionQuestion = () => { next += 1; };
    const keyEvent = key => ({ key, preventDefault() {}, target: { closest: () => null } });
    preference.handleReviewShortcut(keyEvent('v'));
    assert.equal(reveals, 1);
    preference.handleReviewShortcut({ ...keyEvent('v'), isComposing: true });
    preference.handleReviewShortcut({ ...keyEvent('v'), target: { closest: () => ({}) } });
    preference.handleReviewShortcut({ ...keyEvent('v'), ctrlKey: true });
    assert.equal(reveals, 1);
    preference.handleReviewShortcut(keyEvent('n'));
    assert.equal(next, 0);
    preference.reviewSession.active = true;
    preference.reviewRecorded = true;
    preference.handleReviewShortcut(keyEvent('n'));
    assert.equal(next, 1);
    context.document.querySelector = () => ({});
    preference.handleReviewShortcut(keyEvent('v'));
    assert.equal(reveals, 1);
    context.document.querySelector = () => null;
    console.log('PASS: 复习快捷键与输入框、输入法、组合键、弹窗保护');
    const hintFirst = instance(70);
    hintFirst.openReviewQuestion({ id: 1, verification_id: 1, title_text: '快捷键提示题' });
    assert.equal(hintFirst.reviewShortcutHintVisible, true, '第一次复习应显示快捷键提示');
    hintFirst.dismissReviewShortcutHint();
    assert.equal(hintFirst.reviewShortcutHintVisible, false);
    assert.equal(browserStorage.get('wrongbook_review_shortcut_hint_70'), 'done');
    const hintAgain = instance(70);
    hintAgain.openReviewQuestion({ id: 1, verification_id: 1, title_text: '快捷键提示题' });
    assert.equal(hintAgain.reviewShortcutHintVisible, false, '同一账号第二次复习不再重复提示');
    const hintOther = instance(71);
    hintOther.openReviewQuestion({ id: 1, verification_id: 1, title_text: '快捷键提示题' });
    assert.equal(hintOther.reviewShortcutHintVisible, true, '不同账号首次使用各自提示一次');
    console.log('PASS: 快捷键提示仅首次使用显示，并按账号记忆');
    const editor = instance(8);
    editor.form.title_text = '未提交草稿';
    editor.editQuestion({ id: 99, title_text: '需要修改的题目', updated_at: 'v1' });
    let writes = 0;
    const messages = [];
    context.window.alert = message => messages.push(message);
    context.axios.put = async () => { writes += 1; };
    editor.loadQuestions = async () => { throw new Error('刷新失败'); };
    await Promise.all([editor.saveEditQuestion(), editor.saveEditQuestion()]);
    assert.equal(writes, 1, '重复点击只提交一次编辑');
    assert.equal(editor.form.title_text, '未提交草稿');
    assert.ok(messages.some(message => message.includes('修改已保存，部分列表刷新失败')));
    editor.editQuestion({ id: 99, title_text: '保留冲突内容', updated_at: 'v1' });
    context.axios.put = async () => { throw { response: { data: { error: '版本冲突，请刷新' } } }; };
    await editor.saveEditQuestion();
    assert.equal(editor.showEditModal, true);
    assert.equal(editor.form.title_text, '保留冲突内容');
    assert.equal(editor.editSaving, false);
    console.log('PASS: 编辑重复提交保护、刷新失败提示和冲突时保留内容');

    const mapEditor = instance(9);
    mapEditor.mindMapModal = { show: true, question: { id: 42 }, map: { nodes: [{ id: 'question' }], edges: [] } };
    mapEditor.mindMapDirty = true;
    mapEditor.persistMindMapDraft();
    assert.ok(browserStorage.has('wrongbook_mindmap_draft_9_42'));
    assert.deepEqual(JSON.parse(browserStorage.get('wrongbook_mindmap_draft_9_42')).map.nodes, [{ id: 'question' }]);
    mapEditor.mindMapModal.map.nodes[0].label = '当前未保存的修正';
    mapEditor.persistMindMapDraft();
    assert.equal(JSON.parse(browserStorage.get('wrongbook_mindmap_draft_9_42')).map.nodes[0].label, '当前未保存的修正');
    const onboarding = instance(10);
    assert.equal(onboarding.shouldShowOnboarding(), true);
    onboarding.subjects = [];
    onboarding.onboardingStep = 0;
    let nextNav = '';
    onboarding.goTo = nav => { nextNav = nav; };
    onboarding.onboardingOpenRecommendedAction();
    assert.equal(nextNav, 'input');
    assert.equal(onboarding.shouldShowOnboarding(), false);
    console.log('PASS: 导图按题目隔离暂存和账号级新手引导');
})().catch(error => { console.error(error); process.exitCode = 1; });
