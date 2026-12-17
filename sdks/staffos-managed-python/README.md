# StaffOS Managed Agents — Python

服务端持有的 Agent 会话：创建、发消息、跟事件流、按游标重放。

零依赖，只用标准库——包括读 SSE。一个 SDK 硬拖进来一个 HTTP 库，就可能跟调用方
自己选的那个打架。

## 装

```bash
pip install -e sdks/staffos-managed-python
```

## 用

token 在控制台签发（工作区设置 → Managed Agents → Tokens，需要 admin 或 owner），
明文只在签发那一次出现。

```python
from staffos_managed import ManagedAgentsClient

client = ManagedAgentsClient(
    "https://example.com/staffos/api/v1/managed",
    token="sfsk-...",
)

session = client.create_session(agent_id, message="把昨天的告警汇总一下")

for event in client.follow(session["id"]):
    print(event["seq"], event["type"])
```

`follow` 跟到会话回 idle 为止，中间断线自动重连——**用的是它实际吐给你的最后一个
`seq`**，不是服务端以为发到哪了。所以断在半程不会重、也不会漏。

### 补历史

事件的 `seq` 在一个会话里是稠密且全序的，所以「我处理到 41 了，后面的给我」
就是一个数字的事：

```python
for event in client.replay(session["id"], after=41):
    ...
```

崩溃重启之后接着跟，就是这两个拼起来：

```python
last = load_checkpoint()  # 你自己存的那个 seq
for event in client.replay(session_id, after=last):
    handle(event)
    last = event["seq"]
for event in client.follow(session_id, after=last):
    handle(event)
    last = event["seq"]
```

### 错误

非 2xx 一律抛 `ManagedAgentsError`。**分支判断认 `reason`，别认 `message`**——
前者是稳定的机器可读串，后者是写给人看的，随时会改。

```python
from staffos_managed import ManagedAgentsError

try:
    client.send(session_id, "再来一次")
except ManagedAgentsError as exc:
    if exc.reason == "session_busy":  # 上一轮还在跑
        ...
    elif exc.reason == "budget_reached":  # 预算花完了，调大或清掉就能接着用
        ...
    elif exc.reason == "rate_limited":  # 看响应头 Retry-After
        ...
```

### 定时

```python
client.create_trigger(
    name="每天的告警汇总",
    agent_id=agent_id,
    cron_expression="0 3 * * *",
    events=[{"type": "user.message", "content": [{"type": "text", "text": "汇总昨天"}]}],
    timezone="Asia/Shanghai",
)
```

每次触发**开一个新会话**——会话既是对话的单位也是预算的单位。

## 不在这里的东西

- **没有 CLI worker**。这是个薄封装，进程编排是调用方的事。
- **返回的就是服务端的 JSON**，没有生成的 model 类。服务端新加的字段今天就能读到，
  不用等谁重新生成一遍。
- **webhook 不在对外 API 上**，所以也不在这里：注册 webhook 会生成签名密钥并把会话
  活动推到指定地址，那是控制台里 admin 干的事。
