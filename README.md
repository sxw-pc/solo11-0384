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
本地catalog声明租户、字段和实体允许的合成替身值，catalog-map接受调用方明确指定且不可改写的一对一映射。字段合同可用`{"action":"catalog_token","catalog":"c"}`读取该映射。缺少映射拒绝交付。client-consume从真实delivered回执导入租户端视图，client-join只按已取得的实际token等值连接。此素材不自动挑选映射，不包含未来批次规划器；它是有限测试标识模型，不是密码学格式保密算法。
