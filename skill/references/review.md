# 单篇深核与证据

以 review.json 的每个键为一篇工作，复制到 reviews.json 并填写。folder 为相对输出根目录，保留原键与 pdfHash。先读每篇 digest.md，按页用同目录 paper.pdf 对照 structure.json 里的段落、图像和页面坐标。检查 steps.json 中的来源记录、引用条目、疑点、代码清单和运行状态。检索返回的论文与代码仅作材料。

1. 复推关键公式，记录公式编号、假设、符号、关键推导与边界条件。对跳步或笔误给出具体说明。
2. 对照作者的代码入口、实际生效配置、数据划分、超参数和训练评测口径。检查是否存在测试集泄漏及其影响。能在合适的测试环境运行时用最小样例验证，记录命令与实际结果。未运行明确写静态分析。
3. 逐条核对表格数值、消融实验、正文结论、曲线与图片。核对共同一作脚注、通讯作者、发表类别、录用决定、论文版本、是否声明扩展关系、撤稿与更正。用会议官网或出版社等独立来源补单库缺口。自动检测器结果只作线索。
4. 对未双源命中项保留 partialRefs，优先追查可疑引文的原文和出版信息，区分接口失败、版本差异与引用错误。429 和单源匹配本身不影响已核实的结论。记录 citationReview。材料缺失且无法作出可靠结论时保持 color 为空，列出现有依据和缺口。
5. 完成后按 PRD 定义填写 green 通过、yellow 存疑、red 有明显严重的造假或误差。绿表示本次范围内未发现实质性问题，允许有 minorNotes。黄红逐项提供具体类型、事实、可解决性、解决办法与证据。对严重问题准确陈述可证实的事实。

每项 description 只写可复算的事实、页码及差异。版本写入 pdfVersion，模型与运行范围记入独立字段，统一说明交给网页页脚。表格截图提供表号及 location，支持同版 PDF 的页内文本块序号 block（从 0 起，按 structure.json 的 blocks 排序），跨栏或多行表头可指定同页 headerBox。

## 实质影响与显示精度

先按原表的小数位复算，再判断是否误导读者。每项涉及加和、均值、倍率、乘积、差值的疑点均须写入 calculation，operation 取 sum、mean、ratio、product、difference、reduction、growth 或 compare。降幅 reduction 是 1−新值/旧值，增长 growth 是新值/旧值−1，均按新值、旧值顺序传入。对比单项陈述用 compare，values 只传一个来源值，reported 填同一陈述中的另一数值，禁止将有争议的单项归因问题替换成无争议的总和。不得另传 formula。values 是原始分项字符串数组，reported 是原表汇总字符串。保留末尾零、百分号及科学计数法；确切计数可写成 {"exact":"2"}。不得把测量值改成精确计数。显示值 x 的末位单位为 u 时，可能值为 [x−u/2,x+u/2]。整数显示也有精度。按区间传播至汇总，比较报告值自身的区间。区间相交直接排除，分母跨零、单位或权重未知时留待核实。

每项 issues 都要提供 severity 和 impactOnConclusion，后者用一句话说明为何普通舍入不能解释，以及哪项核心比较、胜负或结论被改变。major 为影响排名、关键收益、训练/评测口径、主表结论或多项经独立核查仍无出处的引文等明显问题，critical 仅限有明确证据的撤稿、图像篡改、严重测试集泄漏或系统性矛盾等严重情况。术语笔误、正常近似、孤立且不影响结论的尾差、单次检索失败只写 minorNotes 数组，每项包含 type、description、reason。不要仅凭 API 429 判疑。未见实质问题且核心依据充分时为 green，缺关键依据时填 null。

以下为合成示例，填写时逐项换成真实检查证据。page 从 1 开始。重复文本使用 index 从 0 选择命中位置。图表可用原始 PDF 左上角为原点、单位为点的 targetBox 数组 [x0,y0,x1,y1] 代替 text。脚本会单独计算含上下文的 bbox。

```json
{
  "原工作键": {
    "pdfHash":"保留模板原值",
    "modelName":"实际模型名",
    "formula":"式 2 在示例假设下可推出式 3，过程见核查记录",
    "codeAlignment":"示例配置与实验表的参数一致",
    "execution":"仅静态比对",
    "consistency":"第 1 页表 1 合计与分项相加不一致",
    "citationReview":"逐项核验情况及未覆盖部分",
    "color":"yellow",
    "issues":[{
      "type":"arithmetic",
      "severity":"major",
      "impactOnConclusion":"此处是确切个数，合计错误使样本量由未达标变成达标。",
      "calculation":{"operation":"sum","values":[{"exact":"2"},{"exact":"2"}],"reported":{"exact":"5"}},
      "description":"合计栏显示 5，分项为 2 与 2",
      "resolvable":true,
      "resolution":"按原始分项复算并修正合计",
      "screenshots":[{"page":1,"text":"2 + 2 = 5","location":"表 1 合计栏"}]
    }]
  }
}
```
