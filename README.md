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

`GET /arc/status` 返回门代次、当前策略、在途和同步线程状态。`POST /arc/lanes/{lane}/gate` 接收 `{"epoch":1,"accepting":false}`，已接纳请求仍会自然收尾。`POST /arc/policy/preview` 和 `/publish` 使用相同请求体 `{"generation":1,"settings":{"group":8,"hold_ms":12,"pending_limit":64}}`。`POST /arc/policy/restore` 接收当前 `generation` 与曾存的 `target`，以新代次发布；保留最近 24 个代次。`GET /arc/flushes?after=0&limit=24` 为有界刷盘历史，结果带 `gap`、`first_retained` 和 `latest`。`GET /arc/proc` 返回进程实例、PID、时间和累计进程 I/O。

成功签收会在打开原卷后继续可查。进程可观测状态和策略历史仅在一次运行中有效。介质异常时该道拒绝新写，接收方仍可读取进程已确认的数据。由于真实同步失败的最终磁盘状态可能不确定，回到原卷后用原键复核，保留原始介质证据。

## 运行验证与代表工况

```bash
python3 -m compileall -q arcseal examples
python3 examples/walkthrough.py all
python3 examples/traffic.py --waves 12 --width 8 --shape spread
python3 examples/traffic.py --waves 12 --width 8 --shape cluster
python3 examples/prerelease.py all
```

工作流验证临时使用新卷和随机端口。`traffic.py` 使用当前 HTTP 服务与唯一键，打印每个请求的时间、状态和签收，同时采集刷盘记录及前后进程样本。`spread` 在一波内打散写道，`cluster` 把一波送到同一道并逐波轮转。并行比较应保留原始客户端输出，确认实例标识和历史窗口覆盖。自动化测试延后建设。

## 发布前核验

`prerelease.py` 用合成键在同一次运行里重叠执行换档、停接与他道追加领页，判定追加、停接、换档、领页是否真正重叠：

- `overlap` 让 `ember` 在旧策略下持有一组待确认请求，在线换档并停接 `ember`，同时向 `quartz` 追加并领页。核验逐项对客户端收到的签收、续页链和刷盘覆盖，并独立证明旧组跨过控制动作确认、新组按新档位确认、前后是同一进程实例。
- `control` 顺序执行同样动作。即使没有丢行，核验也必须明确判为未覆盖重叠场景。
- `fault` 往对照证据注入一个重复领取位置和一处页间缺口，核验须指出是哪条道、哪个位置。
- `check <evidence.json>` 复核已存证据；各演练部分支持 `--save` 留存原始证据。

每次运行提交不超过 32 条，含临时进程起落与退出在 20 秒内完成；任一部分未达预期即以非零码退出。
