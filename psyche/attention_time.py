"""Attention intervals use event timestamps. Cycle tags locate scheduler receipts."""

from psyche.subject_cycle import current_cycle


def record_time(record, key, now):
    record[key] = now
    cycle = current_cycle()
    if cycle is not None:
        record[key + '_cycle'] = cycle
    else:
        record.pop(key + '_cycle', None)


def schedule(record, key, now, delay):
    record[key] = now + delay
    record.pop(key + '_cycle', None)


def elapsed(record, key, now):
    return now - record[key]


def remaining(record, key, now):
    if key not in record:
        return 0.
    return -elapsed(record, key, now)
