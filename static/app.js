const { createApp } = Vue;

const SESSION_EXPIRED_FLAG = 'wrongbook_session_expired';
let csrfToken = '';

function cssToken(name) {
    // 图表与 SVG 也统一读取设计令牌，避免前后端出现两套颜色。
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function rememberCsrfToken(data) {
    if (data && data.csrf_token) {
        csrfToken = data.csrf_token;
    }
}

// 会话失效提示：在页面顶部显示一条横幅，提供「重新登录」按钮。
// 不调用 alert，因为它会打断用户输入且阻塞渲染；也不自动刷新，
// 因为刷新会丢掉正在编辑的内容，而且未必能修好会话。
function notifySessionExpired() {
    if (document.getElementById('session-expired-bar')) return;
    const bar = document.createElement('div');
    bar.id = 'session-expired-bar';
    bar.className = 'session-expired-bar';
    bar.setAttribute('role', 'alert');
    bar.innerHTML =
        '<span>登录状态已失效，请重新登录后继续操作（当前页面的内容不会被清空）。</span>' +
        '<button type="button" id="session-expired-action">重新登录</button>' +
        '<button type="button" id="session-expired-dismiss" aria-label="关闭提示">稍后再说</button>';
    document.body.appendChild(bar);
    const action = bar.querySelector('#session-expired-action');
    if (action) {
        action.addEventListener('click', () => {
            clearCachedUserId();
            sessionStorage.removeItem(SESSION_EXPIRED_FLAG);
            window.location.href = '/';
        });
    }
    const dismiss = bar.querySelector('#session-expired-dismiss');
    if (dismiss) {
        dismiss.addEventListener('click', () => dismissSessionExpiredBar());
    }
}

function dismissSessionExpiredBar() {
    const bar = document.getElementById('session-expired-bar');
    if (bar && bar.parentNode) bar.parentNode.removeChild(bar);
}

axios.interceptors.request.use(config => {
    const method = (config.method || 'get').toLowerCase();
    if (csrfToken && ['post', 'put', 'delete', 'patch'].indexOf(method) !== -1) {
        config.headers = config.headers || {};
        config.headers['X-CSRF-Token'] = csrfToken;
    }
    return config;
});

axios.interceptors.response.use(
    r => {
        rememberCsrfToken(r.data);
        return r;
    },
    err => {
        const url = (err.config && err.config.url) || '';
        const isAuthCall = url.indexOf('/api/auth/') === 0;
        const data = (err.response && err.response.data) || {};
        if (err.response && err.response.status === 403 && data.csrf_required && err.config && !err.config.__csrfRetried) {
            // Token 过期或轮换时刷新一次，然后重放原请求
            err.config.__csrfRetried = true;
            return axios.get('/api/auth/me').then(() => axios(err.config));
        }
        if (err.response && err.response.status === 401 && !isAuthCall) {
            // 会话已失效。原先这里直接 window.location.reload()，
            // 问题在于：任何一个接口偶发 401 都会强制刷新整页，用户正在
            // 填写的题干、解析等内容全部丢失，而且刷新本身也无法修复
            // 「服务端就是没认出来」的情况。
            // 改为：清缓存 + 提示，由用户决定是否重新登录。
            // 提示只弹一次，避免并发请求同时 401 时刷屏。
            clearCachedUserId();
            if (!sessionStorage.getItem(SESSION_EXPIRED_FLAG)) {
                sessionStorage.setItem(SESSION_EXPIRED_FLAG, '1');
                notifySessionExpired();
            }
        }
        return Promise.reject(err);
    }
);

// ---- 统一确认框 / 提示框 ----
// 全局只保留一个待决会话；同一时刻只可能有一个对话框，符合模态语义。
let _dialogResolve = null;

function _openDialog(mode, message, options) {
    const opts = options || {};
    // 已有对话框未关闭时，先把它按"取消"结掉，避免 Promise 悬挂
    if (_dialogResolve) {
        const prev = _dialogResolve;
        _dialogResolve = null;
        prev(false);
    }
    const appInstance = window.appInstance && window.appInstance._instance
        ? window.appInstance._instance.proxy
        : null;
    if (!appInstance) {
        // 极端情况下（应用未挂载）退回到原生实现，保证流程不中断
        return Promise.resolve(mode === 'confirm' ? window.confirm(message) : (window.alert(message), true));
    }
    appInstance.dialog = {
        show: true,
        mode,
        title: opts.title || (mode === 'confirm' ? '请确认' : '提示'),
        message: String(message == null ? '' : message),
        confirmText: opts.confirmText || (mode === 'confirm' ? '确定' : '知道了'),
        cancelText: opts.cancelText || '取消',
        danger: !!opts.danger
    };
    return new Promise(resolve => {
        _dialogResolve = resolve;
    });
}

function askConfirm(message, options) {
    return _openDialog('confirm', message, options);
}

function showAlert(message, options) {
    return _openDialog('alert', message, options);
}

function resolveDialog(value) {
    const resolve = _dialogResolve;
    _dialogResolve = null;
    const appInstance = window.appInstance && window.appInstance._instance
        ? window.appInstance._instance.proxy
        : null;
    if (appInstance) appInstance.dialog.show = false;
    if (resolve) resolve(value);
}

function emptyForm() {
    return {
        subject_id: null,
        title_text: '',
        title_image: '',
        title_images: [],
        options: [],
        user_answer: '',
        correct_answer: '',
        answer_images: [],
        analysis: '',
        analysis_images: [],
        mistake_reason: '',
        source: 'manual',
        status: 0,
        knowledge_points: []
    };
}

const FORM_IMAGE_FIELDS = ['title_images', 'answer_images', 'analysis_images'];

function cleanImageList(value) {
    if (!Array.isArray(value)) return [];
    const result = [];
    for (const item of value) {
        if (typeof item === 'string' && item.trim() && !result.includes(item.trim())) {
            result.push(item.trim());
        }
        if (result.length >= 3) break;
    }
    return result;
}

function localDateString(date = new Date()) {
    // toISOString 使用 UTC，国内凌晨会退回前一天；复习计划应按用户本地日期安排。
    return [date.getFullYear(), String(date.getMonth() + 1).padStart(2, '0'),
        String(date.getDate()).padStart(2, '0')].join('-');
}

function entryDraftForm(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('草稿格式不正确');
    // 只保存录入字段，避免把账号信息、接口状态或弹窗数据写入浏览器草稿。
    const form = emptyForm();
    for (const key of Object.keys(form)) {
        if (FORM_IMAGE_FIELDS.includes(key)) {
            form[key] = cleanImageList(value[key]);
        } else if (key === 'options' || key === 'knowledge_points') {
            form[key] = Array.isArray(value[key]) ? JSON.parse(JSON.stringify(value[key])) : [];
        } else if (key === 'subject_id') {
            form[key] = Number.isInteger(value[key]) ? value[key] : null;
        } else if (key === 'status') {
            form[key] = [0, 1, 2, 3].includes(value[key]) ? value[key] : 0;
        } else {
            form[key] = typeof value[key] === 'string' ? value[key] : form[key];
        }
    }
    // 兼容只保存了 title_image 的旧草稿。
    if (!form.title_images.length && typeof value.title_image === 'string' && value.title_image.trim()) {
        form.title_images = [value.title_image.trim()];
    }
    if (form.title_images.length) form.title_image = form.title_images[0];
    if (Number.isInteger(value.id) && value.id > 0) form.id = value.id;
    if (typeof value.expected_updated_at === 'string') form.expected_updated_at = value.expected_updated_at;
    return form;
}

function entryDraftHasContent(form) {
    return ['title_text', 'title_image', 'user_answer', 'correct_answer', 'analysis', 'mistake_reason']
        .some(key => (form[key] || '').trim()) || form.options.length > 0 || form.knowledge_points.length > 0
        || FORM_IMAGE_FIELDS.some(key => Array.isArray(form[key]) && form[key].length > 0);
}

function emptyReviewSession() {
    return { active: false, queue: [], index: 0, results: [] };
}

function sendServiceWorkerMessage(message) {
    if (!('serviceWorker' in navigator)) return;
    navigator.serviceWorker.ready
        .then(registration => {
            const worker = registration.active || registration.waiting || registration.installing;
            if (worker) worker.postMessage(message);
        })
        .catch(() => {});
}

function setCachedUserId(userId) {
    if (!userId) return;
    localStorage.setItem('wrongbook_user_id', String(userId));
    sendServiceWorkerMessage({ type: 'SET_USER', userId: String(userId) });
}

function clearCachedUserId() {
    localStorage.removeItem('wrongbook_user_id');
    sendServiceWorkerMessage({ type: 'CLEAR_USER' });
}

const appOptions = {
    data() {
        return {
            currentNav: 'dashboard',
            mobileMenuOpen: false,
            loading: true,
            error: '',
            // 错题录入方式：manual / camera / file，为空表示还在选择页
            inputMode: '',
            draftOwnerId: null,
            draftAvailable: false,
            savedEntryDraft: null,
            draftSavedAt: '',
            draftSaving: false,
            draftStorageError: '',
            entryFormBeforeEdit: null,
            imagePreview: { show: false, url: '', scale: 1, rotation: 0, failed: false,
                naturalWidth: 0, naturalHeight: 0, stageWidth: 1, stageHeight: 1 },
            // 学科设置弹窗状态
            showAddSubjectModal: false,
            newSubjectName: '',
            dirSearchCollapsed: {},
            subjectQuery: '', subjectPickerOpen: false, dirMenuOpen: false, dirMenuNode: null,
            dirAdding: false, dirSaving: false,
            addSubjectError: '',
            showDeleteSubjectModal: false,
            pendingDeleteSubject: null,
            pendingDeleteQuestionCount: 0,
            deletingSubject: false,
            // 统一样式的确认框 / 提示框（替代浏览器原生 confirm/alert）
            dialog: {
                show: false,
                mode: 'confirm',   // confirm | alert
                title: '',
                message: '',
                confirmText: '确定',
                cancelText: '取消',
                danger: false
            },
            // 孤儿图片清理
            orphanList: [],
            orphanScanning: false,
            orphanScanned: false,
            orphanCleaning: false,
            orphanSizeText: '',
            authUser: null,
            authMode: 'login',
            authUsername: '',
            authPassword: '',
            authConfirm: '',
            authError: '',
            authLoading: false,
            navs: [
                { key: 'dashboard', label: '首页', icon: 'layout-dashboard', group: '学习', hint: '今日概览与最近动态' },
                { key: 'input', label: '错题录入', icon: 'square-pen', group: '学习', hint: '手动录入、拍照识别、文档导入' },
                { key: 'library', label: '错题库', icon: 'book-open', group: '学习', hint: '筛选、编辑与批量管理错题' },
                { key: 'settings', label: '学科与知识点', icon: 'folder-tree', group: '学习', hint: '按学科整理章节、知识点和资料' },
                { key: 'analysis', label: '学习分析', icon: 'chart-no-axes-column', group: '学习', hint: '查看学习概览、薄弱点与复习建议' },
                { key: 'review', label: '复习模式', icon: 'calendar-check', group: '学习', hint: '今日推荐与复习计划' },
                { key: 'graph', label: '知识图谱', icon: 'network', group: '分析', hint: '分层导图与树图' },
                { key: 'trash', label: '回收站', icon: 'trash-2', group: '管理', hint: '恢复或彻底删除错题' },
            ],
            subjects: [],
            knowledgePoints: [],
            questions: [],
            dashboardStats: { total: 0, unmastered: 0 },
            libraryItems: [],
            libraryPage: 1,
            libraryPageSize: 20,
            libraryTotal: 0,
            libraryPages: 1,
            libraryLoading: false,
            filterStorageError: '',
            trashMode: false,
            trashQuestions: [],
            homeWeakPoints: [],
            analysisTab: 'overview',
            analysisError: '',
            settings: {
                llm_api_key: '',
                llm_model: 'deepseek-chat',
                ocr_enabled: 'true',
                ocr_lang: 'ch',
                ocr_use_orientation: 'true',
                ocr_confidence_threshold: '0.5',
                kp_auto_threshold: '0.8',
                kp_pending_threshold: '0.5',
                reminder_enabled: 'false',
                reminder_time: '20:00'
            },
            pendingKps: [],
            showPendingKpModal: false,
            form: emptyForm(),
            filter: { subject_id: null, status: null, kp_id: null, keyword: '' },
            selectedQuestionIds: [],
            libraryBatchMode: false,
            libraryKpSearch: '',
            batchStatus: 0,
            batchAction: '',
            batchKpModal: { show: false, selected: [] },
            analysisFilter: { subject_id: null },
            weakShowAll: false,
            reviewFilter: { subject_id: null },
            reviewAdvice: '',
            reviewKps: [],
            reviewRecommendations: [],
            reviewQuestions: [],
            reviewSelectedKp: null,
            reviewSelectedQuestion: null,
            reviewView: 'home',
            reviewAiContent: '',
            reviewAiLoading: false,
            reviewShowAnswer: false,
            reviewShortcutHintVisible: false,
            reviewAttemptText: '',
            reviewRecorded: false,
            reviewSaving: false,
            reviewHistory: null,
            reviewHistoryError: '',
            reviewSession: emptyReviewSession(),
            planOpening: false,
            reviewLoading: false,
            reviewPlans: [],
            reviewPlanCounts: { today: 0, overdue: 0, total: 0 },
            planDate: localDateString(),
            showPlanModal: false,
            planQuestion: null,
            planNote: '',
            graphFilter: { subject_id: null },
            graphSubject: null,
            graphNodes: [],
            graphChartMode: 'layered',
            graphSearch: '',
            graphLoading: false,
            graphError: '',
            graphMobileParent: null,
            graphMobilePath: [],
            reportData: null,
            graphDetail: {
                show: false, kp: null, path: '', materials: [], aiContent: '', aiLoading: false,
                resources: [],
                loadError: '',
                resourceForm: { type: 'textbook', title: '', url: '', page: '', content: '', attachment: '' },
                tab: 'overview',
                aiResources: [],
                aiResourcesLoading: false,
                aiDraftContent: '',
                aiDraftLoading: false
            },
            kpForm: { subject_id: null, parent_id: null, name: '' },
            settingsKpHint: '',
            dirExpanded: {},
            kpSearch: '',
            lastAddedKpId: null,
            showLlmModal: false,
            showAccountModal: false,
            showResetModal: false,
            accountForm: {
                new_username: '',
                rename_password: '',
                old_password: '',
                new_password: '',
                confirm_password: '',
                delete_password: ''
            },
            resetPasswordForm: { username: '', new_password: '', confirm_password: '' },
            showKpSelector: false,
            detailQuestion: null,
            recommending: false,
            duplicateQuestions: [],
            questionSaving: false,
            editSaving: false,
            showEditModal: false,
            importLoading: false,
            aiImportCleanLoading: false,
            importMessage: '',
            importPreview: [], verificationFile:null, verificationImport:false, paperMeta:{},
            verifySetup:null, verificationHistory:[], verificationBusy:false,
            backupImportPreview: null,
            backupImportLoading: false,
            backupImportFile: null,
            aiLoading: false,
            aiCancelController: null,
            ocrCancelController: null,
            // 记录当前拍照识题流程自动写入的图片与 OCR 文本，重拍/返回/重选时只撤销这部分，
            // 不用手动清空整张表单，也不会误删用户后来补充的答案或解析。
            ocrSession: { image: '', text: '', beforeText: null },
            mindMapDirty: false,
            mindMapSaving: false,
            showOnboarding: false,
            onboardingStep: 0,
            aiModal: { show: false, kp: null, mode: 'concept', content: '', title: '' },
            aiEditing: false,
            typicalModal: { show: false, kp: null, mode: 'typical', ownExamples: [], questions: [], aiContent: '', view: 'own', openAnswer: '' },
            typicalLoading: false,
            typicalAiLoading: false,
            traceModal: { show: false, loading: false, saving: false, data: null },
            mindMapModal: { show: false, map: null, question: null, newLabel: '', newType: 'direct' },
            kpDetail: { show: false, kp: null, path: '', materials: [], newType: 'note', newContent: '', aiDraftContent: '', aiDraftLoading: false, loadError: '' },
            cameraActive: false,
            cameraError: '',
            cameraStream: null
        };
    },
    computed: {
        hasLearningHistory() {
            return this.dashboardStats.total > 0 || this.reviewPlanCounts.total > 0;
        },
        reviewSessionSummary() {
            const completed = this.reviewSession.results.length;
            const correct = this.reviewSession.results.filter(item => item.result === 1).length;
            return { total: this.reviewSession.queue.length, completed, correct,
                wrong: completed - correct, accuracy: completed ? Math.round(correct / completed * 100) : null };
        },
        hasMissingBackupAttachments() {
            return !!(this.backupImportPreview && this.backupImportPreview.summary &&
                this.backupImportPreview.summary.missing_uploads > 0);
        },
        imagePreviewSize() {
            const image = this.imagePreview;
            const rotated = image.rotation % 180 !== 0;
            const width = image.naturalWidth || 1;
            const height = image.naturalHeight || 1;
            const fit = Math.min(image.stageWidth / (rotated ? height : width),
                image.stageHeight / (rotated ? width : height), 1);
            const imageWidth = width * fit * image.scale;
            const imageHeight = height * fit * image.scale;
            return { imageWidth, imageHeight,
                canvasWidth: rotated ? imageHeight : imageWidth,
                canvasHeight: rotated ? imageWidth : imageHeight };
        },
        navGroups() {
            const groups = [];
            for (const nav of this.navs) {
                let group = groups.find(item => item.name === nav.group);
                if (!group) {
                    group = { name: nav.group, items: [] };
                    groups.push(group);
                }
                group.items.push(nav);
            }
            return groups;
        },
        mobileNavs() {
            const wanted = ['dashboard', 'input', 'library', 'review'];
            return wanted.map(key => this.navs.find(nav => nav.key === key)).filter(Boolean);
        },
        currentNavItem() {
            return this.navs.find(nav => nav.key === this.currentNav) || this.navs[0];
        },
        currentNavLabel() {
            return this.currentNavItem ? this.currentNavItem.label : '错题本助手';
        },
        currentNavHint() {
            return this.currentNavItem ? (this.currentNavItem.hint || '') : '';
        },
        // 录入页第二步显示当前正在用哪种方式，替代原来重复的页面标题
        inputModeLabel() {
            const map = { manual: '手动输入', camera: '拍照识题', file: '导入试卷' };
            return map[this.inputMode] || '';
        },
        unmasteredCount() {
            return this.dashboardStats.unmastered;
        },
        recentQuestions() {
            return this.questions;
        },
        allLibraryPageSelected() {
            return this.libraryItems.length > 0 && this.selectedQuestionIds.length === this.libraryItems.length;
        },
        libraryPageNumbers() {
            const total = this.libraryPages;
            if (total <= 7) return Array.from({ length: total }, (_, i) => i + 1);
            const start = Math.min(Math.max(this.libraryPage - 3, 1), total - 6);
            return Array.from({ length: 7 }, (_, i) => start + i);
        },
        filterKps() {
            if (!this.filter.subject_id) return [];
            const points = this.knowledgePoints.filter(k => k.subject_id === this.filter.subject_id);
            const ids = new Set(points.map(point => point.id));
            const children = new Map();
            points.forEach(point => {
                const parent = ids.has(point.parent_id) ? point.parent_id : null;
                if (!children.has(parent)) children.set(parent, []);
                children.get(parent).push(point);
            });
            const rows = [];
            const visited = new Set();
            const append = (point, path) => {
                if (visited.has(point.id)) return;
                visited.add(point.id);
                const names = [...path, point.name];
                rows.push({ ...point, filterLabel: names.join(' › ') });
                (children.get(point.id) || []).forEach(child => append(child, names));
            };
            // 子级紧跟父级，完整路径避免仅靠空格缩进造成归属误读。
            (children.get(null) || []).forEach(point => append(point, []));
            points.forEach(point => { if (!visited.has(point.id)) append(point, []); });
            return rows;
        },
        libraryKpOptions() {
            const query = this.libraryKpSearch.trim().toLocaleLowerCase();
            return this.filterKps.filter(point => !query || point.filterLabel.toLocaleLowerCase().includes(query));
        },
        libraryKpLabel() {
            const point = this.filterKps.find(item => item.id === this.filter.kp_id);
            return point ? point.name : '全部知识点';
        },
        analysisSubjectName() {
            const s = this.subjects.find(s => s.id === this.analysisFilter.subject_id);
            return s ? s.name : '';
        },
        homeSubjectName() {
            return this.subjects[0]?.name || '';
        },
        weakPoints() { return this.reportData?.weak_points || []; },
        trendData() { return this.reportData?.trend || []; },
        priorityData() { return this.reportData?.priority || []; },
        selectedDirSubjectName() {
            const s = this.subjects.find(s => s.id === this.kpForm.subject_id);
            return s ? s.name : '';
        },
        kpRows() {
            const search = (this.kpSearch || '').trim().toLowerCase();
            const byId = {};
            const childrenOf = {};
            this.knowledgePoints.forEach(k => {
                byId[k.id] = k;
                if (!childrenOf['k' + k.id]) childrenOf['k' + k.id] = [];
            });
            this.knowledgePoints.forEach(k => {
                // 学科和知识点来自不同表，数字 ID 会重复，必须区分命名空间。
                const p = k.parent_id && byId[k.parent_id] && byId[k.parent_id].subject_id === k.subject_id
                    ? 'k' + k.parent_id : 's' + k.subject_id;
                if (!childrenOf[p]) childrenOf[p] = [];
                childrenOf[p].push(k);
            });
            const searchRelated = new Set();
            let matched = new Set();
            if (search) {
                this.knowledgePoints.forEach(k => {
                    if ((k.name || '').toLowerCase().includes(search)) {
                        let cur = k;
                        const ancestors = new Set();
                        matched.add(k.id);
                        while (cur && !ancestors.has(cur.id)) {
                            ancestors.add(cur.id);
                            searchRelated.add(cur.id);
                            searchRelated.add('s' + cur.subject_id);
                            cur = cur.parent_id && byId[cur.parent_id] ? byId[cur.parent_id] : null;
                        }
                    }
                });
            }
            const rows = [];
            const visited = new Set();
            const directChildren = id => (childrenOf[id] || []).sort((a, b) => a.name.localeCompare(b.name));
            const pushKp = (k, depth, open) => {
                if (visited.has(k.id)) return;
                visited.add(k.id);
                const kids = directChildren('k' + k.id).filter(child => child.id !== k.id);
                const isMatch = search && (k.name || '').toLowerCase().includes(search);
                const visibleKids = search ? kids.filter(child => searchRelated.has(child.id)) : kids;
                const expanded = search ? visibleKids.length > 0 && !this.dirSearchCollapsed?.[k.id] : !!this.dirExpanded[k.id];
                rows.push({
                    key: 'k' + k.id,
                    isSubject: false,
                    name: k.name,
                    node: k,
                    depth,
                    expanded,
                    count: visibleKids.length,
                    highlight: !!isMatch,
                    flash: this.lastAddedKpId === k.id
                });
                if (expanded) visibleKids.forEach(c => pushKp(c, depth + 1));
            };
            this.subjects.forEach(s => {
                const kids = directChildren('s' + s.id);
                rows.push({
                    key: 's' + s.id,
                    isSubject: true,
                    name: s.name,
                    node: s,
                    depth: 0,
                    expanded: search ? kids.some(k => searchRelated.has(k.id)) : !!this.dirExpanded['s' + s.id],
                    count: kids.length,
                    highlight: false
                });
                const hasSubjectHit = search && kids.some(k => searchRelated.has(k.id));
                const openKids = search ? hasSubjectHit : !!this.dirExpanded['s' + s.id];
                if (openKids) {
                    const pool = search ? kids.filter(k => searchRelated.has(k.id)) : kids;
                    pool.forEach(k => pushKp(k, 1, !!this.dirExpanded[k.id]));
                }
            });
            return rows;
        },
        matchingSubjects() {
            const query = this.subjectQuery.trim().toLocaleLowerCase();
            return this.subjects.filter(s => s.name.toLocaleLowerCase().includes(query));
        },
        directoryDisplayRows() {
            return this.dirAdding && !this.kpForm.parent_id
                ? [{ key: 'new-root' }, ...this.currentSubjectKpRows] : this.currentSubjectKpRows;
        },
        currentSubjectKpRows() {
            return this.kpRows.filter(row => !row.isSubject && row.node.subject_id === this.kpForm.subject_id);
        },
        graphLevels() {
            const levels = [];
            this.graphNodes.forEach(n => {
                const i = n.level;
                if (!levels[i]) levels[i] = [];
                levels[i].push(n);
            });
            return levels.map((nodes, level) => ({ level, nodes })).filter(item => item.nodes && item.nodes.length);
        },
        visibleWeakPoints() {
            return this.weakShowAll ? this.weakPoints : this.weakPoints.filter(point => point.question_count > 0).slice(0, 5);
        },
        graphSearchResults() {
            const query = this.graphSearch.trim().toLocaleLowerCase();
            return query ? this.graphNodes.filter(node => node.name.toLocaleLowerCase().includes(query)) : [];
        },
        graphMobileChildren() {
            const parent = this.graphMobileParent;
            if (parent === null) {
                return this.graphNodes.filter(n => !n.parent_id);
            }
            return this.graphNodes.filter(n => n.parent_id === parent);
        },
        duePlans() {
            return [...this.reviewPlanGroups.overdue, ...this.reviewPlanGroups.today];
        },
        traceAnswerPoint() {
            const data = this.traceModal.data;
            return data && [...data.direct_points, ...data.prerequisite_points].find(p => p.evidence_source === 'user_answer');
        },
        reviewPlanGroups() {
            const today = localDateString();
            const pending = this.reviewPlans.filter(p => p.status === 'pending');
            return {
                overdue: pending.filter(p => p.plan_date < today),
                today: pending.filter(p => p.plan_date === today),
                upcoming: pending.filter(p => p.plan_date > today),
                finished: this.reviewPlans.filter(p => p.status !== 'pending')
            };
        }
    },
    watch: {
        form: { deep: true, handler() { this.scheduleEntryDraft(); } },
        kpSearch() { this.dirSearchCollapsed = {}; },
        analysisTab() { this.drawAnalysis(); },
        currentNav(value) {
            this.$nextTick(() => {

                if (value === 'graph') this.renderGraphChart();

            });
        }
    },
    mounted() {
        this.bootstrap();
        // 全局 Escape：按层关闭最上面的弹窗。弹窗打开时全屏遮罩会盖住
        // 侧边栏等所有可点区域，没有键盘退出方式时用户会觉得界面卡死。
        this._onKeydown = (e) => {
            if (e.key === 'Escape') this.closeTopOverlay();
            else this.handleReviewShortcut(e);
        };
        window.addEventListener('keydown', this._onKeydown);
        this._onPageHide = () => {
            this.flushEntryDraft();
            this.persistMindMapDraft();
        };
        this._onBeforeUnload = (event) => {
            this._onPageHide();
            if (this.mindMapDirty) {
                event.preventDefault();
                event.returnValue = '';
            }
        };
        this._closeDirPopupOnScroll = event => {
            for (const popup of [this.$refs.nodePopup, this.$refs.subjectPopup]) {
                if (popup?.matches(':popover-open') && !popup.contains(event.target)) popup.hidePopover();
            }
        };
        window.addEventListener('scroll', this._closeDirPopupOnScroll, true);
        this._onPreviewResize = () => {
            this._closeDirPopupOnScroll({target:null});
            if (this.imagePreview.show) this.fitPreviewImage();
            // 图表画布不会自动跟随响应式容器缩小，需要同步重算尺寸。
            [this.trendChart, this.graphChart, this._reportStatusChart].forEach(chart => {
                if (chart && !chart.isDisposed()) chart.resize();
            });
        };
        window.addEventListener('pagehide', this._onPageHide);
        window.addEventListener('beforeunload', this._onBeforeUnload);
        window.addEventListener('resize', this._onPreviewResize);
    },
    beforeUnmount() {
        window.removeEventListener('scroll', this._closeDirPopupOnScroll, true);
        if (this._onKeydown) window.removeEventListener('keydown', this._onKeydown);
        this.flushEntryDraft();
        window.removeEventListener('pagehide', this._onPageHide);
        window.removeEventListener('beforeunload', this._onBeforeUnload);
        window.removeEventListener('resize', this._onPreviewResize);
    },
    methods: {
        markOnboardingSeen() {
            if (!this.authUser) return;
            try { localStorage.setItem('wrongbook_onboarding_' + this.authUser.id, 'done'); }
            catch (err) { /* 引导标记写入失败不影响正常使用。 */ }
            this.showOnboarding = false;
        },
        onboardingNext() {
            if (this.onboardingStep < 2) this.onboardingStep += 1;
            else this.markOnboardingSeen();
        },
        onboardingActionLabel() {
            return this.dashboardStats.total && this.onboardingStep > 0 ? '开始复习' : '去录入错题';
        },
        onboardingOpenRecommendedAction() {
            const nav = this.dashboardStats.total && this.onboardingStep > 0 ? 'review' : 'input';
            this.markOnboardingSeen();
            this.goTo(nav);
        },
        shouldShowOnboarding() {
            if (!this.authUser) return false;
            try { return localStorage.getItem('wrongbook_onboarding_' + this.authUser.id) !== 'done'; }
            catch (err) { return false; }
        },
        persistMindMapDraft() {
            if (!this.authUser || !this.mindMapModal.question || !this.mindMapModal.map || !this.mindMapDirty) return;
            try {
                localStorage.setItem('wrongbook_mindmap_draft_' + this.authUser.id + '_' + this.mindMapModal.question.id,
                    JSON.stringify({ version: 1, map: this.mindMapModal.map }));
            } catch (err) { /* 离开提醒仍会保护未保存内容。 */ }
        },
        async restoreMindMapDraft() {
            const key = 'wrongbook_mindmap_draft_' + this.authUser.id + '_' + this.mindMapModal.question.id;
            try {
                const draft = JSON.parse(localStorage.getItem(key) || 'null');
                if (draft && draft.version === 1 && draft.map && Array.isArray(draft.map.nodes) && Array.isArray(draft.map.edges)) {
                    this.mindMapModal.map = draft.map;
                    this.mindMapDirty = true;
                    return true;
                }
                localStorage.removeItem(key);
            } catch (err) { /* 坏草稿不阻止读取已保存导图。 */ }
            return false;
        },
        clearMindMapDraft() {
            if (!this.authUser || !this.mindMapModal.question) return;
            try { localStorage.removeItem('wrongbook_mindmap_draft_' + this.authUser.id + '_' + this.mindMapModal.question.id); }
            catch (err) { /* 数据已保存时，清理本地副本失败不应覆盖成功状态。 */ }
        },
        async closeMindMap(force = false) {
            if (this.mindMapSaving) return false;
            if (!force && this.mindMapDirty && !await askConfirm('导图有未保存修改。关闭会丢弃这些修改，确定关闭？')) return false;
            // 用户确认丢弃后也要删除本地草稿，避免下次打开又恢复已丢弃内容。
            this.clearMindMapDraft();
            this.mindMapModal.show = false;
            this.mindMapDirty = false;
            return true;
        },
        async discardMindMapDraft() {
            if (!await askConfirm('确定清除这道题保存在本机的未保存导图？')) return;
            this.clearMindMapDraft();
            this.mindMapDirty = false;
            this.mindMapModal.show = false;
        },
        markMindMapDirty() {
            this.mindMapDirty = true;
            this.persistMindMapDraft();
        },
        async cancelAiGeneration() {
            if (!this.aiCancelController) return;
            this.aiCancelController.abort();
            this.aiCancelController = null;
            this.aiLoading = false;
            await showAlert('已停止等待生成。本次不会自动保存到知识库；已生成的部分内容仍可编辑。');
        },
        async cancelGraphAiGeneration() {
            if (!this.aiCancelController) return;
            this.aiCancelController.abort();
            this.aiCancelController = null;
            if (this.graphDetail) this.graphDetail.aiLoading = false;
            if (this.kpDetail) this.kpDetail.aiDraftLoading = false;
            await showAlert('已停止等待生成。本次内容仍在当前页面，确认前不会写入知识库。');
        },
        async cancelOcr() {
            if (!this.ocrCancelController) return;
            this.ocrCancelController.abort();
            this.ocrCancelController = null;
            this.form.ocrLoading = false;
            await showAlert('已取消文字识别，正在保留原图…');
        },
        restoreLibraryFilters() {
            this.filter = { subject_id: null, status: null, kp_id: null, keyword: '' };
            this.filterStorageError = '';
            try {
                const saved = JSON.parse(localStorage.getItem('wrongbook_library_filter_' + this.authUser.id) || 'null');
                if (!saved || typeof saved !== 'object') return;
                const subject = this.subjects.find(item => item.id === saved.subject_id);
                const point = this.knowledgePoints.find(item => item.id === saved.kp_id && (!subject || item.subject_id === subject.id));
                this.filter = { subject_id: subject ? subject.id : null,
                    kp_id: point ? point.id : null,
                    status: [0, 1, 2, 3].includes(saved.status) ? saved.status : null,
                    keyword: typeof saved.keyword === 'string' ? saved.keyword.slice(0, 200) : '' };
            } catch (err) {
                this.filterStorageError = '未能读取筛选偏好，已使用默认条件。';
            }
        },
        saveLibraryFilters() {
            if (!this.authUser) return;
            try {
                localStorage.setItem('wrongbook_library_filter_' + this.authUser.id, JSON.stringify(this.filter));
                this.filterStorageError = '';
            } catch (err) {
                this.filterStorageError = '筛选仍可使用，但浏览器未能保存本次偏好。';
            }
        },
        closeLibraryKpPicker() {
            if (this.$refs.libraryKpPicker) this.$refs.libraryKpPicker.open = false;
            this.libraryKpSearch = '';
        },
        selectLibraryKp(id) {
            this.filter.kp_id = id;
            this.onLibraryFilterChange();
            this.$nextTick(() => {
                if (this.$refs.libraryKpTrigger) this.$refs.libraryKpTrigger.focus();
            });
        },
        resetLibraryFilters() {
            this.closeLibraryKpPicker();
            this.libraryBatchMode = false;
            if (this._librarySearchTimer) clearTimeout(this._librarySearchTimer);
            this.filter = { subject_id: null, status: null, kp_id: null, keyword: '' };
            this.onLibraryFilterChange();
        },
        handleReviewShortcut(event) {
            // 输入、中文输入法、系统组合键和任何弹层均优先，避免快捷键误触。
            if (!this.authUser || this.currentNav !== 'review' || this.reviewView !== 'detail' ||
                event.repeat || event.isComposing || event.ctrlKey || event.altKey || event.metaKey || event.shiftKey ||
                event.target && event.target.closest && event.target.closest('input, textarea, select, button, a, [contenteditable], [role="dialog"]') ||
                document.querySelector('.modal, .camera-overlay') || this.reviewSaving) return;
            const key = event.key.toLowerCase();
            if (key === 'v' && !this.reviewShowAnswer) {
                event.preventDefault();
                this.dismissReviewShortcutHint();
                this.revealReviewAnswer();
            } else if (key === 'n' && this.reviewSession.active && this.reviewRecorded) {
                event.preventDefault();
                this.dismissReviewShortcutHint();
                this.nextSessionQuestion();
            }
        },
        maybeShowReviewShortcutHint() {
            this.reviewShortcutHintVisible = false;
            if (!this.authUser) return;
            try {
                this.reviewShortcutHintVisible =
                    localStorage.getItem('wrongbook_review_shortcut_hint_' + this.authUser.id) !== 'done';
            } catch (err) {
                this.reviewShortcutHintVisible = false;
            }
        },
        dismissReviewShortcutHint() {
            this.reviewShortcutHintVisible = false;
            if (!this.authUser) return;
            try {
                localStorage.setItem('wrongbook_review_shortcut_hint_' + this.authUser.id, 'done');
            } catch (err) {}
        },
        prepareEntryDraft() {
            this.draftOwnerId = this.authUser.id;
            this.draftAvailable = false;
            this.savedEntryDraft = null;
            this.draftSavedAt = '';
            this.draftStorageError = '';
            try {
                const raw = localStorage.getItem('wrongbook_entry_draft_' + this.draftOwnerId);
                if (!raw) return;
                this.draftAvailable = true;
                const saved = JSON.parse(raw);
                if (saved.version !== 1 || saved.userId !== this.draftOwnerId) throw new Error('草稿不属于当前账号或版本不兼容');
                saved.form = entryDraftForm(saved.form);
                this.savedEntryDraft = saved;
            } catch (err) {
                this.draftStorageError = '草稿无法读取。可丢弃旧草稿后重新录入；若浏览器禁用了本地存储，请先允许保存。';
            }
        },
        scheduleEntryDraft() {
            if (!this.authUser || this.authUser.id !== this.draftOwnerId || this.showEditModal || this.draftAvailable) return;
            if (this._entryDraftTimer) clearTimeout(this._entryDraftTimer);
            this.draftSaving = true;
            this._entryDraftTimer = setTimeout(() => this.flushEntryDraft(), 450);
        },
        flushEntryDraft() {
            if (this._entryDraftTimer) clearTimeout(this._entryDraftTimer);
            this.draftSaving = false;
            if (!this.authUser || this.authUser.id !== this.draftOwnerId || this.showEditModal || this.draftAvailable) return;
            try {
                const form = entryDraftForm(this.form);
                const key = 'wrongbook_entry_draft_' + this.draftOwnerId;
                if (entryDraftHasContent(form)) {
                    const savedAt = new Date().toISOString();
                    localStorage.setItem(key, JSON.stringify({ version: 1, userId: this.draftOwnerId,
                        savedAt, inputMode: this.inputMode || 'manual', form,
                        ocrSession: { image: (this.ocrSession && this.ocrSession.image) || '',
                            text: (this.ocrSession && this.ocrSession.text) || '',
                            beforeText: (this.ocrSession && typeof this.ocrSession.beforeText === 'string')
                                ? this.ocrSession.beforeText : null } }));
                    this.draftSavedAt = savedAt;
                } else {
                    localStorage.removeItem(key);
                    this.draftSavedAt = '';
                }
                this.draftStorageError = '';
            } catch (err) {
                this.draftStorageError = '草稿未能保存到浏览器，请先保留输入内容，检查存储权限或空间后重试。';
            }
        },
        async restoreEntryDraft() {
            if (!this.savedEntryDraft) return;
            const savedDraft = this.savedEntryDraft;
            const form = entryDraftForm(savedDraft.form);
            if (form.id) {
                try {
                    await axios.get(`/api/questions/${form.id}`);
                } catch (err) {
                    if (!err.response || err.response.status !== 404) {
                        await showAlert('暂时无法核对草稿对应的错题，请稍后重试。');
                        return;
                    }
                    delete form.id;
                    delete form.expected_updated_at;
                }
            }
            if (!this.subjects.some(subject => subject.id === form.subject_id)) form.subject_id = null;
            const ownedPoints = new Set(this.knowledgePoints.map(point => point.id));
            form.knowledge_points = form.knowledge_points.filter(point => point && ownedPoints.has(point.id));
            this.inputMode = ['manual', 'camera', 'file'].includes(savedDraft.inputMode) ? savedDraft.inputMode : 'manual';
            this.draftAvailable = false;
            this.savedEntryDraft = null;
            this.form = form;
            const savedOcr = savedDraft.ocrSession && typeof savedDraft.ocrSession === 'object' ? savedDraft.ocrSession : {};
            this.ocrSession = {
                image: typeof savedOcr.image === 'string' ? savedOcr.image : '',
                text: typeof savedOcr.text === 'string' ? savedOcr.text : '',
                beforeText: typeof savedOcr.beforeText === 'string' ? savedOcr.beforeText : null
            };
            this.$nextTick(() => { this.flushEntryDraft(); this.renderMath(); });
        },
        async discardEntryDraft() {
            if (!await askConfirm('确认丢弃这份浏览器草稿？已保存到错题库的题目不会受影响。')) return;
            try {
                localStorage.removeItem('wrongbook_entry_draft_' + this.draftOwnerId);
                this.draftAvailable = false;
                this.savedEntryDraft = null;
                this.draftSavedAt = '';
                this.draftStorageError = '';
            } catch (err) {
                this.draftStorageError = '浏览器暂时不允许清理草稿，请检查本地存储权限后重试。';
            }
        },
        leaveDraftAccount() {
            this.flushEntryDraft();
            if (this.ocrCancelController) this.stopOcrRequest('discard');
            this.dismissAllOverlays();
            if (this._reminderTimer) clearInterval(this._reminderTimer);
            if (this._librarySearchTimer) clearTimeout(this._librarySearchTimer);
            // 不把旧账号的筛选、模型配置或复习内容带入新账号；草稿已按原账号单独保存。
            Object.assign(this, appOptions.data());
        },
        openImagePreview(url) {
            if (!url) return;
            this._imagePreviewFocus = document.activeElement;
            this.imagePreview = { show: true, url, scale: 1, rotation: 0, failed: false,
                naturalWidth: 0, naturalHeight: 0, stageWidth: 1, stageHeight: 1 };
            this.$nextTick(() => {
                this.fitPreviewImage();
                if (this.$refs.imagePreviewClose) this.$refs.imagePreviewClose.focus();
            });
        },
        closeImagePreview() {
            this.imagePreview.show = false;
            if (this._imagePreviewFocus && this._imagePreviewFocus.isConnected) this._imagePreviewFocus.focus();
        },
        previewImageLoaded(event) {
            this.imagePreview.naturalWidth = event.target.naturalWidth;
            this.imagePreview.naturalHeight = event.target.naturalHeight;
            this.fitPreviewImage();
        },
        fitPreviewImage() {
            const stage = this.$refs.imagePreviewStage;
            if (!stage) return;
            this.imagePreview.stageWidth = Math.max(stage.clientWidth - 16, 1);
            this.imagePreview.stageHeight = Math.max(stage.clientHeight - 16, 1);
        },
        zoomPreviewImage(delta) {
            this.imagePreview.scale = Math.min(4, Math.max(0.5, Math.round((this.imagePreview.scale + delta) * 100) / 100));
        },
        rotatePreviewImage() { this.imagePreview.rotation = (this.imagePreview.rotation + 90) % 360; },
        resetPreviewImage() {
            this.imagePreview.scale = 1;
            this.imagePreview.rotation = 0;
            this.fitPreviewImage();
        },
        trapPreviewFocus(event) {
            const buttons = Array.from(event.currentTarget.querySelectorAll('button:not(:disabled), [tabindex="0"]'));
            const first = buttons[0];
            const last = buttons[buttons.length - 1];
            if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
            if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
        },
        // 薄弱指数分档：用于首页 TOP3 的配色与进度条长度（模板里带参数调用，必须在 methods）
        weakLevel(score) {
            const v = Number(score) || 0;
            if (v >= 6) return 'high';
            if (v >= 4) return 'mid';
            return 'low';
        },
        // 对外不展示冷冰冰的数值，按薄弱指数换算成学习状态词语；数值越大越需要加强。
        weakLabel(score) {
            const v = Number(score) || 0;
            if (v < 2) return '扎实';
            if (v < 4) return '基本掌握';
            if (v < 6) return '需要巩固';
            if (v < 8) return '比较薄弱';
            return '重点突破';
        },
        async bootstrap() {
            this.loading = true;
            this.authUser = null;
            const cachedUserId = localStorage.getItem('wrongbook_user_id');
            if (cachedUserId) {
                sendServiceWorkerMessage({ type: 'SET_USER', userId: cachedUserId });
            }
            try {
                const res = await axios.get('/api/auth/me');
                if (res.data.user) {
                    sessionStorage.removeItem(SESSION_EXPIRED_FLAG);
                    dismissSessionExpiredBar();
                    this.authUser = res.data.user;
                    setCachedUserId(this.authUser.id);
                    await this.init();
                    this.prepareEntryDraft();
                    this.showOnboarding = this.shouldShowOnboarding();
                    if (this.showOnboarding) this.onboardingStep = 0;
                }
            } catch (e) {
                // 未登录或会话失效，留在登录页
                this.authUser = null;
            } finally {
                this.loading = false;
            }
        },
        toggleAuthMode() {
            this.authMode = this.authMode === 'login' ? 'register' : 'login';
            this.authError = '';
            this.authConfirm = '';
        },
        // 把 DOM 里的真实输入值同步回 Vue 模型，兼容浏览器自动填充不触发
        // input 事件的问题。同时把模型值写回输入框，保证界面与模型一致。
        syncAuthInputs() {
            const userEl = this.$refs.authUserInput;
            const passEl = this.$refs.authPassInput;
            if (userEl && userEl.value !== this.authUsername) {
                this.authUsername = userEl.value.trim();
                this.$nextTick(() => { if (userEl) userEl.value = this.authUsername; });
            }
            if (passEl && passEl.value !== this.authPassword) {
                this.authPassword = passEl.value;
                this.$nextTick(() => { if (passEl) passEl.value = this.authPassword; });
            }
            return { username: this.authUsername, password: this.authPassword };
        },
        async submitAuth() {
            // Edge / Chrome 的密码管理器自动填充只写 input.value，不触发 input 事件，
            // Vue 的 v-model 收不到，模型里仍是空字符串——表现就是「明明填好了却登不进去」。
            // 提交前从 DOM 回读一次真实值，并把回填的结果同步回输入框。
            this.syncAuthInputs();
            this.authError = '';
            const username = this.authUsername.trim();
            const password = this.authPassword;
            if (!/^[A-Za-z0-9]{3,20}$/.test(username)) {
                this.authError = '账号只能是 3-20 位英文字母或数字';
                return;
            }
            if (!/^[A-Za-z0-9]{6,20}$/.test(password)) {
                this.authError = '密码只能是 6-20 位英文字母或数字';
                return;
            }
            if (this.authMode === 'register' && password !== this.authConfirm) {
                this.authError = '两次输入的密码不一致';
                return;
            }
            this.authLoading = true;
            try {
                const url = this.authMode === 'login' ? '/api/auth/login' : '/api/auth/register';
                const res = await axios.post(url, { username, password });
                this.authUser = res.data.user;
                sessionStorage.removeItem(SESSION_EXPIRED_FLAG);
                dismissSessionExpiredBar();
                setCachedUserId(this.authUser.id);
                this.authUsername = '';
                this.authPassword = '';
                this.authConfirm = '';
                this.authMode = 'login';
                this.currentNav = 'dashboard';
                await this.init();
                this.prepareEntryDraft();
                this.showOnboarding = this.shouldShowOnboarding();
                if (this.showOnboarding) this.onboardingStep = 0;
            } catch (e) {
                this.authError = (e.response && e.response.data && e.response.data.error) || '登录失败，请稍后重试';
            } finally {
                this.authLoading = false;
            }
        },
        async switchUser() {
            this.mobileMenuOpen = false;
            this.leaveDraftAccount();
            clearCachedUserId();
            try {
                await axios.post('/api/auth/logout');
            } catch (e) {
                // 忽略退出失败，前端仍回到登录页
            }
            this.authUser = null;
            this.authMode = 'login';
            this.authError = '';
            this.authUsername = '';
            this.authPassword = '';
            this.authConfirm = '';
            sessionStorage.removeItem(SESSION_EXPIRED_FLAG);
            dismissSessionExpiredBar();
        },
        openAccountModal() {
            this.mobileMenuOpen = false;
            this.accountForm = {
                new_username: '',
                rename_password: '',
                old_password: '',
                new_password: '',
                confirm_password: '',
                delete_password: ''
            };
            this.showAccountModal = true;
        },
        async renameAccount() {
            if (!this.accountForm.new_username || !this.accountForm.rename_password) {
                await showAlert('请输入新账号和当前密码');
                return;
            }
            if (!await askConfirm('确认修改账号名称？')) return;
            try {
                const res = await axios.post('/api/auth/rename', {
                    new_username: this.accountForm.new_username,
                    password: this.accountForm.rename_password
                });
                this.authUser.username = res.data.username;
                this.accountForm.new_username = '';
                this.accountForm.rename_password = '';
                await showAlert('账号已修改');
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '修改失败');
            }
        },
        async changePassword() {
            if (this.accountForm.new_password !== this.accountForm.confirm_password) {
                await showAlert('两次输入的新密码不一致');
                return;
            }
            if (!await askConfirm('确认修改密码？')) return;
            try {
                await axios.post('/api/auth/change_password', {
                    old_password: this.accountForm.old_password,
                    new_password: this.accountForm.new_password
                });
                this.accountForm.old_password = '';
                this.accountForm.new_password = '';
                this.accountForm.confirm_password = '';
                this.showAccountModal = false;
                // 后端改密后会清空会话，需用新密码重新登录
                await showAlert('密码已修改，请使用新密码重新登录');
                await this.switchUser();
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '修改失败');
            }
        },
        // ---- 孤儿图片清理：先扫描预览，用户确认后才删除 ----
        async scanOrphanUploads() {
            this.orphanScanning = true;
            this.orphanScanned = false;
            try {
                const res = await axios.get('/api/uploads/orphans');
                this.orphanList = res.data.orphans || [];
                this.orphanSizeText = res.data.readable_size || '0 B';
                this.orphanScanned = true;
                if (!this.orphanList.length) {
                    await showAlert('没有发现可清理的图片。');
                }
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '扫描失败');
            } finally {
                this.orphanScanning = false;
            }
        },
        async cleanOrphanUploads() {
            if (!this.orphanList.length) return;
            const n = this.orphanList.length;
            if (!await askConfirm('确认删除这 ' + n + ' 个未被引用的图片？\n\n删除后无法恢复，但不影响任何错题和学习资源。',
                { title: '清理未引用图片', confirmText: '确认清理', danger: true })) return;
            this.orphanCleaning = true;
            try {
                const paths = this.orphanList.map(f => f.path);
                const res = await axios.post('/api/uploads/orphans', { paths });
                const d = res.data || {};
                await showAlert('已清理 ' + (d.deleted_count || 0) + ' 个文件，释放 ' + (d.readable_size || '0 B') +
                      (d.skipped_count ? ('\n有 ' + d.skipped_count + ' 个文件因仍被引用而跳过。') : ''));
                await this.scanOrphanUploads();
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '清理失败');
            } finally {
                this.orphanCleaning = false;
            }
        },
        async deleteAccount() {
            if (!await askConfirm('删除账号会清空所有错题、知识树和学习记录，且无法恢复，确定继续？',
                { title: '永久删除账号', confirmText: '删除账号', danger: true })) return;
            try {
                await axios.delete('/api/auth/account', { data: { password: this.accountForm.delete_password } });
                try { localStorage.removeItem('wrongbook_entry_draft_' + this.authUser.id); } catch (err) { /* 账号已删除，清空当前页面仍须继续。 */ }
                this.draftOwnerId = null;
                this.leaveDraftAccount();
                clearCachedUserId();
                this.showAccountModal = false;
                this.authUser = null;
                await showAlert('账号已删除');
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '删除失败');
            }
        },
        async importBackupPackage(event) {
            const file = event.target.files && event.target.files[0];
            event.target.value = '';
            if (!file) return;
            if (this.backupImportLoading) return;
            this.backupImportLoading = true;
            const fd = new FormData();
            fd.append('file', file);
            try {
                const res = await axios.post('/api/backup/import', fd);
                this.backupImportFile = file.name;
                this.backupImportPreview = { token: res.data.token, summary: res.data.summary };
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '导入失败');
            } finally {
                this.backupImportLoading = false;
            }
        },
        async confirmBackupImport() {
            if (!this.backupImportPreview || this.backupImportLoading) return;
            const s = this.backupImportPreview.summary;
            const message = `即将合并「${this.backupImportFile}」：备份含学科 ${s.subjects}、知识点 ${s.knowledge_points}、错题 ${s.questions}、复习记录 ${s.review_logs}、计划 ${s.review_plans}、学习资源 ${s.learning_resources}、AI 材料 ${s.ai_materials}。附件可恢复 ${s.uploads} 个，缺少 ${s.missing_uploads} 个。重名学科将合并，错题与知识点会新增。`;
            if (!await askConfirm(message, { title: '确认恢复备份', confirmText: '合并导入' })) return;
            this.backupImportLoading = true;
            try {
                const res = await axios.post('/api/backup/import', {
                    action: 'confirm', token: this.backupImportPreview.token
                });
                const result = res.data.stats || {};
                this.backupImportPreview = null;
                this.backupImportFile = null;
                await this.init();
                await showAlert(`导入完成：新增学科 ${result.subjects || 0}（合并同名 ${result.merged_subjects || 0}），知识点 ${result.knowledge_points || 0}，错题 ${result.questions || 0}，附件 ${result.uploads || 0}` +
                    (result.missing_uploads ? `。原备份缺少 ${result.missing_uploads} 个附件，请从原设备补充。` : ''));
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '导入失败');
            } finally {
                this.backupImportLoading = false;
            }
        },
        cancelBackupImport() {
            this.backupImportPreview = null;
            this.backupImportFile = null;
        },
        openResetModal() {
            this.resetPasswordForm = { username: '', old_password: '', new_password: '', confirm_password: '' };
            this.showResetModal = true;
        },
        async resetPassword() {
            if (!this.resetPasswordForm.old_password) {
                await showAlert('请输入原密码');
                return;
            }
            if (this.resetPasswordForm.new_password !== this.resetPasswordForm.confirm_password) {
                await showAlert('两次输入的密码不一致');
                return;
            }
            try {
                await axios.post('/api/auth/reset_password', {
                    username: this.resetPasswordForm.username,
                    old_password: this.resetPasswordForm.old_password,
                    new_password: this.resetPasswordForm.new_password
                });
                this.showResetModal = false;
                await showAlert('密码已重置，请使用新密码登录');
            } catch (e) {
                await showAlert((e.response && e.response.data && e.response.data.error) || '重置失败');
            }
        },
        emptyForm() {
            return emptyForm();
        },
        goTo(key) {
            this.flushEntryDraft();
            this.mobileMenuOpen = false;
            // 切换页面时关掉所有弹窗：否则弹窗及其全屏遮罩会留在最上层，
            // 挡住刚切过去的页面，看起来像「点了导航没反应」。
            this.dismissAllOverlays();
            if (key === 'trash') {
                this.currentNav = 'library';
                this.openTrash();
                return;
            }
            if (key === 'library') {
                this.trashMode = false;
            }
            if (key === 'weak' || key === 'report') {
                this.analysisTab = key === 'weak' ? 'weak' : 'overview';
                key = 'analysis';
            }
            this.currentNav = key;
            if (key === 'analysis') this.loadReport();
            if (key === 'graph') this.loadGraph();
            // 离开录入页就清掉方式选择，下次进入总是先看到三种方式的挑选页
            if (key !== 'input') this.inputMode = '';
            if (key === 'library') this.loadLibraryPage();
        },
        // 模板里调用：把确认框结果交回给等待中的 Promise
        resolveDialog(value) {
            resolveDialog(value);
        },
        // 关闭当前最上层的一个弹窗（Escape 键使用）。
        // 按「后开的先关」顺序判断，保证一次只退一层。
        closeTopOverlay() {
            for (const popup of [this.$refs?.subjectPopup, this.$refs?.nodePopup]) {
                if (popup?.matches(':popover-open')) {
                    popup.hidePopover();
                    this._popupTrigger?.focus({preventScroll:true});
                    return true;
                }
            }
            if (this.dialog && this.dialog.show) {
                resolveDialog(false);
                return true;
            }
            if (this.verifySetup) {
                const original = this.verifySetup.original;
                this.verifySetup = null;
                this.returnVerification(original);
                return true;
            }
            if (this.imagePreview.show) { this.closeImagePreview(); return true; }
            if (this.kpDetail && this.kpDetail.show) { this.closeKpDetail(); return true; }
            if (this.cameraActive) { this.closeCamera(); return true; }
            if (this.showKpSelector) { this.showKpSelector = false; return true; }
            if (this.batchKpModal && this.batchKpModal.show) { this.batchKpModal.show = false; return true; }
            if (this.showPlanModal) { this.showPlanModal = false; return true; }
            if (this.traceModal && this.traceModal.show) { this.traceModal.show = false; return true; }
            if (this.mindMapModal && this.mindMapModal.show) { this.closeMindMap(); return true; }
            if (this.typicalModal && this.typicalModal.show) { this.typicalModal.show = false; return true; }
            if (this.aiModal && this.aiModal.show) { this.aiModal.show = false; return true; }
            if (this.graphDetail && this.graphDetail.show) { this.closeGraphDetail(); return true; }
            if (this.detailQuestion) { this.detailQuestion = null; return true; }
            if (this.importPreview && this.importPreview.length) { this.cancelImport(); return true; }
            if (this.showEditModal) { this.closeEditModal(); return true; }
            if (this.showPendingKpModal) { this.showPendingKpModal = false; return true; }
            if (this.showDeleteSubjectModal) { this.showDeleteSubjectModal = false; this.pendingDeleteSubject = null; return true; }
            if (this.showAddSubjectModal) { this.showAddSubjectModal = false; return true; }
            if (this.showLlmModal) { this.showLlmModal = false; return true; }
            if (this.showResetModal) { this.showResetModal = false; return true; }
            if (this.showAccountModal) { this.showAccountModal = false; return true; }
            return false;
        },
        // 统一收起所有弹层。用于切页等场景，避免遮罩残留在最上层挡住新内容。
        dismissAllOverlays() {
            this.verifySetup = null;
            this.verificationFile = null;
            this.verificationHistory = [];
            if (this.imagePreview.show) this.closeImagePreview();
            this.showAccountModal = false;
            this.showResetModal = false;
            this.showLlmModal = false;
            if (this.showEditModal) this.closeEditModal();
            this.showPendingKpModal = false;
            this.showAddSubjectModal = false;
            this.showDeleteSubjectModal = false;
            this.showPlanModal = false;
            this.showKpSelector = false;
            this.detailQuestion = null;
            this.cameraActive = false;
            this.importPreview = [];
            this.pendingDeleteSubject = null;
            if (this.aiModal) this.aiModal.show = false;
            if (this.typicalModal) this.typicalModal.show = false;
            if (this.graphDetail) this.graphDetail.show = false;
            if (this.kpDetail) this.kpDetail.show = false;
            if (this.traceModal) this.traceModal.show = false;
            if (this.mindMapModal) this.mindMapModal.show = false;
            if (this.batchKpModal) this.batchKpModal.show = false;
        },
        isNavActive(nav) {
            if (nav.key === 'trash') return this.currentNav === 'library' && this.trashMode;
            if (nav.key === 'library') return this.currentNav === 'library' && !this.trashMode;
            return this.currentNav === nav.key;
        },
        async init() {
            this.loading = true;
            this.error = '';
            let step = '学科列表';
            try {
                await this.loadSubjects();
                if (this.subjects.length && !this.form.subject_id) {
                    this.form.subject_id = this.subjects[0].id;
                    this.kpForm.subject_id = this.subjects[0].id;
                    this.analysisFilter.subject_id = this.subjects[0].id;
                    this.reviewFilter.subject_id = this.subjects[0].id;
                    this.graphFilter.subject_id = this.subjects[0].id;
                }
                step = '知识点树';
                await this.loadKnowledgePoints();
                step = '错题列表';
                this.restoreLibraryFilters();
                await this.loadQuestions();
                step = '错题分页';
                await this.loadLibraryPage();
                step = '薄弱分析';
                await this.loadWeak();
                step = '复习推荐';
                await this.loadReview();
                step = '复习计划';
                await this.loadReviewPlans();
                step = '知识图谱';
                await this.loadGraph();

                step = '系统设置';
                await this.loadSettings();
                this.setupReminderTimer();
                this.$nextTick(() => this.renderMath());
            } catch (e) {
                // 指明失败的步骤与状态码，避免只看到一句无从下手的“数据加载失败”
                const detail = e.response
                    ? ('HTTP ' + e.response.status + ' ' + ((e.response.data && e.response.data.error) || ''))
                    : (e.message || String(e));
                this.error = '数据加载失败（' + step + '）：' + detail;
                console.error('[init] failed at step: ' + step, e);
            } finally {
                this.loading = false;
            }
        },
        async loadSubjects() {
            const res = await axios.get('/api/subjects');
            this.subjects = res.data;
            const first = this.subjects[0];
            if (!this.subjects.some(s => s.id === this.kpForm.subject_id) && first) this.selectSubjectDir(first);
            for (const filter of [this.analysisFilter, this.graphFilter]) {
                if (!this.subjects.some(s => s.id === filter.subject_id)) filter.subject_id = first?.id || null;
            }
        },
        async loadKnowledgePoints() {
            const res = await axios.get('/api/knowledge_points');
            this.knowledgePoints = res.data;
        },
        async loadQuestions() {
            const [recentRes, unmasteredRes] = await Promise.all([
                axios.get('/api/questions/page', { params: { page: 1, page_size: 5 } }),
                axios.get('/api/questions/page', { params: { page: 1, page_size: 1, status: 0 } })
            ]);
            this.questions = recentRes.data.items || [];
            this.dashboardStats = {
                total: recentRes.data.total || 0,
                unmastered: unmasteredRes.data.total || 0
            };
            this.$nextTick(() => this.renderMath());
        },
        async loadLibraryPage() {
            this.libraryLoading = true;
            try {
                const params = {
                    page: this.libraryPage,
                    page_size: this.libraryPageSize
                };
                if (this.filter.subject_id) params.subject_id = this.filter.subject_id;
                if (this.filter.status !== null) params.status = this.filter.status;
                if (this.filter.kp_id) params.kp_id = this.filter.kp_id;
                if (this.filter.keyword) params.keyword = this.filter.keyword;
                const res = await axios.get('/api/questions/page', { params });
                this.libraryItems = res.data.items || [];
                this.libraryTotal = res.data.total || 0;
                this.libraryPages = res.data.pages || 1;
                this.libraryPage = res.data.page || 1;
                if (this.libraryPage > this.libraryPages) {
                    this.libraryPage = this.libraryPages;
                    return await this.loadLibraryPage();
                }
                this.selectedQuestionIds = [];
                this.$nextTick(() => this.renderMath());
            } finally {
                this.libraryLoading = false;
            }
        },
        onLibrarySearch() {
            this.saveLibraryFilters();
            if (this._librarySearchTimer) clearTimeout(this._librarySearchTimer);
            this._librarySearchTimer = setTimeout(() => {
                this.libraryPage = 1;
                this.loadLibraryPage();
            }, 300);
        },
        onLibraryFilterChange() {
            this.closeLibraryKpPicker();
            this.saveLibraryFilters();
            this.libraryPage = 1;
            this.loadLibraryPage();
        },
        goLibraryPage(page) {
            this.closeLibraryKpPicker();
            if (page < 1 || page > this.libraryPages || page === this.libraryPage) return;
            this.libraryPage = page;
            this.loadLibraryPage();
            window.scrollTo({ top: 0, behavior: 'smooth' });
        },
        async loadWeak() {
            const subject = this.subjects[0];
            const request = this._homeWeakRequest = Symbol();
            this.homeWeakPoints = [];
            if (!subject) return;
            const res = await axios.get('/api/weak_points', { params: { subject_id: subject.id, top_n: 3 } });
            if (this._homeWeakRequest === request) this.homeWeakPoints = res.data.filter(p => p.question_count);
            if (this.currentNav === 'analysis') await this.loadReport();
        },
        openHomeAnalysis() {
            this.analysisFilter.subject_id = this.subjects[0]?.id || null;
            this.goTo('weak');
        },
        openDirectory(subjectId) {
            const subject = this.subjects.find(item => item.id === subjectId);
            if (subject) this.selectSubjectDir(subject);
            this.goTo('settings');
        },
        async loadReview(keepView = false) {
            const sid = this.reviewFilter.subject_id;
            this.reviewLoading = true;
            if (!keepView) {
                this.reviewQuestions = [];
                this.reviewSelectedKp = null;
                this.reviewSelectedQuestion = null;
                this.reviewAiContent = '';
                this.reviewView = 'home';
            }
            try {
                const res = await axios.get('/api/review/today', { params: sid ? { subject_id: sid } : {} });
                this.reviewAdvice = res.data.advice || '';
                this.reviewKps = res.data.knowledge_points || [];
                this.reviewRecommendations = res.data.recommendations || [];
            } finally {
                this.reviewLoading = false;
            }
        },
        async loadReviewPlans() {
            const res = await axios.get('/api/review/plans');
            this.reviewPlans = res.data.plans || [];
            this.reviewPlanCounts = res.data.counts || { today: 0, overdue: 0, total: 0 };
        },
        async requestReminderPermission() {
            if (!window.isSecureContext) {
                await showAlert('浏览器通知需要 HTTPS 或 localhost。手机通过局域网 IP 访问时，请优先使用「导出日历」把复习计划加入手机日历。');
                return;
            }
            if (!('Notification' in window)) {
                await showAlert('当前浏览器不支持系统通知，请使用手机日历导入复习计划。');
                return;
            }
            let permission = Notification.permission;
            if (permission === 'default') {
                permission = await Notification.requestPermission();
            }
            if (permission === 'granted') {
                this.settings.reminder_enabled = 'true';
                await this.saveReminderSettings();
                this.checkReminder(true);
                await showAlert('浏览器复习提醒已开启');
            } else {
                await showAlert('未获得通知权限，可在浏览器设置中重新开启。');
            }
        },
        async saveReminderSettings() {
            await axios.post('/api/settings', {
                reminder_enabled: this.settings.reminder_enabled,
                reminder_time: this.settings.reminder_time
            });
        },
        setupReminderTimer() {
            if (this._reminderTimer) clearInterval(this._reminderTimer);
            this.checkReminder();
            this._reminderTimer = setInterval(() => this.checkReminder(), 60000);
        },
        checkReminder(force = false) {
            if (!('Notification' in window) || Notification.permission !== 'granted') return;
            if (this.settings.reminder_enabled !== 'true') return;
            const now = new Date();
            const current = now.toTimeString().slice(0, 5);
            if (!force && current < (this.settings.reminder_time || '20:00')) return;
            if (!this.reviewPlanCounts.total) return;
            const todayKey = localDateString(now);
            if (localStorage.getItem('wrongbook_reminder_date') === todayKey) return;
            localStorage.setItem('wrongbook_reminder_date', todayKey);
            const overdue = this.reviewPlanCounts.overdue || 0;
            const today = this.reviewPlanCounts.today || 0;
            new Notification('错题本复习提醒', {
                body: `今天有 ${today} 条待复习计划${overdue ? `，另有 ${overdue} 条已逾期` : ''}`,
                icon: '/static/icons/icon-192.png'
            });
        },
        async generateTodayPlans() {
            if (!await askConfirm('根据当前薄弱知识点自动生成今日复习计划？')) return;
            const res = await axios.post('/api/review/plans/generate', {
                subject_id: this.reviewFilter.subject_id,
                limit: 10
            });
            await this.loadReviewPlans();
            await showAlert(`已生成 ${res.data.created} 条复习计划`);
        },
        openPlanModal(q) {
            this.planQuestion = q;
            this.planDate = localDateString();
            this.planNote = '';
            this.showPlanModal = true;
        },
        async savePlanForQuestion() {
            if (!this.planQuestion || !this.planDate) return;
            if (!await askConfirm(`确认把这道题安排到 ${this.planDate} 复习？`)) return;
            await axios.post('/api/review/plans', {
                question_id: this.planQuestion.id,
                plan_date: this.planDate,
                note: this.planNote
            });
            this.showPlanModal = false;
            await this.loadReviewPlans();
            await showAlert('已加入复习计划');
        },
        async completePlan(plan, result) {
            const label = result === 1 ? '已完成' : '已跳过';
            if (!await askConfirm(`确认把这条计划标记为「${label}」？`)) return;
            await axios.post(`/api/review/plans/${plan.id}/complete`, { result });
            await this.loadReviewPlans();
            await this.loadReview();
            await this.loadQuestions();
        },
        async startPlan(plan, plans = null) {
            if (this.planOpening) return;
            this.planOpening = true;
            try {
                const question = await this.planQuestionDetail(plan);
                this.goTo('review');
                this.reviewSelectedKp = null;
                this.reviewQuestions = [];
                if (plans) this.reviewSession = { active: true, plans: true, queue: plans.slice(), index: 0, results: [] };
                this.openReviewQuestion(question, !!plans);
            } catch (err) {
                await showAlert('未能打开计划中的错题，请刷新后重试。');
            } finally {
                this.planOpening = false;
            }
        },
        async planQuestionDetail(plan) {
            const response = await axios.get('/api/questions/' + plan.question_id);
            return { ...response.data, plan_id: plan.id };
        },
        async deletePlan(plan) {
            if (!await askConfirm('确定删除这条复习计划？')) return;
            await axios.delete(`/api/review/plans/${plan.id}`);
            await this.loadReviewPlans();
        },
        async loadGraph() {
            const sid = this.graphFilter.subject_id;
            const requestId = this._graphRequestId = (this._graphRequestId || 0) + 1;
            this.graphSearch = '';
            this.graphError = '';
            this.graphNodes = [];
            this.graphSubject = null;
            this.graphLoading = !!sid;
            this.graphMobileParent = null;
            this.graphMobilePath = [];
            if (!sid) return;
            try {
            const res = await axios.get('/api/knowledge_graph', { params: { subject_id: sid } });
            // 快速切换学科时，只接收最后一次请求，避免旧数据覆盖当前学科。
            if (requestId !== this._graphRequestId) return;
            this.graphSubject = res.data.subject || null;
            this.graphNodes = res.data.nodes || [];
            this.graphMobileParent = null;
            this.graphMobilePath = [];
            this.$nextTick(() => this.renderGraphChart());
            } catch (err) {
                if (requestId === this._graphRequestId) this.graphError = '知识图谱加载失败，请检查网络后重试。';
            } finally {
                if (requestId === this._graphRequestId) this.graphLoading = false;
            }
        },
        graphParentName(node) {
            const parent = this.graphNodes.find(item => item.id === node.parent_id);
            return parent ? parent.name : (this.graphSubject ? this.graphSubject.name : '学科');
        },
        async loadReport() {
            const sid = this.analysisFilter.subject_id;
            const request = this._analysisRequest = Symbol();
            this.reportData = null;
            this.analysisError = '';
            this.weakShowAll = false;
            if (!sid) return;
            try {
                const { data } = await axios.get('/api/reports/summary', { params: { subject_id: sid } });
                if (this._analysisRequest !== request || sid !== this.analysisFilter.subject_id) return;
                if (data.subject_id !== sid) throw new Error('学科不匹配');
                this.reportData = data;
                this.drawAnalysis();
            } catch (error) {
                if (this._analysisRequest === request) this.analysisError = '当前学科的分析加载失败。';
            }
        },
        drawAnalysis() {
            this.$nextTick(() => {
                if (this.currentNav !== 'analysis' || !this.reportData) return;
                if (this.analysisTab === 'weak') this.renderTrendChart();
                else this.renderReportCharts();
            });
        },
        renderReportCharts() {
            if (!window.echarts || !this.reportData) return;
            const statusEl = this.$refs.reportStatusChart;

            if (statusEl) {
                if (this._reportStatusChart) this._reportStatusChart.dispose();
                this._reportStatusChart = window.echarts.init(statusEl);
                const sc = this.reportData.totals.status_counts || {};
                this._reportStatusChart.setOption({
                    tooltip: { trigger: 'item' },
                    legend: { bottom: 0 },
                    series: [{
                        type: 'pie',
                        radius: ['42%', '70%'],
                        data: [
                            { name: '未掌握', value: sc[0] || 0, itemStyle: { color: cssToken('--c-danger') } },
                            { name: '已掌握', value: sc[1] || 0, itemStyle: { color: cssToken('--c-success') } },
                            { name: '已复习', value: sc[2] || 0, itemStyle: { color: cssToken('--c-warning') } },
                            { name: '已归档', value: sc[3] || 0, itemStyle: { color: cssToken('--c-text-muted') } }
                        ]
                    }]
                });
            }
        },
        renderTrendChart() {
            if (!window.echarts) return;
            const el = this.$refs.trendChartEl;
            if (!el) return;
            if (this.trendChart) {
                this.trendChart.dispose();
                this.trendChart = null;
            }
            this.trendChart = window.echarts.init(el);
            const dates = this.trendData.map(d => d.date.slice(5));
            this.trendChart.setOption({
                tooltip: { trigger: 'axis' },
                legend: { data: ['新增错题', '复习仍错'], bottom: 0 },
                grid: { left: 40, right: 20, top: 30, bottom: 45 },
                xAxis: { type: 'category', data: dates, boundaryGap: false },
                yAxis: { type: 'value', minInterval: 1 },
                series: [
                    {
                        name: '新增错题',
                        type: 'line',
                        smooth: true,
                        data: this.trendData.map(d => d.added),
                        itemStyle: { color: cssToken('--c-brand-500') },
                        areaStyle: { color: cssToken('--c-brand-100') }
                    },
                    {
                        name: '复习仍错',
                        type: 'line',
                        smooth: true,
                        data: this.trendData.map(d => d.wrong_reviews),
                        itemStyle: { color: cssToken('--c-danger') },
                        areaStyle: { color: cssToken('--c-surface-muted') }
                    }
                ]
            });
        },
        buildGraphTree() {
            const byId = {};
            this.graphNodes.forEach(n => { byId[n.id] = { id: n.id, name: n.name, value: n.question_count || 0, children: [] }; });
            const roots = [];
            this.graphNodes.forEach(n => {
                const item = byId[n.id];
                if (n.parent_id && byId[n.parent_id]) {
                    byId[n.parent_id].children.push(item);
                } else {
                    roots.push(item);
                }
            });
            const clean = node => {
                if (!node.children.length) delete node.children;
                else node.children.forEach(clean);
                return node;
            };
            roots.forEach(clean);
            return { name: this.graphSubject ? this.graphSubject.name : '学科', children: roots };
        },
        renderGraphChart() {
            if (!window.echarts || this.graphChartMode === 'layered') return;
            const el = this.$refs.graphChartEl;
            if (!el || !this.graphSubject) return;
            if (this.graphChart) {
                this.graphChart.dispose();
                this.graphChart = null;
            }
            this.graphChart = window.echarts.init(el);
            this.graphChart.on('click', params => {
                const node = this.graphNodes.find(item => params.data && item.id === params.data.id);
                if (node) this.openGraphNode(node);
            });
            const data = this.buildGraphTree();
            if (this.graphChartMode === 'tree') {
                this.graphChart.setOption({
                    tooltip: { trigger: 'item' },
                    series: [{
                        type: 'tree',
                        roam: true,
                        expandAndCollapse: false,
                        initialTreeDepth: -1,
                        data: [data],
                        layout: 'orthogonal',
                        orient: 'LR',
                        symbolSize: 12,
                        edgeShape: 'curve',
                        label: { position: 'left', align: 'right', fontSize: 13 },
                        leaves: { label: { position: 'right', align: 'left' } },
                        lineStyle: { color: cssToken('--c-brand-300'), width: 2 },
                        emphasis: { focus: 'descendant' }
                    }]
                });
            }
        },
        switchGraphMode(mode) {
            this.graphChartMode = mode;
            this.$nextTick(() => this.renderGraphChart());
        },
        openGraphMobileNode(node) {
            const children = this.graphNodes.filter(n => n.parent_id === node.id);
            if (children.length) {
                this.graphMobilePath.push(node);
                this.graphMobileParent = node.id;
            } else {
                this.openGraphNode(node);
            }
        },
        backGraphMobile() {
            const last = this.graphMobilePath.pop();
            this.graphMobileParent = last && last.parent_id ? last.parent_id : null;
        },
        async closeGraphDetail() {
            const d = this.graphDetail;
            if (d.saving || d.uploading) return;
            const dirty = d.description !== (d.kp.description || '') || !!d.newContent ||
                d.materials.some(m => m.editing && m.content !== m.original) ||
                (d.resourceForm && JSON.stringify(d.resourceForm) !== d.originalResource) || !!d.aiContent || !!d.aiDraftContent;
            if (dirty && !await askConfirm('放弃尚未保存的编辑并返回？', {confirmText:'放弃并返回'})) return;
            if (this.aiCancelController) this.aiCancelController.abort();
            d.show = false;
            this.$nextTick(() => this._readerTrigger?.focus({preventScroll:true}));
        },
        safeCourseLink(url) {
            return typeof url === 'string' && /^https?:\/\//i.test(url);
        },
        editReaderResource(resource) {
            const d = this.graphDetail;
            d.resourceForm = resource ? {...resource} : {type:'textbook', title:'', url:'', page:'', content:'', attachment:''};
            d.originalResource = JSON.stringify(d.resourceForm);
            d.aiResources = [];
        },
        async openGraphNode(kp) {
            this._readerTrigger = document.activeElement;
            const byId = {};
            const nodes = this.currentNav === 'settings' ? this.knowledgePoints : this.graphNodes;
            nodes.forEach(k => { byId[k.id] = k; });
            const names = [kp.name];
            let cur = kp.parent_id && byId[kp.parent_id] ? byId[kp.parent_id] : null;
            while (cur) {
                names.unshift(cur.name);
                cur = cur.parent_id && byId[cur.parent_id] ? byId[cur.parent_id] : null;
            }
            const subject = this.subjects.find(item => item.id === kp.subject_id) || this.graphSubject;
            if (subject) names.unshift(subject.name);
            this.graphDetail = {
                show: true, origin: this.currentNav, editDescription: false, addNote: false, saving: false, uploading: false,
                kp,
                path: names.join(' > '),
                description: kp.description || '',
                materials: [],
                aiContent: '',
                aiLoading: false,
                newType: 'note',
                newContent: '',
                resources: [],
                loadError: '',
                resourceForm: null,
                tab: 'overview',
                aiResources: [],
                aiResourcesLoading: false,
                aiDraftContent: '',
                aiDraftLoading: false
            };
            const detail = this.graphDetail;
            this.$nextTick(() => this.$refs.readerBack?.focus({preventScroll:true}));
            try {
                const res = await axios.get('/api/ai/materials', { params: { kp_id: kp.id } });
                detail.materials = res.data || [];
                const rr = await axios.get(`/api/knowledge_points/${kp.id}/resources`);
                detail.resources = rr.data || [];
            } catch (e) {
                detail.materials = [];
                // 不能静默：否则用户以为「这个知识点没有内容」，
                // 实际是加载失败，会误以为数据丢了。
                detail.loadError = '知识库内容加载失败：' +
                    ((e.response && e.response.data && e.response.data.error) || e.message || '未知错误');
            }
        },
        async generateGraphSummary() {
            if (!(await this.ensureApiKey())) return;
            if (this.aiCancelController) this.aiCancelController.abort();
            const controller = new AbortController();
            this.aiCancelController = controller;
            this.graphDetail.aiLoading = true;
            try {
                this.graphDetail.aiContent = '';
                await this.streamAi({
                    kp_id: this.graphDetail.kp.id,
                    mode: 'summary'
                }, delta => {
                    this.graphDetail.aiContent += delta;
                }, controller.signal);
                this.graphDetail.aiContent = this.humanizeMath(this.graphDetail.aiContent);
            } catch (err) {
                if (!controller.signal.aborted) await showAlert((err.response && err.response.data && err.response.data.error) || err.message || '生成失败');
            } finally {
                if (this.aiCancelController === controller) {
                    this.aiCancelController = null;
                    this.graphDetail.aiLoading = false;
                }
            }
        },
        async saveGraphDescription() {
            if (!await askConfirm('确认保存知识点说明？')) return;
            await axios.post(`/api/knowledge_points/${this.graphDetail.kp.id}/description`, {
                description: this.graphDetail.description
            });
            this.graphDetail.kp.description = this.graphDetail.description;
            this.graphDetail.editDescription = false;
            await this.loadKnowledgePoints();
            await showAlert('知识点说明已保存');
        },
        async saveMaterialEdit(m) {
            if (!await askConfirm('确认保存这份知识库内容的修改？')) return;
            await axios.post(`/api/ai/materials/${m.id}`, { content: m.content });
            m.editing = false;
            await showAlert('已保存修改');
        },
        // 新增知识库内容里的「AI 推荐」：按当前选中的类型生成一份精简草稿，
        // 先放进 aiDraftContent，由用户点「用 AI 结果填充」再写入输入框，
        // 避免直接覆盖用户已经手打的内容。
        async generateMaterialDraft(containerKey) {
            if (!(await this.ensureApiKey())) return;
            if (this.aiCancelController) this.aiCancelController.abort();
            const controller = new AbortController();
            this.aiCancelController = controller;
            const c = this[containerKey];
            const type = c.newType || 'note';
            c.aiDraftLoading = true;
            c.aiDraftContent = '';
            // 笔记没有专用生成模板，退化成知识点精要草稿
            const mode = (type === 'note' || type === 'custom') ? 'summary' : type;
            try {
                const res = await axios.post('/api/ai/generate', {
                    kp_id: c.kp.id,
                    mode
                }, { signal: controller.signal });
                c.aiDraftContent = res.data.content || '';
                if (!c.aiDraftContent) {
                    await showAlert('AI 没有返回内容，请稍后重试');
                }
            } catch (err) {
                if (!controller.signal.aborted) await showAlert((err.response && err.response.data && err.response.data.error) || 'AI 推荐失败');
            } finally {
                if (this.aiCancelController === controller) {
                    this.aiCancelController = null;
                    c.aiDraftLoading = false;
                }
            }
        },
        applyMaterialDraft(containerKey) {
            const c = this[containerKey];
            if (!c.aiDraftContent) return;
            c.newContent = c.aiDraftContent;
        },
        async createMaterial(containerKey) {
            const c = this[containerKey];
            const content = (c.newContent || '').trim();
            if (!content) {
                await showAlert('请输入内容');
                return;
            }
            if (!await askConfirm('确认新增这条知识库内容？')) return;
            // 防止确认框关闭后、请求返回前再次点击导致重复插入
            if (this._creatingMaterial) return;
            this._creatingMaterial = true;
            try {
                await axios.post('/api/ai/materials', {
                    kp_id: c.kp.id,
                    mode: c.newType,
                    content
                });
                c.newContent = '';
                c.aiDraftContent = '';
                c.addNote = false;
                await this.reloadMaterials(containerKey);
            } finally {
                this._creatingMaterial = false;
            }
        },
        async deleteMaterial(m, containerKey) {
            if (!await askConfirm('确定删除这条知识库内容？')) return;
            await axios.delete(`/api/ai/materials/${m.id}`);
            await this.reloadMaterials(containerKey);
        },
        async reloadMaterials(containerKey) {
            const c = this[containerKey];
            const res = await axios.get('/api/ai/materials', { params: { kp_id: c.kp.id } });
            c.materials = res.data || [];
        },
        async saveGraphSummary() {
            if (!this.graphDetail.aiContent.trim()) return;
            if (!await askConfirm('确认把这份知识点精要保存到知识库？')) return;
            await axios.post('/api/ai/save', {
                kp_id: this.graphDetail.kp.id,
                mode: 'summary',
                content: this.graphDetail.aiContent
            });
            const res = await axios.get('/api/ai/materials', { params: { kp_id: this.graphDetail.kp.id } });
            this.graphDetail.materials = res.data || [];
            this.graphDetail.aiContent = '';
            await showAlert('已保存');
        },
        async applyGraphSummaryAsDescription() {
            if (!this.graphDetail.aiContent.trim()) return;
            if (!await askConfirm('确认把这份 AI 精要设为该知识点的详细说明？')) return;
            await axios.post(`/api/knowledge_points/${this.graphDetail.kp.id}/description`, {
                description: this.graphDetail.aiContent
            });
            this.graphDetail.kp.description = this.graphDetail.aiContent;
            this.graphDetail.description = this.graphDetail.aiContent;
            this.graphDetail.aiContent = '';
            this.graphDetail.editDescription = false;
            await this.loadKnowledgePoints();
            await showAlert('已更新知识点说明');
        },
        async saveResource() {
            const d = this.graphDetail;
            const payload = {...d.resourceForm};
            if (d.saving || d.uploading) return;
            if (!payload.title && !payload.url && !payload.content && !payload.page && !payload.attachment) {
                await showAlert('请填写资料内容或上传附件');
                return;
            }
            if (payload.type === 'course' && payload.url && !this.safeCourseLink(payload.url)) {
                await showAlert('请输入 http 或 https 课程链接');
                return;
            }
            d.saving = true;
            try {
                const url = payload.id ? '/api/resources/' + payload.id : '/api/knowledge_points/' + d.kp.id + '/resources';
                await axios.post(url, payload);
                d.resourceForm = null;
                d.resources = (await axios.get('/api/knowledge_points/' + d.kp.id + '/resources')).data;
            } catch (error) {
                await showAlert(d.resourceForm ? '保存失败，请检查内容后重试。' : '资料已保存，重新打开详情可刷新列表。');
            } finally { d.saving = false; }
        },
        async deleteResource(resource) {
            if (!await askConfirm('确定删除「' + (resource.title || '未命名资料') + '」？')) return;
            const d = this.graphDetail;
            await axios.delete('/api/resources/' + resource.id);
            d.resourceForm = null;
            d.resources = d.resources.filter(r => r.id !== resource.id);
        },
        async uploadResourceAttachment(event) {
            const file = event.target.files?.[0];
            if (!file) return;
            const d = this.graphDetail, form = d.resourceForm;
            const fd = new FormData();
            fd.append('file', file);
            d.uploading = true;
            try {
                const res = await axios.post('/api/upload_attachment', fd);
                form.attachment = res.data.url;
            } catch (error) { await showAlert('附件上传失败，请重新选择文件。'); }
            finally { d.uploading = false; }
        },
        async generateAiResources() {
            const detail = this.graphDetail;
            if (!(await this.ensureApiKey())) return;
            detail.aiResourcesLoading = true;
            try {
                const res = await axios.post('/api/ai/generate', {
                    kp_id: detail.kp.id,
                    mode: 'resources'
                });
                detail.aiResources = res.data.resources || [];
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '推荐失败');
            } finally {
                detail.aiResourcesLoading = false;
            }
        },
        // 把 AI 推荐的一条结果填进「新增我的资源」表单，用户可以改完再保存
        useAiResource(item) {
            this.graphDetail.resourceForm = {
                type: item.type === 'course' ? 'course' : 'note',
                title: item.title || '',
                url: item.url || '',
                page: '',
                content: item.content || '',
                attachment: ''
            };
        },
        async saveAiResource(item) {
            if (!await askConfirm('确认把这条 AI 推荐保存到学习资源？')) return;
            await axios.post(`/api/knowledge_points/${this.graphDetail.kp.id}/resources`, {
                type: item.type === 'course' ? 'course' : 'note',
                title: item.title || '',
                url: item.url || '',
                content: item.content || ''
            });
            const res = await axios.get(`/api/knowledge_points/${this.graphDetail.kp.id}/resources`);
            this.graphDetail.resources = res.data || [];
            this.graphDetail.resourceForm = null;
            await showAlert('已保存到学习资源');
        },
        async selectReviewKp(kp) {
            this.reviewSession = emptyReviewSession();
            this.reviewSelectedKp = kp;
            const res = await axios.get('/api/questions', { params: { kp_id: kp.id } });
            this.reviewQuestions = res.data;
            this.reviewSelectedQuestion = null;
            this.reviewAiContent = '';
            this.reviewShowAnswer = false;
            this.reviewView = 'questions';
            this.$nextTick(() => this.renderMath());
        },
        backToReviewHome() {
            if (this.reviewShortcutHintVisible) this.dismissReviewShortcutHint();
            this.reviewSession = emptyReviewSession();
            this.reviewView = 'home';
            this.reviewSelectedQuestion = null;
            this.reviewAiContent = '';
            this.reviewShowAnswer = false;
        },
        backToReviewQuestions() {
            if (this.reviewShortcutHintVisible) this.dismissReviewShortcutHint();
            this.reviewSession = emptyReviewSession();
            this.reviewView = this.reviewSelectedKp ? 'questions' : 'home';
            this.reviewSelectedQuestion = null;
            this.reviewAiContent = '';
            this.reviewShowAnswer = false;
        },
        openReviewQuestion(q, inSession = false) {
            if (this.aiCancelController) this.aiCancelController.abort();
            if (!inSession) this.reviewSession = emptyReviewSession();
            this.reviewSelectedQuestion = q;
            this.reviewAiContent = '';
            this.reviewShowAnswer = false;
            this.reviewAttemptText = '';
            this.reviewRecorded = false;
            this.reviewHistory = null;
            this.reviewHistoryError = '';
            this.reviewView = 'detail';
            this.maybeShowReviewShortcutHint();
            if (!q.verification_id) this.loadReviewHistory(q.id);
            this.$nextTick(() => this.renderMath());
        },
        startReviewSession() {
            if (!this.reviewQuestions.length || this.reviewSaving) return;
            // 固定本轮队列，保存结果后列表重排也不会跳题或重复计数。
            this.reviewSession = { active: true, queue: this.reviewQuestions.map(question => ({ ...question })),
                index: 0, results: [] };
            this.openReviewQuestion(this.reviewSession.queue[0], true);
        },
        async nextSessionQuestion() {
            if (!this.reviewSession.active || !this.reviewRecorded || this.reviewSaving) return;
            if (this.reviewSession.index + 1 >= this.reviewSession.queue.length) {
                this.finishReviewSession();
                return;
            }
            if (this.planOpening) return;
            const session = this.reviewSession;
            const next = session.queue[session.index + 1];
            this.planOpening = true;
            try {
                const question = session.plans ? await this.planQuestionDetail(next) : next;
                if (!session.active || this.reviewSession !== session) return;
                session.index += 1;
                this.openReviewQuestion(question, true);
            } catch (err) {
                await showAlert('下一道题加载失败，请重试。');
            } finally {
                this.planOpening = false;
            }
        },
        finishReviewSession() {
            if (this.reviewShortcutHintVisible) this.dismissReviewShortcutHint();
            this.reviewSession.active = false;
            this.reviewView = 'summary';
            this.reviewSelectedQuestion = null;
            this.reviewAiContent = '';
        },
        async endReviewSession() {
            if (this.reviewSaving) return;
            if (!await askConfirm(`结束本轮复习？已保存 ${this.reviewSession.results.length}/${this.reviewSession.queue.length} 题，未保存的作答不会计入结果。`)) return;
            this.finishReviewSession();
        },
        async loadReviewHistory(qid) {
            try {
                const res = await axios.get(`/api/questions/${qid}/reviews`);
                if (this.reviewSelectedQuestion && this.reviewSelectedQuestion.id === qid) {
                    this.reviewHistory = res.data;
                    this.reviewHistoryError = '';
                }
            } catch (err) {
                if (this.reviewSelectedQuestion && this.reviewSelectedQuestion.id === qid) {
                    this.reviewHistoryError = '复习记录加载失败，可返回列表后重试。';
                }
            }
        },
        async revealReviewAnswer(skip = false) {
            if (!skip && !this.reviewAttemptText.trim()) {
                await showAlert('请先写下本次答案或思路；暂时不会可以点击“暂时不会，查看答案”。');
                return;
            }
            this.reviewShowAnswer = true;
            this.$nextTick(() => this.renderMath());
        },
        retryReviewQuestion() {
            if (this.reviewSelectedQuestion) delete this.reviewSelectedQuestion.plan_id;
            this.reviewAttemptText = '';
            this.reviewShowAnswer = false;
            this.reviewRecorded = false;
            this.reviewAiContent = '';
        },
        async explainReviewQuestion() {
            if (!this.reviewSelectedQuestion || !this.reviewShowAnswer) return;
            if (!(await this.ensureApiKey())) return;
            if (this.aiCancelController) this.aiCancelController.abort();
            const controller = new AbortController();
            this.aiCancelController = controller;
            this.reviewAiLoading = true;
            try {
                this.reviewAiContent = '';
                await this.streamAi({
                    mode: 'explain',
                    question_id: this.reviewSelectedQuestion.id
                }, delta => {
                    this.reviewAiContent += delta;
                }, controller.signal);
                this.reviewAiContent = this.humanizeMath(this.reviewAiContent);
            } catch (err) {
                if (!controller.signal.aborted) await showAlert((err.response && err.response.data && err.response.data.error) || err.message || 'AI 解答失败');
            } finally {
                if (this.aiCancelController === controller) {
                    this.aiCancelController = null;
                    this.reviewAiLoading = false;
                }
            }
        },
        async markReview(q, result) {
            if (!this.reviewShowAnswer || this.reviewRecorded || this.reviewSaving) return;
            if (q.verification_id) {
                this.reviewSaving = true;
                try {
                    await axios.post('/api/verification/'+q.verification_id+'/result',{result,attempt_text:this.reviewAttemptText});
                    this.reviewRecorded = true;
                } catch(e) { await showAlert('保存自评失败，可以重试。'); }
                finally { this.reviewSaving = false; }
                return;
            }
            const label = result === 1 ? '本次答对' : '本次仍错';
            const status = result === 1 ? '已掌握' : '未掌握';
            if (!await askConfirm(`确认记录「${label}」？当前题目状态将同步为「${status}」。这是本次自评，不代表已经长期掌握。`)) return;
            if (this.reviewSaving || this.reviewRecorded) return;
            this.reviewSaving = true;
            try {
                const saved = await axios.post(`/api/questions/${q.id}/review`, {
                    result, attempt_text: this.reviewAttemptText, plan_id: q.plan_id
                });
                this.reviewRecorded = true;
                this.reviewHistory = saved.data.history;
                if (this.reviewSession.active) {
                    this.reviewSession.results.push({ id: q.id, plan_id: q.plan_id, title_text: q.title_text, result });
                }
                if (this.reviewSelectedKp) {
                    const res = await axios.get('/api/questions', { params: { kp_id: this.reviewSelectedKp.id } });
                    this.reviewQuestions = res.data;
                }
                if (q.plan_id) await this.loadReviewPlans();
                const fresh = this.reviewQuestions.find(item => item.id === q.id);
                if (fresh) this.reviewSelectedQuestion = fresh;
                const keepKp = this.reviewSelectedKp;
                await this.loadReview(true);
                this.reviewSelectedKp = keepKp ? (this.reviewKps.find(kp => kp.id === keepKp.id) || keepKp) : null;
                this.reviewView = 'detail';
                await this.loadQuestions();
                await this.loadWeak();
            } catch (err) {
                await showAlert(this.reviewRecorded ? '本次复习已保存，部分列表刷新失败，请稍后刷新。' :
                    ((err.response && err.response.data && err.response.data.error) || '复习记录保存失败，请重试。'));
            } finally {
                this.reviewSaving = false;
            }
        },
        async loadSettings() {
            const res = await axios.get('/api/settings');
            this.settings = res.data;
        },
        statusText(s) {
            return ['未掌握', '已掌握', '已复习', '已归档'][s] || '未知';
        },
        heatColor(v) {
            if (v >= 7) return cssToken('--c-danger');
            if (v >= 4) return cssToken('--c-warning');
            return cssToken('--c-success');
        },
        async openCamera() {
            if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
                this.cameraError = '当前浏览器不支持摄像头，已改为打开系统拍摄';
                this.$nextTick(() => {
                    this.$refs.captureInput && this.$refs.captureInput.click();
                });
                return;
            }
            this.cameraError = '';
            this.cameraActive = true;
            try {
                const stream = await navigator.mediaDevices.getUserMedia({
                    video: { facingMode: 'environment', width: { ideal: 1280 }, height: { ideal: 960 } },
                    audio: false
                });
                this.cameraStream = stream;
                await this.$nextTick();
                const video = this.$refs.cameraVideo;
                if (video) {
                    video.srcObject = stream;
                    await video.play().catch(() => {});
                }
            } catch (err) {
                this.cameraActive = false;
                this.cameraError = '无法打开摄像头：' + (err.message || err);
                this.$refs.captureInput && this.$refs.captureInput.click();
            }
        },
        closeCamera() {
            if (this.cameraStream) {
                this.cameraStream.getTracks().forEach(t => t.stop());
            }
            this.cameraStream = null;
            this.cameraActive = false;
            this.cameraError = '';
        },
        takePhoto() {
            const video = this.$refs.cameraVideo;
            if (!video || !video.videoWidth) return;
            const canvas = document.createElement('canvas');
            canvas.width = video.videoWidth;
            canvas.height = video.videoHeight;
            canvas.getContext('2d').drawImage(video, 0, 0);
            canvas.toBlob(blob => {
                if (!blob) return;
                const file = new File([blob], 'camera_' + Date.now() + '.jpg', { type: 'image/jpeg' });
                this.closeCamera();
                this.processImageFile(file, 'title_images', true);
            }, 'image/jpeg', 0.9);
        },
        handleImageUpload(e) {
            const file = e.target.files && e.target.files[0];
            e.target.value = '';
            this.processImageFile(file, 'title_images', true);
        },
        imageListFor(field) {
            if (!Array.isArray(this.form[field])) this.form[field] = [];
            return this.form[field];
        },
        syncTitleImage() {
            this.form.title_image = (this.form.title_images && this.form.title_images[0]) || '';
        },
        questionImages(question, field = 'title_images') {
            if (!question) return [];
            let list = Array.isArray(question[field]) ? question[field] : [];
            list = list.filter(item => typeof item === 'string' && item.trim()).map(item => item.trim());
            if (field === 'title_images' && !list.length && typeof question.title_image === 'string' && question.title_image.trim()) {
                list = [question.title_image.trim()];
            }
            return Array.from(new Set(list)).slice(0, 3);
        },
        itemHasImages(item) {
            return this.questionImages(item, 'title_images').length > 0
                || this.questionImages(item, 'answer_images').length > 0
                || this.questionImages(item, 'analysis_images').length > 0;
        },
        async pickImage(field = 'title_images') {
            const list = this.imageListFor(field);
            if (list.length >= 3) {
                await showAlert('每类图片最多上传 3 张，请先移除一张再添加。');
                return;
            }
            const input = document.createElement('input');
            input.type = 'file';
            input.accept = 'image/jpeg,image/png,image/webp,image/bmp,image/gif';
            input.onchange = () => {
                const file = input.files && input.files[0];
                if (file) this.processImageFile(file, field, false);
            };
            input.click();
        },
        stopOcrRequest(reason = 'discard') {
            if (!this.ocrCancelController) return;
            this.ocrCancelController._wrongbookAbortReason = reason;
            this.ocrCancelController.abort();
            this.ocrCancelController = null;
            this.form.ocrLoading = false;
        },
        discardOcrSession() {
            const session = this.ocrSession || { image: '', text: '', beforeText: null };
            if (!session.image && !session.text) {
                this.form.ocrTextReceived = false;
                return;
            }
            if (session.image) {
                const list = this.imageListFor('title_images');
                const index = list.indexOf(session.image);
                if (index !== -1) list.splice(index, 1);
                this.syncTitleImage();
            }
            if (session.text) {
                const oldText = session.text;
                const current = this.form.title_text || '';
                const hasBefore = session.beforeText !== undefined && session.beforeText !== null;
                const before = hasBefore ? String(session.beforeText) : '';
                if (hasBefore && (current === before || current.startsWith(before + '\n'))) {
                    // OCR 是追加写入的：恢复到识别前的题干，连用户在 OCR 段内的修改一起撤销。
                    this.form.title_text = before;
                } else if (hasBefore && before === '') {
                    this.form.title_text = '';
                } else if (current === oldText) {
                    this.form.title_text = '';
                } else if (current.endsWith('\n' + oldText)) {
                    this.form.title_text = current.slice(0, -(oldText.length + 1)).replace(/\s+$/, '');
                } else if (current.startsWith(oldText + '\n')) {
                    this.form.title_text = current.slice(oldText.length + 1).replace(/^\s+/, '');
                } else if (current.includes(oldText)) {
                    this.form.title_text = current.replace(oldText, '')
                        .replace(/\n{3,}/g, '\n\n').replace(/^\s+|\s+$/g, '');
                }
            }
            this.ocrSession = { image: '', text: '', beforeText: null };
            this.form.ocrTextReceived = false;
        },
        removeFormImage(field, index) {
            const list = this.imageListFor(field);
            if (index < 0 || index >= list.length) return;
            const removed = list[index];
            list.splice(index, 1);
            if (field === 'title_images') {
                this.syncTitleImage();
                // 用户手动移除的正是刚才 OCR 上传的那张照片时，一并撤销它写入的题干文字，
                // 避免出现“图片删掉了、错误识别文字还留在表单里”的半截状态。
                if (!this.showEditModal && this.ocrSession && this.ocrSession.image
                        && this.ocrSession.image === removed) {
                    this.discardOcrSession();
                }
            }
        },
        appendFormImage(field, url) {
            if (typeof url !== 'string' || !url.trim()) return;
            const list = this.imageListFor(field);
            const clean = url.trim();
            if (!list.includes(clean) && list.length < 3) list.push(clean);
            if (field === 'title_images') this.syncTitleImage();
        },
        async processImageFile(file, field = 'title_images', cameraFlow = false) {
            if (!file) return;
            if (file.size && file.size > 32 * 1024 * 1024) {
                await showAlert('图片不能超过 32 MB，请压缩后再上传。');
                return;
            }
            const isTitle = field === 'title_images';
            const replaceOcrSession = isTitle && cameraFlow;
            if (replaceOcrSession) {
                // 重新拍照/选择图片或退出后重选：自动撤销上一次 OCR 写入的题干和图片。
                if (this.ocrCancelController) this.stopOcrRequest('replace');
                this.discardOcrSession();
            }
            const list = this.imageListFor(field);
            if (list.length >= 3) {
                await showAlert('每类图片最多上传 3 张，请先移除一张再添加。');
                return;
            }
            const useOcr = replaceOcrSession && String(this.settings.ocr_enabled) !== 'false';
            if (!useOcr) {
                try {
                    const fd = new FormData();
                    fd.append('file', file);
                    const res = await axios.post('/api/upload_image', fd);
                    this.appendFormImage(field, res.data.url);
                    if (replaceOcrSession) {
                        this.ocrSession = { image: res.data.url, text: '',
                            beforeText: this.form.title_text || '' };
                    }
                } catch (err) {
                    await showAlert((err.response && err.response.data && err.response.data.error)
                        || '图片保存失败，请检查图片分辨率或稍后重试。');
                }
                return;
            }
            const controller = new AbortController();
            this.ocrCancelController = controller;
            this.form.ocrLoading = true;
            this.form.ocrTextReceived = false;
            const beforeText = this.form.title_text || '';
            let imageSaved = false;
            try {
                const fd = new FormData();
                fd.append('file', file);
                const ocrRes = await axios.post('/api/ocr', fd, { signal: controller.signal });
                const ocrText = typeof ocrRes.data.text === 'string' ? ocrRes.data.text : '';
                if (ocrText) {
                    this.form.ocrTextReceived = true;
                    this.form.title_text = (this.form.title_text ? this.form.title_text + '\n' : '') + ocrText;
                }
                this.appendFormImage('title_images', ocrRes.data.url);
                this.ocrSession = { image: ocrRes.data.url || '', text: ocrText, beforeText };
                imageSaved = true;
            } catch (err) {
                const aborted = controller.signal.aborted;
                const abortReason = controller._wrongbookAbortReason || '';
                // 被新照片替换或退出拍照模式时，旧请求直接丢弃，不能再把旧照片传上来。
                if (aborted && (abortReason === 'replace' || abortReason === 'discard')) return;
                const data = (err.response && err.response.data) || {};
                const ocrDisabled = /关闭/.test(data.error || '');
                const invalidImage = err.response && err.response.status === 400 && data.error && !ocrDisabled;
                if (invalidImage) {
                    await showAlert(data.error);
                } else {
                    // OCR 关闭、识别失败或用户取消识别时，退回普通上传保留合规原图。
                    try {
                        const fd2 = new FormData();
                        fd2.append('file', file);
                        const res = await axios.post('/api/upload_image', fd2);
                        this.appendFormImage('title_images', res.data.url);
                        this.ocrSession = { image: res.data.url || '', text: '', beforeText };
                        imageSaved = true;
                    } catch (uploadError) {
                        if (!aborted) {
                            await showAlert((uploadError.response && uploadError.response.data && uploadError.response.data.error)
                                || '原图保存失败，请检查网络后重新选择图片。');
                        }
                    }
                }
                if (!aborted && !invalidImage) {
                    console.warn('OCR 识别失败', err);
                    await showAlert(imageSaved ? '文字识别失败，原图已保存，可手动补充题干。' : '文字识别失败且原图未能保存。');
                }
            } finally {
                if (this.ocrCancelController === controller) {
                    this.ocrCancelController = null;
                    this.form.ocrLoading = false;
                }
                this.syncTitleImage();
            }
        },
        async handleImportFile(e) {
            const file = e.target.files && e.target.files[0];
            e.target.value = '';
            if (!file || this.importLoading) return;
            this.importLoading = true;
            this.importMessage = '';
            try {
                const fd = new FormData();
                fd.append('file', file);
                const res = await axios.post('/api/import/document', fd);
                this.verificationFile = file;
                this.verificationImport = false;
                this.paperMeta = {name:file.name,kind:'模拟卷'};
                this.importPreview = (res.data.questions || []).map((q,index) => ({ ...q, index, checked: true }));
                const notices = Array.isArray(res.data.notices) && res.data.notices.length
                    ? ' · ' + res.data.notices.join('；') : '';
                this.importMessage = `${res.data.filename} · ${res.data.mode} · 共解析出 ${res.data.count} 道题${notices}`;
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '文件解析失败');
            } finally {
                this.importLoading = false;
            }
        },
        async aiCleanImportQuestions() {
            if (this.aiImportCleanLoading) return;
            const selected = this.importPreview.filter(q => q.checked);
            if (!selected.length) {
                await showAlert('请先勾选需要 AI 整理的题目');
                return;
            }
            const candidates = selected.filter(q => !q.aiCleaned);
            if (!candidates.length) {
                await showAlert('勾选的题目已经整理过，可直接手动修改；如需重新整理，可取消勾选再重新勾选。');
                return;
            }
            // 每次最多 10 题，避免一次等待过久；剩余的可以再点一次继续整理。
            const batch = candidates.slice(0, 10);
            this.aiImportCleanLoading = true;
            try {
                const res = await axios.post('/api/import/ai_clean', {
                    questions: batch.map(q => ({
                        index: q.index,
                        title_text: q.title_text || '',
                        options: Array.isArray(q.options) ? q.options : [],
                        correct_answer: q.correct_answer || '',
                        analysis: q.analysis || ''
                    }))
                });
                let changed = 0;
                for (const item of (res.data.items || [])) {
                    const target = this.importPreview.find(q => q.index === item.index);
                    if (!target) continue;
                    if (typeof item.title_text === 'string' && item.title_text.trim()) target.title_text = item.title_text.trim();
                    if (Array.isArray(item.options)) {
                        target.options = item.options.map(option => String(option).trim()).filter(Boolean);
                    }
                    if (typeof item.correct_answer === 'string') target.correct_answer = item.correct_answer.trim();
                    if (typeof item.analysis === 'string') target.analysis = item.analysis.trim();
                    target.aiCleaned = true;
                    changed += 1;
                }
                const baseMessage = (this.importMessage || '').replace(/ · AI 已整理 \d+ 题$/, '');
                if (changed) this.importMessage = baseMessage + ` · AI 已整理 ${changed} 题`;
                const remaining = selected.filter(q => !q.aiCleaned).length;
                if (!changed) {
                    await showAlert('AI 未返回可用结果，请稍后重试或使用当前解析结果。');
                } else if (remaining > 0) {
                    await showAlert(`AI 已整理 ${changed} 道题，还有 ${remaining} 道未整理，可再次点击「AI 整理选中题」继续。`);
                } else {
                    await showAlert(`AI 已整理 ${changed} 道题，请核对文字和公式后再确认导入。`);
                }
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error)
                    || 'AI 整理失败，请检查大模型配置或稍后重试。');
            } finally {
                this.aiImportCleanLoading = false;
            }
        },
        cancelImport() {
            this.importPreview = [];
            this.importMessage = '';
        },
        async saveImportedQuestions() {
            const selected = this.importPreview.filter(q => q.checked
                && ((q.title_text || '').trim() || this.questionImages(q, 'title_images').length));
            if (!selected.length) {
                await showAlert('请至少勾选一道题');
                return;
            }
            if (!this.form.subject_id) {
                await showAlert('请先在错题录入页选择学科');
                return;
            }
            if (this.verificationImport) {
                const verificationItems = selected.filter(q => (q.title_text || '').trim());
                if (!verificationItems.length) {
                    await showAlert('作为验证题源保存时需要题干文本，请勿只勾选纯图片题。');
                    return;
                }
                const data = new FormData();
                data.append('file',this.verificationFile);
                data.append('data',JSON.stringify({...this.paperMeta,subject_id:this.form.subject_id,items:verificationItems}));
                try {
                    await axios.post('/api/verification/papers',data);
                    this.cancelImport();
                    await showAlert('已保存验证题及可回查的原卷。');
                } catch(e) { await showAlert(e.response?.data?.error || '试卷保存失败'); }
                return;
            }
            const subject = this.subjects.find(s => s.id === this.form.subject_id);
            if (!await askConfirm(`确认将 ${selected.length} 道题导入「${subject ? subject.name : ''}」？`)) return;
            try {
                const res = await axios.post('/api/import/save', {
                    subject_id: this.form.subject_id,
                    questions: selected.map(q => {
                        const titleImages = this.questionImages(q, 'title_images');
                        return {
                            title_text: (q.title_text || '').trim(),
                            title_image: titleImages[0] || '',
                            title_images: titleImages,
                            options: Array.isArray(q.options) ? q.options : [],
                            correct_answer: (q.correct_answer || '').trim(),
                            analysis: (q.analysis || '').trim(),
                            answer_images: this.questionImages(q, 'answer_images'),
                            analysis_images: this.questionImages(q, 'analysis_images')
                        };
                    })
                });
                await showAlert(`成功导入 ${res.data.saved} 道题`);
                this.cancelImport();
                this.currentNav = 'library';
                await this.loadQuestions();
                await this.loadLibraryPage();
                await this.loadWeak();
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '导入失败');
            }
        },
        async openAiMaterial(kp, mode) {
            this.aiEditing = false;
            if (!(await this.ensureApiKey())) return;
            this.aiModal = {
                show: true,
                kp,
                mode,
                content: '',
                title: `${kp.name} · ${mode === 'concept' ? '概念回顾' : '变式练习'}`
            };
            await this.generateAiMaterial();
        },
        async switchTypicalMode(mode) {
            if (this.typicalAiLoading || this.typicalModal.mode === mode) return;
            if (this.typicalModal.questions.length && !await askConfirm('切换练习类型会清除本次生成的题目，已存入错题库的题目不受影响。继续吗？')) return;
            this.typicalModal.mode = mode;
            this.typicalModal.questions = [];
            this.typicalModal.openAnswer = null;
            this.typicalModal.view = 'own';
        },
        async openTypicalExamples(kp, mode = 'typical') {
            this.typicalModal = { show: true, kp, mode, ownExamples: [], questions: [], aiContent: '', view: 'own', openAnswer: '' };
            this.typicalLoading = true;
            try {
                const res = await axios.get('/api/kp/typical', { params: { kp_id: kp.id } });
                this.typicalModal.ownExamples = res.data || [];
            } finally {
                this.typicalLoading = false;
            }
        },
        traceEvidenceLabel(point) {
            if (!point.evidence_verified) return '原文证据不足';
            if (point.evidence_source === 'user_answer') return '我的作答原文';
            if (point.evidence_source === 'title_text') return '题干原文';
            return '输入中核对到的原文';
        },
        async openTrace(question) {
            if (!question || !question.id) return;
            if (!(await this.ensureApiKey())) return;
            this.traceModal = { show: true, loading: true, saving: false, data: null };
            try {
                const res = await axios.post(`/api/questions/${question.id}/trace`);
                const data = res.data;
                (data.direct_points || []).forEach(p => { p._selected = true; });
                (data.prerequisite_points || []).forEach(p => { p._selected = true; });
                this.traceModal.data = data;
            } catch (err) {
                this.traceModal.show = false;
                await showAlert((err.response && err.response.data && err.response.data.error) || '知识溯源失败');
            } finally {
                this.traceModal.loading = false;
            }
        },
        async confirmTrace() {
            const data = this.traceModal.data;
            if (!data) return;
            const points = []
                .concat((data.direct_points || []).map(p => ({ ...p, group: 'direct_points' })))
                .concat((data.prerequisite_points || []).map(p => ({ ...p, group: 'prerequisite_points' })))
                .filter(p => p._selected);
            if (!points.length) {
                await showAlert('请至少勾选一个知识点');
                return;
            }
            if (!await askConfirm(`确认将勾选的 ${points.length} 个知识点加入当前学科、关联这道错题并生成导图？名称和判断原因可以先修改。`)) return;
            this.traceModal.saving = true;
            try {
                const qid = data.question_id || (this.detailQuestion && this.detailQuestion.id) || (this.reviewSelectedQuestion && this.reviewSelectedQuestion.id);
                const res = await axios.post(`/api/questions/${qid}/trace/confirm`, {
                    points,
                    symptom: data.symptom,
                    root_cause: data.root_cause,
                    path: data.path
                });
                this.traceModal.show = false;
                await this.loadKnowledgePoints();
                await this.loadLibraryPage();
                await this.loadWeak();
                this.mindMapModal = {
                    show: true,
                    map: res.data.mindmap,
                    question: { id: qid },
                    newLabel: '',
                    newType: 'direct'
                };
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '确认失败');
            } finally {
                this.traceModal.saving = false;
            }
        },
        async refreshTracePoint(point) {
            const name = point.name;
            point.sources = [];
            point.knowledge_note = '';
            point.exists = false;
            try {
                const res = await axios.get(`/api/questions/${this.traceModal.data.question_id}/trace/sources`, { params: { name } });
                if (point.name !== name) return;
                point.sources = res.data.sources;
                point.knowledge_note = res.data.knowledge_note;
                point.exists = res.data.exists;
            } catch (err) {
                await showAlert('本地学习资料匹配失败，请稍后重试。');
            }
        },
        async openMindMap(question) {
            if (!question || !question.id) return;
            if (this.mindMapDirty && !await this.closeMindMap()) return;
            const res = await axios.get(`/api/questions/${question.id}/mindmap`);
            if (!res.data.mindmap) {
                if (await askConfirm('这道题还没有知识溯源导图，是否现在生成？')) {
                    this.openTrace(question);
                }
                return;
            }
            this.mindMapModal = { show: true, map: res.data.mindmap, question, newLabel: '', newType: 'direct' };
            this.mindMapDirty = false;
            await this.restoreMindMapDraft();
        },
        removeMindMapNode(nodeId) {
            if (nodeId === 'question') return;
            const map = this.mindMapModal.map;
            map.nodes = map.nodes.filter(n => n.id !== nodeId);
            map.edges = map.edges.filter(e => e.from !== nodeId && e.to !== nodeId);
            this.markMindMapDirty();
        },
        addMindMapNode() {
            const label = (this.mindMapModal.newLabel || '').trim();
            if (!label) return;
            const map = this.mindMapModal.map;
            const id = 'custom-' + Date.now();
            map.nodes.push({
                id,
                type: this.mindMapModal.newType,
                label,
                detail: ''
            });
            const source = this.mindMapModal.newType === 'root'
                ? (map.nodes.find(n => n.type === 'direct') || map.nodes.find(n => n.type === 'symptom') || map.nodes[0])
                : (map.nodes.find(n => n.type === 'symptom') || map.nodes[0]);
            if (source && source.id !== id) {
                map.edges.push({ from: source.id, to: id });
            }
            this.mindMapModal.newLabel = '';
            this.markMindMapDirty();
        },
        async saveMindMap() {
            if (this.mindMapSaving) return;
            const qid = this.mindMapModal.question.id;
            if (!await askConfirm('确认保存这张知识溯源导图？')) return;
            this.mindMapSaving = true;
            try {
                await axios.post(`/api/questions/${qid}/mindmap`, { mindmap: this.mindMapModal.map });
                this.mindMapDirty = false;
                this.clearMindMapDraft();
                this.mindMapModal.show = false;
                await showAlert('导图已保存');
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '保存失败，修改仍保留在当前页面。');
            } finally {
                this.mindMapSaving = false;
            }
        },
        async generateTypicalAi(append = false) {
            if (!(await this.ensureApiKey())) return;
            this.typicalModal.view = 'ai';
            this.typicalModal.openAnswer = '';
            this.typicalAiLoading = true;
            try {
                const res = await axios.post('/api/ai/generate', {
                    kp_id: this.typicalModal.kp.id,
                    mode: this.typicalModal.mode
                });
                const stamp = Date.now();
                const questions = (res.data.questions || []).map((q, i) => ({
                    ...q, _selected: false, _key: `${stamp}-${i}`
                }));
                this.typicalModal.questions = append
                    ? this.typicalModal.questions.concat(questions)
                    : questions;
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '生成失败');
            } finally {
                this.typicalAiLoading = false;
            }
        },
        continueTypicalAi() {
            this.generateTypicalAi(true);
        },
        toggleTypicalAnswer(key) {
            this.typicalModal.openAnswer = this.typicalModal.openAnswer === key ? '' : key;
        },
        humanizeMath(text) {
            if (!text) return '';
            let out = String(text);
            const greek = {
                alpha: 'α', beta: 'β', gamma: 'γ', delta: 'δ', Delta: 'Δ',
                epsilon: 'ε', varepsilon: 'ε', zeta: 'ζ', eta: 'η', theta: 'θ',
                Theta: 'Θ', iota: 'ι', kappa: 'κ', lambda: 'λ', Lambda: 'Λ',
                mu: 'μ', nu: 'ν', xi: 'ξ', pi: 'π', Pi: 'Π', rho: 'ρ',
                sigma: 'σ', Sigma: 'Σ', tau: 'τ', phi: 'φ', varphi: 'φ',
                chi: 'χ', psi: 'ψ', omega: 'ω', Omega: 'Ω'
            };
            const sup = { '0':'⁰','1':'¹','2':'²','3':'³','4':'⁴','5':'⁵','6':'⁶','7':'⁷','8':'⁸','9':'⁹','+':'⁺','-':'⁻','n':'ⁿ','i':'ⁱ','(':'⁽',')':'⁾' };
            const sub = { '0':'₀','1':'₁','2':'₂','3':'₃','4':'₄','5':'₅','6':'₆','7':'₇','8':'₈','9':'₉','+':'₊','-':'₋','i':'ᵢ','j':'ⱼ','n':'ₙ' };
            // 矩阵/行列式
            out = out.replace(/\\begin\{(p|b|v|)matrix\}([\s\S]*?)\\end\{\1matrix\}/g, (m, kind, body) => {
                const rows = body.split(/\\\\/).map(r => r.trim().split('&').map(c => c.trim()).join('  ')).filter(Boolean);
                const open = kind === 'b' ? '[' : kind === 'v' ? '|' : '(';
                const close = kind === 'b' ? ']' : kind === 'v' ? '|' : ')';
                return rows.join('\n').replace(/^/gm, '  ');
            });
            out = out.replace(/\\frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}/g, '($1) ÷ ($2)');
            out = out.replace(/\\(dfrac|tfrac)\s*\{([^{}]+)\}\s*\{([^{}]+)\}/g, '($2) ÷ ($3)');
            out = out.replace(/\\sqrt\s*\[([^\]]+)\]\s*\{([^{}]+)\}/g, '($1)次根号($2)');
            out = out.replace(/\\sqrt\s*\{([^{}]+)\}/g, '√($1)');
            out = out.replace(/\\(vec|overrightarrow)\s*\{([^{}]+)\}/g, '$2⃗');
            out = out.replace(/\\hat\s*\{([^{}]+)\}/g, '$1̂');
            out = out.replace(/\\bar\s*\{([^{}]+)\}/g, '$1̄');
            out = out.replace(/\\dot\s*\{([^{}]+)\}/g, '$1̇');
            Object.keys(greek).forEach(k => {
                out = out.replace(new RegExp('\\\\' + k + '\\b', 'g'), greek[k]);
            });
            out = out.replace(/\\sum/g, 'Σ').replace(/\\int/g, '∫').replace(/\\infty/g, '∞');
            out = out.replace(/\\(to|rightarrow)/g, '→').replace(/\\Rightarrow/g, '⇒');
            out = out.replace(/\\times/g, '×').replace(/\\cdot/g, '·').replace(/\\div/g, '÷');
            out = out.replace(/\\leq?/g, '≤').replace(/\\geq?/g, '≥').replace(/\\neq/g, '≠');
            out = out.replace(/\\approx/g, '≈').replace(/\\pm/g, '±');
            out = out.replace(/\\partial/g, '∂').replace(/\\nabla/g, '∇');
            out = out.replace(/\\(sin|cos|tan|cot|sec|csc|log|ln|lim|max|min)\b/g, '$1');
            out = out.replace(/\\(left|right|,|;|!|quad|qquad)/g, ' ');
            // 上下标
            out = out.replace(/\^\s*\{([^{}]+)\}|\^\s*([0-9n+\-()])/g, (m, a, b) => {
                const src = a || b || '';
                return src.split('').map(ch => sup[ch] || ch).join('');
            });
            out = out.replace(/_\s*\{([^{}]+)\}|_\s*([0-9ijn+\-])/g, (m, a, b) => {
                const src = a || b || '';
                return src.split('').map(ch => sub[ch] || ch).join('');
            });
            out = out.replace(/\\([a-zA-Z]+)/g, '$1');
            out = out.replace(/[{}$]/g, '');
            out = out.replace(/\*\*/g, '').replace(/`/g, '');
            out = out.replace(/\*/g, '×').replace(/<=/g, '≤').replace(/>=/g, '≥');
            out = out.replace(/[ \t]+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim();
            return out;
        },
        latexHtml(text) {
            const raw = String(text || '');
            const escapeHtml = s => s
                .replace(/&/g, '&amp;')
                .replace(/</g, '&lt;')
                .replace(/>/g, '&gt;');
            if (!window.katex) {
                return escapeHtml(this.humanizeMath(raw)).replace(/\n/g, '<br>');
            }
            const pattern = /(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$[^$\n]+?\$)/g;
            let out = '';
            let last = 0;
            let match;
            while ((match = pattern.exec(raw)) !== null) {
                out += escapeHtml(raw.slice(last, match.index)).replace(/\n/g, '<br>');
                let token = match[0];
                let displayMode = false;
                let expr = token;
                if (token.startsWith('$$')) {
                    expr = token.slice(2, -2);
                    displayMode = true;
                } else if (token.startsWith('\\[')) {
                    expr = token.slice(2, -2);
                    displayMode = true;
                } else if (token.startsWith('\\(')) {
                    expr = token.slice(2, -2);
                } else {
                    expr = token.slice(1, -1);
                }
                try {
                    out += window.katex.renderToString(expr, {
                        displayMode,
                        throwOnError: false,
                        strict: false
                    });
                } catch (e) {
                    out += escapeHtml(this.humanizeMath(token));
                }
                last = pattern.lastIndex;
            }
            out += escapeHtml(raw.slice(last)).replace(/\n/g, '<br>');
            return out;
        },
        // 保存到错题库（而不是知识库材料），这样在「错题库」里能直接看到
        async saveTypicalAi() {
            const selected = this.typicalModal.questions.filter(q => q._selected);
            if (!selected.length) {
                await showAlert('请先勾选要保存的题目');
                return;
            }
            if (!await askConfirm(`确认把选中的 ${selected.length} 道题保存到错题库？`)) return;
            await this.postTypicalQuestions(selected);
            selected.forEach(q => { q._selected = false; });
            await this.afterTypicalSaved(selected.length);
        },
        async saveTypicalOne(q) {
            if (!await askConfirm('确认把这道题保存到错题库？')) return;
            await this.postTypicalQuestions([q]);
            q._selected = false;
            await this.afterTypicalSaved(1);
        },
        async postTypicalQuestions(list) {
            try {
                const res = await axios.post('/api/ai/save_questions', {
                    kp_id: this.typicalModal.kp.id,
                    questions: list.map(q => ({
                        question: q.question,
                        answer: q.answer,
                        analysis: q.analysis
                    }))
                });
                return res.data.saved || 0;
            } catch (err) {
                await showAlert((err.response && err.response.data && err.response.data.error) || '保存失败，请重试');
                throw err;
            }
        },
        async afterTypicalSaved(count) {
            // 错题库、首页统计和薄弱分析都受影响，一起刷新
            await this.loadQuestions();
            await this.loadLibraryPage();
            await this.loadWeak();
            await showAlert(`已保存 ${count} 道题到错题库`);
        },
        // 知识库材料的类型显示名。历史数据里可能还有 custom / typical / variant，
        // 一并给出可读名称，避免界面上直接暴露英文枚举值。
        materialTypeLabel(type) {
            const map = {
                note: '笔记',
                custom: '笔记',
                summary: '知识点精要',
                concept: '概念回顾',
                typical: '典型例题',
                variant: '变式练习'
            };
            return map[type] || type || '内容';
        },
        async ensureApiKey() {
            if (this.settings && this.settings.llm_api_key) return true;
            const go = await askConfirm(
                '尚未配置大模型 API Key。请先到右上角「大模型配置」填写 API Key 后才能使用。是否现在打开配置？',
                { title: '需要配置 API Key', confirmText: '去配置' }
            );
            if (go) this.openLlmConfig();
            return false;
        },
        async streamAi(payload, onDelta, signal) {
            const headers = { 'Content-Type': 'application/json' };
            if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
            const response = await fetch('/api/ai/stream', {
                method: 'POST',
                headers,
                body: JSON.stringify(payload),
                signal
            });
            if (!response.ok) {
                let message = '生成失败';
                try {
                    const data = await response.json();
                    message = data.error || message;
                } catch (e) {
                    // 保留默认错误信息
                }
                throw new Error(message);
            }
            const reader = response.body.getReader();
            const decoder = new TextDecoder('utf-8');
            let buffer = '';
            while (true) {
                const { value, done } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });
                let boundary;
                while ((boundary = buffer.indexOf('\n\n')) >= 0) {
                    const block = buffer.slice(0, boundary);
                    buffer = buffer.slice(boundary + 2);
                    const line = block.split('\n').find(item => item.startsWith('data:'));
                    if (!line) continue;
                    const data = line.slice(5).trim();
                    if (data === '[DONE]') return;
                    const parsed = JSON.parse(data);
                    if (parsed.error) throw new Error(parsed.error);
                    if (parsed.delta) onDelta(parsed.delta);
                }
            }
        },
        async generateAiMaterial() {
            if (!this.aiModal.kp) return;
            this.aiEditing = false;
            if (this.aiCancelController) this.aiCancelController.abort();
            const controller = new AbortController();
            this.aiCancelController = controller;
            this.aiLoading = true;
            this.aiModal.content = '';
            try {
                if (this.aiModal.mode === 'concept') {
                    await this.streamAi({
                        kp_id: this.aiModal.kp.id,
                        mode: 'concept'
                    }, delta => {
                        this.aiModal.content += delta;
                    }, controller.signal);
                    this.aiModal.content = this.humanizeMath(this.aiModal.content);
                    return;
                }
                const res = await axios.post('/api/ai/generate', {
                    kp_id: this.aiModal.kp.id,
                    mode: this.aiModal.mode,
                    count: 2
                });
                this.aiModal.content = this.humanizeMath(res.data.content || '');
            } catch (err) {
                if (!controller.signal.aborted) {
                    this.aiModal.content = '';
                    await showAlert((err.response && err.response.data && err.response.data.error) || err.message || '生成失败');
                }
            } finally {
                if (this.aiCancelController === controller) {
                    this.aiCancelController = null;
                    this.aiLoading = false;
                }
            }
        },
        startAiEditing() {
            if (this.aiLoading) return;
            this.aiEditing = true;
            this.$nextTick(() => {
                if (this.$refs.aiMaterialEditor) this.$refs.aiMaterialEditor.focus();
            });
        },
        async regenerateAiMaterial() {
            if (this.aiLoading) return;
            if (this.aiModal.content.trim() && !await askConfirm('重新生成会替换当前编辑内容，确定继续？')) return;
            await this.generateAiMaterial();
        },
        async saveAiMaterial() {
            if (!this.aiModal.content.trim()) {
                await showAlert('内容为空，无法保存');
                return;
            }
            if (!await askConfirm('确认把这份内容保存到知识库？')) return;
            try {
                await axios.post('/api/ai/save', {
                    kp_id: this.aiModal.kp.id,
                    mode: this.aiModal.mode,
                    content: this.aiModal.content
                });
                await showAlert('已保存');
                this.aiModal.show = false;
            } catch (err) {
                await showAlert('保存失败');
            }
        },
        async saveQuestion() {
            if (!(this.form.title_text || '').trim() && !this.questionImages(this.form, 'title_images').length) {
                await showAlert('请输入题干文本或上传图片');
                return;
            }
            // 确认框关闭到请求返回之间存在窗口期，连点会重复建题
            if (this.questionSaving) return;
            this.questionSaving = true;
            let savedSuccessfully = false;
            try {
                let duplicateConfirmed = false;
                if (!this.form.id && this.form.title_text.trim()) {
                    const check = await axios.post('/api/questions/check_duplicate', {
                        title_text: this.form.title_text, subject_id: this.form.subject_id
                    });
                    this.duplicateQuestions = check.data.matches || [];
                    if (this.duplicateQuestions.length) {
                        duplicateConfirmed = await askConfirm(
                            `找到 ${this.duplicateQuestions.length} 道相同或相似错题。取消可在表单下方查看已有题目，是否仍然保存？`
                        );
                        if (!duplicateConfirmed) return;
                    }
                }
                if (!duplicateConfirmed && !await askConfirm('确认保存这道错题？')) return;
                this.form.title_images = this.questionImages(this.form, 'title_images');
                this.form.answer_images = this.questionImages(this.form, 'answer_images');
                this.form.analysis_images = this.questionImages(this.form, 'analysis_images');
                this.form.title_image = this.form.title_images[0] || '';
                if (this.form.id) {
                    await axios.put(`/api/questions/${this.form.id}`, this.form);
                } else {
                    await axios.post('/api/questions', this.form);
                }
                savedSuccessfully = true;
                await this.resetForm(false);
                // 先完成跳转再提示成功，避免关闭提示后异步刷新把用户刚选的页面切走。
                this.currentNav = 'library';
                await showAlert('保存成功');
                await this.loadQuestions();
                await this.loadLibraryPage();
                await this.loadWeak();
            } catch (err) {
                const data = (err.response && err.response.data) || {};
                await showAlert(savedSuccessfully ? '错题已保存，部分列表刷新失败，请刷新查看，不要重复录入。' : (data.error || '保存失败，请重试'));
            } finally {
                this.questionSaving = false;
            }
        },
        async resetForm(confirmReset = true) {
            if (confirmReset && entryDraftHasContent(this.form) && !await askConfirm('确认清空当前录入内容和本地草稿？')) return;
            if (this.ocrCancelController) this.stopOcrRequest('discard');
            this.ocrSession = { image: '', text: '', beforeText: null };
            this.form = this.emptyForm();
            this.duplicateQuestions = [];
            if (this.subjects.length) this.form.subject_id = this.subjects[0].id;
            this.flushEntryDraft();
        },
        async viewDuplicateQuestion(question) {
            const res = await axios.get(`/api/questions/${question.id}`);
            this.openQuestion(res.data);
        },
        // 录入方式选择：进入某种方式前先清掉上一轮的临时状态，
        // 避免残留的图片、OCR 文案或导入预览串到新的录入里。
        chooseInputMode(mode) {
            if (this.inputMode === 'camera' && mode !== 'camera') {
                if (this.ocrCancelController) this.stopOcrRequest('discard');
                this.discardOcrSession();
            }
            this.importMessage = '';
            this.importPreview = [];
            this.inputMode = mode;
        },
        exitInputMode() {
            if (this.inputMode === 'camera') {
                if (this.ocrCancelController) this.stopOcrRequest('discard');
                // 用户按错照片后返回重选时，自动删除该照片及 OCR 写入的题干，无需手动重置。
                this.discardOcrSession();
            }
            this.inputMode = '';
            this.importMessage = '';
            this.importPreview = [];
        },
        async recommendKp() {
            if (!this.form.title_text) {
                await showAlert('请先输入题干文本');
                return;
            }
            this.recommending = true;
            try {
                // 如果没有题目id，先临时保存再推荐
                let qid = this.form.id;
                if (!qid) {
                    const res = await axios.post('/api/questions', this.form);
                    qid = res.data.id;
                    this.form.id = qid;
                }
                const rec = await axios.post(`/api/questions/${qid}/recommend_kp`);
                for (const item of (rec.data.auto_bound || [])) {
                    if (!this.form.knowledge_points.find(k => k.id === item.id)) {
                        this.form.knowledge_points.push({ ...item, is_auto: 1 });
                    }
                }
                this.pendingKps = (rec.data.pending || []).map(item => ({ ...item, _selected: true }));
                if (this.pendingKps.length) {
                    this.showPendingKpModal = true;
                } else if ((rec.data.auto_bound || []).length) {
                    await showAlert('已自动绑定高置信度知识点');
                } else {
                    await showAlert('没有达到推荐阈值的新知识点');
                }
            } catch (e) {
                await showAlert('推荐失败：' + (e.response?.data?.error || e.message));
            } finally {
                this.recommending = false;
            }
        },
        async removeKp(idx) {
            const kp = this.form.knowledge_points[idx];
            this.form.knowledge_points.splice(idx, 1);
            if (kp && kp.is_auto && this.form.id) {
                try {
                    await axios.post(`/api/questions/${this.form.id}/kp_feedback`, {
                        kp_id: kp.id,
                        action: 'remove'
                    });
                    await axios.put(`/api/questions/${this.form.id}`, {
                        knowledge_points: this.form.knowledge_points
                    });
                } catch (e) {
                    // 反馈失败不影响移除
                }
            }
        },
        async confirmPendingKp() {
            const selected = this.pendingKps.filter(k => k._selected);
            if (!selected.length) {
                this.showPendingKpModal = false;
                return;
            }
            if (!await askConfirm(`确认绑定选中的 ${selected.length} 个待确认知识点？`)) return;
            const res = await axios.post(`/api/questions/${this.form.id}/confirm_kp`, {
                kp_ids: selected.map(k => k.id)
            });
            for (const kp of (res.data.added || [])) {
                if (!this.form.knowledge_points.find(k => k.id === kp.id)) {
                    this.form.knowledge_points.push({ ...kp, confidence: 1, is_auto: 0 });
                }
            }
            this.showPendingKpModal = false;
        },
        isKpSelected(kid) {
            return this.form.knowledge_points.some(k => k.id === kid);
        },
        toggleKp(k) {
            const idx = this.form.knowledge_points.findIndex(x => x.id === k.id);
            if (idx >= 0) {
                this.form.knowledge_points.splice(idx, 1);
            } else {
                this.form.knowledge_points.push({ id: k.id, name: k.name, confidence: 1, is_auto: 0 });
            }
        },
        confirmKps() {
            this.showKpSelector = false;
        },
        practiceOriginal(q) {
            this.detailQuestion = null;
            this.currentNav = 'review';
            this.reviewSelectedKp = null;
            this.openReviewQuestion(q);
        },
        async openVerification(q) {
            try {
                const original = q.title_text ? q : (await axios.get('/api/questions/'+q.id)).data;
                const {data} = await axios.get('/api/questions/'+q.id+'/verification');
                if (!data.causes.length) { await showAlert('请先在知识溯源中确认具体原因，或在错题中记录错因。'); return; }
                this.mindMapModal.show = false;
                this.detailQuestion = null;
                const savedProfile = data.profile || {};
                this.verifySetup = {
                    original,
                    profile: {
                        province: typeof savedProfile.province === 'string' ? savedProfile.province : '',
                        city: typeof savedProfile.city === 'string' ? savedProfile.city : ''
                    },
                    causes: data.causes,
                    cause: data.causes[0],
                    empty: false,
                    expanded: false
                };
            } catch(e) { await showAlert('读取验证条件失败'); }
        },
        async findVerification(mode) {
            const setup = this.verifySetup;
            if (!setup || this.verificationBusy) return;
            this.verificationBusy = true;
            try {
                const {data} = await axios.post('/api/questions/'+setup.original.id+'/verification',{mode,profile:setup.profile,cause:setup.cause});
                if (this.verifySetup !== setup) return;
                if (!data.exercise) {
                    setup.empty = true;
                    setup.message = data.message || (mode==='ai'
                        ? 'AI 生成的题目与已有题目重复，请重试。'
                        : '暂时没有找到合适的验证题，请重试、换一个错因，或让 AI 重新生成。');
                    return;
                }
                this.verifySetup = null;
                this.currentNav = 'review';
                this.openReviewQuestion({...data.exercise,original:setup.original});
            } catch(e) { await showAlert(e.response?.data?.error || '选题失败，请检查模型设置或重试'); }
            finally { this.verificationBusy = false; }
        },
        returnVerification(q) {
            this.backToReviewHome();
            this.openQuestion(q);
        },
        openQuestion(q) {
            this.verificationHistory = [];
            axios.get('/api/questions/'+q.id+'/verification').then(({data})=>{
                if (this.detailQuestion?.id === q.id) this.verificationHistory = data.history;
            }).catch(()=>{});
            this.detailQuestion = {
                ...q,
                title_images: this.questionImages(q, 'title_images'),
                answer_images: this.questionImages(q, 'answer_images'),
                analysis_images: this.questionImages(q, 'analysis_images'),
                options: Array.isArray(q.options) ? q.options : []
            };
            this.$nextTick(() => this.renderMath());
        },
        editQuestion(q) {
            if (!this.showEditModal) {
                this.flushEntryDraft();
                this.entryFormBeforeEdit = JSON.parse(JSON.stringify(this.form));
            }
            this.showEditModal = true;
            this.form = JSON.parse(JSON.stringify(q));
            this.form.title_images = this.questionImages(q, 'title_images');
            this.form.answer_images = this.questionImages(q, 'answer_images');
            this.form.analysis_images = this.questionImages(q, 'analysis_images');
            this.form.title_image = this.form.title_images[0] || '';
            this.form.options = Array.isArray(this.form.options) ? this.form.options : [];
            // 记录读取时的版本，提交时用于发现其他标签页的修改
            this.form.expected_updated_at = q.updated_at || '';
        },
        closeEditModal(force = false) {
            if (this.editSaving && force !== true) return;
            this.showEditModal = false;
            this.form = this.entryFormBeforeEdit || this.emptyForm();
            this.entryFormBeforeEdit = null;
        },
        async saveEditQuestion() {
            if (this.editSaving) return;
            if (!(this.form.title_text || '').trim() && !this.questionImages(this.form, 'title_images').length) {
                await showAlert('题干文本和图片不能都为空');
                return;
            }
            if (!await askConfirm('确认保存这次修改？')) return;
            if (this.editSaving || !this.showEditModal) return;
            this.editSaving = true;
            let savedSuccessfully = false;
            try {
                this.form.title_images = this.questionImages(this.form, 'title_images');
                this.form.answer_images = this.questionImages(this.form, 'answer_images');
                this.form.analysis_images = this.questionImages(this.form, 'analysis_images');
                this.form.title_image = this.form.title_images[0] || '';
                await axios.put(`/api/questions/${this.form.id}`, this.form);
                savedSuccessfully = true;
                this.closeEditModal(true);
                await this.loadQuestions();
                await this.loadLibraryPage();
                await this.loadWeak();
                await showAlert('修改已保存');
            } catch (err) {
                const data = (err.response && err.response.data) || {};
                await showAlert(savedSuccessfully ? '修改已保存，部分列表刷新失败，请刷新查看。' : (data.error || '修改失败，请重试'));
            } finally {
                this.editSaving = false;
            }
        },
        async deleteQuestion(q) {
            if (!await askConfirm('确定把这道错题移入回收站？')) return;
            await axios.delete(`/api/questions/${q.id}`);
            await this.loadQuestions();
            await this.loadLibraryPage();
            await this.loadWeak();
        },
        onFilterSubjectChange() {
            this.closeLibraryKpPicker();
            this.filter.kp_id = null;
            this.onLibraryFilterChange();
        },
        toggleQuestionSelect(qid) {
            const idx = this.selectedQuestionIds.indexOf(qid);
            if (idx >= 0) this.selectedQuestionIds.splice(idx, 1);
            else this.selectedQuestionIds.push(qid);
        },
        toggleSelectAllQuestions() {
            const ids = this.libraryItems.map(q => q.id);
            this.selectedQuestionIds = this.selectedQuestionIds.length === ids.length ? [] : ids;
        },
        async batchDeleteQuestions() {
            if (!this.selectedQuestionIds.length) {
                this.batchAction = '';
                return;
            }
            if (!await askConfirm(`确认把选中的 ${this.selectedQuestionIds.length} 道错题移入回收站？`)) return;
            await axios.post('/api/questions/batch', { action: 'delete', ids: this.selectedQuestionIds });
            await this.loadQuestions();
            await this.loadLibraryPage();
            await this.loadWeak();
            this.batchAction = '';
            await showAlert('已移入回收站');
        },
        async handleBatchAction() {
            if (!this.selectedQuestionIds.length) {
                await showAlert('请先多选错题', { title: '还没选择错题' });
                this.batchAction = '';
                return;
            }
            if (this.batchAction === 'bind_kp') {
                this.openBatchKp();
            } else if (this.batchAction === 'delete') {
                this.batchDeleteQuestions();
            }
        },
        async batchUpdateStatus() {
            if (!this.selectedQuestionIds.length) return;
            if (!await askConfirm(`确认修改 ${this.selectedQuestionIds.length} 道错题的状态？`)) return;
            await axios.post('/api/questions/batch', {
                action: 'status',
                ids: this.selectedQuestionIds,
                status: this.batchStatus
            });
            await this.loadQuestions();
            await this.loadLibraryPage();
            await this.loadWeak();
            this.batchAction = '';
            await showAlert('状态已更新');
        },
        openBatchKp() {
            if (!this.selectedQuestionIds.length) return;
            this.batchKpModal = { show: true, selected: [] };
        },
        isBatchKpSelected(kid) {
            return this.batchKpModal.selected.includes(kid);
        },
        toggleBatchKp(kid) {
            const idx = this.batchKpModal.selected.indexOf(kid);
            if (idx >= 0) this.batchKpModal.selected.splice(idx, 1);
            else this.batchKpModal.selected.push(kid);
        },
        async confirmBatchKp() {
            if (!this.batchKpModal.selected.length) {
                await showAlert('请选择知识点');
                return;
            }
            if (!await askConfirm(`确认给 ${this.selectedQuestionIds.length} 道错题关联所选知识点？`)) return;
            await axios.post('/api/questions/batch', {
                action: 'bind_kp',
                ids: this.selectedQuestionIds,
                kp_ids: this.batchKpModal.selected
            });
            this.batchKpModal.show = false;
            this.batchAction = '';
            await this.loadQuestions();
            await this.loadLibraryPage();
            await this.loadWeak();
            await showAlert('知识点已关联');
        },
        async openTrash() {
            this.trashMode = true;
            this.trashQuestions = (await axios.get('/api/questions/trash')).data || [];
        },
        async closeTrash() {
            this.trashMode = false;
            await this.loadLibraryPage();
        },
        async restoreQuestion(q) {
            if (!await askConfirm('确定恢复这道错题？')) return;
            await axios.post(`/api/questions/${q.id}/restore`);
            await this.openTrash();
            await this.loadWeak();
        },
        async purgeQuestion(q) {
            if (!await askConfirm('彻底删除后无法恢复，确定继续？',
            { title: '彻底删除错题', confirmText: '彻底删除', danger: true })) return;
            await axios.delete(`/api/questions/${q.id}/purge`);
            await this.openTrash();
        },
        // ---- 学科设置：新增 / 删除 / 知识点管理 ----
        openAddSubjectModal() {
            this.newSubjectName = '';
            this.addSubjectError = '';
            this.showAddSubjectModal = true;
        },
        async confirmAddSubject() {
            const name = (this.newSubjectName || '').trim();
            if (!name) {
                this.addSubjectError = '请输入学科名称';
                return;
            }
            // 前端先按后端同样规则挡一次重复名，避免请求后才知道失败
            if (this.subjects.some(s => s.name === name)) {
                this.addSubjectError = '该学科已存在';
                return;
            }
            if (this._addingSubject) return;   // 连点确认时不重复创建
            this._addingSubject = true;
            try {
                const { data: subject } = await axios.post('/api/subjects', { name });
                if (this.currentNav === 'input') this.form.subject_id = subject.id;
                if (this.currentNav === 'settings') this.selectSubjectDir(subject);
            } catch (e) {
                this.addSubjectError = (e.response && e.response.data && e.response.data.error) || '添加失败，请重试';
                this._addingSubject = false;
                return;
            }
            this._addingSubject = false;
            this.showAddSubjectModal = false;
            this.newSubjectName = '';
            this.addSubjectError = '';
            await this.loadSubjects();
        },
        async openDeleteSubjectModal() {
            this.pendingDeleteSubject = null;
            this.pendingDeleteQuestionCount = 0;
            this.showDeleteSubjectModal = true;
        },
        async pickDeleteSubject(s) {
            this.pendingDeleteSubject = s;
            this.pendingDeleteQuestionCount = await this.subjectQuestionCount(s.id);
        },
        async confirmDeleteSubject() {
            const s = this.pendingDeleteSubject;
            if (!s) return;
            this.deletingSubject = true;
            try {
                await axios.delete(`/api/subjects/${s.id}`);
            } catch (e) {
                await showAlert('删除失败：' + ((e.response && e.response.data && e.response.data.error) || e.message));
                this.deletingSubject = false;
                return;
            }
            this.deletingSubject = false;
            this.showDeleteSubjectModal = false;
            this.pendingDeleteSubject = null;
            // 删掉的正是当前选中的学科时复位目录视图，避免残留悬空选中态
            if (this.kpForm.subject_id === s.id) {
                this.kpForm.subject_id = null;
                this.kpForm.parent_id = null;
                this.settingsKpHint = '';
            }
            // 各视图的学科筛选如果正指着被删的学科，复位成「全部」
            for (const obj of [this.filter, this.analysisFilter, this.graphFilter,
                               this.reviewFilter]) {
                if (obj && obj.subject_id === s.id) obj.subject_id = null;
            }
            await this.loadSubjects();
            await this.loadKnowledgePoints();
            await this.loadWeak();
        },
        async deleteCurrentSubject() {
            const subject = this.subjects.find(s => s.id === this.kpForm.subject_id);
            if (!subject) return;
            this.showDeleteSubjectModal = true;
            await this.pickDeleteSubject(subject);
        },
        async openDirectoryPopup(kind, event, node = null) {
            const popup = kind === 'subject' ? this.$refs.subjectPopup : this.$refs.nodePopup;
            const trigger = event.currentTarget;
            if (popup.matches(':popover-open') && this._popupTrigger === trigger) { popup.hidePopover(); return; }
            this._popupTrigger = trigger;
            this.dirMenuNode = node;
            this.subjectQuery = '';
            popup.showPopover({source:trigger});
            await this.$nextTick();
            const rect = trigger.getBoundingClientRect();
            const left = kind === 'subject' ? rect.left : rect.right - popup.offsetWidth;
            popup.style.left = Math.max(8, Math.min(left, innerWidth - popup.offsetWidth - 8)) + 'px';
            popup.style.top = Math.max(8, rect.bottom + popup.offsetHeight + 8 <= innerHeight
                ? rect.bottom + 4 : rect.top - popup.offsetHeight - 4) + 'px';
            popup.querySelector('input,button')?.focus({preventScroll:true});
        },
        removeDirectoryNode() {
            this.$refs.nodePopup.hidePopover();
            this.deleteDirKp(this.dirMenuNode);
        },
        selectSubjectDir(subject) {
            this.$refs?.subjectPopup?.hidePopover();
            this.$refs?.nodePopup?.hidePopover();
            this.kpForm.subject_id = subject.id;
            this.kpForm.name = '';
            this.kpSearch = '';
            this.clearDirParent();
            this.dirExpanded = { ...this.dirExpanded, ['s' + subject.id]: true };
        },
        async openKpDetail(kp) {
            if (!kp) return;
            const byId = {};
            this.knowledgePoints.forEach(k => { byId[k.id] = k; });
            const names = [kp.name];
            let cur = kp.parent_id && byId[kp.parent_id] ? byId[kp.parent_id] : null;
            while (cur) {
                names.unshift(cur.name);
                cur = cur.parent_id && byId[cur.parent_id] ? byId[cur.parent_id] : null;
            }
            const subject = this.subjects.find(s => s.id === kp.subject_id);
            if (subject) names.unshift(subject.name);
            this.kpDetail = {
                show: true,
                kp,
                path: names.join(' > '),
                materials: [],
                newType: 'note',
                newContent: '',
                aiDraftContent: '',
                aiDraftLoading: false,
                loadError: ''
            };
            try {
                const res = await axios.get('/api/ai/materials', { params: { kp_id: kp.id } });
                this.kpDetail.materials = res.data || [];
            } catch (e) {
                this.kpDetail.materials = [];
                this.kpDetail.loadError = '知识库内容加载失败：' +
                    ((e.response && e.response.data && e.response.data.error) || e.message || '未知错误');
            }
        },
        // 关闭知识点详情；若它是由「管理知识点」里点开的，回到知识树
        closeKpDetail() {
            this.kpDetail.show = false;
        },
        toggleDirRow(row) {
            if (this.kpSearch.trim() && !row.isSubject) {
                this.dirSearchCollapsed[row.node.id] = row.expanded;
                return;
            }
            if (row.isSubject) {
                const key = 's' + row.node.id;
                this.dirExpanded = { ...this.dirExpanded, [key]: !this.dirExpanded[key] };
                this.kpForm.subject_id = row.node.id;
                this.clearDirParent();
            } else {
                this.dirExpanded = { ...this.dirExpanded, [row.node.id]: !this.dirExpanded[row.node.id] };
            }
        },
        beginDirAdd(parent) {
            this.$refs.nodePopup?.hidePopover();
            this.dirAdding = true;
            this.kpForm.parent_id = parent?.id || null;
            this.kpForm.name = '';
            this.settingsKpHint = parent?.name || '';
            this.$nextTick(() => document.getElementById('dir-new-name')?.focus());
        },
        clearDirParent() {
            this.dirAdding = false;
            this.kpForm.parent_id = null;
            this.kpForm.name = '';
            this.settingsKpHint = '';
        },
        subjectKpCount(sid) {
            return this.knowledgePoints.filter(k => k.subject_id === sid).length;
        },
        // 删除学科前的连带提示用。questions 只是首页预览的 5 条，不能拿来计数，
        // 这里按学科现拉一次总数，避免把「3 道」显示成实际有 40 道。
        async subjectQuestionCount(sid) {
            try {
                const res = await axios.get('/api/questions/page', {
                    params: { page: 1, page_size: 1, subject_id: sid }
                });
                return res.data.total || 0;
            } catch (e) {
                return 0;
            }
        },
        async addDirKp() {
            if (this.dirSaving) return;
            const name = (this.kpForm.name || '').trim();
            if (!name) {
                await showAlert('请输入知识点名称');
                return;
            }
            if (!this.kpForm.subject_id) {
                await showAlert('请先选择或展开一个学科');
                return;
            }
            this.dirSaving = true;
            try {
                const parent = this.knowledgePoints.find(k => k.id === this.kpForm.parent_id);
                const res = await axios.post('/api/knowledge_points', {
                    subject_id: this.kpForm.subject_id,
                    name: name,
                    parent_id: this.kpForm.parent_id || null,
                    level: parent ? parent.level + 1 : 0
                });
                const created = res.data;
                await this.loadKnowledgePoints();
                if (created.subject_id !== this.kpForm.subject_id) return;
                // 展开新节点所在的完整路径，并清掉搜索词，确保立刻可见
                const expand = {};
                if (created.parent_id) {
                    const byId = {};
                    this.knowledgePoints.forEach(k => { byId[k.id] = k; });
                    let cur = byId[created.parent_id];
                    while (cur) {
                        expand[cur.id] = true;
                        if (cur.subject_id) expand['s' + cur.subject_id] = true;
                        cur = cur.parent_id && byId[cur.parent_id] ? byId[cur.parent_id] : null;
                    }
                } else {
                    expand['s' + created.subject_id] = true;
                }
                this.dirExpanded = { ...this.dirExpanded, ...expand };
                this.kpSearch = '';
                this.kpForm.name = '';
                this.lastAddedKpId = created.id;
                this.clearDirParent();
                this.$nextTick(() => this.$refs.dirTree?.querySelector('[data-node="' + created.id + '"]')?.scrollIntoView({block:'nearest'}));
                await this.loadWeak();
                // 让新节点闪现一下，方便定位
                setTimeout(() => {
                    this.lastAddedKpId = null;
                }, 2500);
            } catch (e) {
                const msg = (e.response && e.response.data && e.response.data.error) || '添加失败';
                await showAlert(msg);
            } finally { this.dirSaving = false; }
        },
        async deleteDirKp(kp) {
            if (!await askConfirm(`确定删除知识点「${kp.name}」？其下子知识点会一并删除。`,
                { title: '删除知识点', confirmText: '删除', danger: true })) return;
            await axios.delete(`/api/knowledge_points/${kp.id}`);
            if (this.kpForm.parent_id === kp.id) {
                this.clearDirParent();
            }
            await this.loadKnowledgePoints();
            await this.loadWeak();
        },
        async openLlmConfig() {
            this.mobileMenuOpen = false;
            if (!this.settings.llm_model) {
                await this.loadSettings();
            }
            this.showLlmModal = true;
        },
        async saveLlmConfig() {
            await axios.post('/api/settings', this.settings);
            this.showLlmModal = false;
            await showAlert('大模型配置已保存');
        },
        renderMath() {
            if (typeof window !== 'undefined' && window.renderMathInElement) {
                window.renderMathInElement(document.body, {
                    delimiters: [
                        { left: '$$', right: '$$', display: true },
                        { left: '\\[', right: '\\]', display: true },
                        { left: '\\(', right: '\\)', display: false },
                        { left: '$', right: '$', display: false }
                    ],
                    throwOnError: false,
                    ignoredTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code']
                });
            }
        }
    }
};
function toPascalIconName(name) {
    return String(name || '').replace(/(^|-)([a-z0-9])/g, (match, dash, char) => char.toUpperCase());
}

const AppLogo = {
    props: {
        size: { type: Number, default: 36 }
    },
    template: `
        <svg :width="size" :height="size" viewBox="0 0 48 48" fill="none" role="img" aria-label="错题本知识溯源整理助手">
            <rect x="2" y="2" width="44" height="44" rx="11" fill="var(--c-brand-700)"/>
            <path d="M11 17.5c4.4-2 8.6-2 12.5 0v16c-3.9-1.7-8.1-1.7-12.5 0V17.5z" fill="var(--c-surface)"/>
            <path d="M24.5 17.5c3.9-2 8.1-2 12.5 0v16c-4.4-1.7-8.6-1.7-12.5 0V17.5z" fill="var(--c-brand-100)"/>
            <circle cx="16" cy="25" r="2.2" fill="var(--c-brand-500)"/>
            <circle cx="32" cy="25" r="2.2" fill="var(--c-brand-500)"/>
            <path d="M18.2 25h11.6" stroke="var(--c-brand-500)" stroke-width="1.8" stroke-linecap="round"/>
        </svg>`
};

const UiIcon = {
    props: {
        name: { type: String, required: true },
        size: { type: Number, default: 18 }
    },
    template: '<span class="ui-icon" aria-hidden="true"></span>',
    mounted() {
        this.renderIcon();
    },
    updated() {
        this.renderIcon();
    },
    methods: {
        renderIcon() {
            const host = this.$el;
            const lucide = window.lucide;
            if (!host || !lucide || !lucide.icons) return;
            const iconNode = lucide.icons[toPascalIconName(this.name)];
            if (!iconNode) return;
            const svg = lucide.createElement(iconNode);
            svg.setAttribute('width', String(this.size));
            svg.setAttribute('height', String(this.size));
            svg.setAttribute('stroke-width', '1.75');
            svg.setAttribute('aria-hidden', 'true');
            host.innerHTML = '';
            host.appendChild(svg);
        }
    }
};

const app = createApp(appOptions);
app.component('question-preview', {
    props: ['textHtml', 'imageUrl', 'imageUrls'],
    computed: {
        previewImages() {
            const list = Array.isArray(this.imageUrls) ? this.imageUrls.filter(Boolean) : [];
            if (!list.length && this.imageUrl) return [this.imageUrl];
            return Array.from(new Set(list)).slice(0, 3);
        }
    },
    template: '<span class="question-preview"><span v-if="previewImages.length" class="q-thumb-stack"><img v-for="url in previewImages" :key="url" :src="url" loading="lazy" alt=""><span v-if="previewImages.length > 1" class="q-thumb-count">{{ previewImages.length }}</span></span><span class="preview-excerpt" v-html="textHtml || \'图片题\'"></span></span>'
});
app.component('app-logo', AppLogo);
app.component('ui-icon', UiIcon);

// 输入框随内容增高。Chromium 121+ 有 CSS field-sizing: content 可以自动处理，
// 这里给不支持的浏览器兜底：按 scrollHeight 反向设置高度。
// 用 MutationObserver 监听 class，因为 Vue 会动态增删 .auto-grow 节点。
(function setupAutoGrow() {
    const supported = typeof CSS !== 'undefined' && CSS.supports && CSS.supports('field-sizing', 'content');
    if (supported) return;

    function resize(el) {
        el.style.height = 'auto';
        el.style.height = (el.scrollHeight + 2) + 'px';
    }

    function bindAll() {
        document.querySelectorAll('textarea.auto-grow').forEach(el => {
            if (el.dataset.agBound) return;
            el.dataset.agBound = '1';
            resize(el);
            el.addEventListener('input', () => resize(el));
        });
    }

    bindAll();
    new MutationObserver(bindAll).observe(document.body, { childList: true, subtree: true });
})();

window.appInstance = app;
app.mount('#app');
console.log('错题本前端已加载');

if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
        navigator.serviceWorker.register('/sw.js').catch(err => {
            console.warn('Service Worker 注册失败', err);
        });
        // 新版本 Service Worker 接管后刷新一次，避免页面继续跑在旧外壳缓存上
        // （旧外壳会让界面停留在旧样式、登录后接口异常）。
        let reloading = false;
        navigator.serviceWorker.addEventListener('controllerchange', () => {
            if (reloading) return;
            reloading = true;
            window.location.reload();
        });
    });
}
