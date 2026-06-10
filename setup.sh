#!/usr/bin/env bash
# GB10 Self-Survival Agent — 新机器一键部署脚本
# 用法: bash setup.sh
set -euo pipefail

cd "$(dirname "$0")"

echo "🚀 GB10 Self-Survival Agent — 环境部署"
echo "========================================"

# 1. 检查 Python
if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ 未找到 python3，请先安装 Python 3.10+"
  exit 1
fi
echo "✓ Python: $(python3 --version)"

# 2. 创建虚拟环境
if [ ! -d ".venv" ]; then
  echo "→ 创建虚拟环境 .venv"
  python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

# 3. 安装依赖
echo "→ 安装 Python 依赖"
pip install --upgrade pip >/dev/null
pip install -r requirements.txt

# 4. 安装 Playwright 浏览器
echo "→ 安装 Playwright Chromium"
python -m playwright install chromium || echo "⚠️ Playwright 浏览器安装失败，将回退到 HTTP 模式"

# 5. 准备 .env
if [ ! -f ".env" ]; then
  cp .env.example .env
  echo "→ 已生成 .env，请编辑填入 DEEPSEEK_API_KEY"
fi

echo ""
echo "✅ 部署完成。后续步骤："
echo "   1. 编辑 .env 填入 DEEPSEEK_API_KEY"
echo "   2. source .venv/bin/activate"
echo "   3. python -m agent.main run --cycles 1"
