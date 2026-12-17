# tools 目录说明

本目录存放开发期辅助脚本，不是系统运行依赖，也不参与 Flask 应用启动。

## 测试脚本

下表中的 Python 测试脚本使用临时数据库，上传测试使用临时上传目录。JavaScript 测试覆盖前端逻辑、离线缓存和真实浏览器交互。

| 脚本 | 用途 |
| --- | --- |
| `e2e_check.py` | 主流程端到端回归：注册、登录、学科、知识点、错题、回收站、备份、报表 |
| `test_fixes.py` | 安全与稳定性回归：密码、会话、跨用户隔离、级联删除、上传校验、设置白名单 |
| `test_round3.py` | 输入校验、用户名大小写、薄弱指数公式、Cookie、备份表白名单 |
| `test_weak.py` | 薄弱指数算法回归：固定参考规模公式、错误事件口径、稳定性 |
| `test_integration.py` | AI/OCR 调用链：mock 模型与 OCR 引擎，可选真实调用 |
| `test_reports.py` | 报表逐页核对：Word 段落表格、PDF 每页文本、汇总接口一致性 |
| `test_pwa_offline.js` | Service Worker 离线回归：缓存策略、上传文件隔离、版本升级清理 |
| `test_audit.py` | 审查回归：复习计划归属、日期校验、重复提交、关联清理、备份状态恢复、学科报表过滤 |
| `test_frontend.js` | 前端回归：页面事件、草稿与账号隔离、编辑保护、连续复习、图片缩放旋转、导图暂存、新手引导 |
| `test_features.py` | 学习闭环与备份回归：溯源证据、作答记录、重复题、ZIP/JSON/SQLite 预览、事务回滚、附件恢复 |
| `test_document_images.py` | 文档与图片回归：图片分辨率/压缩校验、三组多图字段、DOCX/PDF 图片解析、OCR 超过 10 页、旧版 .doc 转换、备份与孤儿清理 |
| `test_verification.py` | 验证题回归：仅地区/错因的条件匹配、自动模式、AI 生成回退与旧模式兼容 |
| `test_browser_features.py` | 启动临时服务，自动操作真实 Edge 浏览器，检查桌面及手机布局；模型使用模拟数据 |
| `test_browser_comfort.js` | 舒适性浏览器回归，由 Python 启动器的 `--comfort` 参数调用，覆盖草稿、账号切换、连续复习、图片预览、新手引导 |
| `test_browser_knowledge.js` | 由 `--knowledge` 调用，覆盖概念编辑保存、练习切换确认、添加子级、知识点搜索、批量管理和手机布局 |

运行方式：

```powershell
python tools/e2e_check.py
python tools/test_fixes.py
python tools/test_round3.py
python tools/test_weak.py
python tools/test_integration.py
python tools/test_reports.py
node tools/test_pwa_offline.js
python tools/test_audit.py
node tools/test_frontend.js
python tools/test_features.py
python tools/test_document_images.py
python tools/test_verification.py
```

浏览器测试使用本机已有 Playwright，无需新增项目依赖。先把环境变量 `PW_CORE` 指向已有 `playwright` 模块目录，再运行：

```powershell
python tools/test_browser_features.py
python tools/test_browser_features.py --comfort
python tools/test_browser_features.py --knowledge
```

浏览器测试使用本机 Edge、临时账号和数据库，结束后关闭服务和浏览器。AI 使用模拟响应，不验证真实模型生成质量。截图保存到 `output/playwright/`，包含 `features-*`、`comfort-*`、`knowledge-*` 和 `library-picker-mobile.png`。浏览器 JavaScript 脚本由 Python 启动器自动调用，不需单独启动。

## 数据维护脚本

`cleanup_test_data.py` 用于已确认的账号数据清理。它连接真实 `data.db`，默认仅预览；添加 `--apply` 后会先备份，再删除保留账号以外的数据。它不是自动化测试，日常运行和测试均不需要执行。

## 演示脚本

以下脚本只用于答辩演示数据准备和录屏，不属于测试，也不应放进运行部署包。

| 脚本 | 用途 |
| --- | --- |
| `seed_demo.py` | 重建 `demo / demo123` 演示账号和示例数据 |
| `record_demo.js` | 用 Playwright 录制一段界面演示视频 |
| `reshoot.js` | 用 Playwright 重新截取首页、复习、薄弱分析、报表截图 |

`record_demo.js`、`reshoot.js` 需要本机已有 Playwright 运行环境，并通过环境变量传入依赖路径。
