"""试卷文本解析：把 DOCX/PDF 拆成题目结构，并归属内嵌图片。

解析保持确定性与可解释性：先按题号拆题，再识别选项、答案与解析；
图片仅在通过 image_utils 的分辨率/解码校验后保存，每类最多 3 张。
"""
import io
import os
import re
import tempfile
import threading

import docx
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

import image_utils

QUESTION_MARK = re.compile(r'^\s*(?:第\s*)?(\d{1,3})\s*(?:[.．、)）]|题)\s*(?!\d)')
HEADING_MARK = re.compile(r'^\s*[一二三四五六七八九十]+\s*[、.．]')
NOISE_LINE = re.compile(r'第一试卷网|Shijuan1\.Com|提供下载|第\s*\d+\s*页\s*/?\s*共?\s*\d*\s*页?')
ANSWER_SECTION = re.compile(
    r'^\s*(?:[\u4e00-\u9fffA-Za-z·]{0,12})?'
    r'(?:参考答案(?:与试题解析|及解析|与解析|及评分标准)?|答案(?:与解析|及解析|及评分标准)|试题解析|试卷答案|评分标准)'
)
FIGURE_CAPTION = re.compile(r'^\s*图\s*(\d+)(?:\s*[甲乙丙丁])?\s*$')
CHOICE_TABLE_HEADER = re.compile(r'^\s*题\s*号\s*$')
ANSWERS_ROW = re.compile(r'^\s*答\s*案\s*[:：]?\s*$')
SCORE_MARK = re.compile(r'[（(]\s*(?:共\s*)?\d+(?:\.\d+)?\s*分\s*[）)]')
DIAGRAM_TOKEN_LINE = re.compile(r'^(?:[A-Za-z0-9]\s*){1,12}$')
DIAGRAM_CN_LABEL = re.compile(
    r'^(?:[甲乙丙丁]|小?齿轮|大?齿轮|链条|滑块|弹簧|挡板|斜面|轨道|电源|电阻|电键|导线|'
    r'重物|小球|小车|木块|钩码|打点计时器|刻度尺|天平|测力计)$'
)
OPTION_START = re.compile(r'^\s*([A-D])\s*[.．、]\s*(.*)$')
OPTION_SPLIT = re.compile(r'\s+(?=[A-D]\s*[.．、])')
INLINE_ANSWER = re.compile(r'【答案】')
INLINE_ANALYSIS = re.compile(r'【(?:解析|分析|详解|点睛)】')
NOTICE_LINE = re.compile(r'本试卷|所有试题|每小题|考生|考试时间|满分|答题卡|答题纸')
MAX_PER_SECTION = image_utils.MAX_IMAGES_PER_SECTION
_DOC_FALLBACK_LOCK = threading.Lock()


def _new_state():
    return {'low_res': 0, 'unsupported': 0, 'extra_images': 0, 'unassigned_images': 0}


def _keep_image_info(info, state):
    return info


def _decode_image(blob, state):
    try:
        return image_utils.normalize_image(blob)
    except image_utils.ImageValidationError as exc:
        if '分辨率' in str(exc):
            state['low_res'] += 1
        else:
            state['unsupported'] += 1
        return None
    except Exception:
        state['unsupported'] += 1
        return None


def _append_images(container, infos, store_image, state):
    for info in infos:
        if len(container['images']) >= MAX_PER_SECTION:
            state['extra_images'] += 1
            continue
        url = store_image(info)
        if url:
            container['images'].append(url)


def _notices(state, ocr_unavailable=False):
    result = []
    if state['low_res']:
        result.append(f'已跳过 {state["low_res"]} 张分辨率过低的小图（如公式碎片或图标）')
    if state['unsupported']:
        result.append(f'已跳过 {state["unsupported"]} 张无法直接解码的图片（如 WMF/EMF 或损坏文件）')
    if state['extra_images']:
        result.append(f'每类图片最多保留 {MAX_PER_SECTION} 张，已忽略 {state["extra_images"]} 张多余图片')
    if state.get('unassigned_images'):
        result.append(f'已忽略 {state["unassigned_images"]} 张无法确认所属题目的图片')
    if ocr_unavailable:
        result.append('PDF 文本无法正常提取，且 OCR 未启用或不可用，以下内容可能不完整')
    return result


