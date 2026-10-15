# -*- coding: utf-8 -*-
"""
mascot.py —— 离线 Claude 像素形象：静态品牌图 + 动态帧动画
==========================================================

素材位于 assets/mascot/，只读取，不联网。
静态图来自用户提供的参考图（裁掉白色留白和背景，保留原始颜色/轮廓）。
动态帧由 tools/generate_mascot_motion.py 从“用户提供的正面图”做出少量原创像素编辑，
不包含参考插件 dsh-claude-style 的任何 Clawd 帧图。

显示时用 Tk 的 zoom + subsample 做最近邻缩放：像素边缘保持硬边，不引入
渐变、阴影或平滑插值。不同 DPI 档位使用固定的简单比例：

    品牌静态  front   100% 0.75x / 150% 1x / 200% 1.25x
    动态帧    motion  100% 0.75x / 150% 1x / 200% 1.5x

动态帧状态保存在 assets/mascot/motion.json；每帧的毫秒时长、循环/一次性、
静态降级帧都在那个清单里。播放器只有一个 after 定时器：
    * 每个状态只在需要时懒加载自己的帧；
    * 窗口不可见 / 最小化 / 关闭时暂停并取消定时器；
    * 减少动态效果时只显示当前状态的静态帧，不启动定时器；
    * 所有帧切换都是整数像素最近邻，不重绘、不缩放变形。
"""

import json
import os
import tkinter as tk

import config
from ui import theme


SPRITES = {
    "front": "claude-front.png",
    "side_left": "claude-side-left.png",
    "side_right": "claude-side-right.png",
    "side_left_alt": "claude-side-left-alt.png",
}

# (zoom 倍数, subsample 倍数)：zoom(2).subsample(3) ≈ 0.67x，以此类推。
_FACTORS = {
    "brand": {
        "1x": (3, 4),       # 74x49 -> 56x37（Tk 取整）
        "1.5x": (1, 1),     # 74x49
        "2x": (5, 4),       # 74x49 -> 93x62
    },
    "dynamic": {
        "1x": (3, 4),       # 88x60 -> 66x45
        "1.5x": (1, 1),     # 88x60（150% 下原始帧直接显示，最清晰）
        "2x": (3, 2),       # 88x60 -> 132x90
    },
}

MOTION_STATES = ("idle", "detecting", "connecting", "success", "waiting")


def asset_path(pose: str) -> str:
    """返回某个静态姿态的磁盘路径（供测试和诊断；不访问网络）。"""
    filename = SPRITES[pose]
    return config.mascot_asset(filename)


def motion_manifest_path() -> str:
    """返回动画清单的磁盘路径。"""
    return config.mascot_asset("motion.json")


def _dpi_tier(scale: float = None) -> str:
    """把实际 DPI 比例归到三档，使用预先配好的简单比例。"""
    value = theme.scale() if scale is None else float(scale)
    if value < 1.25:
        return "1x"
    if value < 1.75:
        return "1.5x"
    return "2x"


def factor_for(placement: str, scale: float = None):
    """返回 (zoom, subsample)，便于测试最近邻缩放比例。"""
    return _FACTORS[placement][_dpi_tier(scale)]


def load_source_photo(master: tk.Misc, pose: str = "front"):
    """原尺寸加载；也用于窗口 / 任务栏图标。失败返回 None（不抛错）。"""
    path = asset_path(pose)
    if not os.path.isfile(path):
        return None
    try:
        return tk.PhotoImage(master=master, file=path)
    except (tk.TclError, OSError):
        return None


def _nearest_scale(source: tk.PhotoImage, zoom: int, subsample: int):
    """只做整数倍最近邻缩放，不做平滑插值。"""
    if zoom == subsample:
        return source
    try:
        expanded = source.zoom(zoom, zoom)
        if subsample == 1:
            return expanded
        return expanded.subsample(subsample, subsample)
    except tk.TclError:
        return source


def load_scaled_photo(master: tk.Misc, pose: str, placement: str):
    """按位置与 DPI 档位加载，保留 PhotoImage 透明通道和硬像素边缘。"""
    source = load_source_photo(master, pose)
    if source is None:
        return None
    zoom, subsample = factor_for(placement)
    return _nearest_scale(source, zoom, subsample)


