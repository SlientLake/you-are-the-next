# You Are The Next

[论文核查站](https://you-are-the-next.vercel.app) · [获取本地 Skill](you-are-the-next.zip) · [武器目录](skills/) · [参与核查](skill/SKILL.md)

这个仓库保存公开的论文索引、核查材料与可选工具。网站和本仓独立发布，核查结果须经维护者复核合并后才进入共建统计。颜色仅说明具体版本中可复核的问题程度，不判断作者动机。对结论有异议时请提供原始版本、页码和可重复的计算过程。

- [站内初始数据](data/seed.json)按研究人员组织。[证据图](data/evidence/)在本仓以 data 为路径起点。同一论文可在多人的列表中出现。
- [社区待核认领库](data/community.json)收录已核实学术身份的待核论文列表，供社区认领扫描与 PR 共建。
- [招聘计划档案](data/recruitment.json)与[署名核验说明](data/recruitment-sources.json)涵盖 5 家公司、6 个招聘计划、7 人及 17 篇已核实归属的论文。部分年份为毕业去向年份，收录范围以逐篇核对的成果为准。[68 行调研表](pipeline/programs.json)包含待核信息。
- [热点雷达](radar/README.md)收录公开讨论的摘要和原帖链接，内容属于线索。
- [武器投稿](skills/README.md)通过独立 PR 上传静态指南、清单和图标。外部工具的署名与许可见各自来源。

## 自有工具许可和核查方法

本仓自有软件与指南适用 [MITNC-1.0](LICENSE)（LicenseRef-MITNC-1.0），[上游固定版本](https://github.com/the-shop/mitnc/tree/main/versions/MITNC-1.0)。论文、截图、第三方数据和独立工具的权利归各自权利人。外部精选通过作者原仓获取，适用其原许可。

**一个助手就能完成核查。** 将完整安装包交给能读写文件、运行 Python 和访问文献的助手。自建 Agent、WorkBuddy、ZCode 等均可按这套方式接入。打开同一对话，提供论文线索，选择离线或共建，当前助手会自行复核原文并生成报告。无需子 Agent、另一款 AI 客户端或单独的模型密钥。只有只读 MCP 的客户端可以查询站内已有报告。具体要求见 [Skill](skill/SKILL.md)。

默认扫描不继承批处理的模型转发配置。原有订阅客户端适配器仍可显式选用。脚本最多并行处理 4 篇论文，单个助手也能逐篇完成。表格先按原始精度复算舍入区间，重大疑点必须说明对排名、比较或核心结论的具体影响。一般备注单列。未核实部分保留缺口。

## 提报和跟踪

[从网站发起提报](https://you-are-the-next.vercel.app/) · [查看待核查工单](https://github.com/SlientLake/you-are-the-next/issues?q=is%3Aissue+is%3Aopen+label%3Areport-request) · [操作说明](contracts/public.md)

只需填写姓名和至少一篇论文名称，学校、项目与入选年份均可选填。网站会先查重。新工单到 GitHub 确认发布，也可以通过 Skill 直接提交。核查 PR 合并后，报告汇总与链接会回复到对应 Issue。请通过 GitHub 订阅该讨论。

## 使用与共建

解压安装包，按 [Skill 使用说明](skill/SKILL.md) 配置 Python 环境。也可克隆本仓后运行以下命令生成选配包。

```sh
python3 pipeline/package.py --skills core,citations,figures,tables,formula,code --output you-are-the-next.zip
```

离线扫描可联网检索文献，报告与日志留在本地。主动共建须通过 gh 登录。扫描工具会准备一份仅含公开记录的 PR，路径为 data/submissions/随机目录/result.json 和同目录 evidence/ 下的 PNG。请先核对来源和图中内容，绝不要把联系方式、私有反馈、访问令牌或工作目录加入 Issue 或 PR。公开 PR 从创建时即对外可见。提交校验检查六步记录、PDF 版本哈希的一致性、截图文件摘要、页码和重复报告。维护者仍须核对原件、归属与方法。若发现已有报告需要勘误，请先提 Issue 并附原文定位。
