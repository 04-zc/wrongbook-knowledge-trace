"""代码审查回归：python tools/test_audit.py，仅使用临时数据库。"""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import patch

sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db
from sqlalchemy import create_engine, select, func
from sqlalchemy.orm import sessionmaker

# 本组只测试本地业务，避免导入 OCR 时加载模型或触发网络检查。
with patch.dict(sys.modules, {'paddleocr': None}):
    import app as webapp


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.original_engine = db.engine
        self.original_session = db.SessionLocal
        self.original_path = db.DB_PATH
        db.DB_PATH = os.path.join(self.directory.name, 'audit.db')
        db.engine = create_engine('sqlite:///' + db.DB_PATH)
        db.SessionLocal = sessionmaker(bind=db.engine)
        db.Base.metadata.create_all(db.engine)
        self.client = webapp.app.test_client()
        webapp.app.config.update(TESTING=True, CSRF_ENABLED=False)
        self.client.post('/api/auth/register', json={'username': 'audituser', 'password': 'pass11'})
        db.set_current_user(1)
        self.subject = db.add_subject('数学')['id']
        self.point = db.add_kp(self.subject, '函数')['id']
        self.question = db.add_question({'subject_id': self.subject, 'title_text': '测试题'})['id']
        self.today = date.today().isoformat()

    def tearDown(self):
        db.engine.dispose()
        db.engine = self.original_engine
        db.SessionLocal = self.original_session
        db.DB_PATH = self.original_path
        db.set_current_user(None)
        self.directory.cleanup()

    def count(self, model):
        with db.get_session() as session:
            return session.scalar(select(func.count()).select_from(model))

    def test_foreign_question_cannot_be_planned(self):
        other = db.create_user('otheruser', 'unused')
        db.set_current_user(other['id'])
        foreign = db.add_question({'title_text': '他人的题目'})['id']
        response = self.client.post('/api/review/plans', json={
            'question_id': foreign, 'plan_date': self.today})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn('他人的题目', self.client.get('/api/review/plans').get_data(as_text=True))

    def test_invalid_plan_date_rejected(self):
        for value in ['2026-02-30', 'bad-date', '20261111']:
            with self.subTest(value=value):
                response = self.client.post('/api/review/plans', json={
                    'question_id': self.question, 'plan_date': value})
                self.assertEqual(response.status_code, 400)

    def test_plan_completion_is_idempotent(self):
        plan = db.add_review_plan(self.question, self.today)
        db.complete_review_plan(plan['id'])
        db.complete_review_plan(plan['id'])
        self.assertEqual(self.count(db.ReviewLog), 1)

    def test_trashed_question_not_counted_or_completed(self):
        plan = db.add_review_plan(self.question, self.today)
        db.delete_question(self.question)
        self.assertEqual(db.review_plan_counts()['total'], 0)
        self.assertFalse(db.complete_review_plan(plan['id']))
        self.assertEqual(self.count(db.ReviewLog), 0)

    def test_purge_removes_question_children(self):
        db.add_review_plan(self.question, self.today)
        db.add_trace(self.question, '{}')
        db.save_mind_map(self.question, '{}')
        db.add_kp_feedback(self.question, self.point, 'confirm')
        db.delete_question(self.question)
        db.purge_question(self.question)
        for model in [db.ReviewPlan, db.KnowledgeTrace, db.MindMap, db.KpFeedback]:
            with self.subTest(model=model.__name__):
                self.assertEqual(self.count(model), 0)

    def test_delete_point_removes_children_materials(self):
        child = db.add_kp(self.subject, '子知识点', parent_id=self.point)['id']
        db.add_ai_material(child, 'concept', '概念')
        db.add_learning_resource(child, {'title': '资料'})
        db.add_kp_feedback(self.question, child, 'confirm')
        db.delete_kp(self.point)
        for model in [db.AiMaterial, db.LearningResource, db.KpFeedback]:
            with self.subTest(model=model.__name__):
                self.assertEqual(self.count(model), 0)

    def test_backup_preserves_trash_dates_and_plan_status(self):
        plan = db.add_review_plan(self.question, self.today)
        db.complete_review_plan(plan['id'])
        db.delete_question(self.question)
        backup = db.export_user_data(1)
        other = db.create_user('restoreuser', 'unused')
        db.set_current_user(other['id'])
        db.import_user_data(other['id'], backup)
        self.assertEqual(db.list_questions(), [])
        restored = db.list_trash_questions()[0]
        self.assertEqual(restored['created_at'], backup['questions'][0]['created_at'].replace(' ', 'T'))
        with db.get_session() as session:
            restored_plan = session.scalar(select(db.ReviewPlan).where(db.ReviewPlan.user_id == other['id']))
            self.assertEqual(restored_plan.status, 'done')

    def test_report_plans_follow_subject_filter(self):
        import report_export
        other_subject = db.add_subject('物理')['id']
        other_question = db.add_question({'title_text': '物理题', 'subject_id': other_subject})['id']
        db.add_review_plan(self.question, self.today)
        db.add_review_plan(other_question, self.today)
        report = report_export.collect_report(self.subject)
        self.assertEqual(len(report['plans']), 1)
        self.assertEqual(report['totals']['plans']['total'], 1)
        summary = self.client.get('/api/reports/summary', query_string={'subject_id': self.subject})
        self.assertEqual(summary.get_json()['totals']['review_plans']['total'], 1)

    def test_plan_counts_use_local_day(self):
        db.add_review_plan(self.question, '2026-11-11')
        with patch.object(db, 'datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 11, 11, 1)
            clock.utcnow.return_value = datetime(2026, 11, 10, 17)
            self.assertEqual(db.review_plan_counts()['today'], 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
