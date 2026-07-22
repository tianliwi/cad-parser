# 电气 CAD 元件识别与规则校验 MVP

本项目用于从电气系统 DXF 图纸中提取设备表、识别电气符号，并使用可配置规则生成初步校验报告。

当前版本针对 `cad.dxf` 这类已经被打散的图纸设计：图中的元件不再是可直接读取的 CAD 块，而是普通直线、圆、圆弧和多段线。工具会从图纸自己的“图例”中自动截取符号模板，再到整张图中搜索相同或旋转后的符号。

> 这是工程验证 MVP，不是最终的电气安全审查系统。检测结果必须结合标注图、置信度和工程师审核使用。

## 当前能力

- 读取 DXF 中的块、属性、图层、文字及几何实体。
- 如果图纸仍包含块引用，将块引用列为显式元件。
- 从“主要设备表”提取设备名称、型号和规格。
- 从图纸图例学习 11 种电气符号。
- 支持符号按 `0°`、`90°`、`180°`、`270°` 四个方向匹配。
- 输出元件坐标、边界框、方向和置信度。
- 生成带红色检测框的图纸预览。
- 使用 YAML 规则执行确定性检查。
- 输出适合后续交给 LLM 解释的结构化 JSON。

当前支持的图例文字与内部类型如下：

| 图例文字 | 内部类型 |
|---|---|
| 断路器 | `circuit_breaker` |
| 隔离开关 | `disconnect_switch` |
| 接地开关 | `grounding_switch` |
| 熔断器 | `fuse` |
| 避雷器 | `surge_arrester` |
| 消弧线圈 | `arc_suppression_coil` |
| 电压互感器 | `voltage_transformer` |
| 电流互感器 | `current_transformer` |
| 带电显示装置 | `voltage_presence_indicator` |
| 过电压保护装置 | `overvoltage_protection` |
| 电缆终端 | `cable_termination` |

## 项目结构

```text
cad-parser\
├── README.md
├── requirements.txt
├── parse_cad.py
├── detect_symbols.py
├── validate_design.py
├── run_mvp.py
├── web_app.py
├── start_web.ps1
├── llm_config.yaml
├── rules.yaml
├── web\
│   └── static\
│       └── index.html
└── docs\
    ├── ARCHITECTURE.md
    └── WEB_APP.md
```

| 文件 | 用途 |
|---|---|
| `parse_cad.py` | 解析 DXF、提取块引用、文字、设备表及实体统计。 |
| `detect_symbols.py` | 从图例生成模板并检测打散后的电气符号。 |
| `validate_design.py` | 执行 `rules.yaml` 中的确定性规则。 |
| `run_mvp.py` | 依次执行解析、检测和校验三个阶段。 |
| `web_app.py` | FastAPI Web 后端、后台任务、结果接口和多服务 LLM 问答。 |
| `start_web.ps1` | 在本机启动 Web App。 |
| `llm_config.yaml` | 在 OpenAI 与 DeepSeek 之间切换，并配置模型和 API Key 来源。 |
| `rules.yaml` | 当前启用的设计检查规则。 |
| `docs/ARCHITECTURE.md` | 算法、数据流、设计取舍和后续拓扑方案。 |
| `docs/WEB_APP.md` | Web 接口、数据处理、安全边界和部署说明。 |
| `docs/RECOGNITION_IMPROVEMENT_PLAN.md` | 识别准确率提升路线、工期、人员和成本估算。 |

## 运行环境

- Windows 10 或 Windows 11
- Python 3.12
- 输入格式：DXF

Python 依赖：

- `ezdxf`：读取 DXF 和展开块引用。
- `numpy`：图像和矩阵数据。
- `opencv-python-headless`：模板匹配、旋转、去重和标注。
- `PyYAML`：读取校验规则。
- `matplotlib`：预留的绘图支持。
- `FastAPI` 和 `Uvicorn`：Web 服务。
- `python-multipart`：图纸上传。
- `openai`：识别完成后的结构化问答。

## Web App

### 配置 LLM 服务

编辑：

```text
C:\Users\liti\Downloads\cad-parser\llm_config.yaml
```

使用 OpenAI：

```yaml
provider: openai
```

使用 DeepSeek：

```yaml
provider: deepseek
```

配置文件每次问答都会重新读取，因此修改 `provider` 后不需要重启 Web App。

### 完整配置格式

默认配置：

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

