"""Long-polls the upload queue and marks uploaded files in MongoDB.

Run from the src directory:  uv run python -m worker
"""

import logging
import signal
import threading

import boto3
from botocore.exceptions import BotoCoreError, ClientError

from config import get_settings
from processing import handle_message

logger = logging.getLogger("worker")

ERROR_PAUSE_SECONDS = 5
stop = threading.Event()


def get_sqs_client():
    settings = get_settings()
    return boto3.client(
        "sqs",
        region_name=settings.s3_region,
        aws_access_key_id=settings.api_access_key_id or None,
        aws_secret_access_key=settings.api_secret_access_key or None,
    )


def process_messages(sqs, queue_url: str, messages: list[dict]) -> None:
    """Handle each message on its own, deleting only the ones that succeeded.

    A message that fails is left alone. SQS shows it again after the visibility
    timeout, and moves it to the dead-letter queue after too many tries.
    """
    for message in messages:
        try:
            handle_message(message["Body"])
        except Exception:
            logger.exception("Failed to process message %s; it will be retried", message.get("MessageId"))
            continue
        try:
            sqs.delete_message(QueueUrl=queue_url, ReceiptHandle=message["ReceiptHandle"])
        except (BotoCoreError, ClientError):
            # The work is done and idempotent, so a second delivery does no harm.
            logger.exception("Could not delete message %s", message.get("MessageId"))


def run() -> None:
    settings = get_settings()
    if not settings.sqs_queue_url:
        raise SystemExit("SQS_QUEUE_URL is not set.")

    sqs = get_sqs_client()
    logger.info("Listening on %s", settings.sqs_queue_url)
    while not stop.is_set():
        try:
            response = sqs.receive_message(
                QueueUrl=settings.sqs_queue_url,
                MaxNumberOfMessages=10,
                WaitTimeSeconds=settings.sqs_wait_seconds,
            )
        except (BotoCoreError, ClientError):
            logger.exception("Could not read the queue; trying again shortly")
            stop.wait(ERROR_PAUSE_SECONDS)
            continue
        process_messages(sqs, settings.sqs_queue_url, response.get("Messages", []))
    logger.info("Stopped")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    def request_stop(*_):
        if stop.is_set():
            raise SystemExit("Stopped immediately")
        logger.info("Stopping after the current poll (up to %ss). Press Ctrl-C again to quit now.",
                    get_settings().sqs_wait_seconds)
        stop.set()

    # First signal: finish the current batch, then exit. Second signal: exit now.
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, request_stop)
    run()


if __name__ == "__main__":
    main()
