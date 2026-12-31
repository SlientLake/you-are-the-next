# 公开核查提报与合并回帖

## 提报

在网页点「直接提报」，或在无结果时打开提报单。只需填写姓名和至少一篇论文名称。学校、项目和入选年份可单独选填。若信息不全，认领后需先核对身份并补齐资料，再提交含所提论文的核查结果。查重后，已有人员直接显示全景；有在办工单时打开原 Issue。新提报由网站生成 GitHub 草稿，核对公开字段后到 GitHub 点击提交。请保留自动生成的 JSON 正文和标题前缀。如需修改内容，先返回站内修改并重新生成。过长的正文用「复制」后粘贴至 GitHub。

也可用 [Skill](../skill/SKILL.md) 的 `report` 命令，使用本机已登录的 gh 直接建立 Issue。声明为 `publicProblem` 的内容将随提报公开。网站中的私有说明和上传图片不进入 GitHub。不要在任何公开字段中提供联系方式、访问凭据或非公开材料。

## 认领与公示

1. [查看核查工单](https://github.com/SlientLake/you-are-the-next/issues?q=is%3Aissue+is%3Aopen+label%3Areport-request)。优先选择未被认领的公开任务，在 Issue 下留言认领，补充材料也在原讨论下提交。
2. 单个社区 PR 仅新增一种材料。雷达格式见 [radar](../radar/README.md)，武器格式见 [skills](../skills/README.md)。核查记录保留 input、result、person、panorama、contributor 和 scanLog。每篇完整报告的 paperId 对应六个步骤，证据相对路径为 evidence/ 加内容 SHA-256 和 .png 后缀。
3. 认领扫描必须保留 Issue 正文里的 requestId，并在指向 main 的 PR 正文中独立写一行 `Closes #123`，编号替换为该仓库真实 Issue 号。独立自扫无需关联工单。提报讨论和私有反馈不得复制到扫描日志。
4. GitHub 在合并时自动关闭关联工单。站点确认入库后，Actions 在原讨论下回复本次已核查论文的三色统计、个人全景、单篇报告和可用原文链接。通知渠道由参与者的 GitHub 设置决定。未合并的贡献不计榜。

## 维护者复核

- 站点 GITHUB_WEBHOOK_SECRET 和 Actions 的 YATN_WEBHOOK_SECRET 共用签名密钥。GitHub 写入使用工作流的 GITHUB_TOKEN，仅授予工单写入与必要的读取权限，网站登录只使用 GitHub 公开身份。
- Register report request 在工单提交时验证站点草稿、绑定编号和补充标签，关闭与重开同步状态。故障恢复时手动运行此工作流并指定 Issue 编号。未在 GitHub 发布的草稿不会进入核查队列。
- Community 用受信基线校验提报关联、报告格式、原文版本及证据。Sync approved scan 从 GitHub 的已合并记录读取身份与提交号，验证 Issue 和 requestId，签名回传站点。若回帖暂时失败，可手动指定 PR 编号重跑；同一合并不会重复计分，同一机器人回执按 PR 号复用。雷达和武器更新分别走清单刷新流程，不触发核查计榜。
- 公开仓只托管共建文件。不要上传私人表单、反馈图、临时凭据或服务器快照。
