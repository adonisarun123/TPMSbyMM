"""Local stand-in for EventBridge Scheduler: puts the same timed messages on the queue."""

import logging
import time

from mmpms.infra import get_queue

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("mmpms.scheduler")

SCHEDULE = [("tick", 60), ("audit_export", 300), ("audit_verify", 3600), ("data_requests_due", 3600),
            ("retention", 3600)]


def main() -> None:
    queue = get_queue()
    last_sent = {name: 0.0 for name, _ in SCHEDULE}
    log.info("local scheduler started")
    while True:
        now = time.monotonic()
        for name, every in SCHEDULE:
            if now - last_sent[name] >= every:
                queue.send({"type": name})
                last_sent[name] = now
        time.sleep(5)


if __name__ == "__main__":
    main()
