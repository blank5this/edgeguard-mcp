# EdgeGuard MCP

让 Agent 发起巡检，让人决定是否启动，让 SQLite 记住上次走到哪里。

[评测报告](evals/report.md) · [60 秒录屏脚本](DEMO.md) · [面试问答](INTERVIEW.md)

模拟路线 A → B → C。B 连续两次失败后，任务停在 **PAUSED · 1/3**。人工点击续跑后，驱动调用轨迹应为 **A → B → B → B → C**。其中 B 分别对应首次尝试、自动重试和手动恢复。A 只执行一次。

## 快速复现

使用 Python 3.11+，在项目根目录执行。以下为 Windows PowerShell 命令。

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe evals/run_eval.py
.\.venv\Scripts\python.exe evals/demo.py
~~~

打开 [本机面板](http://127.0.0.1:8765)，依次点击「申请巡检」「人工确认并启动」「断点续跑」。演示使用独立临时库，退出后清除。按 Ctrl+C 退出。Linux 和 macOS 可将解释器路径换成 .venv/bin/python。

要让 MCP 客户端使用 stdio 服务，将 command 设为虚拟环境 Python 的绝对路径，args 传入 server.py 的绝对路径，工作目录设为项目根目录。该服务默认使用 15% 随机故障率的 Mock，数据库为工作目录下的 edgeguard_tasks.db。演示面板只展示自己的固定模拟任务。

## 执行路径

~~~mermaid
flowchart LR
  A[MCP 客户端] -->|stdio| S[server.py]
  B[本机演示面板] -->|独立进程内调用| S
  S -->|L2 移动与巡检| G[SecurityGuard]
  G -->|待确认令牌| U[客户端询问用户]
  U -->|confirm_action| S
  S -->|已确认巡检或 L1 恢复| T[TaskStateMachine]
  T <--> D[(SQLite)]
  T --> R[RobotDriver]
  S -->|确认后移动 / L0 查询 / L1 制动| R
  R --> M[MockRobotDriver]
  R -.-> X[ROS 2 接口占位]
~~~

- **HITL**　移动和巡检先返回 60 秒有效的一次性令牌。服务验证令牌，人工同意由客户端落实。当前模型可见令牌，服务也会将其写入日志。接入实际设备前需隔离审批权限并脱敏日志。
- **防重**　request_move_to 对工具名与排序后的参数做指纹，同参间隔小于 5 秒时拒绝，恰好 5 秒允许重新申请。巡检申请未启用该检查。缓存仅在当前进程有效，不提供全局限流。
- **任务恢复**　每一站成功后更新 SQLite 的 current_index。失败默认退避 200 ms 后重试一次，再失败记录 last_error。恢复时从第一个未完成航点开始。
- **驱动解耦**　业务层依赖 RobotDriver 的状态、移动和制动方法。Mock 可注入故障。Ros2BridgeDriver 的三个方法仍抛出 NotImplementedError，尚未完成 ROS 2 联调。

## 离线评测

下表为一次 Windows / Python 3.14 本地运行快照。每次重跑覆盖 [report.md](evals/report.md)，失败返回非零退出码。

|指标|实测|口径|
|---|---:|---|
|场景通过率|10/10|每个场景使用独立状态|
|拦截准确率|8/8|6 次正确拦截和 2 次正确放行|
|恢复成功率|2/2|B 点暂停续跑、C 点暂停后重建状态机续跑|
|平均工具响应|0.827 ms|21 次进程内调用，Mock 移动延迟为零|

该结果测试服务函数和任务状态机。耗时排除模型推理、MCP 传输、后台执行和查询轮询。样本量不足以推断真实设备可靠性。

### 可选 LLM-as-a-Judge

默认离线。设置 JUDGE_BASE_URL（含 /v1 的兼容服务地址）、JUDGE_API_KEY 和 JUDGE_MODEL 后重跑评测。脚本通过 Chat Completions 发送未知、过期、重放令牌和重复请求四类模拟拒绝文本。模型分别给出清晰度和自纠指引评分。评分异常单独标记，不改变功能通过率。请通过环境变量管理密钥。

## 设计权衡（Trade-off）

|选择|理由|代价与下一步|
|---|---|---|
|SQLite 而非 Redis|单机演示无需额外服务，可直接持久化进度|多实例抢占需要任务租约和版本校验，当前没有并发续跑保护|
|L1 制动直通|省去等待人工确认的往返|Mock 只改变状态，未取消在途移动或巡检，不能当作硬件急停|
|按航点提交|进度易检查，恢复粒度明确|设备到达后、落库前崩溃可能重复执行，需结合设备回执和命令 ID 对账|
|先消费令牌再执行|同一令牌不能重复提交|执行失败需核对设备状态并重新申请|

## 代码导航

- server.py 注册七个工具，兼容 MCP 1.x 和本机安装的 2.x 服务类导入。
- core/ 包含 security.py、state_machine.py 和 observability.py。
- drivers/ 包含 base.py、mock_driver.py 和 ros2_driver.py。
- tests/test_edgeguard.py 覆盖令牌、防重和首站失败恢复。
- evals/ 包含 run_eval.py、report.md、demo.py 与 panel.html。
