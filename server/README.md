# CodeMate 笔试截图解题服务

服务接收截图，调用配置中的 OpenAI 兼容 Chat Completions 接口，并通过 SSE 返回结果。图片模式将截图直接交给解题模型。文本模式先用视觉模型提取题干，再把题干交给解题模型。 [Chat Completions 接口参考](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

## 笔试练习提示词

[提示词原文](codemate/prompts.py)集中管理题干提取、解题、补图和复核。图片直答与文字解题共用作答规则，模型在回答时判断题型，无需另发一次分类请求。

- 按设问选择答案格式。带选项的代码题先给选项和理由，读程序题给输出，编程实现题区分完整输入输出程序和平台提供函数签名的核心代码，SQL 题遵循题面方言。
- 同题跨图合并，独立题按原题号分别回答。关键材料缺失时指出应补拍的具体部分。客户端的编程语言只用于未限定语言的实现题。
- 空白追问会要求模型复核原答案。带补图时优先处理新增条件和失败用例，填写具体追问时使用用户的问题。模型自行检查不等于实际运行，服务不会执行生成的代码。

## 本地运行

Python 3.11 或更高版本。依赖通过 uv 安装到项目虚拟环境。

~~~powershell
Set-Location .\server
uv sync --locked
uv run --locked python -m uvicorn codemate.app:app --host 127.0.0.1 --port 8765
~~~

接口文档在 [本机 Swagger 页面](http://127.0.0.1:8765/docs)。[健康检查](http://127.0.0.1:8765/health) 显示本地进程与模型配置状态。模型配置写在 `.env`，格式见 `.env.example`，修改后重启服务。

| 配置前缀 | 用途 |
| --- | --- |
| `CODEMATE_SOLVER__` | 图片解题模型，也可用于文本解题。图片解题要求模型支持图片输入。 |
| `CODEMATE_TEXT_SOLVER__` | 可选的独立文本解题模型。留空时沿用 `SOLVER`。 |
| `CODEMATE_EXTRACTOR__` | 文本模式所用的题干提取模型，要求支持图片输入。 |

每组设置 `BASE_URL`、`MODEL` 和 `API_KEY`。`BASE_URL` 是包含版本路径的模型服务根地址，例如 `https://provider.example/v1`。允许无需密钥的本地兼容服务使用空 `API_KEY`。

## 提交解题

`POST /api/solutions` 接收 `multipart/form-data`。`screenshots` 可以重复提交，顺序就是模型看到的图片顺序。新题上传 1 至 9 张，追问可新增 0 至 9 张，支持 PNG、JPEG 和 WebP，每张最多 10 MiB，每次上传总计最多 30 MiB。

| 表单字段 | 用途 |
| --- | --- |
| `screenshots` | 截图文件 |
| `input_mode` | `image` 直接看图，`text` 先提取题干。默认为 `image`。 |
| `previous_id` | 接着哪次成功解答追问，填该记录的 ID。省略时独立解题。 |
| `compact` | 默认关闭。模型报告上下文超限时，可显式传 `true` 精简较早的回答，保留历史输入、最近代码和最后回答。 |
| `followup` | 可选追问内容，最多 2000 字，需要 `previous_id`。留空时默认复核上次解答，有补图时结合补图完善答案。 |
| `answer_language` | 回答语言。默认为简体中文。 |
| `instructions` | 可选的解题要求，例如编程语言或输出格式。 |
| `solver_id` | 可选的本机解题模型配置 UUID。未指定时沿用当前输入模式的服务端配置。 |
| `extractor_id` | 文本模式下可选的本机题干提取模型配置 UUID。未指定时沿用 `CODEMATE_EXTRACTOR`。 |

桌面端和服务端应在同一用户下运行。服务端按 UUID 读取当前用户保存的模型配置。

- Windows 读取 `%LOCALAPPDATA%\CodeMate\settings.json` 的 `models_dpapi`，使用 Windows DPAPI 解密。
- macOS 读取 `~/Library/Application Support/CodeMate/settings.json` 的 `models_keychain`，使用登录钥匙串中 CodeMate 的密钥解密。Mac 独立应用从该目录读取可选的 `.env`，源码版仍读取 `server/.env`。

模型地址、密钥、附加请求头和请求体由该本机配置提供。截图表单只传模型 ID。若指定的配置不可用，服务返回 422。`/health` 响应头 `X-CodeMate-Profiles: 1` 表示服务已支持此协议，响应体中的模型标志仅描述服务端默认配置。

~~~powershell
curl.exe -N http://127.0.0.1:8765/api/solutions -F "screenshots=@D:\path\to\question.png" -F "input_mode=image" -F "instructions=使用 Python"
~~~

追问时只上传新增截图，服务端从 `previous_id` 沿父记录回溯到原题，按顺序向模型提供题目、各轮追问和回答。图片模式会再次将此前的题图发给模型，文本模式复用已提取的题干。每次成功追问都沿用本题的 `context_id`，获得独立的记录 ID。下一轮使用最新成功记录的 ID。

`turn_inputs` 在同一事务内归档每轮用户原文、来源标识和题图数。历史链缺失、来源不一致或记录来自缺少完整输入的旧版时，中止追问。成功事件包含 `rounds`、累计 `images` 和 `compacted`。健康检查响应头 `X-CodeMate-Context: 1` 标识支持完整回放的服务。

## 返回与归档

| SSE 事件 | 内容 |
| --- | --- |
| `started` | `id`、`context_id`、`input_mode` |
| `question` | 文本模式提取出的 `problem_statement`。图片模式在解答 Markdown 内整理题意。 |
| `delta` | 追加的解答文本 `text` |
| `done` | `id` 和 `context_id`，表示答案及截图已在同一事务提交到 SQLite。 |
| `error` | `id`、阶段 `stage` 和错误 `message` |

请求校验或配置错误在流开始前返回 HTTP 错误。模型或归档阶段失败时，流以 `error` 结束。

源码版默认归档位于 `data/codemate.sqlite3`。在 macOS 上，源码版和独立应用统一使用 `~/Library/Application Support/CodeMate/data/codemate.sqlite3`。可设置 `CODEMATE_DATA_DIR` 更改目录。归档包含未加密的原图和问答。`GET /api/solutions` 列出记录，`GET /api/solutions/{id}` 获取完整解答，`GET /api/solutions/{id}/screenshots/{position}` 读取对应截图。截图序号从 1 开始。

~~~powershell
uv run --locked pytest
~~~
