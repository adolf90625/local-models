# Strata 0.2.42 升级记录 · 2026-12-25

桌面端已升级到 0.2.42，Control、Terminal、Qwen4 q4_lite 和 Qwen3.8 通用引擎均为 0.1.94。两个引擎均为 Windows x86_64 CUDA 13 版。安装路径仍是 <STRATA_APP_DIR>。原有 Codex 启动器、Qwen4 和 Qwen3.8 模板的 SHA256 均与升级前相同。

[官方发行说明](https://github.com/Niko1221/Strata/releases/tag/v0.2.42) · [稳定版清单](https://github.com/Niko1221/Strata/releases/latest/download/strata-feed.json)

## 验证结果

| 项目 | 本次结果 |
|---|---|
| 官方来源 | 内置公钥验证 stable 清单 168，包大小与 SHA256 吻合，Desktop 另验 minisign。安装后再次联网验签，四项 current |
| 解析器 | 基于 0.1.94 原版三方合并 G1 V1.7。分别比对官方增删行与补丁增删行，两组均一致。Control 与 Terminal 实际导入各通过 28 项，覆盖 XML 嵌套、参数透传、截断和重复键等 |
| 离线回归 | 同一批用例在 0.1.93 和 0.1.94 各运行一次。1,227/1,227 通过，1,209 个截断点无异常。五份 CSV 的 SHA256 在新旧两版间逐一相同。Qwen3.8 正式路径补测 24/24 |
| 日常启动器 | 两模型各四档 KV 启动计划全部通过，均指向 0.1.94 |
| RTX 4090 真机 | Qwen4 使用 1M、fp16，Qwen3.8 使用 256K、int8 和 DFlash2。两个引擎均做完整文件校验。按日常模板依次启动，临时配置与临时密钥仅用于本机。各发一条关闭思考的短请求，均返回 HTTP 200、OK、stop，随后正常停止，8095 和 8096 无监听 |
| 回滚演练 | 在独立副本完成 V1.7 → 官方 0.1.94 → V1.7，两个入口均验证成功 |

本次没有复跑完整 Codex Desktop 主对话和子代理的 T1/G5 编程评测，也没有测满 1M 或 256K 上下文。旧版成绩保留在历史报告中。Harness 白名单未覆盖本工程，未扩大权限，未完成异构模型复审。

## 已知事项

- 旧套件的 args_n0 在 14 组旧预期上仍显示失败，包括参数透传和重复片段。body_n0 的 repeated_fragment 有一次模拟接收。spot 的 unmarked_intro 使用“原文照录如下”时仍可能误触发，bare_replay 标为歧义。新旧结果相同。离线测试使用模拟接收器，没有执行示例命令。
- 官方更新器报告 6 份历史配置无法自动刷新默认值。已按备份逐一核对，将两份仍有本地权重的 Qwen 配置及对应 run 脚本中的版本路径指向新版，保留其原有参数。另四份缺少模型文件，保持原样。Codex 的独立启动器已实际验证。未逐个启动旧 8080 快捷方式。
- 原生在线检查在本机代理下曾返回 HTTP 404。随附 check-stable.ps1 在检查进程中用标准 urllib 连接处理重定向，保留 Strata 的代理、证书、重定向策略和内置公钥校验。已验证可用，未改系统代理和已安装的网络模块。更新源仍为官方 latest。
- 旧测试脚本绑定 0.1.93 与未随项目提供的早期基线。此次在隔离副本中绑定各自的运行时、候选文件和冻结输入，直接比较两版 after 的全部结果。原始套件未改。

## 日常维护

在当前目录用 PowerShell 执行。第一条只检查更新。后两条分别用于还原和重应用解析器，按需要选择一条，先停 Strata 和本地模型。

~~~powershell
pwsh -NoProfile -File .\check-stable.ps1
pwsh -NoProfile -File .\switch-parser.ps1 -Mode Official
pwsh -NoProfile -File .\switch-parser.ps1 -Mode V17
~~~

解析器切换仅适用于 0.1.94，不改变桌面端或引擎版本。脚本会核对两个入口、来源及目标哈希。遇到未知版本或本地修改会停止。

- [验证记录](./evidence/) 包含新旧比对、生产文件哈希、启动计划和两次短生成结果。
- [发布包](./release/) 包含官方 0.1.94 解析器、适配版和差异文件。
- 升级前备份位于 %USERPROFILE%\Documents\Codex\Strata-0242-20261225\backup，包含旧桌面程序、安装包、Control、Terminal、引擎和私有配置。只在本机保存。完整降级前需核对后续配置变动。
- 适配后的解析器 SHA256 为 e86f85fc76f60e773c19fa705953636dee0caafbb2bc8a7d01d6aeb7125e36dc。
