#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import io
import json
import re
import hmac
import secrets
import ssl
import time
import tempfile
import threading
import uuid
import zipfile
from urllib.parse import urlsplit
import requests
import docx
import pymupdf
from flask import Flask, request, jsonify, send_from_directory, session, send_file, Response, stream_with_context
from werkzeug.security import generate_password_hash, check_password_hash

import logging

import db
import report_export
import image_utils
import document_parser

logger = logging.getLogger('wrongbook')
if not logging.getLogger().handlers:
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s: %(message)s'
    )

try:
    from paddleocr import PaddleOCR
    PADDLE_AVAILABLE = True
except Exception as e:
    logger.info('PaddleOCR 不可用，拍照识别将降级为仅保存图片: %s', e)
    PADDLE_AVAILABLE = False

_ocr_cache = {}
_ocr_lock = threading.RLock()
def get_ocr():
    with _ocr_lock:
        lang = db.get_setting('ocr_lang', 'ch') or 'ch'
        orientation = (db.get_setting('ocr_use_orientation', 'true') or 'true') == 'true'
        key = (lang, orientation)
        if key not in _ocr_cache and PADDLE_AVAILABLE:
            try:
                _ocr_cache[key] = PaddleOCR(use_textline_orientation=orientation, lang=lang)
            except TypeError:
                # PaddleOCR 2.x 使用旧参数
                _ocr_cache[key] = PaddleOCR(use_angle_cls=orientation, lang=lang, show_log=False)
        return _ocr_cache.get(key)


def ocr_enabled():
    value = (db.get_setting('ocr_enabled', 'true') or 'true').strip().lower()
    return value not in ('false', '0', 'off', 'no')

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, 'static')
UPLOAD_DIR = os.path.join(BASE_DIR, 'uploads')
os.makedirs(UPLOAD_DIR, exist_ok=True)

# /uploads 由服务直接托管，禁止上传可被浏览器执行的类型（html/svg/js），
# 否则构成存储型 XSS。
IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif'}
ATTACHMENT_EXTS = IMAGE_EXTS | {'.pdf', '.doc', '.docx'}

# 文件头特征，用于拦截“改了扩展名但内容不符”的上传
FILE_SIGNATURES = {
    '.jpg': (b'\xff\xd8\xff',),
    '.jpeg': (b'\xff\xd8\xff',),
    '.png': (b'\x89PNG\r\n\x1a\n',),
    '.gif': (b'GIF87a', b'GIF89a'),
    '.bmp': (b'BM',),
    '.pdf': (b'%PDF-',),
    '.doc': (b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1',),
    '.docx': (b'PK\x03\x04',),
}


def _file_head(file, size=16):
    """读取文件头后把流位置还原，供后续 save() 使用。"""
    stream = getattr(file, 'stream', None)
    if stream is None:
        return b''
    position = None
    try:
        position = stream.tell()
    except Exception:
        pass
    head = stream.read(size) or b''
    if position is not None:
        try:
            stream.seek(position)
        except Exception:
            pass
    return head


def _matches_signature(head, ext):
    if ext == '.webp':
        return len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WEBP'
    signatures = FILE_SIGNATURES.get(ext)
    if not signatures:
        return False
    return any(head.startswith(sig) for sig in signatures)


def validate_upload(file, allowed_exts, label):
    """校验扩展名和文件头。返回 (ext, error)，error 为 None 表示通过。"""
    ext = os.path.splitext(file.filename or '')[1].lower()
    if ext not in allowed_exts:
        return ext, label
    if not _matches_signature(_file_head(file), ext):
        return ext, '文件内容与扩展名不符，已拒绝上传'
    return ext, None


def _user_upload_dir(uid):
    path = os.path.join(UPLOAD_DIR, f'u{int(uid)}')
    os.makedirs(path, exist_ok=True)
    return path


def _store_upload(file, ext, prefix):
    """文件写入当前用户子目录，返回 (磁盘路径, 访问 URL)。"""
    uid = session.get('user_id')
    save_name = f'{prefix}_{os.urandom(5).hex()}{ext}'
    save_path = os.path.join(_user_upload_dir(uid), save_name)
    file.save(save_path)
    return save_path, f'/uploads/u{uid}/{save_name}'


def _store_normalized_image(info, prefix='upload'):
    """把已校验、已压缩的图片字节写入当前用户目录，返回 (路径, URL)。"""
    uid = session.get('user_id')
    if uid is None:
        raise ValueError('请先登录')
    save_name = f'{prefix}_{os.urandom(5).hex()}{info["ext"]}'
    save_path = os.path.join(_user_upload_dir(uid), save_name)
    with open(save_path, 'wb') as output:
        output.write(info['data'])
    return save_path, f'/uploads/u{uid}/{save_name}'


def _normalize_uploaded_image(file, prefix='upload'):
    raw = file.stream.read()
    try:
        file.stream.seek(0)
    except Exception:
        pass
    info = image_utils.normalize_image(raw)
    path, url = _store_normalized_image(info, prefix)
    return info, path, url


def _validated_owned_images(uid, value):
    """校验导入/保存请求中的图片列表：最多 3 张、必须属于当前用户且文件有效。"""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value] if value.strip() else []
    if not isinstance(value, (list, tuple)):
        raise ValueError('图片列表格式不正确')
    nonempty = [item for item in value if isinstance(item, str) and item.strip()]
    if len(nonempty) > image_utils.MAX_IMAGES_PER_SECTION:
        raise ValueError(f'每类图片最多 {image_utils.MAX_IMAGES_PER_SECTION} 张')
    if uid is None:
        raise ValueError('请先登录')
    prefix = f'/uploads/u{int(uid)}/'
    user_dir = os.path.realpath(_user_upload_dir(uid))
    result = []
    for ref in value:
        if not isinstance(ref, str):
            raise ValueError('图片地址格式不正确')
        ref = ref.strip()
        if not ref:
            continue
        path = urlsplit(ref).path
        if not path.startswith(prefix):
            raise ValueError('图片地址无效或不属于当前用户')
        filename = path[len(prefix):]
        if (not filename or '/' in filename or '\\' in filename or ':' in filename
                or filename in ('.', '..')):
            raise ValueError('图片地址无效')
        disk_path = os.path.realpath(os.path.join(user_dir, filename))
        if not disk_path.startswith(user_dir + os.sep) or not os.path.isfile(disk_path):
            raise ValueError('图片文件不存在，请重新上传')
        try:
            image_utils.validate_stored_image(disk_path)
        except image_utils.ImageValidationError as exc:
            raise ValueError(str(exc)) from exc
        normalized = prefix + filename
        if normalized not in result:
            result.append(normalized)
    return result

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path='/static')
app.config['JSON_AS_ASCII'] = False
# 单请求体上限，避免超大上传耗尽磁盘或长时间占用服务
MAX_UPLOAD_BYTES = int(os.environ.get('WRONGBOOK_MAX_UPLOAD_MB', '32')) * 1024 * 1024
app.config['MAX_CONTENT_LENGTH'] = MAX_UPLOAD_BYTES
# SameSite=Lax 让浏览器在跨站 POST/PUT/DELETE 时不携带会话 Cookie，从而阻断 CSRF；
# HttpOnly 防止脚本读取会话。部署在 HTTPS 时设 WRONGBOOK_HTTPS=1 打开 Secure。
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SECURE'] = os.environ.get('WRONGBOOK_HTTPS') == '1'

SECRET_FILE = os.path.join(BASE_DIR, 'secret.key')
if os.path.exists(SECRET_FILE):
    with open(SECRET_FILE, 'rb') as f:
        app.secret_key = f.read()
else:
    app.secret_key = os.urandom(32)
    with open(SECRET_FILE, 'wb') as f:
        f.write(app.secret_key)

# 未登录也允许访问的接口。logout/me 不在此列，交给下面按会话状态处理。
PUBLIC_PATHS = {'/api/auth/register', '/api/auth/login', '/api/auth/reset_password'}
# 这些接口发生在登录前，没有可用的会话 Token，因此不做 CSRF 校验
CSRF_EXEMPT_PATHS = set(PUBLIC_PATHS)
CSRF_SAFE_METHODS = {'GET', 'HEAD', 'OPTIONS'}


def _ensure_csrf_token():
    token = session.get('csrf_token')
    if not token:
        token = secrets.token_hex(32)
        session['csrf_token'] = token
    return token


def _csrf_token_valid():
    sent = request.headers.get('X-CSRF-Token') or request.form.get('csrf_token') or ''
    expected = session.get('csrf_token') or ''
    return bool(expected) and hmac.compare_digest(str(sent), str(expected))


# 同一账号 + IP 连续失败达到上限后短暂锁定，防止暴力尝试
LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_LOCK_SECONDS = 5 * 60
_login_attempts = {}
_login_lock = threading.Lock()


def _attempt_key(scope, username):
    account = (username or '').strip().lower()
    return f'{scope}:{account}:{request.remote_addr or ""}'


def _locked_seconds(key):
    now = time.time()
    with _login_lock:
        state = _login_attempts.get(key)
        if not state:
            return 0
        locked_until = state.get('locked_until', 0)
        if locked_until > now:
            return max(int(locked_until - now) + 1, 1)
        return 0


def _record_login_failure(key):
    now = time.time()
    with _login_lock:
        state = _login_attempts.get(key)
        if not state or now - state.get('first', now) > LOGIN_WINDOW_SECONDS:
            state = {'count': 0, 'first': now, 'locked_until': 0}
        state['count'] += 1
        if state['count'] >= LOGIN_MAX_FAILURES:
            state['locked_until'] = now + LOGIN_LOCK_SECONDS
        _login_attempts[key] = state
        return state['count']


def _clear_login_failures(key):
    with _login_lock:
        _login_attempts.pop(key, None)


def reset_login_attempts():
    """测试与排障用：清空内存中的失败计数。"""
    with _login_lock:
        _login_attempts.clear()


def _too_many_attempts_response(retry_after):
    resp = jsonify({'error': f'失败次数过多，请 {retry_after} 秒后再试'})
    resp.status_code = 429
    resp.headers['Retry-After'] = str(retry_after)
    return resp


@app.before_request
def require_login():
    # 静态资源、首页与登录接口不拦截
    if (
        request.path.startswith('/static/')
        or request.path in ('/', '/manifest.webmanifest', '/sw.js')
    ):
        return None
    if request.method == 'OPTIONS':
        return None
    if request.path in PUBLIC_PATHS:
        return None
    if 'user_id' not in session:
        if request.path == '/api/auth/logout':
            return jsonify({'ok': True})
        return jsonify({'error': '未登录', 'auth_required': True}), 401
    db.set_current_user(session.get('user_id'))
    _ensure_csrf_token()
    if (
        app.config.get('CSRF_ENABLED', True)
        and request.method not in CSRF_SAFE_METHODS
        and request.path not in CSRF_EXEMPT_PATHS
        and not _csrf_token_valid()
    ):
        return jsonify({'error': '安全校验失败，请刷新页面后重试', 'csrf_required': True}), 403
    return None

@app.errorhandler(ValueError)
def handle_value_error(e):
    # db 层的归属/参数校验统一抛 ValueError，这里转成 400，
    # 避免把校验失败暴露成 500 堆栈。
    return jsonify({'error': str(e)}), 400

@app.errorhandler(413)
def handle_request_too_large(e):
    limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
    return jsonify({'error': f'文件或请求过大，上限 {limit_mb} MB'}), 413


@app.errorhandler(db.ConflictError)
def handle_conflict_error(e):
    return jsonify({
        'error': str(e),
        'conflict': True,
        'current': getattr(e, 'current', None)
    }), 409

# ---------- security headers ----------
# 全部资源都在本机（Vue/Katex/ECharts 自托管，KaTeX 字体走相对路径 fonts/）。
#
# script-src 必须保留 'unsafe-eval'：本项目用 vue.global.js 完整版，
# 模板编译发生在浏览器端，编译器用 new Function() 生成渲染函数。
# 没有它 Vue 直接白屏（已用真实 Chrome 验证：去掉后整站无法渲染）。
# 这与"没有内联脚本、没有外链脚本"并不矛盾——eval 只被 Vue 编译器自己用，
# 真正的 XSS 防线靠前端 17 处渲染点统一 escapeHtml + object-src none。
# style-src 保留 'unsafe-inline' 是因为模板里有 20+ 处静态 style 属性和
# Vue :style 动态绑定，收紧会让布局错乱——CSS 注入的危害远小于脚本注入。
# frame-ancestors/base-uri/form-action 额外堵住点击劫持和表单劫持。
CSP_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-eval'",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self' data:",
    "img-src 'self' data:",
    "connect-src 'self'",
    "media-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


def add_security_headers(resp):
    resp.headers['Content-Security-Policy'] = CSP_POLICY
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    resp.headers['X-Frame-Options'] = 'DENY'
    resp.headers['Referrer-Policy'] = 'no-referrer'
    return resp


