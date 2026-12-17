"""浏览器功能回归：设置 PW_CORE 指向已有 Playwright，再运行此文件。"""
import json
import os
import subprocess
import tempfile
from datetime import date, timedelta
import threading
import sys
from pathlib import Path

import test_audit as audit
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from werkzeug.security import generate_password_hash
from werkzeug.serving import make_server

if not os.environ.get('PW_CORE'):
    raise SystemExit('请先设置 PW_CORE，指向本机已有的 playwright 模块目录。')

db, webapp = audit.db, audit.webapp
with tempfile.TemporaryDirectory() as directory:
    db.DB_PATH = os.path.join(directory, 'browser.db')
    db.engine = create_engine('sqlite:///' + db.DB_PATH)
    db.SessionLocal = sessionmaker(bind=db.engine)
    db.Base.metadata.create_all(db.engine)
    webapp.UPLOAD_DIR = os.path.join(directory, 'uploads')
    os.makedirs(webapp.UPLOAD_DIR)
    user = db.create_user('browseruser', generate_password_hash('pass11'))
    db.set_current_user(user['id'])
    subject = db.add_subject('数学')
    point = db.add_kp(subject['id'], '函数', description='先辨认外层函数和内层函数。')
    db.add_learning_resource(point['id'], {'title': '高等数学教材', 'page': '第 23 页', 'content': '复合函数求导时，别漏掉内层导数。'})
    question = db.add_question({
        'subject_id': subject['id'], 'title_text': '求函数 f(x)=(2x+1)^3 的导数，并写出求导步骤',
        'user_answer': '3(2x+1)^2', 'correct_answer': '6(2x+1)^2',
        'analysis': '答案解析：外层求导后还需乘以内层导数 2。',
        'knowledge_points': [{'id': point['id']}]
    })
    db.add_review(question['id'], 0)
    if '--reading' in sys.argv:
        from PIL import Image, ImageDraw
        image = Image.new('RGB', (360, 120), 'white')
        ImageDraw.Draw(image).text((30, 45), '18 / 3 = ?', fill='black')
        image.save(os.path.join(webapp.UPLOAD_DIR, 'division.png'))
        db.update_question(question['id'], {
            'title_text': r'计算 $\frac{1}{2}+\frac{1}{3}$。',
            'user_answer': r'录题答案 $\frac{2}{5}$', 'correct_answer': r'参考值 $\frac{5}{6}$',
            'analysis': '先通分。\n' + r'再相加 $\frac{3+2}{6}$。'})
        picture = db.add_question({'subject_id': subject['id'], 'title_image': '/uploads/division.png',
                                   'correct_answer': '商为六'})
        for item in (question, picture):
            db.add_review_plan(item['id'], date.today().isoformat())
    if '--knowledge' in sys.argv:
        physics = db.add_subject('物理')
        db.add_subject('空白学科')
        for name in ('高等数学 线性代数 概率论 数理统计 离散数学 数学分析 解析几何 复变函数 '
                     '大学英语 英语写作 力学 热学 电磁学 光学 原子物理 有机化学 无机化学 '
                     '分析化学 生物学 遗传学 数据结构 操作系统 计算机网络 软件工程 '
                     '数据库系统 人工智能 编译原理 信号与系统 自动控制原理').split():
            db.add_subject(name)
        db.add_subject('面向工程应用的计算方法与数值分析综合专题')
        chapter = db.add_kp(subject['id'], '微分学', parent_id=point['id'], level=1)
        db.add_kp(subject['id'], '复合函数求导', parent_id=chapter['id'], level=2)
        for name in ['数列', '平面向量', '概率与统计', '解析几何']:
            db.add_kp(subject['id'], name)
        db.add_ai_material(point['id'], 'note', ('先识别外层函数，再求内层导数。$y=f(g(x))$。\n' * 80))
        Path(webapp.UPLOAD_DIR, 'notes.txt').write_text('求导复习笔记', encoding='utf-8')
        db.add_learning_resource(point['id'], {'type':'textbook', 'title':'高等数学 · 导数与微分',
                                 'page':'第 38～40 页', 'attachment':'/uploads/notes.txt'})
        db.add_learning_resource(point['id'], {'type':'course', 'title':'复合函数求导课程',
                                 'url':'https://example.edu/calculus'})
        db.add_learning_resource(point['id'], {'type':'note', 'title':'求导时容易漏掉的步骤',
                                 'content':'先区分内外层，再写出每一层的导数。'})
        motion = db.add_kp(physics['id'], '匀加速运动')
        for title in ['速度变化', '匀加速位移']:
            db.add_question({'subject_id': physics['id'], 'title_text': title,
                             'knowledge_points': [{'id': motion['id']}]})
    if '--comfort' in sys.argv:
        db.update_question(question['id'], {'title_image': '/static/icons/icon-192.png'})
        db.add_question({'subject_id': subject['id'], 'title_text': '计算一次函数 y=2x+1 在 x=2 时的值',
                         'correct_answer': '5', 'analysis': '将 x=2 代入，得到 5。',
                         'knowledge_points': [{'id': point['id']}]})
        db.create_user('otheruser', generate_password_hash('pass11'))
    db.set_setting('llm_api_key', 'mock-browser-key')
    webapp.call_llm = lambda *args, **kwargs: json.dumps({
        'symptom': '漏乘内层导数', 'root_cause': '复合函数求导规则掌握不足',
        'direct_points': [{'name': '函数', 'confidence': 0.9, 'reason': '需要使用复合函数求导规则。', 'evidence': '3(2x+1)^2'}],
        'prerequisite_points': [{'name': '链式法则', 'confidence': 0.8, 'reason': '内层导数不能遗漏。', 'evidence': '(2x+1)^3'}],
        'path': ['漏乘系数', '复合函数求导', '链式法则']
    }, ensure_ascii=False)
    if '--dashboard' in sys.argv:
        today = date.today()
        inequality = db.add_question({'subject_id': subject['id'], 'title_text': '已知 −2x > 6，求 x 的取值范围。',
                                      'user_answer': '由 −2x > 6 得 x > −3。', 'correct_answer': 'x < −3'})
        stem = db.add_question({'subject_id': subject['id'], 'title_text': '只给题干：' + '求函数的导数并说明步骤。' * 12 + '$x^2$'})
        db.add_review_plan(question['id'], (today + timedelta(days=2)).isoformat())
        db.add_review_plan(question['id'], (today - timedelta(days=1)).isoformat())
        db.add_review_plan(inequality['id'], today.isoformat())
        db.add_review_plan(stem['id'], today.isoformat())
        quotes = iter(['−2x > 6', 'x > −3', '输入中没有这句话'])
        db.create_user('emptyuser', generate_password_hash('pass11'))

        def fixed_trace(prompt, **kwargs):
            if '请对下面这道错题做知识溯源' not in prompt:
                return '自主复习建议'
            stem_only = '只给题干：' in prompt
            reason = '可能在除以负数时忘了改变不等号方向，正确结果是 x < −3'
            return json.dumps({'direct_points': [{'name': '求导' if stem_only else '不等式',
                                'reason': '这道题考查求导规则。' if stem_only else reason,
                                'evidence': '求函数的导数' if stem_only else next(quotes)}],
                               'root_cause': reason, 'symptom': '忘了变号'}, ensure_ascii=False)
        webapp.call_llm = fixed_trace
    webapp.app.config.update(TESTING=True, CSRF_ENABLED=True)
    server = make_server('127.0.0.1', 0, webapp.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        environment = os.environ.copy()
        environment['READING_TEST'] = '1' if '--reading' in sys.argv else ''
        environment['DASHBOARD_TEST'] = '1' if '--dashboard' in sys.argv else ''
        environment['APP_URL'] = f'http://127.0.0.1:{server.server_port}'
        script = 'test_browser_comfort.js' if '--comfort' in sys.argv else 'test_browser_features.js'
        if '--knowledge' in sys.argv:
            script = 'test_browser_knowledge.js'
        result = subprocess.run(['node', str(Path(__file__).with_name(script))],
                                env=environment, check=False)
    finally:
        server.shutdown()
        thread.join()
        db.engine.dispose()
    raise SystemExit(result.returncode)