class MascotLabel(tk.Label):
    """只显示一张透明像素图的静态标签（不做动画，不抢焦点）。"""

    def __init__(self, master: tk.Misc, placement: str, poses=("front",),
                 pose: str = "front", bg: str = None):
        self.placement = placement
        self._images = {}
        for name in poses:
            photo = load_scaled_photo(master, name, placement)
            if photo is not None:
                self._images[name] = photo

        self._pose = pose if pose in self._images else next(
            iter(self._images), None)
        background = bg or theme.COLORS["card"]
        options = dict(master=master, bg=background, bd=0,
                       highlightthickness=0, takefocus=0)
        if self._pose is not None:
            options["image"] = self._images[self._pose]
        else:
            # 资源缺失时不崩溃、不显示文字占位，只保留布局空间的高度。
            options.update(text="", width=1, height=1)
        super().__init__(**options)

    @property
    def pose(self):
        return self._pose

    @property
    def loaded(self) -> bool:
        return bool(self._images)

    def set_pose(self, pose: str) -> bool:
        """切换已加载的姿态；缺少该图时保持原姿态。"""
        if pose not in self._images:
            return False
        if pose != self._pose:
            super().configure(image=self._images[pose])
            self._pose = pose
        return True


# ============================================================
# 减少动态效果：Windows 的系统设置 + 可选环境变量
# ============================================================
def system_prefers_reduced_motion() -> bool:
    """
    读取 Windows 的“显示动画”设置（SPI_GETCLIENTAREAANIMATION）。

    只读系统设置，不会修改它。拿不到 API 时返回 False，保持动画可用。
    这与 dsh-claude-style 的 Reduced 选择同义：静态帧代替循环播放。
    """
    try:
        import ctypes
        from ctypes import wintypes

        enabled = wintypes.BOOL()
        ok = ctypes.windll.user32.SystemParametersInfoW(
            0x1042, 0, ctypes.byref(enabled), 0)
        if ok:
            return not bool(enabled.value)
    except Exception:                            # noqa: BLE001
        pass
    return False


