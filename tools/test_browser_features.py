"""浏览器功能回归：设置 PW_CORE 指向已有 Playwright，再运行此文件。"""
import json
import os
import subprocess
import tempfile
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
    webapp.app.config.update(TESTING=True, CSRF_ENABLED=True)
    server = make_server('127.0.0.1', 0, webapp.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        environment = os.environ.copy()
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