字段说明：

| 字段 | 必填 | 说明 |
|---|---|---|
| `provider` | 是 | 当前服务，可选 `openai` 或 `deepseek`。 |
| `providers.<name>.api_key` | 是 | API Key 或环境变量占位符。 |
| `providers.<name>.base_url` | 是 | OpenAI-compatible API 地址。 |
| `providers.<name>.model` | 是 | 当前服务使用的模型名称。 |
| `request.timeout_seconds` | 否 | 单次请求超时，默认 60 秒。 |
| `request.max_tokens` | 否 | 最大回答 token 数，默认 1500。 |
| `request.temperature` | 否 | 回答随机度，默认 0.2。工程问答建议使用较低值。 |

后端统一调用 OpenAI-compatible Chat Completions 接口，因此 OpenAI 和 DeepSeek 使用相同的提示词、结构化上下文和返回处理逻辑。

### 设置 API Key

在启动 Web App 的同一个 PowerShell 窗口中设置：

```powershell
$env:OPENAI_API_KEY = "你的 OpenAI API Key"
$env:DEEPSEEK_API_KEY = "你的 DeepSeek API Key"
```

不要把 API Key 写进 Python、HTML、README 或提交到 Git。

只需要设置当前 `provider` 对应的 Key。模型名称和 `base_url` 在 `llm_config.yaml` 中修改。

配置文件也允许直接填写 `api_key`，但不推荐这样做：

```yaml
api_key: sk-...
```

推荐保留环境变量占位符：

```yaml
api_key: ${OPENAI_API_KEY}
```

环境变量必须在启动服务的 PowerShell 窗口中设置。服务启动后，在另一个 PowerShell 中修改环境变量不会影响已经运行的进程，此时需要重新启动 Web App。

### OpenAI 配置示例

`llm_config.yaml`：

```yaml
provider: openai

providers:
  openai:
    api_key: ${OPENAI_API_KEY}
    base_url: https://api.openai.com/v1
    model: gpt-4.1-mini
```

PowerShell：

```powershell
$env:OPENAI_API_KEY = "sk-..."
.\start_web.ps1
```

如果账号不能使用 `gpt-4.1-mini`，只需修改配置中的 `model`。

### DeepSeek 配置示例

`llm_config.yaml`：

```yaml
provider: deepseek

providers:
  deepseek:
    api_key: ${DEEPSEEK_API_KEY}
    base_url: https://api.deepseek.com
    model: deepseek-chat
```

PowerShell：

```powershell
$env:DEEPSEEK_API_KEY = "sk-..."
.\start_web.ps1
```

### 运行时切换服务

服务运行期间可以直接把：

```yaml
provider: openai
```

改成：

```yaml
provider: deepseek
```

下一次提问会使用新服务，不需要重启。Web 页面会显示当前 provider、模型以及 API Key 是否已配置。

### 使用独立的本地配置文件

如果不希望修改项目内的默认配置，可以复制一份：

```powershell
Copy-Item .\llm_config.yaml D:\config\llm_config.local.yaml
$env:LLM_CONFIG_PATH = "D:\config\llm_config.local.yaml"
```

然后启动 Web App。`llm_config.local.yaml` 已加入 `.gitignore`。

### 启动

```powershell
cd C:\Users\liti\Downloads\cad-parser
.\start_web.ps1
```

也可以直接运行：

```powershell
python -m uvicorn web_app:app --host 127.0.0.1 --port 8000
```

浏览器打开：

<http://127.0.0.1:8000>

### 操作流程

1. 选择 `.dwg` 或 `.dxf` 图纸。
2. 点击“开始识别”。
3. 等待 DWG 转换、设备表提取、符号识别和规则校验。
4. 查看元件数量、规则结果和标注预览图。
5. 在“图纸问答”中询问元件类型、数量、设备型号、坐标、置信度和基础规则结果。

DWG 在本机通过 ODA File Converter 转换。原始 DWG/DXF 和标注图片不会发送给 OpenAI 或 DeepSeek。

LLM 会收到以下结构化数据：

- 图纸解析摘要
- 设备表名称与型号
- 候选元件 ID、类型、坐标、方向和置信度
- 基础规则结果
- 已知限制

这些结构化数据仍可能包含敏感的设备名称、型号和位置。使用外部 LLM 服务前应确认组织的数据处理政策允许发送这些信息。

### LLM 配置状态接口

