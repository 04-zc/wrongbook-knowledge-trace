<div align="center">

# 📚 错题本知识溯源整理助手

**面向个人学习者的本地错题管理与知识溯源系统**

围绕「错题录入 → 知识点识别 → 知识溯源 → 薄弱分析 → 复习计划 → 掌握反馈」形成完整学习闭环

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)
![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.x-4FC08D?logo=vue.js&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-3-003B57?logo=sqlite&logoColor=white)
![Scope](https://img.shields.io/badge/用途-个人学习-blue)

</div>

---

## ✨ 功能总览

<table>
<tr>
<td width="50%" valign="top">

### 📝 错题管理

- **三种录入方式**：先选方式再录入
  - 手动输入（LaTeX 公式实时渲染）
  - 拍照输入（PaddleOCR 文字识别）
  - 文件上传（PDF / DOCX / DOC 试卷自动拆分；旧版 .doc 由纯 Python 依赖转换，不调用 Word COM）
    - 自动过滤卷头、答案标准、题号表和图号噪声；识别选择题答案表，清除分值标记；批量导入默认走本地快速筛选，可选 AI 整理（每次最多 10 题，可分批）
- 分页浏览、关键词搜索
- 学科 / 知识点 / 状态三重筛选
- 知识点选择面板支持搜索，名称与所属路径分开显示；手机端限制高度并支持内部滚动
- 批量关联知识点、批量改状态
- 点击「批量管理」后显示复选框和操作栏，退出时清空选择
- 回收站（软删除，可恢复 / 彻底删除）
- 保存前提示同学科的相同或相似文字题，可查看已有题目后决定是否继续保存
- 录入草稿自动保存到当前浏览器，按账号隔离，刷新后可恢复；正式保存后自动清除草稿
- 首次登录提供可跳过的新手步骤提示，按账号记住完成状态
- 错题库记住当前账号的学科、知识点、状态和搜索词，提供一键重置
- 题目、答案和解析各支持最多 3 张图片，自动校验可解码与最低分辨率、压缩超大图，并支持放大、缩小、旋转及适应窗口

### 🌳 知识体系

- 学科为根的多级知识树
- 「学科与知识点」直接展示选中学科的目录；顶部工具栏集中展示当前学科、知识点数量与新建/删除学科操作，支持搜索、展开章节、添加一级或子知识点
- 点击节点名称阅读概览、知识笔记和复习资料；节点旁的「更多操作」可添加子知识点或删除该节点。学科切换器支持按名称筛选。
- 知识点说明、教材页码、网课链接
- 知识库内容（笔记 / 知识点精要 / 概念回顾）
- 编辑知识溯源导图时自动暂存到本机；关闭前确认，重新打开可恢复未保存修改

</td>
<td width="50%" valign="top">

### 🧠 智能分析

- **知识溯源**：AI 定位错误根因，置信度分档 + 用户确认
- **溯源证据**：核对题目/作答中的原文，展示本地教材页码、笔记与附件；支持修正知识点及原因后确认关联
- **薄弱分析**：累计错误 × 时间衰减 × 近 7 天重复
- 界面不直接显示薄弱指数数字，而是按数值显示为「扎实 / 基本掌握 / 需要巩固 / 比较薄弱 / 重点突破」；底层数值仍用于排序和报表计算
- 分析表默认显示有错题记录的前 5 个知识点，可展开本次返回的分析明细
- **知识图谱**：分层导图 / 树图
- 图谱支持知识点搜索、父级路径提示；树图可拖动缩放，点击节点打开详情
- **学习分析**：学习概览和薄弱分析共用学科筛选，Word / PDF 包含两个标签的数据，薄弱排行最多 10 项

### 📅 复习与反馈

- 今日推荐、自定义计划
- 浏览器提醒、逾期提示
- ICS 日历导出
- AI 概念回顾 / 典型例题 / 变式练习 / 单题解答
- **针对错因练一道验证题**：在错题详情或已确认的溯源导图进入。只需确认错因，省份和地市均可留空；学段、年级、考试目标、已学范围和难度由 AI 根据原题自动判断。优先匹配已导入的本地题源，没有合适来源时自动调用 AI 生成验证题；不填地区按全国通用命题，填写地区会参考当地题型。自评记录回到原错题查看。
- **本地题源**：在 PDF / Word 导入预览勾选“作为验证题源保存原卷”，核对适用地区、年份、题号和具体解题步骤。省卷使用省名，市卷使用“省/市”，跨省共用卷列出当年实际适用地区。保留原卷供回查，修改题干会标为改编题。当前未接入在线试卷库。
- **概念回顾**：要求 AI 输出约 80～120 字的定义、必要公式及一条提醒；同一内容框点击编辑，完成后原位显示公式预览，确认后保存到知识库
- **例题与练习**：统一入口，在弹窗中切换典型例题和变式练习；已有生成题目时切换会先确认
- 流式 AI 生成和 OCR 支持取消；取消 OCR 时尽量只保存原图，保留当前学习内容
- 先独立作答再显示答案与解析，保存本次作答及自评结果，展示历史正确率、连续答对次数和掌握情况变化
- 按知识点连续复习，显示本轮进度，保存自评后进入下一题；完成或提前结束时汇总已完成题目的结果
- 复习快捷键：V 对照答案，N 在保存自评后进入下一题；首次进入复习作答页时提示一次，按账号记住已读状态；输入框、按钮、输入法和弹窗内不触发

### 🌐 其他

- PWA 可安装到手机主屏
- ZIP / JSON / SQLite 数据包备份与恢复：先预览记录和附件数量；确认后事务合并，校验失败整次回滚
- ZIP 包含已引用图片和学习附件，导入时重新分配当前账号的附件路径；旧包缺少文件时给出提示
- 未引用图片一键清理

</td>
</tr>
</table>

---
## 🚀 快速开始

### Windows 一键启动

双击 **启动错题本.bat** —— 自动定位 Python、检查依赖、启动服务并打开浏览器。

### 命令行

```bash
pip install -r requirements.txt
python app.py
```

访问 <http://localhost:5000>

### 首次使用

1. 注册账号（账号 3–20 位、密码 6–20 位，仅限字母数字）
2. 到「学科与知识点」新建学科、搭建知识点
3. 到「错题录入」录入第一道错题
4. 到「模型与 OCR 配置」填入大模型 API Key 以启用 AI 功能

> 💡 **首次打开若界面异常，请按 Ctrl + Shift + R 硬刷新**（PWA 缓存可能仍在提供旧版本）

---

## 🛠 技术栈

| 层次 | 技术选型 |
|---|---|
| **后端** | Flask 3.x · SQLAlchemy 2.x |
| **数据库** | SQLite（WAL 模式） |
| **前端** | Vue 3 · Axios · 原生 CSS 设计令牌 |
| **图表** | ECharts |
| **公式** | KaTeX |
| **图标** | Lucide（SVG） |
| **OCR** | PaddleOCR · PaddlePaddle |
| **文档解析** | python-docx · PyMuPDF · msdoc2docx（旧版 .doc） |
| **大模型** | DeepSeek / 通义千问（OpenAI 兼容接口） |
| **离线** | Web App Manifest · Service Worker |

---

## 📂 项目结构

```
错题本知识溯源整理助手/
│
├── app.py                  Flask 后端入口 · 全部 API 路由
├── db.py                   数据模型与数据访问层
├── document_parser.py      PDF / DOCX / DOC 试卷解析
├── image_utils.py          图片校验与压缩
├── verification.py         验证题来源匹配与生成
├── report_export.py        Word / PDF 报表生成
├── requirements.txt        Python 依赖
├── 启动错题本.bat           Windows 一键启动脚本
│
├── static/                 前端资源
│   ├── index.html          单页应用模板
│   ├── app.js              Vue 应用逻辑
│   ├── style.css           主样式
│   ├── styles/             设计令牌 · 基础样式 · 动效
│   ├── sw.js               Service Worker 离线缓存
│   ├── manifest.webmanifest PWA 清单
│   ├── icons/              应用图标
│   └── vendor/             第三方库（Vue / ECharts / KaTeX / Lucide）
│
├── tools/                  开发与测试脚本
│   ├── e2e_check.py        端到端主流程回归
│   ├── test_fixes.py       安全与稳定性回归
│   ├── test_round3.py      输入校验与边界回归
│   ├── test_weak.py        薄弱指数算法回归
│   ├── test_integration.py AI / OCR 调用链
│   ├── test_reports.py     报表逐页核对
│   ├── test_pwa_offline.js Service Worker 离线回归
│   ├── test_frontend.js    前端状态与事件回归
│   ├── test_audit.py       业务边界与数据恢复
│   ├── test_features.py    学习闭环与备份恢复
│   ├── test_document_images.py 文档与多图解析回归
│   ├── test_verification.py    验证题来源与生成回归
│   ├── test_browser_features.py  临时服务与浏览器测试启动器
│   ├── test_browser_knowledge.js 知识点学习与错题筛选浏览器回归
│   └── seed_demo.py        生成演示账号与数据
│
├── data.db                 数据库（gitignore）
├── secret.key              会话密钥（gitignore）
├── uploads/                用户上传文件（gitignore）
└── backups/                自动备份（gitignore）
```

---
## 🧪 测试

项目包含 **175 项 Python 自动化测试**，全部使用临时数据库，不影响真实数据；另有前端、离线缓存和真实浏览器回归：

```bash
python tools/e2e_check.py        # 22 项 · 主流程端到端
python tools/test_fixes.py       # 50 项 · 安全与稳定性
python tools/test_round3.py      # 24 项 · 输入校验与边界
python tools/test_weak.py        # 11 项 · 薄弱指数算法
python tools/test_integration.py #  8 项 · AI/OCR 调用链（2 项可选真实调用）
python tools/test_reports.py     # 27 项 · Word/PDF 报表逐页核对
python tools/test_audit.py       #  9 项 · 业务边界与数据恢复
python tools/test_features.py    #  9 项 · 溯源证据、复习效果、重复题、备份预览/事务/附件恢复
python tools/test_document_images.py # 12 项 · 文档与多图解析回归
python tools/test_verification.py    #  3 项 · 验证题来源与生成回归
node tools/test_frontend.js
node tools/test_pwa_offline.js
```

| 测试文件 | 用例数 | 覆盖范围 |
|---|:---:|---|
| `e2e_check.py` | 22 | 注册登录 · 学科 · 知识点 · 错题 · 回收站 · 备份预览与确认 · 报表 |
| `test_fixes.py` | 50 | 密码策略 · 会话 · 跨用户隔离 · 级联删除 · 上传校验 · CSRF · 限速 |
| `test_round3.py` | 24 | 输入校验 · 大小写账号 · 薄弱指数公式 · Cookie · 备份白名单 |
| `test_weak.py` | 11 | 薄弱指数算法稳定性 |
| `test_integration.py` | 8 | AI 推荐 · 流式输出 · 知识溯源 · OCR 解析 |
| `test_reports.py` | 27 | Word 段落表格 · PDF 每页文本 · 汇总一致性 |
| `test_audit.py` | 9 | 计划归属 · 日期 · 重复完成 · 删除清理 · 备份恢复 · 学科筛选 |
| `test_features.py` | 9 | 溯源证据 · 知识点确认 · 作答记录 · 效果对比 · 重复题 · 备份预览 · 单事务回滚 · 附件恢复 |
| `test_document_images.py` | 12 | 图片校验压缩 · 多图字段 · PDF/DOCX 图片归属 · OCR 页数 · .doc 转换 · 备份与孤儿清理 |
| `test_verification.py` | 3 | 验证题地区与条件匹配 · 自动模式 · AI 生成回退 |

浏览器测试方式见 [tools/README.md](tools/README.md)。报表复习正确率统计所有已保存的复习记录（也包含计划完成结果）；单题历史和连续复习结果是用户自评，不代表自动判卷。薄弱指数包含累计错误和时间因素，不保证每次答对后立即下降。图片题去重暂不做视觉相似度识别。

浏览器回归使用本机 Edge 和已有 Playwright，需要先设置 `PW_CORE` 为 Playwright 模块目录：

```powershell
python tools/test_browser_features.py             # 作答、知识溯源、重复题与手机布局
python tools/test_browser_features.py --comfort   # 草稿、账号隔离、连续复习与图片预览
python tools/test_browser_features.py --knowledge # 概念编辑、练习切换、子级管理、筛选与批量操作
```

浏览器测试使用临时账号和数据库；AI 响应采用模拟数据，不代表真实模型输出质量。截图自动生成到 `output/playwright/`，不纳入 Git。

草稿只保存在当前浏览器，不随 ZIP 备份导出，也不保存未上传的文件或试卷导入预览。连续复习的作答结果会入库，本轮队列和汇总只在当前页面保留。

---

## 🔒 数据安全

- `data.db`、`secret.key`、`uploads/`、`backups/` 均已加入 `.gitignore`，**不会进入版本库**
- 会话级 CSRF Token 校验
- 上传文件按用户分目录隔离，跨用户访问返回 403
- 上传内容校验扩展名 + 文件头特征，请求体上限 32 MB
- 登录失败限速（同账号 + IP 15 分钟 5 次 → 锁定 5 分钟）
- 错题编辑乐观锁，版本冲突返回 409 并提示刷新
- 备份包导出时自动剔除 API Key

> ⚠️ **API Key 以明文存于本地 data.db**，仅适合个人单机使用，请勿将数据库文件外传。

---

## ⚙️ 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `PORT` | `5000` | 服务端口 |
| `WRONGBOOK_MAX_UPLOAD_MB` | `32` | 单请求体上限（MB） |
| `WRONGBOOK_HTTPS` | 未设置 | 设为 `1` 时启用 Secure Cookie（HTTPS 部署） |

---

## 📌 实现边界

- **OCR** 依赖本机安装 PaddleOCR 与 PaddlePaddle，未安装时自动降级为「仅保存图片」
- **AI 功能** 需用户自行配置大模型 API Key，未配置时只使用本地规则推荐
- **概念长度** 通过提示词约束，模型可能超出建议字数；生成内容需人工核对，编辑已有内容不会自动缩短
- **取消生成** 停止浏览器等待，已发送的请求可能仍在模型服务端执行
- **备份预览** 暂存在当前服务进程，15 分钟后或重启服务后需重新上传预览；恢复合并数据，不替换当前数据库
- **AI 网络要求** 调用 DeepSeek / 通义千问时会校验 HTTPS 证书。程序会把 Windows 系统证书库与内置证书合并使用；若身处校园网、公司网或装有拦截型代理/杀毒软件，仍出现「SSL 证书校验失败」，请先关闭代理或换网络，或把拦截工具的根证书导入 Windows 系统证书库后重启程序
- **PWA 安装与系统通知** 需要 localhost 或 HTTPS 环境；通过局域网 IP 以 HTTP 访问时，部分手机浏览器不支持完整 PWA 能力，但可正常使用在线功能与 ICS 导出
- **回收站** 使用软删除，不会按时间自动清理，需手动彻底删除
- **SQLite** 适合单机个人使用，不适合多机或高并发部署
- 界面适配桌面与手机；筛选面板、学习入口和表单随屏幕宽度调整，图表随窗口尺寸变化重新适配

---

<div align="center">

**本项目面向个人学习场景设计与实现**

如遇问题，请先尝试 Ctrl + Shift + R 硬刷新；界面仍异常时检查浏览器是否启用了旧的 Service Worker

</div>
