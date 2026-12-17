#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统计报表 Word / PDF 导出。"""
import io
import os
import textwrap
from datetime import datetime

import pymupdf
from docx import Document
from docx.shared import Pt

import db

FONT_PATH = 'C:/Windows/Fonts/simhei.ttf'


def mastery_label(score):
    """把内部薄弱指数转换成面向学生的掌握情况词语。"""
    value = score or 0
    if value < 2:
        return '扎实'
    if value < 4:
        return '基本掌握'
    if value < 6:
        return '需要巩固'
    if value < 8:
        return '比较薄弱'
    return '重点突破'


def priority_rows(rows):
    result = []
    for kp in rows:
        score = kp.get('weak_index', 0)
        if score >= 7:
            level, action = '高', '优先复习：先回顾概念，再做变式练习'
        elif score >= 4:
            level, action = '中', '安排近期复习：重做错题并总结方法'
        else:
            level, action = '低', '保持巩固：定期快速回顾'
        result.append({**kp, 'priority': level, 'suggestion': action})
    return result


def collect_report(subject_id=None):
    questions = db.list_questions(subject_id=subject_id)
    status_counts = {0: 0, 1: 0, 2: 0, 3: 0}
    for q in questions:
        status_counts[q.get('status', 0)] = status_counts.get(q.get('status', 0), 0) + 1
    trend = db.trend_data(subject_id=subject_id, days=30)
    weak = [x for x in db.weak_analysis(subject_id=subject_id, top_n=10) if x.get('question_count')]
    plans = [p for p in db.list_review_plans() if p.get('status') == 'pending'
             and (not subject_id or p.get('subject_id') == subject_id)]
    subject_name = '全部学科'
    subjects = db.list_subjects()
    if subject_id:
        match = [s for s in subjects if s['id'] == subject_id]
        if not match:
            raise ValueError('学科不存在')
        subject_name = match[0]['name']
    return {
        'subject_id': subject_id,
        'priority': priority_rows(weak),
        'subject_name': subject_name,
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'totals': {
            'subjects': 1 if subject_id else len(subjects),
            'questions': len(questions),
            'knowledge_points': len(db.list_kps(subject_id)),
            'added_30d': sum(x['added'] for x in trend),
            'wrong_reviews_30d': sum(x['wrong_reviews'] for x in trend),
            'reviews': db.review_stats(subject_id),
            'plans': db.review_plan_counts(subject_id),
            'status_counts': status_counts
        },
        'weak': weak,
        'plans': plans,
        'trend': trend
    }


PERIOD_NOTE = '错题数与状态为当前存量。正确率按全部已保存复习记录计算；待复习数为今日到期及逾期计划。'
RANK_NOTE = '薄弱排行按历史错误、时间衰减与近7天错误计算，列出有关联错题的前10项。'


def build_word(data):
    doc = Document()
    doc.styles['Normal'].font.name = '微软雅黑'
    doc.styles['Normal'].font.size = Pt(10.5)
    doc.add_heading('错题本知识溯源整理助手 · 统计报告', 0)
    doc.add_paragraph(f"学科：{data['subject_name']}")
    doc.add_paragraph(f"生成时间：{data['generated_at']}")

    doc.add_heading('一、总体统计', 1)
    doc.add_paragraph(PERIOD_NOTE)
    t = data['totals']
    for text in [
        f"错题总数：{t['questions']}",
        f"知识点数量：{t['knowledge_points']}",
        f"近 30 天新增错题：{t['added_30d']}",
        f"近 30 天复习仍错：{t['wrong_reviews_30d']}",
        f"复习正确率：{t['reviews']['accuracy']}%",
        f"待复习计划：{t['plans']['total']}（今日 {t['plans']['today']}，逾期 {t['plans']['overdue']}）",
        "错题状态：" + "，".join(
            f"{name} {t['status_counts'].get(key, 0)}"
            for key, name in [(0, '未掌握'), (1, '已掌握'), (2, '已复习'), (3, '已归档')]
        )
    ]:
        doc.add_paragraph(text)

    doc.add_heading('二、薄弱知识点 TOP-N', 1)
    doc.add_paragraph(RANK_NOTE)
    if data['weak']:
        table = doc.add_table(rows=1, cols=6)
        table.style = 'Table Grid'
        headers = ['知识点', '错题数', '未掌握', '累计错误', '近7天', '掌握情况']
        for i, header in enumerate(headers):
            table.rows[0].cells[i].text = header
        for item in data['weak']:
            cells = table.add_row().cells
            cells[0].text = item['name']
            cells[1].text = str(item['question_count'])
            cells[2].text = str(item['unmastered_count'])
            cells[3].text = str(item['error_count'])
            cells[4].text = str(item['recent_errors'])
            cells[5].text = mastery_label(item['weak_index'])
    else:
        doc.add_paragraph('暂无可分析的薄弱知识点。')

    doc.add_heading('三、复习计划', 1)
    if data['plans']:
        table = doc.add_table(rows=1, cols=3)
        table.style = 'Table Grid'
        for i, header in enumerate(['日期', '错题', '备注']):
            table.rows[0].cells[i].text = header
        for plan in data['plans']:
            cells = table.add_row().cells
            cells[0].text = plan.get('plan_date', '')
            cells[1].text = plan.get('question_text', '')
            cells[2].text = plan.get('note', '')
    else:
        doc.add_paragraph('暂无待复习计划。')

    doc.add_heading('四、近 30 天趋势', 1)
    trend_table = doc.add_table(rows=1, cols=3)
    trend_table.style = 'Table Grid'
    for i, header in enumerate(['日期', '新增错题', '复习仍错']):
        trend_table.rows[0].cells[i].text = header
    for item in data['trend']:
        cells = trend_table.add_row().cells
        cells[0].text = item['date']
        cells[1].text = str(item['added'])
        cells[2].text = str(item['wrong_reviews'])

    doc.add_heading('五、复习优先级建议', 1)
    for item in data['priority']:
        doc.add_paragraph(f"{item['name']} · {item['priority']}优先 · {item['suggestion']}")
    if not data['priority']:
        doc.add_paragraph('暂无建议。')
    out = io.BytesIO()
    doc.save(out)
    out.seek(0)
    return out