访问：

```text
GET /api/llm-config
```

返回示例：

```json
{
  "provider": "deepseek",
  "model": "deepseek-chat",
  "configured": true
}
```

接口不会返回 API Key。

问答接口返回：

```json
{
  "answer": "……",
  "provider": "deepseek",
  "model": "deepseek-chat"
}
```

### Web 环境变量

| 环境变量 | 默认值 | 作用 |
|---|---|---|
| `OPENAI_API_KEY` | 无 | OpenAI API Key。 |
| `DEEPSEEK_API_KEY` | 无 | DeepSeek API Key。 |
| `LLM_CONFIG_PATH` | `llm_config.yaml` | 指定其他 LLM 配置文件。 |
| `ODA_FILE_CONVERTER` | 自动查找 | ODA 转换器完整路径。 |
| `CAD_WEB_DATA_DIR` | `web-data` | 上传文件和结果目录。 |
| `CAD_MAX_UPLOAD_MB` | `100` | 单个上传文件最大 MB 数。 |

示例：

```powershell
$env:CAD_MAX_UPLOAD_MB = "200"
$env:CAD_WEB_DATA_DIR = "D:\cad-analysis-data"
$env:ODA_FILE_CONVERTER = "C:\Tools\ODAFileConverter.exe"
$env:LLM_CONFIG_PATH = "D:\config\llm_config.local.yaml"
```

### Web 安全限制

- 默认只监听 `127.0.0.1`，仅供本机访问。
- 当前没有用户登录、权限控制或租户隔离。
- 不应直接绑定公网地址。
- 如需团队使用，应增加 HTTPS、身份认证、访问控制、审计日志和数据保留策略。
- 任务状态保存在进程内存中，服务重启后旧任务不能从页面恢复。
- 上传文件和结果保存在 `web-data`，需要按组织政策定期清理。

详细说明见 [docs/WEB_APP.md](docs/WEB_APP.md)。

## 安装

打开 PowerShell：

```powershell
cd C:\Users\liti\Downloads\cad-parser

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

如果 PowerShell 不允许激活虚拟环境，可以直接使用虚拟环境中的 Python：

```powershell
C:\Users\liti\Downloads\cad-parser\.venv\Scripts\python.exe `
  -m pip install -r C:\Users\liti\Downloads\cad-parser\requirements.txt
```

## 从 DWG 转换为 DXF

分析程序直接读取 DXF。如果输入是 DWG，需要先用 ODA File Converter 在本地转换。不要把包含敏感设计的图纸上传到在线转换网站。

ODA File Converter 官方地址：

<https://www.opendesign.com/guestfiles/oda_file_converter>

本机安装位置为：

```text
C:\Users\liti\AppData\Local\Programs\ODA\ODAFileConverter 27.1.0\ODAFileConverter.exe
```

ODA 命令行按文件夹批量转换。建议建立一个只包含目标 DWG 的临时输入目录：

```powershell
$converter = "C:\Users\liti\AppData\Local\Programs\ODA\ODAFileConverter 27.1.0\ODAFileConverter.exe"
$inputDir = "C:\temp\dwg-input"
$outputDir = "C:\temp\dxf-output"

New-Item -ItemType Directory -Force $inputDir, $outputDir | Out-Null
Copy-Item "C:\Users\liti\Downloads\cad.dwg" "$inputDir\cad.dwg"

& $converter $inputDir $outputDir ACAD2018 DXF 0 1 "*.DWG"
```

参数含义：

```text
ODAFileConverter <输入目录> <输出目录> <版本> <格式> <递归> <审计> <过滤器>
```

- `ACAD2018`：输出 AutoCAD 2018 / AC1032 格式。
- `DXF`：输出 DXF。
- `0`：不递归扫描子目录。
- `1`：转换时执行审计与修复。
- `*.DWG`：只处理 DWG 文件。

## 一键运行

推荐直接执行完整流水线：

```powershell
cd C:\Users\liti\Downloads\cad-parser

python run_mvp.py C:\Users\liti\Downloads\cad.dxf
```

如果使用虚拟环境但没有激活：

```powershell
C:\Users\liti\Downloads\cad-parser\.venv\Scripts\python.exe `
  C:\Users\liti\Downloads\cad-parser\run_mvp.py `
  C:\Users\liti\Downloads\cad.dxf
```

流水线依次执行：