def _docx_lines(document, state):
    lines = []
    for child in document.element.body.iterchildren():
        if child.tag == qn('w:p'):
            paragraph = Paragraph(child, document)
            images = []
            for blip in child.iter(qn('a:blip')):
                rid = blip.get(qn('r:embed')) or blip.get(qn('r:link'))
                part = document.part.related_parts.get(rid) if rid else None
                if part is None:
                    continue
                info = _decode_image(part.blob, state)
                if info:
                    images.append(info)
            if paragraph.text.strip() or images:
                lines.append({'text': paragraph.text.strip(), 'images': images})
        elif child.tag == qn('w:tbl'):
            table = Table(child, document)
            for row in table.rows:
                cells = []
                images = []
                for cell in row.cells:
                    text = cell.text.strip()
                    if text:
                        cells.append(text)
                    for blip in cell._tc.iter(qn('a:blip')):
                        rid = blip.get(qn('r:embed')) or blip.get(qn('r:link'))
                        part = document.part.related_parts.get(rid) if rid else None
                        if part is None:
                            continue
                        info = _decode_image(part.blob, state)
                        if info:
                            images.append(info)
                if cells or images:
                    lines.append({'text': ' | '.join(cells), 'images': images})
    return lines


def _pdf_lines(document, state, extract_images=True):
    """按页提取文本行；图片按列/位置归属到最近的一行，从而跟随该行进入对应题目。"""
    lines_by_page = []
    for page in document:
        page_lines = []
        try:
            data = page.get_text('dict')
        except Exception:
            data = {'blocks': []}
        for block in data.get('blocks', []):
            if block.get('type') != 0:
                continue
            for line in block.get('lines', []):
                text = ''.join(span.get('text', '') for span in line.get('spans', [])).strip()
                if text:
                    bbox = line.get('bbox') or (0, 0, 0, 0)
                    page_lines.append({'text': text, 'bbox': tuple(bbox), 'images': [], 'raw_images': []})
        if extract_images:
            # 页眉页脚、网站水印和节标题不是图片归属目标，否则图会跟着它们被丢弃。
            candidates = [entry for entry in page_lines
                          if not NOISE_LINE.search(entry['text'])
                          and not HEADING_MARK.match(entry['text'])
                          and not _is_answer_section(entry['text'])
                          and not (_is_exam_metadata_line(entry['text'])
                                   and not FIGURE_CAPTION.match(entry['text']))]
            extra_image_lines = []
            for item in page.get_images(full=True):
                xref = item[0]
                try:
                    extra = document.extract_image(xref)
                    info = _decode_image(extra['image'], state)
                except Exception:
                    state['unsupported'] += 1
                    continue
                if not info:
                    continue
                try:
                    rects = page.get_image_rects(xref)
                except Exception:
                    rects = []
                for rect in rects:
                    x0, y0, x1, y1 = rect.x0, rect.y0, rect.x1, rect.y1
                    if x1 - x0 < 4 or y1 - y0 < 4:
                        continue
                    pool = candidates
                    if candidates:
                        # 双栏试卷里只在同一栏（水平有重叠）找最近行，避免把右栏的图配到左栏题目。
                        overlapping = [
                            entry for entry in candidates
                            if min(x1, entry['bbox'][2]) - max(x0, entry['bbox'][0]) > 0
                        ]
                        if overlapping:
                            pool = overlapping
                        else:
                            near = [
                                entry for entry in candidates
                                if max(entry['bbox'][0] - x1, x0 - entry['bbox'][2], 0) <= 12
                            ]
                            if near:
                                pool = near
                    if not pool:
                        extra_image_lines.append({'text': '', 'bbox': None, 'images': [info], 'raw_images': []})
                        continue
                    cy = (y0 + y1) / 2
                    best = min(
                        pool,
                        key=lambda entry: (
                            abs(cy - (entry['bbox'][1] + entry['bbox'][3]) / 2),
                            -max(0, min(x1, entry['bbox'][2]) - max(x0, entry['bbox'][0])),
                            max(entry['bbox'][0] - x1, x0 - entry['bbox'][2], 0),
                        )
                    )
                    best['raw_images'].append(info)
            page_lines.extend(extra_image_lines)
        for entry in page_lines:
            if entry['raw_images']:
                entry['images'] = entry['raw_images']
            entry.pop('raw_images', None)
            entry.pop('bbox', None)
            if entry.get('text') or entry.get('images'):
                lines_by_page.append(entry)
    return lines_by_page

def _clean_text(text):
    return (text or '').replace('\r', '').strip()


def _is_answer_section(text):
    """识别“物理参考答案及评分标准”这类带学科前缀的答案区标题。"""
    value = _clean_text(text)
    if not value or len(value) > 80 or re.search(r'[？?。；;]', value):
        return False
    if value.startswith(('请', '把', '将', '所有', '下列')):
        return False
    return bool(ANSWER_SECTION.match(value))


