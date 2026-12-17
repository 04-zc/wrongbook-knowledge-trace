# -*- coding: utf-8 -*-
"""文档导入、多图字段与图片校验回归；全部使用临时数据库和上传目录。"""
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from PIL import Image
import pymupdf
import docx
from docx.shared import Inches

with patch.dict(sys.modules, {'paddleocr': None}):
    import app as webapp
import image_utils


def png_bytes(width=96, height=96, mode='RGB'):
    out = io.BytesIO()
    Image.new(mode, (width, height), 'white').save(out, 'PNG')
    return out.getvalue()


class DocumentImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.orig_engine = db.engine
        self.orig_session = db.SessionLocal
        self.orig_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp, 'test.db')
        db.engine = create_engine('sqlite:///' + db.DB_PATH)
        db.SessionLocal = sessionmaker(bind=db.engine)
        db.Base.metadata.create_all(db.engine)
        self.orig_uploads = webapp.UPLOAD_DIR
        webapp.UPLOAD_DIR = os.path.join(self.tmp, 'uploads')
        os.makedirs(webapp.UPLOAD_DIR)
        self.orig_db_uploads = db.UPLOAD_DIR
        db.UPLOAD_DIR = webapp.UPLOAD_DIR
        self.orig_paddle = webapp.PADDLE_AVAILABLE
        self.orig_ocr = webapp.ocr_image
        webapp.app.config.update(TESTING=True, CSRF_ENABLED=False)
        self.client = webapp.app.test_client()
        self.client.post('/api/auth/register', json={'username': 'tester', 'password': 'pass11'})
        db.set_current_user(1)
        self.subject = db.add_subject('数学')['id']

    def tearDown(self):
        webapp.PADDLE_AVAILABLE = self.orig_paddle
        webapp.ocr_image = self.orig_ocr
        webapp.UPLOAD_DIR = self.orig_uploads
        db.UPLOAD_DIR = self.orig_db_uploads
        db.engine.dispose()
        db.engine = self.orig_engine
        db.SessionLocal = self.orig_session
        db.DB_PATH = self.orig_path
        db.set_current_user(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def upload(self, raw, filename='image.png'):
        return self.client.post('/api/upload_image', data={'file': (io.BytesIO(raw), filename)},
                                content_type='multipart/form-data')

    def test_upload_validation_and_large_image_compression(self):
        r = self.upload(png_bytes(20, 20))
        self.assertEqual(r.status_code, 400)
        self.assertIn('分辨率', r.get_json()['error'])
        r = self.upload(b'\x89PNG\r\n\x1a\n' + b'\x00' * 16)
        self.assertEqual(r.status_code, 400)
        r = self.upload(png_bytes(64, 64))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()['url'].startswith('/uploads/u1/'))

        out = io.BytesIO()
        Image.new('RGB', (2400, 1200), (200, 80, 20)).save(out, 'JPEG')
        r = self.upload(out.getvalue(), 'big.jpg')
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertTrue(data['resized'])
        self.assertLessEqual(max(data['width'], data['height']), image_utils.MAX_STORED_SIDE)
        saved = self.client.get(data['url'])
        self.assertEqual(saved.status_code, 200)
        with Image.open(io.BytesIO(saved.data)) as image:
            self.assertLessEqual(max(image.size), image_utils.MAX_STORED_SIDE)

        alpha = io.BytesIO()
        Image.new('RGBA', (80, 80), (255, 0, 0, 128)).save(alpha, 'PNG')
        r = self.upload(alpha.getvalue())
        self.assertEqual(r.status_code, 200)

    def test_db_image_fields_limits_and_partial_update(self):
        question = db.add_question({
            'subject_id': self.subject,
            'title_text': '多图题',
            'title_images': ['/uploads/u1/a.png', '/uploads/u1/b.png', '/uploads/u1/c.png'],
            'answer_images': ['/uploads/u1/ans.png'],
            'analysis_images': ['/uploads/u1/ana.png'],
        })
        self.assertEqual(len(question['title_images']), 3)
        self.assertEqual(question['title_image'], '/uploads/u1/a.png')
        self.assertEqual(question['answer_images'], ['/uploads/u1/ans.png'])
        with self.assertRaises(ValueError):
            db.add_question({'subject_id': self.subject, 'title_text': '超限',
                             'title_images': ['/uploads/u1/%d.png' % i for i in range(4)]})
        updated = db.update_question(question['id'], {'title_text': '只改文本'})
        self.assertEqual(updated['title_images'], question['title_images'])
        self.assertEqual(updated['analysis_images'], ['/uploads/u1/ana.png'])
        updated = db.update_question(question['id'], {'title_image': '/uploads/u1/new.png'})
        self.assertEqual(updated['title_image'], '/uploads/u1/new.png')
        self.assertEqual(updated['title_images'], ['/uploads/u1/new.png'])
        legacy = db.add_question({'subject_id': self.subject, 'title_image': '/uploads/u1/legacy.png'})
        self.assertEqual(legacy['title_images'], ['/uploads/u1/legacy.png'])

    def test_split_questions_has_no_80_cap(self):
        text = '\n'.join('%d. 第%d题的题干' % (i, i) for i in range(1, 121))
        questions = webapp.split_questions(text)
        self.assertEqual(len(questions), 120)
        self.assertEqual(questions[-1]['title_text'], '第120题的题干')

    def _build_docx(self):
        document = docx.Document()
        document.add_paragraph('1．第一题题干')
        for _ in range(4):
            document.add_picture(io.BytesIO(png_bytes(80, 80)), width=Inches(0.5))
        document.add_paragraph('A．甲\tB．乙\tC．丙\tD．丁')
        document.add_paragraph('2．第二题题干')
        document.add_paragraph('A．是\tB．否')
        document.add_paragraph('参考答案与试题解析')
        document.add_paragraph('1．【答案】A')
        document.add_paragraph('【解析】第一题解析')
        document.add_picture(io.BytesIO(png_bytes(90, 90)), width=Inches(0.5))
        document.add_paragraph('2．【答案】B')
        document.add_paragraph('解：因为所以')
        path = os.path.join(self.tmp, 'paper.docx')
        document.save(path)
        return path

    def test_docx_import_options_answers_images_and_cap(self):
        path = self._build_docx()
        with open(path, 'rb') as source:
            r = self.client.post('/api/import/document', data={
                'file': (io.BytesIO(source.read()), 'paper.docx')
            }, content_type='multipart/form-data')
        self.assertEqual(r.status_code, 200, r.get_json())
        data = r.get_json()
        self.assertEqual(data['count'], 2)
        first, second = data['questions']
        self.assertEqual(len(first['title_images']), 3)
        self.assertTrue(first['title_images'][0].startswith('/uploads/u1/'))
        self.assertEqual(first['options'], ['A．甲', 'B．乙', 'C．丙', 'D．丁'])
        self.assertEqual(first['correct_answer'], 'A')
        self.assertEqual(first['analysis'], '第一题解析')
        self.assertEqual(len(first['analysis_images']), 1)
        self.assertEqual(first['answer_images'], [])
        self.assertEqual(second['correct_answer'], 'B')
        self.assertIn('解：因为所以', second['analysis'])
        self.assertTrue(any('最多保留' in notice for notice in data['notices']))
        # 多出的图片只提示、不落盘
        for url in first['title_images'] + first['analysis_images']:
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_pdf_ocr_has_no_ten_page_cap(self):
        doc = pymupdf.open()
        for _ in range(12):
            doc.new_page()
        path = os.path.join(self.tmp, 'scan.pdf')
        doc.save(path)
        doc.close()
        calls = []
        def fake_ocr(image_path):
            calls.append(image_path)
            return '%d. 识别出的第%d题' % (len(calls), len(calls))
        webapp.PADDLE_AVAILABLE = True
        webapp.ocr_enabled = lambda: True
        webapp.ocr_image = fake_ocr
        with open(path, 'rb') as source:
            r = self.client.post('/api/import/document', data={
                'file': (io.BytesIO(source.read()), 'scan.pdf')
            }, content_type='multipart/form-data')
        self.assertEqual(r.status_code, 200, r.get_json())
        data = r.get_json()
        self.assertEqual(data['mode'], 'OCR 识别')
        self.assertEqual(len(calls), 12)
        self.assertEqual(data['count'], 12)

    def test_pdf_two_column_image_belongs_to_its_own_question(self):
        doc = pymupdf.open()
        page = doc.new_page(width=800, height=650)
        page.insert_text((50, 100), '1. Left question one', fontsize=10)
        page.insert_text((50, 400), '2. Left question two', fontsize=10)
        page.insert_text((430, 250), '3. Right column question three with a long sentence', fontsize=10)
        page.insert_text((430, 500), '4. Right column question four with a long sentence', fontsize=10)
        # 图片位于右栏，纵向正好对齐左栏第 2 题；旧逻辑按 y 最近会错配到第 2 题。
        page.insert_image(pymupdf.Rect(580, 340, 680, 440), stream=png_bytes(120, 80))
        path = os.path.join(self.tmp, 'two_columns.pdf')
        doc.save(path)
        doc.close()
        urls = []
        def store(info):
            urls.append('IMG%d' % (len(urls) + 1))
            return urls[-1]
        res = webapp.document_parser.parse_document_file(path, '.pdf', store)
        by_text = {q['title_text']: q for q in res['questions']}
        left_two = by_text['Left question two']
        self.assertEqual(left_two['title_images'], [])
        self.assertEqual(sum(len(q['title_images']) for q in res['questions']), 1)
        attached = [q['title_text'] for q in res['questions'] if q['title_images']]
        self.assertTrue(attached[0].startswith('Right column question'), attached)

    def test_import_save_full_fields_and_owned_images(self):
        title_url = self.upload(png_bytes()).get_json()['url']
        answer_url = self.upload(png_bytes()).get_json()['url']
        analysis_url = self.upload(png_bytes()).get_json()['url']
        payload = {
            'subject_id': self.subject,
            'questions': [{
                'title_text': '', 'title_images': [title_url],
                'options': ['A．1', 'B．2'], 'correct_answer': 'A',
                'analysis': '解析', 'answer_images': [answer_url],
                'analysis_images': [analysis_url],
            }]
        }
        r = self.client.post('/api/import/save', json=payload)
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertEqual(r.get_json()['saved'], 1)
        saved = db.list_questions()[0]
        self.assertEqual(saved['title_text'], '')
        self.assertEqual(saved['title_images'], [title_url])
        self.assertEqual(saved['options'], ['A．1', 'B．2'])
        self.assertEqual(saved['correct_answer'], 'A')
        self.assertEqual(saved['answer_images'], [answer_url])
        self.assertEqual(saved['analysis_images'], [analysis_url])

        too_many = dict(payload)
        too_many['questions'] = [dict(payload['questions'][0], title_images=[title_url] * 4)]
        self.assertEqual(self.client.post('/api/import/save', json=too_many).status_code, 400)

        other_client = webapp.app.test_client()
        other_client.post('/api/auth/register', json={'username': 'other', 'password': 'pass22'})
        other_url = other_client.post('/api/upload_image', data={
            'file': (io.BytesIO(png_bytes()), 'x.png')}).get_json()['url']
        db.set_current_user(1)
        foreign = {'subject_id': self.subject, 'questions': [{
            'title_text': '外来图', 'title_images': [other_url]}]}
        self.assertEqual(self.client.post('/api/import/save', json=foreign).status_code, 400)

        # 手工放进目录的低分辨率图片也不能通过导入保存
        low_dir = os.path.join(webapp.UPLOAD_DIR, 'u1')
        os.makedirs(low_dir, exist_ok=True)
        low_path = os.path.join(low_dir, 'upload_low.png')
        with open(low_path, 'wb') as out:
            out.write(png_bytes(16, 16))
        low_payload = {'subject_id': self.subject, 'questions': [{
            'title_text': '低清图', 'title_images': ['/uploads/u1/upload_low.png']}]}
        r = self.client.post('/api/import/save', json=low_payload)
        self.assertEqual(r.status_code, 400)
        self.assertIn('分辨率', r.get_json()['error'])

    def test_doc_import_with_real_sample_if_available(self):
        sample = r'F:\Projects\workbuddy\ocr_test_data\exam_papers_word\2019-2020学年安徽阜阳七年级数学上册期末试卷及答案.doc'
        if not os.path.isfile(sample):
            self.skipTest('真实 .doc 样本不存在')
        with open(sample, 'rb') as source:
            raw = source.read()
        r = self.client.post('/api/import/document', data={
            'file': (io.BytesIO(raw), os.path.basename(sample))
        }, content_type='multipart/form-data')
        self.assertEqual(r.status_code, 200, r.get_json())
        data = r.get_json()
        self.assertGreater(data['count'], 10)
        self.assertEqual(data['mode'], '文本提取')

    def test_backup_roundtrip_preserves_multi_image_fields(self):
        images = {
            field: [self.upload(png_bytes()).get_json()['url']]
            for field in ('title', 'answer', 'analysis')
        }
        images['title'].append(self.upload(png_bytes()).get_json()['url'])
        db.add_question({
            'subject_id': self.subject, 'title_text': '备份多图题',
            'title_images': images['title'], 'answer_images': images['answer'],
            'analysis_images': images['analysis'],
        })
        backup = self.client.get('/api/backup/export')
        self.assertEqual(backup.status_code, 200)
        import zipfile
        with zipfile.ZipFile(io.BytesIO(backup.data)) as archive:
            for urls in images.values():
                for url in urls:
                    self.assertIn(url.lstrip('/'), archive.namelist())
        self.client.post('/api/auth/logout')
        self.client.post('/api/auth/register', json={'username': 'restore2', 'password': 'pass22'})
        preview = self.client.post('/api/backup/import', data={
            'file': (io.BytesIO(backup.data), 'backup.zip')
        }, content_type='multipart/form-data')
        self.assertEqual(preview.status_code, 200, preview.get_json())
        preview_data = preview.get_json()
        self.assertEqual(preview_data['summary']['uploads'], 4)
        restored = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': preview_data['token']})
        self.assertEqual(restored.status_code, 200, restored.get_json())
        question = db.list_questions()[0]
        self.assertEqual(len(question['title_images']), 2)
        self.assertTrue(all(url.startswith('/uploads/u2/') for url in question['title_images']))
        self.assertEqual(len(question['answer_images']), 1)
        self.assertEqual(len(question['analysis_images']), 1)

    def test_orphan_cleanup_recognizes_image_arrays(self):
        user_dir = os.path.join(webapp.UPLOAD_DIR, 'u1')
        os.makedirs(user_dir, exist_ok=True)
        kept = os.path.join(user_dir, 'upload_kept.png')
        orphan = os.path.join(user_dir, 'upload_orphan.png')
        with open(kept, 'wb') as out:
            out.write(png_bytes())
        with open(orphan, 'wb') as out:
            out.write(png_bytes())
        for path in (kept, orphan):
            os.utime(path, (1, 1))
        db.add_question({'subject_id': self.subject, 'title_image': '/uploads/u1/upload_kept.png'})
        db.add_question({'subject_id': self.subject, 'title_images': ['/uploads/u1/upload_kept.png']})
        orphans = db.list_orphan_uploads(user_id=1, min_age_seconds=0)
        names = [item['path'] for item in orphans]
        self.assertIn('u1/upload_orphan.png', names)
        self.assertNotIn('u1/upload_kept.png', names)

    def test_optional_ai_clean_route_only_cleans_selected_items(self):
        original_call = webapp.call_llm
        try:
            db.set_setting('llm_api_key', 'mock-key')
            prompts = []
            def fake_llm(prompt, json_mode=False):
                prompts.append(prompt)
                return json.dumps({'items': [{
                    'index': 0,
                    'title_text': '清理后的题干',
                    'options': ['A．1', 'B．2'],
                    'correct_answer': 'A',
                    'analysis': '清理后的解析'
                }]}, ensure_ascii=False)
            webapp.call_llm = fake_llm
            r = self.client.post('/api/import/ai_clean', json={'questions': [{
                'index': 0, 'title_text': '原题干（2分）', 'options': ['A．1'], 'correct_answer': '',
                'analysis': '原解析（8分）'
            }]})
            self.assertEqual(r.status_code, 200, r.get_json())
            items = r.get_json()['items']
            self.assertEqual(items[0]['title_text'], '清理后的题干')
            self.assertEqual(items[0]['correct_answer'], 'A')
            self.assertEqual(len(prompts), 1)
            self.assertIn('不要编造答案', prompts[0])

            too_many = [{'index': i, 'title_text': 't'} for i in range(11)]
            self.assertEqual(self.client.post('/api/import/ai_clean', json={'questions': too_many}).status_code, 400)
            db.set_setting('llm_api_key', '')
            self.assertEqual(self.client.post('/api/import/ai_clean', json={'questions': [{'index': 0, 'title_text': 't'}]}).status_code, 400)
        finally:
            webapp.call_llm = original_call

    def test_physics_pdf_filters_junk_and_fills_choice_answer_table(self):
        sample = r'F:\Projects\workbuddy\ocr_test_data\exam_papers_pdf\高中物理_海淀区第二学期高一物理期末试卷及答案_第一试卷网_1.pdf'
        if not os.path.isfile(sample):
            self.skipTest('真实物理 PDF 样本不存在')
        counter = [0]
        def store(info):
            counter[0] += 1
            return 'IMG%d' % counter[0]
        res = webapp.document_parser.parse_document_file(sample, '.pdf', store)
        questions = res['questions']
        self.assertGreaterEqual(len(questions), 25)
        self.assertEqual([questions[i]['correct_answer'] for i in range(6)], ['C', 'C', 'D', 'B', 'A', 'B'])
        self.assertEqual(questions[15]['correct_answer'], 'AD')
        self.assertEqual(questions[16]['correct_answer'], 'ABD')
        self.assertEqual(questions[17]['correct_answer'], 'AB')
        for q in questions:
            self.assertNotIn('参考答案及评分标准', q['title_text'])
            self.assertNotIn('题号', q['title_text'])
            self.assertNotRegex(q['correct_answer'], r'[（(]\s*\d+\s*分\s*[）)]')
            self.assertNotIn('其他答案合理即可得分', q['correct_answer'])
        self.assertNotIn('海淀区高一年级', questions[24]['title_text'])
        self.assertFalse(questions[24]['title_text'].rstrip().endswith('图20'))
        self.assertTrue(questions[23]['title_images'], '图19 应归到第24题')
        self.assertTrue(questions[24]['title_images'], '图20 应归到第25题')


if __name__ == '__main__':
    unittest.main(verbosity=2)
