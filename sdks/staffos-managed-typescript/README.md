# StaffOS Managed Agents — TypeScript

服务端持有的 Agent 会话：创建、发消息、跟事件流、按游标重放。

零依赖。`fetch` 在目标运行时里本来就有（Node 18+ / Deno / Bun / 浏览器），
读 SSE 也就是在 response body 上几行的事。

## 用

token 在控制台签发（工作区设置 → Managed Agents → Tokens，需要 admin 或 owner），
明文只在签发那一次出现。

```ts
import { ManagedAgentsClient } from '@staffos/managed-agents'

const client = new ManagedAgentsClient({
  baseUrl: 'https://example.com/staffos/api/v1/managed',
  token: 'sfsk-...',
})

const session = await client.createSession(agentId, { message: '把昨天的告警汇总一下' })

for await (const event of client.follow(session.id)) {
  console.log(event.seq, event.type)
}
```

`follow` 跟到会话回 idle 为止，中间断线自动重连——**用的是它实际吐给你的最后一个
`seq`**，不是服务端以为发到哪了。所以断在半程不会重、也不会漏。
传 `signal` 可以随时停。

### 补历史

事件的 `seq` 在一个会话里是稠密且全序的，所以「我处理到 41 了，后面的给我」
就是一个数字的事：

```ts
for await (const event of client.replay(session.id, 41)) { /* ... */ }
```

崩溃重启之后接着跟，就是这两个拼起来：

```ts
let last = loadCheckpoint()
for await (const e of client.replay(sessionId, last)) { handle(e); last = e.seq }
for await (const e of client.follow(sessionId, { after: last })) { handle(e); last = e.seq }
```

### 错误

非 2xx 一律抛 `ManagedAgentsError`。**分支判断认 `reason`，别认 `message`**——
前者是稳定的机器可读串，后者是写给人看的，随时会改。

```ts
import { ManagedAgentsError } from '@staffos/managed-agents'

try {
  await client.send(sessionId, '再来一次')
} catch (error) {
  if (error instanceof ManagedAgentsError) {
    if (error.reason === 'session_busy') {
      /* 上一轮还在跑 */
    }
    if (error.reason === 'budget_reached') {
      /* 调大或清掉预算就能接着用 */
    }
    if (error.reason === 'rate_limited') {
      /* 看响应头 Retry-After */
    }
  }
}
```

### 定时

```ts
await client.createTrigger(
  '每天的告警汇总',
  agentId,
  '0 3 * * *',
  [{ type: 'user.message', content: [{ type: 'text', text: '汇总昨天' }] }],
  { timezone: 'Asia/Shanghai' },
)
```

每次触发**开一个新会话**——会话既是对话的单位也是预算的单位。

## 不在这里的东西

- **没有 CLI worker**。这是个薄封装，进程编排是调用方的事。
- **返回的就是服务端的 JSON**。类型标了你真正会去取的那几个字段，其余放行，
  所以服务端新加的字段今天就能读到，不用等谁重新生成一遍。
- **webhook 不在对外 API 上**，所以也不在这里：注册 webhook 会生成签名密钥并把会话
  活动推到指定地址，那是控制台里 admin 干的事。
