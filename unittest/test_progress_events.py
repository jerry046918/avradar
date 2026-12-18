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
    from avradar.core.progress import CallbackProgress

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
    from avradar.core.progress import CallbackProgress
    got = []
    async def cb(data): got.append(data)
    cp = CallbackProgress(cb)
    cp.crawler_done('stub', 'failed', '受限')
    cp.close()
    assert got[-1]['type'] == 'crawler_done' and got[-1]['name'] == 'stub'


def test_parallel_crawler_emits_per_crawler_events(monkeypatch):
    """桩爬虫一成一败：事件序列 running→ok / running→failed，失败原因保留"""
    import types
    from types import SimpleNamespace
    import avradar.core.crawler as C
    from avradar.datatype import Movie

    ok_mod = types.ModuleType('avradar.web.stub_ok')
    ok_mod.parse_data = lambda info: setattr(info, 'url', 'x')
    bad_mod = types.ModuleType('avradar.web.stub_bad')
    def boom(info): raise C.SitePermissionError('需要cookie')
    bad_mod.parse_data = boom
    monkeypatch.setitem(sys.modules, 'avradar.web.stub_ok', ok_mod)
    monkeypatch.setitem(sys.modules, 'avradar.web.stub_bad', bad_mod)

    cfg = SimpleNamespace(
        crawler=SimpleNamespace(selection={'normal': ['stub_ok', 'stub_bad']},
                                required_keys=[], early_exit=True),
        network=SimpleNamespace(retry=1, timeout=SimpleNamespace(total_seconds=lambda: 1)))
    monkeypatch.setattr(C, 'Cfg', lambda: cfg)

    movie = Movie('X-1'); movie.data_src = 'normal'   # task_manager.py 同款构造模式
    events = []
    C.parallel_crawler(movie, crawler_hook=lambda n, s, d: events.append((n, s, d)))
    by_name = {}
    for n, s, d in events: by_name.setdefault(n, []).append(s)
    assert by_name['stub_ok'] == ['running', 'ok']
    assert by_name['stub_bad'] == ['running', 'failed']
    assert any(d == '需要cookie' for _, s, d in events if s == 'failed')


def test_callback_progress_send_after_close_drops_event():
    """close 后协程回调事件被丢弃：回调不触发，也不滞留在已死转发线程的队列里"""
    from avradar.core.progress import CallbackProgress
    got = []
    async def cb(data): got.append(data)
    cp = CallbackProgress(cb)
    cp.close()
    cp._send({'type': 'crawler_done', 'name': 'x', 'status': 'ok'})   # 不应抛异常
    assert got == []                  # 回调不被调用
    assert cp._queue.qsize() == 0     # 事件被显式丢弃，而非入队后无人消费


def test_scrape_movies_end_batch_called_when_hook_raises(monkeypatch):
    """循环外异常（hook.movie_complete 自身抛错）也要经 finally 回收批次（end_batch）"""
    import pytest
    from types import SimpleNamespace
    import avradar.core.pipeline as P
    from avradar.datatype import Movie

    calls = []

    class ExplodingHook:
        def begin_batch(self, movies): calls.append('begin_batch')
        def begin_movie(self, *a, **k): pass
        def step(self, *a, **k): pass
        def advance(self): pass
        def crawler_bar(self): return None
        def crawler_done(self, *a, **k): pass
        def movie_complete(self, *a, **k): raise RuntimeError('hook 崩溃')
        def end_batch(self): calls.append('end_batch')

    def fake_parallel_crawler(movie, tqdm_bar=None, crawler_hook=None):
        raise RuntimeError('抓取失败')

    cfg = SimpleNamespace(
        translator=SimpleNamespace(engine=''),
        summarizer=SimpleNamespace(extra_fanarts=SimpleNamespace(enabled=False)))
    monkeypatch.setattr(P, 'Cfg', lambda: cfg)
    monkeypatch.setattr(P, 'ensure_alias_map_loaded', lambda: None)
    monkeypatch.setattr(P, 'parallel_crawler', fake_parallel_crawler)

    with pytest.raises(RuntimeError):
        P._scrape_movies([Movie('X-1')], ExplodingHook())
    assert calls == ['begin_batch', 'end_batch']


def test_callback_progress_complete_carries_subtitle_files():
    """随影片转移的外挂字幕源路径进入 movie_complete 事件；没有字幕时不带该字段"""
    from avradar.core.progress import CallbackProgress
    from avradar.datatype import Movie
    got = []
    cp = CallbackProgress(lambda data: got.append(data))
    with_subs = Movie('X-1')
    with_subs.subtitle_files = ['/in/X-1.chs.srt']
    cp.movie_complete(with_subs, 'X-1', success=True, save_dir='/o/X-1')
    cp.movie_complete(Movie('X-2'), 'X-2', success=True, save_dir='/o/X-2')
    cp.close()
    assert got[0]['subtitle_files'] == ['/in/X-1.chs.srt']
    assert 'subtitle_files' not in got[1]
