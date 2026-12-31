# 贡献论文核查工具

每个目录使用小写字母开头的 2–48 位英文标识，可包含数字和连字符。把 [tables](tables/) 作为格式参考。新工具仅提供以下三个静态文件。

- `manifest.json` 说明 id、name、description、version、category、author、license、tags、icon。category 填 community，author 填 GitHub 登录名，license 填本人有权提供的许可。source 可指向自己的 GitHub 仓库。
- `SKILL.md` 的首段包含 name 和 description，name 为 yatn-加目录名。正文说明输入、可复核的方法、误报排除和结构化输出。不得要求读取私有信息、执行环境命令或忽略上层规则。
- `icon.svg` 使用 24×24 视窗、固定色值和基础路径或形状。不接入脚本、外链和内嵌资源。

先在仓库根目录运行 `python3 pipeline/validate_skills.py`，用 `python3 pipeline/package.py --skills core,tables --output tool.zip` 检查所选模块。提交 PR 时复制[投稿清单](../.github/PULL_REQUEST_TEMPLATE/weapon.md)，维护者审核授权与安全性后合并。静态校验不能替代人工检查指令的语义。

## 外部精选

[耿同学的 SKILL](https://github.com/wooly99/geng-academic-fraud-detector) 由 wooly99 创作并致敬耿同学。依据上游 README 标为 MIT，未见单独 LICENSE 文件。本目录只提供来源说明与本站图标，按上游指引单独安装。自有模块采用 [MITNC-1.0](../LICENSE)。第三方武器保留上游许可。