def prefers_reduced_motion() -> bool:
    """
    默认跟随 Windows；在启动前设置 ECJTU_REDUCE_MOTION=1/0 可显式覆盖。
    只影响 Claude 帧动画，不影响网络检测、认证、按钮或窗口响应。
    """
    raw = os.environ.get("ECJTU_REDUCE_MOTION", "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    return system_prefers_reduced_motion()


# ============================================================
# 本地帧动画
# ============================================================
def load_motion_manifest():
    """读取并做最小结构校验；缺失 / 损坏时返回 None（界面只用静态品牌图）。"""
    try:
        with open(motion_manifest_path(), "r", encoding="utf-8") as stream:
            data = json.load(stream)
    except (OSError, ValueError, TypeError):
        return None
    states = data.get("states") if isinstance(data, dict) else None
    if not isinstance(states, dict) or "idle" not in states:
        return None
    for name in MOTION_STATES:
        spec = states.get(name)
        if not isinstance(spec, dict):
            return None
        frames = spec.get("frames")
        if not isinstance(frames, list) or not frames:
            return None
        if not all(isinstance(item, dict) and item.get("file")
                   and int(item.get("ms", 0)) > 0 for item in frames):
            return None
    return data


class AnimatedMascot(tk.Label):
    """
    一个本地帧动画控件（主内容右下角唯一的动态 Claude）。

    对外只暴露小状态机：
        idle / detecting / connecting / success / waiting
    set_state 切换状态；success 是一次性动作，播完自动回到 idle。
    所有播放只用一个 Tk after 定时器（不是线程、不是轮询）。
    """

    def __init__(self, master: tk.Misc, bg: str = None, state: str = "idle",
                 reduced_motion: bool = None, timing_scale: float = 1.0):
        self._bg = bg or theme.COLORS["card"]
        self._manifest = load_motion_manifest()
        self._states = (self._manifest or {}).get("states") or {}
        self._cache = {}
        self._fallback_image = None
        self._motion_state = None
        self._frame_index = 0
        self._frame_job = None
        self._destroyed = False
        self._timing_scale = max(0.001, float(timing_scale))
        self._reduced_motion = (
            prefers_reduced_motion() if reduced_motion is None
            else bool(reduced_motion))

        super().__init__(master, bg=self._bg, bd=0, highlightthickness=0,
                         takefocus=0)

        self._toplevel = self.winfo_toplevel()
        self._paused = not self._window_visible()
        self._bind_ids = []
        try:
            self._bind_ids.append((
                "<Map>", self._toplevel.bind(
                    "<Map>", self._on_toplevel_map, add="+")))
            self._bind_ids.append((
                "<Unmap>", self._toplevel.bind(
                    "<Unmap>", self._on_toplevel_unmap, add="+")))
            # 顶层窗口 Map 时子控件可能还没真正 viewable；自己的 Map 事件
            # 才保证现在可以开始绘制/计时。
            self.bind("<Map>", self._on_self_map, add="+")
        except Exception:                        # noqa: BLE001
            self._bind_ids = []

        self.set_state(state)
        # 控件常在上层布局完成之前构建；after_idle 让“已经显示的父窗口”也能启动。
        self._safe_after_idle(self._resume_from_visibility)

    # ---------- 只读属性（测试 / 诊断用） ----------
    @property
    def state(self):
        return self._motion_state or "idle"

    @property
    def frame_index(self) -> int:
        return self._frame_index

    @property
    def loaded(self) -> bool:
        return bool(self._cache.get(self._motion_state)) or (
            self._fallback_image is not None)

    @property
    def reduced_motion(self) -> bool:
        return bool(self._reduced_motion)

    @property
    def paused(self) -> bool:
        return bool(self._paused)

    @property
    def is_playing(self) -> bool:
        return (self._frame_job is not None and not self._destroyed
                and not self._paused and not self._reduced_motion)

    # ---------- 加载 / 状态切换 ----------
    def _fallback(self):
        if self._fallback_image is None:
            try:
                self._fallback_image = load_scaled_photo(
                    self, "front", "dynamic")
            except tk.TclError:
                self._fallback_image = None
        if self._fallback_image is not None:
            try:
                super().configure(image=self._fallback_image)
            except tk.TclError:
                pass

    def _frames_for(self, state):
        """按需求加载某状态的帧；任何一帧缺失就整体回退到静态图。"""
        if state in self._cache:
            return self._cache[state]
        spec = self._states.get(state)
        result = []
        if not isinstance(spec, dict):
            self._cache[state] = None
            return None
        zoom, subsample = factor_for("dynamic")
        try:
            for item in spec.get("frames", []):
                path = config.mascot_asset(str(item.get("file", "")))
                source = tk.PhotoImage(master=self, file=path)
                photo = _nearest_scale(source, zoom, subsample)
                result.append((photo, max(1, int(item.get("ms", 250)))))
        except (tk.TclError, OSError, ValueError):
            result = []
        self._cache[state] = result or None
        return self._cache[state]

    def _still_index(self, state) -> int:
        frames = self._frames_for(state) or []
        if not frames:
            return 0
        try:
            index = int((self._states.get(state) or {}).get("still", 0))
        except (TypeError, ValueError):
            index = 0
        return index if 0 <= index < len(frames) else 0

    def _display_index(self, index: int) -> None:
        frames = self._frames_for(self._motion_state)
        if not frames:
            self._fallback()
            return
        index = max(0, min(int(index), len(frames) - 1))
        self._frame_index = index
        try:
            super().configure(image=frames[index][0])
        except tk.TclError:
            pass

    def set_state(self, state: str, restart: bool = False) -> bool:
        """切换状态。闲置/成功等状态内部自动循环或回到 idle。"""
        if state not in self._states:
            state = "idle" if "idle" in self._states else None
        if state is None:
            self._motion_state = None
            self._cancel_job()
            self._fallback()
            return False
        if state == self._motion_state and not restart:
            return False

        self._motion_state = state
        self._cancel_job()
        frames = self._frames_for(state)
        if not frames:
            self._fallback()
            return False

        if self._reduced_motion:
            self._display_index(self._still_index(state))
            return True

        self._frame_index = 0
        self._display_index(0)
        self._schedule_next()
        return True

    # ---------- 播放调度：只有一个 after 定时器 ----------
    def _safe_after(self, delay: int, callback):
        if self._destroyed:
            return None
        try:
            return self.after(max(1, int(delay)), callback)
        except tk.TclError:
            return None

    def _safe_after_idle(self, callback):
        if self._destroyed:
            return None
        try:
            return self.after_idle(callback)
        except tk.TclError:
            return None

    def _cancel_job(self) -> None:
        if self._frame_job is not None:
            try:
                self.after_cancel(self._frame_job)
            except tk.TclError:
                pass
            self._frame_job = None

    def _window_visible(self) -> bool:
        try:
            return bool(self.winfo_exists() and self.winfo_viewable()
                        and str(self.winfo_toplevel().state()) == "normal")
        except tk.TclError:
            return False

    def _can_play(self) -> bool:
        return (not self._destroyed and not self._paused
                and not self._reduced_motion and self._window_visible())

    def _schedule_next(self) -> None:
        self._cancel_job()
        if not self._can_play() or not self._motion_state:
            return
        frames = self._frames_for(self._motion_state)
        if not frames:
            return
        if not (0 <= self._frame_index < len(frames)):
            self._frame_index = 0
        delay = int(round(frames[self._frame_index][1] * self._timing_scale))
        self._frame_job = self._safe_after(delay, self._advance)

    def _advance(self) -> None:
        self._frame_job = None
        if not self._can_play() or not self._motion_state:
            return
        frames = self._frames_for(self._motion_state)
        if not frames:
            return
        spec = self._states.get(self._motion_state) or {}
        next_index = self._frame_index + 1
        if next_index >= len(frames):
            if spec.get("loop", True):
                next_index = 0
            else:
                # success 是一次性动作：播完自己的最后一段后回到 idle。
                if "idle" in self._states and self._motion_state != "idle":
                    self.set_state("idle")
                return
        self._display_index(next_index)
        self._schedule_next()

    # ---------- 暂停 / 恢复 / 减少动态效果 / 关闭 ----------
    def pause(self) -> None:
        """窗口最小化、切走或调用方要求时暂停；当前像素帧保留不动。"""
        self._paused = True
        self._cancel_job()

    def resume(self) -> None:
        self._paused = False
        if self._destroyed:
            return
        self._resume_from_visibility()

    def _resume_from_visibility(self) -> None:
        if self._destroyed or self._paused or self._reduced_motion:
            return
        if not self._window_visible():
            return
        if self._frame_job is not None:
            return
        if not self._motion_state:
            return
        # 若还没有帧（极端情况），先补一次。
        if not self._frames_for(self._motion_state):
            self._fallback()
            return
        self._schedule_next()

    def _on_toplevel_map(self, event=None) -> None:
        if event is not None and event.widget is not self._toplevel:
            return
        self._paused = False
        self._safe_after_idle(self._resume_from_visibility)

    def _on_self_map(self, _event=None) -> None:
        self._paused = False
        self._safe_after_idle(self._resume_from_visibility)

    def _on_toplevel_unmap(self, event=None) -> None:
        if event is not None and event.widget is not self._toplevel:
            return
        self.pause()

    def set_reduced_motion(self, enabled: bool) -> None:
        """开启：立刻停在当前状态的静态帧；关闭：从该处恢复播放。"""
        enabled = bool(enabled)
        if enabled == self._reduced_motion:
            return
        self._reduced_motion = enabled
        self._cancel_job()
        if not self._motion_state:
            return
        frames = self._frames_for(self._motion_state)
        if not frames:
            self._fallback()
            return
        if enabled:
            self._display_index(self._still_index(self._motion_state))
        else:
            self._display_index(self._frame_index)
            self._schedule_next()

    def stop(self) -> None:
        """窗口关闭前调用：取消唯一动画定时器并移除顶层窗口事件绑定。"""
        if self._destroyed:
            return
        self._destroyed = True
        self._paused = True
        self._cancel_job()
        for sequence, funcid in self._bind_ids:
            if not funcid:
                continue
            try:
                self._toplevel.unbind(sequence, funcid)
            except tk.TclError:
                pass
        self._bind_ids = []

    def destroy(self) -> None:
        self.stop()
        super().destroy()


__all__ = [
    "SPRITES", "MOTION_STATES", "MascotLabel", "AnimatedMascot",
    "asset_path", "motion_manifest_path", "factor_for", "load_source_photo",
    "load_scaled_photo", "load_motion_manifest", "system_prefers_reduced_motion",
    "prefers_reduced_motion",
]
