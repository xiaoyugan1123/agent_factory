# 代码质量最佳实践

## 单一职责
每个函数/方法只做一件事，不超过 50 行。

## 命名规范
- 函数/变量：snake_case
- 类：PascalCase
- 常量：UPPER_SNAKE_CASE
- 私有成员：_ 前缀

## 错误处理
- 永远不要空 catch
- 对外 API 返回有意义的错误信息
- 使用 try-except 包裹可能失败的操作
