"""Local, user-confirmed exam sources and one-step verification exercises."""
import io
import json
import re
import unicodedata
from datetime import date
from difflib import SequenceMatcher

from flask import jsonify, request, send_file
from db import VerificationPaper as Paper, VerificationAttempt as Attempt
from sqlalchemy.exc import IntegrityError

import db


def fields(data, keys):
    values = {k: str(data.get(k) or '').strip() for k in keys.split()}
    if not all(values.values()):
        raise ValueError('请完整填写选题条件、出处和解题步骤。')
    return values


def normalized(text):
    return re.sub(r'[\s，。；,;：:]+', '', unicodedata.normalize('NFKC', text)).replace('−', '-')


def similar(a, b):
    a, b = normalized(a), normalized(b)
    skeleton = lambda value: re.sub(r'\d+(?:\.\d+)?', '#', value)
    return skeleton(a) == skeleton(b) or SequenceMatcher(None, a, b, autojunk=False).ratio() >= .88


def negative_division(text):
    return ('负' in text and ('除' in text or '乘' in text)
            and any(word in text for word in ('方向','变号','反向','反转','反号')))


def verifies_step(cause, item):
    if negative_division(cause):
        # Require a genuine inequality task and a worked reversal. A topic label
        # or an assertion that the exercise targets inequalities is insufficient.
        stem = normalized(item['title_text'])
        work = normalized(item['step'])
        return (negative_division(item['cause']) and negative_division(work)
                and any(op in stem for op in ('<','>','≤','≥','不等式','至少','至多'))
                and bool(re.search(r'[-负]\s*(?:\d|[a-zA-Z])|负数', stem)))
    return normalized(cause) == normalized(item['cause']) and bool(item['step'].strip())


def eligible_region(meta, profile, mode):
    province = str(profile.get('province') or '').strip()
    city = str(profile.get('city') or '').strip()
    # 地区是选填项：不填时不按地区限制。
    if not province and not city:
        return True
    for region in str(meta.get('regions') or '').split('、'):
        region = region.strip()
        if not region:
            continue
        if province:
            if region == province or region.startswith(province + '/'):
                if not city or region == province or region == province + '/' + city:
                    return True
                if mode == 'province' and meta.get('kind') == '模拟卷':
                    return True
        else:
            if region == city or region.endswith('/' + city):
                return True
    return False


def eligible(meta, item, p, cause, mode, year):
    exam_year = str(meta.get('year', ''))
    if not re.fullmatch(r'\d{4}', exam_year):
        return False
    age = year - int(exam_year)
    if not (0 <= age and (age <= 2 or mode == 'older')):
        return False
    if not eligible_region(meta, p, mode):
        return False
    # 学段/年级/考试目标/已学范围/难度也是选填：AI 会从原题自动判断，
    # 只有用户明确给出（旧版表单或已有试卷条件）时才用于本地筛选。
    for key in ('stage', 'grade', 'exam'):
        wanted = str(p.get(key) or '').strip()
        if wanted and str(meta.get(key) or '').strip() != wanted:
            return False
    wanted_scope = str(p.get('scope') or '').strip()
    if wanted_scope and str(item.get('scope') or '').strip() != wanted_scope:
        return False
    wanted_difficulty = str(p.get('difficulty') or '').strip()
    if wanted_difficulty and str(item.get('difficulty') or '').strip() != wanted_difficulty:
        return False
    return verifies_step(cause, item)


