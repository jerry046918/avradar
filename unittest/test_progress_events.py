"""爬虫级进度事件测试（spec 后端补充①）"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from avradar.progress_tracker import MovieProgress, ProgressTracker


def test_movie_progress_dict_contains_crawlers():
    mp = MovieProgress(dvdid='X', step='s', step_index=0, total_steps=6)
    mp.crawlers.append({'name': 'stub', 'status': 'running', 'detail': ''})
    d = mp.to_dict()
    assert d['crawlers'][0]['name'] == 'stub'


def test_tracker_crawler_done_appends_and_updates():
    t = ProgressTracker()
    t.reset()
    import asyncio
    asyncio.run(t.broadcast_movie_start('X', [], 6))
    asyncio.run(t.broadcast_crawler_done('stub', 'running', ''))
    asyncio.run(t.broadcast_crawler_done('stub', 'ok', ''))
    cur = t.get_progress().current_movie
    assert len(cur.crawlers) == 1          # 同名更新不追加
    assert cur.crawlers[0]['status'] == 'ok'
