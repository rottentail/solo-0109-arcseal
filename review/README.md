# review/ 复核工作台

本目录用仓库自带流量样例（`examples/traffic.py`）在**同一个 Linux 服务进程**内复核
120ms 合并等待下集中投（cluster）与散投（spread）的差异，并在线换档后按两个门槛决定去留。
结论与样本说明见 `REPORT.md`、`EVIDENCE.md`。

## 文件

- `run_review.py`：正式驱动。启动一个全新服务进程（新卷），进程内发布 120ms 档跑
  spread+cluster，再在线发布新档（默认 40ms）跑 spread+cluster，落全部原始证据。
- `analyze.py`：纯离线分析（不需要服务在跑）。输出每轮 p95/刷盘组、慢批到刷盘组的
  逐条映射、fsync 耗时、两个门槛判定和证据充分性告警，写 `analysis.json`。
- `probe.py`：选档前的探索探针，需自己另起一次性服务，结果不进入正式样本。
- `runs/run1`、`runs/run2`：两轮独立正式复核（各含独立进程/卷），每轮 4 个阶段的
  原始客户端输出、刷盘页、状态与进程采样、manifest 与分析结果。
- `volume/`：run1 使用的卷（含 `ember.arc`/`quartz.arc`/`silt.arc` 持久帧，可重启重读核对）。

## 复跑

```bash
# 1) 全新空卷、全新进程，四段流量同进程完成（约 20–40 秒）
python3 review/run_review.py --port 18180 \
  --volume review/runs/<编号>_volume --out review/runs/<编号> --new-hold 40

# 2) 离线分析与门槛判定
python3 review/analyze.py --run-dir review/runs/<编号>
```

口径固定：12 波 × 每波 8 条、正文 160 字节、`group=8`、`pending_limit=64`；
试行前 `hold_ms=120`，试行后 40ms；每轮 384 条、48 个刷盘组。
门槛：散投 p95 ≤ 60ms；集中投每百条刷盘组数相对 12.50 的增幅 ≤ 25%。
