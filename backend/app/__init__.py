"""Agent Shell 后端应用包。

分层约定：
- app/api       HTTP 接口层（路由 + 请求/响应模型）
- app/services  业务编排层（Agent 状态机、规则兜底、任务执行、提示词）
- app/domain    领域模型与纯逻辑（任务/字段模型、槽位处理）
- app/core      基础设施（LLM / ASR 客户端、配置）
- app/repositories 数据访问层（任务定义、会话状态）
"""

__version__ = "0.1.0"
