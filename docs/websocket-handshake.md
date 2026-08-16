# WebSocket 建立连接的完整流程（AgentCore Browser 场景）

WebSocket 连接的建立分为两个阶段：**HTTP 握手阶段**（Handshake）和**协议切换后的数据帧阶段**（Framing）。

## 阶段一：HTTP Upgrade 握手

### 1. 客户端发起 HTTP GET 请求，带上升级意图

```
GET /browser-streams/{identifier}/sessions/{session_id}/automation HTTP/1.1
Host: bedrock-agentcore.us-west-2.amazonaws.com
Upgrade: websocket
Connection: Upgrade
Sec-WebSocket-Version: 13
Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==
Authorization: AWS4-HMAC-SHA256 Credential=...   ← SigV4 签名
```

关键字段：

- `Upgrade: websocket` — 声明想切换到 WebSocket 协议
- `Connection: Upgrade` — 告诉中间的代理/服务器这次连接要升级，别当普通请求关掉
- `Sec-WebSocket-Key` — 客户端生成的随机 16 字节，base64 编码，用于防止缓存代理误处理，也用于服务器证明它确实理解 WebSocket 协议

### 2. 服务器校验后返回 101

```
HTTP/1.1 101 Switching Protocols
Upgrade: websocket
Connection: Upgrade
Sec-WebSocket-Accept: s3pPLMBiTxaQ9kYGzzhZRbK+xOo=
```

`Sec-WebSocket-Accept` 的计算方式是固定算法：

```
base64(SHA1(Sec-WebSocket-Key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
```

这个固定 GUID 是 RFC 6455 规定的魔术字符串，客户端收到后会自己算一遍校验值，对上了才认为握手成功——这一步纯粹是协议层面的自证，跟 SigV4 权限校验是两件独立的事（SigV4 由 AWS 网关在返回 101 之前就已经校验完毕，校验不过直接返回 403，不会走到这一步）。

### 3. 握手完成，TCP 连接不断开，但语义变了

同一条 TCP（或 TLS 之上的 TCP）连接，从这一刻起不再是 HTTP 请求-响应模型，而是变成双向、全双工的 WebSocket 数据帧通道。

## 阶段二：数据帧阶段（Framing）

握手完成后，双方按 WebSocket Frame 格式（不再是 HTTP 格式）互相发消息：

```
每个 frame 包含：
├── FIN + opcode（文本/二进制/关闭/ping/pong）
├── MASK 标志位（客户端→服务器的帧必须掩码处理，服务器→客户端不需要）
├── Payload length
└── Payload data
```

在 AgentCore Browser 场景里，这条通道上跑的是 **CDP（Chrome DevTools Protocol）** 的 JSON-RPC 消息，比如 browser-use 发 `Page.navigate`，浏览器返回执行结果和事件。

## 为什么握手阶段是 HTTP，而不是独立协议

- WebSocket 没有独立的握手协议，RFC 6455 明确规定：WebSocket 连接必须以一次合法的 HTTP/1.1 请求开始。
- 复用 HTTP 语义带来的好处：
  - 可以走标准的 80/443 端口，不需要额外开防火墙规则
  - 可以经过普通的反向代理、负载均衡器、CDN（它们都懂 HTTP）
  - 可以复用 HTTP 的认证机制——这正是 SigV4 能生效的原因，因为 SigV4 本质上是对 HTTP 请求（method + headers + path）做签名的
- `ws://` 底层等价于 HTTP，`wss://` 底层等价于 HTTPS（先建立 TLS，再在 TLS 隧道内发起同样的 HTTP Upgrade 握手）。

## 映射到项目代码（`bedrock_agentcore.tools.browser_client.BrowserClient.generate_ws_headers`）

```python
# 1. 构造握手请求并签名（SigV4 只作用在这一步的 HTTP 语义上）
request = AWSRequest(
    method="GET",
    url=f"https://{host}{path}",   # 签名时用 https，因为握手阶段本质是 HTTP(S) 请求
    headers={"host": host, "x-amz-date": ...},
)
auth = SigV4Auth(frozen_credentials, "bedrock-agentcore", self.region)
auth.add_auth(request)   # 生成 Authorization header

# 2. 组装完整的 upgrade headers
headers = {
    "Host": host,
    "X-Amz-Date": request.headers["x-amz-date"],
    "Authorization": request.headers["Authorization"],
    "Upgrade": "websocket",
    "Connection": "Upgrade",
    "Sec-WebSocket-Version": "13",
    "Sec-WebSocket-Key": base64.b64encode(secrets.token_bytes(16)).decode(),  # 客户端随机数
    "User-Agent": f"BrowserSandbox-Client/1.0 (Session: {self.session_id})",
}

# 3. 返回 wss:// URL + headers，交给 WebSocket 客户端库去真正发起握手
ws_url = f"wss://{host}{path}"
return ws_url, headers
```