def _is_exam_metadata_line(text):
    """卷头标题、考试日期、图号等不应混入题干或答案的版面文字。"""
    value = _clean_text(text)
    if not value:
        return False
    if FIGURE_CAPTION.match(value):
        return True
    if re.fullmatch(r'(?:19|20)\d{2}\s*[.\-/年]\s*(?:\d{1,2}\s*月?)?(?:\d{1,2}\s*日?)?', value):
        return True
    if (len(value) <= 48
            and re.search(r'(?:学年|学期|高一|高二|高三|初[一二三]|年级).*(?:期末|期中|阶段|模拟|调研|质量检测|练习|考试|试卷|试题)', value)
            and not re.search(r'[？?。；;）)]', value)):
        return True
    return False


_SYMBOL_MAP = {
    '\uf03d': '=', '\uf02d': '-', '\uf02b': '+', '\uf0b4': '×', '\uf0b8': '÷',
    '\uf0a3': '≤', '\uf0b3': '≥', '\uf0b9': '≠', '\uf0a5': '∞', '\uf0ae': '→',
    '\uf0b0': '°', '\uf0b1': '±', '\uf0b2': '∓', '\uf0a7': '·', '\uf0d7': '×',
    '\uf0c6': '∈', '\uf0c7': '∩', '\uf0c8': '∪', '\uf0cc': '⊂', '\uf0cd': '⊆',
    '\uf0d1': '∠', '\uf0b5': 'μ',
}


def _normalize_symbols(text):
    value = text or ''
    for source, target in _SYMBOL_MAP.items():
        value = value.replace(source, target)
    # PDF 公式字体里未映射的私用区字符直接变空格，避免留下乱码方框。
    value = ''.join(' ' if 0xE000 <= ord(ch) <= 0xF8FF else ch for ch in value)
    return value


def _clean_solution_text(text):
    """去掉参考答案里的分值标记，并把 PDF 拆碎的公式字符行合并成可读段落。"""
    value = _normalize_symbols(text)
    value = SCORE_MARK.sub(' ', value)
    value = re.sub(r'[（(]\s*(?:其他)?答案(?:合理)?[^）)]{0,12}(?:得分|即可)[^）)]{0,6}[）)]', ' ', value)
    lines = []
    for raw in value.splitlines():
        line = re.sub(r'\s+', ' ', raw).strip()
        if not line:
            continue
        line = SCORE_MARK.sub(' ', line).strip()
        if not line or re.fullmatch(r'[（()）,，.。:：;；\-\s]+', line):
            continue
        lines.append(line)
    if not lines:
        return ''
    short_count = sum(1 for line in lines if len(line) <= 6)
    if len(lines) >= 4 and short_count / len(lines) >= 0.45:
        joined = ' '.join(lines)
        joined = re.sub(r'\s+', ' ', joined).strip()
        # 把（1）（2）等小问边界恢复成换行。
        joined = re.sub(r'\s*([（(]\s*\d+\s*[）)]\s*)', r'\n\1', joined)
        joined = re.sub(r'^\n+', '', joined)
        joined = re.sub(r'（\s*）|\(\s*\)', ' ', joined)
        joined = re.sub(r'[（(]\s*其他答案合理即可得分\s*[）)]', '', joined)
        joined = re.sub(r'\s+([，。；：、）)])', r'\1', joined)
        joined = re.sub(r'([（(])\s+', r'\1', joined)
        joined = re.sub(r'\s{2,}', ' ', joined)
        return '\n'.join(part.strip() for part in joined.splitlines() if part.strip())
    return '\n'.join(lines).strip()


TAG_RE = re.compile(r'【(答案|解析|分析|详解|点睛|解答|考点|专题)】')


def _split_tag_sections(text):
    """按【答案】/【解析】等标记切分一行，返回 [(kind, content)]。"""
    matches = list(TAG_RE.finditer(text or ''))
    if not matches:
        return [('stem', (text or '').strip())] if (text or '').strip() else []
    sections = []
    pos = 0
    for match in matches:
        before = (text[pos:match.start()] or '').strip()
        if before:
            sections.append(('stem', before))
        sections.append(('answer' if match.group(1) == '答案' else 'analysis', ''))
        pos = match.end()
    tail = (text[pos:] or '').strip()
    if tail:
        sections.append(('answer' if matches[-1].group(1) == '答案' else 'analysis', tail))
    return sections


def _save_images(target, infos, store_image, state):
    """按每类最多 3 张的规则保存图片，返回实际加入的 URL。"""
    if not infos:
        return
    for info in infos:
        if len(target) >= MAX_PER_SECTION:
            state['extra_images'] += 1
            continue
        url = store_image(info)
        if url and url not in target:
            target.append(url)


