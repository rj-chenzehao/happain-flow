---
name: deerflow-upstream-review
description: 检查 happain-flow 的父仓库 DeerFlow 是否有更新，逐条解释上游提交及其对当前项目的影响，供用户决定整批合并、挑选提交、移植部分代码或跳过。也适用于用户已明确选定上游变更后的集成。
---

# 审查 DeerFlow 上游更新

## 确认审查范围

- 查看当前分支、工作区状态和远程配置。默认以本地 `main` 为集成目标，用户指定分支时以其指定为准。`origin` 指向 `rj-chenzehao/happain-flow`。父仓库是 [bytedance/deer-flow](https://github.com/bytedance/deer-flow)，默认审查 `main`。
- 用 `git ls-remote https://github.com/bytedance/deer-flow.git refs/heads/main` 查询实时提交。需要取回提交对象时可直接运行 `git fetch --no-tags https://github.com/bytedance/deer-flow.git refs/heads/main`，随后立即把 `FETCH_HEAD` 解析为固定哈希供本轮审查。已有 `upstream` 时，先核对它指向同一个仓库。远程查询失败时说明数据时效。
- 用 `git merge-base <目标分支> <上游哈希>` 确认共同祖先，再用 `git log --reverse --topo-order --oneline <目标分支>..<上游哈希>` 列出尚未进入目标分支历史的上游提交。用户提供上次审查的哈希且它仍是上游祖先时，区分这次新增和此前已审查的提交。用 `git cherry <目标分支> <上游哈希>` 辅助识别已通过 cherry-pick 引入的等价补丁。对改写过或局部移植的改动，比较实际代码确认集成状态。

## 逐条说明变更

逐条阅读提交说明、涉及文件和实际 diff。遇到合并提交时检查相对第一父提交引入的内容，指出合并带来的额外改动，标明已在清单中出现的子提交。核对上游改动触及的本地定制代码、配置、依赖和数据库迁移。对重复实现、跨提交依赖或可能的冲突，指出具体文件或行为。标明仅通过静态比较推断的影响。

每条给出短哈希、它解决的问题或新增的行为、对 happain-flow 的影响、相关依赖，以及建议的处理方式。建议可以是一起合并、单独挑选、移植部分改动或跳过。附原提交链接，列出本轮审查到的上游哈希。范围为空时说明当前目标分支已包含的上游版本。

## 按用户选定的范围集成

用户要清单时，交付审查结果后由用户决定。用户明确选择后，按所选范围集成。整批可合并固定的上游哈希，独立提交可按依赖顺序执行 `git cherry-pick -x`，局部改动可移植到本地实现并在提交说明里记录来源。工作区已有改动时，在独立 worktree 中基于目标分支验证集成并保留现有改动。按变更涉及模块的仓库指南执行验证，报告实际集成内容及待验证项。
