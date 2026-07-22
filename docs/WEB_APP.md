# Web App 设计与运行说明

## 1. 功能

Web App 提供一个本地浏览器界面：

```text
上传 DWG/DXF
    ↓
后台识别任务
    ↓
进度轮询
    ↓
结果摘要和标注图
    ↓
基于结构化结果的 OpenAI/DeepSeek 问答
```

前端位于：

```text
web/static/index.html
```

后端位于：

```text
web_app.py
```

## 2. 启动

```powershell
cd C:\Users\liti\Downloads\cad-parser

$env:OPENAI_API_KEY = "你的 OpenAI API Key"
$env:DEEPSEEK_API_KEY = "你的 DeepSeek API Key"

.\start_web.ps1
```

只需要设置当前选择的服务对应的 API Key。

打开：

```text
http://127.0.0.1:8000
```

## 3. LLM 配置

默认配置文件：

```text
llm_config.yaml
```

选择 OpenAI：

```yaml
provider: openai
```

选择 DeepSeek：

```yaml
provider: deepseek
```

完整结构：

```yaml
provider: openai

providers:
  openai:
    api_key: ${OPENAI_API_KEY}
    base_url: https://api.openai.com/v1
    model: gpt-4.1-mini

  deepseek:
    api_key: ${DEEPSEEK_API_KEY}
    base_url: https://api.deepseek.com
    model: deepseek-chat

request:
  timeout_seconds: 60
  max_tokens: 1500
  temperature: 0.2
```

`api_key` 支持环境变量占位符，也支持直接填写。直接填写容易造成泄露，不推荐。

切换 `provider` 后不需要重启服务，因为每次提问都会重新读取配置文件。

可以指定其他配置文件：

```powershell
$env:LLM_CONFIG_PATH = "D:\config\llm_config.local.yaml"
```

## 4. 后台任务

上传成功后，后端生成随机任务 ID：

```text
web-data\<job-id>\
```

文件使用固定内部名称保存，不使用上传文件名作为路径，从而避免路径穿越。

任务阶段：

1. `准备图纸`
2. `DWG 转换为 DXF`
3. `解析图纸和设备表`
4. `识别电气符号`
5. `执行基础规则`
6. `整理结果`
7. `识别完成`

CPU 密集型识别由 `ThreadPoolExecutor` 执行，Web 请求只负责创建任务和查询状态。

当前最大并发分析任务数：

```python
ThreadPoolExecutor(max_workers=2)
```

## 5. API

### `GET /api/llm-config`

返回当前 LLM 服务，但不会返回 API Key：

```json
{
  "provider": "deepseek",
  "model": "deepseek-chat",
  "configured": true
}
```

### `POST /api/jobs`

上传 `.dwg` 或 `.dxf`。

返回：

```json
{"job_id": "随机任务ID"}
```

### `GET /api/jobs/{job_id}`

查询进度和结果：

```json
{
  "status": "running",
  "stage": "识别电气符号",
  "progress": 50
}
```

状态：

- `queued`
- `running`
- `completed`
- `failed`

### `GET /api/jobs/{job_id}/preview`

返回识别标注 PNG。任务完成前返回 HTTP `409`。

### `POST /api/jobs/{job_id}/ask`

请求：

```json
{"question": "设备表中有哪些断路器？"}
```

返回：

```json
{
  "answer": "……",
  "provider": "openai",
  "model": "gpt-4.1-mini"
}
```

当前服务没有可用 API Key 时返回 HTTP `503`。

## 6. 发送给 LLM 服务的数据

不会发送：

- DWG 文件
- DXF 文件
- 标注 PNG
- 完整原始几何实体

会发送：

- 图纸摘要统计
- 设备表名称和型号
- 检测元件 ID
- 元件候选类型
- 坐标和方向
- 检测置信度
- 规则结果
- 最近六轮问答

因此“没有上传原始图纸”不等于“没有发送设计信息”。设备型号和坐标仍可能是敏感数据。

OpenAI 与 DeepSeek 接收相同的结构化上下文。

## 7. LLM 约束

系统提示要求模型：

1. 只能使用结构化数据。
2. 引用检测 ID、设备表行号或规则 ID。
3. 标记低置信度候选。
4. 没有拓扑时拒绝判断上下游和连接关系。
5. 不把候选检测描述成人工确认事实。
6. 不给出未经依据支持的安全结论。

LLM 的回答仍可能出错，必须保留人工复核。

## 8. 数据目录

默认：

```text
cad-parser\web-data\
```

每个任务包含：

- 上传的源文件
- 转换后的 DXF
- 解析 JSON/CSV
- 检测 JSON/CSV
- 标注 PNG
- 校验 JSON/Markdown

可修改：

```powershell
$env:CAD_WEB_DATA_DIR = "D:\cad-analysis-data"
```

当前没有自动清理任务。生产环境应定义：

- 文件保留时间
- 删除审批
- 磁盘配额
- 备份策略
- 审计记录

## 9. 部署限制

当前版本是本地单机 MVP：

- 没有数据库。
- 任务状态只保存在内存中。
- 服务重启后无法恢复旧任务状态。
- 没有账号、登录和权限控制。
- 没有 HTTPS。
- 没有恶意文件扫描。
- 没有请求限流。
- 没有任务取消。
- 没有跨进程任务队列。

不要直接使用：

```powershell
--host 0.0.0.0
```

将服务暴露到办公网或公网，除非已经增加认证、HTTPS 和访问控制。

## 10. 生产化建议

团队部署时建议：

- 使用 Entra ID、OAuth 或企业 SSO。
- 使用反向代理提供 HTTPS。
- 使用 PostgreSQL 保存任务元数据。
- 使用 Redis 与 Celery/RQ 执行后台任务。
- 使用对象存储保存图纸和结果。
- 对上传文件执行扩展名、MIME、大小和恶意内容检查。
- 对 LLM 请求记录 provider、模型、提示版本和响应 ID。
- 对敏感设备信息执行脱敏或使用组织批准的模型端点。
- 增加任务删除和数据保留接口。

## 11. 问答能力边界

当前适合回答：

- 检测到哪些元件类型。
- 某类元件有多少候选。
- 哪些设备型号出现在设备表。
- 某个检测 ID 的坐标和置信度。
- 哪些规则通过、失败或需要复核。

当前不适合回答：

- 某元件实际连接到了哪个母线。
- 断路器是否位于变压器上游。
- 保护定值是否正确。
- 接地路径是否完整。
- 设计是否最终符合某项安全规范。

这些问题依赖尚未实现的连接拓扑和工程参数模型。