@app.after_request
def add_cors(resp):
    # 本地单机部署，不需要跨域共享；原先的通配 Origin 会让任意站点
    # 携带用户 Cookie 调用本机接口。仅在同源请求时回显 Origin。
    origin = request.headers.get('Origin')
    if origin and origin == request.host_url.rstrip('/'):
        resp.headers['Access-Control-Allow-Origin'] = origin
        resp.headers['Vary'] = 'Origin'
    resp.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
    resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
    add_security_headers(resp)
    # 开发阶段禁用静态文件缓存，避免前端改了不生效
    if request.path.startswith('/static/'):
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
    return resp

# ---------- helpers ----------
def extract_text_for_ai(q):
    parts = []
    for k in ['title_text', 'analysis', 'correct_answer']:
        if q.get(k):
            parts.append(q[k])
    return '\n'.join(parts)

# ---- 本地规则推荐的置信度权重 ----
# 直接命中知识点全名：基础分 + 覆盖度加成
LOCAL_DIRECT_BASE = 0.60
LOCAL_DIRECT_COVERAGE_W = 0.30
# 关键词映射命中父级知识点
LOCAL_KEYWORD_BASE = 0.55
LOCAL_KEYWORD_COVERAGE_W = 0.20
# 名字越长越具体，越可信（短名如「函数」容易误命中）
LOCAL_SPECIFICITY_W = 0.10
# 层级越深越具体，给一点点加成
LOCAL_DEPTH_W = 0.02
LOCAL_DEPTH_CAP = 3


def _coverage_ratio(text, needle):
    """needle 在 text 中的字符占比，用来衡量这个知识点在题目里的「存在感」。"""
    if not text or not needle:
        return 0.0
    return min(1.0, len(needle) / max(len(text), 1))


def _specificity(kp):
    """知识点名称的具体程度：名字越长越不容易误命中，归一化到 0~1。"""
    return min(1.0, len(kp.get('name') or '') / 8.0)


def local_recommend(text, subject_id):
    """无大模型时的本地规则推荐。

    置信度不再用写死的常量，而是按「匹配覆盖度 + 名称具体度 + 层级深度」
    加权计算：命中越具体、占比越高的知识点得分越高。
    """
    text = text or ''
    kps = db.list_kps(subject_id)
    matches = []
    for kp in kps:
        name = kp.get('name') or ''
        if not name or name not in text:
            continue
        score = (
            LOCAL_DIRECT_BASE
            + LOCAL_DIRECT_COVERAGE_W * _coverage_ratio(text, name)
            + LOCAL_SPECIFICITY_W * _specificity(kp)
            + LOCAL_DEPTH_W * min(kp.get('level', 0), LOCAL_DEPTH_CAP)
        )
        matches.append({
            'id': kp['id'],
            'path': kp['name'],
            'name': kp['name'],
            'confidence': round(min(1.0, score), 3),
            'is_auto': 1
        })
    keyword_map = {
        '诱导公式': '三角函数',
        '三角函数': '三角函数',
        '圆的性质': '平面几何',
        '平面几何': '平面几何',
        '现在完成时': '时态',
        '过去式': '时态',
        '函数': '函数',
        '导数': '函数',
        '积分': '函数'
    }
    # 关键词映射：命中子概念时关联到父级知识点，得分低于直接命中
    for kw, parent in keyword_map.items():
        if kw not in text:
            continue
        for kp in kps:
            if kp.get('name') != parent:
                continue
            if any(m['id'] == kp['id'] for m in matches):
                continue
            score = (
                LOCAL_KEYWORD_BASE
                + LOCAL_KEYWORD_COVERAGE_W * _coverage_ratio(text, kw)
                + LOCAL_SPECIFICITY_W * _specificity(kp)
                + LOCAL_DEPTH_W * min(kp.get('level', 0), LOCAL_DEPTH_CAP)
            )
            matches.append({
                'id': kp['id'],
                'path': kp['name'],
                'name': kp['name'],
                'confidence': round(min(1.0, score), 3),
                'is_auto': 1
            })
    # 置信度高的排前面，保证「最多 3 个」截断时留下的是最可信的
    matches.sort(key=lambda m: m['confidence'], reverse=True)
    return matches[:3]

_CA_BUNDLE = None


def llm_verify_path():
    """返回 requests 校验用的 CA 包路径。

    Python 在 Windows 上只信任 certifi 内置证书，不读系统证书库；校园网、
    公司网、代理或杀毒软件做 HTTPS 拦截时，它签发的根证书不在 certifi 里，
    就会报 CERTIFICATE_VERIFY_FAILED。这里把系统证书库合并进一份临时 CA
    包，既保留证书校验，又能适配被拦截的网络。
    """
    global _CA_BUNDLE
    if _CA_BUNDLE is not None:
        return _CA_BUNDLE
    _CA_BUNDLE = True
    try:
        import certifi
        base = certifi.where()
        extra = []
        if hasattr(ssl, 'enum_certificates'):
            for store in ('ROOT', 'CA'):
                try:
                    for der, encoding, _trust in ssl.enum_certificates(store):
                        if encoding == 'x509_asn':
                            extra.append(ssl.DER_cert_to_PEM_cert(der))
                except Exception:
                    continue
        if extra:
            with open(base, encoding='ascii', errors='ignore') as f:
                pem = f.read()
            path = os.path.join(tempfile.gettempdir(), 'wrongbook_ca_bundle.pem')
            with open(path, 'w', encoding='ascii') as f:
                f.write(pem.rstrip() + '\n' + '\n'.join(extra))
            _CA_BUNDLE = path
    except Exception as e:
        logger.info('合并系统证书失败，回退 certifi 内置证书: %s', e)
    return _CA_BUNDLE


def llm_post(url, **kwargs):
    """调用大模型接口，把 SSL 校验失败翻译成可操作的中文提示。"""
    try:
        return requests.post(url, verify=llm_verify_path(), **kwargs)
    except requests.exceptions.SSLError as e:
        logger.warning('大模型接口 SSL 证书校验失败: %s', e)
        host = url.split('/')[2] if '//' in url else url
        raise RuntimeError(
            f'连接 {host} 时 SSL 证书校验失败。'
            '通常是因为校园网/公司网、代理软件或杀毒软件拦截了 HTTPS：'
            '请先关闭代理或更换网络后重试；'
            '若必须使用该网络，请把拦截工具的根证书导入 Windows 系统证书库后重启程序。'
        ) from e


def call_llm(prompt, json_mode=False):
    api_key = db.get_setting('llm_api_key', '')
    model = db.get_setting('llm_model', 'deepseek-chat')
    if not api_key:
        raise RuntimeError('未配置大模型 API Key，请点击右上角「大模型配置」填写')
    if 'deepseek' in model:
        url = 'https://api.deepseek.com/chat/completions'
        payload = {
            'model': model or 'deepseek-chat',
            'messages': [{'role': 'user', 'content': prompt}],
            'temperature': 0.4
        }
    else:
        url = 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
        payload = {
            'model': model or 'qwen-turbo',
            'messages': [{'role': 'user', 'content': prompt}],
            'temperature': 0.4
        }
    if json_mode:
        payload['response_format'] = {'type': 'json_object'}
    resp = llm_post(url, json=payload, headers={
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {api_key}'
    }, timeout=60)
    resp.raise_for_status()
    return resp.json()['choices'][0]['message']['content']

def call_llm_stream(prompt):
    api_key = db.get_setting('llm_api_key', '')
    model = db.get_setting('llm_model', 'deepseek-chat')
    if not api_key:
        raise RuntimeError('未配置大模型 API Key，请点击右上角「大模型配置」填写')
    if 'deepseek' in model:
        url = 'https://api.deepseek.com/chat/completions'
        payload = {
            'model': model or 'deepseek-chat',
            'messages': [{'role': 'user', 'content': prompt}],
            'temperature': 0.4,
            'stream': True
        }
    else:
        url = 'https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions'
        payload = {
            'model': model or 'qwen-turbo',
            'messages': [{'role': 'user', 'content': prompt}],
            'temperature': 0.4,
            'stream': True
        }
    resp = llm_post(url, json=payload, headers={
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {api_key}'
    }, stream=True, timeout=120)
    resp.raise_for_status()
    for raw_line in resp.iter_lines(decode_unicode=True):
        if not raw_line or not raw_line.startswith('data:'):
            continue
        data = raw_line[5:].strip()
        if data == '[DONE]':
            break
        try:
            chunk = json.loads(data)
            delta = chunk.get('choices', [{}])[0].get('delta', {}).get('content')
            if delta:
                yield delta
        except Exception as e:
            logger.debug('跳过无法解析的流式分片: %s', e)
            continue

