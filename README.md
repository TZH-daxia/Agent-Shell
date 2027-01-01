# Agent Shell · 可配置 AI 客服壳

一个可配置的 AI 客服 Agent 壳：在工作台里定义客服任务接口和每个接口的必填字段，Agent 自动扫描这些任务，对用户的问题做意图识别 → 路由到任务 → 逐项追问缺失信息 → 调用接口 → 流式输出结果。不属于任何任务的问题自动进入闲聊 / 通用问答（可联网搜索）。换一家公司只需改任务配置，不用改代码。

## 技术栈

- **后端**：Python 3.12、uv、FastAPI、httpx、Pydantic v2；JSON 文件 + 内存存储
- **前端**：Vue 3、Vite、TypeScript、Pinia、Tailwind CSS v4、shadcn-vue（reka-ui）、marked + DOMPurify
- **模型**：DeepSeek（OpenAI 兼容 Chat Completions、语音识别 `/v1/tools/asr`、网页搜索 `/v1/tools/search`）；未配置 Key 时自动退回规则模式
- **不依赖**：LangChain / Rasa / 向量库 / Redis / WebSocket / 数据库

## 运行流程

```mermaid
flowchart TD
    U["用户输入（文字 / 语音识别）"] --> R{"意图路由"}
    R -->|"命中任务（模型语义选择）"| C["信息收集"]
    R -->|"未命中"| CH["闲聊 / 通用问答"]
    R -.->|"无 LLM：关键词规则回退"| FB["列出可办理任务 + 快捷选项"]

    C --> M{"必填字段齐全？"}
    M -->|"否"| Q["流式追问缺失信息"]
    Q --> U2["用户补充信息"] --> E["槽位抽取并合并"]
    E --> M
    C -.->|"模型判断：放弃/无法提供"| EX["结束任务 → 会话复位"]
    C -.->|"模型判断：改办其它业务"| SW["切换任务"]
    C -.->|"模型判断：闲聊/其它问题"| CH
    M -->|"是"| T["调用任务接口（Mock / 真实 HTTP）"]
    T --> RC["返回结果卡片"] --> S["模型流式总结"] --> END["会话复位待命"]

    CH --> SD{"需要联网搜索？"}
    SD -->|"是"| WS["DeepSeek 网页搜索"] --> SR["参考来源卡片 + 模型流式回答"]
    SD -->|"否"| MA["模型流式回答"]
```

## 项目结构

```
agent-shell/
├─ backend/
│  ├─ app/
│  │  ├─ main.py               # FastAPI 入口：路由注册、请求日志中间件、静态托管前端
│  │  ├─ config.py             # 配置集中管理（.env、路径、超时、记忆条数）
│  │  ├─ api/
│  │  │  ├─ schemas.py         # 请求模型
│  │  │  └─ routes/            # system(/health、/asr) · tasks(任务 CRUD+测试) · chat(SSE) · ops(日志/对话检索)
│  │  ├─ services/
│  │  │  ├─ agent.py           # SSE 状态机：路由 → 追问 → 执行 → 总结 / 闲聊搜索
│  │  │  ├─ prompts.py         # 全部提示词与兜底文案
│  │  │  ├─ rule_engine.py     # 规则回退：关键词路由 + 正则分段抽取
│  │  │  ├─ task_runner.py     # 任务接口执行（按请求方式自动分配 query/path/body）
│  │  │  └─ turn_recorder.py   # SSE 事件流 → 对话记录
│  │  ├─ domain/               # models.py(任务模型) · slots.py(槽位逻辑)
│  │  ├─ core/                 # llm.py(LLM/ASR/搜索客户端) · logging.py(按天日志)
│  │  └─ repositories/         # task_repo · session_repo · conversation_repo（可替换存储）
│  ├─ data/                    # tasks.json 任务定义；logs/、conversations/ 运行时生成
│  ├─ pyproject.toml / uv.lock # uv 依赖（清华 PyPI 镜像）
│  └─ .env.example
├─ frontend/
│  └─ src/
│     ├─ views/                # WorkbenchView(工作台) · ChatView(对话页)
│     ├─ components/           # TaskEditorDialog(任务/字段编辑) · ui/(shadcn-vue 组件)
│     ├─ stores/               # Pinia：tasks · chat（SSE 解析 / 打断）
│     └─ lib/                  # utils · audio（录音转 16k WAV）
├─ start_backend.bat
├─ LICENSE
└─ README.md
```

后端分层：`api → services → domain`，基础设施在 `core`，数据访问在 `repositories`；换存储改 `repositories`，换模型改 `core/llm.py`，改提示词改 `services/prompts.py`。

## 快速开始

```bat
:: 1. 配置模型（可选，不配置则以规则模式运行）
copy backend\.env.example backend\.env

:: 2. 启动后端（首次自动 uv sync）
start_backend.bat

:: 3. 浏览器访问
http://127.0.0.1:8000
```

前端改动后执行 `cd frontend && npm run build` 重新构建，刷新浏览器即可。工作台内置「订单查询 / 退货退款申请 / 门店预约」三个演示任务，可新建真实 HTTP(S) 接口任务并配置 GET/POST/PUT/PATCH/DELETE 与必填字段。

## 开源协议

[MIT License](./LICENSE)
