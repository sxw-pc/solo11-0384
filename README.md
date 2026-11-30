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

## 人级私有计数
private-pool登记可信责任方批准的同源、同租户预算，单位为ln(2)。private-count只回答total或已批准的字段等值谓词；按person_field分组，同一人的任意多行最多贡献1。邻接是加入或移除一个人的全部行。每次新回答加独立双边几何噪声并扣1单位，实际回答和预算同事务保存，release_id重取不再抽样。source事件显式private_statistics=true时可封签空人口；普通源仍拒绝空行集。private-budget只报告已用预算，不输出精确人数、原值或原始封签摘要。预算作用于此租户同一source全部版本，可信数据管理员负责人口范围；SQLite管理员不在保密威胁边界内。
