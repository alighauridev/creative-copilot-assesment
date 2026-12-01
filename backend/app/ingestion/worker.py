"""Background worker: processes queued uploads.

    python -m app.ingestion.worker

The queue is the documents table itself. A worker claims the oldest queued row
with FOR UPDATE SKIP LOCKED (so several workers never take the same file),
sends a heartbeat while it works, and records success or the error. A row stuck
in "processing" with a stale heartbeat (the worker crashed or was restarted) is
put back in the queue, up to 3 attempts. No Redis or Celery: Postgres is already
here and the volume is small.
"""
from __future__ import annotations

import logging
import signal
import threading
import time
import traceback

from ..db import q, q1
from ..llm import LLMNotConfigured
from ..observability import setup
from . import embeddings, pipeline
from .extract import ExtractionError

log = logging.getLogger("worker")
MAX_ATTEMPTS = 3
STALE = "5 minutes"
_stop = False


def claim() -> dict | None:
    return q1("""update documents set status = 'processing', attempts = attempts + 1, heartbeat_at = now(), updated_at = now()
                 where id = (select id from documents where status = 'queued' order by created_at
                             for update skip locked limit 1)
                 returning *""")


def recover_stale():
    q(f"""update documents set status = case when attempts >= {MAX_ATTEMPTS} then 'failed' else 'queued' end,
                 error = case when attempts >= {MAX_ATTEMPTS} then 'Processing was interrupted too many times.' else error end,
                 stage = null, updated_at = now()
          where status = 'processing' and heartbeat_at < now() - interval '{STALE}'""")


def run_once() -> bool:
    doc = claim()
    if not doc:
        return False
    log.info("processing %s (%s)", doc["filename"], doc["id"])
    beating = threading.Event()

    def heartbeat():  # long stages (video analysis) must not look like a crashed worker
        while not beating.wait(30):
            q("update documents set heartbeat_at = now() where id = %s and status = 'processing'", (doc["id"],))

    threading.Thread(target=heartbeat, daemon=True).start()
    try:
        pipeline.process(doc)
        log.info("ready %s", doc["filename"])
    except (ExtractionError, LLMNotConfigured, pipeline.UploadRejected) as e:
        # Permanent: retrying will not help.
        q("update documents set status = 'failed', stage = null, error = %s, updated_at = now() where id = %s", (str(e), doc["id"]))
    except Exception as e:  # noqa: BLE001
        log.error("failed %s: %s", doc["filename"], traceback.format_exc())
        retry = doc["attempts"] < MAX_ATTEMPTS
        q("update documents set status = %s, stage = null, error = %s, updated_at = now() where id = %s",
          ("queued" if retry else "failed", f"{type(e).__name__}: {e}"[:1000], doc["id"]))
        if retry:
            time.sleep(min(30, 2 ** doc["attempts"]))
    finally:
        beating.set()
    return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    setup("creative-copilot-worker")
    embeddings.embed_query("warm up")  # load the embedding model before the first upload

    def stop(*_):
        global _stop
        _stop = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log.info("worker started")
    last_recover = 0.0
    while not _stop:
        if time.time() - last_recover > 30:
            recover_stale()
            last_recover = time.time()
        if not run_once():
            time.sleep(1)


if __name__ == "__main__":
    main()