1. `parse_cad.py`
2. `detect_symbols.py`
3. `validate_design.py`

输出文件默认生成在输入 DXF 所在目录。

## 分阶段运行

### 1. 解析 DXF 和设备表

```powershell
python parse_cad.py C:\Users\liti\Downloads\cad.dxf
```

主要输出：

- `cad-components.json`
- `cad-components.csv`
- `cad-equipment.csv`

如果图纸包含 `INSERT` 块引用，`cad-components.csv` 会列出：

- 块名称
- 图层
- 模型空间或布局空间
- 坐标
- 旋转角度
- 缩放比例
- 块属性
- 嵌套块路径

如果图纸已打散，该文件可能没有元件行。此时仍会提取设备表、文字、图层和几何统计。

### 2. 检测打散后的符号

```powershell
python detect_symbols.py C:\Users\liti\Downloads\cad.dxf
```

主要输出：

- `cad-detections.json`
- `cad-detections.csv`
- `cad-detections.png`

可调参数：

```powershell
python detect_symbols.py C:\Users\liti\Downloads\cad.dxf `
  --pixels-per-unit 16
```

统一覆盖所有元件的置信度阈值：

```powershell
python detect_symbols.py C:\Users\liti\Downloads\cad.dxf `
  --threshold 0.75
```

参数说明：

- `--pixels-per-unit`：每个 CAD 单位对应的像素数。数值越高，细小符号越清晰，但内存和运行时间增加。
- `--threshold`：覆盖代码内每种符号的独立阈值。阈值降低会提高召回率，同时增加误报。
- `--output-prefix`：指定输出文件名前缀。

示例：

```powershell
python detect_symbols.py C:\Users\liti\Downloads\cad.dxf `
  --output-prefix C:\Users\liti\Downloads\result\design
```

### 3. 执行规则校验

```powershell
python validate_design.py `
  C:\Users\liti\Downloads\cad-detections.json `
  C:\Users\liti\Downloads\cad-equipment.csv `
  C:\Users\liti\Downloads\cad-parser\rules.yaml `
  --output-prefix C:\Users\liti\Downloads\cad-validation
```

主要输出：

- `cad-validation.json`
- `cad-validation.md`

## 输出文件

| 文件 | 内容 |
|---|---|
| `cad-components.json` | 完整解析报告，包括块、文字、图层、实体统计和设备表。 |
| `cad-components.csv` | 显式块元件清单；打散图纸中可能为空。 |
| `cad-equipment.csv` | 从主要设备表提取的设备名称和型号。 |
| `cad-detections.json` | 所有图例模板检测结果及坐标。 |
| `cad-detections.csv` | 便于 Excel 查看和过滤的检测清单。 |
| `cad-detections.png` | 红框标注的整张图纸，必须人工检查。 |
| `cad-validation.json` | 结构化规则结果及 `llm_context`。 |
| `cad-validation.md` | 人类可读的检查报告。 |

`cad-detections.json` 中每个检测结果类似：

```json
{
  "id": "detected-0001",
  "source_label": "断路器",
  "component_type": "circuit_breaker",
  "confidence": 0.71,
  "rotation_degrees": 90,
  "scale": 1.0,
  "center": [3974.6, 3567.7],
  "world_box": [3972.8, 3563.2, 3976.4, 3572.2]
}
```

字段说明：

- `source_label`：模板对应的图例名称。
- `component_type`：规范化后的英文类型。
- `confidence`：OpenCV 模板匹配分数，不等同于安全结论可信度。
- `rotation_degrees`：模板匹配时的旋转角度。
- `center`：元件中心的 CAD 世界坐标。
- `world_box`：元件边界框 `[min_x, min_y, max_x, max_y]`。

## 检查标注图

打开：

```text
C:\Users\liti\Downloads\cad-detections.png
```

建议逐类检查：

1. 红框是否完整覆盖符号。
2. 是否把表格线、文字或母线误识别为元件。
3. 是否漏掉了旋转或变形后的符号。
4. 低置信度结果是否应保留。
5. 图例本身是否已从最终结果中排除。

当前 `cad.dxf` 的一次运行结果为：

- 检测元件：57 个
- 元件类型：11 种
- 设备表：25 行
- 低于 `0.65` 的检测：10 个，需要人工复核

这些数字是当前阈值下的 MVP 结果，不应视为经过人工标注验证的准确数量。

## 修改规则

规则位于 `rules.yaml`。

### 最少元件数量

```yaml
- id: breaker-present
  type: min_detected_components
  description: The design should contain at least one circuit breaker.
  severity: error
  component_type: circuit_breaker
  minimum: 1
