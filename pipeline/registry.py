from __future__ import annotations

from collections import OrderedDict
from datetime import UTC, datetime
from threading import RLock
from uuid import uuid4

from pipeline.models import RunLog, RunState


class RunRegistry:
    def __init__(self, max_runs: int = 100) -> None:
        self.max_runs = max_runs
        self._runs: OrderedDict[str, RunState] = OrderedDict()
        self._lock = RLock()

    def create_run(
        self,
        start_ts: int,
        end_ts: int,
        team_inbox: str,
        submitted_at: datetime | None = None,
    ) -> RunState:
        run = RunState(
            run_id=uuid4().hex,
            start_ts=start_ts,
            end_ts=end_ts,
            team_inbox=team_inbox,
            submitted_at=submitted_at or datetime.now(UTC),
        )
        with self._lock:
            self._runs[run.run_id] = run
            self._runs.move_to_end(run.run_id, last=False)
            while len(self._runs) > self.max_runs:
                self._runs.popitem(last=True)
        return run.model_copy(deep=True)

    def list_runs(self) -> list[RunState]:
        with self._lock:
            return [run.model_copy(deep=True) for run in self._runs.values()]

    def get_run(self, run_id: str) -> RunState | None:
        with self._lock:
            run = self._runs.get(run_id)
            return run.model_copy(deep=True) if run else None

    def mark_running(self, run_id: str, stage: str = "starting") -> None:
        with self._lock:
            run = self._require(run_id)
            run.status = "running"
            run.current_stage = stage

    def set_stage(self, run_id: str, stage: str) -> None:
        with self._lock:
            self._require(run_id).current_stage = stage

    def complete_stage(self, run_id: str, stage: str, seconds: float) -> None:
        with self._lock:
            run = self._require(run_id)
            run.stage_timings[stage] = round(seconds, 3)
            run.current_stage = stage

    def update_counts(self, run_id: str, **counts: int) -> None:
        with self._lock:
            run = self._require(run_id)
            run.counts.update({key: int(value) for key, value in counts.items()})

    def add_log(
        self,
        run_id: str,
        level: str,
        message: str,
        data: dict | None = None,
    ) -> RunLog:
        log = RunLog(run_id=run_id, level=level, message=message, data=data or {})
        with self._lock:
            run = self._require(run_id)
            run.logs.append(log)
            if len(run.logs) > 500:
                run.logs = run.logs[-500:]
        return log

    def mark_done(self, run_id: str) -> None:
        with self._lock:
            run = self._require(run_id)
            run.status = "done"
            run.current_stage = None
            run.completed_at = datetime.now(UTC)

    def mark_failed(self, run_id: str, error: str) -> None:
        with self._lock:
            run = self._require(run_id)
            run.status = "failed"
            run.current_stage = None
            run.error = error
            run.completed_at = datetime.now(UTC)

    def _require(self, run_id: str) -> RunState:
        try:
            return self._runs[run_id]
        except KeyError as exc:
            raise KeyError(f"Unknown run_id: {run_id}") from exc
