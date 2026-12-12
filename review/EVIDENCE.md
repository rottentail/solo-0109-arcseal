# 复核样本索引（供下一班复核）

## run1
- 服务进程 PID 2461，实例 `70eac6800d64468e9e9dead65c3a6376`，全程实例恒定：True，退出码 0
- 卷：`/workspace/review/volume`，新档 hold_ms=40

| 阶段 | 形状 | 代次 | hold_ms | 请求/状态 | p95 ms | 最大 ms | 刷盘组 | 组/百条 |
|---|---|---|---|---|---|---|---|---|
| A1_spread_120 | spread | 2 | 120 | 96/{'201': 96} | 128.378 | 128.751 | 36 | 37.5 |
| A2_cluster_120 | cluster | 2 | 120 | 96/{'201': 96} | 4.23 | 4.474 | 12 | 12.5 |
| B1_spread_new | spread | 3 | 40 | 96/{'201': 96} | 48.016 | 49.754 | 36 | 37.5 |
| B2_cluster_new | cluster | 3 | 40 | 96/{'201': 96} | 4.623 | 5.404 | 12 | 12.5 |

- 门槛：散投 p95 48.016ms ≤ 60 → True；集中组/百条 12.5 → 12.5，增幅 0.0 ≤ 0.25 → True；保留该档：**True**
- 慢批（>100ms）@120ms 档：96 条，全部映射到 durable 组，未映射 0；@新档：0 条
- fsync 耗时：max 3.487ms / mean 0.903ms（96 次）
- 证据充分性：True []

原始文件：
- `review/runs/run1/A1_spread_120.json`
- `review/runs/run1/A1_spread_120_after_proc.json`
- `review/runs/run1/A1_spread_120_after_status.json`
- `review/runs/run1/A1_spread_120_before_proc.json`
- `review/runs/run1/A1_spread_120_before_status.json`
- `review/runs/run1/A2_cluster_120.json`
- `review/runs/run1/A2_cluster_120_after_proc.json`
- `review/runs/run1/A2_cluster_120_after_status.json`
- `review/runs/run1/A2_cluster_120_before_proc.json`
- `review/runs/run1/A2_cluster_120_before_status.json`
- `review/runs/run1/B1_spread_new.json`
- `review/runs/run1/B1_spread_new_after_proc.json`
- `review/runs/run1/B1_spread_new_after_status.json`
- `review/runs/run1/B1_spread_new_before_proc.json`
- `review/runs/run1/B1_spread_new_before_status.json`
- `review/runs/run1/B2_cluster_new.json`
- `review/runs/run1/B2_cluster_new_after_proc.json`
- `review/runs/run1/B2_cluster_new_after_status.json`
- `review/runs/run1/B2_cluster_new_before_proc.json`
- `review/runs/run1/B2_cluster_new_before_status.json`
- `review/runs/run1/analysis.json`
- `review/runs/run1/analysis_stdout.json`
- `review/runs/run1/manifest.json`

## run2
- 服务进程 PID 3169，实例 `0562b76e81fe4653ad52cf1ebd080363`，全程实例恒定：True，退出码 0
- 卷：`/workspace/review/runs/run2_volume`，新档 hold_ms=40

| 阶段 | 形状 | 代次 | hold_ms | 请求/状态 | p95 ms | 最大 ms | 刷盘组 | 组/百条 |
|---|---|---|---|---|---|---|---|---|
| A1_spread_120 | spread | 2 | 120 | 96/{'201': 96} | 150.173 | 151.421 | 36 | 37.5 |
| A2_cluster_120 | cluster | 2 | 120 | 96/{'201': 96} | 7.169 | 8.085 | 12 | 12.5 |
| B1_spread_new | spread | 3 | 40 | 96/{'201': 96} | 48.976 | 49.519 | 36 | 37.5 |
| B2_cluster_new | cluster | 3 | 40 | 96/{'201': 96} | 5.524 | 7.552 | 12 | 12.5 |

- 门槛：散投 p95 48.976ms ≤ 60 → True；集中组/百条 12.5 → 12.5，增幅 0.0 ≤ 0.25 → True；保留该档：**True**
- 慢批（>100ms）@120ms 档：96 条，全部映射到 durable 组，未映射 0；@新档：0 条
- fsync 耗时：max 19.602ms / mean 0.822ms（96 次）
- 证据充分性：True []

原始文件：
- `review/runs/run2/A1_spread_120.json`
- `review/runs/run2/A1_spread_120_after_proc.json`
- `review/runs/run2/A1_spread_120_after_status.json`
- `review/runs/run2/A1_spread_120_before_proc.json`
- `review/runs/run2/A1_spread_120_before_status.json`
- `review/runs/run2/A2_cluster_120.json`
- `review/runs/run2/A2_cluster_120_after_proc.json`
- `review/runs/run2/A2_cluster_120_after_status.json`
- `review/runs/run2/A2_cluster_120_before_proc.json`
- `review/runs/run2/A2_cluster_120_before_status.json`
- `review/runs/run2/B1_spread_new.json`
- `review/runs/run2/B1_spread_new_after_proc.json`
- `review/runs/run2/B1_spread_new_after_status.json`
- `review/runs/run2/B1_spread_new_before_proc.json`
- `review/runs/run2/B1_spread_new_before_status.json`
- `review/runs/run2/B2_cluster_new.json`
- `review/runs/run2/B2_cluster_new_after_proc.json`
- `review/runs/run2/B2_cluster_new_after_status.json`
- `review/runs/run2/B2_cluster_new_before_proc.json`
- `review/runs/run2/B2_cluster_new_before_status.json`
- `review/runs/run2/analysis.json`
- `review/runs/run2/manifest.json`