def _read_threshold(key, default):
    """读取阈值设置，非法值或越界时回退到默认值。

    阈值来自用户可编辑的设置，若被写成负数或 >1，会让所有推荐都被
    判成 auto 或 ignored，这里做一次兜底避免算法整体失效。
    """
    try:
        value = float(db.get_setting(key, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if not (0.0 <= value <= 1.0):
        return default
    return value


def classify_recommendations(recs):
    """按置信度把推荐分成 auto / pending / ignored 三档。

    最终置信度 = 模型或规则给出的原始分 + 用户历史反馈偏置（±0.15），
    再截断到 0~1。反馈只做偏置，不足以单独把低分推荐推过 auto 阈值。
    """
    boost = db.feedback_boost_map()
    auto_th = _read_threshold('kp_auto_threshold', 0.8)
    pending_th = _read_threshold('kp_pending_threshold', 0.5)
    # 保证 pending 必须低于 auto，否则两档会重叠或倒挂
    if pending_th >= auto_th:
        pending_th = max(0.0, auto_th - 0.1)
    result = []
    for rec in recs:
        item = dict(rec)
        kp_id = item.get('id')
        confidence = float(item.get('confidence') or 0) + boost.get(kp_id, 0)
        confidence = min(1.0, max(0.0, confidence))
        item['confidence'] = round(confidence, 2)
        item['feedback_boost'] = round(boost.get(kp_id, 0), 2)
        if confidence >= auto_th:
            item['decision'] = 'auto'
        elif confidence >= pending_th:
            item['decision'] = 'pending'
        else:
            item['decision'] = 'ignored'
        if item['decision'] != 'ignored':
            result.append(item)
    return result

def ai_recommend(text, subject_id):
    if not db.get_setting('llm_api_key', ''):
        return classify_recommendations(local_recommend(text, subject_id))

    prompt = f'''请分析以下错题，判断它考查的知识点，按"学科 > 一级知识点 > 二级知识点 > 三级知识点"的格式返回。
如果涉及多个知识点，请列出最多 3 个。
同时给出每个知识点的置信度（0~1）。
path 中每一级都只写精简名称（12 个字以内），不要写解释。
只返回 JSON，格式如下：
{{"knowledge_points":[{{"path":"数学 > 函数 > 三角函数 > 诱导公式","confidence":0.92}}]}}

题目：{text}
'''
    try:
        parsed = json.loads(call_llm(prompt, json_mode=True))
        result = []
        kps = db.list_kps(subject_id)
        for item in parsed.get('knowledge_points', []):
            path = item.get('path', '')
            name = path.split('>')[-1].strip() if '>' in path else path.strip()
            matched = None
            for kp in kps:
                if kp['name'] == name:
                    matched = kp
                    break
            created_new = False
            if not matched and name:
                matched = db.add_kp(subject_id, name, description=f'来自AI推荐: {path}')
                kps.append(matched)
                created_new = True
            if matched:
                # LLM 返回的置信度不可直接信任：可能是字符串、越界值或缺失，
                # 这里统一归一化到 0~1，并对「新建的知识点」轻微降权，
                # 因为它是模型臆造出来、库里原本不存在的概念。
                raw_conf = item.get('confidence', 0.8)
                try:
                    conf = float(raw_conf)
                except (TypeError, ValueError):
                    conf = 0.8
                conf = min(1.0, max(0.0, conf))
                if created_new:
                    conf = round(conf * 0.9, 3)
                result.append({
                    'id': matched['id'],
                    'path': path,
                    'name': matched['name'],
                    'confidence': conf,
                    'is_auto': 1
                })
        return classify_recommendations(result)
    except Exception as e:
        logger.warning('AI 推荐失败，降级为本地规则推荐: %s', e)
        return classify_recommendations(local_recommend(text, subject_id))

QUESTION_MARK = re.compile(
    r'(?m)^\s*(?:\d{1,3}\s*[.、．)）]|[（(]\d{1,3}[）)]|第\s*\d{1,3}\s*题)'
)

MATH_STYLE = '''

【排版要求】请输出人类可以直接阅读的纯文本，不要输出 LaTeX 源码、Markdown 表格或代码块：
1. 保留自然换行和分步过程。
2. 分数写成 a ÷ b 或 (a)/(b)，不要写 \\frac。
3. 乘号用 ×，点乘用 ·，除号用 ÷。
4. 平方、立方用 x²、x³，下标用 x₁、v₀。
5. 希腊字母直接用 α β θ π λ μ Δ ω ρ σ φ ε 等。
6. 物理量、向量用 F⃗、v⃗ 这种可读写法，单位写成 m/s²、N·m。
7. 极限、积分、求和写成 lim(x→0)、∫、Σ 并保留上下限文字说明。
8. 矩阵按行换行并用 [ ] 包裹，例如：
[ 1  2 ]
[ 3  4 ]
'''

def split_questions(text):
    return document_parser.split_ocr_or_plain_text(text)

def extract_docx_text(path):
    document = docx.Document(path)
    lines = [p.text.strip() for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                lines.append(' | '.join(cells))
    return '\n'.join(lines)

def extract_pdf_text(path):
    doc = pymupdf.open(path)
    try:
        page_count = len(doc)
        text = '\n'.join(page.get_text() for page in doc)
    finally:
        doc.close()
    ocr_used = False
    # 文本过少或字符映射严重损坏时，转图片走 OCR；不再限制 OCR 页数。
    needs_ocr = len(text.strip()) < max(10, page_count * 10) or document_parser.looks_garbled(text)
    if needs_ocr:
        if ocr_enabled() and PADDLE_AVAILABLE:
            ocr_used = True
            ocr_text = document_parser._pdf_ocr_text(path, ocr_image)
            if ocr_text.strip():
                text = ocr_text
    return text, ocr_used

# ---------- routes ----------
@app.route('/api/auth/me', methods=['GET'])
def auth_me():
    uid = session.get('user_id')
    if not uid:
        return jsonify({'user': None}), 401
    u = db.get_user(uid)
    if not u:
        session.clear()
        return jsonify({'user': None}), 401
    return jsonify({
        'user': {'id': u['id'], 'username': u['username']},
        'csrf_token': _ensure_csrf_token()
    })

@app.route('/api/auth/register', methods=['POST'])
def auth_register():
    body = request.get_json(force=True, silent=True) or {}
    username = (body.get('username') or '').strip()
    password = body.get('password') or ''
    if not re.fullmatch(r'[A-Za-z0-9]{3,20}', username):
        return jsonify({'error': '账号只能是 3-20 位英文字母或数字'}), 400
    if not re.fullmatch(r'[A-Za-z0-9]{6,20}', password):
        return jsonify({'error': '密码只能是 6-20 位英文字母或数字'}), 400
    if db.get_user_by_username(username):
        return jsonify({'error': '该账号已存在，请直接登录或换一个账号'}), 400
    was_empty = db.count_users() == 0
    u = db.create_user(username, generate_password_hash(password))
    if was_empty:
        # 首个账号接管旧版全局数据，之后的账号各自从空库开始
        db.claim_legacy_data(u['id'])
    session['user_id'] = u['id']
    session['username'] = u['username']
    return jsonify({
        'user': {'id': u['id'], 'username': u['username']},
        'csrf_token': _ensure_csrf_token()
    })

@app.route('/api/auth/login', methods=['POST'])
def auth_login():
    body = request.get_json(force=True, silent=True) or {}
    username = (body.get('username') or '').strip()
    password = body.get('password') or ''
    key = _attempt_key('login', username)
    retry_after = _locked_seconds(key)
    if retry_after:
        return _too_many_attempts_response(retry_after)
    u = db.get_user_by_username(username)
    if not u:
        _record_login_failure(key)
        return jsonify({'error': '账号不存在'}), 400
    stored_hash = db.get_user_password(username)
    if not check_password_hash(stored_hash, password):
        _record_login_failure(key)
        return jsonify({'error': '密码不正确'}), 400
    _clear_login_failures(key)
    session['user_id'] = u['id']
    session['username'] = u['username']
    db.set_current_user(u['id'])
    return jsonify({
        'user': {'id': u['id'], 'username': u['username']},
        'csrf_token': _ensure_csrf_token()
    })

@app.route('/api/auth/logout', methods=['POST'])
def auth_logout():
    session.clear()
    return jsonify({'ok': True})

@app.route('/api/auth/change_password', methods=['POST'])
def auth_change_password():
    uid = session.get('user_id')
    body = request.get_json(force=True, silent=True) or {}
    old = body.get('old_password') or ''
    new = body.get('new_password') or ''
    if not re.fullmatch(r'[A-Za-z0-9]{6,20}', new):
        return jsonify({'error': '新密码只能是 6-20 位英文字母或数字'}), 400
    stored = db.get_user_password_by_id(uid)
    if not stored or not check_password_hash(stored, old):
        return jsonify({'error': '原密码不正确'}), 400
    db.update_user_password(uid, generate_password_hash(new))
    # 改密后强制重新登录，避免旧会话在密码疑似泄露时继续可用
    session.clear()
    return jsonify({'ok': True})

@app.route('/api/auth/reset_password', methods=['POST'])
def auth_reset_password():
    # 本地单机场景下无邮件/短信找回渠道，重置必须持有原密码，
    # 否则任何未登录者都能凭用户名接管账号。
    body = request.get_json(force=True, silent=True) or {}
    username = (body.get('username') or '').strip()
    old = body.get('old_password') or ''
    new = body.get('new_password') or ''
    if not re.fullmatch(r'[A-Za-z0-9]{6,20}', new):
        return jsonify({'error': '新密码只能是 6-20 位英文字母或数字'}), 400
    key = _attempt_key('reset', username)
    retry_after = _locked_seconds(key)
    if retry_after:
        return _too_many_attempts_response(retry_after)
    user = db.get_user_by_username(username)
    if not user:
        _record_login_failure(key)
        return jsonify({'error': '账号不存在'}), 404
    stored = db.get_user_password_by_id(user['id'])
    if not stored or not check_password_hash(stored, old):
        _record_login_failure(key)
        return jsonify({'error': '原密码不正确'}), 400
    _clear_login_failures(key)
    db.update_user_password(user['id'], generate_password_hash(new))
    session.clear()
    return jsonify({'ok': True})

@app.route('/api/auth/rename', methods=['POST'])
def auth_rename():
    uid = session.get('user_id')
    body = request.get_json(force=True, silent=True) or {}
    new_username = (body.get('new_username') or '').strip()
    password = body.get('password') or ''
    if not re.fullmatch(r'[A-Za-z0-9]{3,20}', new_username):
        return jsonify({'error': '账号只能是 3-20 位英文字母或数字'}), 400
    stored = db.get_user_password_by_id(uid)
    if not stored or not check_password_hash(stored, password):
        return jsonify({'error': '密码不正确'}), 400
    if not db.rename_user(uid, new_username):
        return jsonify({'error': '该账号已存在'}), 400
    session['username'] = new_username
    return jsonify({'ok': True, 'username': new_username})

@app.route('/api/auth/account', methods=['DELETE'])
def auth_delete_account():
    uid = session.get('user_id')
    body = request.get_json(force=True, silent=True) or {}
    password = body.get('password') or ''
    stored = db.get_user_password_by_id(uid)
    if not stored or not check_password_hash(stored, password):
        return jsonify({'error': '密码不正确'}), 400
    db.delete_user_account(uid)
    session.clear()
    return jsonify({'ok': True})

# ---------- 前端资源版本号 ----------
# index.html 与 sw.js 都需要同一个版本号，此前是两处手写，改一处漏一处就会让
# Service Worker 继续发旧文件。这里统一由服务端按静态目录的最新修改时间生成，
# 响应时注入到 ?v= 与 SHELL_VERSION，任何前端文件一改，版本号自动变。
ASSET_VERSION_CACHE = {'version': None, 'checked_at': 0.0}


def asset_version():
    """返回当前静态资源版本号（最新 mtime 的紧凑时间戳）。"""
    now = time.time()
    if ASSET_VERSION_CACHE['version'] and now - ASSET_VERSION_CACHE['checked_at'] < 2:
        return ASSET_VERSION_CACHE['version']
    newest = 0.0
    for root, _dirs, files in os.walk(STATIC_DIR):
        if 'vendor' in root.replace('\\', '/').split('/'):
            continue  # vendor 是第三方库，不参与版本计算
        for name in files:
            try:
                mtime = os.path.getmtime(os.path.join(root, name))
            except OSError:
                continue
            if mtime > newest:
                newest = mtime
    version = str(int(newest * 1000))
    ASSET_VERSION_CACHE['version'] = version
    ASSET_VERSION_CACHE['checked_at'] = now
    return version


@app.route('/')
def index():
    version = asset_version()
    with open(os.path.join(STATIC_DIR, 'index.html'), encoding='utf-8') as f:
        html = f.read()
    # 模板里写死成 __ASSET_VERSION__，由这里替换成真实版本号
    html = re.sub(r'\?v=__ASSET_VERSION__', '?v=' + version, html)
    resp = app.response_class(html, mimetype='text/html; charset=utf-8')
    resp.headers['Cache-Control'] = 'no-cache'
    return resp

@app.route('/manifest.webmanifest')
def manifest():
    return send_from_directory(STATIC_DIR, 'manifest.webmanifest', mimetype='application/manifest+json')

@app.route('/sw.js')
def service_worker():
    version = asset_version()
    with open(os.path.join(STATIC_DIR, 'sw.js'), encoding='utf-8') as f:
        js = f.read()
    js = js.replace('__SHELL_VERSION__', version)
    resp = app.response_class(js, mimetype='application/javascript')
    resp.headers['Service-Worker-Allowed'] = '/'
    resp.headers['Cache-Control'] = 'no-cache'
    return resp

@app.route('/uploads/<path:filename>')
def uploaded_file(filename):
    normalized = filename.replace('\\', '/')
    parts = [part for part in normalized.split('/') if part]
    # 新版文件按用户分目录存放；旧版扁平文件仍可访问，但都必须先登录。
    if len(parts) == 2 and parts[0].startswith('u') and parts[0][1:].isdigit():
        if int(parts[0][1:]) != session.get('user_id'):
            return jsonify({'error': '无权访问该文件'}), 403
        normalized = f'{parts[0]}/{parts[1]}'
    elif len(parts) != 1:
        return jsonify({'error': '文件不存在'}), 404
    resp = send_from_directory(UPLOAD_DIR, normalized)
    resp.headers['X-Content-Type-Options'] = 'nosniff'
    return resp

@app.route('/api/import/document', methods=['POST'])
def api_import_document():
    if 'file' not in request.files:
        return jsonify({'error': '请选择 PDF 或 Word 文件'}), 400
    file = request.files['file']
    filename = file.filename or ''
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ('.pdf', '.docx', '.doc'):
        return jsonify({'error': '只支持 PDF、DOCX、DOC 文件'}), 400
    if not _matches_signature(_file_head(file), ext):
        return jsonify({'error': '文件内容与扩展名不符，已拒绝上传'}), 400
    save_name = f"import_{os.urandom(4).hex()}{ext}"
    save_path = os.path.join(_user_upload_dir(session.get('user_id')), save_name)
    file.save(save_path)
    try:
        parsed = document_parser.parse_document_file(
            save_path,
            ext,
            lambda info: _store_normalized_image(info, 'upload')[1],
            ocr_fn=ocr_image,
            ocr_available=bool(ocr_enabled() and PADDLE_AVAILABLE)
        )
        questions = parsed['questions']
        return jsonify({
            'filename': filename,
            'mode': parsed.get('mode', '文本提取'),
            'count': len(questions),
            'questions': questions,
            'notices': parsed.get('notices', [])
        })
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        logger.exception('文件解析失败')
        return jsonify({'error': f'文件解析失败：{e}'}), 500
    finally:
        # 导入文件只用于本次解析，无论成功失败都不留在磁盘上
        try:
            os.remove(save_path)
        except OSError:
            pass

@app.route('/api/import/save', methods=['POST'])
def api_import_save():
    body = request.get_json(force=True, silent=True) or {}
    subject_id = body.get('subject_id')
    questions = body.get('questions') or []
    if not subject_id:
        return jsonify({'error': '请选择学科'}), 400
    if not questions:
        return jsonify({'error': '没有可导入的题目'}), 400
    uid = session.get('user_id')
    prepared = []
    for item in questions:
        if not isinstance(item, dict):
            continue
        title = (item.get('title_text') or '').strip()
        raw_title_images = item.get('title_images')
        if raw_title_images is None:
            raw_title_images = [item.get('title_image')] if item.get('title_image') else []
        try:
            title_images = _validated_owned_images(uid, raw_title_images)
            answer_images = _validated_owned_images(uid, item.get('answer_images'))
            analysis_images = _validated_owned_images(uid, item.get('analysis_images'))
        except ValueError as exc:
            return jsonify({'error': f'第 {len(prepared) + 1} 道题图片无效：{exc}'}), 400
        options = item.get('options') or []
        if not isinstance(options, list):
            options = []
        options = [str(option).strip() for option in options if str(option).strip()]
        if not title and not title_images:
            continue
        prepared.append({
            'subject_id': subject_id,
            'title_text': title,
            'title_images': title_images,
            'answer_images': answer_images,
            'analysis_images': analysis_images,
            'options': options,
            'correct_answer': (item.get('correct_answer') or '').strip(),
            'analysis': (item.get('analysis') or '').strip(),
            'user_answer': (item.get('user_answer') or '').strip(),
            'mistake_reason': (item.get('mistake_reason') or '').strip(),
            'source': 'import',
            'status': 0,
            'knowledge_points': []
        })
    if not prepared:
        return jsonify({'error': '没有可导入的有效题目'}), 400
    saved = 0
    for payload in prepared:
        db.add_question(payload)
        saved += 1
    return jsonify({'saved': saved})


AI_IMPORT_CLEAN_MAX_ITEMS = 10
AI_IMPORT_CLEAN_MAX_CHARS = 30000
AI_IMPORT_SCORE_MARK = re.compile(r'[（(]\s*(?:共\s*)?\d+(?:\.\d+)?\s*分\s*[）)]')


def _parse_ai_clean_items(reply):
    text = (reply or '').strip()
    text = re.sub(r'^\s*```(?:json)?\s*|\s*```\s*$', '', text, flags=re.I | re.S)
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        start, end = text.find('{'), text.rfind('}')
        if start == -1 or end <= start:
            start, end = text.find('['), text.rfind(']')
            if start == -1 or end <= start:
                raise ValueError('AI 返回内容不是有效 JSON')
        data = json.loads(text[start:end + 1])
    if isinstance(data, dict):
        data = data.get('items') or data.get('questions')
    if not isinstance(data, list):
        raise ValueError('AI 返回内容缺少题目列表')
    return data


@app.route('/api/import/ai_clean', methods=['POST'])
def api_import_ai_clean():
    body = request.get_json(force=True, silent=True) or {}
    questions = body.get('questions')
    if not isinstance(questions, list) or not questions:
        return jsonify({'error': '请先勾选需要整理的题目'}), 400
    if len(questions) > AI_IMPORT_CLEAN_MAX_ITEMS:
        return jsonify({'error': f'为避免等待过久，单次最多 AI 整理 {AI_IMPORT_CLEAN_MAX_ITEMS} 道题'}), 400
    if not (db.get_setting('llm_api_key', '') or '').strip():
        return jsonify({'error': '请先配置大模型 API Key，再使用 AI 整理'}), 400
    prepared = []
    total_chars = 0
    for position, item in enumerate(questions):
        if not isinstance(item, dict):
            continue
        index = item.get('index', position)
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = position
        options = item.get('options') if isinstance(item.get('options'), list) else []
        clean = {
            'index': index,
            'title_text': str(item.get('title_text') or '')[:6000],
            'options': [str(option)[:500] for option in options if str(option).strip()][:8],
            'correct_answer': str(item.get('correct_answer') or '')[:8000],
            'analysis': str(item.get('analysis') or '')[:8000],
        }
        total_chars += sum(len(value) for value in clean.values() if isinstance(value, str))
        total_chars += sum(len(option) for option in clean['options'])
        prepared.append(clean)
    if not prepared:
        return jsonify({'error': '没有可整理的题目'}), 400
    if total_chars > AI_IMPORT_CLEAN_MAX_CHARS:
        return jsonify({'error': '选中的题目文字过多，请减少题数后再试'}), 400

    prompt = (
        '你是试卷题目校对助手。下面是从 PDF/Word 自动拆出的题目草稿，可能混有卷头、答案表、'
        '图号说明、评分标记（如“（2分）”）以及因 PDF 排版被拆散的公式字符。\n'
        '请只做清理和重组：\n'
        '1. 删除题干中混入的卷名、答案标准、题号表、图号说明、分值标记等无关内容；\n'
        '2. 选项整理成字符串数组，保留选项字母；\n'
        '3. correct_answer 放简短明确的答案；若原文是一整段解题过程，把过程放到 analysis，'
        '并尽量从原文中提取最终结果放到 correct_answer；\n'
        '4. 把被 PDF 拆开的公式尽量合并成普通可读文本，可使用 Unicode 数学符号，不要用 LaTeX；\n'
        '5. 绝对不要新增题目中没有的信息、不要改变题意、不要编造答案；不确定的公式保持原样；\n'
        '6. 必须输出 JSON 对象：{"items":[{"index":原index,"title_text":"...","options":["..."],'
        '"correct_answer":"...","analysis":"..."}]}，每个输入 index 都要返回一次。\n'
        '题目草稿：' + json.dumps(prepared, ensure_ascii=False)
    )
    try:
        reply = call_llm(prompt, json_mode=True)
        raw_items = _parse_ai_clean_items(reply)
    except Exception as exc:
        logger.warning('AI 导入整理失败: %s', exc)
        return jsonify({'error': f'AI 整理失败：{exc}'}), 502

    by_index = {item['index']: item for item in prepared}
    results = []
    for position, raw in enumerate(raw_items):
        if not isinstance(raw, dict):
            continue
        index = raw.get('index', position)
        try:
            index = int(index)
        except (TypeError, ValueError):
            index = position
        original = by_index.get(index)
        if original is None:
            if position < len(prepared):
                original = prepared[position]
                index = original['index']
            else:
                continue
        title = str(raw.get('title_text') or '').strip()
        if not title:
            title = original['title_text']
        answer = str(raw.get('correct_answer') or '').strip()
        analysis = str(raw.get('analysis') or '').strip()
        # 即使模型漏删，也再兜底清除一次分值标记。
        answer = AI_IMPORT_SCORE_MARK.sub('', answer).strip()
        analysis = AI_IMPORT_SCORE_MARK.sub('', analysis).strip()
        raw_options = raw.get('options')
        if isinstance(raw_options, list):
            options = [str(option).strip() for option in raw_options if str(option).strip()][:8]
        else:
            options = original['options']
        if not title and not answer and not analysis and not options:
            continue
        results.append({
            'index': index,
            'title_text': title[:12000],
            'options': [option[:1000] for option in options],
            'correct_answer': answer[:12000],
            'analysis': analysis[:12000],
        })
    if not results:
        return jsonify({'error': 'AI 返回内容无法解析，请稍后重试'}), 502
    return jsonify({'ok': True, 'items': results})


# ---------- ai materials ----------
@app.route('/api/ai/generate', methods=['POST'])
def api_ai_generate():
    body = request.get_json(force=True, silent=True) or {}
    kp_id = body.get('kp_id')
    mode = body.get('mode')
    count = int(body.get('count') or 2)
    kp = db.get_kp(kp_id) if kp_id else None
    if mode != 'explain' and not kp:
        return jsonify({'error': '知识点不存在'}), 404
    if mode == 'concept':
        prompt = f'''请针对知识点「{kp['name']}」生成概念回顾：
1. 总长度控制在 80～120 字以内，最多三行。
2. 定义：一句话说明这个概念是什么。
3. 公式：最多一条核心公式，没有则省略；保留必要的适用条件。
4. 提醒：最多一句最关键的易错提醒。不要例题、推导过程、应用场景和重复解释。
直接输出内容，不要多余说明。''' + MATH_STYLE
    elif mode == 'variant':
        count = min(max(count, 1), 5)
        prompt = f'''请针对知识点「{kp['name']}」出 {count} 道变式练习题。
只返回 JSON，格式：
{{"questions":[{{"question":"题目","answer":"答案","analysis":"解析"}}]}}
题目和公式要写成适合人类阅读的形式：
1. 保留自然换行，不要挤成一行。
2. 除法用 "÷" 或文字表达，不要用 "/"；乘法用 "×"。
3. 不要使用 Markdown 表格、代码块或转义符号。
4. 不要编造试卷地市和年份。''' + MATH_STYLE
    elif mode == 'explain':
        q = db.get_question(body.get('question_id'))
        if not q:
            return jsonify({'error': '错题不存在'}), 404
        prompt = f'''请讲解下面这道错题，输出：
1. 这道题考查的知识点
2. 正确的解题步骤
3. 学生容易错在哪里
4. 同类题的解题提醒

题目：{q['title_text']}
正确答案：{q.get('correct_answer') or '未填写'}
学生答案：{q.get('user_answer') or '未填写'}
已有解析：{q.get('analysis') or '无'}''' + MATH_STYLE
    elif mode == 'typical':
        prompt = f'''请针对知识点「{kp['name']}」给出 2 道典型例题。
只返回 JSON，格式：
{{"questions":[{{"question":"题目","answer":"答案","analysis":"解析与易错点"}}]}}
题目和公式要写成适合人类阅读的形式：
1. 保留自然换行，不要挤成一行。
2. 除法用 "÷" 或文字表达，不要用 "/"；乘法用 "×"。
3. 不要使用 Markdown 表格、代码块或转义符号。
4. 不要编造试卷地市和年份。''' + MATH_STYLE
    elif mode == 'summary':
        prompt = f'''请把知识点「{kp['name']}」整理成一张极简复习卡片，总字数严格控制在 150 字以内：
1. 核心定义或公式：一句话，不超过 40 字。
2. 关键公式：最多 2 条，没有就省略。
3. 最易错的一点：一句话。
硬性要求：
- 只写这个知识点本身的具体内容，禁止写「需要掌握」「要注意」「很重要」这类空话。
- 禁止解释学习意义、禁止铺垫、禁止总结段落。
- 直接输出，不要任何 Markdown 标题或代码块。''' + MATH_STYLE
    elif mode == 'resources':
        prompt = f'''请为知识点「{kp['name']}」推荐学习资源，只返回 JSON：
{{"resources":[
  {{"type":"course","title":"B站学习视频","url":"https://search.bilibili.com/all?keyword=关键词","content":"适合什么时候看、重点看什么"}},
  {{"type":"note","title":"复习笔记","content":"精简的复习笔记内容"}}
]}}
要求：
1. 至少 1 条 B站网课资源，url 只能使用 B站搜索链接，不要编造 BV 号。
2. 至少 1 条复习笔记，笔记控制在 200 字以内。
3. 不要推荐教材页码。
4. 不要使用 Markdown 或代码块。''' + MATH_STYLE
    else:
        return jsonify({'error': '不支持的类型'}), 400
    try:
        content = call_llm(prompt, json_mode=(mode in ('typical', 'variant', 'resources')))
        if mode in ('typical', 'variant'):
            try:
                questions = json.loads(content).get('questions', [])
            except Exception as e:
                logger.warning('例题/变式题 JSON 解析失败，退回纯文本: %s', e)
                questions = [{'question': content, 'answer': '', 'analysis': ''}]
            return jsonify({'mode': mode, 'questions': questions})
        if mode == 'resources':
            try:
                resources = json.loads(content).get('resources', [])
            except Exception as e:
                logger.warning('学习资源 JSON 解析失败，返回空列表: %s', e)
                resources = []
            return jsonify({'mode': mode, 'resources': resources})
        return jsonify({'mode': mode, 'content': content})
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        return jsonify({'error': f'生成失败：{e}'}), 500

@app.route('/api/ai/stream', methods=['POST'])
def api_ai_stream():
    body = request.get_json(force=True, silent=True) or {}
    mode = body.get('mode')
    kp_id = body.get('kp_id')
    kp = db.get_kp(kp_id) if kp_id else None
    if not db.get_setting('llm_api_key', ''):
        return jsonify({'error': '未配置大模型 API Key，请先在右上角「模型与 OCR 配置」填写'}), 400
    if mode in ('concept', 'summary') and not kp:
        return jsonify({'error': '知识点不存在'}), 404
    if mode == 'concept':
        prompt = f'''请针对知识点「{kp['name']}」生成概念回顾：
1. 总长度控制在 80～120 字以内，最多三行。
2. 定义：一句话说明这个概念是什么。
3. 公式：最多一条核心公式，没有则省略；保留必要的适用条件。
4. 提醒：最多一句最关键的易错提醒。不要例题、推导过程、应用场景和重复解释。
直接输出内容，不要多余说明。''' + MATH_STYLE
    elif mode == 'summary':
        prompt = f'''请把知识点「{kp['name']}」整理成一张极简复习卡片，总字数严格控制在 150 字以内：
1. 核心定义或公式：一句话，不超过 40 字。
2. 关键公式：最多 2 条，没有就省略。
3. 最易错的一点：一句话。
硬性要求：
- 只写这个知识点本身的具体内容，禁止写「需要掌握」「要注意」「很重要」这类空话。
- 禁止解释学习意义、禁止铺垫、禁止总结段落。
- 直接输出，不要任何 Markdown 标题或代码块。''' + MATH_STYLE
    elif mode == 'explain':
        q = db.get_question(body.get('question_id'))
        if not q:
            return jsonify({'error': '错题不存在'}), 404
        prompt = f'''请讲解下面这道错题，输出：
1. 这道题考查的知识点
2. 正确的解题步骤
3. 学生容易错在哪里
4. 同类题的解题提醒

题目：{q['title_text']}
正确答案：{q.get('correct_answer') or '未填写'}
学生答案：{q.get('user_answer') or '未填写'}
已有解析：{q.get('analysis') or '无'}''' + MATH_STYLE
    else:
        return jsonify({'error': '该模式暂不支持流式输出'}), 400

    def generate():
        try:
            for delta in call_llm_stream(prompt):
                yield 'data: ' + json.dumps({'delta': delta}, ensure_ascii=False) + '\n\n'
            yield 'data: [DONE]\n\n'
        except Exception as exc:
            logger.warning('流式生成中断: %s', exc)
            yield 'data: ' + json.dumps({'error': str(exc)}, ensure_ascii=False) + '\n\n'

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'}
    )

@app.route('/api/ai/save', methods=['POST'])
def api_ai_save():
    body = request.get_json(force=True, silent=True) or {}
    if not body.get('kp_id') or not body.get('content'):
        return jsonify({'error': '内容为空'}), 400
    m = db.add_ai_material(body['kp_id'], body.get('mode', 'concept'), body['content'])
    return jsonify({'ok': True, 'material': m})

@app.route('/api/ai/materials', methods=['GET'])
def api_ai_materials():
    return jsonify(db.list_ai_materials(request.args.get('kp_id', type=int)))

@app.route('/api/ai/materials', methods=['POST'])
def api_create_ai_material():
    body = request.get_json(force=True, silent=True) or {}
    if not body.get('kp_id') or not (body.get('content') or '').strip():
        return jsonify({'error': '知识点和内容不能为空'}), 400
    result = db.add_ai_material(
        body['kp_id'],
        body.get('mode') or body.get('type') or 'custom',
        body['content']
    )
    return jsonify({'ok': True, 'material': result})

@app.route('/api/ai/materials/<int:mid>', methods=['POST'])
def api_update_ai_material(mid):
    body = request.get_json(force=True, silent=True) or {}
    result = db.update_ai_material(mid, body.get('content', ''))
    if not result:
        return jsonify({'error': '内容不存在'}), 404
    return jsonify({'ok': True, 'material': result})

@app.route('/api/ai/materials/<int:mid>', methods=['DELETE'])
def api_delete_ai_material(mid):
    db.delete_ai_material(mid)
    return jsonify({'ok': True})

@app.route('/api/kp/typical', methods=['GET'])
def api_kp_typical():
    kp_id = request.args.get('kp_id', type=int)
    if not kp_id:
        return jsonify({'error': 'kp_id required'}), 400
    return jsonify(db.typical_examples(kp_id, limit=5))

@app.route('/api/ai/save_questions', methods=['POST'])
def api_ai_save_questions():
    """把 AI 生成的题目真正存进错题库。

    原先「保存本题」走的是 /api/ai/save，只写进知识库材料表，
    错题库里看不到，用户以为按钮没生效。这里改为按错题结构落库。
    """
    body = request.get_json(force=True, silent=True) or {}
    kp_id = body.get('kp_id')
    questions = body.get('questions') or []
    if not kp_id:
        return jsonify({'error': '缺少知识点'}), 400
    if not questions:
        return jsonify({'error': '没有可保存的题目'}), 400
    kp = db.get_kp(kp_id)
    if not kp:
        return jsonify({'error': '知识点不存在'}), 404
    saved = 0
    for item in questions:
        title = (item.get('question') or '').strip()
        if not title:
            continue
        db.add_question({
            'subject_id': kp['subject_id'],
            'title_text': title,
            'correct_answer': (item.get('answer') or '').strip(),
            'analysis': (item.get('analysis') or '').strip(),
            # 标记来源，方便在错题库里区分 AI 生成的例题
            'source': 'ai',
            'status': 0,
            'knowledge_points': [{'id': kp_id, 'is_auto': 1, 'confidence': 1.0}]
        })
        saved += 1
    if not saved:
        return jsonify({'error': '题目内容为空，未保存'}), 400
    return jsonify({'ok': True, 'saved': saved})

@app.route('/api/knowledge_graph', methods=['GET'])
def api_knowledge_graph():
    subject_id = request.args.get('subject_id', type=int)
    if not subject_id:
        return jsonify({'error': 'subject_id required'}), 400
    subjects = [s for s in db.list_subjects() if s['id'] == subject_id]
    if not subjects:
        return jsonify({'error': '学科不存在'}), 404
    return jsonify({'subject': subjects[0], 'nodes': db.kp_tree(subject_id)})

@app.route('/api/analytics/trend', methods=['GET'])
def api_trend():
    return jsonify(db.trend_data(
        subject_id=request.args.get('subject_id', type=int),
        days=request.args.get('days', 30, type=int)
    ))

@app.route('/api/analytics/priority', methods=['GET'])
def api_priority():
    subject_id = request.args.get('subject_id', type=int)
    rows = [kp for kp in db.weak_analysis(subject_id=subject_id, top_n=10) if kp.get('question_count')]
    return jsonify(report_export.priority_rows(rows))

@app.route('/api/reports/summary', methods=['GET'])
def api_report_summary():
    data = report_export.collect_report(request.args.get('subject_id', type=int))
    return jsonify({'subject_id': data['subject_id'], 'totals': {**data['totals'], 'review_plans': data['totals']['plans']},
                    'weak_points': data['weak'], 'priority': data['priority'], 'trend': data['trend']})

@app.route('/api/reports/export/word', methods=['GET'])
def api_export_report_word():
    subject_id = request.args.get('subject_id', type=int)
    data = report_export.collect_report(subject_id)
    buffer = report_export.build_word(data)
    return send_file(
        buffer,
        mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        as_attachment=True,
        download_name='wrongbook_report.docx'
    )

@app.route('/api/reports/export/pdf', methods=['GET'])
def api_export_report_pdf():
    subject_id = request.args.get('subject_id', type=int)
    data = report_export.collect_report(subject_id)
    buffer = report_export.build_pdf(data)
    return send_file(
        buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name='wrongbook_report.pdf'
    )

# subjects
@app.route('/api/subjects', methods=['GET'])
def api_subjects():
    return jsonify(db.list_subjects())

@app.route('/api/subjects', methods=['POST'])
def api_add_subject():
    body = request.get_json(force=True, silent=True) or {}
    return jsonify(db.add_subject(body.get('name', ''), body.get('icon', '')))

@app.route('/api/subjects/<int:sid>', methods=['DELETE'])
def api_del_subject(sid):
    db.delete_subject(sid)
    return jsonify({'ok': True})

# knowledge points
@app.route('/api/knowledge_points', methods=['GET'])
def api_kps():
    subject_id = request.args.get('subject_id', type=int)
    return jsonify(db.list_kps(subject_id))

@app.route('/api/knowledge_points', methods=['POST'])
def api_add_kp():
    body = request.get_json(force=True, silent=True) or {}
    return jsonify(db.add_kp(
        body.get('subject_id'),
        body.get('name'),
        body.get('parent_id'),
        body.get('level', 0),
        body.get('description', '')
    ))

@app.route('/api/knowledge_points/<int:kid>', methods=['DELETE'])
def api_del_kp(kid):
    db.delete_kp(kid)
    return jsonify({'ok': True})

@app.route('/api/knowledge_points/<int:kid>/description', methods=['POST'])
def api_update_kp_description(kid):
    body = request.get_json(force=True, silent=True) or {}
    db.update_kp_description(kid, body.get('description', ''))
    return jsonify({'ok': True})

@app.route('/api/knowledge_points/<int:kid>/resources', methods=['GET'])
def api_list_resources(kid):
    return jsonify(db.list_learning_resources(kid))

@app.route('/api/knowledge_points/<int:kid>/resources', methods=['POST'])
def api_add_resource(kid):
    body = request.get_json(force=True, silent=True) or {}
    return jsonify(db.add_learning_resource(kid, body))

@app.route('/api/resources/<int:rid>', methods=['POST'])
def api_update_resource(rid):
    body = request.get_json(force=True, silent=True) or {}
    result = db.update_learning_resource(rid, body)
    if not result:
        return jsonify({'error': '资源不存在'}), 404
    return jsonify({'ok': True, 'resource': result})

@app.route('/api/resources/<int:rid>', methods=['DELETE'])
def api_delete_resource(rid):
    db.delete_learning_resource(rid)
    return jsonify({'ok': True})

@app.route('/api/upload_attachment', methods=['POST'])
def api_upload_attachment():
    if 'file' not in request.files:
        return jsonify({'error': '没有文件'}), 400
    file = request.files['file']
    if not file or not file.filename:
        return jsonify({'error': '没有文件'}), 400
    ext, error = validate_upload(file, ATTACHMENT_EXTS, '附件只支持图片、PDF 或 Word 文档')
    if error:
        return jsonify({'error': error}), 400
    if ext in IMAGE_EXTS:
        try:
            _info, _path, url = _normalize_uploaded_image(file, 'attach')
        except image_utils.ImageValidationError as exc:
            return jsonify({'error': str(exc)}), 400
        return jsonify({'url': url, 'filename': os.path.basename(url)})
    _path, url = _store_upload(file, ext, 'attach')
    return jsonify({'url': url, 'filename': file.filename})

# questions
@app.route('/api/questions', methods=['GET'])
def api_questions():
    return jsonify(db.list_questions(
        subject_id=request.args.get('subject_id', type=int),
        status=request.args.get('status', type=int),
        kp_id=request.args.get('kp_id', type=int)
    ))

@app.route('/api/questions/page', methods=['GET'])
def api_questions_page():
    page = max(request.args.get('page', 1, type=int), 1)
    page_size = min(max(request.args.get('page_size', 20, type=int), 1), 100)
    subject_id = request.args.get('subject_id', type=int)
    status = request.args.get('status', type=int)
    kp_id = request.args.get('kp_id', type=int)
    keyword = request.args.get('keyword', '').strip()
    total = db.count_questions(subject_id=subject_id, status=status, kp_id=kp_id, keyword=keyword)
    items = db.list_questions(
        subject_id=subject_id,
        status=status,
        kp_id=kp_id,
        keyword=keyword,
        limit=page_size,
        offset=(page - 1) * page_size
    )
    return jsonify({
        'items': items,
        'total': total,
        'page': page,
        'page_size': page_size,
        'pages': max((total + page_size - 1) // page_size, 1)
    })

@app.route('/api/questions', methods=['POST'])
def api_add_question():
    body = request.get_json(force=True, silent=True) or {}
    return jsonify(db.add_question(body))

@app.route('/api/questions/check_duplicate', methods=['POST'])
def api_check_duplicate():
    body = request.get_json(force=True, silent=True) or {}
    return jsonify({'matches': db.similar_questions(
        body.get('title_text', ''), body.get('subject_id'), body.get('exclude_id'))})

@app.route('/api/questions/<int:qid>', methods=['GET'])
def api_get_question(qid):
    q = db.get_question(qid)
    if not q:
        return jsonify({'error': 'not found'}), 404
    return jsonify(q)

@app.route('/api/questions/<int:qid>', methods=['PUT'])
def api_update_question(qid):
    body = request.get_json(force=True, silent=True) or {}
    q = db.update_question(qid, body)
    if not q:
        return jsonify({'error': 'not found'}), 404
    return jsonify(q)

@app.route('/api/questions/<int:qid>', methods=['DELETE'])
def api_del_question(qid):
    db.delete_question(qid)
    return jsonify({'ok': True})

@app.route('/api/questions/trash', methods=['GET'])
def api_trash_questions():
    return jsonify(db.list_trash_questions())

@app.route('/api/questions/batch', methods=['POST'])
def api_batch_questions():
    body = request.get_json(force=True, silent=True) or {}
    action = body.get('action')
    ids = [int(i) for i in (body.get('ids') or [])]
    if not ids:
        return jsonify({'error': '请先选择错题'}), 400
    if action == 'delete':
        for qid in ids:
            db.delete_question(qid)
        return jsonify({'ok': True, 'count': len(ids)})
    if action == 'status':
        status = int(body.get('status', 0))
        for qid in ids:
            db.update_question(qid, {'status': status})
        return jsonify({'ok': True, 'count': len(ids)})
    if action == 'bind_kp':
        kp_ids = [int(i) for i in (body.get('kp_ids') or [])]
        if not kp_ids:
            return jsonify({'error': '请选择知识点'}), 400
        kp_map = {kp['id']: kp for kp in db.list_kps()}
        linked = 0
        for qid in ids:
            q = db.get_question(qid)
            if not q:
                continue
            points = list(q.get('knowledge_points') or [])
            have = {p['id'] for p in points}
            for kid in kp_ids:
                if kid in have or kid not in kp_map:
                    continue
                kp = kp_map[kid]
                points.append({
                    'id': kp['id'],
                    'name': kp['name'],
                    'confidence': 1,
                    'is_auto': 0
                })
            db.update_question(qid, {'knowledge_points': points})
            linked += 1
        return jsonify({'ok': True, 'count': linked})
    return jsonify({'error': '不支持的操作'}), 400

@app.route('/api/questions/<int:qid>/restore', methods=['POST'])
def api_restore_question(qid):
    db.restore_question(qid)
    return jsonify({'ok': True})

@app.route('/api/questions/<int:qid>/purge', methods=['DELETE'])
def api_purge_question(qid):
    db.purge_question(qid)
    return jsonify({'ok': True})

@app.route('/api/questions/<int:qid>/recommend_kp', methods=['POST'])
def api_recommend_kp(qid):
    q = db.get_question(qid)
    if not q:
        return jsonify({'error': 'not found'}), 404
    text = extract_text_for_ai(q)
    result = ai_recommend(text, q['subject_id'])
    auto = [r for r in result if r.get('decision') == 'auto']
    pending = [r for r in result if r.get('decision') == 'pending']
    existing = list(q.get('knowledge_points') or [])
    have = {kp['id'] for kp in existing}
    for rec in auto:
        if rec['id'] in have:
            continue
        existing.append({
            'id': rec['id'],
            'name': rec['name'],
            'confidence': rec['confidence'],
            'is_auto': 1
        })
        have.add(rec['id'])
    if auto:
        db.update_question(qid, {'knowledge_points': existing})
    return jsonify({
        'recommendations': result,
        'auto_bound': auto,
        'pending': pending
    })

@app.route('/api/questions/<int:qid>/confirm_kp', methods=['POST'])
def api_confirm_kp(qid):
    q = db.get_question(qid)
    if not q:
        return jsonify({'error': 'not found'}), 404
    body = request.get_json(force=True, silent=True) or {}
    kp_ids = [int(i) for i in (body.get('kp_ids') or [])]
    points = list(q.get('knowledge_points') or [])
    have = {kp['id'] for kp in points}
    kp_map = {kp['id']: kp for kp in db.list_kps(q['subject_id'])}
    added = []
    for kid in kp_ids:
        if kid in have or kid not in kp_map:
            continue
        kp = kp_map[kid]
        points.append({
            'id': kp['id'],
            'name': kp['name'],
            'confidence': 1,
            'is_auto': 0
        })
        have.add(kid)
        added.append(kp)
        db.add_kp_feedback(qid, kid, 'confirm')
    if added:
        db.update_question(qid, {'knowledge_points': points})
    return jsonify({'ok': True, 'added': added})

@app.route('/api/questions/<int:qid>/kp_feedback', methods=['POST'])
def api_kp_feedback(qid):
    body = request.get_json(force=True, silent=True) or {}
    kp_id = body.get('kp_id')
    action = body.get('action')
    if not kp_id or action not in ('confirm', 'remove'):
        return jsonify({'error': '参数错误'}), 400
    db.add_kp_feedback(qid, int(kp_id), action)
    return jsonify({'ok': True})

def trace_point_details(question, item):
    """模型只提出判断；原文证据和资料来源均由本地数据核对。"""
    name = str(item.get('name') or '').strip()[:100]
    point = next((point for point in db.list_kps(question['subject_id'])
                  if point['subject_id'] == question['subject_id'] and point['name'] == name), None)
    evidence = str(item.get('evidence') or '').strip()
    fields = ('title_text', 'user_answer', 'correct_answer', 'analysis', 'mistake_reason')
    matches = [field for field in fields if evidence and evidence in (question.get(field) or '')]
    verified = bool(matches)
    source_field = matches[0] if len(matches) == 1 else 'input'
    sources = []
    if point:
        for resource in db.list_learning_resources(point['id']):
            source = {key: resource.get(key, '') for key in ('title', 'page', 'content')}
            # 只展示已保存的资料；拒绝把 javascript: 等链接交给页面执行。
            url = resource.get('url') or ''
            source['url'] = url if urlsplit(url).scheme.lower() in ('http', 'https') else ''
            attachment = resource.get('attachment') or ''
            source['attachment'] = attachment if attachment.startswith('/uploads/') else ''
            sources.append(source)
    try:
        confidence = float(item.get('confidence') or 0)
        confidence = confidence if 0 <= confidence <= 1 else 0
    except (TypeError, ValueError):
        confidence = 0
    return {'name': name, 'reason': str(item.get('reason') or ''), 'confidence': confidence,
            'evidence': evidence if verified else '', 'evidence_verified': verified,
            'evidence_source': source_field if verified else None,
            'exists': bool(point), 'knowledge_point_id': point['id'] if point else None,
            'sources': sources, 'knowledge_note': point['description'] if point else ''}


@app.route('/api/questions/<int:qid>/trace/sources', methods=['GET'])
def api_trace_sources(qid):
    question = db.get_question(qid)
    if not question:
        return jsonify({'error': '错题不存在'}), 404
    return jsonify(trace_point_details(question, {'name': request.args.get('name', '')}))


@app.route('/api/questions/<int:qid>/trace', methods=['POST'])
def api_question_trace(qid):
    q = db.get_question(qid)
    if not q:
        return jsonify({'error': '错题不存在'}), 404
    if not db.get_setting('llm_api_key', ''):
        return jsonify({'error': '未配置大模型 API Key，请先在右上角「大模型配置」填写'}), 400
    prompt = f'''请对下面这道错题做知识溯源，只返回 JSON，格式：
{{
  "symptom": "错误表象，简短描述学生错在哪里",
  "direct_points": [{{"name": "直接考查的知识点名称", "confidence": 0.9, "reason": "判断依据", "evidence": "从下方题目或作答中逐字摘取的相关原文"}}],
  "prerequisite_points": [{{"name": "前置知识点名称", "confidence": 0.8, "reason": "判断依据", "evidence": "从下方题目或作答中逐字摘取的相关原文"}}],
  "root_cause": "最可能的根本原因",
  "path": ["错误表象", "直接知识点", "前置知识点", "根本原因"]
}}
直接知识点最多 3 个，前置知识点最多 3 个。
name 必须是精简的知识点名称，控制在 12 个字以内，只写名称本身，不要写解释。
详细解释、公式、判断依据全部写在 reason 里，后续会展示在知识点详情中。
evidence 必须是下方输入中实际存在的连续原文，不要改写；没有证据则填空字符串。
所有错因均以可能性表述。没有学生作答时只解释可能考查的知识点，symptom、root_cause 和 path 留空。
不要编造教材页码、网址或学习资料来源，学习资料由系统本地知识库提供。
题目：{q['title_text']}
正确答案：{q.get('correct_answer') or '未填写'}
学生答案：{q.get('user_answer') or '未填写'}
解析：{q.get('analysis') or '无'}
错因：{q.get('mistake_reason') or '无'}''' + MATH_STYLE
    try:
        parsed = json.loads(call_llm(prompt, json_mode=True))
        if not isinstance(parsed, dict):
            raise ValueError('模型返回的溯源格式不正确')
        for field in ('symptom', 'root_cause'):
            parsed[field] = str(parsed.get(field) or '')
        path = parsed.get('path') or []
        if not isinstance(path, list):
            raise ValueError('模型返回的溯源路径格式不正确')
        parsed['path'] = [str(step) for step in path]
        for group in ('direct_points', 'prerequisite_points'):
            items = parsed.get(group) or []
            if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
                raise ValueError('模型返回的知识点格式不正确')
            parsed[group] = [trace_point_details(q, item) for item in items[:3] if item.get('name')]
    except Exception as e:
        logger.warning('知识溯源调用失败: %s', e)
        return jsonify({'error': f'溯源失败：{e}'}), 500
    parsed['has_answer'] = bool((q.get('user_answer') or '').strip())
    if not any(p['evidence_source'] == 'user_answer' for group in ('direct_points', 'prerequisite_points')
               for p in parsed[group]):
        parsed.update(symptom='', root_cause='', path=[])
    trace = db.add_trace(qid, json.dumps(parsed, ensure_ascii=False))
    parsed['trace_id'] = trace['id']
    parsed['question_id'] = qid
    return jsonify(parsed)

@app.route('/api/questions/<int:qid>/trace/confirm', methods=['POST'])
def api_question_trace_confirm(qid):
    q = db.get_question(qid)
    if not q:
        return jsonify({'error': '错题不存在'}), 404
    body = request.get_json(force=True, silent=True) or {}
    points = body.get('points') or []
    if not isinstance(points, list) or not 1 <= len(points) <= 6 or any(
        not isinstance(item, dict) or not isinstance(item.get('name'), str)
        or not item['name'].strip() or len(item['name'].strip()) > 100 for item in points
    ):
        return jsonify({'error': '请选择 1–6 个名称有效的知识点'}), 400
    if not q['subject_id']:
        return jsonify({'error': '请先为错题选择学科，再确认知识点'}), 400
    links = list(q.get('knowledge_points') or [])
    linked_ids = {point['id'] for point in links}
    nodes = [{
        'id': 'question',
        'type': 'question',
        'label': '这道错题',
        'detail': q['title_text']
    }]
    edges = []
    if body.get('symptom'):
        nodes.append({'id': 'symptom', 'type': 'symptom', 'label': 'AI 推测的错误步骤', 'detail': body['symptom']})
        edges.append({'from': 'question', 'to': 'symptom'})
    last_direct_ids = []
    for idx, item in enumerate(points):
        detail = trace_point_details(q, item)
        name = detail['name']
        kid = detail['knowledge_point_id']
        if not kid:
            kid = db.add_kp(q['subject_id'], name, description=detail['reason'])['id']
        if kid not in linked_ids:
            links.append({'id': kid, 'confidence': detail['confidence'], 'is_auto': False})
            linked_ids.add(kid)
            db.add_kp_feedback(qid, kid, 'confirm')
        node_id = f"point-{idx}"
        is_prerequisite = item.get('group') == 'prerequisite_points'
        nodes.append({
            'id': node_id,
            'type': 'prerequisite' if is_prerequisite else 'direct',
            'label': name,
            'detail': item.get('reason') or '',
            'confidence': detail['confidence'], 'evidence': detail['evidence'],
            'sources': detail['sources'], 'knowledge_point_id': kid
        })
        edges.append({'from': 'symptom' if body.get('symptom') else 'question', 'to': node_id})
        if not is_prerequisite:
            last_direct_ids.append(node_id)
    if body.get('root_cause'):
        nodes.append({'id': 'root-cause', 'type': 'root', 'label': '可能的根因', 'detail': body['root_cause']})
        for node_id in (last_direct_ids or ['symptom' if body.get('symptom') else 'question']):
            edges.append({'from': node_id, 'to': 'root-cause'})
    map_data = {
        'question_id': qid,
        'question_text': q['title_text'],
        'nodes': nodes,
        'edges': edges
    }
    db.update_question(qid, {'knowledge_points': links})
    saved = db.save_mind_map(qid, json.dumps(map_data, ensure_ascii=False))
    return jsonify({'ok': True, 'mindmap': map_data, 'saved': saved})

@app.route('/api/questions/<int:qid>/mindmap', methods=['GET'])
def api_get_mindmap(qid):
    saved = db.get_mind_map(qid)
    if not saved:
        return jsonify({'mindmap': None})
    return jsonify({'mindmap': json.loads(saved['data']), 'updated_at': saved['updated_at']})

@app.route('/api/questions/<int:qid>/mindmap', methods=['POST'])
def api_save_mindmap(qid):
    body = request.get_json(force=True, silent=True) or {}
    map_data = body.get('mindmap')
    if not map_data:
        return jsonify({'error': '导图内容为空'}), 400
    saved = db.save_mind_map(qid, json.dumps(map_data, ensure_ascii=False))
    return jsonify({'ok': True, 'saved': saved})

@app.route('/api/questions/<int:qid>/traces', methods=['GET'])
def api_question_traces(qid):
    return jsonify(db.list_traces(qid))

@app.route('/api/questions/<int:qid>/review', methods=['POST'])
def api_review(qid):
    body = request.get_json(force=True, silent=True) or {}
    if not db.add_review(qid, body.get('result', 0), body.get('note', ''), body.get('attempt_text'), body.get('plan_id')):
        return jsonify({'error': '错题不存在'}), 404
    return jsonify({'ok': True, 'history': db.question_review_history(qid)})


@app.route('/api/questions/<int:qid>/reviews', methods=['GET'])
def api_review_history(qid):
    history = db.question_review_history(qid)
    if history is None:
        return jsonify({'error': '错题不存在'}), 404
    return jsonify(history)

# weak analysis
@app.route('/api/weak_points', methods=['GET'])
def api_weak():
    return jsonify(db.weak_analysis(
        subject_id=request.args.get('subject_id', type=int),
        top_n=request.args.get('top_n', 10, type=int)
    ))

@app.route('/api/review/today', methods=['GET'])
def api_review_today():
    subject_id = request.args.get('subject_id', type=int)
    all_kps = db.kp_tree(subject_id) if subject_id else []
    recommendations = [
        kp for kp in db.weak_analysis(subject_id=subject_id, top_n=10)
        if (kp.get('question_count') or 0) > 0
    ][:5]
    if recommendations:
        names = '、'.join(
            f"{kp['name']}（错题 {kp['question_count']} 道，薄弱指数 {kp['weak_index']}）"
            for kp in recommendations[:3]
        )
        local_advice = f"今日建议优先复习：{names}。先从错题最多的知识点开始，做完后标记掌握情况。"
    else:
        local_advice = '当前学科还没有错题，先录入或导入错题，系统就会给出今日复习建议。'
    advice = local_advice
    if recommendations and db.get_setting('llm_api_key', ''):
        try:
            advice = call_llm(
                f'你是错题复习助手。根据这些薄弱知识点给出今天 3 条简短复习建议，每条不超过 30 字：\n{names}'
            ).strip() or local_advice
        except Exception as e:
            logger.warning('复习建议 AI 生成失败，使用本地建议: %s', e)
            advice = local_advice
    return jsonify({
        'advice': advice,
        'recommendations': recommendations,
        'knowledge_points': all_kps
    })

@app.route('/api/review/plans', methods=['GET'])
def api_review_plans():
    return jsonify({'plans': db.list_review_plans(), 'counts': db.review_plan_counts()})

@app.route('/api/review/plans', methods=['POST'])
def api_add_review_plan():
    body = request.get_json(force=True, silent=True) or {}
    if not body.get('question_id') or not body.get('plan_date'):
        return jsonify({'error': '请选择错题和复习日期'}), 400
    return jsonify(db.add_review_plan(
        int(body['question_id']),
        body['plan_date'],
        body.get('note', '')
    ))

@app.route('/api/review/plans/generate', methods=['POST'])
def api_generate_review_plans():
    body = request.get_json(force=True, silent=True) or {}
    created = db.generate_today_plans(subject_id=body.get('subject_id'), limit=int(body.get('limit') or 10))
    return jsonify({'ok': True, 'created': len(created), 'plans': created})

@app.route('/api/review/plans/<int:pid>/complete', methods=['POST'])
def api_complete_review_plan(pid):
    body = request.get_json(force=True, silent=True) or {}
    ok = db.complete_review_plan(pid, int(body.get('result', 1)), body.get('note', ''))
    if not ok:
        return jsonify({'error': '计划不存在'}), 404
    return jsonify({'ok': True})

@app.route('/api/review/plans/<int:pid>', methods=['DELETE'])
def api_delete_review_plan(pid):
    db.delete_review_plan(pid)
    return jsonify({'ok': True})

@app.route('/api/review/plans/export.ics', methods=['GET'])
def api_export_review_ics():
    plans = [p for p in db.list_review_plans() if p.get('status') == 'pending']
    lines = [
        'BEGIN:VCALENDAR',
        'VERSION:2.0',
        'PRODID:-//Wrongbook//Review Plans//CN',
        'CALSCALE:GREGORIAN',
        'METHOD:PUBLISH',
        'X-WR-CALNAME:错题本复习计划'
    ]
    for plan in plans:
        date_value = (plan.get('plan_date') or '').replace('-', '')
        if not date_value:
            continue
        summary = '复习错题：' + (plan.get('question_text') or '')
        description = plan.get('note') or '错题本复习计划'
        lines.extend([
            'BEGIN:VEVENT',
            f'UID:wrongbook-plan-{plan["id"]}@localhost',
            f'DTSTART;VALUE=DATE:{date_value}',
            f'SUMMARY:{summary}',
            f'DESCRIPTION:{description}',
            'BEGIN:VALARM',
            'TRIGGER:-PT30M',
            'ACTION:DISPLAY',
            f'DESCRIPTION:{summary}',
            'END:VALARM',
            'END:VEVENT'
        ])
    lines.append('END:VCALENDAR')
    content = '\r\n'.join(lines) + '\r\n'
    return send_file(
        io.BytesIO(content.encode('utf-8')),
        mimetype='text/calendar; charset=utf-8',
        as_attachment=True,
        download_name='wrongbook_review_plans.ics'
    )

@app.route('/api/kp_tree', methods=['GET'])
def api_kp_tree():
    subject_id = request.args.get('subject_id', type=int)
    if not subject_id:
        return jsonify({'error': 'subject_id required'}), 400
    return jsonify(db.kp_tree(subject_id))

# settings
@app.route('/api/settings', methods=['GET'])
def api_get_settings():
    return jsonify({
        'llm_api_key': db.get_setting('llm_api_key', ''),
        'llm_model': db.get_setting('llm_model', 'deepseek-chat'),
        'ocr_enabled': db.get_setting('ocr_enabled', 'true'),
        'ocr_lang': db.get_setting('ocr_lang', 'ch'),
        'ocr_use_orientation': db.get_setting('ocr_use_orientation', 'true'),
        'ocr_confidence_threshold': db.get_setting('ocr_confidence_threshold', '0.5'),
        'kp_auto_threshold': db.get_setting('kp_auto_threshold', '0.8'),
        'kp_pending_threshold': db.get_setting('kp_pending_threshold', '0.5'),
        'reminder_enabled': db.get_setting('reminder_enabled', 'false'),
        'reminder_time': db.get_setting('reminder_time', '20:00')
    })

SETTING_KEYS = {
    'llm_api_key', 'llm_model', 'ocr_enabled', 'ocr_lang', 'ocr_use_orientation',
    'ocr_confidence_threshold', 'kp_auto_threshold', 'kp_pending_threshold',
    'reminder_enabled', 'reminder_time',
}

@app.route('/api/settings', methods=['POST'])
def api_save_settings():
    body = request.get_json(force=True, silent=True) or {}
    for k, v in body.items():
        if k not in SETTING_KEYS:
            continue  # 忽略未知键，避免任意键写入
        db.set_setting(k, str(v))
    return jsonify({'ok': True})

# ---------- backup ----------
def backup_upload_fields(data):
    for table, field in (('questions', 'title_image'), ('learning_resources', 'attachment')):
        for row in data.get(table, []):
            if isinstance(row, dict) and isinstance(row.get(field), str) and row[field].startswith('/uploads/'):
                yield row, field
    # 多图字段以 JSON 数组存储；用列表对象 + 下标作为可赋值的行/字段对，
    # 调用方仍然只需读写 row[field]。
    for row in data.get('questions', []):
        if not isinstance(row, dict):
            continue
        for field in ('title_images', 'answer_images', 'analysis_images'):
            value = row.get(field)
            if isinstance(value, str):
                try:
                    value = json.loads(value)
                except (TypeError, ValueError):
                    value = []
                row[field] = value
            if not isinstance(value, list):
                continue
            for index, reference in enumerate(value):
                if isinstance(reference, str) and reference.startswith('/uploads/'):
                    yield value, index


def _backup_upload_content(reference, content, normalize_images=False):
    """校验备份归档中的附件；图片按需规范化，低分辨率/损坏图片拒绝导入。"""
    relative = backup_upload_relative_path(reference)
    extension = os.path.splitext(relative)[1].lower()
    if extension not in ATTACHMENT_EXTS or not _matches_signature(content[:16], extension):
        raise ValueError('备份附件类型或内容不正确')
    if extension in IMAGE_EXTS:
        try:
            info = image_utils.inspect_image(content)
        except image_utils.ImageValidationError as exc:
            raise ValueError(f'备份中的图片无效：{exc}') from exc
        if normalize_images and (max(info['width'], info['height']) > image_utils.MAX_STORED_SIDE
                                 or len(content) > image_utils.MAX_STORED_BYTES):
            try:
                normalized = image_utils.normalize_image(content)
            except image_utils.ImageValidationError as exc:
                raise ValueError(f'备份中的图片无效：{exc}') from exc
            return normalized['data'], normalized['ext']
        return content, extension
    return content, extension


def backup_upload_relative_path(reference):
    relative = urlsplit(reference).path[len('/uploads/'):]
    parts = relative.split('/')
    if len(parts) not in (1, 2) or any(not part or part in ('.', '..') or '\\' in part or ':' in part for part in parts):
        raise ValueError('备份包含不安全的附件路径')
    if len(parts) == 2 and not re.fullmatch(r'u\d+', parts[0]):
        raise ValueError('备份包含不安全的附件目录')
    return relative


def restore_package_uploads(data, archive):
    prepared = {}
    missing = set()
    for row, field in backup_upload_fields(data):
        reference = row[field]
        if reference in prepared or reference in missing:
            continue
        relative = backup_upload_relative_path(reference)
        archive_name = 'uploads/' + relative
        if archive_name not in archive.namelist():
            missing.add(reference)
            continue
        content, extension = _backup_upload_content(reference, archive.read(archive_name), normalize_images=True)
        prepared[reference] = (content, extension)
    # 不使用 extractall；只读取实际被引用的附件，生成新文件名，避免路径穿越和覆盖。
    mapping = {}
    from werkzeug.datastructures import FileStorage
    for reference, (content, extension) in prepared.items():
        upload = FileStorage(stream=io.BytesIO(content), filename='restore' + extension)
        _path, mapping[reference] = _store_upload(upload, extension, 'upload')
    for row, field in backup_upload_fields(data):
        if row[field] in mapping:
            row[field] = mapping[row[field]]
    return len(mapping), len(missing)


# 导入预览仅保留服务进程内 15 分钟；令牌绑定用户，附件在最终确认前不写磁盘。
_backup_import_previews = {}
_backup_import_lock = threading.Lock()
BACKUP_PREVIEW_TTL = 15 * 60


def _backup_preview_summary(data):
    fields = ('subjects', 'knowledge_points', 'questions', 'question_kp', 'review_logs',
              'review_plans', 'learning_resources', 'ai_materials', 'knowledge_traces',
              'mind_maps', 'kp_feedback', 'settings')
    for name in fields:
        if name in data and (not isinstance(data[name], list) or
                             any(not isinstance(row, dict) for row in data[name])):
            raise ValueError(f'备份中的「{name}」格式不正确')
    for name in ('subjects', 'knowledge_points', 'questions'):
        if any('id' not in row for row in data.get(name, [])):
            raise ValueError(f'备份中的「{name}」缺少记录编号')
    return {
        'subjects': len(data.get('subjects', [])),
        'knowledge_points': len(data.get('knowledge_points', [])),
        'questions': len(data.get('questions', [])),
        'review_logs': len(data.get('review_logs', [])),
        'review_plans': len(data.get('review_plans', [])),
        'learning_resources': len(data.get('learning_resources', [])),
        'ai_materials': len(data.get('ai_materials', [])),
    }


def _parse_backup_package(raw, uid):
    archive = None
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or len(names) > 10000:
                raise ValueError('数据包包含重复文件或文件数量过多')
            if sum(info.file_size for info in archive.infolist()) > MAX_UPLOAD_BYTES * 4:
                raise ValueError('数据包解压后体积过大')
            if 'data.json' in names:
                data = json.loads(archive.read('data.json').decode('utf-8'))
            elif 'data.db' in names:
                with tempfile.NamedTemporaryFile(prefix='wrongbook-import-', suffix='.db', delete=False) as tmp:
                    temp_path = tmp.name
                    tmp.write(archive.read('data.db'))
                try:
                    data = db.read_sqlite_export(temp_path, uid)
                finally:
                    try:
                        os.remove(temp_path)
                    except OSError:
                        pass
            else:
                raise ValueError('数据包内容不正确')
    elif raw[:16].startswith(b'SQLite format 3'):
        with tempfile.NamedTemporaryFile(prefix='wrongbook-import-', suffix='.db', delete=False) as tmp:
            temp_path = tmp.name
            tmp.write(raw)
        try:
            data = db.read_sqlite_export(temp_path, uid)
        finally:
            try:
                os.remove(temp_path)
            except OSError:
                pass
    else:
        data = json.loads(raw.decode('utf-8'))
    if not isinstance(data, dict):
        raise ValueError('备份内容必须是数据对象')
    # 只接受程序当前导出的数据表，避免对用户数据产生不透明影响。
    if not any(key in data for key in ('subjects', 'knowledge_points', 'questions')):
        raise ValueError('备份缺少可识别的数据表')
    _backup_preview_summary(data)
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            # 在预览中只验证附件并记录归档名，不解压、不落盘；确认后才生成新路径。
            for row, field in backup_upload_fields(data):
                relative = backup_upload_relative_path(row[field])
                archive_name = 'uploads/' + relative
                try:
                    info = archive.getinfo(archive_name)
                except KeyError:
                    continue
                if info.file_size > MAX_UPLOAD_BYTES:
                    raise ValueError('备份附件超过单文件大小限制')
                content = archive.read(archive_name)
                _backup_upload_content(row[field], content)
    return data


def _stage_backup_preview(uid, data, raw):
    token = uuid.uuid4().hex
    uploads = {}
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            archive_names = set(archive.namelist())
            for row, field in backup_upload_fields(data):
                reference = row[field]
                if reference in uploads:
                    continue
                archive_name = 'uploads/' + backup_upload_relative_path(reference)
                if archive_name in archive_names:
                    content = archive.read(archive_name)
                    uploads[reference] = content
                # 预览会暂存在服务进程内存，附件总量与单次上传上限一致，避免放大内存占用。
                if sum(len(content) for content in uploads.values()) > MAX_UPLOAD_BYTES:
                    raise ValueError('预览附件总量超过限制，请拆分备份包后重试')
    now = time.time()
    with _backup_import_lock:
        expired = [key for key, item in _backup_import_previews.items()
                   if item['expires_at'] <= now]
        for key in expired:
            del _backup_import_previews[key]
        if len(_backup_import_previews) >= 10:
            raise ValueError('当前待确认的恢复预览较多，请先确认或取消已有预览')
        _backup_import_previews[token] = {
            'user_id': uid, 'data': data, 'uploads': uploads,
            'expires_at': now + BACKUP_PREVIEW_TTL
        }
    return token, uploads


def _commit_staged_backup(token, uid):
    with _backup_import_lock:
        item = _backup_import_previews.pop(token, None)
    if not item or item['user_id'] != uid or item['expires_at'] <= time.time():
        raise ValueError('预览已过期或不属于当前账号，请重新选择备份')
    # 暂存对象不原位改写；事务失败时保留原始预览，用户可以再次确认。
    data = json.loads(json.dumps(item['data']))
    restored_uploads = missing_uploads = 0
    mapping = {}
    pending_files = []
    for row, field in backup_upload_fields(data):
        reference = row[field]
        content = item['uploads'].get(reference)
        if content is None:
            missing_uploads += 1
            continue
        if reference not in mapping:
            content, extension = _backup_upload_content(reference, content, normalize_images=True)
            filename = f"upload_{os.urandom(5).hex()}{extension}"
            mapping[reference] = f"/uploads/u{uid}/{filename}"
            pending_files.append((filename, content))
            restored_uploads += 1
    for row, field in backup_upload_fields(data):
        if row[field] in mapping:
            row[field] = mapping[row[field]]
    try:
        stats = db.import_user_data(uid, data)
    except Exception as exc:
        # 保留有效预览，且数据库事务已经回滚，用户可修复后再次提交。
        if isinstance(exc, (ValueError, TypeError, KeyError)):
            raise ValueError('备份数据结构不完整，未导入任何内容') from exc
        with _backup_import_lock:
            _backup_import_previews[token] = item
        raise
    target_dir = _user_upload_dir(uid)
    try:
        for filename, content in pending_files:
            target_path = os.path.join(target_dir, filename)
            with open(target_path, 'xb') as output:
                output.write(content)
    except OSError:
        logger.exception('备份数据已导入，但附件写入失败')
        stats['uploads'] = 0
        stats['missing_uploads'] += len(pending_files)
        # 清除刚刚写成功的部分文件，避免形成无法引用的孤儿附件。
        for filename, _content in pending_files:
            try:
                os.remove(os.path.join(target_dir, filename))
            except OSError:
                pass
    else:
        stats['uploads'] = restored_uploads
    stats['missing_uploads'] = stats.get('missing_uploads', 0) + missing_uploads
    return stats


@app.route('/api/backup/export', methods=['GET'])
def api_export_package():
    uid = session.get('user_id')
    data = db.export_user_data(uid)
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8')
    sqlite_path = db.export_user_sqlite(uid)
    try:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
            zf.writestr('data.json', payload)
            zf.write(sqlite_path, 'data.db')
            included = set()
            upload_root = os.path.realpath(UPLOAD_DIR)
            for row, field in backup_upload_fields(data):
                relative = backup_upload_relative_path(row[field])
                parts = relative.split('/')
                if len(parts) == 2 and parts[0] != f'u{uid}':
                    continue
                full_path = os.path.realpath(os.path.join(upload_root, relative))
                if not full_path.startswith(upload_root + os.sep) or not os.path.isfile(full_path):
                    continue
                archive_name = 'uploads/' + relative
                if archive_name not in included:
                    zf.write(full_path, archive_name)
                    included.add(archive_name)
        buffer.seek(0)
        return send_file(
            buffer,
            mimetype='application/zip',
            as_attachment=True,
            download_name='wrongbook_backup.zip'
        )
    finally:
        try:
            os.remove(sqlite_path)
        except OSError:
            pass

@app.route('/api/backup/import', methods=['POST'])
def api_import_package():
    uid = session.get('user_id')
    body = request.get_json(force=True, silent=True) if request.is_json else None
    if body and body.get('action') == 'confirm':
        try:
            stats = _commit_staged_backup(body.get('token', ''), uid)
            return jsonify({'ok': True, 'stats': stats})
        except ValueError as exc:
            return jsonify({'error': str(exc)}), 400
        except Exception:
            logger.exception('备份事务导入失败')
            return jsonify({'error': '导入失败，数据已回滚；请检查备份文件后重试'}), 400
    if 'file' not in request.files:
        return jsonify({'error': '请选择备份数据包'}), 400
    raw = request.files['file'].read()
    try:
        data = _parse_backup_package(raw, uid)
        token, uploads = _stage_backup_preview(uid, data, raw)
    except Exception as e:
        logger.warning('备份包解析失败: %s', e)
        return jsonify({'error': f'备份解析失败：{e}'}), 400
    summary = _backup_preview_summary(data)
    summary['uploads'] = len(uploads)
    available = set()
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            available = set(archive.namelist())
    seen_missing = set()
    for row, field in backup_upload_fields(data):
        reference = row[field]
        if 'uploads/' + backup_upload_relative_path(reference) not in available:
            seen_missing.add(reference)
    summary['missing_uploads'] = len(seen_missing)
    return jsonify({'ok': True, 'preview': True, 'token': token, 'summary': summary})

@app.route('/api/backup/export/json', methods=['GET'])
def api_export_json():
    uid = session.get('user_id')
    data = json.dumps(db.export_user_data(uid), ensure_ascii=False, indent=2)
    return send_file(
        io.BytesIO(data.encode('utf-8')),
        mimetype='application/json',
        as_attachment=True,
        download_name='wrongbook_backup.json'
    )

@app.route('/api/backup/export/sqlite', methods=['GET'])
def api_export_sqlite():
    uid = session.get('user_id')
    path = db.export_user_sqlite(uid)
    return send_file(path, as_attachment=True, download_name='wrongbook_backup.db')

@app.route('/api/backup/import/json', methods=['POST'])
def api_import_json():
    return api_import_package()

@app.route('/api/backup/import/sqlite', methods=['POST'])
def api_import_sqlite():
    return api_import_package()

# upload
@app.route('/api/upload_image', methods=['POST'])
def api_upload_image():
    if 'file' not in request.files:
        return jsonify({'error': 'no file'}), 400
    file = request.files['file']
    if not file or not file.filename:
        return jsonify({'error': 'no file'}), 400
    ext, error = validate_upload(
        file, IMAGE_EXTS, '只支持 jpg、jpeg、png、webp、bmp、gif 图片'
    )
    if error:
        return jsonify({'error': error}), 400
    try:
        info, _path, url = _normalize_uploaded_image(file, 'upload')
    except image_utils.ImageValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify({
        'url': url,
        'filename': os.path.basename(url),
        'width': info['width'],
        'height': info['height'],
        'resized': info['resized']
    })

# ---------- 孤儿图片清理 ----------
# 两步式：先扫描预览，用户确认后再提交要删的路径。
# 删除接口只接受扫描结果里的相对路径，并且服务端会重新校验一次，
# 防止前端传入构造路径删掉别的东西。
@app.route('/api/uploads/orphans', methods=['GET'])
def api_list_orphan_uploads():
    uid = session.get('user_id')
    orphans = db.list_orphan_uploads(user_id=uid)
    total = sum(o['size'] for o in orphans)
    return jsonify({
        'orphans': orphans,
        'count': len(orphans),
        'bytes': total,
        'readable_size': _human_size(total)
    })

@app.route('/api/uploads/orphans', methods=['POST'])
def api_delete_orphan_uploads():
    uid = session.get('user_id')
    body = request.get_json(force=True, silent=True) or {}
    paths = body.get('paths')
    if not isinstance(paths, list) or not paths:
        return jsonify({'error': '请先扫描并选择要清理的文件'}), 400
    # 单次上限，避免一个请求删掉海量文件导致长时间阻塞
    if len(paths) > 500:
        return jsonify({'error': '单次最多清理 500 个文件，请分批进行'}), 400
    deleted, skipped, freed = db.delete_orphan_uploads(paths, user_id=uid)
    logger.info('清理孤儿上传文件: 删除 %d 个, 跳过 %d 个, 释放 %d 字节',
                len(deleted), len(skipped), freed)
    return jsonify({
        'deleted': deleted,
        'skipped': skipped,
        'deleted_count': len(deleted),
        'skipped_count': len(skipped),
        'freed_bytes': freed,
        'readable_size': _human_size(freed)
    })

def _human_size(num):
    """把字节数转成便于阅读的单位。"""
    value = float(num or 0)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if value < 1024 or unit == 'GB':
            return f'{value:.1f} {unit}' if unit != 'B' else f'{int(value)} B'
        value /= 1024
    return f'{value:.1f} GB'

def ocr_image(image_path):
    with _ocr_lock:
        return _ocr_image_locked(image_path)


def _ocr_image_locked(image_path):
    ocr = get_ocr()
    # PaddleOCR 2.x 用 ocr()，3.x 用 predict()
    if hasattr(ocr, 'predict'):
        result = list(ocr.predict(image_path))
    else:
        result = ocr.ocr(image_path, cls=True)
    try:
        threshold = float(db.get_setting('ocr_confidence_threshold', '0.5') or 0.5)
    except (TypeError, ValueError):
        threshold = 0.5
    pairs = []

    def walk(node):
        if isinstance(node, (list, tuple)):
            if len(node) == 2 and isinstance(node[0], str) and isinstance(node[1], (int, float)):
                pairs.append((node[0], float(node[1])))
                return
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            if 'rec_texts' in node and 'rec_scores' in node:
                for text, score in zip(node.get('rec_texts') or [], node.get('rec_scores') or []):
                    pairs.append((str(text), float(score)))
                return
            if 'text' in node:
                pairs.append((str(node['text']), float(node.get('score', 1))))
                return
            for value in node.values():
                walk(value)

    walk(result)
    # 去重并保留顺序
    seen = set()
    unique = []
    for text, score in pairs:
        if score < threshold or not text:
            continue
        if text not in seen:
            seen.add(text)
            unique.append(text)
    return '\n'.join(unique)

@app.route('/api/ocr', methods=['POST'])
def api_ocr():
    if 'file' not in request.files:
        return jsonify({'error': 'no file'}), 400
    file = request.files['file']
    if not file or not file.filename:
        return jsonify({'error': 'no file'}), 400
    ext, error = validate_upload(
        file, IMAGE_EXTS, '只支持 jpg、jpeg、png、webp、bmp、gif 图片'
    )
    if error:
        return jsonify({'error': error}), 400
    if not ocr_enabled():
        # 前端会退回到 /api/upload_image，只保存图片不做识别
        return jsonify({'error': 'OCR 已在设置中关闭'}), 400
    if not PADDLE_AVAILABLE:
        return jsonify({'error': 'PaddleOCR not installed'}), 503
    try:
        _info, save_path, url = _normalize_uploaded_image(file, 'ocr')
    except image_utils.ImageValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    try:
        text = ocr_image(save_path)
        return jsonify({
            'text': text,
            'url': url
        })
    except Exception as e:
        logger.warning('OCR 识别失败，回退为仅保存图片: %s', e, exc_info=True)
        # 识别失败时删除半成品，由前端重新走 upload_image 保存
        try:
            os.remove(save_path)
        except OSError:
            pass
        return jsonify({'error': str(e)}), 500

def parse_verification_paper(file):
    ext = os.path.splitext(file.filename or '')[1].lower()
    if ext not in ('.pdf', '.docx', '.doc') or not _matches_signature(_file_head(file), ext):
        raise ValueError('请选择原始 PDF、DOCX 或 DOC 试卷')
    raw = file.read()
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, 'paper' + ext)
        with open(path, 'wb') as out:
            out.write(raw)
        parsed = document_parser.parse_document_file(
            path,
            ext,
            lambda info: '',
            ocr_fn=ocr_image,
            ocr_available=bool(ocr_enabled() and PADDLE_AVAILABLE)
        )
    return parsed['questions'], raw


def generate_verification_variant(q, profile, cause):
    profile = profile or {}
    region = '、'.join(part for part in (profile.get('province'), profile.get('city')) if part)
    stage_grade = ' '.join(part for part in (profile.get('stage'), profile.get('grade')) if part)
    if not stage_grade:
        stage_grade = '请根据原题自动判断合适的学段和年级'
    scope = profile.get('scope') or '请根据原题自动判断所需的已学范围和章节'
    exam = profile.get('exam') or '请根据原题自动判断合适的目标考试'
    difficulty = profile.get('difficulty') or '请参考原题难度自行判断'
    region_hint = (
        f'地区偏好（选填）：{region}。可结合该地区常见题型命题，但不要声称题目来自某份试卷。'
        if region else '未指定地区，请按全国通用学习情境命题。'
    )
    prompt = f"""围绕这条具体错因生成一道全新变式验证题：{cause}。
学科：{q['subject_name']}。{region_hint}
学段年级：{stage_grade}；已学范围：{scope}；目标考试：{exam}；原题难度：{difficulty}。
请先根据原题内容、错因和知识点自动判断适合的学段、年级、难度与范围，不要要求用户额外填写这些信息。
原题：{q['title_text']}。改变题境，不能只改数值。解题必须实际经过指定步骤。
不要引用或声称来自任何地区、年份或试卷。只输出 JSON：
{{"questions":[{{"question":"独立题干","answer":"参考答案","analysis":"实际使用该步骤的完整解析"}}]}}""" + MATH_STYLE
    try:
        item = json.loads(call_llm(prompt, json_mode=True))['questions'][0]
        values = verification.fields(item, 'question answer analysis')
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError('生成结果不完整，请重试') from exc
    return dict(title_text=values['question'], correct_answer=values['answer'], analysis=values['analysis'])


import verification
verification.register(app, parse_verification_paper, generate_verification_variant)

if __name__ == '__main__':
    db.init_db()
    port = int(os.environ.get('PORT', 5000))
    if os.environ.get('WRONGBOOK_URLS_SHOWN') == '1':
        def omit_auto_detected_urls(record):
            # The launcher already printed the physical adapter URLs. Werkzeug
            # guesses from the default route, which may point to a VPN.
            message = record.getMessage()
            if '* Running on http://' in message:
                record.msg = '\n'.join(line for line in message.splitlines()
                                       if '* Running on http://' not in line)
                record.args = ()
            return bool(record.msg)

        logging.getLogger('werkzeug').addFilter(omit_auto_detected_urls)
    app.run(host='0.0.0.0', port=port, debug=False)
