# <img src="client/codemate_client/codemate.svg" width="40" height="40" align="absmiddle" alt=""> CodeMate

CodeMate 是一款 **Windows 和 macOS 编程练习助手**，支持本机 Codex、官方 API 和第三方 LLM 服务。截下题干和样例，在悬浮窗里看解题思路和带行号的代码。遇到没通过的用例，可以补上自己的代码截图，接着排查错误。

**[下载 Windows 安装版](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest/download/CodeMate-Setup-x64.exe)**　·　[下载 Windows 便携版](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest/download/CodeMate-Windows-x64.zip)　·　[macOS 本地版](client/README.md#macos-本地版)　·　[快速上手](#快速上手)　·　[客户端说明](client/README.md)

## 使用演示

这段录屏用两张截图演示了如何解答牛客 [HJ113《变化的数组》](https://www.nowcoder.com/practice/bfb7f9b9f6704892b4b1792edb13a9f0)。前半段展示题面，**00:56** 起展示 CodeMate 如何解题。

https://github.com/user-attachments/assets/f3cb74ea-3ead-4c26-b92b-185ec8cf51a2

`00:56` 查看两张题图　·　`01:01` 分析解题思路　·　`01:17` 查看 C++ 代码　·　`01:45` 评测通过

[下载完整演示（MP4，1 分 47 秒）](https://github.com/zhaoyubobobo1988/CodeMate/releases/download/v0.1.2/mycodemate.mp4) · 录制使用开发版，界面与试用版略有不同。

## 快速上手

### 1. 安装与启动

**macOS**　在 Finder 中双击本地构建的 `dist/CodeMate.app`。如果只有源码，按[下方说明](#从源码启动)运行。首次截图时，按提示授权屏幕录制。也可以按 `Control+Shift+Command+4` 框选题图，再回到悬浮窗按 `Command+V` 粘贴。

[Windows x64 最新版](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest) 自带运行环境。安装版双击安装后从开始菜单打开，便携版完整解压后运行 `CodeMate.exe`。安装程序尚未签名，可用 [SHA256SUMS.txt](https://github.com/zhaoyubobobo1988/CodeMate/releases/latest/download/SHA256SUMS.txt) 校验下载文件。

### 2. 选择解题模型

打开悬浮条的 **… → 模型与快捷键设置 → 解题模型**，任选一种方式，确认后保存。

- **本机 Codex**　用自己的 ChatGPT 账号登录本机 Codex，再点「自动配置本机 Codex」，确认匹配的看图模型。
- **官方 API**　点「添加官方 API」，选择 DeepSeek 官方或通义千问等厂商，填写自己的密钥并确认模型 ID。
- **第三方 LLM 服务**　点「添加第三方服务」，填写平台的 OpenAI 兼容地址、密钥和模型 ID。通过阿里云百炼调用 DeepSeek 时选这一项。

优先选能直接看图的模型。使用纯文字模型时，选「先提取题干，再发文字」，另外指定一个能看图的提取模型。详见[配置截图解题](client/README.md#配置截图解题)。

题图和追问会按配置发送给所选模型服务，使用你自己的账号额度。本地会保留题图和解答，截图前请避开个人信息和密钥。

### 3. 截题、读代码、追问

点悬浮条上的滑杆图标，选好编程语言和截图模式，再按下方快捷键操作。

Mac 上的 `Ctrl` 对应 Control（⌃），`Enter` 可用 Return（↩）。默认快捷键只在窗口内生效，跨应用使用时请在设置中开启对应的全局快捷键。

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

在 macOS 14.4 或更新版本上安装 uv，在项目根目录运行以下命令。也可以双击 `client/Start-CodeMate.command`。

```sh
./client/Start-CodeMate.command
```

需要自带运行环境的 Mac 应用时，在项目根目录运行 `python3 tools/build_macos.py`。详见 [Mac 构建和使用说明](client/README.md#macos-本地版)。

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

- [客户端说明](client/README.md)涵盖界面、快捷键、本机 Codex、Windows 和 macOS 打包。
- [服务端说明](server/README.md)涵盖模型配置、图片输入、题干提取和流式接口。
- [服务端环境变量示例](server/.env.example)可以复制为本机的 `server/.env`。请勿提交密钥、题图和个人答题记录。