代码本身**没有**手动处理 101 响应或计算 `Sec-WebSocket-Accept`——这部分由底层 WebSocket 客户端库（browser-use 内部依赖的库）自动完成，`generate_ws_headers` 只负责把 SigV4 签名塞进握手请求的 headers 里。

- 签名对象用 `https://`：SigV4 签的是 HTTP GET 请求本身（host、path、headers），跟 scheme 是 http 还是 ws 无关，SigV4 不认识 `ws`/`wss` 这种 scheme。
- 返回给客户端用 `wss://`：告诉调用方（browser-use / 底层 WebSocket 库）"用 WebSocket 客户端连这个地址"，库内部会自动把它当 TLS + HTTP Upgrade 来处理。

## 时序图总结

```
Client                                          Server (AWS AgentCore)
  |                                                    |
  |--- GET .../automation  (Upgrade: websocket) ------>|
  |    + SigV4 Authorization header                    |  ← 网关先校验 SigV4
  |                                                     |     不过关 → 403，握手终止
  |<--- 101 Switching Protocols ----------------------- |     过关 → 继续走 WS 握手
  |    Sec-WebSocket-Accept: <校验值>                    |
  |                                                     |
  |<===== 双向 WebSocket Frame 流 (CDP JSON-RPC) ======>|
  |                                                     |
  |--- Close frame ------------------------------------>|
  |<--- Close frame ------------------------------------|
```

## 一句话总结

WebSocket 建立 = 一次带特殊 header 的 HTTP GET 请求 + 服务器 101 响应确认协议切换，之后双方改用二进制帧格式通信。SigV4 只保护第一步的 HTTP 握手请求，一旦握手通过、进入帧阶段，鉴权已经完成，不会对每个 frame 再签名。


---

# SigV4 在 AgentCore Browser 场景中的原理和流程

## 一、SigV4 的核心原理

SigV4（Signature Version 4）是 AWS 用来验证"这个 HTTP 请求确实来自持有合法凭证的人，且内容没被篡改"的机制。它的本质是：**用你的密钥对请求的关键内容做 HMAC-SHA256 签名，服务器用同样的密钥重新计算一遍，两者一致就放行**。

它不传输密钥本身（Secret Key 永远不出现在网络上），只传输"密钥对某段内容做哈希运算后的结果"，这样即使请求被截获，攻击者也无法反推出密钥，也无法伪造新的合法请求（因为拿不到密钥就算不出正确签名）。

## 二、frozen_credentials 的获取

```python
boto_session = boto3.Session()
credentials = boto_session.get_credentials()          # 触发凭证链查找
frozen_credentials = credentials.get_frozen_credentials()  # 把"动态凭证对象"固化成静态快照
```

`boto3.Session()` 不传任何参数，依赖 boto3 的默认凭证查找顺序，按优先级从上到下依次尝试：

| 顺序 | 来源 | 典型场景 |
|---|---|---|
| 1 | 显式传参 | 代码里没传，跳过 |
| 2 | 环境变量 `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN` | `.env` 或 shell 设置 |
| 3 | `~/.aws/credentials` 里的 `[default]` profile（或 `AWS_PROFILE` 指定的 profile） | 本地开发最常见 |
| 4 | `~/.aws/config` 里的 SSO / assume-role 配置 | `aws sso login` 之后 |
| 5 | ECS Task Role（容器内的 `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`） | 部署到 Fargate/ECS |
| 6 | EC2 Instance Metadata Service (IMDS) | 部署到 EC2 |
| 7 | Lambda 执行角色 | 跑在 Lambda 里 |

返回的 `credentials` 对象可能是 `Credentials`（静态）或 `RefreshableCredentials`（会自动刷新，来自 assume-role / SSO / 容器角色 / IMDS）。SigV4 签名算法需要一组不会在计算过程中变化的静态值，因此调用 `.get_frozen_credentials()` 锁定当前时刻的凭证快照（`access_key` / `secret_key` / `token`），避免签名计算过程中凭证被后台线程刷新导致不一致。

