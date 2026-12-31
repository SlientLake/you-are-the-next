---
name: yatn-citations
description: 交叉核实参考文献与文中引述
---

# 引文追踪弩

对 run/steps.json 中 rule_check.references 的 unresolved 项逐一检查 DOI、题名、作者、年份。对照出版社页面及独立索引，逐条标明命中、版本差异、接口缺口或引述偏差。把依据写入 citationReview。