def _append_text(existing, addition):
    addition = (addition or '').strip()
    if not addition:
        return existing or ''
    if not existing:
        return addition
    if addition in existing:
        return existing
    return existing + '\n' + addition


def _append_line_to_question(question, text, images, store_image, state):
    """把一行文本归入题干/答案/解析，并把该行图片放到对应图片组。"""
    text = (text or '').strip()
    if not text and not images:
        return
    matches = list(TAG_RE.finditer(text)) if text else []
    if not matches:
        phase = question['phase']
        if phase == 'answer' and re.match(r'^解(?:答)?\s*[:：]', text):
            phase = 'analysis'
            question['phase'] = phase
        if phase == 'answer':
            question['answer_lines'].append(text)
            _save_images(question['answer_images'], images, store_image, state)
        elif phase == 'analysis':
            question['analysis_lines'].append(text)
            _save_images(question['analysis_images'], images, store_image, state)
        else:
            if text:
                question['stem_lines'].append(text)
            _save_images(question['title_images'], images, store_image, state)
        return
    pos = 0
    phase = question['phase']
    for match in matches:
        before = (text[pos:match.start()] or '').strip()
        if before:
            if phase == 'answer':
                question['answer_lines'].append(before)
            elif phase == 'analysis':
                question['analysis_lines'].append(before)
            else:
                question['stem_lines'].append(before)
        phase = 'answer' if match.group(1) == '答案' else 'analysis'
        question['phase'] = phase
        pos = match.end()
    tail = (text[pos:] or '').strip()
    if tail:
        (question['analysis_lines'] if phase == 'analysis' else question['answer_lines']).append(tail)
    if phase == 'analysis':
        _save_images(question['analysis_images'], images, store_image, state)
    else:
        _save_images(question['answer_images'], images, store_image, state)


def _new_question(number):
    return {
        'number': number,
        'phase': 'stem',
        'stem_lines': [],
        'title_images': [],
        'answer_lines': [],
        'analysis_lines': [],
        'answer_images': [],
        'analysis_images': [],
    }


def _parse_answer_block(block):
    """把答案区的若干行拆成答案/解析文本与图片。"""
    parts = block.get('parts', [])
    has_tag = any(TAG_RE.search(part.get('text') or '') for part in parts)
    answer_lines, analysis_lines = [], []
    answer_infos, analysis_infos = [], []
    phase = 'answer'
    seen_tag = False
    for part in parts:
        text = (part.get('text') or '').strip()
        images = part.get('images') or []
        matches = list(TAG_RE.finditer(text)) if text else []
        if not matches:
            if has_tag and not seen_tag:
                # 分隔答案前重复出现的题目/选项，不并入答案。
                continue
            if seen_tag and phase == 'answer' and re.match(r'^解(?:答)?\s*[:：]', text):
                phase = 'analysis'
            if text:
                (analysis_lines if phase == 'analysis' else answer_lines).append(text)
            (analysis_infos if phase == 'analysis' else answer_infos).extend(images)
            continue
        pos = 0
        for match in matches:
            before = (text[pos:match.start()] or '').strip()
            if before:
                if seen_tag:
                    (analysis_lines if phase == 'analysis' else answer_lines).append(before)
                # 未出现任何答案标记前的文本是重复题干，直接忽略。
            phase = 'answer' if match.group(1) == '答案' else 'analysis'
            seen_tag = True
            pos = match.end()
        tail = (text[pos:] or '').strip()
        if tail:
            (analysis_lines if phase == 'analysis' else answer_lines).append(tail)
        (analysis_infos if phase == 'analysis' else answer_infos).extend(images)
    return {
        'answer_text': _clean_solution_text('\n'.join(answer_lines)),
        'analysis_text': _clean_solution_text('\n'.join(analysis_lines)),
        'answer_images': answer_infos,
        'analysis_images': analysis_infos,
    }


def _merge_answer_block(question, block, store_image, state):
    parsed = _parse_answer_block(block)
    question['answer_lines'].append(parsed['answer_text']) if parsed['answer_text'] else None
    question['analysis_lines'].append(parsed['analysis_text']) if parsed['analysis_text'] else None
    _save_images(question['answer_images'], parsed['answer_images'], store_image, state)
    _save_images(question['analysis_images'], parsed['analysis_images'], store_image, state)


