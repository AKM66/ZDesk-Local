"""In-memory task progress for ZDesk.

Only the executor may advance this tracker. It never turns an LLM result into
evidence or grants file access. A pause request is NOT a pause until the
executor reaches an explicit, no-input-in-flight checkpoint.
"""
from dataclasses import dataclass
import re
import time

PHASE_LABELS = {
    "planning": "任务规划",
    "observing": "观察窗口",
    "executing": "正在执行",
    "verifying": "核验结果",
    "waiting": "等待",
    "replanning": "重新规划",
    "pausing": "等待安全暂停",
    "paused": "已暂停",
}
OUTCOME_LABELS = {
    "verified": "已核验完成",
    "unverified": "执行结束 · 未核验结果",
    "failed": "执行失败",
    "blocked": "任务受阻",
    "awaiting_input": "等待补充信息",
    "draft_ready": "消息预览 · 未发送",
    "cancelled": "已取消 · 不会再派发步骤",
}
TERMINAL = frozenset(OUTCOME_LABELS)
PHASES = frozenset(PHASE_LABELS) - {"pausing", "paused"}
_HISTORY_LIMIT = 12
_LABEL_LIMIT = 160


def _label(value):
    # UI only, not persisted. Keep one bounded line without control characters.
    return " ".join(str(value or "").split())[:_LABEL_LIMIT]


def _valid_generation(generation):
    return type(generation) is int and generation >= 0


def _counts(current, total):
    if current is None and total is None:
        return None, None
    if (
        type(current) is not int or current < 0 or current > 200 or
        total is not None and (type(total) is not int or not 1 <= total <= 200 or current > total)
    ):
        raise ValueError("Invalid progress step")
    return current, total


def legacy_status(value, busy=False):
    """Honest status for legacy callbacks that do not supply typed evidence."""
    first = str(value).splitlines()[0] if value else ""
    if busy:
        short = "● " + first[:33]
    elif any(x in first for x in ("失败", "未完成", "错误")):
        short = "! 操作未完成"
    elif any(x in first for x in ("未获", "未进行", "拒绝")):
        short = "! 操作受阻"
    elif "停止" in first:
        short = "◇ 已停止"
    elif "回答完成" in first:
        # A text reply exists; this is not a desktop task success.
        short = "✓ 回答完成"
    elif first.startswith("已请求"):
        short = "◇ 已发出请求 · 待核验"
    elif first.startswith(("已执行", "任务结束", "智能体任务完成", "已完成本地工作流",
                           "已处理", "已通过浏览器查找框")):
        short = "◇ 任务结束 · 见实际结果"
    else:
        short = "◇ " + first[:22]
    if not busy:
        timing = re.search(r"(?:总耗时\s*|·\s*)(\d+(?:\.\d+)?)\s*秒", str(value))
        if timing:
            short += " · " + timing[1] + "秒"
    return short


@dataclass(frozen=True)
class Stage:
    phase: str
    label: str
    current: int | None
    total: int | None


@dataclass(frozen=True)
class Snapshot:
    generation: int
    phase: str
    label: str
    current: int | None
    total: int | None
    elapsed: float
    resumable: bool
    pause_requested: bool
    history: tuple[Stage, ...]

    @property
    def terminal(self):
        return self.phase in TERMINAL

    @property
    def can_pause(self):
        return self.resumable and self.phase in PHASES and not self.pause_requested

    @property
    def can_resume(self):
        return self.resumable and self.phase == "paused"

    @property
    def status_label(self):
        return (OUTCOME_LABELS if self.terminal else PHASE_LABELS)[self.phase]

    @property
    def step_label(self):
        if self.current is None:
            return ""
        return f"{self.current}/{self.total}" if self.total is not None else f"第 {self.current} 步"

    def compact(self):
        marks = {
            "verified": "✓", "unverified": "◇", "failed": "!", "blocked": "!",
            "cancelled": "◇", "paused": "Ⅱ", "pausing": "Ⅱ",
        }
        parts = [marks.get(self.phase, "●") + " " + self.status_label]
        if self.step_label: parts.append(self.step_label)
        if self.terminal: parts.append(f"{self.elapsed:.1f} 秒")
        elif self.label:
            # Prefer a stable phase/outcome and exact count. No fake percentage.
            parts.append(self.label[:20])
        return " · ".join(parts)

    def details(self):
        recent = self.history[-4:]
        lines = []
        for item in recent:
            category = OUTCOME_LABELS.get(item.phase, PHASE_LABELS.get(item.phase, item.phase))
            count = (f" {item.current}/{item.total}" if item.total is not None
                     else f" 第 {item.current} 步" if item.current is not None else "")
            lines.append(f"{category}{count}" + (f"：{item.label}" if item.label else ""))
        return "\n".join(lines)