```

### 最低检测置信度

```yaml
- id: detection-confidence
  type: minimum_confidence
  description: Low-confidence detections require engineer review.
  severity: warning
  threshold: 0.65
```

### 设备表必填字段

```yaml
- id: equipment-model-required
  type: schedule_field_required
  description: Every equipment row should include a model.
  severity: warning
  field: model_or_specification
```

当前规则引擎支持：

| 规则类型 | 用途 |
|---|---|
| `min_detected_components` | 要求某种元件至少出现指定数量。 |
| `minimum_confidence` | 将低置信度检测标记为人工复核。 |
| `schedule_field_required` | 检查设备表中的字段是否为空。 |

目前尚不支持“变压器上游必须有断路器”这类拓扑规则，因为系统还没有重建导线、端子和网络连接。

## LLM 的正确接入方式

`cad-validation.json` 包含：

```json
{
  "llm_context": {
    "instruction": "Explain these deterministic findings...",
    "facts": {
      "component_counts": {},
      "equipment_schedule": []
    }
  }
}
```

推荐把 `llm_context` 和规则结果发送给 LLM，让 LLM：

- 用自然语言解释确定性检查结果。
- 生成中文报告。
- 将规范条款转换为候选 YAML 规则。
- 总结需要工程师复核的位置。

不要让 LLM：

- 根据截图自行判定导线一定连接。
- 猜测缺失的电压、电流或设备额定值。
- 在没有标准条款来源时给出安全合格结论。
- 覆盖确定性规则引擎的结果。

## 常见问题

### Web 页面显示 `API Key 未配置`

检查：

1. `llm_config.yaml` 中的 `provider` 是否正确。
2. 当前 provider 的 `api_key` 占位符是否正确。
3. 环境变量是否在启动 Web App 的同一个 PowerShell 中设置。
4. 设置环境变量后是否重新启动了已经运行的服务。

可以在 PowerShell 中检查变量是否存在：

```powershell
Test-Path Env:OPENAI_API_KEY
Test-Path Env:DEEPSEEK_API_KEY
```

不要输出 API Key 的实际内容。

### 提示 `LLM 配置中没有 provider`

`provider` 的值必须与 `providers` 下的键一致：

```yaml
provider: deepseek

providers:
  deepseek:
    ...
```

### 提示模型不存在或无权限

修改当前 provider 的 `model`。模型名称由对应服务账号的实际权限决定。

### OpenAI 或 DeepSeek 请求超时

提高：

```yaml
request:
  timeout_seconds: 120
```

同时检查网络、代理、服务状态和 `base_url`。

### 切换 provider 后仍然使用旧服务

- 确认修改的是当前生效的配置文件。
- 如果设置了 `LLM_CONFIG_PATH`，项目目录中的 `llm_config.yaml` 不会生效。
- 刷新 Web 页面查看当前服务。
- 下一次提问才会读取新配置，已经发出的请求不会切换。

### 提示 `no supported electrical symbol legend found`

当前识别器要求图纸中存在 `LEGEND_SYMBOLS` 定义的中文图例文字。处理办法：

1. 检查 DXF 中是否仍保留文字实体。
2. 在 `detect_symbols.py` 的 `LEGEND_SYMBOLS` 中增加实际图例名称。
3. 如果没有图例，需要建立外部标准符号库。

### 检测结果太多

- 提高 `--threshold`，例如 `0.80`。
- 提高特定符号在 `LEGEND_SYMBOLS` 中的默认阈值。
- 检查模板窗口是否包含了相邻图形或边框。

### 漏检很多

- 降低阈值。
- 增大 `--pixels-per-unit`。
- 增加旋转、缩放或不同标准的模板。
- 检查目标符号与图例符号是否真的相同。

### 内存占用较高

降低栅格分辨率：

```powershell
python detect_symbols.py C:\Users\liti\Downloads\cad.dxf `
  --pixels-per-unit 10
```

### `cad-components.csv` 为空

这通常表示模型空间没有 `INSERT` 块引用，即符号已被打散。继续查看：

- `cad-equipment.csv`
- `cad-detections.csv`
- `cad-detections.png`

## 当前限制

### 检测结果不是完整元件清单

