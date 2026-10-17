"""Classify immutable financial rows without changing their request identity."""
from __future__ import annotations

import re


def is_course_setup_job(job_id):
    # Both prefixes are allocated internally by the course editor/reference
    # workflow. Exact hashes avoid classifying similarly named render jobs.
    return isinstance(job_id, str) and bool(re.fullmatch(
        r'(?:autotube:course-|reference-vision:)[0-9a-f]{64}', job_id))


def is_setup_operation(operation):
    return operation['stage'].startswith('setup_') or is_course_setup_job(operation['job_id'])