class Tracker:
    """Generation-scoped state; mutate only from the Tk/executor thread."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._generation = None
        self._started = 0.
        self._finished = None
        self._stage = None
        self._history = []
        self._resumable = False
        self._pause_requested = False

    def snapshot(self):
        if self._generation is None:
            return None
        s = self._stage
        elapsed = max(0., (self._finished if self._finished is not None else self.clock()) - self._started)
        phase = "pausing" if self._pause_requested else s.phase
        return Snapshot(
            self._generation, phase, s.label, s.current, s.total, elapsed,
            self._resumable, self._pause_requested, tuple(self._history)
        )

    def _set(self, stage):
        self._stage = stage
        if not self._history or self._history[-1] != stage:
            self._history = (self._history + [stage])[-_HISTORY_LIMIT:]
        return self.snapshot()

    def begin(self, generation, resumable=False, label="正在理解任务"):
        if not _valid_generation(generation) or (
            self._generation is not None and generation <= self._generation
        ):
            return None
        self._generation = generation
        self._started = self.clock()
        self._finished = None
        self._history = []
        self._resumable = bool(resumable)
        self._pause_requested = False
        return self._set(Stage("planning", _label(label), None, None))

    def _running(self, generation):
        return (
            self._generation is not None and generation == self._generation
            and self._stage.phase in PHASES
        )

    def set_resumable(self, generation, enabled):
        if not self._running(generation):
            return None
        self._resumable = bool(enabled)
        if not self._resumable:
            self._pause_requested = False
        return self.snapshot()

    def advance(self, generation, phase, label="", current=None, total=None):
        if not self._running(generation):
            return None
        if phase not in PHASES:
            raise ValueError("Unknown or terminal progress phase")
        current, total = _counts(current, total)
        return self._set(Stage(phase, _label(label), current, total))

    def request_pause(self, generation):
        if not self._running(generation) or not self._resumable:
            return None
        self._pause_requested = True
        return self.snapshot()

    def checkpoint(self, generation, label="已在安全步骤边界暂停"):
        """True means executor MUST NOT dispatch input; await explicit resume.

        Caller guarantees the previous action is no longer in flight, and must
        discard cached screen/actions before resuming. It is not a timer guess.
        """
        # A second callback arriving while already paused must still be
        # fenced. Never interpret "no new pause request" as permission to
        # dispatch an action from a previously scheduled callback.
        if generation == self._generation and self._stage is not None and self._stage.phase == "paused":
            return True
        if not self._running(generation) or not self._resumable or not self._pause_requested:
            return False
        self._pause_requested = False
        s = self._stage
        self._set(Stage("paused", _label(label), s.current, s.total))
        return True

    def resume(self, old_generation, new_generation):
        if (
            self._generation != old_generation or not self._resumable
            or self._stage is None or self._stage.phase != "paused"
            or not _valid_generation(new_generation) or new_generation <= old_generation
        ):
            return None
        self._generation = new_generation
        self._pause_requested = False
        # The prior screen and proposed action MUST NOT be reused. Only a new
        # observation may lead to another dispatch. No claim of verified state.
        return self._set(Stage("replanning", "继续任务，先重新观察实际窗口", None, None))

    def finish(self, generation, outcome, detail=""):
        if generation != self._generation or self._stage is None or self._stage.phase in TERMINAL:
            return None
        if outcome not in TERMINAL:
            raise ValueError("Unknown task outcome")
        s = self._stage
        self._finished = self.clock()
        self._pause_requested = False
        self._resumable = False
        return self._set(Stage(outcome, _label(detail), s.current, s.total))
