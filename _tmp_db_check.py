import sqlite3, json
from pathlib import Path

cfg = json.loads(Path('config/kb_ingest.json').read_text(encoding='utf-8'))
db = Path(cfg['runtime']['state_db'])
print(f'DB: {db}')
print(f'存在: {db.exists()}')

if db.exists():
    conn = sqlite3.connect(str(db))
    print('\n表结构:')
    for row in conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='jobs'"):
        print(row[0])

    print('\n状态分布:')
    for row in conn.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status ORDER BY COUNT(*) DESC"):
        print(f'  {row[0]}: {row[1]}')

    print('\n非成功记录 (前10条):')
    for row in conn.execute("SELECT aweme_id, status, error_message, media_path, updated_at FROM jobs WHERE status NOT IN ('kb_exported', 'duplicate_skipped') ORDER BY updated_at DESC LIMIT 10"):
        print(f'  aweme_id={row[0]}, status={row[1]}, error={(row[2] or "")[:60]}, updated={row[4]}')

    conn.close()
