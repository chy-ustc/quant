# webui 模块重构方案

## 背景与目标

### 当前状态
- webui 模块只有 1 个文件：`backtest_app.py`
- 是独立的 Streamlit 应用
- 没有明显的代码重复问题

### 目标
- 确认模块结构完整
- 无需大规模重构

## 当前文件结构

```
webui/
└── backtest_app.py  # Streamlit UI (500+行)
```

## 分析结论

**无需重构**：
1. 模块独立，不与其他模块共享代码
2. 没有重复定义的常量或函数
3. 文件结构清晰

## 验证清单

- [ ] `ruff check webui/` 通过
- [ ] Streamlit 应用可正常启动
