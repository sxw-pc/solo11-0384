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