在 AgentCore Browser 场景中，最终凭证来源取决于运行环境：
- 本地跑 `agentcore_runtime.py` 测试：来自本机 `~/.aws/credentials`（或 `AWS_PROFILE` 指定的 profile）
- 部署到 AgentCore Runtime 容器后：来自容器运行时注入的执行角色（IAM Role），通过 STS AssumeRole 生成的临时凭证注入到容器环境变量或 IMDS，boto3 自动识别并刷新

## 三、签名要素

```python
auth = SigV4Auth(frozen_credentials, "bedrock-agentcore", self.region)
```

| 要素 | 值 | 作用 |
|---|---|---|
| Credentials | `frozen_credentials`（access key + secret key + 可选 token） | 密钥材料 |
| Service | `"bedrock-agentcore"` | 限定签名只对这个服务有效，防止跨服务重放 |
| Region | `self.region`（如 `us-west-2`） | 限定签名只对这个 region 有效 |

这两个字符串（service + region）会被编入所谓的 **credential scope**，格式是：

```
{日期}/{region}/{service}/aws4_request
```

即使密钥没变，签名结果也会因为 service/region 不同而完全不同——这是为什么代码里显式传了 `"bedrock-agentcore"` 而不是让 SDK 自动猜。

## 四、完整签名流程（四步）

**第 1 步：构造 Canonical Request（规范化请求）**

```python
request = AWSRequest(
    method="GET",
    url=f"https://{host}{path}",
    headers={
        "host": host,
        "x-amz-date": ...,
    },
)
```

把 HTTP 方法、路径、query string、指定的 headers（这里是 `host` 和 `x-amz-date`）按固定格式拼接成一个标准化字符串，例如：

```
GET
/browser-streams/{identifier}/sessions/{session_id}/automation

host:bedrock-agentcore.us-west-2.amazonaws.com
x-amz-date:20260804T120000Z

host;x-amz-date
{请求体的 SHA256 哈希，GET 请求通常是空 body 的哈希}
```

**第 2 步：构造 String to Sign（待签名字符串）**

```
AWS4-HMAC-SHA256
{时间戳}
{credential scope: 日期/region/service/aws4_request}
{第1步 canonical request 的 SHA256 哈希}
```

**第 3 步：计算签名密钥并签名**

SigV4 的核心技巧是**密钥推导链**（Signing Key Derivation），不是直接用 Secret Key 签名，而是逐层派生出一个当天专用的临时签名密钥：

```
kDate    = HMAC-SHA256("AWS4" + SecretKey, 日期)
kRegion  = HMAC-SHA256(kDate, region)
kService = HMAC-SHA256(kRegion, "bedrock-agentcore")
kSigning = HMAC-SHA256(kService, "aws4_request")

Signature = HMAC-SHA256(kSigning, 第2步的 String to Sign)
```

这样设计的好处：即使某个派生密钥泄露，也只能在特定日期/region/service 范围内伪造请求，爆炸半径被严格限制。

**第 4 步：把签名塞进 Authorization header**

```python
auth.add_auth(request)   # 内部执行上面 1-3 步，结果写入 request.headers["Authorization"]
```

最终 `Authorization` header 的格式：

```
AWS4-HMAC-SHA256 Credential=AKIA.../20260804/us-west-2/bedrock-agentcore/aws4_request, SignedHeaders=host;x-amz-date, Signature=<计算出的十六进制哈希>
```

三部分含义：
- `Credential=...` — 用的哪个 access key，以及 credential scope
- `SignedHeaders=host;x-amz-date` — 声明只有这两个 header 参与了签名计算（服务端收到请求后，只会重新计算这两个 header 对应的签名，其他 header 即使被中间代理修改也不影响验证）
- `Signature=...` — 第 3 步算出的最终签名值

## 五、`generate_ws_headers()` 返回的 headers 拆解

