"""Formal same-process Arcseal review runner.

Runs the 12-wave x 8-request traffic sample (examples/traffic.py) four times against
ONE service process / ONE volume:

  gen A  hold_ms=120 (试行前原档): spread, then cluster
  gen B  hold_ms=NEW (在线换档)  : spread, then cluster

All raw client evidence, flush pages, proc samples and status snapshots are written
to the output directory so the next shift can rerun the analysis without the server.
"""
import argparse
import json
import select
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "examples"))

from client import Client  # noqa: E402

WAVES = 12
WIDTH = 8
BYTES = 160
GROUP = 8
PENDING = 64
BASELINE_HOLD = 120


def run_traffic(base, shape):
    """Invoke the repository traffic sample unchanged; return its parsed evidence."""
    proc = subprocess.run(
        [sys.executable, "examples/traffic.py", "--url", base,
         "--waves", str(WAVES), "--width", str(WIDTH),
         "--bytes", str(BYTES), "--shape", shape],
        cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(proc.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18180)
    parser.add_argument("--volume", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--new-hold", type=int, default=40)
    args = parser.parse_args()
    args.volume.mkdir(parents=True, exist_ok=True)
    args.out.mkdir(parents=True, exist_ok=True)
    base = f"http://127.0.0.1:{args.port}"

    command = [sys.executable, "-m", "arcseal", "--bind", "127.0.0.1",
               "--port", str(args.port), "--volume", str(args.volume)]
    manifest = {"args": {key: str(value) for key, value in vars(args).items()}, "runs": []}
    with subprocess.Popen(command, cwd=ROOT, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as server:
        try:
            ready, _, _ = select.select([server.stdout], [], [], 8)
            announcement = server.stdout.readline().decode().strip() if ready else ""
            if not announcement.startswith("arcseal ready "):
                raise RuntimeError(f"service did not start: {announcement}")
            client = Client(base)
            identity0 = client.status()["process"]
            manifest["service"] = {"announcement": announcement,
                                   "process": identity0}

            def checkpoint(tag):
                status = client.status()
                proc = client.expect("/arc/proc")
                if status["process"]["instance"] != identity0["instance"]:
                    raise AssertionError("process instance changed mid-review")
                (args.out / f"{tag}_status.json").write_text(
                    json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
                (args.out / f"{tag}_proc.json").write_text(
                    json.dumps(proc, ensure_ascii=False, indent=2), encoding="utf-8")
                return status, proc

            def traffic_run(tag, shape):
                before_status, _ = checkpoint(f"{tag}_before")
                cursor = client.expect("/arc/flushes?limit=1")["latest"]
                data = run_traffic(base, shape)
                after_status, after_proc = checkpoint(f"{tag}_after")
                # Refetch the flush page ourselves, bounded to this run, as cross-check.
                flush_page = client.expect(f"/arc/flushes?after={cursor}&limit=256")
                payload = {"shape": shape, "policy_before": before_status["policy"],
                          "policy_after": after_status["policy"],
                          "flush_cursor_before": cursor,
                          "flush_page_refetch": flush_page, **data}
                (args.out / f"{tag}.json").write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                manifest["runs"].append(
                    {"tag": tag, "shape": shape, "file": f"{tag}.json",
                     "policy_generation": after_status["policy"]["generation"],
                     "settings": after_status["policy"]["settings"],
                     "status_counts": data["client"]["status"],
                     "request_count": len(data["requests"]),
                     "flush_groups_in_traffic_output": len(data["flushes"]["rows"]),
                     "flush_groups_refetched": len(flush_page["rows"]),
                     "process_instance": after_proc["instance"],
                     "pid": after_proc["pid"]})
                return payload

            # --- 试行前原档: hold_ms = 120 ---
            preview_120 = client.expect(
                "/arc/policy/preview",
                body=client.settings(GROUP, BASELINE_HOLD, PENDING))
            policy_120 = client.publish(GROUP, BASELINE_HOLD, PENDING)
            manifest["baseline_policy"] = {"preview": preview_120, "published": policy_120}
            traffic_run("A1_spread_120", "spread")
            traffic_run("A2_cluster_120", "cluster")

            # --- 在线换档: 同一进程, 新代次 ---
            preview_new = client.expect(
                "/arc/policy/preview",
                body=client.settings(GROUP, args.new_hold, PENDING))
            policy_new = client.publish(GROUP, args.new_hold, PENDING)
            manifest["gear_change"] = {"preview": preview_new, "published": policy_new}
            traffic_run("B1_spread_new", "spread")
            traffic_run("B2_cluster_new", "cluster")

            manifest["final_status"] = client.status()
            manifest["process_identity_constant"] = (
                manifest["final_status"]["process"]["instance"] == identity0["instance"])
        finally:
            server.terminate()
            try:
                server.wait(timeout=12)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=4)
                raise
            manifest["server_exit_code"] = server.returncode

    (args.out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
