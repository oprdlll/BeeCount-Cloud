# 关联账单（related_group_id）正式实现设计

日期：2026-12-30
状态：已确认设计，待实施
前置：Web 前端原型已在 `local` 分支验证通过（支付宝「账单详情 → 查看关联记录」交互 + 点击关联账单跳转详情）。

## 1. 背景与目标

参考支付宝账单详情的「关联记录」：一笔主账单（如闲鱼卖货 +151.32）与同一订单产生的多笔分账手续费（-9.08、-0.91）互相可见，点任一关联账单跳转到对应详情，且新详情页仍可查看同一组关联记录。

前端原型用备注中的订单号做启发式匹配，只在本地演示、无持久化。正式实现改为**显式关联**：给交易增加 `related_group_id` 字段，由服务端权威存储并跟随现有同步链路分发到各端。

目标：
- 同一 `related_group_id` 的交易可在详情中列出并互相跳转；
- 跨端（mobile / web）一致，支持离线增量同步与 LWW 冲突规则；
- 不破坏现有 projection-as-authority 架构与同步契约。

## 2. 方案选型

| 方案 | 说明 | 结论 |
|---|---|---|
| 显式 `related_group_id` | 每笔交易带一个可选分组 ID；同账本同 ID 归为一组 | **采用**。语义确定、可跨端同步、不误关联 |
| 备注订单号启发式 | 前端按备注长数字/订单号搜索聚合 | 仅作原型；正式不做（易误匹配、不支持无订单号场景） |
| 独立关联组表 + 关联边表 | 新建 `tx_groups` / `tx_group_members` | 不做（YAGNI）。分组是单值标签，不需要额外实体；新增实体会显著放大同步契约面 |

分组 ID 生成规则：
- 导入/分账流水：由订单号稳定派生（如 `order:<order_id>`），保证重复导入幂等；
- 手动创建/关联：客户端生成 UUID 并写入组内每笔交易；
- `related_group_id` 为 `NULL` 表示不参与任何关联组。

## 3. 数据模型与迁移

### 3.1 `read_tx_projection`（`src/models.py:583`）

新增列：

```python
related_group_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
```

新增索引：

```python
Index("ix_read_tx_ledger_related_group", ReadTxProjection.ledger_id, ReadTxProjection.related_group_id)
```

分组作用域为 **ledger-scoped**：查询始终带 `ledger_id`，不同账本即使使用相同 `related_group_id` 也互不干扰；不做跨账本扇出（与 user-global 实体契约区分开，见 `docs/SYNC_ARCHITECTURE.md:195`）。

### 3.2 Alembic migration

- 新 migration：`alembic/versions/00XX_tx_related_group_id.py`，仅 `add_column` + `create_index`，SQLite / PostgreSQL 兼容；
- **不回填历史数据**：没有可靠信号判断旧交易间的关联，避免制造错误分组。

### 3.3 Payload / Schema 对齐

| 层 | 文件 | 字段 |
|---|---|---|
| sync_changes payload（camelCase，与 mobile 对齐） | `src/sync_applier.py` `_LEDGER_MERGE_SPECS["transaction"]` | `("relatedGroupId", "related_group_id")` |
| 投影 upsert | `src/projection.py:174` `upsert_tx` | `related_group_id = _as_str(payload.get("relatedGroupId"))`（兼容 snake_case） |
| Web 写请求 | `src/schemas.py` `WriteTransactionCreateRequest` / `WriteTransactionUpdateRequest` | `related_group_id: str \| None = None` |
| 读响应 | `src/schemas.py` `ReadTransactionOut` / `WorkspaceTransactionOut` | `related_group_id: str \| None` |
| Web API client | `frontend/packages/api-client/src/types.ts` `ReadTransaction` | `related_group_id?: string \| null` |

**merge 与清空语义**（关键契约）：
- `/sync/push` 增量推送只带 `relatedGroupId` 时，`merge_with_existing` 从现有行补齐其它字段；
- payload **缺键或 `None`** → 保留现有 `related_group_id`（mobile 的 partial-update 约定 `None` = 未携带，见 `docs/SYNC_ARCHITECTURE.md:258`）；
- `/sync/push` payload **显式 `""`** → 清空关联（解除分组）；`/write/*` 走 `exclude_unset=True`，**显式 `null`** → 清空关联；
- `src/sync_applier.py::merge_with_existing` 对 `relatedGroupId == ""` 特判清空，与 `transaction_normalization` 的显式清理语义一致；必须补契约测试（见 §7）。

## 4. 服务端改动清单

按 `CLAUDE.md`「新增/扩展 entity」自检：

1. `src/models.py`：`ReadTxProjection` 加列 + 索引；
2. `alembic/versions/`：加迁移；
3. `src/projection.py`：`upsert_tx` 写入 `related_group_id`；
4. `src/sync_applier.py`：`_LEDGER_MERGE_SPECS["transaction"]` 登记 `("relatedGroupId", "related_group_id")`；`_LEDGER_UPSERT_DISPATCH` / `_LEDGER_DELETE_DISPATCH` 无需改（无新 entity）；
5. `src/transaction_normalization.py`：确认 `relatedGroupId` 的显式 null 规范化不被抹掉；
6. `src/routers/write/transactions.py` + `src/snapshot_mutator.py`：`create_transaction` / `update_transaction` 读写该字段；`_commit_write` 的 diff 能产出该字段的 `sync_changes` 行；缺键不覆盖既有值，显式 null 才清空；
7. `src/routers/read/_shared.py`：字段映射与 owner 回填透传 `related_group_id`；
8. `src/schemas.py`：请求/响应模型；
9. **锁与 LWW**：不改。`lock_ledger_for_materialize` 仍按账本加锁，`sync_changes.change_id` 仍全局自增；关联组不做组级事务锁，同组多笔并发修改按各自 `(updated_at, device_id)` LWW 决胜。

