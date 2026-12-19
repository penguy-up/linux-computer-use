# 贡献与发布规范

本文档定义开发环境、仓库布局、测试要求、分支/提交与发版流程。单一真源关联：[项目宪章](docs/PROJECT_CHARTER.md) · [架构总览](docs/ARCHITECTURE.md) · [安全策略](docs/SECURITY.md) · [演进路线图](docs/EVOLUTION_ROADMAP.md)。

## 1. 开发环境

- OS：Deepin 25 / 27（Treeland）；Python ≥ 3.10（推荐 3.12）。
- 安装与系统依赖：

```bash
pip install -e ".[ocr]"
sudo apt install python3-gi gir1.2-atspi-2.0
gsettings set org.gnome.desktop.interface toolkit-accessibility true
./scripts/setup_permissions.sh   # 可选：授予 /dev/uinput 指针写权限
deepin-computer-use --doctor
```

## 2. 仓库布局（一核多壳）

| 路径 | 说明 |
| :--- | :--- |
| `deepin_computer_use/` | Python 内核（`wayland/`、`windowing/`、`input/`、`atspi/`、`vision/`、`isolation/`、`safety.py` 等） |
| `deepin_computer_use/dsh_helper/` | DSH 原生插件（`dsh-deepin-cua`）的常驻 Python helper |
| `server.py` + `tool_handlers.py` + `tool_schemas.py` | MCP Server 壳（Antigravity App 等客户端推荐） |
| `deepin_computer_use/adapters/cua_backend.py` | `trycua/cua` 适配器壳 |
| `packages/dsh-cua-linux/` | DSH TS 插件（`src/` 经 `tsc` 编译至 `lib/`） |
| `protocol/dsh-helper.v1.json` | DSH helper 协议单一真源（Draft 2020-12） |
| `tests/` / `scripts/` / `docs/` | 单测与协议一致性校验 / 启动与权限脚本 / 项目文档 |

**设计规范（目标态）**：护栏（密码屏蔽、HITL、急停、防撞车、锁屏拒绝等）须统一在内核实现、三壳对等。（当前 v1.8.4 债项矩阵见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) §6。）

## 3. 本地联调 DSH 插件

在 DSH profile 的 `package.json`（如 `~/.dsh/profiles/web/package.json`）中添加本地链接并加入 `bundles`：

```jsonc
{
  "dependencies": {
    "dsh-deepin-cua": "link:/home/<you>/Documents/github/linux-computer-use/packages/dsh-cua-linux"
  },
  "dsh.profile.bundles": ["dsh-deepin-cua"]
}
```

执行 `pnpm install --prefer-offline` 并重启 `dsh web`。改 TS 需在 `packages/dsh-cua-linux` 执行 `pnpm build`；改 Python（editable 安装）下次拉起 helper 即生效。

## 4. 测试要求

```bash
# 常规离线单测（默认排除 integration 标记）
pytest -v
# 模拟无 python3-gi 的 CI 环境（必须全绿）
python3 -c 'import sys; sys.modules["gi"] = None; import pytest; sys.exit(pytest.main(["-v"]))'
```

- 协议变更必须通过 `tests/test_protocol_spec.py`（Schema × Python × TS 三方一致）。
- 新功能必须附单测；护栏改动须保证三壳对等。

## 5. 提交、分支与发布规范

- **语义化版本（SemVer `vMAJOR.MINOR.PATCH`）**：`MAJOR` 不兼容协议/架构跃迁（如条件目标 `v2.0` Rust）；`MINOR` 向后兼容新特性；`PATCH` 缺陷修复与小范围适配。正式包不带预发布后缀。
- **三端版本号单一真源**（由 `.github/workflows/ci.yml` 与 `release.yml` 校验）：
  1. `pyproject.toml` → `project.version`
  2. `packages/dsh-cua-linux/package.json` → `version`
  3. `deepin_computer_use/__init__.py` → `__version__`
- **分支命名**：`feat/vX.Y`、`fix/vX.Y.Z`、`release/vX.Y.Z`（避免纯数字分支名）。
- **提交规范**：[Conventional Commits](https://www.conventionalcommits.org/zh-hans/)（`feat`/`fix`/`ci`/`docs`/`refactor`/`test`）；发版提交固定格式 `release: vX.Y.Z — <一句话核心变更>`。
- **Tag 与流水线**：仅在 `main` 合并后打附注 Tag `vX.Y.Z`。推送 `v*` 自动触发 `.github/workflows/release.yml`：校验单测与版本 → 构建 wheel 与 `dsh-deepin-cua-<ver>.tgz` → 发布 GitHub Release 与 npm 包（无 `NPM_TOKEN` 时自动跳过 npm；Python 包目前仅 git 安装）。

**发版前必检（Release Gate）**：
1. `pytest -v` 与无 `python3-gi` 单测全通过；
2. `bash -n scripts/run_server.sh scripts/setup_permissions.sh scripts/dsh_cua_helper.sh` 通过；
3. 三端版本一致，且 `packages/dsh-cua-linux/src/` 与 `lib/` 产物同步。

## 6. PR 检查清单

- [ ] 常规与无 `gi` 模式单测均通过。
- [ ] 发版 PR：三端版本号一致；改 TS 已同步构建 `lib/`。
- [ ] 协议变更：`protocol/dsh-helper.v1.json` 与三方一致性测试已同步。
- [ ] 护栏改动：内核实现、三壳对等。
- [ ] 变更宪章目标或负面清单：已在 PR 描述中显式说明理由。
- [ ] 新增 OS 权限：已先登记到 `docs/SECURITY.md` §3。
- [ ] 文档已按 §7 同步更新。

## 7. 文档更新规则

| 变更内容 | 更新文档 |
| :--- | :--- |
| 目标、需求、负面清单、基线 | `docs/PROJECT_CHARTER.md` |
| 架构、协议、能力矩阵 | `docs/ARCHITECTURE.md` |
| 安全护栏、隐私、权限、限制 | `docs/SECURITY.md` |
| 里程碑与版本规划 | `docs/EVOLUTION_ROADMAP.md` |
| 面向用户的功能与配置说明 | `README.md` 与 `README.en.md`（中英同步） |
