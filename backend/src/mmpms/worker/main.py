"""The worker: reads the jobs queue and runs each message. Stops cleanly on SIGTERM."""

import logging
import signal
import time

from mmpms.infra import get_queue
from mmpms.worker.handlers import dispatch

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("mmpms.worker")


class Worker:
    def __init__(self) -> None:
        self.stopping = False

    def stop(self, *_: object) -> None:
        log.info("stop requested; finishing the current message")
        self.stopping = True

    def run(self) -> None:
        queue = get_queue()
        log.info("worker started")
        while not self.stopping:
            try:
                messages = queue.receive(max_messages=10, wait_seconds=20)
            except Exception:  # noqa: BLE001 - keep polling through brief outages
                log.exception("could not read the queue")
                time.sleep(5)
                continue
            for message in messages:
                try:
                    dispatch(message.body)
                except Exception:  # noqa: BLE001
                    # Not deleted: SQS makes it visible again, and after 5 tries moves it to the DLQ.
                    log.exception("message failed: %s", message.body.get("type"))
                    continue
                queue.delete(message)
                if self.stopping:
                    break
        log.info("worker stopped")


def main() -> None:
    worker = Worker()
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run()


if __name__ == "__main__":
    main()
