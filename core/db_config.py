# Database configuration
# 数据库路径已迁移到D盘

import os

# 数据库路径
DB_PATH = './data/openclaw.db'

# 确保目录存在
def ensure_db_dir():
    db_dir = os.path.dirname(DB_PATH)
    if not os.path.exists(db_dir):
        os.makedirs(db_dir)
    return DB_PATH
