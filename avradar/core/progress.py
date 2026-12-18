"""进度钩子：CLI(tqdm) 与 WebUI(回调) 两种适配器，事件契约见 webui/js/ws.js"""
import asyncio
import queue
import threading
import logging

from tqdm import tqdm

logger = logging.getLogger('main')  # 沿用重构前的日志通道名，保持日志输出不变


class TqdmProgress:
    """CLI(终端 tqdm)进度适配器"""
    def __init__(self):
        self.outer = None
        self.inner = None

    def begin_batch(self, movies):
        self.outer = tqdm(movies, desc='整理影片', ascii=True, leave=False)

    def begin_movie(self, movie, movie_id, filenames, total_steps):
        self.inner = tqdm(total=total_steps, desc='步骤', ascii=True, leave=False)

    def step(self, index, name):
        if self.inner:
            self.inner.set_description(name)

    def advance(self):
        if self.inner:
            self.inner.update()

    def crawler_bar(self):
        return self.inner

    def crawler_done(self, *args, **kwargs):
        """协议兼容：CLI 终端模式不消费爬虫级事件（进度仍由 tqdm 描述展示）"""
        pass

    def movie_complete(self, movie, movie_id, success, save_dir=None,
                       already_exists=False, error=None):
        if self.inner:
            self.inner.close()
            self.inner = None
        if self.outer:
            self.outer.update()

    def end_batch(self):
        if self.outer:
            self.outer.close()
            self.outer = None


class CallbackProgress:
    """WebUI(进度回调)适配器；事件名与 payload 契约与前端 webui/js/ws.js 的 progress 消息保持一致"""
    def __init__(self, progress_callback):
        self.cb = progress_callback
        self._queue = queue.Queue()
        self._closed = threading.Event()
        self._is_coro = asyncio.iscoroutinefunction(progress_callback)
        # 转发线程在 __init__ 里即刻启动（懒启动在爬虫线程并发触发时存在双建竞态）
        self._fwd_thread = threading.Thread(target=self._forward, daemon=True)
        self._fwd_thread.start()

    def _forward(self):
        """单线程单事件循环串行跑协程回调，替代原先每次调用新建 event loop 的写法
        （跨 loop 并发会破坏 tracker 的 asyncio.Lock）。
        循环只认 None 哨兵退出：close() 先入队哨兵再置位，保证哨兵之前的事件全被排干"""
        loop = asyncio.new_event_loop()
        try:
            while True:
                data = self._queue.get()
                if data is None:
                    break
                try:
                    loop.run_until_complete(self.cb(data))
                except Exception as e:
                    logger.debug(f"进度回调失败: {e}")
        finally:
            loop.close()

    def _send(self, data):
        if not self.cb:
            return
        if self._is_coro:
            if self._closed.is_set():
                # close 后转发线程即将退出/已退出，入队只会无声丢失，这里显式丢弃
                logger.debug('进度回调已关闭，丢弃事件: %s', data.get('type'))
                return
            self._queue.put(data)          # 协程回调一律入队，由转发线程串行执行
        else:
            try:                            # 同步回调（定时任务路径）就地调用，语义不变
                self.cb(data)
            except Exception as e:
                logger.debug(f"进度回调失败: {e}")

    def close(self):
        """停转发线程并等队列排干（测试与 end_batch 调用）"""
        self._closed.set()
        self._queue.put(None)
        self._fwd_thread.join(timeout=5)

    def begin_batch(self, movies):
        pass

    def begin_movie(self, movie, movie_id, filenames, total_steps):
        self._send({
            "type": "movie_start",
            "dvdid": movie_id,
            "files": movie.files,
            "total_steps": total_steps
        })

    def step(self, index, name):
        self._send({"type": "step", "step": name, "step_index": index})

    def advance(self):
        pass

    def crawler_bar(self):
        return None

    def movie_complete(self, movie, movie_id, success, save_dir=None,
                       already_exists=False, error=None):
        data = {"type": "movie_complete", "dvdid": movie_id, "success": success}
        if already_exists:
            data["already_exists"] = True
        if save_dir:
            data["save_dir"] = save_dir
        # 整理时实际生成的basename（含 -UC 等属性后缀），展示层按它精确定位封面
        if getattr(movie, 'basename', None):
            data["basename"] = movie.basename
        # 随影片转移的外挂字幕源路径（删除时用来找回这些文件）
        subtitle_files = getattr(movie, 'subtitle_files', None)
        if subtitle_files:
            data["subtitle_files"] = list(subtitle_files)
        if error:
            data["error"] = error
        self._send(data)

    def stopped(self):
        self._send({"type": "task_stopped", "message": "任务已被用户停止"})

    def crawler_done(self, name, status, detail=''):
        self._send({'type': 'crawler_done', 'name': name, 'status': status, 'detail': detail})

    def end_batch(self):
        self.close()
