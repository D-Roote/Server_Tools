import os
import time
from datetime import datetime, timedelta, timezone

from oci_monitor.monitor import connect, event, get, put, stamp


def fetch():
    import oci
    signer = oci.auth.signers.InstancePrincipalsSecurityTokenSigner()
    client = oci.monitoring.MonitoringClient({"region": signer.region}, signer=signer,
                                             timeout=(5, 15))
    end = datetime.now(timezone.utc)
    lines = ["OCI · 5분 평균 · 조회 " + stamp(end.timestamp())]
    healthy = True
    for metric in ("CpuUtilization", "MemoryUtilization"):
        query = metric + '[5m]{resourceId="' + os.environ["INSTANCE_OCID"] + '"}.mean()'
        details = oci.monitoring.models.SummarizeMetricsDataDetails(
            namespace="oci_computeagent", query=query, resolution="5m",
            start_time=end - timedelta(minutes=30), end_time=end)
        result = client.summarize_metrics_data(os.environ["COMPARTMENT_OCID"], details)
        points = [p for stream in result.data for p in stream.aggregated_datapoints]
        if not points:
            lines.append(metric + " · 최근 30분 데이터 없음")
            healthy = False
            continue
        point = max(points, key=lambda p: p.timestamp)
        stale = end - point.timestamp > timedelta(minutes=15)
        healthy = healthy and not stale
        lines.append(f"{metric} {point.value:.1f}% · {stamp(point.timestamp.timestamp())}"
                     + (" · 지연" if stale else ""))
    return healthy, "\n".join(lines)


def worker(path):
    db = connect(path)
    while True:
        try:
            ok, message = fetch()
        except Exception as exc:
            ok = False
            code = getattr(exc, "status", "")
            message = f"OCI 조회 실패 · {type(exc).__name__} {code} · {stamp(time.time())}"
        with db:
            put(db, "oci", message)
            fails = 0 if ok else get(db, "oci_fails", 0) + 1
            put(db, "oci_fails", fails)
            state = ok or fails < 2  # 일시적 오류 1회는 알리지 않음
            if state != get(db, "oci_ok", True):
                event(db, int(time.time()), "OCI 수집 복구" if state else message)
            put(db, "oci_ok", state)
        time.sleep(300)
