# CodeMate

CodeMate 是一款 Windows 编程练习助手。用悬浮工具栏截取题目，选择编程语言，再用本机 Codex 或自定义的 OpenAI 兼容接口获取流式解答。每次可提交最多 9 张图片。

## 从源码启动

在 Windows x64 上安装 Git 和 uv，在项目根目录运行以下命令。

```powershell
.\client\Start-CodeMate.cmd
```

启动器会准备 Python 环境并启动本地服务。打开悬浮条的「… → 模型与快捷键设置 → 解题模型」，点「使用本机 Codex」匹配本机已登录账号的看图模型，也可以添加自定义 API。确认模型后保存设置。

| 默认快捷键 | 操作 |
| --- | --- |
| Ctrl+H | 按所选模式截取全屏或局部区域 |
| Ctrl+Enter | 独立解题，开始新会话 |
| Ctrl+D | 继续本题，可以补图或追问 |
| Ctrl+R | 重置当前会话 |

## 开发与测试

```powershell
uv run --project client --locked python -m pytest client/tests -q
uv run --project server --locked python -m pytest server/tests -q
```

- [客户端说明](client/README.md)涵盖界面、快捷键、本机 Codex 和 Windows 打包。
- [服务端说明](server/README.md)涵盖模型配置、图片输入、题干提取和流式接口。
- [服务端环境变量示例](server/.env.example)可以复制为本机的 `server/.env`。请勿提交密钥、题图和个人答题记录。
