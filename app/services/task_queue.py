from __future__ import annotations
import time, threading, traceback
from typing import Optional
from core.config import settings
from infra.db import DBClient
from services.pipeline_orchestrator import PipelineOrchestrator

class TaskQueueWorker:
    """
    Background thread worker that polls 'jobs' table for PENDING tasks.
    Scalability: Poor-man's Celery.
    """
    def __init__(self, db: DBClient, logger, pipeline: PipelineOrchestrator):
        self.db = db
        self.log = logger
        self.pipeline = pipeline
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self.supported_job_types = ("INGEST_INDEX", "pipeline_process_doc")
        self._last_reap_ts = 0.0

    def start(self):
        if self.running: return
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True, name="JobWorker")
        self.thread.start()
        self.log("info", "worker-started")

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2.0)
        self.log("info", "worker-stopped")

    def _loop(self):
        while self.running:
            try:
                self._maybe_reap_stuck_jobs()
                job = self._fetch_next_job()
                if not job:
                    time.sleep(2.0) # Backoff
                    continue
                
                job_id = job["job_id"]
                job_type = job["job_type"]
                payload = job.get("payload") or {}
                
                self.log("info", "worker-job-start", job_id=job_id, type=job_type)
                
                # Execute
                try:
                    result = self._execute_job(job_id, job_type, payload)
                    self.db.update_job(job_id, status="DONE", result=result, progress=100.0)
                    self.log("info", "worker-job-done", job_id=job_id)
                except Exception as e:
                    stack = traceback.format_exc()
                    self.db.update_job(job_id, status="ERROR", error=str(e))
                    self.log("error", "worker-job-fail", job_id=job_id, error=str(e), stack=stack)
            
            except Exception as e:
                self.log("error", "worker-loop-crash", error=str(e))
                time.sleep(5.0)

    def _fetch_next_job(self) -> Optional[dict]:
        # Atomically reserve one supported job so multiple workers cannot claim it.
        # We stamp started_at + bump attempts so the reaper can detect zombies
        # if this worker dies while holding the job.
        with self.db.conn.cursor() as cur:
            cur.execute("""
                WITH next_job AS (
                    SELECT job_id
                    FROM jobs
                    WHERE status = 'PENDING'
                      AND job_type IN ('INGEST_INDEX', 'pipeline_process_doc')
                    ORDER BY created_at ASC
                    LIMIT 1
                    FOR UPDATE SKIP LOCKED
                )
                UPDATE jobs AS j
                SET status = 'RUNNING',
                    started_at = NOW(),
                    attempts = j.attempts + 1,
                    updated_at = NOW()
                FROM next_job
                WHERE j.job_id = next_job.job_id
                RETURNING j.job_id::text, j.job_type, j.payload
            """)
            row = cur.fetchone()
        if not row: return None
        if isinstance(row, dict): return row
        return {"job_id": str(row[0]), "job_type": row[1], "payload": row[2]}

    def _maybe_reap_stuck_jobs(self) -> None:
        """Periodically re-pending or fail jobs left in RUNNING past the timeout.

        Runs at most once per `worker_reap_interval_seconds` to avoid hammering
        the DB on every poll.
        """
        now = time.time()
        interval = float(settings.worker_reap_interval_seconds or 30.0)
        if (now - self._last_reap_ts) < interval:
            return
        self._last_reap_ts = now
        try:
            stats = self.db.reap_stuck_jobs(
                timeout_seconds=int(settings.worker_job_timeout_seconds),
                max_attempts=int(settings.worker_job_max_attempts),
            )
            if stats.get("requeued") or stats.get("failed"):
                self.log("warn", "worker-reap-stuck-jobs", **stats)
        except Exception as exc:
            self.log("warn", "worker-reap-failed", error=str(exc))

    def _execute_job(self, job_id: str, jtype: str, payload: dict):
        # Dispatcher
        if jtype == "INGEST_INDEX":
            doc_ids = [str(d) for d in (payload.get("doc_ids") or []) if d]
            return self.pipeline.run_many(
                doc_ids,
                job_id=job_id,
                event_ok="PIPELINE_JOB_OK",
                event_fail="PIPELINE_JOB_FAIL",
                progress_callback=lambda progress: self.db.update_job(job_id, progress=progress),
            )

        if jtype == "pipeline_process_doc":
            doc_id = payload.get("doc_id")
            if not doc_id: raise ValueError("doc_id_missing")
            return self.pipeline.run(str(doc_id), job_id=job_id, event_ok="PIPELINE_ASYNC_OK", event_fail="PIPELINE_ASYNC_FAIL")

        raise ValueError(f"unknown_job_type:{jtype}")
