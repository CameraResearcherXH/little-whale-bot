# 贡献指南

## 提交前

```bash
python -m compileall -q core services plugins scripts bot.py
python scripts/check_deps.py --strict      # 依赖方向
python scripts/check_tuning.py             # 调参表（默认值/说明/使用点）
python scripts/check_design_docs.py        # 设计文档 ↔ 常量
python scripts/audit_features.py --strict  # 功能链路断点
python scripts/plugin_cli.py doctor        # 第三方插件来源/风险
python3 scripts/deploy_check.py            # 部署体检（不阻断，但别有 ❌）
python3 scripts/selftest_deploy.py         # 本地部署自检（能力开关/本地检索/WebUI，不连外网）
```

改了部署/本地能力时，额外跑：

```bash
python3 scripts/local_rag_index.py --dry-run   # 本地索引能收集
python3 scripts/deploy_check.py --json         # 推荐配置可生成
```

## 代码约定

- 依赖方向：`plugins → services → core`，禁止反向与插件互相 import。
- 新增配置项必须写进 `.env.example`（由 `make_dist` 自动生成，但源仓要保留注释）。
- 不在源码里写死密钥、真实 QQ/群号、私人人格。
- 新增功能请同时更新 `docs/` 里对应的说明。

## 第三方插件

- 放 `plugins/third/<name>/`，必须带 `UPSTREAM.md`。
- 有 `plugin.toml` 才会被注册成 function calling skill。
- GPL/AGPL 插件请先开 Issue 讨论隔离方案。

## 提交信息

用一句话说清「改了什么 + 为什么」，不要只写「fix」。推荐格式：

```
<scope>: <做了什么>（<为什么/用户原话>）

- 关键改动 1
- 关键改动 2
- 验证：compileall / check_tuning / selftest_all --only …
```

`scope` 用目录或模块名：`deploy`、`webui`、`memory`、`llm`、`docs`、`scripts`…
例：

```
deploy: 本地优先部署 + 能力开关（用户：只改 env 就能用）

- 新增 services/capabilities.py、local_rag/reflect/draw/cover/tts
- 新增 bootstrap.sh/.bat、deploy_check.py、prepare_third_party.py
- 默认额度 LLM_QUOTA_DEFAULT=1000000
- 验证：compileall / check_tuning / selftest_all --only menu,static,agent
```

## 文档与脱敏

- 新增配置项：写进 `.env.example`（源仓保留注释；发行版由 `make_dist` 生成）。
- 新增功能：同步 `docs/CHANGELOG.md` + 对应设计/部署文档。
- 提交前确认没有把 `.env`、`data/`、`node.env`、cookie、真实 QQ/群号、WebUI token 带进 git。
- 发行版用 `python3 scripts/make_dist.py --dest <目录> --force` 生成，并检查
  `DIST_REPORT.md` 的「脱敏命中」。
