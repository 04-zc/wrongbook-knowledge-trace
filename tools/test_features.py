"""功能闭环回归：python tools/test_features.py。使用临时数据库、上传目录和模拟模型。"""
import io
import json
import os
import unittest
import zipfile
from unittest.mock import patch

import test_audit as audit

db = audit.db
webapp = audit.webapp


class FeatureTests(unittest.TestCase):
    def setUp(self):
        audit.AuditTests.setUp(self)
        self.original_uploads = webapp.UPLOAD_DIR
        webapp.UPLOAD_DIR = os.path.join(self.directory.name, 'uploads')
        os.makedirs(webapp.UPLOAD_DIR)

    def tearDown(self):
        webapp.UPLOAD_DIR = self.original_uploads
        audit.AuditTests.tearDown(self)

    def test_trace_evidence_and_sources_are_verified(self):
        db.update_question(self.question, {'title_text': '求函数的导数', 'user_answer': '漏掉系数 2'})
        db.add_learning_resource(self.point, {'title': '教材', 'page': '第 23 页', 'url': 'https://example.com/lesson'})
        db.add_learning_resource(self.point, {'title': '不安全链接', 'url': 'javascript:alert(1)'})
        db.set_setting('llm_api_key', 'mock-key')
        answer = {'direct_points': [{'name': '函数', 'reason': '需要复习求导', 'evidence': '漏掉系数 2',
                                     'sources': [{'title': '模型虚构教材'}]}],
                  'prerequisite_points': [{'name': '不存在的知识点', 'evidence': '输入中没有的内容'}]}
        with patch.object(webapp, 'call_llm', return_value=json.dumps(answer)):
            response = self.client.post(f'/api/questions/{self.question}/trace')
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        point = result['direct_points'][0]
        self.assertTrue(point['evidence_verified'])
        self.assertEqual({source['title'] for source in point['sources']}, {'教材', '不安全链接'})
        self.assertEqual(next(source['url'] for source in point['sources'] if source['title'] == '不安全链接'), '')
        self.assertEqual(result['prerequisite_points'][0]['evidence'], '')
        self.assertEqual(result['prerequisite_points'][0]['sources'], [])

    def test_trace_confirmation_creates_and_binds_corrected_points(self):
        response = self.client.post(f'/api/questions/{self.question}/trace/confirm', json={
            'points': [{'name': '修正后的知识点', 'reason': '用户核对后的说明', 'group': 'direct_points'},
                       {'name': '函数', 'group': 'prerequisite_points'}]})
        self.assertEqual(response.status_code, 200)
        points = db.get_question(self.question)['knowledge_points']
        self.assertEqual({point['name'] for point in points}, {'修正后的知识点', '函数'})
        self.assertEqual(len(db.list_kps(self.subject)), 2)
        self.client.post(f'/api/questions/{self.question}/trace/confirm', json={
            'points': [{'name': '修正后的知识点'}]})
        self.assertEqual(len(db.list_kps(self.subject)), 2)

    def test_review_keeps_attempt_and_compares_progress(self):
        db.update_question(self.question, {'knowledge_points': [{'id': self.point}]})
        for result, attempt in [(0, '第一次漏掉系数'), (1, '第二次补上系数')]:
            response = self.client.post(f'/api/questions/{self.question}/review', json={
                'result': result, 'attempt_text': attempt})
            self.assertEqual(response.status_code, 200)
        history = self.client.get(f'/api/questions/{self.question}/reviews').get_json()
        self.assertEqual(history['total'], 2)
        self.assertEqual(history['recent_accuracy'], 100)
        self.assertEqual(history['previous_accuracy'], 0)
        self.assertEqual(history['consecutive_correct'], 1)
        self.assertEqual(history['entries'][0]['attempt_text'], '第二次补上系数')
        change = history['entries'][0]['weak_changes'][0]
        # 指数包含累计错误，不能把一次答对假设为历史错误被抹去。
        self.assertEqual(change['after'], db.weak_analysis(self.subject)[0]['weak_index'])
        self.assertGreaterEqual(change['before'], 0)
        self.assertEqual(self.client.post(f'/api/questions/{self.question}/review', json={'result': 2}).status_code, 400)
        self.client.post('/api/auth/logout')
        self.client.post('/api/auth/register', json={'username': 'otheruser', 'password': 'pass11'})
        self.assertEqual(self.client.get(f'/api/questions/{self.question}/reviews').status_code, 404)

    def test_duplicate_matches_are_scoped_and_exclude_trash(self):
        db.update_question(self.question, {'title_text': '求 函数 f(x) = x² 的导数，并说明求导步骤'})
        query = {'title_text': '求函数f(x)=x²的导数，并说明求导步骤', 'subject_id': self.subject}
        matches = self.client.post('/api/questions/check_duplicate', json=query).get_json()['matches']
        self.assertEqual([item['id'] for item in matches], [self.question])
        self.assertEqual(self.client.post('/api/questions/check_duplicate', json={**query, 'exclude_id': self.question}).get_json()['matches'], [])
        other_subject = db.add_subject('物理')['id']
        self.assertEqual(self.client.post('/api/questions/check_duplicate', json={**query, 'subject_id': other_subject}).get_json()['matches'], [])
        db.delete_question(self.question)
        self.assertEqual(self.client.post('/api/questions/check_duplicate', json=query).get_json()['matches'], [])

    def test_zip_restores_images_and_resources_for_another_account(self):
        with open(os.path.join(webapp.STATIC_DIR, 'icons', 'icon-192.png'), 'rb') as source:
            image = source.read()
        image_url = self.client.post('/api/upload_image', data={'file': (io.BytesIO(image), 'image.png')}).get_json()['url']
        pdf = b'%PDF-1.4\nbackup-test'
        attachment = self.client.post('/api/upload_attachment', data={'file': (io.BytesIO(pdf), 'note.pdf')}).get_json()['url']
        db.update_question(self.question, {'title_image': image_url})
        db.add_learning_resource(self.point, {'title': '笔记附件', 'attachment': attachment})
        backup = self.client.get('/api/backup/export')
        self.assertEqual(backup.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(backup.data)) as archive:
            self.assertIn(image_url.lstrip('/'), archive.namelist())
            self.assertIn(attachment.lstrip('/'), archive.namelist())
        self.client.post('/api/auth/logout')
        self.client.post('/api/auth/register', json={'username': 'restoreuser', 'password': 'pass11'})
        preview = self.client.post('/api/backup/import', data={'file': (io.BytesIO(backup.data), 'backup.zip')})
        self.assertEqual(preview.status_code, 200)
        self.assertTrue(preview.get_json()['preview'])
        self.assertEqual(preview.get_json()['summary']['uploads'], 2)
        self.assertEqual(self.client.get('/api/questions').get_json(), [], '预览阶段不得写入错题')
        user_two_upload_dir = os.path.join(webapp.UPLOAD_DIR, 'u2')
        staged_files = os.listdir(user_two_upload_dir) if os.path.isdir(user_two_upload_dir) else []
        self.assertEqual(staged_files, [], '确认前不能把附件落盘')
        restored = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': preview.get_json()['token']})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.get_json()['stats']['uploads'], 2)
        question = self.client.get('/api/questions').get_json()[0]
        self.assertTrue(question['title_image'].startswith('/uploads/u2/'))
        with self.client.get(question['title_image']) as response:
            self.assertEqual(response.data, image)
        point = self.client.get('/api/knowledge_points').get_json()[0]
        resource = self.client.get(f'/api/knowledge_points/{point["id"]}/resources').get_json()[0]
        with self.client.get(resource['attachment']) as response:
            self.assertEqual(response.data, pdf)
        self.assertEqual(self.client.get(image_url).status_code, 403)

    def test_backup_rejects_unsafe_paths_and_reports_legacy_missing_images(self):
        data = db.export_user_data(1)
        for reference, expected in [('/uploads/../secret.key', 400), ('/uploads/u1/missing.png', 200)]:
            data['questions'][0]['title_image'] = reference
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, 'w') as archive:
                archive.writestr('data.json', json.dumps(data))
            response = self.client.post('/api/backup/import', data={'file': (io.BytesIO(buffer.getvalue()), 'old.zip')})
            self.assertEqual(response.status_code, expected)
            if expected == 200:
                summary = response.get_json()['summary']
                self.assertEqual(summary['missing_uploads'], 1)
                restored = self.client.post('/api/backup/import', json={
                    'action': 'confirm', 'token': response.get_json()['token']})
                self.assertEqual(restored.status_code, 200)
                self.assertEqual(restored.get_json()['stats']['missing_uploads'], 1)

    def test_backup_preview_token_is_account_bound_and_single_use(self):
        data = db.export_user_data(1)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('data.json', json.dumps(data))
        preview = self.client.post('/api/backup/import', data={
            'file': (io.BytesIO(buffer.getvalue()), 'backup.zip')}).get_json()
        owner_preview = self.client.post('/api/backup/import', data={
            'file': (io.BytesIO(buffer.getvalue()), 'backup.zip')}).get_json()
        self.client.post('/api/auth/logout')
        self.client.post('/api/auth/register', json={'username': 'previewuser', 'password': 'pass11'})
        denied = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': preview['token']})
        self.assertEqual(denied.status_code, 400)
        self.client.post('/api/auth/logout')
        db.set_current_user(1)
        login = self.client.post('/api/auth/login', json={'username': 'audituser', 'password': 'pass11'})
        self.assertEqual(login.status_code, 200, login.get_json())
        accepted = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': owner_preview['token']})
        self.assertEqual(accepted.status_code, 200)
        repeated = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': owner_preview['token']})
        self.assertEqual(repeated.status_code, 400)

    def test_backup_transaction_rolls_back_malformed_related_record(self):
        before = self.client.get('/api/questions').get_json()
        data = {
            'subjects': [{'id': 10, 'name': '新增学科'}],
            'knowledge_points': [],
            'questions': [{'id': 20, 'subject_id': 10, 'title_text': '新题'}],
            'review_logs': [{'question_id': 20, 'review_date': {'bad': 'date'}, 'result': 0}],
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('data.json', json.dumps(data))
        preview = self.client.post('/api/backup/import', data={
            'file': (io.BytesIO(buffer.getvalue()), 'bad.zip')}).get_json()
        failed = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': preview['token']})
        self.assertEqual(failed.status_code, 400)
        self.assertEqual(self.client.get('/api/questions').get_json(), before)
        self.assertNotIn('新增学科', [item['name'] for item in self.client.get('/api/subjects').get_json()])

    def test_backup_json_and_sqlite_import_use_preview_confirmation(self):
        exported_json = self.client.get('/api/backup/export/json').data
        preview_json = self.client.post('/api/backup/import/json', data={
            'file': (io.BytesIO(exported_json), 'backup.json')})
        self.assertEqual(preview_json.status_code, 200)
        self.assertEqual(preview_json.get_json()['summary']['questions'], 1)
        result_json = self.client.post('/api/backup/import', json={
            'action': 'confirm', 'token': preview_json.get_json()['token']})
        self.assertEqual(result_json.status_code, 200)
        self.assertEqual(result_json.get_json()['stats']['questions'], 1)

        sqlite_path = db.export_user_sqlite(1)
        try:
            with open(sqlite_path, 'rb') as source:
                sqlite_bytes = source.read()
        finally:
            os.remove(sqlite_path)
        preview_sqlite = self.client.post('/api/backup/import/sqlite', data={
            'file': (io.BytesIO(sqlite_bytes), 'backup.db')})
        self.assertEqual(preview_sqlite.status_code, 200)
        self.assertEqual(preview_sqlite.get_json()['summary']['questions'], 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
