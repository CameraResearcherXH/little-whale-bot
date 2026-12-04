import asyncio

from services import llm, reply_pipeline

TEXT = (
    "做下这个题 https://deepsleep.chat/prototypes/ai-human-test/self-test.html "
    "看看多少分"
)


async def main():
    key = "group_testquiz"
    b = await reply_pipeline.build(
        session_key=key, gid="testquiz", text=TEXT,
        speaker_qq="100000003", speaker_name="老大")
    reply, _ = await llm.call_llm(
        key, TEXT, group_context=[], speaker_qq="100000003",
        speaker_name="老大", no_library=True,
        staged_text=str(b.get("text") or ""), pipeline_trace=b)
    print("REPLY", reply)


asyncio.run(main())