def _finalize_questions(questions, store_image, state):
    result = []
    for q in questions:
        options = []
        kept_lines = []
        for line_text in q['stem_lines']:
            candidate = _clean_text(line_text)
            if not candidate:
                continue
            if len(candidate) <= 12 and DIAGRAM_TOKEN_LINE.match(candidate):
                # PDF 图中 A/B/C、1/2/3 等标注经常被单独抽成一行，不并入题干。
                continue
            if DIAGRAM_CN_LABEL.match(candidate):
                # 图注里的“甲/乙/丙/丁”“小齿轮”“链条”等也不并入题干。
                continue
            if OPTION_START.match(candidate):
                pieces = [piece.strip() for piece in OPTION_SPLIT.split(candidate) if piece.strip()]
                for piece in pieces:
                    if OPTION_START.match(piece):
                        options.append(piece)
                    elif options:
                        options[-1] = (options[-1] + ' ' + piece).strip()
            elif options:
                # 多行选项的续行归入最后一个选项，而不是混回题干。
                options[-1] = (options[-1] + ' ' + candidate).strip()
            else:
                kept_lines.append(line_text)
        title_text = '\n'.join(kept_lines).strip()
        title_images = q['title_images']
        correct_answer = _clean_solution_text('\n'.join(line for line in q['answer_lines'] if line))
        analysis = _clean_solution_text('\n'.join(line for line in q['analysis_lines'] if line))
        if not title_text and not title_images and not options:
            continue
        result.append({
            'title_text': title_text,
            'title_image': title_images[0] if title_images else '',
            'title_images': title_images,
            'options': options,
            'correct_answer': correct_answer,
            'analysis': analysis,
            'answer_images': q['answer_images'],
            'analysis_images': q['analysis_images'],
        })
    return result


def _normalize_choice_answer(value):
    value = (value or '').translate(str.maketrans('ＡＢＣＤ', 'ABCD')).upper()
    return re.sub(r'[^A-D]', '', value)


def _number_tokens(text):
    value = _clean_text(text)
    if not value:
        return []
    parts = [part for part in re.split(r'[\s,，、]+', value) if part]
    if parts and all(re.fullmatch(r'\d{1,3}', part) for part in parts):
        return [int(part) for part in parts]
    return []


def _choice_tokens(text):
    value = _clean_text(text).translate(str.maketrans('ＡＢＣＤ', 'ABCD')).upper()
    if not value:
        return []
    parts = [part for part in re.split(r'[\s,，、;；]+', value) if part]
    if parts and all(re.fullmatch(r'[A-D]{1,6}', part) for part in parts):
        return [_normalize_choice_answer(part) for part in parts]
    return []


def _compact_answer_tokens(text, remaining):
    compact = re.sub(r'[\s,，、;；]+', '', _clean_text(text)).translate(str.maketrans('ＡＢＣＤ', 'ABCD')).upper()
    if remaining > 0 and re.fullmatch(r'[A-D]+', compact) and len(compact) == remaining:
        return list(compact)
    return None


