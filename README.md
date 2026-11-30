# 租户脱敏卷克隆交付台

离线演示源卷版本封签、租户字段合同、脱敏克隆和领取回执。
克隆只在源版本与合同版本仍有效时生成；未分类字段阻断，授权撤销隔离旧克隆。

## 文本脱敏合同

字段动作合同之外，`policy` 可附带 `text` 文本合同（`sanitized_clone/policy.py:freeze_text_contract`
冻结）。它保护的是租户最终可能读到的文本，而不是单个源字段在一次扫描里是否命中：

- `field` / `source_version`：受保护文本字段及其源版本；`allowed_positions` 列出允许改成
  单字符 `*` 的 `row_id`/`index`。全部原行保留，按 `row_id` 排序、以单个换行符拼接后交给
  每份解释档案。
- `forbidden`：禁词。它们是视图中最大的连续 ASCII 数字段，必须整词相等；`1234` 中的前缀
  `123` 不算另一个词。
- `profiles`：有限解释序列，`percent`（`%` 后两位十六进制解一次）、`entity`（十进制/十六进制
  数字实体解一次）、`fold`（去空格、制表、回车、换行、短横线、下划线和星号），最多三步、
  从左到右、可重复且不可交换。`identity` 恒被检查且保留原名。
- `anchors`：对指定档案做 `starts-with` / `ends-with` / `contains` 字面判断的公开检索锚点。

`deliver` 先取最少替换位置，再保留不能被另一安全最少结果严格扩大的锚点集合；每个候选都是
真实可选交付（`select_candidate` 可由请求方指定，未指定时按确定性顺序）。选中结果绑定源版本、
冻结规则哈希与实际改写，`receive` 只从实际 `clone_rows` 重建并交出选中文本，不带出候选池或
禁词表。封签/版本不符不产生 ready 克隆。合同升级只隔离尚未领取的 ready 克隆；已领取回执与
数据保留，旧披露不被倒写。

```bash
python -m sanitized_clone source --fixture fixtures/source-normal.json --db demo.sqlite
python -m sanitized_clone policy --fixture fixtures/policy-normal.json --db demo.sqlite
python -m sanitized_clone deliver --fixture fixtures/deliver-normal.json --db demo.sqlite
python -m unittest discover -s tests -v
```

后续边界：增量更新、多租户联合脱敏、文本隐私扫描、差分隐私预算、
外部密钥托管、地域驻留、字段血缘及克隆寿命自动销毁。
