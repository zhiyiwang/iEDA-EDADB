# Ubuntu / VS Code：Codex、GPT-6.3 Astra 与可选的 Understand-Anything

已有 Codex 的用户只需核对下面的模型与指令来源。第 1–3 节介绍新环境安装，第 4–9 节是可选插件，不是使用 Astra 或开发 EDADB 的前置条件。

## GPT-6.3 Astra：切换与验证

1. **核对当前会话。** 在客户端模型选择器或交互式 CLI 的 `/model` 中确认 GPT-6.3 Astra。远程终端和桌面会话可能使用不同的客户端或默认值。用 ChatGPT 登录 CLI 时，[官方要求](https://help.openai.com/en/articles/20001354-choosing-a-model-in-chatgpt)版本不低于 `0.177.1`。先运行 `codex --version`，确认模型可选后再运行下面的例子。
2. **按作用域配置。** 单次使用 `codex -m gpt-6.3-astra`；只有想改变之后的全局默认值时，才在用户的 `~/.codex/config.toml` 顶层设置 `model = "gpt-6.3-astra"`。先沿用已有的受支持推理档位，不因模型升级改动沙箱、审批或技能权限。Markdown 不决定实际运行模型。
3. **检查项目指令。** 在目标仓库开新会话。Codex 启动时先读取全局规则，再从项目根到启动目录逐层读取；同层优先 `AGENTS.override.md`，其次 `AGENTS.md`，再检查显式配置的备用名。项目指令默认合计上限 32 KiB。[根规则](../AGENTS.md)是本项目入口，[小写文件](../agent.md)仅按需参考。独立进入 core 时以其自己的 Git 根和 [core 规则](../src/database/edadb/core/AGENTS.md)为准。

从 iEDA 仓库根目录验证，不需要构建或重跑实验：

```bash
codex -m gpt-6.3-astra "只读：列出本次启动加载的项目指令来源，区分自动加载和按需参考。"
```

维护规则时以相同输入、相同推理档位复核代表任务，不用一次成功推断模型性能。适合本仓库的检查：

| 只读任务 | 可核验的结果 |
|---|---|
| 解释当前 iEDA 使用哪个 core | 分别核对父仓库 gitlink 和子模块 HEAD，不拿独立克隆代替 |
| 从 Superblue12 样本复算耗时比 | 找到报告对应批次，用同轮原生 DEF 做分母，不混入带探针专项 |
| 只讨论提高 Appender 阈值 | 区分 Flush 和事务提交，说明怎么验证，不修改代码或启动跑分 |

## 1. 推荐部署方式

如果服务器是纯 Ubuntu/headless：

1. 在服务器上安装 Codex CLI 和 plugin 运行依赖。
2. 在本地 Windows / macOS / Linux 的 VS Code 中安装 Codex IDE extension。
3. 使用 Remote SSH 或 WSL 打开远端工程。
4. 在 Codex 里让 agent 使用远端 workspace。

如果是在 Windows + WSL2 上开发：

1. 代码放在 WSL 的 `/home/<user>/...` 下，不建议放在 `/mnt/c/...`。
2. 从 WSL shell 进入工程目录后执行 `code .`。
3. 在 VS Code 设置中开启 Codex 使用 WSL。

## 2. 安装 Codex CLI

在 Ubuntu/WSL shell 中执行：

```bash
curl -fsSL https://chatgpt.com/codex/install.sh | sh
```

然后启动：

```bash
codex
```

首次启动会要求登录 ChatGPT 账号或配置认证。Codex IDE extension 与 CLI 共享
`~/.codex/config.toml` 等配置。

验证：

```bash
which codex
codex --version
```

## 3. VS Code 中安装 Codex

在 VS Code 中：

1. 打开 Extensions。
2. 搜索 `Codex` / `OpenAI Codex`。
3. 安装 OpenAI 发布的 Codex extension。
4. 登录 ChatGPT 账号或按提示配置 API key。

常用命令：

- `Ctrl+Shift+P` 打开 Command Palette。
- 搜索 `Codex`。
- 常用入口包括：
  - `Codex: Open Sidebar`
  - `Codex: New Chat`
  - `Codex: Add File to Thread`

如果在 Windows 上用 WSL 工程，打开 VS Code settings，搜索：

```text
chatgpt.runCodexInWindowsSubsystemForLinux
```

将其设为 `true`，让 Codex 在 WSL 中运行命令和访问 Linux 路径。

## 4. 安装 Node.js 22 与 pnpm

Understand-Anything 需要 Node.js >= 22 和 pnpm。为了避免修改系统自带
`/usr/bin/node`，推荐安装到用户目录：

```bash
set -euo pipefail

INSTALL_DIR="$HOME/.local/node-v22"
TMP_DIR="$(mktemp -d)"
cd "$TMP_DIR"

TARBALL="$(curl -fsSL https://nodejs.org/dist/latest-v22.x/ \
  | grep -o 'node-v22[^"]*linux-x64.tar.xz' \
  | head -n 1)"

curl -fsSLO "https://nodejs.org/dist/latest-v22.x/${TARBALL}"
mkdir -p "$HOME/.local"
rm -rf "$INSTALL_DIR"
tar -xJf "$TARBALL"
mv "${TARBALL%.tar.xz}" "$INSTALL_DIR"

if ! grep -q 'node-v22/bin' "$HOME/.bashrc" 2>/dev/null; then
  printf '\n# Node.js 22 for local development\nexport PATH="$HOME/.local/node-v22/bin:$PATH"\n' >> "$HOME/.bashrc"
fi

if ! grep -q 'node-v22/bin' "$HOME/.profile" 2>/dev/null; then
  printf '\n# Node.js 22 for local development\nexport PATH="$HOME/.local/node-v22/bin:$PATH"\n' >> "$HOME/.profile"
fi

export PATH="$HOME/.local/node-v22/bin:$PATH"
corepack enable
corepack prepare pnpm@10 --activate

node --version
pnpm --version
```

期望：

```text
node v22.x
pnpm 10.x
```

如果新终端里仍然看到旧 Node：

```bash
source ~/.bashrc
export PATH="$HOME/.local/node-v22/bin:$PATH"
```

## 5. 准备 Understand-Anything 源码

如果服务器可以联网，可以 clone：

```bash
mkdir -p ~/proj/agent/plugins
cd ~/proj/agent/plugins
git clone https://github.com/Egonex-AI/Understand-Anything.git
```

如果服务器不能联网，从已有机器复制整个目录：

```bash
scp -r /home/zhiyiwang/proj/agent/plugins/Understand-Anything \
  <user>@<server>:/home/<user>/proj/agent/plugins/
```

本文后续假设路径为：

```bash
UA_REPO="$HOME/proj/agent/plugins/Understand-Anything"
UA_PLUGIN="$UA_REPO/understand-anything-plugin"
```

如果你使用其他路径，替换这两个变量即可。

## 6. 构建 Understand-Anything

```bash
set -euo pipefail

export PATH="$HOME/.local/node-v22/bin:$PATH"
UA_REPO="$HOME/proj/agent/plugins/Understand-Anything"
UA_PLUGIN="$UA_REPO/understand-anything-plugin"

cd "$UA_PLUGIN"
pnpm install --frozen-lockfile
pnpm --filter @understand-anything/core build
pnpm --filter @understand-anything/dashboard build
```

验证：

```bash
test -f "$UA_PLUGIN/packages/core/dist/index.js"
test -f "$UA_PLUGIN/packages/dashboard/dist/index.html"

node -e "import('@understand-anything/core').then(() => console.log('core import ok'))"
```

如果 pnpm 提示 build scripts 被忽略，可以执行：

```bash
pnpm rebuild --pending
pnpm ignored-builds
```

`pnpm ignored-builds` 期望输出没有剩余 ignored builds。

## 7. 将可选技能挂载给 Codex

**受管环境不要重复挂载。** 以管理仓库的 `config/skill-policy.json` 为准。Understand-Anything 系列为手动调用；模型切换、技能可见、文档示例都不是调用授权。不要用上游技能覆盖受管版本。

以下仅用于未受管且已决定安装插件的用户。只挂载需要的技能，不覆盖现有目录或链接。例如：

```bash
set -euo pipefail

UA_PLUGIN="$HOME/proj/agent/plugins/Understand-Anything/understand-anything-plugin"

test -f "$UA_PLUGIN/skills/understand/SKILL.md"
mkdir -p "$HOME/.agents/skills"
ln -sT "$UA_PLUGIN/skills/understand" "$HOME/.agents/skills/understand"
ln -sT "$UA_PLUGIN" "$HOME/.understand-anything-plugin"
```

验证：

```bash
ls -ld ~/.agents/skills/understand
ls -ld ~/.understand-anything-plugin
```

如果 Codex 已经打开，建议重启 VS Code/Codex 会话，让新 skills 被重新扫描。

## 8. 使用 Understand-Anything

在 Codex 中按当前已安装的名称显式调用，例如：

```text
使用 $understand 分析 /path/to/project，输出语言为中文。
```

如果 slash command 已被识别，也可以直接：

```text
/understand /path/to/project --language zh
```

第一次运行会生成：

```text
<project>/.understand-anything/.understandignore
```

如果你希望测试代码也进入知识图谱，不要在 `.understandignore` 中启用：

```text
test/
**/*Test*
```

生成结果：

```text
<project>/.understand-anything/knowledge-graph.json
<project>/.understand-anything/meta.json
<project>/.understand-anything/fingerprints.json
```

后续常用命令：

```text
/understand-dashboard
/understand-chat 这个项目的核心架构是什么？
/understand-explain include/edadb/DbObjectTraverser.h
/understand-diff
```

## 9. EDADB 历史插件示例（不代表 GPT-6.3 验收）

本机已成功分析：

```text
/home/zhiyiwang/cs/arch/eda/edadb/edadb
```

输出：

```text
/home/zhiyiwang/cs/arch/eda/edadb/edadb/.understand-anything/knowledge-graph.json
```

验证结果：

```text
files analyzed: 81
test files: 18
nodes: 350
edges: 806
review issues: 0
```

注意：该项目的测试文件命名是 `DbTableOpSelect.cpp` 这类 CTest target 风格，
不是 `*_test.cpp`。Understand-Anything 自带的 `tested_by` linker 对 C/C++
测试文件名比较保守，因此可用 `validates` 边表达 `test -> implementation`
的覆盖关系。

## 10. Windows 记录

### 10.1 安装 WSL

以管理员身份打开 PowerShell：

```powershell
wsl --install
```

安装完成后重启，再进入 Ubuntu：

```powershell
wsl
```

建议把代码放在 WSL home 下：

```bash
mkdir -p ~/cs/arch/eda
cd ~/cs/arch/eda
git clone <repo-url>
```

不要长期在 `/mnt/c/...` 下编译大型 C++ 项目，I/O 和符号链接行为都更容易出问题。

### 10.2 安装 VS Code 与 WSL extension

Windows 上安装：

- Visual Studio Code
- VS Code WSL extension
- Codex IDE extension

从 WSL shell 打开工程：

```bash
cd ~/cs/arch/eda/edadb/edadb
code .
```

确认 VS Code 左下角显示：

```text
WSL: Ubuntu
```

如果没有，使用 Command Palette：

```text
WSL: Reopen Folder in WSL
```

### 10.3 Windows 下记录文档

你可以把本文同步到 Windows 知识库，例如：

```text
C:\Users\zhiyi\KnowVault\Supernova\40_Knowledge\10_CS\41_iEDA\
```

WSL 中访问该目录：

```bash
cd /mnt/c/Users/zhiyi/KnowVault/Supernova/40_Knowledge/10_CS/41_iEDA
```

Windows Explorer 访问 WSL 文件：

```text
\\wsl$\Ubuntu\home\<user>\
```

## 11. 常见问题

### `corepack: command not found`

通常说明当前 shell 仍然使用系统旧 Node。

```bash
export PATH="$HOME/.local/node-v22/bin:$PATH"
which node
node --version
which corepack
```

### `pnpm: command not found`

```bash
export PATH="$HOME/.local/node-v22/bin:$PATH"
corepack enable
corepack prepare pnpm@10 --activate
pnpm --version
```

### Codex 看不到 `/understand`

检查 symlink：

```bash
ls -ld ~/.agents/skills/understand
ls -ld ~/.codex/skills/understand
```

两个目录是可能的来源，不要求同时存在。核对已安装的名称和调用权限后，新开 Codex 会话；受管环境缺失时检查同步策略。

### dashboard 无法启动

先确认前端已经构建：

```bash
UA_PLUGIN="$HOME/proj/agent/plugins/Understand-Anything/understand-anything-plugin"
test -f "$UA_PLUGIN/packages/dashboard/dist/index.html"
```

必要时重新构建：

```bash
cd "$UA_PLUGIN"
export PATH="$HOME/.local/node-v22/bin:$PATH"
pnpm --filter @understand-anything/dashboard build
```

## 12. 官方依据

- [GPT-6.3 Astra 指南](https://developers.openai.com/api/docs/guides/latest-model?model=gpt-6.3-astra)：保留实际依赖的约定，明确验收方法和自主决策范围；受阻时尝试等价方案。
- [Codex 模型选择](https://learn.chatgpt.com/docs/models) · [AGENTS.md 发现规则](https://learn.chatgpt.com/docs/agent-configuration/agents-md)：会话模型、配置与项目指令是不同层次。
- [Codex 最佳实践](https://learn.chatgpt.com/guides/best-practices) · [Astra 的指令和技能维护建议](https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra)：常驻规则保持简短，任务细节按需读取。
- [技能机制](https://learn.chatgpt.com/docs/build-skills)：可发现性不等于本机允许自动调用。
