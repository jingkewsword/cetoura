"""Manual, session-only CUDA suspension. No GPU polling or config writes."""

from __future__ import annotations

import logging
import threading

from .gpu import FOLDERS, selection
from .vram import VramWatch

log = logging.getLogger("cetoura")


class GameMode:
    def __init__(self, controller):
        self.controller = controller
        self.watch = VramWatch(controller)
        self.enabled = False
        self.pending = False
        self._switching = False

    @property
    def menu_label(self):
        if self._switching:
            return "游戏模式（正在切换）"
        if self.pending:
            return "游戏模式（听写结束后切换，点击撤销）"
        if not self.available:
            return "游戏模式（仅本地 CUDA 定稿可用）"
        return "游戏模式（已暂停 CUDA）" if self.enabled else "游戏模式（暂停 CUDA）"

    @property
    def available(self):
        # Online profiles already disable local CUDA in online_asr.local_config.
        return not self._switching and (
            self.enabled or selection(self.controller.engine.cfg) in FOLDERS
        )

    def _notify(self, message):
        log.info("游戏模式：%s", message)
        try:
            self.controller.tray.notify(message, "鲸尾")
        except Exception:
            log.warning("无法显示游戏模式托盘通知")

    def toggle(self):
        if not self.available:
            return
        self.enabled = not self.enabled
        self.pending = self.enabled != self.controller.engine.game_mode
        self.watch.refresh()
        if not self.pending or self.controller.state != "idle":
            self.controller.tray.update_menu()
        if not self.pending:
            self._notify("已撤销待执行的切换。")
        elif self.controller.state != "idle":
            self._notify("本次听写结束后切换。再次点击可撤销。")

    def apply_if_idle(self):
        c = self.controller
        if not self.pending or c.state != "idle" or self._switching:
            return
        self.pending = False
        self._switching = True
        c.tray.update_menu()
        threading.Thread(target=self._switch, args=(self.enabled,),
                         name="game-mode", daemon=True).start()

    def _switch(self, enabled):
        c = self.controller
        try:
            stopped, worker = c.engine.set_game_mode(enabled)
        except Exception:
            log.exception("切换游戏模式失败")
            c.post("game_changed", (False, None))
            return
        c.post("game_changed", (stopped, worker))
        if worker is not None:
            # Do not hold the engine lock while CUDA warms up. The user can
            # suspend it again, change profiles or quit during this wait.
            worker.started.wait()
            c.post("game_ready", worker)

    def changed(self, stopped, worker):
        self._switching = False
        self.enabled = self.controller.engine.game_mode
        self.watch.refresh()
        self.controller.tray.update_menu()
        if not stopped:
            self._notify("未能确认模型切换完成，请检查识别状态。")
        elif self.enabled:
            self._notify("游戏模式已开启，已暂停 CUDA 定稿。")
        elif worker is not None and worker is self.controller.engine.gpu:
            self._notify("游戏模式已关闭，CUDA 预热期间可用 CPU 听写。")
        else:
            self._notify("游戏模式已关闭，沿用当前听写方案。")

    def ready(self, worker):
        if self.enabled or worker is not self.controller.engine.gpu:
            return
        self.watch.refresh()
        if worker.ready:
            self._notify("已恢复 CUDA 定稿。")
        else:
            self._notify("CUDA 预热失败，继续使用 CPU。可从托盘重新加载模型。")