def _build_questions(lines, store_image, state):
    questions = []
    answer_blocks = []
    choice_answers = []
    figure_caption_images = {}
    mode = 'questions'
    current = None
    current_answer = None
    table_phase = None
    table_numbers = []
    table_answer_tokens = []

    def finish_answer():
        nonlocal current_answer
        current_answer = None

    def flush_table():
        nonlocal table_phase, table_numbers, table_answer_tokens
        if table_phase == 'answers' and table_numbers and table_answer_tokens:
            for idx in range(min(len(table_numbers), len(table_answer_tokens))):
                answer = _normalize_choice_answer(table_answer_tokens[idx])
                if answer:
                    choice_answers.append((table_numbers[idx], answer))
        table_phase = None
        table_numbers = []
        table_answer_tokens = []

    for line in lines:
        text = _clean_text(line.get('text'))
        images = line.get('images') or []
        if not text and not images:
            continue

        # 图号说明（图19/图20）只作为图片定位线索保留，不并进题干文字。
        caption = FIGURE_CAPTION.match(text) if text else None
        if caption:
            number = int(caption.group(1))
            key = (mode, number)
            item = figure_caption_images.setdefault(
                key, {'infos': [], 'fallback': current if mode == 'questions' else None})
            item['infos'].extend(images)
            if mode == 'questions' and item['fallback'] is None:
                item['fallback'] = current
            continue

        if mode == 'answers':
            # 选择题答案表：题号 / 1 2 3 ... / 答案 / C C D ...
            if CHOICE_TABLE_HEADER.match(text):
                flush_table()
                finish_answer()
                table_phase = 'numbers'
                table_numbers = []
                table_answer_tokens = []
                continue
            if ANSWERS_ROW.match(text):
                if table_phase == 'numbers':
                    table_phase = 'answers'
                    table_answer_tokens = []
                else:
                    flush_table()
                    finish_answer()
                continue
            if table_phase == 'numbers':
                numbers = _number_tokens(text)
                if numbers:
                    table_numbers.extend(numbers)
                    continue
                table_phase = None
                table_numbers = []
                table_answer_tokens = []
            if table_phase == 'answers':
                if QUESTION_MARK.match(text) or HEADING_MARK.match(text) or _is_answer_section(text):
                    flush_table()
                else:
                    remaining = max(len(table_numbers) - len(table_answer_tokens), 0)
                    tokens = _compact_answer_tokens(text, remaining)
                    if tokens is None:
                        tokens = _choice_tokens(text)
                    if tokens:
                        table_answer_tokens.extend(tokens)
                        if len(table_answer_tokens) >= len(table_numbers):
                            flush_table()
                        continue
                    flush_table()

            if _is_exam_metadata_line(text):
                continue
            if _is_answer_section(text):
                finish_answer()
                continue
            if HEADING_MARK.match(text):
                finish_answer()
                continue
            if NOISE_LINE.search(text):
                continue
            marker = QUESTION_MARK.match(text)
            if marker:
                number = int(marker.group(1))
                rest = text[marker.end():].strip()
                current_answer = {'number': number, 'parts': []}
                answer_blocks.append(current_answer)
                if rest or images:
                    current_answer['parts'].append({'text': rest, 'images': images})
                continue
            if current_answer is None:
                # 没有编号的答案区内容暂不强行匹配，避免把卷头说明当答案。
                continue
            current_answer['parts'].append({'text': text, 'images': images})
            continue

        if _is_answer_section(text) and not QUESTION_MARK.match(text):
            finish_answer()
            flush_table()
            # 个别试卷在答案区标题前还有卷名/日期残留，不能留在最后一道题题干里。
            if current is not None:
                while current['stem_lines'] and _is_exam_metadata_line(current['stem_lines'][-1]):
                    current['stem_lines'].pop()
            current = None
            mode = 'answers'
            continue
        if _is_exam_metadata_line(text):
            continue
        marker = QUESTION_MARK.match(text)
        if marker:
            number = int(marker.group(1))
            rest = text[marker.end():].strip()
            if NOTICE_LINE.search(rest) and len(rest) < 160:
                # 卷头注意事项里的编号不是题目
                continue
            current = _new_question(number)
            questions.append(current)
            _append_line_to_question(current, rest, images, store_image, state)
            continue
        if NOISE_LINE.search(text):
            continue
        if HEADING_MARK.match(text):
            continue
        if current is None:
            continue
        _append_line_to_question(current, text, images, store_image, state)

    finish_answer()
    flush_table()

    # 将独立答案区的块与同题号（或顺序）题目合并；重复题号按出现顺序配对。
    by_number = {}
    for question in questions:
        by_number.setdefault(question['number'], []).append(question)
    used_questions = set()
    unnumbered_blocks = []
    for block in answer_blocks:
        number = block.get('number')
        if number is None:
            unnumbered_blocks.append(block)
            continue
        target = next((q for q in by_number.get(number, []) if id(q) not in used_questions), None)
        if target is None:
            continue
        used_questions.add(id(target))
        _merge_answer_block(target, block, store_image, state)

    # 选择题答案表按题号入题；未被答案块占用的同号题优先配对。
    for number, answer in choice_answers:
        target = next((q for q in by_number.get(number, [])
                       if id(q) not in used_questions and not q['answer_lines']), None)
        if target is None:
            target = next((q for q in by_number.get(number, []) if id(q) not in used_questions), None)
        if target is None:
            continue
        used_questions.add(id(target))
        target['answer_lines'].append(answer)

    for block in unnumbered_blocks:
        target = next((q for q in questions
                       if id(q) not in used_questions and not q['answer_lines']), None)
        if target is None:
            target = next((q for q in questions if id(q) not in used_questions), None)
        if target is None:
            continue
        used_questions.add(id(target))
        _merge_answer_block(target, block, store_image, state)

    # 图号说明处的图片按题干/答案中的“图N”引用回填到真正对应题目。
    for (scope, number), item in figure_caption_images.items():
        infos = item.get('infos') or []
        if not infos:
            continue
        pattern = re.compile(r'图\s*%d(?!\d)' % number)
        if scope == 'questions':
            target = next((q for q in questions
                           if any(pattern.search(line) for line in q['stem_lines'])), None)
            if target is None:
                target = item.get('fallback')
            if target is None:
                state['unassigned_images'] += len(infos)
                continue
            _save_images(target['title_images'], infos, store_image, state)
        else:
            target = next((q for q in questions
                           if any(pattern.search(line) for line in (q['answer_lines'] + q['analysis_lines']))), None)
            if target is None:
                state['unassigned_images'] += len(infos)
                continue
            image_field = 'analysis_images' if target['analysis_lines'] else 'answer_images'
            _save_images(target[image_field], infos, store_image, state)

    result = _finalize_questions(questions, store_image, state)
    if result:
        return result

    # 兜底：整卷没有可识别的题号时，不让纯图片/无编号文本直接丢失。
    fallback = []
    plain_lines = []
    for line in lines:
        text = _clean_text(line.get('text'))
        images = line.get('images') or []
        caption = FIGURE_CAPTION.match(text) if text else None
        if caption:
            if images:
                if fallback:
                    _save_images(fallback[-1]['title_images'], images, store_image, state)
                else:
                    q = _new_question(None)
                    _save_images(q['title_images'], images, store_image, state)
                    fallback.append(q)
            continue
        if NOISE_LINE.search(text) or HEADING_MARK.match(text) or _is_exam_metadata_line(text):
            continue
        if images:
            q = _new_question(None)
            if text:
                q['stem_lines'].append(text)
            _save_images(q['title_images'], images, store_image, state)
            fallback.append(q)
        elif text:
            plain_lines.append(text)
    if not fallback and plain_lines:
        q = _new_question(None)
        q['stem_lines'] = plain_lines
        fallback.append(q)
    return _finalize_questions(fallback, store_image, state)


