# v1.3 共建流程

单个社区 PR 仅新增一种材料。雷达格式见 radar/README.md，武器格式见 skills/README.md。核查结果保留 input、result、person、panorama、contributor、scanLog 与可选 requestId。每份完整报告的 paperId 对应六个步骤，截图 localPath 仅允许 evidence/ 加内容 SHA-256 和 .png 后缀。

CI 使用基线版本校验 PR。维护者核对后合并，Actions 从已合并的事件读取身份、提交号与时间，使用站点 GITHUB_WEBHOOK_SECRET 和仓库 YATN_WEBHOOK_SECRET 共用的密钥 对原始 JSON 加签，向 /api/github/merge 发送合并信息和结果。公开截图绑定具体提交。站点按仓库和 PR 号防止重复计分，按 requestId 在私有库检查归属并投递邮件。同步失败可在配置恢复后重新运行该次工作流。未合并的提交不计榜。

武器和雷达由合并后生成的 data/portal.json 提供给网站。仓库工作流需具备写入该文件的权限。初始数据、构建产物和 CI 的维护由维护者负责，禁止向共建分支推送凭据或私有表单。
