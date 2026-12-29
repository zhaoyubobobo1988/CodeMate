# <img src="client/codemate_client/codemate.svg" width="40" height="40" align="absmiddle" alt=""> CodeMate

CodeMate 是一款 **Windows 编程练习助手**，支持本机 Codex 和自定义 API。截下题干和样例，在悬浮窗里看解题思路和带行号的代码。遇到没通过的用例，补一张截图就能接着问。

**[下载 Windows 安装版](https://github.com/zhaoyubobobo1988/CodeMate/releases/download/v0.1.2/CodeMate-Setup-x64.exe)**　·　[下载便携版 ZIP](https://github.com/zhaoyubobobo1988/CodeMate/releases/download/v0.1.2/CodeMate-Windows-x64.zip)　·　[快速上手](#快速上手)　·　[客户端说明](client/README.md)

## 使用演示

这段录屏用两张截图演示了如何解答牛客 [HJ113《变化的数组》](https://www.nowcoder.com/practice/bfb7f9b9f6704892b4b1792edb13a9f0)。前半段展示题面，**00:56** 起展示 CodeMate 如何解题。

https://github.com/user-attachments/assets/f3cb74ea-3ead-4c26-b92b-185ec8cf51a2

`00:56` 查看两张题图　·　`01:01` 分析解题思路　·　`01:17` 查看 C++ 代码　·　`01:45` 评测通过

[下载完整演示（MP4，1 分 47 秒）](https://github.com/zhaoyubobobo1988/CodeMate/releases/download/v0.1.2/mycodemate.mp4) · 录制使用开发版，界面与试用版略有不同。

## 快速上手

### 1. 安装与启动

[Windows x64 试用版 v0.1.2](https://github.com/zhaoyubobobo1988/CodeMate/releases/tag/v0.1.2) 自带运行环境。安装版双击安装后从开始菜单打开，便携版完整解压后运行 `CodeMate.exe`。安装程序尚未签名，可用 [SHA256SUMS.txt](https://github.com/zhaoyubobobo1988/CodeMate/releases/download/v0.1.2/SHA256SUMS.txt) 校验下载文件。

### 2. 选择解题模型

打开悬浮条的 **… → 模型与快捷键设置 → 解题模型**，任选一种方式，确认后保存。

- **本机 Codex**　先在电脑上用自己的 ChatGPT 账号登录 Codex，再点「使用本机 Codex」。CodeMate 会匹配账号可用的看图模型。
- **自定义 API**　填写 OpenAI 兼容服务的基础 URL（含版本路径，如 `/v1`）、模型名称和 API 密钥。模型能看图时选「直接看图」。如果它只能读文字，选「先提取题干，再发文字」，另外指定一个能看图的提取模型。

题图和追问会按配置发送给所选模型服务，使用你自己的账号额度。本地会保留题图和解答，截图前请避开个人信息和密钥。

### 3. 截题、读代码、追问

点悬浮条上的滑杆图标，选好编程语言和截图模式，再按下方快捷键操作。

| 想做什么 | 默认快捷键 | 操作 |
| --- | --- | --- |
| 截下题目 | `Ctrl+H` | 全屏或局部截图，题干和样例可以分开截，每次最多提交 9 张。 |
| 开始新题 | `Ctrl+Enter` | 只提交当前这批题图，上一题的对话不会带入。 |
| 继续本题 | `Ctrl+D` | 把新增截图补到上一题。没有补图时可以直接复核上次解答。 |
| 重新开始 | `Ctrl+R` | 清空窗口里的题图和问答，保留本地归档。 |

阅读代码时，点击一行即可高亮，再点一次取消。「复制代码」会保留缩进并去掉行号。

想问得更具体，可以在答案下方输入问题，按回车发送。重启后也能[接着上次的题目追问](client/README.md#重启后继续解题)。下面是针对 HJ113 的一个追问。

> 为什么每个元素最多只会变化 30 次？能用二进制举个例子吗？

## 从源码启动

在 Windows x64 上安装 Git 和 uv，在项目根目录运行以下命令。

```powershell
.\client\Start-CodeMate.cmd
```

启动器会准备 Python 环境并启动本地服务。模型配置见[解题来源](client/README.md#解题来源)。

## 开发与测试

```powershell
uv run --project client --locked python -m pytest client/tests -q
uv run --project server --locked python -m pytest server/tests -q
```

- [客户端说明](client/README.md)涵盖界面、快捷键、本机 Codex 和 Windows 打包。
- [服务端说明](server/README.md)涵盖模型配置、图片输入、题干提取和流式接口。
- [服务端环境变量示例](server/.env.example)可以复制为本机的 `server/.env`。请勿提交密钥、题图和个人答题记录。
