"""Integration-style tests for the pipeline metrics tracker."""

import time

import pytest

from backend.utils.metrics import PipelineMetrics, now


def test_metrics_stt_latency():
    m = PipelineMetrics()
    m.stt_start_at = now()
    time.sleep(0.05)
    m.stt_end_at = now()
    assert m.stt_ms is not None
    assert 40 < m.stt_ms < 200  # should be ~50ms (accounting for CI variance)


def test_metrics_llm_ttft():
    m = PipelineMetrics()
    m.llm_start_at = now()
    time.sleep(0.03)
    m.llm_first_token_at = now()
    assert m.llm_ttft_ms is not None
    assert m.llm_ttft_ms > 20


def test_metrics_e2e():
    m = PipelineMetrics()
    m.speech_end_at = now()
    time.sleep(0.1)
    m.tts_first_byte_at = now()
    assert m.e2e_ms is not None
    assert m.e2e_ms > 80


def test_metrics_to_dict_none_when_incomplete():
    m = PipelineMetrics()
    d = m.to_dict()
    assert d["stt_ms"] is None
    assert d["llm_ttft_ms"] is None


def test_metrics_to_dict_with_values():
    m = PipelineMetrics()
    m.stt_start_at = 0.0
    m.stt_end_at = 0.350
    m.total_tokens = 42
    d = m.to_dict()
    assert d["stt_ms"] == 350.0
    assert d["total_tokens"] == 42


def test_metrics_log_summary_runs(capfd):
    """log_summary should not raise."""
    m = PipelineMetrics(speech_end_at=now())
    m.stt_start_at = now()
    m.stt_end_at = now() + 0.1
    m.total_tokens = 10
    m.log_summary("test-session")
    # No assertion — just ensure it doesn't raise
