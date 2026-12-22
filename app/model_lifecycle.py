"""控制器持有唯一引擎，录音和本地任务共享加载状态。"""
import logging
import threading

from . import online_asr
from .asr import ModelMissing

log = logging.getLogger("cetoura")


class ModelLifecycle:
    def _model_pending(self):
        if online_asr.remote(self.cfg):
            return False
        worker = self.engine.gpu
        return not self.engine.loaded or (worker is not None and worker.state == "loading")

    def _ready_segment(self, session, samples, stats=None):
        # 只在分段工作线程等待。GPU 自带启动超时；取消后不再提交片段。
        while self._loading and self._loading.is_alive():
            if session != self.session:
                return ""
            self._loading.join(.1)
        if not self.engine.loaded:
            raise ModelMissing("本地模型加载失败，录音尚可重试")
        worker = self.engine.gpu
        while worker is not None and worker.state == "loading":
            if session != self.session or worker.started.wait(.1):
                break
        if session != self.session:
            return ""
        return self.engine.decode_segment(samples, **({"stats": stats} if stats else {}))

    def _should_preload(self):
        if online_asr.remote(self.cfg):
            return (not online_asr.streaming(self.cfg) and self.cfg.get("partial_enabled")
                    and self.cfg.get("overlay_enabled", True) and online_asr.local_files(self.cfg))
        return self.cfg.get("preload_local", True) is True

    def _begin_load(self):
        if self._loading is not None and self._loading.is_alive():
            return
        self._loading = threading.Thread(target=self._safe_load, daemon=True)
        self._loading.start()

    def _safe_load(self) -> None:
        if online_asr.streaming(self.cfg):
            # 实时方案由服务端生成预览和定稿。只有回退时才需要加载本地模型。
            return
        if online_asr.remote(self.cfg) and (not self.cfg.get("partial_enabled") or
                                            not online_asr.local_files(self.cfg)):
            return
        try:
            self.engine.load()
            if self.state != "idle":
                return
            if self.engine.cfg.get("qwen_final") and self.engine._final is None and self.engine.gpu is None:
                self.post("notice", "千问模型加载失败，暂用快速模型")
            if self.cfg.get("partial_enabled") and self.cfg.get("stream_preview") and not self.engine.streaming:
                self.post("notice", "流式预览加载失败，暂用快速模型")
            log.info("模型已重新加载，定稿 %s，流式预览 %s",
                     "Qwen3-ASR" if self.engine._final else self.cfg["engine"], self.engine.streaming)
        except Exception as exc:  # noqa: BLE001
            log.exception("重新加载模型失败")
            if self.state == "idle":
                self.post("notice", str(exc))

    def reload_model(self) -> None:
        self.engine.close()
        self.game.watch.refresh()
        if not online_asr.streaming(self.cfg):
            self.overlay.flash("重新加载模型…")
        self._begin_load()
