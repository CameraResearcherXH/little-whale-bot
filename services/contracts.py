# services/contracts.py
"""Agent Flow v4 的基础契约（无运行时依赖）。

这层只定义“核心流程和外部世界之间”的边界：
  · ChatAdapter   任意聊天软件接入（NoneBot/NapCat、SnowLuma、自定义 HTTP）
  · ToolProvider  任意工具/插件接入（Python、HTTP、MCP）
  · ComputeBackend 远程 node / 本地全栈二选一

设计原则：
  · 不 import nonebot / httpx / 任何 services 模块；
  · 只放 dataclass / Protocol / 枚举，方便脚本、测试、适配器单独使用；
  · 现有代码可以继续用旧结构，逐步适配到这些契约，不要求一次改完。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

ChatType = Literal["group", "private"]
ToolLane = Literal["action", "knowledge", "media", "protocol"]
ToolKind = Literal["python", "http", "mcp"]
BackendKind = Literal["node", "local"]


# ================= 聊天接入 =================

@dataclass
class ChatEvent:
    """一条入站消息的统一表示。

    adapter 负责把平台原始事件（OneBot Event / SnowLuma Event / HTTP JSON）
    转成这个结构；核心流程不再直接读 NoneBot 的 Event。
    """

    platform: str                      # qq / snowluma / discord / ...
    adapter: str                       # onebot11 / snowluma / custom
    event_id: str                      # 平台事件 id
    session_id: str                    # 规范会话 id，见下方说明
    chat_type: ChatType
    message_id: str
    sender_id: str
    sender_name: str
    text: str = ""
    segments: list[dict] = field(default_factory=list)
    reply_to: str = ""
    at_ids: list[str] = field(default_factory=list)
    timestamp: float = 0.0
    raw: Any = None

    @property
    def is_group(self) -> bool:
        return self.chat_type == "group"


@dataclass
class OutgoingMessage:
    """一条出站消息的统一表示。

    segments 使用中立结构：
      {"type": "text", "data": {"text": "..."}}
      {"type": "image", "data": {"file": "..."}}
      {"type": "voice", "data": {"file": "..."}}
      {"type": "sticker", "data": {"tag": "..."}}
      {"type": "at", "data": {"qq": "..."}}
      {"type": "reply", "data": {"message_id": "..."}}
    """

    session_id: str
    segments: list[dict] = field(default_factory=list)
    reply_to: str = ""
    metadata: dict = field(default_factory=dict)


@dataclass
class DecisionOption:
    id: str
    label: str
    description: str = ""


@dataclass
class DecisionRequest:
    """这一轮没有结束，只是暂停等用户决策。

    对应 Qoder 的 AskUserQuestion / requires_action：
      · 主 agent 发起；
      · ReplySession 进入 WAITING_USER；
      · 用户回复后，作为 tool/user 结果回填同一轮 messages，继续跑。
    """

    decision_id: str
    session_id: str
    reply_session_id: str
    question: str
    kind: str = "choice"              # approval / choice / input / confirm
    target_user_id: str = ""
    options: list[DecisionOption] = field(default_factory=list)
    allow_free_text: bool = True
    default: str = ""
    timeout_sec: float = 120.0
    context_summary: str = ""
    resume_token: str = ""
    prompt_message_id: str = ""
    created_at: float = 0.0


@dataclass
class DecisionResponse:
    decision_id: str
    session_id: str
    user_id: str = ""
    selected: str = ""
    text: str = ""
    message_id: str = ""
    timestamp: float = 0.0


@dataclass
class AdapterCapabilities:
    text: bool = True
    image: bool = True
    voice: bool = False
    sticker: bool = False
    quote: bool = True
    at: bool = True
    history: bool = False
    member_name: bool = False
    media_download: bool = False


@runtime_checkable
class ChatAdapter(Protocol):
    """聊天软件适配器。

    一个进程可以注册多个 adapter；核心按 session_id 前缀或 platform 路由。
    """

    name: str
    platform: str
    capabilities: AdapterCapabilities

    async def start(self) -> None:
        ...

    async def stop(self) -> None:
        ...

    async def send(self, message: OutgoingMessage) -> str:
        """发送一条消息，返回平台 message_id；失败抛异常或返回空串。"""
        ...

    async def history(self, session_id: str, limit: int = 20) -> list[ChatEvent]:
        """可选：拉取最近历史。不支持返回空列表。"""
        ...

    async def member_name(self, session_id: str, user_id: str) -> str:
        """可选：群名片/昵称。不支持返回空串。"""
        ...

    async def download(self, segment: dict) -> bytes | None:
        """可选：下载图片/语音/视频。不支持返回 None。"""
        ...


@runtime_checkable
class InteractiveChatAdapter(Protocol):
    """支持原生按钮/选择器的适配器。

    不支持时，核心降级成“发文字选项 + 等用户下一条消息”。
    """

    async def ask(self, request: DecisionRequest) -> DecisionResponse:
        ...


# ================= 工具扩展 =================

@dataclass
class ContextSlice:
    """Context Builder 的一块输出。"""

    key: str
    text: str
    priority: int = 50
    evidence: list[str] = field(default_factory=list)
    confidence: float = 0.0
    source: str = ""


@dataclass
class ReplyOutcome:
    """ReplySession 关闭时只保留这个，不保留原始工具流水。"""

    session_id: str
    reply_session_id: str
    target_qq: str = ""
    target_name: str = ""
    intent: str = ""
    tools_used: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    style_used: str = ""
    meme_used: str = ""
    final_text: str = ""
    think: str = ""
    cost: dict = field(default_factory=dict)


@dataclass
class ToolManifest:
    """一个工具的声明。

    来源：
      · plugins/third/<name>/plugin.toml 的 [[tools]]
      · 代码里 register_tool(...) 的包装
      · HTTP / MCP 外部工具
    """

    name: str
    description: str
    parameters: dict = field(default_factory=lambda: {"type": "object", "properties": {}})
    lane: ToolLane = "action"
    kind: ToolKind = "python"
    handler: str = ""                  # python: "module:func"
    endpoint: str = ""                 # http/mcp: URL
    scope: tuple[str, ...] = ("private", "group")
    side_effect: bool = False
    timeout_ms: int = 8000
    permission: str = "safe"           # safe / confirm / owner
    version: str = "1"
    aliases: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    examples: tuple[str, ...] = ()
    when_to_use: str = ""
    when_not_to_use: str = ""
    returns: str = "observation"
    # true 时由 gateway 在子进程执行（仅适合不依赖 bot/event 的无状态工具）。
    sandbox: bool = False


@dataclass
class ToolContext:
    """工具执行时的运行时上下文；不把 NoneBot Event 塞进来。"""

    session_id: str
    speaker_id: str = ""
    speaker_name: str = ""
    message_id: str = ""
    chat_type: ChatType = "group"
    adapter: ChatAdapter | None = None
    extras: dict = field(default_factory=dict)


@dataclass
class ToolResult:
    """工具统一返回；主流程只消费 summary / data / evidence / artifact_id。"""

    status: str = "ok"                 # ok / partial / empty / timeout / failed / rejected
    summary: str = ""
    data: dict = field(default_factory=dict)
    artifact_id: str = ""
    evidence: list[str] = field(default_factory=list)
    error: str = ""
    cost: dict = field(default_factory=dict)


@runtime_checkable
class ToolProvider(Protocol):
    """工具提供者；Python 插件、HTTP 服务、MCP server 都实现这个协议。"""

    name: str

    def manifests(self) -> list[ToolManifest]:
        ...

    async def call(self, name: str, args: dict, ctx: ToolContext) -> ToolResult:
        ...


# ================= 子 agent / 计算后端 =================

@dataclass
class AgentTask:
    task_id: str
    type: str
    goal: str
    context: dict = field(default_factory=dict)
    schema: dict = field(default_factory=dict)
    constraints: dict = field(default_factory=dict)
    budget: dict = field(default_factory=dict)


@dataclass
class AgentResult:
    task_id: str = ""
    agent: str = ""
    version: str = "1"
    status: str = "ok"                 # ok / partial / empty / timeout / failed / rejected
    summary: str = ""
    data: dict = field(default_factory=dict)
    evidence: list[str] = field(default_factory=list)
    confidence: float = 0.0
    error: str = ""
    cost: dict = field(default_factory=dict)


@runtime_checkable
class ComputeBackend(Protocol):
    """node / 本地全栈的统一接口。

    node 实现走 HTTP；local 实现走本地模块。调用方只认这个协议。
    """

    name: str
    kind: BackendKind

    async def health(self) -> bool:
        ...

    async def run_agent(self, task: AgentTask) -> AgentResult:
        ...

    async def recall(self, query: str, **kwargs) -> dict:
        ...

    async def library(self, query: str, **kwargs) -> dict:
        ...


# ================= 兼容辅助 =================

def normalize_session_id(platform: str, chat_type: ChatType, native_id: str) -> str:
    """规范会话 id。

    OneBot/QQ 保持旧格式，避免 mood/memory 现有 key 全部失效：
      qq + group   -> group_<id>
      qq + private -> private_<id>
    其他平台加前缀：
      snowluma:group:<id>
    """
    p = str(platform or "qq").strip().lower()
    c = "group" if str(chat_type) == "group" else "private"
    nid = str(native_id or "").strip()
    if p in ("qq", "onebot", "onebot11", "napcat"):
        return f"{c}_{nid}"
    return f"{p}:{c}:{nid}"


def split_session_id(session_id: str) -> tuple[str, ChatType, str]:
    """normalize_session_id 的逆操作；解析失败按 QQ 私聊处理。"""
    s = str(session_id or "")
    if s.startswith("group_"):
        return "qq", "group", s[len("group_"):]
    if s.startswith("private_"):
        return "qq", "private", s[len("private_"):]
    parts = s.split(":", 2)
    if len(parts) == 3 and parts[1] in ("group", "private"):
        return parts[0], parts[1], parts[2]
    return "qq", "private", s