### 4.1 读接口

新增专用端点（放在 `src/routers/read/workspace.py` 或按现有组织放 `ledgers.py`）：

```
GET /api/v1/read/workspace/transactions/{tx_sync_id}/related
     ?ledger_id=<可选, 默认当前可见账本范围>
```

响应：

```json
{
  "group_id": "order:3317240064142006850",
  "current": { "...WorkspaceTransaction..." },
  "items": [ "...同 ledger_id 且 related_group_id = group_id 的全部交易, 按 happened_at/tx_index 升序..." ]
}
```

行为约定：
- `current.related_group_id` 为 `NULL` → 返回 `group_id: null, items: []`（前端隐藏/禁用入口）；
- 权限复用 `read/_shared.py` 的账本可见性检查与 owner 回填，与 `/read/workspace/transactions` 一致；
- `items` 包含当前交易（前端据此拆成「当前账单」+「其他关联账单」）；
- 同组内交易数量上限沿用读路径分页上限（默认 100，超出时前端提示截断）。

为什么不复用 `/read/workspace/transactions?related_group_id=`：一次请求拿不到当前交易的分组 ID 与当前账单对象，前端需要两次往返；专用端点语义更清晰。

## 5. Web 前端改动清单

基于已验证的原型组件：
- `frontend/apps/web/src/components/dialogs/RelatedRecordsSheet.tsx`：保留底部抽屉布局、当前账单/其他关联账单分组、点击行跳转详情；移除「示例数据」提示分支；
- `frontend/apps/web/src/components/dialogs/TransactionDetailDialog.tsx`：「关联记录 → 查看关联记录（N）」入口；`related_group_id` 为空时隐藏该行；
- `frontend/apps/web/src/components/GlobalEntityDialogs.tsx`：打开详情时调用 `fetchRelatedTransactions(token, txSyncId)`；点击关联账单 → `setTx(next)` 并重新拉取该组（与原型 `handleSelectRelated` 同链路）；
- `frontend/packages/api-client/src/read.ts` + `types.ts`：新增 `fetchRelatedTransactions`、`related_group_id` 类型；
- 删除原型专用逻辑：`frontend/apps/web/src/lib/relatedTx.ts` 的启发式提取与 `buildDemoGroup`；三语文案中 `detail.related.demo` / `hint` 调整为正式文案（例如「同一订单下的关联账单」）；
- 编辑弹窗手动填写/选择 `related_group_id`：**不在本期范围**（见 §8）。

## 6. Mobile 端依赖（独立仓 `../BeeCount`）

服务端字段进入 `sync_changes` 后，mobile 需同步支持，否则 push 会丢弃或冲掉该字段：
- 本地交易表加 `related_group_id` 列及 migration；
- `ChangeTracker` / `sync_engine` 序列化与消费 `relatedGroupId`（含显式 null 清理）；
- 详情页加「查看关联记录」入口及列表跳转（与 Web 交互对齐）。

跨仓改动需与 mobile 端同步发布；服务端可先合入（字段可选，旧端缺键时 merge 保留现有值，向后兼容）。

## 7. 测试计划

服务端（`pytest tests/`）：
- `tests/test_projection_consistency.py` 增加 `test_mobile_push_transaction_partial_update_keeps_related_group_id`（`CLAUDE.md` 强制要求的新增字段 merge 契约测试）；
- `/sync/push` 显式 `relatedGroupId: ""` 与 `/write/*` 显式 `related_group_id: null` 解除关联测试；
- 多账本隔离与 dedup：同一 `related_group_id` 出现在两个账本的 projection 中，查 A 账本不返回 B 账本交易；
- `/read/workspace/transactions/{tx_sync_id}/related` 权限隔离（无权账本不可读）、排序、截断行为；
- `/write/*` 创建/更新该字段落到 `sync_changes` 且 projection 一致。

前端（`pnpm -C frontend/apps/web test:unit` / `pnpm build`）：
- 关联列表加载、空态、点击跳转、组内往返切换的行为测试；
- 现有 201 个单测及 `src/i18n.test.ts` 三语键一致性保持通过。

## 8. 明确不做（YAGNI / 后续迭代）

- 不做关联组独立实体、组备注、组内汇总金额；
- 不做「往来记录 / 往来流水证明」（支付宝按交易对手汇总，与分账关联是不同概念）；
- 不做按时间/金额/备注的自动关联推荐；
- 不做历史数据自动回填；
- 不做手动在 UI 中把任意两笔交易绑定成一组的交互（本期由导入/分账写入 `related_group_id`，后续按需增加）。

## 9. 实施顺序与验证

1. Phase 1 — Server：模型/迁移/merge spec/投影/写读接口/测试，跑 `pytest tests/`、`ruff`、`mypy`；
2. Phase 2 — Web：API client + 详情入口 + 替换原型启发式为真实接口，跑 `tsc --noEmit`、`test:unit`、`pnpm build`；
3. Phase 3 — Mobile：本地表 + 同步序列化 + 详情页（独立仓）；
4. 因涉及数据库 Schema 与同步协议，按 `CONTRIBUTING.md:8` 先在 Issue 与维护者对齐方案再提 PR。

自检清单（改代码前）：
- [ ] `_LEDGER_MERGE_SPECS` 与 `upsert_tx` 字段映射一致（camelCase ↔ snake_case）；
- [ ] 缺键保留 / 显式 null 清空的 merge 契约测试已补；
- [ ] 查询带 `ledger_id`，多账本场景已测；
- [ ] 未改动 `sync_changes` 追加写语义与 `change_id` 单调性；
- [ ] 未主动写 `ledger_snapshot`。
