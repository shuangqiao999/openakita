"""
Ralph Wiggum 循环引擎

参考来源:
- https://github.com/anthropics/claude-code/tree/main/plugins/ralph-wiggum
- https://claytonfarr.github.io/ralph-playbook/

核心理念:
- 任务未完成，绝不终止
- 通过文件持久化状态
- 每次迭代 fresh context
- 通过 backpressure（测试验证）强制自我修正
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class TaskStatus(Enum):
    """任务状态"""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    BLOCKED = "blocked"


@dataclass
class Task:
    """任务定义"""

    id: str
    description: str
    session_id: str | None = None  # 关联的会话 ID，用于隔离不同会话的任务
    status: TaskStatus = TaskStatus.PENDING
    priority: int = 0
    attempts: int = 0
    max_attempts: int = 10
    created_at: datetime = field(default_factory=datetime.now)
    completed_at: datetime | None = None
    error: str | None = None
    result: Any = None
    subtasks: list["Task"] = field(default_factory=list)

    def mark_in_progress(self) -> None:
        """标记为进行中"""
        self.status = TaskStatus.IN_PROGRESS
        self.attempts += 1

    def mark_completed(self, result: Any = None) -> None:
        """标记为完成"""
        self.status = TaskStatus.COMPLETED
        self.completed_at = datetime.now()
        self.result = result

    def mark_failed(self, error: str) -> None:
        """标记为失败"""
        self.error = error
        if self.attempts >= self.max_attempts:
            self.status = TaskStatus.FAILED
        else:
            self.status = TaskStatus.PENDING  # 可重试

    @property
    def is_complete(self) -> bool:
        """是否已完成"""
        return self.status == TaskStatus.COMPLETED

    @property
    def can_retry(self) -> bool:
        """是否可以重试"""
        return (
            self.status in (TaskStatus.PENDING, TaskStatus.FAILED)
            and self.attempts < self.max_attempts
        )


@dataclass
class TaskResult:
    """任务执行结果"""

    success: bool
    data: Any = None
    error: str | None = None
    iterations: int = 0
    duration_seconds: float = 0


class StopHook:
    """
    Stop Hook - 拦截退出尝试

    当 Agent 试图退出但任务未完成时，拦截并继续
    """

    def __init__(self, task: Task):
        self.task = task
        self.intercepted_count = 0

    def should_stop(self) -> bool:
        """检查是否应该停止"""
        if self.task.is_complete:
            return True

        if not self.task.can_retry:
            logger.warning(f"Task {self.task.id} cannot retry anymore")
            return True

        return False

    def intercept(self) -> bool:
        """
        拦截退出尝试

        Returns:
            True 如果拦截成功（应继续执行），False 如果应该停止
        """
        if self.should_stop():
            return False

        self.intercepted_count += 1
        logger.info(
            f"Stop hook intercepted exit attempt #{self.intercepted_count} for task {self.task.id}"
        )
        return True

