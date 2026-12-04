"""P0 硬化自测：截断 / 审计 / 沙箱 / 快照恢复 / 人称提示。

用法（容器内）：
    docker exec -w /app qq-grok-bot env PYTHONPATH=/app python scripts/test_hardening.py
"""
import asyncio
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

from services.contracts import ChatEvent, ToolContext, ToolManifest, ToolResult
from services.portable import PortableBot
from services.reply_session import ReplySession
from services.session_store import SessionStore
from services.tooling.gateway import execute, normalize


class FakeAdapter:
    def __init__(self):
        self.sent = []

    async def send(self, msg):
        self.sent.append(msg)
        return SimpleNamespace(message_id=f"m{len(self.sent)}")


def test_truncate():
    r = normalize({"status": "ok", "data": {"big": "x" * 100000}})
    assert "[truncated]" in str(r.data.get("big")), r.data
    print("TRUNCATE_OK", len(json.dumps(r.data, ensure_ascii=False)))


def test_audit():
    from services import plugin_registry as p
    bad = Path(tempfile.mkdtemp(prefix="audit_bad_"))
    (bad / "x.py").write_text("def f(x):\n    return eval(x)\n", encoding="utf-8")
    findings = p.audit_plugin(bad)
    assert any(x[0].startswith("[BLOCK]") for x in findings), findings
    print("AUDIT_OK", findings[0])


def test_sandbox():
    m = ToolManifest(name="probe", description="probe",
                     handler="services.tooling.sandbox:probe",
                     sandbox=True, timeout_ms=3000)
    ctx = ToolContext(session_id="private_probe", speaker_id="1")
    r = asyncio.run(execute(m, {}, ctx))
    assert r.status == "ok", r
    assert int(r.data.get("pid") or 0) != os.getpid(), r.data
    assert r.data.get("has_openai_key") is False, r.data
    m2 = ToolManifest(name="probe_slow", description="probe",
                      handler="services.tooling.sandbox:probe",
                      sandbox=True, timeout_ms=300)
    r2 = asyncio.run(execute(m2, {"sleep": 2}, ctx))
    assert r2.status == "timeout", r2
    print("SANDBOX_OK", r.data.get("pid"), r2.status)


def test_outcome_accumulates():
    s = ReplySession(session_id="private_outcome")
    s.append_tool_result("c1", "tarot_draw",
                         ToolResult(status="ok", summary="抽到愚者",
                                    evidence=["tarot:0"]))
    out = s.close("好")
    assert out.tools_used == ["tarot_draw"], out.tools_used
    assert out.evidence == ["tarot:0"], out.evidence
    print("OUTCOME_OK", out.tools_used, out.evidence)


def test_person_rule():
    from services.prompt_builder import build_prompt
    p = build_prompt(session_key="group_1",
                     user_text="那当然要你来上班养我啊，你管我饭懂不懂",
                     speaker_qq="100000003", speaker_name="老大",
                     persona_text="", addressed=True)
    assert "这句话的主语" in p, p[:500]
    assert "我养你" in p, p[:500]
    print("PERSON_OK")


def test_snapshot_resume():
    root = tempfile.mkdtemp(prefix="sess_")
    store = SessionStore(root)

    async def fake_main(messages, tools):
        if not any(m.get("role") == "tool" for m in messages):
            return {"tool_calls": [{
                "id": "c1",
                "function": {"name": "ask_user",
                             "arguments": json.dumps({"question": "选哪个？"})},
            }]}
        return {"content": "收到，按你选的来。"}

    async def fake_tool(name, args, ctx):
        raise AssertionError("ask_user 不应走 tool_call")

    ev = ChatEvent(platform="qq", adapter="test", event_id="e1",
                   session_id="private_90001", chat_type="private",
                   message_id="m1", sender_id="90001", sender_name="audit",
                   text="开始")
    b1 = PortableBot(adapter=FakeAdapter(), main_call=fake_main,
                     tool_call=fake_tool, session_store=store)
    out1 = asyncio.run(b1.handle_event(ev))
    assert out1["status"] == "waiting_user", out1
    did = out1["decision"]["decision_id"]
    assert store.count() == 1, store.count()
    print("WAIT_OK", did, store.count())

    # 模拟进程重启：新 bot 只有磁盘快照，没有内存 session。
    b2 = PortableBot(adapter=FakeAdapter(), main_call=fake_main,
                     tool_call=fake_tool, session_store=store)
    ev2 = ChatEvent(platform="qq", adapter="test", event_id="e2",
                    session_id="private_90001", chat_type="private",
                    message_id="m2", sender_id="90001", sender_name="audit",
                    text="1")
    out2 = asyncio.run(b2.handle_event(ev2, decision_id=did))
    assert out2["status"] == "final", out2
    assert "按你选的来" in out2["text"], out2
    assert store.count() == 0, store.count()
    print("RESUME_OK", out2["text"])


def main():
    test_truncate()
    test_audit()
    test_sandbox()
    test_outcome_accumulates()
    test_person_rule()
    test_snapshot_resume()


if __name__ == "__main__":
    main()