def parse_docx_document(path, store_image):
    document = docx.Document(path)
    state = _new_state()
    lines = _docx_lines(document, state)
    questions = _build_questions(lines, store_image, state)
    return {'questions': questions, 'notices': _notices(state), 'mode': '文本提取'}


def looks_garbled(text):
    nonspace = ''.join(ch for ch in text if not ch.isspace())
    if len(nonspace) < 30:
        return False
    cjk = sum(1 for ch in nonspace if '\u4e00' <= ch <= '\u9fff')
    digits = sum(1 for ch in nonspace if ch.isascii() and ch.isdigit())
    letters = sum(1 for ch in nonspace if ch.isascii() and ch.isalpha())
    sym = sum(1 for ch in nonspace if ch.isascii() and not ch.isalnum())
    bad = sum(1 for ch in nonspace if (ord(ch) < 32 and ch not in '\n\r\t') or ch in '\ufffd\u25a1'
              or 0xE000 <= ord(ch) <= 0xF8FF)
    # 注意：不少正常中文数学卷也含大量控制/私用区字符（公式字体映射），
    # 因此乱码比例只用 Latin-1 异常字符，不把 bad 混进来，避免误触发整卷 OCR。
    weird = sum(1 for ch in nonspace if (0xA0 < ord(ch) <= 0xFF and ch != '\u00a0') or 0x80 <= ord(ch) <= 0x9F)
    total = len(nonspace)
    pure = (cjk + letters + digits) / total
    sym_ratio = sym / total
    weird_ratio = weird / total
    return pure < 0.45 or sym_ratio > 0.30 or weird_ratio > 0.05


def _extract_pdf_normal(path):
    document = pymupdf_open(path)
    try:
        text = '\n'.join(page.get_text() for page in document)
        return text
    finally:
        document.close()


def pymupdf_open(path):
    import pymupdf
    return pymupdf.open(path)


def _pdf_ocr_text(path, ocr_fn, dpi=200):
    import pymupdf
    document = pymupdf.open(path)
    texts = []
    try:
        with tempfile.TemporaryDirectory(prefix='wrongbook_ocr_') as directory:
            for idx, page in enumerate(document):
                pix = page.get_pixmap(dpi=dpi)
                img_path = os.path.join(directory, f'page_{idx}.png')
                pix.save(img_path)
                texts.append(ocr_fn(img_path) or '')
    finally:
        document.close()
    return '\n'.join(texts).strip()


