"""Backstop: scrub every log record, including its traceback."""

import logging
import traceback

from backend.safety.pii import scrub


class PiiLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg, record.args = str(scrub(record.getMessage()).text), ()
        if record.exc_info:
            record.exc_text = str(scrub("".join(traceback.format_exception(*record.exc_info))).text)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = str(scrub(record.exc_text).text)
        if record.stack_info:
            record.stack_info = str(scrub(record.stack_info).text)
        return True
