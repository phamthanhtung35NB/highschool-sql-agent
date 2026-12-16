"""Test-wide settings: no LangSmith traces and no log file from test runs.

Environment variables override .env, and must be set before settings are first read.
"""

import os

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LOG_FILE"] = ""