当前输出是超过置信度阈值的候选元件，不保证识别出图纸中的所有元件。设备表、显式块和符号检测结果需要结合使用，不能只依赖 `cad-detections.csv`。

### 图例可能没有产生检测结果

某个图例模板没有在主图中产生检测，可能有以下原因：

- 图例只是说明性符号，主图中没有实际使用。
- 主图使用了同类设备的另一种画法。
- 主图符号经过了缩放、镜像或非直角旋转。
- 主图中的连接导线改变了模板窗口内的线条分布。
- 匹配分数低于该类型的阈值。
- 检测与其他类型高度重叠，被重叠抑制逻辑删除。

当前测试图中配置的 11 种图例都至少产生过一个候选结果，但这不代表每种图例的全部实例都已找到。

### 依赖图例和固定版式

- 依赖图纸中存在 `LEGEND_SYMBOLS` 支持的中文图例文字。
- 图例模板默认位于图例文字左侧。
- 模板窗口使用当前图纸版式的固定相对偏移：
  `x = label_x - 12 ... label_x - 3`，
  `y = label_y - 0.5 ... label_y + 3`。
- 如果另一张图纸把图例放在文字右侧、上下方或使用不同间距，模板可能截取错误。
- 没有图例的图纸暂时需要外部符号库。

### 不支持完整的几何变换

- 当前只匹配与图例相同的尺寸，`scale` 固定为 `1.0`。
- 不支持缩小或放大的同类符号。
- 只检查 `0°`、`90°`、`180°` 和 `270°`。
- 不支持任意角度旋转。
- 不支持水平镜像或垂直镜像。
- 不支持非均匀缩放和拉伸后的符号。

### 图例模板包含连接线

当前模板窗口可能同时包含元件本体和图例中的输入、输出短线。主图中的导线长度、方向、分支或相邻元件不同，会降低模板相似度并造成漏检。

理想实现应先分离符号核心和外部连接线，再进行匹配。

### 同类元件可能存在多种符号

不同电压等级、厂家、设计院或标准可能对同一种设备使用不同符号。例如 10 kV、35 kV 和 110 kV 断路器不一定与图例中的断路器完全一致。

当前每个内部类型通常只有一个图例模板，因此无法覆盖所有符号变体。

### 支持的几何实体有限

符号栅格化当前处理：

- `LINE`
- `ARC`
- `CIRCLE`
- `ELLIPSE`
- `LWPOLYLINE`
- `SPLINE`

以下内容没有作为符号特征完整参与匹配：

- `HATCH`
- `SOLID`
- 填充颜色
- 线型差异
- 线宽差异
- 文字和属性
- 部分代理对象或自定义 CAD 实体

如果符号主要依赖这些特征，可能出现漏检。

### 阈值存在召回率与误报的取舍

- 提高阈值可以减少把表格线、文字边框或母线识别为元件的情况，但会增加漏检。
- 降低阈值可以找到更多候选，但会增加误报。
- 当前每类阈值是针对 `cad.dxf` 人工观察后设置的，不保证适用于其他图纸。

### 重叠去重可能删除正确结果

当两个检测边界框的重叠比例超过 `0.35` 时，只保留置信度更高的结果。以下情况可能被错误合并：

- 两个元件距离很近。
- 一个复合符号包含另一个符号。
- 不同元件共享相同的局部几何形状。
- 同一位置被两个合理类型同时解释。

### 尚未重建电气拓扑

- 没有完成导线、端子、母线、连接点和网络拓扑重建。
- 无法区分“几何交叉但不连接”和“带连接点的交叉”。
- 无法判断元件的实际上下游关系。
- 无法检查断路器是否真的位于变压器上游。
- 无法检查电压等级传播、保护配合、悬空端子或接地路径。

当前规则只能基于元件数量、检测置信度和设备表字段。

### 尚未建立准确率基线

- 尚未逐个标注图纸中的真实元件位置和类型。
- 尚未计算 Precision、Recall、F1 或边界框 IoU。
- 当前显示的置信度是模板相关分数，不是经过校准的识别概率。
- 在完成人工真值标注前，不能声称已经检测出“所有元件”。

算法和下一阶段设计见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

识别准确率提升的分阶段计划和预算见
[docs/RECOGNITION_IMPROVEMENT_PLAN.md](docs/RECOGNITION_IMPROVEMENT_PLAN.md)。