```python
headers = {
    "Host": host,                                          # 普通字段，非签名
    "X-Amz-Date": request.headers["x-amz-date"],            # SigV4 相关（签名输入的一部分）
    "Authorization": request.headers["Authorization"],      # SigV4 签名本体
    "Upgrade": "websocket",                                 # WebSocket 协议字段，与 SigV4 无关
    "Connection": "Upgrade",                                # 同上
    "Sec-WebSocket-Version": "13",                           # 同上
    "Sec-WebSocket-Key": base64.b64encode(...).decode(),     # 同上
    "User-Agent": f"BrowserSandbox-Client/1.0 ...",           # 普通字段，非签名
}
if frozen_credentials.token:
    headers["X-Amz-Security-Token"] = frozen_credentials.token  # SigV4 相关（STS 临时凭证令牌）
```

分三类：

**1. SigV4 直接产出的字段**
- `Authorization`：`auth.add_auth(request)` 计算出的签名结果直接搬进最终 headers

**2. SigV4 签名过程的输入/伴生字段**
- `X-Amz-Date`：签名计算时必须用到的时间戳（如果这个值和实际请求发出的时间差太大，服务端会拒绝——SigV4 有时间窗口校验，通常 ±15 分钟内有效）
- `X-Amz-Security-Token`：如果用的是临时凭证（STS AssumeRole / 容器角色 / SSO），除了签名，还必须把 session token 一起带上，否则服务端拿着签名去校验时找不到对应的临时凭证记录，会报 `InvalidClientTokenId` 或签名不匹配

**3. 与 SigV4 完全无关的字段**
- `Host`、`User-Agent`：普通 HTTP 字段
- `Upgrade` / `Connection` / `Sec-WebSocket-Version` / `Sec-WebSocket-Key`：WebSocket 协议要求的字段，跟 AWS 鉴权无关，纯粹是让服务器知道"这是一次协议升级请求"

## 六、服务端如何验证（对称过程）

AWS 网关收到这条 WebSocket Upgrade 请求后：

1. 解析 `Authorization` header，取出 `Credential` 里的 access key
2. 用这个 access key 去 IAM 后台查出对应的 Secret Key（AWS 自己保存的，请求里从来没传过 Secret Key）
3. 拿着这个 Secret Key，用请求里同样的 `host`、`x-amz-date`、method、path，重新走一遍上面的四步计算
4. 比较自己算出的签名和请求里 `Signature=` 的值是否一致
   - 一致 → 校验通过，同时会检查 `X-Amz-Date` 是否在允许的时间窗口内（通常 ±15 分钟，防重放攻击）
   - 不一致或超时 → 返回 403，握手在这里就终止，不会进入 101 响应
5. 校验通过后，还会走 IAM 权限判定——即这个 access key 对应的身份是否有 `bedrock-agentcore:ConnectBrowserAutomationStream` 权限

## 七、时序总览

```
本地内存计算（不涉及网络）
  frozen_credentials 获取 ──► SigV4 四步计算 ──► Authorization header 生成
                                                        │
                                                        ▼
                              headers = {..., "Authorization": ..., "Upgrade": "websocket", ...}
                                                        │
                                                        ▼
━━━━━━━━━━━━━━━━━━━━━━━━ 网络层，此刻才真正发包 ━━━━━━━━━━━━━━━━━━━━━━━━
  TCP 三次握手 ──► TLS 握手 ──► HTTP GET 请求（带上面的 headers）发出
                                                        │
                                                        ▼
                                    AWS 网关：重算签名 + 校验时间窗 + 校验 IAM 权限
                                          │不通过 → 403                │通过
                                          ▼                             ▼
                                        连接终止                101 Switching Protocols
                                                                        │
                                                                        ▼
                                                          双向 WebSocket Frame 流（CDP）
```

## 八、这个场景里 SigV4 的特殊之处

对比标准 SigV4 用法（比如签一个 S3 GetObject 请求），这里有两个不寻常的点：

1. **签的是 WebSocket 握手请求，而不是普通 API 调用**——但对 SigV4 算法来说没有区别，它只认识"这是一条 HTTP GET 请求"，不关心这条请求之后会不会切换协议。
2. **只签了两个 header（`host` + `x-amz-date`）**，没有像很多 API 调用一样签更多 header 或 query 参数。这是因为 WebSocket 客户端库最终会自己再加 `Upgrade`、`Connection`、`Sec-WebSocket-Key` 等字段——如果这些字段被纳入签名，一旦底层库用不同方式生成 `Sec-WebSocket-Key`（每次都是随机数），会导致签名和实际发出的请求不一致而校验失败。所以设计上刻意只签名"不会变"的核心身份信息，让 WebSocket 协议相关的字段游离在签名范围外。
