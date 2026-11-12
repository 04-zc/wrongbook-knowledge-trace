"""仅在明确确认后运行：备份真实数据库，并只保留指定账号。"""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--keep-user', required=True)
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
root = Path(__file__).resolve().parent.parent
with sqlite3.connect(root / 'data.db', timeout=15) as connection:
    user = connection.execute('SELECT id FROM users WHERE username=?', (args.keep_user,)).fetchone()
    if not user:
        raise SystemExit('保留账号不存在，未执行清理')
    uid = user[0]
    tables = [row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")]
    owned_tables = [table for table in tables if 'user_id' in {
        row[1] for row in connection.execute('PRAGMA table_info("' + table.replace('"', '""') + '")')
    }]
    print('keep_user_id:', uid)
    print('remove_accounts:', connection.execute('SELECT count(*) FROM users WHERE id != ?', (uid,)).fetchone()[0])
    if not args.apply:
        raise SystemExit('只读预览；添加 --apply 才会执行')
    backup_dir = root / 'backups'
    backup_dir.mkdir(exist_ok=True)
    backup = backup_dir / ('before_test_cleanup_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.db')
    # SQLite 备份接口包含 WAL 中尚未写回主文件的数据，避免普通复制漏掉最近修改。
    with sqlite3.connect(backup) as destination:
        connection.backup(destination)
    print('backup:', backup)
    connection.execute('BEGIN IMMEDIATE')
    try:
        for table in ('question_kp', 'review_logs'):
            connection.execute(f'DELETE FROM {table} WHERE question_id NOT IN (SELECT id FROM questions WHERE user_id=?)', (uid,))
        connection.execute('DELETE FROM question_kp WHERE kp_id NOT IN (SELECT id FROM knowledge_points WHERE user_id=?)', (uid,))
        for table in owned_tables:
            quoted = '"' + table.replace('"', '""') + '"'
            connection.execute(f'DELETE FROM {quoted} WHERE user_id IS NOT ?', (uid,))
        connection.execute('DELETE FROM users WHERE id != ?', (uid,))
        integrity = connection.execute('PRAGMA integrity_check').fetchone()[0]
        if integrity != 'ok':
            raise RuntimeError(integrity)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    print('integrity:', integrity)
    for table in ('users', 'subjects', 'questions', 'knowledge_points'):
        print(table + ':', connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0])
