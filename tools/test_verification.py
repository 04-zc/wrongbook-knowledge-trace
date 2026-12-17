"""Fixed papers and a temporary SQLite account. Set PW_CORE to also run Edge."""
import io
import json
import os
import subprocess
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import docx
from werkzeug.serving import make_server
import test_audit as audit
eligible = audit.webapp.verification.eligible

CAUSE = '除以负数时漏变号'
PROFILE = dict(province='广东省',city='广州市',stage='初中',grade='九年级',exam='中考',scope='一元一次不等式',difficulty='基础')
META = dict(name='示例市级试卷',year='2025',regions='广东省/广州市',stage='初中',grade='九年级',exam='中考',kind='模拟卷')
ITEM = dict(title_text='如果 -4x ≥ 20，下列哪一侧的数轴满足条件？',answer='x ≤ -5，对应左侧。',step='两边除以负数 -4，不等号方向反转。',cause=CAUSE,scope=PROFILE['scope'],difficulty='基础',locator='第1题',index=0)


class VerificationTests(unittest.TestCase):
    setUp = audit.AuditTests.setUp
    tearDown = audit.AuditTests.tearDown

    def test_boundaries(self):
        def match(meta=None,item=None,mode='local'):
            return eligible(dict(META,**(meta or {})),dict(ITEM,**(item or {})),PROFILE,CAUSE,mode,2026)
        self.assertTrue(match())
        self.assertFalse(match(dict(year='不详')))
        self.assertFalse(match(dict(regions='适用地区待核实')))
        self.assertFalse(match(dict(year='2021',name='2026最新转载')))
        self.assertTrue(match(dict(year='2021'),mode='older'))
        self.assertFalse(match(dict(regions='广东省/深圳市')))
        self.assertTrue(match(dict(regions='广东省/深圳市'),mode='province'))
        self.assertFalse(match(dict(regions='广东省/深圳市',kind='正式考试真题'),mode='province'))
        self.assertTrue(match(dict(regions='广东省、湖南省')))
        self.assertFalse(match(dict(regions='江苏省、湖南省')))
        self.assertFalse(match(dict(grade='七年级')))
        self.assertFalse(match(item=dict(step='两边加 3，得到结果。')))
        self.assertFalse(match(item=dict(title_text='解不等式 2x > 6。')))
        self.assertFalse(match(item=dict(scope='二次函数'),mode='older'))

    def test_user_flow(self):
        api = self.client
        original = '/api/questions/'+str(self.question)
        api.post(original+'/trace/confirm',json={'points':[{'name':'一元一次不等式','reason':CAUSE}]})
        endpoint = original+'/verification'
        params = dict(profile=PROFILE,cause=CAUSE,mode='local')
        self.assertIsNone(api.post(endpoint,json=params).json['exercise'])
        doc = docx.Document()
        doc.add_paragraph('1. '+ITEM['title_text'])
        data = io.BytesIO()
        doc.save(data)
        raw = data.getvalue()
        paper = dict(META,subject_id=self.subject,checked=True,year=str(date.today().year),items=[ITEM])
        res = api.post('/api/verification/papers',data={'file':(io.BytesIO(raw),'fixture.docx'),'data':json.dumps(paper)})
        self.assertEqual(res.json,{'saved':1})
        if os.environ.get('PW_CORE'):
            server = make_server('127.0.0.1',0,audit.webapp.app,threaded=True)
            thread = threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                subprocess.run(['node',str(Path(__file__).with_name('test_verification_browser.js'))],
                    env=dict(os.environ,APP_URL=f'http://127.0.0.1:{server.server_port}'),check=True)
            finally:
                server.shutdown()
                thread.join()
            exercise = api.get(endpoint).json['history'][0]
        else:
            exercise = api.post(endpoint,json=params).json['exercise']
            aid = exercise['verification_id']
            for result in (1,0):
                api.post(f'/api/verification/{aid}/result',json=dict(result=result,attempt_text='向左'))
        self.assertEqual(exercise['label'],'原卷试题')
        self.assertEqual(api.get(exercise['url']).data,raw)
        history = api.get(endpoint).json['history']
        self.assertEqual(len(history),1)
        self.assertEqual(history[0]['result'],1)
        self.assertIsNone(api.post(endpoint,json=params).json['exercise'])
        # A changed question keeps its own wording and the original document.
        adapted = dict(ITEM, title_text='商店设置积分下限：-3x > 18 时，整数 x 最大是多少？')
        doc = docx.Document()
        doc.add_paragraph('1. 积分规则中 -3x > 18，请列出所有满足条件的数。')
        data = io.BytesIO()
        doc.save(data)
        paper.update(items=[adapted])
        api.post('/api/verification/papers',data={'file':(io.BytesIO(data.getvalue()),'adapted.docx'),'data':json.dumps(paper)})
        variant = api.post(endpoint,json=params).json['exercise']
        self.assertEqual(variant['label'],'改编题')
        self.assertEqual(api.get(variant['url']).data,data.getvalue())
        generated = dict(question='设 -a < 12，求 a 的最小整数值。',answer='-11',analysis='两边除以负数 -1，不等号方向反转。')
        with patch.object(audit.webapp,'call_llm',return_value=json.dumps({'questions':[generated]})):
            ai = api.post(endpoint,json=dict(params,mode='ai')).json['exercise']
            self.assertEqual((ai['label'],ai['url']),('AI 原创验证题',''))

    def test_optional_region_and_ai_inferred_auto_flow(self):
        # 不填学段/年级/考试目标/已学范围/难度，也不填地区，仍可选出验证题。
        empty_profile = dict(province='', city='')
        self.assertTrue(eligible(META, ITEM, empty_profile, CAUSE, 'local', 2026))
        self.assertTrue(eligible(META, ITEM, dict(province='广东省', city=''), CAUSE, 'local', 2026))
        api = self.client
        original = '/api/questions/' + str(self.question)
        api.post(original + '/trace/confirm', json={'points': [{'name': '一元一次不等式', 'reason': CAUSE}]})
        generated = dict(question='设 -a < 12，求 a 的最小整数值。', answer='-11',
                         analysis='两边除以负数 -1，不等号方向反转。')
        with patch.object(audit.webapp, 'call_llm', return_value=json.dumps({'questions': [generated]})):
            res = api.post(original + '/verification', json={
                'mode': 'auto', 'profile': empty_profile, 'cause': CAUSE})
        self.assertEqual(res.status_code, 200, res.get_json())
        exercise = res.get_json()['exercise']
        self.assertEqual((exercise['label'], exercise['url']), ('AI 原创验证题', ''))


if __name__ == '__main__':
    unittest.main()