def parse_pdf_document(path, store_image, ocr_fn=None, ocr_available=False):
    import pymupdf
    document = pymupdf.open(path)
    state = _new_state()
    try:
        page_count = len(document)
        raw_text = '\n'.join(page.get_text() for page in document)
        nonspace_len = len(re.sub(r'\s+', '', raw_text))
        scanned = nonspace_len < max(10, page_count * 10)
        garbled = looks_garbled(raw_text)
        if scanned or garbled:
            if ocr_fn is not None and ocr_available:
                ocr_text = _pdf_ocr_text(path, ocr_fn)
                if ocr_text.strip():
                    ocr_lines = [{'text': line, 'images': []} for line in ocr_text.splitlines() if line.strip()]
                    questions = _build_questions(ocr_lines, store_image, state)
                    return {'questions': questions, 'notices': _notices(state), 'mode': 'OCR 识别'}
            if garbled:
                lines = _pdf_lines(document, state, extract_images=False)
                questions = _build_questions(lines, store_image, state)
                return {'questions': questions, 'notices': _notices(state, ocr_unavailable=True), 'mode': '文本提取（质量较低）'}
        lines = _pdf_lines(document, state, extract_images=True)
        questions = _build_questions(lines, store_image, state)
        return {'questions': questions,
                'notices': _notices(state, ocr_unavailable=bool(scanned or garbled)),
                'mode': '文本提取'}
    finally:
        document.close()


def split_ocr_or_plain_text(text, store_image=None):
    state = _new_state()
    lines = [{'text': line, 'images': []} for line in (text or '').splitlines()]
    return _build_questions(lines, store_image or (lambda info: ''), state)


def convert_doc_to_docx(source_path, destination_path):
    """用纯 Python 的 msdoc2docx 转换旧版 Word 文件，不依赖 Word/COM。"""
    try:
        import doc2docx
    except ImportError as exc:
        raise ValueError(
            '服务器未安装旧版 .doc 转换组件，请运行 pip install msdoc2docx 后重启服务，'
            '或将文件另存为 .docx 后上传'
        ) from exc
    try:
        with open(source_path, 'rb') as source:
            if source.read(8) != b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':
                raise ValueError('文件内容与扩展名不符，已拒绝上传')
    except OSError as exc:
        raise ValueError('无法读取 .doc 文件') from exc
    try:
        doc2docx.convert(source_path, destination_path)
    except Exception as exc:
        message = str(exc)
        if 'frame height has an invalid value' not in message and 'frame width is outside' not in message:
            raise ValueError('旧版 .doc 解析失败，请确认文件可正常打开，或另存为 .docx 后重试') from exc
        # 少量历史试卷的段落框高/宽超出规范范围，msdoc2docx 会因此整份拒绝。
        # 重试时仅忽略这两个排版属性，正文和图片仍按纯 Python 流程转换。
        try:
            _convert_doc_without_invalid_frame(doc2docx, source_path, destination_path)
        except Exception as retry_exc:
            raise ValueError('旧版 .doc 解析失败，请确认文件可正常打开，或另存为 .docx 后重试') from retry_exc
    if not os.path.isfile(destination_path) or os.path.getsize(destination_path) == 0:
        raise ValueError('旧版 .doc 转换结果为空，请另存为 .docx 后重试')


def _convert_doc_without_invalid_frame(doc2docx, source_path, destination_path):
    import doc2docx.msdoc.formatting as formatting
    import doc2docx.msdoc.sprm as sprm
    if os.path.exists(destination_path):
        try:
            os.remove(destination_path)
        except OSError:
            pass
    original = formatting.apply_paragraph_modifiers

    def lenient(modifiers, **kwargs):
        try:
            return original(modifiers, **kwargs)
        except Exception as exc:
            if ('frame height has an invalid value' not in str(exc)
                    and 'frame width is outside' not in str(exc)):
                raise
            filtered = tuple(
                modifier for modifier in modifiers
                if getattr(modifier, 'opcode', None) not in (0x442B, 0x841A)
            )
            return original(filtered, **kwargs)

    with _DOC_FALLBACK_LOCK:
        old_sprm = getattr(sprm, 'apply_paragraph_modifiers', None)
        formatting.apply_paragraph_modifiers = lenient
        if old_sprm is not None:
            sprm.apply_paragraph_modifiers = lenient
        try:
            doc2docx.convert(source_path, destination_path)
        finally:
            formatting.apply_paragraph_modifiers = original
            if old_sprm is not None:
                sprm.apply_paragraph_modifiers = old_sprm


def parse_document_file(path, ext, store_image, ocr_fn=None, ocr_available=False):
    ext = (ext or '').lower()
    if ext == '.pdf':
        return parse_pdf_document(path, store_image, ocr_fn=ocr_fn, ocr_available=ocr_available)
    if ext == '.docx':
        return parse_docx_document(path, store_image)
    if ext == '.doc':
        with tempfile.TemporaryDirectory(prefix='wrongbook_doc_') as directory:
            converted = os.path.join(directory, 'converted.docx')
            convert_doc_to_docx(path, converted)
            return parse_docx_document(converted, store_image)
    raise ValueError('只支持 PDF、DOCX、DOC 文件')
