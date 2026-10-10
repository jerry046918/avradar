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


def test_callback_progress_threadsafe_forwarding():
    """N 线程并发 _send 协程回调：事件全到、串行执行（转发器单线程单 loop）"""
    import threading, asyncio
    from avradar.__main__ import CallbackProgress

    received, loop_ids = [], set()

    async def cb(data):
        received.append(data['payload'])
        loop_ids.add(id(asyncio.get_running_loop()))

    cp = CallbackProgress(cb)
    def fire(i):
        cp._send({'payload': i})
    threads = [threading.Thread(target=fire, args=(i,)) for i in range(20)]
    [t.start() for t in threads]; [t.join() for t in threads]
    cp.close()   # 停转发线程

    assert sorted(received) == list(range(20))   # 不丢事件
    assert len(loop_ids) == 1                    # 单一事件循环


def test_callback_progress_crawler_done_event():
    import asyncio
    from avradar.__main__ import CallbackProgress
    got = []
    async def cb(data): got.append(data)
    cp = CallbackProgress(cb)
    cp.crawler_done('stub', 'failed', '受限')
    cp.close()
    assert got[-1]['type'] == 'crawler_done' and got[-1]['name'] == 'stub'
