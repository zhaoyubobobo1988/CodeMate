# <img src="client/codemate_client/codemate.svg" width="40" height="40" align="absmiddle" alt=""> CodeMate

CodeMate 是一款 **Windows 截图解题助手**，适合编程练习和模拟测评。截下题目，在悬浮窗里看选项解析、计算过程或带行号的代码。遇到没通过的用例，可以补上自己的代码截图，接着排查错误。

**[一键接入本机 Codex](#一键接入本机-codex)**　沿用本机 Codex 的 ChatGPT 登录状态，无需填写 API Key。也支持官方 API 和第三方 LLM 服务。

**[下载 Windows 安装版](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest/download/CodeMate-Setup-x64.exe)**　·　[下载便携版 ZIP](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest/download/CodeMate-Windows-x64.zip)　·　[支持的题型](#支持的题型)　·　[快速上手](#快速上手)　·　[客户端说明](client/README.md)

## 使用演示

这段录屏用两张截图演示了如何解答牛客 [HJ113《变化的数组》](https://www.nowcoder.com/practice/bfb7f9b9f6704892b4b1792edb13a9f0)。前半段展示题面，**00:56** 起展示 CodeMate 如何解题。

https://github.com/user-attachments/assets/f3cb74ea-3ead-4c26-b92b-185ec8cf51a2

`00:56` 查看两张题图　·　`01:01` 分析解题思路　·　`01:17` 查看 C++ 代码　·　`01:45` 评测通过

[下载完整演示（MP4，1 分 47 秒）](https://github.com/zhaoyubobobo1988/CodeMate/releases/download/v0.1.2/mycodemate.mp4) · 录制使用开发版，界面与试用版略有不同。

## 支持的题型

直接截图即可，模型会按题型组织回答。一张图里有多道题时，尽量保留题号、完整题干和所有选项，方便逐题对照。

| 题型 | 默认回答方式 |
| --- | --- |
| 单选、多选、不定项选择 | 先列题号和选项，再简述依据。多选题逐项核对，注意「不正确」「至少」等限定词。 |
| 判断、填空、简答 | 先给结论，多处填空按顺序作答。 |
| 算术与应用题 | 说明关键步骤，列出公式、计算结果和单位。 |
| 程序阅读、代码填空 | 给出程序输出、指出编译问题，或补全指定位置。 |
| SQL 编写 | 说明筛选、关联和汇总思路，按题目要求的数据库方言写出查询。 |
| 编程实现 | 先讲思路，再给出完整程序或平台要求的类与函数，说明时间和空间复杂度。 |

数字推理、逻辑判断或图表资料分析也可以截图练习。涉及图表时，请截全表头、坐标轴和单位，核对模型读出的数字。按 `Ctrl+D` 可补图或复核上次答案。

## 快速上手

### 1. 安装与启动

[Windows x64 最新版](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest) 自带运行环境。安装版双击安装后从开始菜单打开，便携版完整解压后运行 `CodeMate.exe`。安装程序尚未签名，可用 [SHA256SUMS.txt](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest/download/SHA256SUMS.txt) 校验下载文件。

### 2. 选择解题模型

打开悬浮条的 **… → 模型与快捷键设置 → 解题模型**，任选一种来源。

#### 一键接入本机 Codex

1. 在电脑上安装 Codex，并用自己的 ChatGPT 账号登录。已经登录可跳过这一步。
2. 在 CodeMate 里选择「本机 Codex」，点 **「自动配置本机 Codex」**。CodeMate 会检查登录状态，优先匹配本机首选的看图模型。如果没有匹配项，会推荐当前账号可用的看图模型。
3. 确认模型或手动改选，然后点「保存设置」。如果页面提示未登录，在 Codex 中完成登录后点「重新检测」。

登录认证由 Codex 管理。题图和追问会发送给 OpenAI，使用当前账号的 Codex 额度。

#### 使用官方 API 或第三方 LLM 服务

- **官方 API**　点「添加官方 API」，选择 DeepSeek 官方或通义千问等厂商，填写自己的密钥并确认模型 ID。
- **第三方 LLM 服务**　点「添加第三方服务」，填写平台的 OpenAI 兼容地址、密钥和模型 ID。通过阿里云百炼调用 DeepSeek 时选这一项。

优先选能直接看图的模型。使用纯文字模型时，选「先提取题干，再发文字」，另外指定一个能看图的提取模型。详见[配置截图解题](client/README.md#配置截图解题)。

配置完成后点「保存设置」。题图和追问会按配置发送给所选模型服务，使用你自己的账号额度。

### 3. 截题、查看答案、追问

点悬浮条上的滑杆图标，选择截图模式。做编程题时还可以指定编程语言。本地会保留题图和解答，截图前请避开个人信息和密钥。

| 想做什么 | 默认快捷键 | 操作 |
| --- | --- | --- |
| 截下题目 | `Ctrl+H` | 全屏或局部截图，题干和样例可以分开截，每次最多提交 9 张。 |
| 开始新题 | `Ctrl+Enter` | 只提交当前这批题图，上一题的对话不会带入。 |
| 继续本题 | `Ctrl+D` | 把新增截图补到上一题。没有补图时可以直接复核上次解答。 |
| 重新开始 | `Ctrl+R` | 清空窗口里的题图和问答，保留本地归档。 |

阅读代码时，点击一行即可高亮，再点一次取消。「复制代码」会保留缩进并去掉行号。

**排查没通过的用例**　把自己的代码和失败用例截下来，按 `Ctrl+D`。尽量截到编辑器左侧的行号。模型确认错误且题意明确时，会先指出原句、原因和改法，再给出完整修正版。行号不可见时会用函数名和原语句定位。只补题面或空模板时，继续按题意解答。

想问得更具体，可以在答案下方输入问题，按回车发送。重启后也能[接着上次的题目追问](client/README.md#重启后继续解题)。下面是针对 HJ113 的一个追问。

> 为什么每个元素最多只会变化 30 次？能用二进制举个例子吗？

## 从源码启动

在 Windows x64 上安装 Git 和 uv，在项目根目录运行以下命令。

```powershell
.\client\Start-CodeMate.cmd
```

启动器会准备 Python 环境并启动本地服务。打开悬浮条的「… → 模型与快捷键设置 → 解题模型」，选择「本机 Codex」「官方 API」或「第三方 LLM 服务」。确认看图模型后点「保存设置」。详见[解题来源和模型配置](client/README.md#解题来源)。

## 开发与测试

```powershell
uv run --project client --locked python -m pytest client/tests -q
uv run --project server --locked python -m pytest server/tests -q
```

- [客户端说明](client/README.md)涵盖界面、快捷键、本机 Codex 和 Windows 打包。
- [服务端说明](server/README.md)涵盖模型配置、图片输入、题干提取和流式接口。
- [服务端环境变量示例](server/.env.example)可以复制为本机的 `server/.env`。请勿提交密钥、题图和个人答题记录。
