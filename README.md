# 租户脱敏卷克隆交付台

离线演示源卷版本封签、租户字段合同、脱敏克隆和领取回执。
克隆只在源版本与合同版本仍有效时生成；未分类字段阻断，授权撤销隔离旧克隆。

```bash
python -m sanitized_clone source --fixture fixtures/source-normal.json --db demo.sqlite
python -m sanitized_clone policy --fixture fixtures/policy-normal.json --db demo.sqlite
python -m sanitized_clone deliver --fixture fixtures/deliver-normal.json --db demo.sqlite
python -m unittest discover -s tests -v
```

后续边界：增量更新、多租户联合脱敏、文本隐私扫描、差分隐私预算、
外部密钥托管、地域驻留、字段血缘及克隆寿命自动销毁。

## 有限格式替身标识
本地catalog声明租户、字段和实体允许的合成替身值，catalog-map接受调用方明确指定且不可改写的一对一映射。字段合同可用`{"action":"catalog_token","catalog":"c"}`读取该映射。缺少映射拒绝交付。client-consume从真实delivered回执导入租户端视图，client-join只按已取得的实际token等值连接。

### 首批规划与承诺（catalog-plan / catalog-commit）
`catalog-plan`为首批尚未映射的实体规划替身，并同时接收互斥的下一批候选（每批声明新增实体，均包含全部旧业务行）。它枚举每份合法的当前一对一分配，逐个候选检验是否存在**不动任何旧映射**的整批扩展，给出实际可兑现的下一批集合；只保留不能被另一份分配严格扩大该集合的选择，集合相同则合并，并附上完整扩展见证。已有不可改映射计入约束，重叠合法值域按整批注入性检验，而不是按域大小排序或为每个未来实体各挑一个值。规划本身只读，冻结所看到的目录声明与现有映射的basis；无可行当前分配时拒绝且不写任何映射。
`catalog-commit`由请求方选定一项计划成员后才把当前映射写入活动承诺并允许生成首批卷；生效时核对basis未变，目录或旧映射在计划后发生变化即拒绝。承诺之后旧映射不可由重新规划、合同升级或任何续批改写；未被承诺的下一批不会假装已获保证。

### 续批真实导入（client-extend）
`client-extend`在原客户端视图上消费本活动选定批次的真实delivered回执：逐行核对旧业务行全部存在且实际替身不变，新行集合与选定批次完全一致（缺旧行、旧行换号、夹带未声明新行均拒绝），全部检查通过后才一次性激活新视图，原视图与旧引用始终保留。计划见证只作参考，以实际交付卷为准；同一导入身份的重试返回原结果，换批次或换回执复用身份则拒绝。此素材是有限测试标识模型，不是密码学格式保密算法。
