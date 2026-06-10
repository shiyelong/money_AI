# GB10 Self-Survival Agent

一个自主运行的研究 + 交付物生成 Agent。它在 `discover → evaluate → execute → reflect`
循环中自主上网调研赚钱机会、做防骗评估、用 LLM 生成真实可交付物（代码 / 内容 / 工具），
并把结果与学习经验持久化到本地 SQLite。

> ⚠️ **关于"自动赚钱"的诚实说明**
> 没有任何程序能真正全自动地赚到真钱。本项目能做的是：**自主发现机会 + 自主生成可交付物**。
> 真正的收款需要人工把交付物提交给客户/平台并完成收款，然后用 `confirm-income` 命令把
> 实际到账金额记入账本。账本里的"收入"**只统计你人工确认过的真实到账**，不会自欺欺人。

## 功能

- **自主调研**：浏览器（Playwright）+ 搜索，发现可能的赚钱机会
- **防骗评估**：关键词特征库 + LLM 双层判断（`data/scam_patterns.json`）
- **自主执行**：LLM 驱动的 Think→Act→Observe 循环，产出代码/文件到 `deliverables/`
- **持久记忆**：SQLite 记录机会、交易、账本、骗局特征、学习经验
- **LLM 可切换**：有 `DEEPSEEK_API_KEY` 走云端，否则自动降级本地 Ollama

## 安全设计（重要）

以下高风险动作 **默认关闭**，需在 `.env` 显式开启，避免账号被封或滥用他人：

| 开关 | 默认 | 作用 |
|------|------|------|
| `ALLOW_AUTO_PR` | false | 自动向外部仓库提交 PR（关闭以防垃圾 PR 被封号） |
| `ALLOW_AUTO_REGISTER` | false | 自动注册第三方平台账号（多数平台 ToS 禁止） |
| `ALLOW_SHELL` | false | 允许 Agent 执行任意 shell 命令 |

## 快速开始

```bash
# 1. 一键部署（创建 venv、装依赖、装浏览器、生成 .env）
bash setup.sh

# 2. 填入 API Key
#   编辑 .env，设置 DEEPSEEK_API_KEY=sk-...

# 3. 激活环境并运行一轮
source .venv/bin/activate
python -m agent.main run --cycles 1
```

## 常用命令

```bash
python -m agent.main run --cycles 3        # 跑 3 轮自主循环
python -m agent.main run --headed          # 显示浏览器窗口（调试）
python -m agent.main run --reset-db        # 清空数据库重新开始
python -m agent.main status                # 查看账本与统计
python -m agent.main confirm-income --amount 200 --note "掘金文章稿费"   # 人工入账
```

## 部署到新机器

```bash
git clone <你的仓库地址> gb10-self-survival
cd gb10-self-survival
bash setup.sh
# 编辑 .env 填入 DEEPSEEK_API_KEY
source .venv/bin/activate
python -m agent.main run --cycles 1
```

> 新机器上 **不会** 带着旧的 `.env`、数据库和 `deliverables/`（都已被 `.gitignore` 忽略），
> 需要重新配置 `.env`。这是有意为之，避免密钥泄露。

## 目录结构

```
agent/      Agent 主体：循环编排 / 节点 / 执行引擎 / 浏览器
core/       基础设施：LLM 接口 / 配置 / SQLite 记忆
data/       骗局特征库、平台清单、SQLite 数据库(本地生成)
deliverables/  Agent 产出的可交付物(本地生成)
workspace/  克隆的仓库等临时工作区(本地生成)
```

## 安全 / 隐私须知

- `.env`、`*.db`、`deliverables/`、`workspace/`、`.venv/` 都已在 `.gitignore` 中，不会上传。
- **不要**把任何真实 API token 写进代码或提交到仓库。
- 若曾经把 token 写进过文件，请到对应平台**吊销并重新生成**。