def register(app, parse_file, generate):
    @app.post('/api/verification/papers')
    def save_paper():
        uid = db.current_user_id()
        body = json.loads(request.form['data'])
        sid = body.get('subject_id')
        if not any(s['id'] == sid for s in db.list_subjects()):
            raise ValueError('请选择自己的学科')
        meta = fields(body, 'name year regions stage grade exam kind')
        if not body.get('checked') or not re.fullmatch(r'\d{4}', meta['year']) or not 1900 <= int(meta['year']) <= date.today().year:
            raise ValueError('请按已举行并发布的原卷核实年份和适用地区')
        if meta['kind'] not in ('校级试卷','模拟卷','正式考试真题'):
            raise ValueError('请选择试卷性质')
        file = request.files['file']
        original, raw = parse_file(file)
        items = []
        for item in body['items']:
            row = fields(item, 'title_text scope difficulty cause step answer locator')
            index = item['index']
            if type(index) is not int or not 0 <= index < len(original):
                raise ValueError('题目位置已变化，请重新导入')
            row['original'] = original[index]['title_text']
            row['label'] = '原卷试题' if row['title_text'] == row['original'] else '改编题'
            items.append(row)
        if not items:
            raise ValueError('请勾选至少一道题')
        with db.get_session() as s:
            s.add(Paper(user_id=uid, subject_id=sid, metadata_json=json.dumps(meta), filename=file.filename,
                        document=raw, items=json.dumps(items)))
            s.commit()
        return jsonify(saved=len(items))

    @app.get('/api/verification/papers/<int:pid>')
    def source(pid):
        with db.get_session() as s:
            paper = s.query(Paper).filter_by(id=pid,user_id=db.current_user_id()).first()
            if not paper:
                return '', 404
            return send_file(io.BytesIO(paper.document), download_name=paper.filename, as_attachment=True)

    def causes(q):
        saved = db.get_mind_map(q['id'])
        nodes = json.loads(saved['data']).get('nodes', []) if saved else []
        return list(dict.fromkeys(t.strip() for t in [q['mistake_reason']] +
                    [n.get('detail','') for n in nodes if n.get('type') in ('direct','prerequisite')] if t and t.strip()))

    @app.get('/api/questions/<int:qid>/verification')
    def context(qid):
        q = db.get_question(qid)
        if not q:
            return '', 404
        with db.get_session() as s:
            rows = s.query(Attempt).filter_by(user_id=db.current_user_id(),question_id=qid).filter(Attempt.result.isnot(None)).order_by(Attempt.id.desc())
            history = [dict(json.loads(r.exercise), result=r.result, attempt_text=r.answer) for r in rows]
        return jsonify(profile=json.loads(db.get_setting('verification_profile','{}')), causes=causes(q), history=history)

    @app.post('/api/questions/<int:qid>/verification')
    def recommend(qid):
        q = db.get_question(qid)
        if not q:
            return '', 404
        body = request.get_json()
        raw_profile = body.get('profile') or {}
        if not isinstance(raw_profile, dict):
            raise ValueError('选题条件格式不正确')
        # 省份/地市为可选地区偏好；学段、年级、考试目标、已学范围、难度均可留空，
        # 由 AI 根据原题自动判断，避免要求学生填写过多条件。
        p = {key: str(raw_profile.get(key) or '').strip()
             for key in ('province', 'city', 'stage', 'grade', 'exam', 'scope', 'difficulty')}
        cause = body.get('cause')
        if cause not in causes(q):
            raise ValueError('请先确认一条具体错因')
        mode = body.get('mode','local')
        if mode not in ('auto', 'local', 'province', 'older', 'ai'):
            raise ValueError('未知选题范围')
        db.set_setting('verification_profile', json.dumps({k: p[k] for k in ('province', 'city')}))
        uid = db.current_user_id()
        with db.get_session() as s:
            seen = [r[0] for r in s.query(Attempt.fingerprint).filter_by(user_id=uid)]
            seen += [r[0] for r in s.query(db.Question.title_text).filter_by(user_id=uid,subject_id=q['subject_id'])]
            candidates = []

            def add_generated():
                try:
                    generated = generate(q, p, cause)
                    if not verifies_step(cause, dict(generated, cause=cause, step=generated['analysis'])):
                        raise ValueError('生成题缺少验证该错因的关键步骤，请重试')
                except Exception as exc:
                    if mode == 'auto':
                        return str(exc)
                    raise
                candidates.append((0, dict(generated, label='AI 原创验证题', source='', url='')))
                return None

            if mode == 'ai':
                add_generated()
            else:
                papers = s.query(Paper.id,Paper.metadata_json,Paper.items).filter_by(user_id=uid,subject_id=q['subject_id'])
                for pid, metadata, items in papers:
                    meta = json.loads(metadata)
                    for item in json.loads(items):
                        local_mode = 'local' if mode == 'auto' else mode
                        if not eligible(meta, item, p, cause, local_mode, date.today().year):
                            continue
                        if any(similar(item['original'], x) for x in seen):
                            continue
                        citation = ' · '.join(meta[k] for k in ('name','year','regions','stage','grade','exam','kind'))
                        candidates.append((int(meta['year']),dict(title_text=item['title_text'],correct_answer=item['answer'],
                            analysis=item['step'],label=item['label'],source=citation+' · '+q['subject_name']+' · '+item['locator'],
                            exam_year=meta['year'], older=int(meta['year']) < date.today().year-2,
                            url=f'/api/verification/papers/{pid}')))
                # 默认的自动模式：本地没有可用来源时，直接把判断和出题交给 AI。
                if mode == 'auto' and not candidates:
                    error = add_generated()
                    if error:
                        return jsonify({'exercise': None,
                                        'message': f'本地题库暂未找到合适的验证题，AI 生成也暂不可用：{error}'})
            for _, item in sorted(candidates,key=lambda entry:-entry[0]):
                if any(similar(item['title_text'], x) for x in seen):
                    continue
                reason_parts = [f'核对步骤：{cause}']
                if p['scope']:
                    reason_parts.append(p['scope'])
                if p['difficulty']:
                    reason_parts.append(p['difficulty'])
                item.update(cause=cause, reason=' · '.join(reason_parts), mode=mode)
                row = Attempt(user_id=uid,question_id=qid,fingerprint=normalized(item['title_text']),exercise=json.dumps(item))
                s.add(row)
                try:
                    s.commit()
                except IntegrityError:
                    s.rollback()
                    continue
                return jsonify(exercise=dict(item,verification_id=row.id))
        return jsonify({'exercise': None})

    @app.post('/api/verification/<int:aid>/result')
    def finish(aid):
        body = request.get_json()
        result = body.get('result')
        if type(result) is not int or result not in (0,1):
            raise ValueError('请选择自评结果')
        with db.get_session() as s:
            query = s.query(Attempt).filter_by(id=aid,user_id=db.current_user_id())
            if not query.first():
                return '', 404
            query.filter(Attempt.result.is_(None)).update({Attempt.result:result,Attempt.answer:str(body.get('attempt_text') or '')})
            s.commit()
        return jsonify(ok=True)