def build_pdf(data):
    doc = pymupdf.open()
    page = doc.new_page()
    fontname = 'china-s'
    fontfile = FONT_PATH if os.path.exists(FONT_PATH) else None
    if fontfile:
        page.insert_font(fontname=fontname, fontfile=fontfile)
    y = 55

    def ensure_space(height=20):
        nonlocal page, y
        if y + height > 800:
            page = doc.new_page()
            if fontfile:
                page.insert_font(fontname=fontname, fontfile=fontfile)
            y = 55

    def write(text, size=11, gap=18, color=(0.1, 0.1, 0.1)):
        nonlocal y
        for line in textwrap.wrap(str(text), width=int(495 / size)) or ['']:
            ensure_space(gap)
            page.insert_text((48, y), line, fontsize=size, fontname=fontname, color=color)
            y += gap

    write('错题本知识溯源整理助手 · 统计报告', size=18, gap=30, color=(0.12, 0.35, 0.75))
    write(f"学科：{data['subject_name']}")
    write(f"生成时间：{data['generated_at']}", gap=24)
    t = data['totals']
    write('一、总体统计', size=14, gap=22, color=(0.05, 0.45, 0.42))
    for text in [
        f"错题总数：{t['questions']}",
        f"知识点数量：{t['knowledge_points']}",
        f"近30天新增错题：{t['added_30d']}",
        f"近30天复习仍错：{t['wrong_reviews_30d']}",
        f"复习正确率：{t['reviews']['accuracy']}%",
        f"待复习计划：{t['plans']['total']}（今日 {t['plans']['today']}，逾期 {t['plans']['overdue']}）"
    ]:
        write(text)

    write(PERIOD_NOTE)
    write('错题状态：' + '，'.join(f"{name} {t['status_counts'].get(i, 0)}"
                              for i, name in enumerate(['未掌握', '已掌握', '已复习', '已归档'])))
    y += 8
    write('二、薄弱知识点 TOP-N', size=14, gap=22, color=(0.05, 0.45, 0.42))
    write(RANK_NOTE)
    for item in data['weak']:
        write(f"{item['name']} · {mastery_label(item['weak_index'])}")
        write(f"错题 {item['question_count']} 道，未掌握 {item['unmastered_count']} 道，"
              f"累计错误 {item['error_count']} 次，近7天 {item['recent_errors']} 次", size=10)
    if not data['weak']:
        write('暂无可分析的薄弱知识点。')

    y += 8
    write('三、待复习计划', size=14, gap=22, color=(0.05, 0.45, 0.42))
    for plan in data['plans']:
        write(f"{plan.get('plan_date','')}  {plan.get('question_text','')[:36]}", size=10)
    if not data['plans']:
        write('暂无待复习计划。')

    write('四、近 30 天趋势', size=14, gap=22)
    for day in data['trend']:
        write(f"{day['date']}  新增错题 {day['added']}  复习仍错 {day['wrong_reviews']}", size=10)
    write('五、复习优先级建议', size=14, gap=22)
    for item in data['priority']:
        write(f"{item['name']} · {item['priority']}优先 · {item['suggestion']}")
    if not data['priority']:
        write('暂无建议。')
    if fontfile and hasattr(doc, 'subset_fonts'):
        doc.subset_fonts()
    out = io.BytesIO()
    doc.save(out)
    doc.close()
    out.seek(0)
    return out
