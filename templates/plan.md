# 订单筛选实施计划

## Global Constraints

保留原可见范围。仅修改 tasks.md 授权的路径，提交、台账和审查由控制器负责。

### Task 1: T-01

**Files**
- Modify: `src/query.py`
- Test: `tests/test_query.py`

**Interfaces**
- Consumes: C-01 的 status 参数
- Produces: 当前用户可见且符合状态的订单 ID

- [ ] 创建一条已完成和一条待处理订单，断言 completed 仅返回已完成订单。

Run: `python3 -m unittest discover -s tests`
Expected: FAIL，待处理订单仍出现在返回值中。

- [ ] 在可见订单集合内按状态筛选，保留清空筛选时的原行为。

Run: `python3 -m unittest discover -s tests`
Expected: OK，TC-01 通过。
