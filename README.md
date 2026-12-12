# 弧印 Arcseal

构建节点向写道追加事件并取得持久签收。接收节点顺着同一写道的确认位置领取事件。中文工作面可以提交、查签、停接排空、在线调档和核查刷盘记录。

## 启动

需要 Python 3.11 以上与支持独占文件锁和目录同步的文件系统。服务使用标准库。建议在 Linux 中使用独立可写卷，进程 I/O 样本读取 Linux 的 `/proc/self/io`。

```bash
python3 -m arcseal
```

浏览器打开 `http://127.0.0.1:8179/`。默认使用 `.arcseal-volume/`。服务面向隔离的工作网段，写入及控制面共享同一个本地接口。单卷最多一个服务实例。也可以使用 Docker，把工作端口限制在回环地址。

```bash
docker build -t arcseal:local .
docker volume create arcseal-demo
docker run --rm --name arcseal-demo -p 127.0.0.1:8179:8179 -v arcseal-demo:/volume arcseal:local
```

## 核查一次提交

```bash
curl -sS -X POST http://127.0.0.1:8179/arc/lanes/ember/append \
  -H 'Content-Type: application/json' -d '{"key":"piece-17","text":"worker completed"}'
curl -sS 'http://127.0.0.1:8179/arc/lanes/ember/feed?after=0&limit=5'
```

`ember`、`quartz`、`silt` 开箱可用。每道最多存 20,000 条，每条最多 2 KiB 的 UTF-8 字节。签收含道名、位置、键和内容 SHA-256。首次成功返回 `201`。同键同文已确认时返回 `200`；尚未确认时返回 `425`，可用键在 `/receipt?key=...` 查到 `202`。同键不同内容返回 `409`。达并发占额返回 `429`，停接返回 `503`。如果连接中断或返回确认未定，继续用原键查签或重投。读页会给出实际覆盖的位置与当时的确认尾。

`GET /arc/status` 返回门代次、当前策略、在途和同步线程状态。`POST /arc/lanes/{lane}/gate` 接收 `{"epoch":1,"accepting":false}`，已接纳请求仍会自然收尾。`POST /arc/policy/preview`、`/publish` 使用请求体 `{"generation":1,"lane":"quartz","settings":{"group":8,"hold_ms":12,"pending_limit":64}}`，`lane` 可省略以作用于全部道；预检返回 `preview` 编号，发布时附上 `"preview": <编号>`，若期间代次已推进则返回 `409 stale_preview`。`POST /arc/policy/restore` 接收当前 `generation`、曾存的 `target` 与可选 `lane`，以新代次只回退指定道；保留最近 24 个代次。`GET /arc/status` 的 `policy.lanes` 给出各道现行参数，`policy.lane_generations` 给出各道独立代次。`GET /arc/flushes?after=0&limit=24` 为有界刷盘历史，结果带 `gap`、`first_retained` 和 `latest`，每行含该组的全局代次、道代次与冻结的组参数。`GET /arc/proc` 返回进程实例、PID、时间和累计进程 I/O。

成功签收会在打开原卷后继续可查。进程可观测状态和策略历史仅在一次运行中有效。介质异常时该道拒绝新写，接收方仍可读取进程已确认的数据。由于真实同步失败的最终磁盘状态可能不确定，回到原卷后用原键复核，保留原始介质证据。

## 运行验证与代表工况

```bash
python3 -m compileall -q arcseal examples
python3 examples/walkthrough.py all
python3 examples/trial.py
python3 examples/traffic.py --waves 12 --width 8 --shape spread
python3 examples/traffic.py --waves 12 --width 8 --shape cluster
```

工作流验证临时使用新卷和随机端口。`trial.py` 在一轮 ember 已开组、quartz 有在途的流量中只对 quartz 预检、发布与复原，核对刷盘记录中的三段代次、陈旧预检被拒、其他道不被覆盖，并在每道 8 路并发下确认发布与复原均在 100 毫秒内应答且同一进程签出连续位置。`traffic.py` 使用当前 HTTP 服务与唯一键，打印每个请求的时间、状态和签收，同时采集刷盘记录及前后进程样本。`spread` 在一波内打散写道，`cluster` 把一波送到同一道并逐波轮转。并行比较应保留原始客户端输出，确认实例标识和历史窗口覆盖。自动化测试延后建设。
