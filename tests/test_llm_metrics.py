"""The LLM rows of /kiosk and the dashboards: a replaced model leaves once its gauges do."""
import pytest

from noctyx import console


def _rows(monkeypatch, up="1", found=("new",), fail=None):
    def row(m, v="1", **kw):
        return {"metric": {"host": "gpu-01", "model_name": m, **kw}, "value": [0, v], "values": [[0, v]]}

    def pq(q):
        if fail and q == console.LLM_Q[fail]:
            raise OSError("no answer")
        if q.startswith("max by(host,port,engine)"):
            return [row("", up)]
        if "up_mtplx" in q:
            return []
        live = [row("new")]
        return live if q in [console.LLM_Q[k] for k in console.LLM_LIVE] else live + [row("old")]
    monkeypatch.setattr(console, "_pq", pq)
    monkeypatch.setattr(console, "_pr", lambda q, minutes, step: [row("new"), row("old")])
    monkeypatch.setattr(console, "llm_topology", lambda: {"hosts": {"gpu-01": {"servers": [{"model": m} for m in found]}}})
    return {s["model"] for s in console.llm_metrics()[0]["gpu-01"]["servers"]}


def test_a_replaced_model_is_not_shown(monkeypatch):
    assert _rows(monkeypatch) == {"new"}


@pytest.mark.parametrize("kw", [{"up": "0"}, {"found": ("new", "old")}, {"fail": "running"}])
def test_rows_stay_when_the_scrape_fails_or_the_model_is_discovered(monkeypatch, kw):
    assert _rows(monkeypatch, **kw) == {"new", "old"}


def test_gpu_memory_is_a_fleet_number_with_a_unified_memory_fallback():
    used = console.FLEET_Q["gpu_mem_used"]
    assert "noctyx_gpu_memory_used_bytes" in used and " or " in used and "noctyx_gpu_process_memory_bytes" in used
    assert "noctyx_gpu_memory_total_bytes" in console.FLEET_Q["gpu_mem_total"]
